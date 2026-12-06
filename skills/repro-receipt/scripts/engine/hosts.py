"""Install the portable /repro skill into Claude, Antigravity, Codex, or Cursor workspaces."""

from __future__ import annotations

import shutil
from pathlib import Path

HOST_TARGETS = {
    "claude": Path(".claude") / "skills" / "repro",
    "antigravity": Path(".agents") / "skills" / "repro",
    "codex": Path(".codex") / "skills" / "repro",
    "cursor": Path(".cursor") / "skills" / "repro",
}


def find_skill_source() -> Path:
    """Locate bundled skills/repro or raw skill/ directory relative to cwd or package."""
    here = Path(__file__).resolve()
    candidates = [
        Path.cwd() / "skills" / "repro",
        Path.cwd() / "repro-receipt",
    ]
    for parent in here.parents:
        candidates.append(parent / "skills" / "repro")
        candidates.append(parent / "repro-receipt")
        candidates.append(parent / "skill")
    for candidate in candidates:
        if (candidate / "SKILL.md").is_file():
            return candidate
    raise FileNotFoundError("Could not locate bundled skills/repro/SKILL.md.")


def install_for_host(host: str, workspace: Path, dry_run: bool = False) -> Path:
    """Copy skills/repro into the host's skill directory inside workspace."""
    key = host.lower().strip()
    if key not in HOST_TARGETS:
        raise ValueError(f"Unsupported host '{host}'. Choose from: {', '.join(sorted(HOST_TARGETS))}")

    src = find_skill_source()
    dest = workspace.resolve() / HOST_TARGETS[key]
    if not dry_run:
        if dest.exists():
            shutil.rmtree(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))
    return dest
