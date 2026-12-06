#!/usr/bin/env python3
"""Repro Receipt (`repro`) — Skeptical lab notary for cryptographic experiment reproducibility."""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

# Ensure sibling `engine` package is importable whether invoked directly or via launcher
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from engine.hosts import HOST_TARGETS, install_for_host
from engine.models import ALIAS, PROJECT_NAME, VERSION
from engine.provenance import capture_git_provenance
from engine.reporters import (
    render_bundle_markdown,
    render_bundle_terminal,
    render_capture_markdown,
    render_capture_terminal,
    render_diff_markdown,
    render_diff_terminal,
    render_html_receipt,
    render_json_payload,
    render_verify_markdown,
    render_verify_terminal,
)
from engine.rerun_verifier import diff_receipts, load_receipt, verify_receipt
from engine.run_capture import capture_run
from engine.safe_bundler import create_bundle, generate_ci_template


def _find_demo_dir() -> Path | None:
    candidates = [
        SCRIPT_DIR.parent.parent / "examples" / "deterministic-experiment",
        SCRIPT_DIR.parent / "examples" / "deterministic-experiment",
        SCRIPT_DIR.parent.parent.parent / "examples" / "deterministic-experiment",
    ]
    for cand in candidates:
        if cand.is_dir() and (cand / "run_ridge.py").is_file():
            return cand
    return None


def _parse_path_list(values: list[str] | None) -> list[str]:
    if not values:
        return []
    out: list[str] = []
    for raw in values:
        for part in raw.split(","):
            cleaned = part.strip()
            if cleaned:
                out.append(cleaned)
    return out


def _load_config(config_path: str | None) -> dict[str, Any]:
    if not config_path:
        return {}
    p = Path(config_path)
    if not p.is_file():
        raise FileNotFoundError(f"Config file not found: {p}")
    return json.loads(p.read_text(encoding="utf-8"))


def _write_or_print(text: str, output_path: str | None, *, dry_run: bool = False) -> None:
    if output_path:
        if dry_run:
            print(f"[dry-run] Would write {len(text)} byte(s) to {output_path}")
            return
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"Wrote output to {out}")
    else:
        sys.stdout.write(text)


