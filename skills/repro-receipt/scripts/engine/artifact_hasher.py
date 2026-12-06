"""Streaming SHA-256 hashing, line/row counting, and CSV/JSON numeric vector summaries."""

from __future__ import annotations

import csv
import hashlib
import json
import math
from pathlib import Path
from typing import Any

from .models import ArtifactRecord

CHUNK_SIZE = 65536


def normalize_artifact_path(path_str: str, cwd: Path) -> tuple[str, Path]:
    """Return a clean POSIX path label (relative to cwd if inside cwd) and resolved Path."""
    raw = Path(path_str)
    resolved = raw.resolve() if raw.is_absolute() else (cwd / raw).resolve()
    try:
        rel = resolved.relative_to(cwd.resolve()).as_posix()
        return rel, resolved
    except ValueError:
        return path_str.replace("\\", "/"), resolved


def _stream_file_hash_and_lines(path: Path) -> tuple[str, int, int | None]:
    h = hashlib.sha256()
    size = 0
    newlines = 0
    is_binary = False
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(CHUNK_SIZE)
            if not chunk:
                break
            h.update(chunk)
            size += len(chunk)
            if not is_binary and b"\x00" in chunk:
                is_binary = True
            if not is_binary:
                newlines += chunk.count(b"\n")
    line_count: int | None = None
    if not is_binary:
        if size == 0:
            line_count = 0
        else:
            # Count final line if file does not end with newline
            with path.open("rb") as fh:
                fh.seek(-1, 2)
                last = fh.read(1)
            line_count = newlines + (0 if last == b"\n" else 1)
    return h.hexdigest(), size, line_count


def _parse_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        val = float(value)
        return val if math.isfinite(val) else None
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        try:
            val = float(stripped)
            return val if math.isfinite(val) else None
        except ValueError:
            return None
    return None


def _summarize_csv(path: Path, delimiter: str = ",") -> tuple[int, dict[str, Any]]:
    named_metrics: dict[str, float] = {}
    columns: dict[str, list[float]] = {}
    row_count = 0

    with path.open("r", encoding="utf-8", errors="replace", newline="") as fh:
        reader = csv.reader(fh, delimiter=delimiter)
        rows = list(reader)

    if not rows:
        return 0, {}

    header = rows[0]
    data_rows = rows[1:]
    row_count = len(data_rows)

    for r_idx, row in enumerate(data_rows):
        for c_idx, cell in enumerate(row):
            num = _parse_float(cell)
            if num is not None:
                col_name = header[c_idx].strip() if c_idx < len(header) and header[c_idx].strip() else f"col_{c_idx}"
                columns.setdefault(col_name, []).append(num)
                named_metrics[f"row[{r_idx}].{col_name}"] = num

    if not columns:
        return row_count, {}

    col_stats: dict[str, dict[str, float | int]] = {}
    vector: list[float] = []
    for col_name, vals in columns.items():
        col_stats[col_name] = {
            "count": len(vals),
            "min": min(vals),
            "max": max(vals),
            "mean": sum(vals) / len(vals),
        }
        vector.extend(vals)

    return row_count, {
        "format": "csv",
        "numeric_count": len(vector),
        "columns": col_stats,
        "named_metrics": named_metrics,
        "vector": vector,
    }


def _collect_json_numbers(obj: Any, prefix: str, out: dict[str, float]) -> None:
    if isinstance(obj, dict):
        for k in sorted(obj.keys(), key=str):
            key = f"{prefix}.{k}" if prefix else str(k)
            _collect_json_numbers(obj[k], key, out)
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            key = f"{prefix}[{idx}]"
            _collect_json_numbers(item, key, out)
    else:
        num = _parse_float(obj)
        if num is not None and not isinstance(obj, str):
            out[prefix or "root"] = num


def _summarize_json(path: Path) -> tuple[int | None, dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, {}

    row_count: int | None = len(data) if isinstance(data, list) else (len(data) if isinstance(data, dict) else 1)
    named_metrics: dict[str, float] = {}
    _collect_json_numbers(data, "", named_metrics)
    if not named_metrics:
        return row_count, {}

    vector = list(named_metrics.values())
    return row_count, {
        "format": "json",
        "numeric_count": len(vector),
        "min": min(vector),
        "max": max(vector),
        "mean": sum(vector) / len(vector),
        "named_metrics": named_metrics,
        "vector": vector,
    }


def hash_artifact(path_str: str, role: str, cwd: Path) -> ArtifactRecord:
    """Hash an input or output file/directory with streaming SHA-256 and structural metadata."""
    label, resolved = normalize_artifact_path(path_str, cwd)
    if not resolved.exists():
        return ArtifactRecord(
            path=label,
            role=role,
            exists=False,
            error=f"Artifact not found: {label}",
        )

    if resolved.is_dir():
        h = hashlib.sha256()
        total_size = 0
        file_count = 0
        for item in sorted(p for p in resolved.rglob("*") if p.is_file()):
            rel = item.relative_to(resolved).as_posix()
            fhash, fsize, _ = _stream_file_hash_and_lines(item)
            h.update(f"{rel}:{fhash}:{fsize}\n".encode("utf-8"))
            total_size += fsize
            file_count += 1
        return ArtifactRecord(
            path=label,
            role=role,
            exists=True,
            is_dir=True,
            sha256=h.hexdigest(),
            size_bytes=total_size,
            row_count=file_count,
        )

    sha256, size_bytes, line_count = _stream_file_hash_and_lines(resolved)
    ext = resolved.suffix.lower()
    row_count: int | None = None
    numeric_summary: dict[str, Any] = {}

    if ext == ".csv":
        try:
            row_count, numeric_summary = _summarize_csv(resolved, delimiter=",")
        except Exception:
            row_count, numeric_summary = None, {}
    elif ext == ".tsv":
        try:
            row_count, numeric_summary = _summarize_csv(resolved, delimiter="\t")
        except Exception:
            row_count, numeric_summary = None, {}
    elif ext == ".json":
        row_count, numeric_summary = _summarize_json(resolved)

    return ArtifactRecord(
        path=label,
        role=role,
        exists=True,
        is_dir=False,
        sha256=sha256,
        size_bytes=size_bytes,
        line_count=line_count,
        row_count=row_count,
        numeric_summary=numeric_summary,
    )
