"""Bounded command execution and receipt capture (`repro capture`)."""

from __future__ import annotations

import hashlib
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from .artifact_hasher import hash_artifact, load_reproignore, reproignore_note
from .models import SCHEMA_VERSION, VERSION, CommandExecution, Receipt
from .provenance import capture_env_provenance, capture_git_provenance, redact_command


def _make_receipt_id(created_at: str, redacted_cmd: str, commit_sha: str | None) -> str:
    payload = f"{created_at}|{redacted_cmd}|{commit_sha or 'nogit'}".encode("utf-8")
    return f"repro-{hashlib.sha256(payload).hexdigest()[:12]}"


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def execute_bounded_command(
    command: str,
    cwd: Path,
    *,
    seed: int | str | None = None,
    timeout: float | None = None,
) -> CommandExecution:
    """Execute an explicitly user-supplied command with optional timeout and secret redaction."""
    redacted_cmd, redactions = redact_command(command)
    start = time.monotonic()
    timed_out = False
    exit_code: int | None = None
    stdout_text = ""
    stderr_text = ""

    try:
        proc = subprocess.run(
            command,
            shell=True,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        exit_code = proc.returncode
        stdout_text = proc.stdout or ""
        stderr_text = proc.stderr or ""
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        exit_code = 124
        stdout_text = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr_text = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        stderr_text = (stderr_text + f"\n[repro] Command timed out after {timeout}s.").strip()

    duration = round(time.monotonic() - start, 4)
    return CommandExecution(
        command=redacted_cmd,
        redactions_applied=redactions,
        seed=seed,
        timeout_seconds=timeout,
        exit_code=exit_code,
        duration_seconds=duration,
        stdout_sha256=_sha256_text(stdout_text),
        stderr_sha256=_sha256_text(stderr_text),
        stdout_preview=stdout_text[:1200],
        stderr_preview=stderr_text[:1200],
        timed_out=timed_out,
    )


def capture_run(
    *,
    cmd: str,
    cwd: Path,
    inputs: list[str] | None = None,
    outputs: list[str] | None = None,
    seed: int | str | None = None,
    timeout: float | None = None,
    allow_dirty: bool = False,
    dry_run: bool = False,
) -> tuple[Receipt, int]:
    """Capture provenance, input digests, bounded execution, and output digests into a Receipt."""
    if not cmd or not cmd.strip():
        raise ValueError("Explicit --cmd is required; repro never infers or runs arbitrary scripts unasked.")

    cwd = cwd.resolve()
    inputs = inputs or []
    outputs = outputs or []
    created_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    git_prov = capture_git_provenance(cwd)
    env_prov = capture_env_provenance(cwd)
    redacted_cmd, redactions = redact_command(cmd)
    receipt_id = _make_receipt_id(created_at, redacted_cmd, git_prov.commit_sha)

    notes: list[str] = []
    if git_prov.dirty and not allow_dirty:
        notes.append(
            "Working tree has uncommitted changes; verify will flag DIRTY_GIT_STATE unless --allow-dirty is used."
        )
    if redactions > 0:
        notes.append(f"Redacted {redactions} secret-like token(s) from the recorded command string.")
    if env_prov.omitted_secret_env_count > 0:
        notes.append(
            f"Omitted {env_prov.omitted_secret_env_count} secret-named environment variable(s) from provenance."
        )

    ignore_patterns = load_reproignore(cwd)
    if ignore_patterns:
        notes.append(reproignore_note(ignore_patterns))

    input_records = [hash_artifact(p, "input", cwd, ignore_patterns) for p in inputs]
    missing_inputs = [r.path for r in input_records if not r.exists]

    if dry_run:
        notes.append("Dry-run mode: command was not executed and receipt file was not written.")
        execution = CommandExecution(
            command=redacted_cmd,
            redactions_applied=redactions,
            seed=seed,
            timeout_seconds=timeout,
            exit_code=None,
            duration_seconds=0.0,
        )
        receipt = Receipt(
            schema_version=SCHEMA_VERSION,
            tool_version=VERSION,
            receipt_id=receipt_id,
            created_at_utc=created_at,
            git=git_prov,
            environment=env_prov,
            execution=execution,
            inputs=input_records,
            outputs=[hash_artifact(p, "output", cwd, ignore_patterns) for p in outputs],
            notes=notes,
        )
        return receipt, (2 if missing_inputs else 0)

    if missing_inputs:
        notes.append(f"Missing declared input(s): {', '.join(missing_inputs)}")
        execution = CommandExecution(
            command=redacted_cmd,
            redactions_applied=redactions,
            seed=seed,
            timeout_seconds=timeout,
            exit_code=None,
            duration_seconds=0.0,
        )
        receipt = Receipt(
            schema_version=SCHEMA_VERSION,
            tool_version=VERSION,
            receipt_id=receipt_id,
            created_at_utc=created_at,
            git=git_prov,
            environment=env_prov,
            execution=execution,
            inputs=input_records,
            outputs=[],
            notes=notes,
        )
        return receipt, 2

    execution = execute_bounded_command(cmd, cwd, seed=seed, timeout=timeout)
    output_records = [hash_artifact(p, "output", cwd, ignore_patterns) for p in outputs]
    missing_outputs = [r.path for r in output_records if not r.exists]

    if execution.timed_out:
        notes.append(f"Command timed out after {timeout}s.")
    elif execution.exit_code != 0:
        notes.append(f"Command exited with non-zero status {execution.exit_code}.")
    if missing_outputs:
        notes.append(f"Declared output(s) missing after command run: {', '.join(missing_outputs)}")

    receipt = Receipt(
        schema_version=SCHEMA_VERSION,
        tool_version=VERSION,
        receipt_id=receipt_id,
        created_at_utc=created_at,
        git=git_prov,
        environment=env_prov,
        execution=execution,
        inputs=input_records,
        outputs=output_records,
        notes=notes,
    )

    exit_status = 0
    if execution.timed_out or (execution.exit_code is not None and execution.exit_code != 0) or missing_outputs:
        exit_status = 1
    return receipt, exit_status
