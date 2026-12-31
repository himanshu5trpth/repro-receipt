"""Git, Python/package, OS/CPU provenance capture and command/env secret redaction."""

from __future__ import annotations

import hashlib
import importlib.metadata
import os
import platform
import re
import subprocess
from pathlib import Path

from .models import EnvProvenance, GitProvenance

SECRET_ENV_PATTERNS = (
    "KEY",
    "SECRET",
    "TOKEN",
    "PASS",
    "PWD",
    "AUTH",
    "CREDENTIAL",
    "PRIVATE",
    "COOKIE",
    "SESSION",
    "JWT",
    "CERT",
    "SIGNATURE",
    "BEARER",
)

# Command-line secret scrubbing patterns (ordered from specific to general)
_SECRET_FLAG_RE = re.compile(
    r"(?i)(--?(?:api[-_]?key|token|secret|password|passwd|auth[-_]?token|access[-_]?token|bearer|client[-_]?secret|private[-_]?key|aws[-_]?secret))\s*(?:=|\s+)\s*(\"[^\"]*\"|'[^']*'|[^\s]+)"
)
_ENV_ASSIGN_RE = re.compile(
    r"(?i)\b([A-Z0-9_]*(?:KEY|SECRET|TOKEN|PASS|PASSWORD|AUTH|CREDENTIAL|PRIVATE)[A-Z0-9_]*)=(\"[^\"]*\"|'[^']*'|[^\s]+)"
)
_BEARER_RE = re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9\-._~+/]+=*")
_URL_CRED_RE = re.compile(r"(https?://)([^:/\s]+:[^@/\s]+)@")
_KNOWN_TOKEN_RE = re.compile(r"\b(?:sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|gho_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16})\b")


def is_secret_env_name(name: str) -> bool:
    upper = name.upper()
    return any(pat in upper for pat in SECRET_ENV_PATTERNS)


def redact_command(command: str) -> tuple[str, int]:
    """Scrub inline API keys, tokens, passwords, and credentials from a shell command."""
    count = 0

    def _sub_flag(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        flag = match.group(1)
        sep = "=" if "=" in match.group(0).split(flag, 1)[1][:2] else " "
        return f"{flag}{sep}[REDACTED]"

    def _sub_env(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return f"{match.group(1)}=[REDACTED]"

    def _sub_bearer(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return f"{match.group(1)} [REDACTED]"

    def _sub_url(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return f"{match.group(1)}[REDACTED]@"

    def _sub_token(_match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return "[REDACTED]"

    redacted = _SECRET_FLAG_RE.sub(_sub_flag, command)
    redacted = _ENV_ASSIGN_RE.sub(_sub_env, redacted)
    redacted = _BEARER_RE.sub(_sub_bearer, redacted)
    redacted = _URL_CRED_RE.sub(_sub_url, redacted)
    redacted = _KNOWN_TOKEN_RE.sub(_sub_token, redacted)
    return redacted, count


def _run_git(cwd: Path, args: list[str]) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def capture_git_provenance(cwd: Path) -> GitProvenance:
    """Capture git commit SHA, branch, dirty working-tree files, and diff hash."""
    inside = _run_git(cwd, ["rev-parse", "--is-inside-work-tree"])
    if not inside or inside.returncode != 0 or inside.stdout.strip().lower() != "true":
        return GitProvenance(is_repo=False)

    sha_proc = _run_git(cwd, ["rev-parse", "HEAD"])
    commit_sha = sha_proc.stdout.strip() if sha_proc and sha_proc.returncode == 0 else None

    branch_proc = _run_git(cwd, ["rev-parse", "--abbrev-ref", "HEAD"])
    branch = branch_proc.stdout.strip() if branch_proc and branch_proc.returncode == 0 else None

    status_proc = _run_git(cwd, ["status", "--porcelain"])
    dirty_files: list[str] = []
    if status_proc and status_proc.returncode == 0:
        for line in status_proc.stdout.splitlines():
            if line.strip():
                # Porcelain format: XY <path>
                dirty_files.append(line[3:].strip() if len(line) > 3 else line.strip())

    dirty = len(dirty_files) > 0
    diff_hash: str | None = None
    if dirty:
        h = hashlib.sha256()
        diff_proc = _run_git(cwd, ["diff", "HEAD"])
        if diff_proc and diff_proc.returncode == 0:
            h.update(diff_proc.stdout.encode("utf-8", errors="replace"))
        for rel in sorted(dirty_files):
            h.update(rel.encode("utf-8", errors="replace"))
        diff_hash = h.hexdigest()

    remote_proc = _run_git(cwd, ["remote", "get-url", "origin"])
    remote_url = None
    if remote_proc and remote_proc.returncode == 0:
        raw_remote = remote_proc.stdout.strip()
        remote_url, _ = redact_command(raw_remote)

    return GitProvenance(
        is_repo=True,
        commit_sha=commit_sha,
        branch=branch,
        dirty=dirty,
        dirty_files=dirty_files,
        diff_hash=diff_hash,
        remote_url=remote_url,
    )


def capture_package_snapshot() -> dict[str, str]:
    """Capture installed Python package versions via stdlib importlib.metadata."""
    packages: dict[str, str] = {}
    for dist in importlib.metadata.distributions():
        name = None
        try:
            name = dist.metadata.get("Name")
        except Exception:
            name = None
        if not name:
            continue
        key = str(name).strip().lower()
        ver = str(getattr(dist, "version", "") or "").strip()
        if key:
            packages[key] = ver
    return dict(sorted(packages.items()))


def capture_lockfile_snapshot(cwd: Path) -> dict[str, str]:
    """Hash supported lockfiles at the working directory root, without saving contents."""
    lockfiles: dict[str, str] = {}
    for name in ("environment.yml", "poetry.lock", "uv.lock"):
        path = cwd / name
        if path.is_symlink() or not path.is_file():
            continue
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(65536), b""):
                digest.update(chunk)
        lockfiles[name] = digest.hexdigest()
    return lockfiles


def capture_env_provenance(cwd: Path) -> EnvProvenance:
    """Capture Python, OS/CPU, package lock snapshot, and non-secret env var names."""
    safe_env_names: list[str] = []
    omitted = 0
    for key in sorted(os.environ.keys()):
        if is_secret_env_name(key):
            omitted += 1
        else:
            safe_env_names.append(key)

    return EnvProvenance(
        python_version=platform.python_version(),
        python_implementation=platform.python_implementation(),
        os_name=platform.system(),
        os_release=platform.release(),
        machine=platform.machine(),
        processor=platform.processor() or platform.machine(),
        cpu_count=os.cpu_count() or 1,
        cwd=str(cwd.resolve()),
        packages=capture_package_snapshot(),
        lockfiles=capture_lockfile_snapshot(cwd),
        env_var_names=safe_env_names,
        omitted_secret_env_count=omitted,
    )
