# `repro-receipt.json` Schema (`1.0.0`)

Every captured run produces a self-contained JSON ledger with five top-level sections.

## Top-Level Fields

| Field | Type | Description |
| --- | --- | --- |
| `schema_version` | string | Receipt format version (`"1.0.0"`). |
| `tool_version` | string | Version of Repro Receipt that sealed the file. |
| `receipt_id` | string | Deterministic identifier (`repro-<12-hex>`). |
| `created_at_utc` | string | ISO-8601 UTC timestamp (`YYYY-MM-DDTHH:MM:SSZ`). |
| `git` | object | Commit SHA, branch, dirty flag, dirty file list, `diff_hash`, and redacted `remote_url`. |
| `environment` | object | Python version/implementation, OS/CPU descriptors, `cwd`, sorted `packages` lock from `importlib.metadata`, optional `lockfiles` mapping of root lockfile names to SHA-256 digests (empty when none exist; absent/null in older receipts), non-secret `env_var_names`, and `omitted_secret_env_count`. |
| `execution` | object | Redacted `command`, `redactions_applied`, `seed`, `timeout_seconds`, `exit_code`, `duration_seconds`, `stdout_sha256`, `stderr_sha256`, `stdout_preview`, `stderr_preview`, and `timed_out`. |
| `inputs` | array | List of `ArtifactRecord` objects for declared `--inputs`. |
| `outputs` | array | List of `ArtifactRecord` objects for declared `--outputs`. |
| `notes` | array | Notary advisories (dirty-tree warnings, redactions, missing files). |

## `ArtifactRecord`

| Field | Type | Description |
| --- | --- | --- |
| `path` | string | Normalized POSIX path relative to `cwd`. |
| `role` | string | `"input"` or `"output"`. |
| `exists` | bool | Whether the artifact existed at capture time. |
| `is_dir` | bool | True when hashing a directory tree deterministically. |
| `sha256` | string or null | Streaming SHA-256 hex digest. |
| `size_bytes` | int | Total byte size. |
| `line_count` | int or null | Line count for text files (`null` for binary files). |
| `row_count` | int or null | Data row count for CSV/TSV or entry count for JSON. |
| `numeric_summary` | object | Extracted `named_metrics`, ordered `vector`, and summary statistics (`min`, `max`, `mean`, `numeric_count`) for CSV/TSV/JSON files. |
