---
name: repro
description: "Capture cryptographic provenance, input/output SHA-256 digests, and bounded command executions into repro-receipt.json, verify exact or tolerance-bounded reproducibility, diff receipts, and export secret-safe verification bundles. Use when asked to prove an experiment reproduces, generate a reproducibility receipt, verify a run with --rerun, or run /repro."
---

# Repro Receipt (`/repro`)

*Trust SHA-256 digests and git SHAs, not `train_final_v3.py`.*

Repro Receipt acts as a skeptical lab notary. It runs only the exact command you provide, hashes every declared input and output with streaming SHA-256, records git commit, branch, dirty-tree diff hash, Python version, OS/CPU descriptors, `importlib.metadata` package versions, and declared `--seed`, scrubs secrets from recorded commands and environment names, and seals everything into `repro-receipt.json`.

## Short Command and Host Syntax

- **Terminal CLI**: `repro --help` (or `python <skill-dir>/scripts/repro.py --help`)
- **Antigravity**: `/repro`
- **Claude**: `/repro-receipt:repro`
- **ChatGPT / Codex**: Mention `Repro Receipt` or `$repro` with the command and artifacts

## Four-Stage Notary Workflow

### 1. Capture a Sealed Receipt (`capture`)
Run an explicitly user-supplied command with a bounded `--timeout` and hash declared inputs and outputs:

```shell
python <skill-dir>/scripts/repro.py capture \
  --cmd "python run_ridge.py --seed 42" \
  --inputs data/features.csv \
  --outputs metrics.json predictions.csv \
  --seed 42 \
  --timeout 120 \
  --receipt repro-receipt.json
```

Repro Receipt never guesses or runs arbitrary repository scripts without `--cmd`. Inline tokens (`--api-key`, `TOKEN=...`, `Bearer ...`) are scrubbed to `[REDACTED]`, and secret environment variables are omitted.

### 2. Verify on Disk or via Bounded Rerun (`verify`)
Verify artifact integrity on disk, or re-execute the recorded command with `--rerun`:

```shell
python <skill-dir>/scripts/repro.py verify --receipt repro-receipt.json
python <skill-dir>/scripts/repro.py verify --receipt repro-receipt.json --rerun --rtol 1e-5 --atol 1e-8
```

Verdicts:
- `VERIFIED_EXACT`: All inputs, outputs, git state, and locked packages match byte-for-byte.
- `VERIFIED_WITHIN_TOLERANCE`: Output hashes shifted (timestamps or floating-point dust), but numeric metrics match within `--rtol` / `--atol`.
- `INPUT_MISMATCH` / `OUTPUT_MISMATCH`: Missing or mutated artifact digests.
- `DIRTY_GIT_STATE`: Uncommitted repository changes detected (pass `--allow-dirty` only when deliberately waiving).
- `ENV_DRIFT`: Python version, OS, or locked packages diverged.
- `RUN_FAILED` / `NOT_RUN` / `UNKNOWN`: Command failed, timed out, never ran, or receipt is malformed.

### 3. Diff Receipts and Export Safe Bundles (`diff`, `bundle`, `ci-template`)
Compare two runs, export a reviewer-ready `.zip` bundle (hard-blocking `.env*`, `*.pem`, `*.key`, `*secret*`, `*credentials*`, and oversized data), or emit a GitHub Actions workflow:

```shell
python <skill-dir>/scripts/repro.py diff run_a/repro-receipt.json run_b/repro-receipt.json
python <skill-dir>/scripts/repro.py bundle --receipt repro-receipt.json --bundle-out repro-bundle.zip
python <skill-dir>/scripts/repro.py ci-template --output .github/workflows/repro-verify.yml
```

### 4. Inspect Offline HTML Receipt or Demo (`demo`)
Run the bundled zero-dependency deterministic ridge regression showcase:

```shell
python <skill-dir>/scripts/repro.py demo --format html --output receipt.html
```

## Reference Files

- `references/receipt-schema.md`: Full field specification for `repro-receipt.json`.
- `references/nondeterminism-guide.md`: Interpreting `VERIFIED_WITHIN_TOLERANCE`, `--rtol`/`--atol`, and common nondeterminism sources.
- `references/worked-example.md`: Step-by-step walkthrough from `capture` through `verify --rerun` and `bundle`.
