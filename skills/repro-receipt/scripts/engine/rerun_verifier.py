"""Verify receipts on disk or via bounded rerun, and diff two receipts."""

from __future__ import annotations

import json
import platform
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .artifact_hasher import hash_artifact, load_reproignore, patterns_from_notes
from .models import (
    DIRTY_GIT_STATE,
    ENV_DRIFT,
    INPUT_MISMATCH,
    NOT_RUN,
    NOTARY_QUIPS,
    OUTPUT_MISMATCH,
    RUN_FAILED,
    UNKNOWN,
    VERIFIED_EXACT,
    VERIFIED_WITHIN_TOLERANCE,
    CommandExecution,
    Receipt,
    ReceiptDiff,
    VerificationCheck,
    VerificationResult,
)
from .provenance import capture_git_provenance, capture_lockfile_snapshot, capture_package_snapshot
from .run_capture import execute_bounded_command


def load_receipt(receipt_path: Path) -> Receipt:
    data = json.loads(receipt_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "execution" not in data:
        raise ValueError(f"Malformed receipt JSON: {receipt_path}")
    return Receipt.from_dict(data)


def compare_numeric_summaries(
    expected: dict[str, Any],
    actual: dict[str, Any],
    *,
    rtol: float = 1e-5,
    atol: float = 1e-8,
) -> tuple[bool, list[str]]:
    """Compare numeric output summaries within abs(a - b) <= atol + rtol * abs(b)."""
    if not expected or not actual:
        return False, ["No comparable numeric summary in one or both artifacts."]

    exp_named = expected.get("named_metrics")
    act_named = actual.get("named_metrics")
    if isinstance(exp_named, dict) and isinstance(act_named, dict) and exp_named:
        if set(exp_named.keys()) != set(act_named.keys()):
            missing = sorted(set(exp_named.keys()) - set(act_named.keys()))
            extra = sorted(set(act_named.keys()) - set(exp_named.keys()))
            return False, [f"Numeric key mismatch (missing={missing[:5]}, extra={extra[:5]})."]
        failures: list[str] = []
        for k in sorted(exp_named.keys()):
            e_val = float(exp_named[k])
            a_val = float(act_named[k])
            limit = atol + rtol * abs(e_val)
            diff = abs(a_val - e_val)
            if diff > limit:
                failures.append(f"{k}: expected={e_val} actual={a_val} diff={diff:.3e} > tol={limit:.3e}")
        return (len(failures) == 0), failures

    exp_vec = expected.get("vector")
    act_vec = actual.get("vector")
    if isinstance(exp_vec, list) and isinstance(act_vec, list) and exp_vec:
        if len(exp_vec) != len(act_vec):
            return False, [f"Numeric vector length mismatch: expected={len(exp_vec)} actual={len(act_vec)}."]
        failures = []
        for idx, (e_raw, a_raw) in enumerate(zip(exp_vec, act_vec)):
            e_val = float(e_raw)
            a_val = float(a_raw)
            limit = atol + rtol * abs(e_val)
            diff = abs(a_val - e_val)
            if diff > limit:
                failures.append(f"vector[{idx}]: expected={e_val} actual={a_val} diff={diff:.3e} > tol={limit:.3e}")
        return (len(failures) == 0), failures

    return False, ["Artifacts have no numeric vectors or named metrics to compare."]


def verify_receipt(
    receipt_path: Path,
    *,
    cwd: Path | None = None,
    rerun: bool = False,
    rtol: float = 1e-5,
    atol: float = 1e-8,
    timeout: float | None = None,
    allow_dirty: bool = False,
    ignore_env_drift: bool = False,
    dry_run: bool = False,
) -> VerificationResult:
    """Verify an existing receipt on disk or via a bounded rerun."""
    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    rpath = receipt_path.resolve()
    if not rpath.is_file():
        return VerificationResult(
            status=UNKNOWN,
            notary_quip=f"Receipt file not found: {receipt_path}",
            receipt_path=str(receipt_path),
            receipt_id="unknown",
            rerun_executed=False,
            timestamp_utc=now_utc,
            rtol=rtol,
            atol=atol,
            checks=[VerificationCheck("receipt_load", "FAIL", f"Missing receipt file: {receipt_path}")],
        )

    try:
        receipt = load_receipt(rpath)
    except Exception as err:
        return VerificationResult(
            status=UNKNOWN,
            notary_quip=f"Could not parse receipt: {err}",
            receipt_path=str(receipt_path),
            receipt_id="unknown",
            rerun_executed=False,
            timestamp_utc=now_utc,
            rtol=rtol,
            atol=atol,
            checks=[VerificationCheck("receipt_load", "FAIL", str(err))],
        )

    base_dir = cwd.resolve() if cwd else rpath.parent
    checks: list[VerificationCheck] = []
    input_diffs: list[dict[str, Any]] = []
    output_diffs: list[dict[str, Any]] = []
    env_diffs: list[dict[str, Any]] = []
    git_diffs: list[dict[str, Any]] = []

    not_run = False
    run_failed = False
    input_mismatch = False
    output_mismatch = False
    within_tolerance = False
    dirty_git = False
    env_drift = False
    rerun_exec: CommandExecution | None = None

    # Directory artifacts are re-hashed with the ignore patterns recorded at capture time, so a
    # later edit to .reproignore cannot silently change what is compared.
    ignore_patterns = patterns_from_notes(receipt.notes)
    current_patterns = load_reproignore(base_dir)
    if current_patterns != ignore_patterns:
        checks.append(
            VerificationCheck(
                "reproignore",
                "WARN",
                f".reproignore now lists {current_patterns or 'no patterns'} but the receipt recorded "
                f"{ignore_patterns or 'no patterns'}; directories are verified with the recorded patterns.",
            )
        )

    # 1. Execution state check
    if receipt.execution.exit_code is None and not rerun:
        not_run = True
        checks.append(VerificationCheck("recorded_execution", "FAIL", "Receipt has exit_code=None (NOT_RUN)."))
    elif receipt.execution.timed_out or (receipt.execution.exit_code is not None and receipt.execution.exit_code != 0):
        run_failed = True
        checks.append(
            VerificationCheck(
                "recorded_execution",
                "FAIL",
                f"Recorded run failed (exit_code={receipt.execution.exit_code}, timed_out={receipt.execution.timed_out}).",
            )
        )
    else:
        checks.append(
            VerificationCheck(
                "recorded_execution",
                "PASS",
                f"Recorded command exited 0 in {receipt.execution.duration_seconds}s.",
            )
        )

    # 2. Input integrity check
    if not receipt.inputs:
        checks.append(VerificationCheck("inputs", "SKIP", "No inputs declared in receipt."))
    else:
        in_ok = 0
        for exp in receipt.inputs:
            cur = hash_artifact(exp.path, "input", base_dir, ignore_patterns)
            if not exp.exists:
                input_mismatch = True
                input_diffs.append({"path": exp.path, "reason": "missing_in_receipt", "expected": None, "actual": cur.sha256})
            elif not cur.exists:
                input_mismatch = True
                input_diffs.append({"path": exp.path, "reason": "missing_on_disk", "expected": exp.sha256, "actual": None})
            elif cur.sha256 != exp.sha256:
                input_mismatch = True
                input_diffs.append({"path": exp.path, "reason": "sha256_mismatch", "expected": exp.sha256, "actual": cur.sha256})
            else:
                in_ok += 1
        checks.append(
            VerificationCheck(
                "inputs",
                "FAIL" if input_mismatch else "PASS",
                f"{in_ok}/{len(receipt.inputs)} input(s) match SHA-256.",
            )
        )

    # 3. Git provenance check
    cur_git = capture_git_provenance(base_dir)
    if receipt.git.dirty:
        git_diffs.append({"field": "receipt.git.dirty", "expected": False, "actual": True, "files": receipt.git.dirty_files})
    if cur_git.is_repo and cur_git.dirty:
        git_diffs.append({"field": "current.git.dirty", "expected": False, "actual": True, "files": cur_git.dirty_files})
    if receipt.git.is_repo and cur_git.is_repo and receipt.git.commit_sha != cur_git.commit_sha:
        git_diffs.append(
            {"field": "git.commit_sha", "expected": receipt.git.commit_sha, "actual": cur_git.commit_sha}
        )

    if git_diffs:
        if allow_dirty:
            checks.append(
                VerificationCheck(
                    "git_state",
                    "WARN",
                    f"Git divergence/dirty state waived via --allow-dirty ({len(git_diffs)} note(s)).",
                )
            )
        else:
            dirty_git = True
            checks.append(
                VerificationCheck(
                    "git_state",
                    "FAIL",
                    "Dirty working tree or git SHA drift detected (pass --allow-dirty to waive).",
                )
            )
    elif receipt.git.is_repo:
        checks.append(
            VerificationCheck(
                "git_state",
                "PASS",
                f"Clean git state at {(receipt.git.commit_sha or '')[:12]} ({receipt.git.branch}).",
            )
        )
    else:
        checks.append(VerificationCheck("git_state", "SKIP", "Directory is not a git repository."))

    # 4. Environment provenance check
    cur_py = platform.python_version()
    cur_os = platform.system()
    if receipt.environment.python_version and receipt.environment.python_version != cur_py:
        env_diffs.append({"key": "python_version", "expected": receipt.environment.python_version, "actual": cur_py})
    if receipt.environment.os_name and receipt.environment.os_name != cur_os:
        env_diffs.append({"key": "os_name", "expected": receipt.environment.os_name, "actual": cur_os})

    cur_pkgs = capture_package_snapshot()
    for pkg, exp_ver in receipt.environment.packages.items():
        act_ver = cur_pkgs.get(pkg)
        if act_ver is None:
            env_diffs.append({"key": f"package:{pkg}", "expected": exp_ver, "actual": "MISSING"})
        elif act_ver != exp_ver:
            env_diffs.append({"key": f"package:{pkg}", "expected": exp_ver, "actual": act_ver})

    if receipt.environment.lockfiles is not None:
        try:
            current_lockfiles = capture_lockfile_snapshot(base_dir)
        except OSError:
            env_diffs.append({"key": "lockfiles", "expected": "readable", "actual": "UNREADABLE"})
        else:
            expected_lockfiles = receipt.environment.lockfiles
            for name in sorted(expected_lockfiles.keys() | current_lockfiles.keys()):
                expected = expected_lockfiles.get(name, "MISSING")
                actual = current_lockfiles.get(name, "MISSING")
                if expected != actual:
                    env_diffs.append({"key": f"lockfile:{name}", "expected": expected, "actual": actual})

    if env_diffs:
        if ignore_env_drift:
            checks.append(VerificationCheck("environment", "WARN", f"{len(env_diffs)} environment drift item(s) ignored."))
        else:
            env_drift = True
            checks.append(VerificationCheck("environment", "FAIL", f"{len(env_diffs)} environment drift item(s) detected."))
    else:
        checks.append(
            VerificationCheck(
                "environment",
                "PASS",
                f"Python {cur_py} on {cur_os}; {len(receipt.environment.packages)} locked package(s) match.",
            )
        )

    # 5. Bounded rerun (if requested and inputs match and not dry_run)
    rerun_executed = False
    if rerun:
        if dry_run:
            checks.append(VerificationCheck("rerun", "SKIP", f"[dry-run] Would rerun: {receipt.execution.command}"))
        elif not receipt.execution.command.strip():
            run_failed = True
            checks.append(VerificationCheck("rerun", "FAIL", "Receipt has empty command; cannot rerun."))
        elif "[REDACTED]" in receipt.execution.command:
            run_failed = True
            checks.append(
                VerificationCheck(
                    "rerun",
                    "FAIL",
                    "Recorded command contains [REDACTED] secrets; cannot safely rerun automatically.",
                )
            )
        elif input_mismatch:
            checks.append(VerificationCheck("rerun", "SKIP", "Skipped rerun because inputs already mismatched."))
        else:
            eff_timeout = timeout if timeout is not None else receipt.execution.timeout_seconds
            rerun_exec = execute_bounded_command(
                receipt.execution.command,
                base_dir,
                seed=receipt.execution.seed,
                timeout=eff_timeout,
            )
            rerun_executed = True
            if rerun_exec.timed_out or (rerun_exec.exit_code is not None and rerun_exec.exit_code != 0):
                run_failed = True
                checks.append(
                    VerificationCheck(
                        "rerun",
                        "FAIL",
                        f"Rerun failed (exit_code={rerun_exec.exit_code}, timed_out={rerun_exec.timed_out}).",
                    )
                )
            else:
                checks.append(
                    VerificationCheck(
                        "rerun",
                        "PASS",
                        f"Rerun exited 0 in {rerun_exec.duration_seconds}s.",
                    )
                )

    # 6. Output integrity check (SHA-256 + rtol/atol numeric tolerance fallback)
    if not receipt.outputs:
        checks.append(VerificationCheck("outputs", "SKIP", "No outputs declared in receipt."))
    elif not (dry_run and rerun):
        exact_count = 0
        tol_count = 0
        for exp in receipt.outputs:
            cur = hash_artifact(exp.path, "output", base_dir, ignore_patterns)
            if not exp.exists:
                output_mismatch = True
                output_diffs.append({"path": exp.path, "reason": "missing_in_receipt", "expected": None, "actual": cur.sha256})
            elif not cur.exists:
                output_mismatch = True
                output_diffs.append({"path": exp.path, "reason": "missing_on_disk", "expected": exp.sha256, "actual": None})
            elif cur.sha256 == exp.sha256:
                exact_count += 1
            else:
                ok_tol, reasons = compare_numeric_summaries(
                    exp.numeric_summary, cur.numeric_summary, rtol=rtol, atol=atol
                )
                if ok_tol:
                    tol_count += 1
                    output_diffs.append(
                        {
                            "path": exp.path,
                            "reason": "within_tolerance",
                            "expected": exp.sha256,
                            "actual": cur.sha256,
                            "detail": f"SHA-256 shifted, numeric outputs match within rtol={rtol}, atol={atol}.",
                        }
                    )
                else:
                    output_mismatch = True
                    output_diffs.append(
                        {
                            "path": exp.path,
                            "reason": "sha256_and_numeric_mismatch",
                            "expected": exp.sha256,
                            "actual": cur.sha256,
                            "detail": "; ".join(reasons[:4]),
                        }
                    )
        if tol_count > 0 and not output_mismatch:
            within_tolerance = True
        status_lbl = "FAIL" if output_mismatch else ("WARN" if within_tolerance else "PASS")
        checks.append(
            VerificationCheck(
                "outputs",
                status_lbl,
                f"{exact_count} exact, {tol_count} within tolerance, {len([d for d in output_diffs if 'mismatch' in d['reason'] or 'missing' in d['reason']])} mismatched out of {len(receipt.outputs)} output(s).",
            )
        )

    # Final verdict precedence
    if not_run:
        final_status = NOT_RUN
    elif run_failed:
        final_status = RUN_FAILED
    elif input_mismatch:
        final_status = INPUT_MISMATCH
    elif output_mismatch:
        final_status = OUTPUT_MISMATCH
    elif dirty_git:
        final_status = DIRTY_GIT_STATE
    elif env_drift:
        final_status = ENV_DRIFT
    elif within_tolerance:
        final_status = VERIFIED_WITHIN_TOLERANCE
    else:
        final_status = VERIFIED_EXACT

    return VerificationResult(
        status=final_status,
        notary_quip=NOTARY_QUIPS.get(final_status, NOTARY_QUIPS[UNKNOWN]),
        receipt_path=str(receipt_path),
        receipt_id=receipt.receipt_id,
        rerun_executed=rerun_executed,
        timestamp_utc=now_utc,
        rtol=rtol,
        atol=atol,
        checks=checks,
        input_diffs=input_diffs,
        output_diffs=output_diffs,
        env_diffs=env_diffs,
        git_diffs=git_diffs,
        rerun_execution=rerun_exec,
        receipt=receipt,
    )


def diff_receipts(path_a: Path, path_b: Path) -> ReceiptDiff:
    """Compare two repro-receipt.json files across git, environment, command, inputs, and outputs."""
    rec_a = load_receipt(path_a)
    rec_b = load_receipt(path_b)

    git_changes: list[dict[str, Any]] = []
    for fld in ("commit_sha", "branch", "dirty", "diff_hash"):
        va = getattr(rec_a.git, fld)
        vb = getattr(rec_b.git, fld)
        if va != vb:
            git_changes.append({"field": fld, "a": va, "b": vb})

    env_changes: list[dict[str, Any]] = []
    for fld in ("python_version", "os_name", "machine"):
        va = getattr(rec_a.environment, fld)
        vb = getattr(rec_b.environment, fld)
        if va != vb:
            env_changes.append({"field": fld, "a": va, "b": vb})
    all_pkgs = sorted(set(rec_a.environment.packages.keys()) | set(rec_b.environment.packages.keys()))
    for pkg in all_pkgs:
        va = rec_a.environment.packages.get(pkg)
        vb = rec_b.environment.packages.get(pkg)
        if va != vb:
            env_changes.append({"field": f"package:{pkg}", "a": va, "b": vb})

    # Compare only when both receipts captured a snapshot; None is unknown,
    # whereas an empty mapping means no supported lockfiles were present.
    locks_a = rec_a.environment.lockfiles
    locks_b = rec_b.environment.lockfiles
    if locks_a is not None and locks_b is not None:
        for name in sorted(locks_a.keys() | locks_b.keys()):
            va = locks_a.get(name)
            vb = locks_b.get(name)
            if va != vb:
                env_changes.append({"field": f"lockfile:{name}", "a": va, "b": vb})

    exec_changes: list[dict[str, Any]] = []
    for fld in ("command", "seed", "exit_code"):
        va = getattr(rec_a.execution, fld)
        vb = getattr(rec_b.execution, fld)
        if va != vb:
            exec_changes.append({"field": fld, "a": va, "b": vb})

    def _diff_artifacts(list_a, list_b) -> list[dict[str, Any]]:
        map_a = {item.path: item for item in list_a}
        map_b = {item.path: item for item in list_b}
        changes: list[dict[str, Any]] = []
        for p in sorted(set(map_a.keys()) | set(map_b.keys())):
            ia = map_a.get(p)
            ib = map_b.get(p)
            if ia is None:
                changes.append({"path": p, "change": "added_in_b", "sha_a": None, "sha_b": ib.sha256})
            elif ib is None:
                changes.append({"path": p, "change": "removed_in_b", "sha_a": ia.sha256, "sha_b": None})
            elif ia.sha256 != ib.sha256:
                changes.append({"path": p, "change": "hash_changed", "sha_a": ia.sha256, "sha_b": ib.sha256})
        return changes

    input_changes = _diff_artifacts(rec_a.inputs, rec_b.inputs)
    output_changes = _diff_artifacts(rec_a.outputs, rec_b.outputs)
    identical = not (git_changes or env_changes or exec_changes or input_changes or output_changes)

    if identical:
        summary = "Receipts are provenance- and digest-identical."
    else:
        summary = (
            f"Diff found: {len(git_changes)} git, {len(env_changes)} env, "
            f"{len(exec_changes)} execution, {len(input_changes)} input, {len(output_changes)} output change(s)."
        )

    return ReceiptDiff(
        receipt_a=str(path_a),
        receipt_b=str(path_b),
        identical=identical,
        summary=summary,
        git_changes=git_changes,
        env_changes=env_changes,
        execution_changes=exec_changes,
        input_changes=input_changes,
        output_changes=output_changes,
    )
