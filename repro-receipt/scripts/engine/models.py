"""Data models and status constants for Repro Receipt (`repro`)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

PROJECT_NAME = "Repro Receipt"
ALIAS = "repro"
VERSION = "0.1.0"
SCHEMA_VERSION = "1.0.0"

# Canonical verification verdicts
VERIFIED_EXACT = "VERIFIED_EXACT"
VERIFIED_WITHIN_TOLERANCE = "VERIFIED_WITHIN_TOLERANCE"
INPUT_MISMATCH = "INPUT_MISMATCH"
OUTPUT_MISMATCH = "OUTPUT_MISMATCH"
ENV_DRIFT = "ENV_DRIFT"
DIRTY_GIT_STATE = "DIRTY_GIT_STATE"
RUN_FAILED = "RUN_FAILED"
NOT_RUN = "NOT_RUN"
UNKNOWN = "UNKNOWN"

PASSING_STATUSES = {VERIFIED_EXACT, VERIFIED_WITHIN_TOLERANCE}

NOTARY_QUIPS: dict[str, str] = {
    VERIFIED_EXACT: "Notarized. Every byte, digest, and git SHA matches the original ledger. I almost believe you.",
    VERIFIED_WITHIN_TOLERANCE: "Conditionally notarized. Bytes shifted (timestamps or float dust), but numeric metrics stayed inside tolerance.",
    INPUT_MISMATCH: "Objection. The input files mutated after the receipt was signed. Same code on different data is a different experiment.",
    OUTPUT_MISMATCH: "Rejected. Output digests diverged outside numeric tolerance. `train_final_v3.py` is telling tall tales.",
    DIRTY_GIT_STATE: "Uncommitted edits detected in the working tree. A dirty repo makes your git SHA a work of fiction.",
    ENV_DRIFT: "Environment drift detected. Python or installed package versions no longer match the locked snapshot.",
    RUN_FAILED: "Execution failed before the ink dried. Non-zero exit code or timeout recorded.",
    NOT_RUN: "Receipt carries no completed execution record. A notarized blank page proves nothing.",
    UNKNOWN: "Receipt state is malformed or unverifiable. The notary refuses to sign.",
}


@dataclass
class ArtifactRecord:
    path: str
    role: str  # "input" or "output"
    exists: bool
    is_dir: bool = False
    sha256: str | None = None
    size_bytes: int = 0
    line_count: int | None = None
    row_count: int | None = None
    numeric_summary: dict[str, Any] = field(default_factory=dict)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ArtifactRecord":
        return cls(
            path=str(data.get("path", "")),
            role=str(data.get("role", "input")),
            exists=bool(data.get("exists", False)),
            is_dir=bool(data.get("is_dir", False)),
            sha256=data.get("sha256"),
            size_bytes=int(data.get("size_bytes", 0)),
            line_count=data.get("line_count"),
            row_count=data.get("row_count"),
            numeric_summary=dict(data.get("numeric_summary") or {}),
            error=data.get("error"),
        )


@dataclass
class GitProvenance:
    is_repo: bool
    commit_sha: str | None = None
    branch: str | None = None
    dirty: bool = False
    dirty_files: list[str] = field(default_factory=list)
    diff_hash: str | None = None
    remote_url: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "GitProvenance":
        return cls(
            is_repo=bool(data.get("is_repo", False)),
            commit_sha=data.get("commit_sha"),
            branch=data.get("branch"),
            dirty=bool(data.get("dirty", False)),
            dirty_files=list(data.get("dirty_files") or []),
            diff_hash=data.get("diff_hash"),
            remote_url=data.get("remote_url"),
        )


@dataclass
class EnvProvenance:
    python_version: str
    python_implementation: str
    os_name: str
    os_release: str
    machine: str
    processor: str
    cpu_count: int
    cwd: str
    packages: dict[str, str] = field(default_factory=dict)
    env_var_names: list[str] = field(default_factory=list)
    omitted_secret_env_count: int = 0
    lockfiles: dict[str, str] | None = None  # None for receipts without a snapshot

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "EnvProvenance":
        return cls(
            python_version=str(data.get("python_version", "")),
            python_implementation=str(data.get("python_implementation", "")),
            os_name=str(data.get("os_name", "")),
            os_release=str(data.get("os_release", "")),
            machine=str(data.get("machine", "")),
            processor=str(data.get("processor", "")),
            cpu_count=int(data.get("cpu_count", 0)),
            cwd=str(data.get("cwd", "")),
            packages={str(k): str(v) for k, v in (data.get("packages") or {}).items()},
            env_var_names=list(data.get("env_var_names") or []),
            omitted_secret_env_count=int(data.get("omitted_secret_env_count", 0)),
            lockfiles=(
                {str(k): str(v) for k, v in data["lockfiles"].items()}
                if data.get("lockfiles") is not None else None
            ),
        )


@dataclass
class CommandExecution:
    command: str
    redactions_applied: int = 0
    seed: int | str | None = None
    timeout_seconds: float | None = None
    exit_code: int | None = None
    duration_seconds: float = 0.0
    stdout_sha256: str | None = None
    stderr_sha256: str | None = None
    stdout_preview: str = ""
    stderr_preview: str = ""
    timed_out: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CommandExecution":
        return cls(
            command=str(data.get("command", "")),
            redactions_applied=int(data.get("redactions_applied", 0)),
            seed=data.get("seed"),
            timeout_seconds=data.get("timeout_seconds"),
            exit_code=data.get("exit_code"),
            duration_seconds=float(data.get("duration_seconds", 0.0)),
            stdout_sha256=data.get("stdout_sha256"),
            stderr_sha256=data.get("stderr_sha256"),
            stdout_preview=str(data.get("stdout_preview", "")),
            stderr_preview=str(data.get("stderr_preview", "")),
            timed_out=bool(data.get("timed_out", False)),
        )


@dataclass
class Receipt:
    schema_version: str
    tool_version: str
    receipt_id: str
    created_at_utc: str
    git: GitProvenance
    environment: EnvProvenance
    execution: CommandExecution
    inputs: list[ArtifactRecord] = field(default_factory=list)
    outputs: list[ArtifactRecord] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "tool_version": self.tool_version,
            "receipt_id": self.receipt_id,
            "created_at_utc": self.created_at_utc,
            "git": self.git.to_dict(),
            "environment": self.environment.to_dict(),
            "execution": self.execution.to_dict(),
            "inputs": [a.to_dict() for a in self.inputs],
            "outputs": [a.to_dict() for a in self.outputs],
            "notes": list(self.notes),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Receipt":
        return cls(
            schema_version=str(data.get("schema_version", SCHEMA_VERSION)),
            tool_version=str(data.get("tool_version", VERSION)),
            receipt_id=str(data.get("receipt_id", "")),
            created_at_utc=str(data.get("created_at_utc", "")),
            git=GitProvenance.from_dict(data.get("git") or {}),
            environment=EnvProvenance.from_dict(data.get("environment") or {}),
            execution=CommandExecution.from_dict(data.get("execution") or {}),
            inputs=[ArtifactRecord.from_dict(item) for item in (data.get("inputs") or [])],
            outputs=[ArtifactRecord.from_dict(item) for item in (data.get("outputs") or [])],
            notes=list(data.get("notes") or []),
        )


@dataclass
class VerificationCheck:
    name: str
    status: str  # PASS, WARN, FAIL, SKIP
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class VerificationResult:
    status: str
    notary_quip: str
    receipt_path: str
    receipt_id: str
    rerun_executed: bool
    timestamp_utc: str
    rtol: float
    atol: float
    checks: list[VerificationCheck] = field(default_factory=list)
    input_diffs: list[dict[str, Any]] = field(default_factory=list)
    output_diffs: list[dict[str, Any]] = field(default_factory=list)
    env_diffs: list[dict[str, Any]] = field(default_factory=list)
    git_diffs: list[dict[str, Any]] = field(default_factory=list)
    rerun_execution: CommandExecution | None = None
    receipt: Receipt | None = None

    @property
    def passed(self) -> bool:
        return self.status in PASSING_STATUSES

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "passed": self.passed,
            "notary_quip": self.notary_quip,
            "receipt_path": self.receipt_path,
            "receipt_id": self.receipt_id,
            "rerun_executed": self.rerun_executed,
            "timestamp_utc": self.timestamp_utc,
            "rtol": self.rtol,
            "atol": self.atol,
            "checks": [c.to_dict() for c in self.checks],
            "input_diffs": list(self.input_diffs),
            "output_diffs": list(self.output_diffs),
            "env_diffs": list(self.env_diffs),
            "git_diffs": list(self.git_diffs),
            "rerun_execution": self.rerun_execution.to_dict() if self.rerun_execution else None,
            "receipt": self.receipt.to_dict() if self.receipt else None,
        }


@dataclass
class ReceiptDiff:
    receipt_a: str
    receipt_b: str
    identical: bool
    summary: str
    git_changes: list[dict[str, Any]] = field(default_factory=list)
    env_changes: list[dict[str, Any]] = field(default_factory=list)
    execution_changes: list[dict[str, Any]] = field(default_factory=list)
    input_changes: list[dict[str, Any]] = field(default_factory=list)
    output_changes: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