def _add_common_flags(p: argparse.ArgumentParser, *, is_subparser: bool = False) -> None:
    sup = argparse.SUPPRESS
    p.add_argument("--config", metavar="FILE", default=sup if is_subparser else None, help="Load JSON defaults (seed, rtol, atol, timeout, format, allow_dirty).")
    p.add_argument("--output", "-o", metavar="FILE", default=sup if is_subparser else None, help="Write report or generated artifact to FILE instead of stdout.")
    p.add_argument(
        "--format",
        "-f",
        choices=["terminal", "json", "markdown", "html"],
        default=sup if is_subparser else "terminal",
        help="Output format (default: terminal).",
    )
    p.add_argument("--verbose", "-v", action="store_true", default=sup if is_subparser else False, help="Show detailed provenance and drift diagnostics.")
    p.add_argument("--quiet", "-q", action="store_true", default=sup if is_subparser else False, help="Emit compact one-line summary.")
    p.add_argument("--dry-run", action="store_true", default=sup if is_subparser else False, help="Preview actions without running commands or writing files.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=ALIAS,
        description=(
            f"{PROJECT_NAME} v{VERSION} — Skeptical lab notary. "
            "Captures git/env provenance, input/output SHA-256 digests, and verifies reproducibility."
        ),
    )
    parser.add_argument("--version", action="version", version=f"{PROJECT_NAME} ({ALIAS}) {VERSION}")
    _add_common_flags(parser, is_subparser=False)

    sub_common = argparse.ArgumentParser(add_help=False)
    _add_common_flags(sub_common, is_subparser=True)

    sub = parser.add_subparsers(dest="command", required=True)

    # 1. capture
    p_cap = sub.add_parser("capture", parents=[sub_common], help="Run an explicit command and sign repro-receipt.json.")
    p_cap.add_argument("--cmd", required=True, help="Explicit command string to execute (never inferred).")
    p_cap.add_argument("--inputs", nargs="+", action="extend", default=[], help="Declared input file(s) or directories.")
    p_cap.add_argument("--outputs", nargs="+", action="extend", default=[], help="Declared output file(s) or directories.")
    p_cap.add_argument("--seed", default=None, help="Declared random seed recorded in provenance.")
    p_cap.add_argument("--timeout", type=float, default=None, help="Execution timeout in seconds.")
    p_cap.add_argument("--allow-dirty", action="store_true", help="Acknowledge uncommitted git changes during capture.")
    p_cap.add_argument("--receipt", default="repro-receipt.json", help="Receipt destination path (default: repro-receipt.json).")
    p_cap.add_argument("--cwd", default=".", help="Working directory for execution and relative paths (default: .).")

    # 2. verify
    p_ver = sub.add_parser("verify", parents=[sub_common], help="Verify an existing receipt on disk or via bounded rerun.")
    p_ver.add_argument("--receipt", default="repro-receipt.json", help="Path to repro-receipt.json (default: repro-receipt.json).")
    p_ver.add_argument("--rerun", action="store_true", help="Re-execute the recorded command with --timeout and compare outputs.")
    p_ver.add_argument("--rtol", type=float, default=None, help="Relative numeric tolerance (default: 1e-5).")
    p_ver.add_argument("--atol", type=float, default=None, help="Absolute numeric tolerance (default: 1e-8).")
    p_ver.add_argument("--timeout", type=float, default=None, help="Override rerun timeout in seconds.")
    p_ver.add_argument("--allow-dirty", action="store_true", help="Waive DIRTY_GIT_STATE when working tree has local edits.")
    p_ver.add_argument("--ignore-env-drift", action="store_true", help="Warn instead of failing on ENV_DRIFT.")
    p_ver.add_argument("--cwd", default=None, help="Working directory to resolve relative paths against.")

    # 3. diff
    p_diff = sub.add_parser("diff", parents=[sub_common], help="Compare two repro-receipt.json files.")
    p_diff.add_argument("receipt_a", help="First receipt JSON path.")
    p_diff.add_argument("receipt_b", help="Second receipt JSON path.")

    # 4. bundle
    p_bun = sub.add_parser("bundle", parents=[sub_common], help="Export an allowlisted .zip verification bundle.")
    p_bun.add_argument("--receipt", default="repro-receipt.json", help="Receipt JSON path (default: repro-receipt.json).")
    p_bun.add_argument("--bundle-out", default="repro-bundle.zip", help="Destination .zip path (default: repro-bundle.zip).")
    p_bun.add_argument("--allowlist", nargs="+", action="extend", default=[], help="Extra relative paths or oversized files to allowlist.")
    p_bun.add_argument("--max-file-mb", type=float, default=25.0, help="Max non-allowlisted file size in MB (default: 25).")
    p_bun.add_argument("--cwd", default=None, help="Base working directory.")

    # 5. ci-template
    p_ci = sub.add_parser("ci-template", parents=[sub_common], help="Generate a GitHub Actions reproducibility verification workflow.")
    p_ci.add_argument("--receipt", default="repro-receipt.json", help="Receipt path inside CI job (default: repro-receipt.json).")

    # 6. demo
    p_demo = sub.add_parser("demo", parents=[sub_common], help="Run offline deterministic ridge showcase from bundled example.")
    p_demo.add_argument("--seed", default="42", help="Seed for demo run (default: 42).")

    # 7. install-host
    p_host = sub.add_parser("install-host", parents=[sub_common], help="Install portable /repro skill into a host workspace.")
    p_host.add_argument("host", choices=sorted(HOST_TARGETS.keys()), help="Target host (claude, antigravity, codex, cursor).")
    p_host.add_argument("--workspace", default=".", help="Target workspace root (default: .).")

    # 8. doctor
    sub.add_parser("doctor", parents=[sub_common], help="Check Python runtime, git, demo fixture, and Edge availability.")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        cfg = _load_config(args.config)
    except (FileNotFoundError, json.JSONDecodeError) as err:
        sys.stderr.write(f"Configuration error: {err}\n")
        return 2

    fmt = (args.format if args.format != "terminal" else cfg.get("format", "terminal")).lower()
    verbose = bool(args.verbose or cfg.get("verbose", False))
    quiet = bool(args.quiet or cfg.get("quiet", False))
    dry_run = bool(args.dry_run or cfg.get("dry_run", False))

    if args.command == "doctor":
        demo_dir = _find_demo_dir()
        git_prov = capture_git_provenance(Path.cwd())
        edge = (
            shutil.which("msedge")
            or (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" if Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe").is_file() else None)
        )
        info = {
            "tool": PROJECT_NAME,
            "alias": ALIAS,
            "version": VERSION,
            "python": platform.python_version(),
            "platform": platform.platform(),
            "stdlib_core": "ready",
            "git_available": shutil.which("git") is not None,
            "cwd_is_git_repo": git_prov.is_repo,
            "demo_fixture": str(demo_dir) if demo_dir else "missing",
            "headless_edge": edge or "not detected (optional for screenshots)",
        }
        if fmt == "json":
            _write_or_print(render_json_payload(info), args.output, dry_run=dry_run)
        else:
            lines = [f"{PROJECT_NAME} ({ALIAS}) doctor:"] + [f"  {k}: {v}" for k, v in info.items()]
            _write_or_print("\n".join(lines) + "\n", args.output, dry_run=dry_run)
        return 0

    if args.command == "ci-template":
        yaml_text = generate_ci_template(args.receipt)
        _write_or_print(yaml_text, args.output, dry_run=dry_run)
        return 0

    if args.command == "install-host":
        dest = install_for_host(args.host, Path(args.workspace), dry_run=dry_run)
        prefix = "[dry-run] Would install" if dry_run else "Installed"
        print(f"{prefix} /repro skill for {args.host} into {dest}")
        return 0

    if args.command == "capture":
        inputs = _parse_path_list(args.inputs or cfg.get("inputs"))
        outputs = _parse_path_list(args.outputs or cfg.get("outputs"))
        seed = args.seed if args.seed is not None else cfg.get("seed")
        timeout = args.timeout if args.timeout is not None else cfg.get("timeout")
        allow_dirty = bool(args.allow_dirty or cfg.get("allow_dirty", False))
        cwd = Path(args.cwd).resolve()

        receipt, status_code = capture_run(
            cmd=args.cmd,
            cwd=cwd,
            inputs=inputs,
            outputs=outputs,
            seed=seed,
            timeout=timeout,
            allow_dirty=allow_dirty,
            dry_run=dry_run,
        )

        receipt_dest = Path(args.receipt)
        if not receipt_dest.is_absolute():
            receipt_dest = cwd / receipt_dest

        if not dry_run and status_code != 2:
            receipt_dest.parent.mkdir(parents=True, exist_ok=True)
            receipt_dest.write_text(render_json_payload(receipt), encoding="utf-8")

        if fmt == "json":
            rendered = render_json_payload(receipt)
        elif fmt == "markdown":
            rendered = render_capture_markdown(receipt)
        elif fmt == "html":
            rendered = render_html_receipt(receipt=receipt, receipt_filename=receipt_dest.name)
        else:
            rendered = render_capture_terminal(receipt, verbose=verbose, quiet=quiet)

        if args.output:
            _write_or_print(rendered, args.output, dry_run=dry_run)
        else:
            sys.stdout.write(rendered)
            if not dry_run and status_code != 2 and fmt == "terminal" and not quiet:
                print(f"Saved receipt to {receipt_dest}")
        return status_code

    if args.command == "verify":
        rtol = args.rtol if args.rtol is not None else float(cfg.get("rtol", 1e-5))
        atol = args.atol if args.atol is not None else float(cfg.get("atol", 1e-8))
        timeout = args.timeout if args.timeout is not None else cfg.get("timeout")
        allow_dirty = bool(args.allow_dirty or cfg.get("allow_dirty", False))
        ignore_env = bool(args.ignore_env_drift or cfg.get("ignore_env_drift", False))
        cwd = Path(args.cwd).resolve() if args.cwd else None

        res = verify_receipt(
            Path(args.receipt),
            cwd=cwd,
            rerun=args.rerun,
            rtol=rtol,
            atol=atol,
            timeout=timeout,
            allow_dirty=allow_dirty,
            ignore_env_drift=ignore_env,
            dry_run=dry_run,
        )
        if fmt == "json":
            rendered = render_json_payload(res)
        elif fmt == "markdown":
            rendered = render_verify_markdown(res)
        elif fmt == "html":
            if res.receipt is None:
                rendered = f"<html><body><pre>{res.notary_quip}</pre></body></html>\n"
            else:
                rendered = render_html_receipt(
                    receipt=res.receipt,
                    verification=res,
                    receipt_filename=Path(args.receipt).name,
                )
        else:
            rendered = render_verify_terminal(res, verbose=verbose, quiet=quiet)

        _write_or_print(rendered, args.output, dry_run=dry_run)
        return 0 if res.passed else 1

    if args.command == "diff":
        p_a = Path(args.receipt_a)
        p_b = Path(args.receipt_b)
        if not p_a.is_file() or not p_b.is_file():
            sys.stderr.write("Both receipt paths must exist for `repro diff`.\n")
            return 2
        d = diff_receipts(p_a, p_b)
        if fmt == "json":
            rendered = render_json_payload(d)
        elif fmt == "markdown":
            rendered = render_diff_markdown(d)
        elif fmt == "html":
            rec_b = load_receipt(p_b)
            rendered = render_html_receipt(receipt=rec_b, receipt_filename=p_b.name)
        else:
            rendered = render_diff_terminal(d, verbose=verbose, quiet=quiet)
        _write_or_print(rendered, args.output, dry_run=dry_run)
        return 0 if d.identical else 1

    if args.command == "bundle":
        rpath = Path(args.receipt)
        if not rpath.is_file():
            sys.stderr.write(f"Receipt not found: {rpath}\n")
            return 2
        allowlist = _parse_path_list(args.allowlist)
        max_bytes = int(args.max_file_mb * 1024 * 1024)
        cwd = Path(args.cwd).resolve() if args.cwd else None
        report = create_bundle(
            rpath,
            Path(args.bundle_out),
            cwd=cwd,
            extra_allowlist=allowlist,
            max_file_bytes=max_bytes,
            dry_run=dry_run,
        )
        if fmt == "json":
            rendered = render_json_payload(report)
        elif fmt == "markdown":
            rendered = render_bundle_markdown(report)
        else:
            rendered = render_bundle_terminal(report, quiet=quiet)
        _write_or_print(rendered, args.output, dry_run=dry_run)
        return 0

    if args.command == "demo":
        demo_dir = _find_demo_dir()
        if not demo_dir:
            sys.stderr.write("Demo fixture 'examples/deterministic-experiment' not found.\n")
            return 2
        with tempfile.TemporaryDirectory(prefix="repro_demo_") as tmp:
            work = Path(tmp) / "deterministic-experiment"
            shutil.copytree(demo_dir, work)
            cmd = f'"{sys.executable}" run_ridge.py --input data/features.csv --out-metrics metrics.json --out-preds predictions.csv --seed {args.seed}'
            receipt, code = capture_run(
                cmd=cmd,
                cwd=work,
                inputs=["data/features.csv"],
                outputs=["metrics.json", "predictions.csv"],
                seed=args.seed,
                timeout=30.0,
                allow_dirty=True,
                dry_run=dry_run,
            )
            rpath = work / "repro-receipt.json"
            if not dry_run:
                rpath.write_text(render_json_payload(receipt), encoding="utf-8")
                ver = verify_receipt(rpath, cwd=work, rerun=True, rtol=1e-5, atol=1e-8, timeout=30.0, allow_dirty=True)
            else:
                ver = None

        if fmt == "json":
            rendered = render_json_payload(ver if ver else receipt)
        elif fmt == "markdown":
            rendered = render_verify_markdown(ver) if ver else render_capture_markdown(receipt)
        elif fmt == "html":
            rendered = render_html_receipt(receipt=receipt, verification=ver, receipt_filename="repro-receipt.json")
        else:
            rendered = render_verify_terminal(ver, verbose=verbose, quiet=quiet) if ver else render_capture_terminal(receipt, verbose=verbose, quiet=quiet)
        _write_or_print(rendered, args.output, dry_run=dry_run)
        return 0 if (ver is None or ver.passed) and code == 0 else 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
