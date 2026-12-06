# Nondeterminism and Tolerance Guide

Byte-for-byte SHA-256 equality (`VERIFIED_EXACT`) is the gold standard, yet real scientific and ML runs sometimes shift a few bytes without altering the scientific conclusion.

## When `VERIFIED_WITHIN_TOLERANCE` Applies

`repro verify` checks exact SHA-256 digests first. When an output file hash differs, Repro Receipt compares `numeric_summary` (`named_metrics` or numeric `vector`) using:

```text
|actual - expected| <= atol + rtol * |expected|
```

Defaults: `--rtol 1e-5` and `--atol 1e-8`.

Common legitimate causes of `VERIFIED_WITHIN_TOLERANCE`:
1. **Timestamp metadata strings** inside JSON outputs (string fields are excluded from numeric vectors while changing the file SHA-256).
2. **Floating-point accumulation order** across CPU architectures, BLAS threads, or Python minor versions.
3. **JSON key formatting or whitespace changes** that leave numeric values identical.

## When Tolerance Does NOT Rescue a Run

- **Inputs changed**: Any input SHA-256 drift yields `INPUT_MISMATCH` immediately.
- **Missing outputs or changed metric keys**: Yields `OUTPUT_MISMATCH`.
- **Non-numeric outputs** (images, text logs, pickled weights with no numeric JSON/CSV summary): Must match SHA-256 exactly.
- **Numeric delta exceeds tolerance**: Yields `OUTPUT_MISMATCH` with the first failing keys and exact deltas.
- **Uncommitted code or drifted dependencies**: Yields `DIRTY_GIT_STATE` (unless `--allow-dirty`) or `ENV_DRIFT`.
