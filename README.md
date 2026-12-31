<div align="center">

<img src="assets/logo.png" alt="Repro Receipt logo" width="220" />

# Repro Receipt

*Because "run `train_final_v3.py` and hope" is not an audit trail.*

[![MIT license](https://img.shields.io/badge/license-MIT-287c65)](LICENSE) [![Version 0.1.0](https://img.shields.io/badge/version-0.1.0-4268b2)](#status) [![Platforms](https://img.shields.io/badge/platforms-ChatGPT%20%7C%20Codex%20%7C%20Claude%20%7C%20Antigravity-6957a0)](#platform-packages) [![CI workflow](https://img.shields.io/badge/CI-unittest-3b82f6)](.github/workflows/ci.yml)

</div>

Repro Receipt (`repro` in the terminal, `/repro` in supported hosts) acts as a skeptical lab notary for experiments and build runs. You give it an explicit command plus your declared inputs, outputs, and random seed. It records git commit state, Python and package versions, hardware descriptors, and streaming SHA-256 digests into `repro-receipt.json`, then verifies future runs on disk or via a bounded `--rerun`.

## Why it matters and who benefits

Results from an experiment often stop matching a month after submission. A dataset row gets edited, an uncommitted patch stays out of git history, a dependency upgrades silently, or a floating-point run shifts by `1e-6`. Without a signed provenance record, debugging why `metrics.json` changed turns into guesswork.

- **Researchers and lab teams** attach a verifiable `repro-receipt.json` and `VERIFY.md` to papers, ablations, and benchmark tables instead of relying on memory.
- **ML engineers and developers** catch mutated datasets, dirty working trees, environment drift, and accidental secret leaks before sharing results or merging code.
- **Students and reviewers** reproduce reported metrics with one command (`repro verify --rerun`), inspect exact SHA-256 mismatches, and export a clean `.zip` bundle with sensitive files stripped out.
- **Everyday technical users** open a single-file dark-mode HTML **Cryptographic Reproducibility Receipt** offline to inspect every digest, environment lock, and verification command in one place.

## How it works

![Quick overview of the Repro Receipt capture, verify, diff, and bundle workflow](assets/overview.png)

## See it run

![Repro Receipt terminal walkthrough and HTML receipt preview](assets/demo.gif)

[Read the full recorded command transcript](assets/demo-transcript.txt)

## Platform packages

| Platform | Skill location | Invocation |
| --- | --- | --- |
| Claude | `skills/repro/SKILL.md` with `.claude-plugin/plugin.json` | `/repro-receipt:repro` where plugin skills are supported |
| Antigravity | `skills/repro/SKILL.md` with `plugin.json` | `/repro` where skill slash commands are supported |
| ChatGPT / Codex | `skills/repro-receipt/SKILL.md` with `plugin.json` | Mention `Repro Receipt` or `$repro` with your command and files |
| GitHub / CLI | `repro-receipt/SKILL.md` with runtime, launchers, and tests | Run `repro --help` locally or load the skill in a compatible host |

All scripts, reference guides, config templates, and diagram assets ship inside this single repository. The core engine requires Python 3.10 or newer and uses zero third-party runtime packages.

## Install from GitHub or direct download

One repository supports **Claude**, **Antigravity**, **ChatGPT / Codex**, and local CLI use.

```shell
# Claude (run inside Claude)
/plugin marketplace add himanshu5trpth/repro-receipt
/plugin install repro-receipt@repro-receipt-marketplace

# Antigravity (Windows PowerShell)
git clone https://github.com/himanshu5trpth/repro-receipt.git "$HOME\.gemini\config\plugins\repro-receipt"

# Antigravity (macOS / Linux)
git clone https://github.com/himanshu5trpth/repro-receipt.git ~/.gemini/config/plugins/repro-receipt

# ChatGPT / Codex (Windows PowerShell)
git clone https://github.com/himanshu5trpth/repro-receipt.git "$HOME\.codex\skills\repro-receipt"

# Local CLI install via pip
git clone https://github.com/himanshu5trpth/repro-receipt.git
cd repro-receipt
python -m pip install .
repro --help

# Direct ZIP download
curl -L -o repro-receipt.zip https://github.com/himanshu5trpth/repro-receipt/archive/refs/heads/main.zip
```

After extracting the ZIP archive, run `python repro-receipt/scripts/repro.py --help`, call `repro.cmd` on Windows, or run `sh ./repro` on macOS and Linux. You can also copy the portable skill into any project workspace with `repro install-host <claude|antigravity|codex|cursor> --workspace /path/to/repo`.

## Quick start

Run the offline deterministic ridge regression showcase first to inspect a complete capture, rerun verification, and HTML receipt:

```shell
repro --version
repro doctor
repro demo
repro demo --format html --output receipt.html
```

Capture and verify your own explicit command:

```shell
repro capture \
  --cmd "python train.py --seed 42" \
  --inputs data/train.csv \
  --outputs metrics.json predictions.csv \
  --seed 42 \
  --timeout 120 \
  --receipt repro-receipt.json

repro verify --receipt repro-receipt.json --rerun --rtol 1e-5 --atol 1e-8
repro diff run_a/repro-receipt.json run_b/repro-receipt.json
repro bundle --receipt repro-receipt.json --bundle-out repro-bundle.zip
repro ci-template --output .github/workflows/repro-verify.yml
```

## Detailed workflow

![Full component architecture showing provenance capture, streaming SHA-256 hasher, bounded runner, 9-verdict verifier, safe bundler, and HTML receipt](assets/architecture.png)

1. **Provenance and secret redaction (`provenance.py`).** Before running your command, Repro Receipt reads the current git commit SHA, branch, dirty working-tree file list, and a SHA-256 hash of `git diff HEAD`. It locks the Python version, OS and CPU descriptors, and installed package versions from `importlib.metadata`. It also captures SHA-256 digests (not contents) of regular `uv.lock`, `poetry.lock`, and `environment.yml` files in the working directory; added, removed, or modified files trigger `ENV_DRIFT` during verification. Receipts without this snapshot remain verifiable. Any inline secrets in `--cmd` (`--api-key`, `TOKEN=...`, `Bearer ...`, credentialed URLs) are scrubbed to `[REDACTED]`, and secret-named environment variables are omitted from the receipt.
2. **Streaming artifact hashing (`artifact_hasher.py`).** Declared `--inputs` and `--outputs` are hashed in 64 KB streaming chunks via SHA-256 alongside byte sizes and line or row counts. For `.csv`, `.tsv`, and `.json` files, Repro Receipt also extracts ordered numeric vectors and named metric maps so verification can check bounded numeric drift when exact bytes shift.
3. **Explicit bounded capture (`run_capture.py`).** Repro Receipt never guesses which script in a repository to run. It executes only the explicit `--cmd` you supply under `--timeout`, hashes stdout and stderr, and seals everything into `repro-receipt.json`.
4. **Disk and rerun verification (`rerun_verifier.py`).** Running `repro verify` checks recorded execution status, input SHA-256 digests, git state, environment package locks, and output hashes. Adding `--rerun` re-executes the recorded command within `--timeout`. If output hashes differ due to non-numeric timestamps or tiny float noise while numeric metrics remain inside `--rtol` and `--atol`, the verifier returns `VERIFIED_WITHIN_TOLERANCE` instead of rejecting the run.
5. **Diff, safe bundling, and offline HTML receipt (`safe_bundler.py`, `reporters.py`).** `repro diff` compares two receipts across git, packages, commands, inputs, and outputs. It reports added, removed, and changed lockfiles when both receipts contain a lockfile snapshot; legacy receipts without one are left comparable. `repro bundle` exports an allowlisted `.zip` archive containing `repro-receipt.json`, `VERIFY.md`, a GitHub Actions workflow, and non-sensitive declared files while hard-blocking `.env*`, `*.pem`, `*.key`, `*secret*`, `*credentials*`, and oversized data unless explicitly allowlisted.

## Verification verdicts

| Verdict | Exit code | Meaning |
| --- | ---: | --- |
| `VERIFIED_EXACT` | 0 | Inputs, outputs, git state, and locked packages match byte-for-byte |
| `VERIFIED_WITHIN_TOLERANCE` | 0 | Output SHA-256 shifted, numeric summaries match within `--rtol` and `--atol` |
| `INPUT_MISMATCH` | 1 | One or more declared inputs are missing or changed SHA-256 |
| `OUTPUT_MISMATCH` | 1 | Outputs are missing, non-numeric outputs shifted, or numeric deltas exceed tolerance |
| `DIRTY_GIT_STATE` | 1 | Uncommitted changes or git commit drift detected without `--allow-dirty` |
| `ENV_DRIFT` | 1 | Python version, OS, locked package versions, or captured lockfiles drifted from the receipt |
| `RUN_FAILED` | 1 | Original capture or `--rerun` command exited non-zero or timed out |
| `NOT_RUN` | 1 | Receipt has no completed execution (`exit_code` is null) |
| `UNKNOWN` | 1 | Receipt file is missing, unreadable, or malformed |

## Commands and options

| Command | Purpose |
| --- | --- |
| `repro capture --cmd ...` | Execute an explicit command and write `repro-receipt.json` |
| `repro verify --receipt FILE` | Verify a receipt on disk or re-run with `--rerun` |
| `repro diff A.json B.json` | Compare provenance, packages, inputs, and outputs across two receipts |
| `repro bundle --receipt FILE` | Export an allowlisted `.zip` verification bundle while blocking secrets |
| `repro ci-template` | Generate `.github/workflows/repro-verify.yml` for GitHub Actions |
| `repro demo` | Run an offline showcase on `examples/deterministic-experiment` |
| `repro install-host HOST --workspace DIR` | Copy the portable `/repro` skill into `claude`, `antigravity`, `codex`, or `cursor` |
| `repro doctor` | Check Python runtime, git, demo fixture, and optional Edge browser |

Supported flags:

- `--cmd CMD`, `--inputs PATH...`, `--outputs PATH...`, `--seed VALUE`, `--timeout SECONDS`: Explicit command, artifact declarations, seed, and bounded runtime limit for `capture`.
- `--receipt FILE`, `--rerun`, `--rtol FLOAT`, `--atol FLOAT`, `--allow-dirty`, `--ignore-env-drift`: Receipt target, bounded rerun, numeric tolerance (`1e-5` / `1e-8` defaults), and strictness overrides.
- `--bundle-out FILE`, `--allowlist PATH...`, `--max-file-mb FLOAT`: Bundle destination and explicit size/path allowlist overrides.
- `--config FILE`, `--output FILE`, `--format {terminal,json,markdown,html}`, `--verbose`, `--quiet`, `--dry-run`, `--help`, `--version`: Shared configuration, report destination, output format, verbosity, dry-run preview, and CLI metadata.

### Sharing lockfile provenance in a bundle

The receipt stores only lockfile names and digests. Lockfiles are not automatically added to a bundle.
Review their contents for credentials or private URLs before sharing. Include reviewed files explicitly,
for example:

```sh
repro bundle --receipt repro-receipt.json --bundle-out repro-bundle.zip --allowlist uv.lock
```

If recorded lockfiles are absent from an extracted bundle, verification reports `ENV_DRIFT`.
Supply the original, reviewed lockfiles before verifying. Existing bundling rules still apply.

### Ignoring transient files in directory hashes

When an input or output is a directory, `repro` hashes every file under it. To keep cache files such as `.DS_Store` or `__pycache__/` from causing false mismatches, add a `.reproignore` file in the working directory with one glob pattern per line (blank lines and `#` comments are skipped):

```text
# transient files
.DS_Store
__pycache__/
*.pyc
cache/tmp
```

A pattern without `/` matches any file or folder name inside the hashed directory; a pattern with `/` matches a path relative to it. Matching uses `fnmatch` and is case-sensitive on every OS. Patterns apply only to directory artifacts, never to a file you declare directly. `capture` records the active patterns in the receipt's `notes`, and `verify` re-hashes directories with those recorded patterns, warning if `.reproignore` has changed since.

## Testing

Run the standard-library test suite from the repository root:

```shell
python -m unittest discover -s tests -v
```

## Status

Version 0.1.0 is verified with `unittest` on Python 3.10+ with zero third-party runtime dependencies. A GitHub Actions CI matrix (`3.10`, `3.11`, `3.12`) is configured in `.github/workflows/ci.yml`.

## License

MIT. Copyright (c) 2026 Himanshu Tripathi.
