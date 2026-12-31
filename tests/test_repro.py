"""Comprehensive stdlib unittest suite for Repro Receipt (`repro`)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parent
SCRIPTS_DIR = REPO_ROOT / "repro-receipt" / "scripts"
if not SCRIPTS_DIR.is_dir():
    SCRIPTS_DIR = REPO_ROOT / "src"

sys.path.insert(0, str(SCRIPTS_DIR))

from engine.artifact_hasher import hash_artifact, is_ignored, load_reproignore  # noqa: E402
from engine.models import (  # noqa: E402
    DIRTY_GIT_STATE,
    ENV_DRIFT,
    INPUT_MISMATCH,
    NOT_RUN,
    OUTPUT_MISMATCH,
    RUN_FAILED,
    VERIFIED_EXACT,
    VERIFIED_WITHIN_TOLERANCE,
)
from engine.provenance import capture_env_provenance, redact_command  # noqa: E402
from engine.rerun_verifier import diff_receipts, verify_receipt  # noqa: E402
from engine.run_capture import capture_run  # noqa: E402
from engine.safe_bundler import create_bundle  # noqa: E402


def _example_dir() -> Path:
    return REPO_ROOT / "examples" / "deterministic-experiment"


def _init_clean_git_repo(path: Path) -> bool:
    if not shutil.which("git"):
        return False
    cmds = [
        ["git", "init"],
        ["git", "config", "user.email", "notary@example.com"],
        ["git", "config", "user.name", "Lab Notary"],
        ["git", "add", "."],
        ["git", "commit", "-m", "Initial clean baseline"],
    ]
    for cmd in cmds:
        proc = subprocess.run(cmd, cwd=str(path), capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            return False
    return True


class TestReproEngine(unittest.TestCase):
    def _copy_fixture(self, tmp: str) -> Path:
        work = Path(tmp) / "exp"
        shutil.copytree(_example_dir(), work)
        return work

    def test_repeated_deterministic_runs_verify_exact(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = self._copy_fixture(tmp)
            cmd = f'"{sys.executable}" run_ridge.py --input data/features.csv --out-metrics metrics.json --out-preds predictions.csv --seed 42'
            receipt, code = capture_run(
                cmd=cmd,
                cwd=work,
                inputs=["data/features.csv"],
                outputs=["metrics.json", "predictions.csv"],
                seed=42,
                timeout=30.0,
            )
            self.assertEqual(code, 0)
            rpath = work / "repro-receipt.json"
            rpath.write_text(json.dumps(receipt.to_dict(), indent=2), encoding="utf-8")

            res_disk = verify_receipt(rpath, cwd=work, rerun=False)
            self.assertEqual(res_disk.status, VERIFIED_EXACT)
            self.assertTrue(res_disk.passed)

            res_rerun = verify_receipt(rpath, cwd=work, rerun=True, timeout=30.0)
            self.assertEqual(res_rerun.status, VERIFIED_EXACT)
            self.assertTrue(res_rerun.rerun_executed)

    def test_mutated_input_triggers_input_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = self._copy_fixture(tmp)
            cmd = f'"{sys.executable}" run_ridge.py --input data/features.csv --out-metrics metrics.json --out-preds predictions.csv --seed 42'
            receipt, _ = capture_run(
                cmd=cmd,
                cwd=work,
                inputs=["data/features.csv"],
                outputs=["metrics.json", "predictions.csv"],
                seed=42,
            )
            rpath = work / "repro-receipt.json"
            rpath.write_text(json.dumps(receipt.to_dict(), indent=2), encoding="utf-8")

            # Mutate input CSV
            feat = work / "data" / "features.csv"
            feat.write_text(feat.read_text(encoding="utf-8") + "25,7.00,0.50,0.10,12.00\n", encoding="utf-8")

            res = verify_receipt(rpath, cwd=work, rerun=False)
            self.assertEqual(res.status, INPUT_MISMATCH)
            self.assertFalse(res.passed)
            self.assertEqual(res.input_diffs[0]["reason"], "sha256_mismatch")

    def test_mutated_output_and_rtol_tolerance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = self._copy_fixture(tmp)
            cmd = f'"{sys.executable}" run_ridge.py --input data/features.csv --out-metrics metrics.json --out-preds predictions.csv --seed 42'
            receipt, _ = capture_run(
                cmd=cmd,
                cwd=work,
                inputs=["data/features.csv"],
                outputs=["metrics.json", "predictions.csv"],
                seed=42,
            )
            rpath = work / "repro-receipt.json"
            rpath.write_text(json.dumps(receipt.to_dict(), indent=2), encoding="utf-8")

            # Slight float dust + timestamp string in metrics.json -> within rtol=1e-3
            metrics_path = work / "metrics.json"
            metrics_obj = json.loads(metrics_path.read_text(encoding="utf-8"))
            metrics_obj["rmse"] = metrics_obj["rmse"] + 1e-5
            metrics_obj["timestamp"] = "2026-12-06T12:00:00Z"
            metrics_path.write_text(json.dumps(metrics_obj, indent=2), encoding="utf-8")

            res_tol = verify_receipt(rpath, cwd=work, rerun=False, rtol=1e-3, atol=1e-8)
            self.assertEqual(res_tol.status, VERIFIED_WITHIN_TOLERANCE)
            self.assertTrue(res_tol.passed)

            # Large mutation -> OUTPUT_MISMATCH
            metrics_obj["rmse"] = metrics_obj["rmse"] + 2.5
            metrics_path.write_text(json.dumps(metrics_obj, indent=2), encoding="utf-8")

            res_bad = verify_receipt(rpath, cwd=work, rerun=False, rtol=1e-5, atol=1e-8)
            self.assertEqual(res_bad.status, OUTPUT_MISMATCH)
            self.assertFalse(res_bad.passed)

    def test_reproignore_skips_transient_files_in_directory_hashes(self) -> None:
        self.assertTrue(is_ignored("__pycache__/mod.cpython-312.pyc", ["__pycache__"]))
        self.assertTrue(is_ignored("sub/.DS_Store", [".DS_Store"]))
        self.assertTrue(is_ignored("sub/x.pyc", ["*.pyc"]))
        self.assertTrue(is_ignored("cache/tmp/a.bin", ["cache/tmp"]))
        self.assertFalse(is_ignored("data/features.csv", ["__pycache__", "*.pyc", "cache/tmp"]))
        self.assertFalse(is_ignored("Data.DS_Store.csv", [".DS_Store"]))

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / ".reproignore").write_text(
                "# transient files\n\n__pycache__/\n.DS_Store\n*.pyc\n", encoding="utf-8"
            )
            self.assertEqual(load_reproignore(work), ["__pycache__", ".DS_Store", "*.pyc"])

            out = work / "out"
            out.mkdir()
            (out / "result.txt").write_text("42\n", encoding="utf-8")
            cmd = f'"{sys.executable}" -c "print(1)"'
            receipt, code = capture_run(cmd=cmd, cwd=work, outputs=["out"], timeout=30.0)
            self.assertEqual(code, 0)
            self.assertIn('.reproignore patterns active for directory hashing: ["__pycache__", ".DS_Store", "*.pyc"]', receipt.notes)
            rpath = work / "repro-receipt.json"
            rpath.write_text(json.dumps(receipt.to_dict(), indent=2), encoding="utf-8")

            # Transient files appearing later must not cause a false mismatch
            (out / ".DS_Store").write_bytes(b"\x00finder")
            (out / "__pycache__").mkdir()
            (out / "__pycache__" / "helper.cpython-312.pyc").write_bytes(b"\x00bytecode")
            res = verify_receipt(rpath, cwd=work, rerun=False, allow_dirty=True)
            self.assertEqual(res.output_diffs, [])
            self.assertEqual(res.status, VERIFIED_EXACT)

            # A real change is still caught
            (out / "result.txt").write_text("43\n", encoding="utf-8")
            res2 = verify_receipt(rpath, cwd=work, rerun=False, allow_dirty=True)
            self.assertEqual(res2.status, OUTPUT_MISMATCH)

            # Without patterns the transient files change the hash
            plain = hash_artifact("out", "output", work)
            ignored = hash_artifact("out", "output", work, ["__pycache__", ".DS_Store", "*.pyc"])
            self.assertNotEqual(plain.sha256, ignored.sha256)
            self.assertEqual(ignored.row_count, 1)

            # Editing .reproignore afterwards is reported, and verify keeps the recorded patterns
            (work / ".reproignore").write_text("*.txt\n", encoding="utf-8")
            res3 = verify_receipt(rpath, cwd=work, rerun=False, allow_dirty=True)
            self.assertTrue(any(c.name == "reproignore" and c.status == "WARN" for c in res3.checks))
            self.assertEqual(res3.status, OUTPUT_MISMATCH)

    def test_failed_command_and_missing_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = self._copy_fixture(tmp)
            # Failed exit code during capture
            fail_cmd = f'"{sys.executable}" -c "import sys; sys.exit(3)"'
            receipt, code = capture_run(
                cmd=fail_cmd,
                cwd=work,
                inputs=["data/features.csv"],
                outputs=["metrics.json"],
            )
            self.assertEqual(code, 1)
            self.assertEqual(receipt.execution.exit_code, 3)

            rpath = work / "fail-receipt.json"
            rpath.write_text(json.dumps(receipt.to_dict(), indent=2), encoding="utf-8")
            ver = verify_receipt(rpath, cwd=work)
            self.assertEqual(ver.status, RUN_FAILED)

            # Missing input on capture -> exit code 2
            _, miss_code = capture_run(
                cmd=f'"{sys.executable}" -c "print(1)"',
                cwd=work,
                inputs=["data/does_not_exist.csv"],
                outputs=[],
            )
            self.assertEqual(miss_code, 2)

            # Missing output on verify -> OUTPUT_MISMATCH
            ok_cmd = f'"{sys.executable}" run_ridge.py --input data/features.csv --out-metrics metrics.json --out-preds predictions.csv --seed 42'
            ok_rec, _ = capture_run(
                cmd=ok_cmd,
                cwd=work,
                inputs=["data/features.csv"],
                outputs=["metrics.json", "predictions.csv"],
            )
            ok_path = work / "ok-receipt.json"
            ok_path.write_text(json.dumps(ok_rec.to_dict(), indent=2), encoding="utf-8")
            (work / "predictions.csv").unlink()
            ver_miss = verify_receipt(ok_path, cwd=work)
            self.assertEqual(ver_miss.status, OUTPUT_MISMATCH)

            # NOT_RUN receipt
            not_run_data = ok_rec.to_dict()
            not_run_data["execution"]["exit_code"] = None
            nr_path = work / "not-run.json"
            nr_path.write_text(json.dumps(not_run_data, indent=2), encoding="utf-8")
            self.assertEqual(verify_receipt(nr_path, cwd=work).status, NOT_RUN)

    def test_dirty_git_state_and_env_drift(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = self._copy_fixture(tmp)
            if not _init_clean_git_repo(work):
                self.skipTest("git not configured in environment")

            cmd = f'"{sys.executable}" run_ridge.py --input data/features.csv --out-metrics metrics.json --out-preds predictions.csv --seed 42'
            receipt, code = capture_run(
                cmd=cmd,
                cwd=work,
                inputs=["data/features.csv"],
                outputs=["metrics.json", "predictions.csv"],
                seed=42,
            )
            self.assertEqual(code, 0)
            rpath = work / "repro-receipt.json"
            rpath.write_text(json.dumps(receipt.to_dict(), indent=2), encoding="utf-8")

            # Make working tree dirty (untracked/modified file)
            (work / "scratch_note.txt").write_text("uncommitted edit", encoding="utf-8")
            res_dirty = verify_receipt(rpath, cwd=work, allow_dirty=False)
            self.assertEqual(res_dirty.status, DIRTY_GIT_STATE)

            res_waived = verify_receipt(rpath, cwd=work, allow_dirty=True)
            self.assertEqual(res_waived.status, VERIFIED_EXACT)

            # Simulate ENV_DRIFT by altering locked package version in receipt
            drift_data = receipt.to_dict()
            drift_data["environment"]["packages"]["nonexistent-locked-pkg"] = "9.9.9"
            drift_path = work / "drift-receipt.json"
            drift_path.write_text(json.dumps(drift_data, indent=2), encoding="utf-8")
            res_drift = verify_receipt(drift_path, cwd=work, allow_dirty=True)
            self.assertEqual(res_drift.status, ENV_DRIFT)

    def test_lockfile_provenance_and_drift(self) -> None:
        import hashlib

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            for name in ("uv.lock", "poetry.lock", "environment.yml"):
                (work / name).write_bytes(name.encode("utf-8"))
            receipt, code = capture_run(
                cmd=f'"{sys.executable}" -c "print(1)"', cwd=work,
                inputs=[], outputs=[],
            )
            self.assertEqual(code, 0)
            data = receipt.to_dict()
            self.assertEqual(data["environment"]["lockfiles"], {
                name: hashlib.sha256(name.encode("utf-8")).hexdigest()
                for name in ("uv.lock", "poetry.lock", "environment.yml")
            })
            rpath = work / "repro-receipt.json"
            rpath.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(verify_receipt(rpath, cwd=work).status, VERIFIED_EXACT)

            (work / "uv.lock").write_bytes(b"changed")
            (work / "poetry.lock").unlink()
            result = verify_receipt(rpath, cwd=work)
            self.assertEqual(result.status, ENV_DRIFT)
            self.assertEqual({item["key"] for item in result.env_diffs},
                             {"lockfile:uv.lock", "lockfile:poetry.lock"})
            self.assertEqual(verify_receipt(rpath, cwd=work, ignore_env_drift=True).status,
                             VERIFIED_EXACT)

            # An older receipt contains no lockfile snapshot, not an empty snapshot.
            del data["environment"]["lockfiles"]
            rpath.write_text(json.dumps(data), encoding="utf-8")
            self.assertEqual(verify_receipt(rpath, cwd=work).status, VERIFIED_EXACT)

    def test_bundle_lockfiles_require_explicit_inclusion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "uv.lock").write_bytes(b"version = 1")
            receipt, code = capture_run(
                cmd=f'"{sys.executable}" -c "print(1)"', cwd=work,
                inputs=[], outputs=[],
            )
            self.assertEqual(code, 0)
            rpath = work / "repro-receipt.json"
            rpath.write_text(json.dumps(receipt.to_dict()), encoding="utf-8")
            for allowlist, expected in (([], ENV_DRIFT), (["uv.lock"], VERIFIED_EXACT)):
                with self.subTest(allowlist=allowlist):
                    bundle = work / f"bundle-{len(allowlist)}.zip"
                    create_bundle(rpath, bundle, cwd=work, extra_allowlist=allowlist)
                    extracted = work / f"extracted-{len(allowlist)}"
                    with zipfile.ZipFile(bundle) as zf:
                        self.assertEqual("uv.lock" in zf.namelist(), bool(allowlist))
                        self.assertIn("--allowlist uv.lock", zf.read("VERIFY.md").decode("utf-8"))
                        zf.extractall(extracted)
                    result = verify_receipt(extracted / "repro-receipt.json", cwd=extracted)
                    self.assertEqual(result.status, expected)

    def test_new_lockfile_triggers_drift(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            receipt, code = capture_run(
                cmd=f'"{sys.executable}" -c "print(1)"', cwd=work,
                inputs=[], outputs=[],
            )
            self.assertEqual(code, 0)
            rpath = work / "repro-receipt.json"
            rpath.write_text(json.dumps(receipt.to_dict()), encoding="utf-8")
            (work / "uv.lock").write_bytes(b"new")
            result = verify_receipt(rpath, cwd=work)
            self.assertEqual(result.status, ENV_DRIFT)
            self.assertEqual(result.env_diffs[0]["key"], "lockfile:uv.lock")

    def test_secret_redaction_and_safe_bundle_exclusions(self) -> None:
        raw = 'TOKEN=supersecret123 python train.py --api-key="sk-secretkeyvalue99999999" -H "Authorization: Bearer mytoken12345"'
        redacted, count = redact_command(raw)
        self.assertGreaterEqual(count, 3)
        self.assertNotIn("supersecret123", redacted)
        self.assertNotIn("sk-secretkeyvalue99999999", redacted)
        self.assertNotIn("mytoken12345", redacted)
        self.assertIn("[REDACTED]", redacted)

        # Secret env var names are omitted
        old_val = os.environ.get("REPRO_TEST_API_KEY")
        os.environ["REPRO_TEST_API_KEY"] = "do-not-leak"
        try:
            env = capture_env_provenance(Path.cwd())
            self.assertNotIn("REPRO_TEST_API_KEY", env.env_var_names)
            self.assertGreaterEqual(env.omitted_secret_env_count, 1)
        finally:
            if old_val is None:
                os.environ.pop("REPRO_TEST_API_KEY", None)
            else:
                os.environ["REPRO_TEST_API_KEY"] = old_val

        with tempfile.TemporaryDirectory() as tmp:
            work = self._copy_fixture(tmp)
            # Create sensitive files + oversized file
            (work / ".env").write_text("SECRET=abc\n", encoding="utf-8")
            (work / "server.pem").write_text("PRIVATE KEY", encoding="utf-8")
            (work / "api_credentials.json").write_text("{}", encoding="utf-8")
            (work / "huge.bin").write_bytes(b"x" * 2048)

            cmd = f'"{sys.executable}" run_ridge.py --input data/features.csv --out-metrics metrics.json --out-preds predictions.csv --seed 42'
            receipt, _ = capture_run(
                cmd=cmd,
                cwd=work,
                inputs=["data/features.csv", ".env", "server.pem", "api_credentials.json", "huge.bin"],
                outputs=["metrics.json", "predictions.csv"],
            )
            rpath = work / "repro-receipt.json"
            rpath.write_text(json.dumps(receipt.to_dict(), indent=2), encoding="utf-8")

            bundle_zip = work / "repro-bundle.zip"
            report = create_bundle(rpath, bundle_zip, cwd=work, max_file_bytes=1024)
            blocked_paths = {b["path"] for b in report.blocked_files}
            self.assertIn(".env", blocked_paths)
            self.assertIn("server.pem", blocked_paths)
            self.assertIn("api_credentials.json", blocked_paths)
            self.assertIn("huge.bin", blocked_paths)

            with zipfile.ZipFile(bundle_zip, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("repro-receipt.json", names)
                self.assertIn("VERIFY.md", names)
                self.assertIn(".github/workflows/repro-verify.yml", names)
                self.assertIn("data/features.csv", names)
                self.assertIn("metrics.json", names)
                self.assertNotIn(".env", names)
                self.assertNotIn("server.pem", names)
                self.assertNotIn("api_credentials.json", names)
                self.assertNotIn("huge.bin", names)

    def test_receipt_diff(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = self._copy_fixture(tmp)
            cmd1 = f'"{sys.executable}" run_ridge.py --input data/features.csv --out-metrics metrics.json --out-preds predictions.csv --seed 42'
            rec1, _ = capture_run(cmd=cmd1, cwd=work, inputs=["data/features.csv"], outputs=["metrics.json"], seed=42)
            p1 = work / "r1.json"
            p1.write_text(json.dumps(rec1.to_dict(), indent=2), encoding="utf-8")

            self.assertTrue(diff_receipts(p1, p1).identical)

            # All provenance except lockfiles stays the same.
            h1, h2, h3 = "1" * 64, "2" * 64, "3" * 64
            cases = [
                ("equal", {"uv.lock": h1}, {"uv.lock": h1}, []),
                ("empty", {}, {}, []),
                ("added", {}, {"uv.lock": h1}, [
                    {"field": "lockfile:uv.lock", "a": None, "b": h1},
                ]),
                ("removed", {"uv.lock": h1}, {}, [
                    {"field": "lockfile:uv.lock", "a": h1, "b": None},
                ]),
                ("changed", {"uv.lock": h1}, {"uv.lock": h2}, [
                    {"field": "lockfile:uv.lock", "a": h1, "b": h2},
                ]),
                ("multiple", {"uv.lock": h1, "poetry.lock": h2},
                 {"uv.lock": h3, "environment.yml": h1}, [
                    {"field": "lockfile:environment.yml", "a": None, "b": h1},
                    {"field": "lockfile:poetry.lock", "a": h2, "b": None},
                    {"field": "lockfile:uv.lock", "a": h1, "b": h3},
                ]),
                ("legacy omitted a", "absent", {"uv.lock": h1}, []),
                ("legacy omitted b", {"uv.lock": h1}, "absent", []),
                ("legacy null a", None, {"uv.lock": h1}, []),
                ("legacy null b", {"uv.lock": h1}, None, []),
                ("legacy both", "absent", None, []),
            ]
            snapshot_a = work / "snapshot-a.json"
            snapshot_b = work / "snapshot-b.json"
            for name, locks_a, locks_b, expected in cases:
                with self.subTest(name=name):
                    for path, locks in ((snapshot_a, locks_a), (snapshot_b, locks_b)):
                        data = rec1.to_dict()
                        if locks == "absent":
                            data["environment"].pop("lockfiles", None)
                        else:
                            data["environment"]["lockfiles"] = locks
                        path.write_text(json.dumps(data), encoding="utf-8")
                    diff = diff_receipts(snapshot_a, snapshot_b)
                    self.assertEqual(diff.env_changes, expected)
                    self.assertEqual(diff.identical, not expected)

            cmd2 = f'"{sys.executable}" run_ridge.py --input data/features.csv --out-metrics metrics.json --out-preds predictions.csv --seed 99'
            rec2, _ = capture_run(cmd=cmd2, cwd=work, inputs=["data/features.csv"], outputs=["metrics.json"], seed=99)
            p2 = work / "r2.json"
            p2.write_text(json.dumps(rec2.to_dict(), indent=2), encoding="utf-8")

            d = diff_receipts(p1, p2)
            self.assertFalse(d.identical)
            self.assertGreater(len(d.execution_changes), 0)
            self.assertGreater(len(d.output_changes), 0)


class TestReproCLI(unittest.TestCase):
    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "repro.py"), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )

    def test_cli_help_version_doctor_demo_and_options(self) -> None:
        self.assertEqual(self._run_cli("--help").returncode, 0)
        ver = self._run_cli("--version")
        self.assertEqual(ver.returncode, 0)
        self.assertIn("Repro Receipt", ver.stdout)

        doc = self._run_cli("doctor", "--format", "json")
        self.assertEqual(doc.returncode, 0)
        self.assertEqual(json.loads(doc.stdout)["stdlib_core"], "ready")

        demo_json = self._run_cli("demo", "--format", "json")
        self.assertEqual(demo_json.returncode, 0)
        self.assertEqual(json.loads(demo_json.stdout)["status"], VERIFIED_EXACT)

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            work = t / "exp"
            shutil.copytree(_example_dir(), work)

            # --dry-run capture does not write receipt or outputs
            rec_path = work / "custom-receipt.json"
            dry_cap = self._run_cli(
                "capture",
                "--cwd", str(work),
                "--cmd", f'"{sys.executable}" run_ridge.py --input data/features.csv --out-metrics metrics.json --out-preds predictions.csv --seed 7',
                "--inputs", "data/features.csv",
                "--outputs", "metrics.json", "predictions.csv",
                "--seed", "7",
                "--receipt", str(rec_path),
                "--dry-run",
            )
            self.assertEqual(dry_cap.returncode, 0)
            self.assertFalse(rec_path.exists())
            self.assertFalse((work / "metrics.json").exists())

            # Real capture + verify with --config + HTML output + bundle + ci-template + install-host
            cfg_path = t / "repro.config.json"
            cfg_path.write_text(json.dumps({"rtol": 1e-5, "atol": 1e-8, "allow_dirty": True}), encoding="utf-8")

            cap = self._run_cli(
                "capture",
                "--cwd", str(work),
                "--cmd", f'"{sys.executable}" run_ridge.py --input data/features.csv --out-metrics metrics.json --out-preds predictions.csv --seed 7',
                "--inputs", "data/features.csv",
                "--outputs", "metrics.json", "predictions.csv",
                "--seed", "7",
                "--timeout", "30",
                "--receipt", str(rec_path),
                "--verbose",
            )
            self.assertEqual(cap.returncode, 0)
            self.assertTrue(rec_path.is_file())

            html_out = t / "receipt.html"
            ver_html = self._run_cli(
                "--config", str(cfg_path),
                "--format", "html",
                "--output", str(html_out),
                "verify",
                "--receipt", str(rec_path),
                "--rerun",
            )
            self.assertEqual(ver_html.returncode, 0)
            html_txt = html_out.read_text(encoding="utf-8")
            self.assertIn("Cryptographic Reproducibility Receipt", html_txt)
            self.assertIn("VERIFIED_EXACT", html_txt)
            self.assertNotIn("https://cdn.", html_txt)

            md_ver = self._run_cli("verify", "--receipt", str(rec_path), "--format", "markdown", "--quiet")
            self.assertEqual(md_ver.returncode, 0)

            bundle_out = t / "out.zip"
            dry_bun = self._run_cli("bundle", "--receipt", str(rec_path), "--bundle-out", str(bundle_out), "--dry-run")
            self.assertEqual(dry_bun.returncode, 0)
            self.assertFalse(bundle_out.exists())

            real_bun = self._run_cli("bundle", "--receipt", str(rec_path), "--bundle-out", str(bundle_out))
            self.assertEqual(real_bun.returncode, 0)
            self.assertTrue(bundle_out.is_file())

            ci_out = t / "repro-verify.yml"
            ci_res = self._run_cli("ci-template", "--output", str(ci_out))
            self.assertEqual(ci_res.returncode, 0)
            self.assertIn("repro verify --receipt", ci_out.read_text(encoding="utf-8"))

            host_ws = t / "ws"
            host_ws.mkdir()
            ih_res = self._run_cli("install-host", "antigravity", "--workspace", str(host_ws))
            self.assertEqual(ih_res.returncode, 0)
            self.assertTrue((host_ws / ".agents" / "skills" / "repro" / "SKILL.md").is_file())


if __name__ == "__main__":
    unittest.main()
