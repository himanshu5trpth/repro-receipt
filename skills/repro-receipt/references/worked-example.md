# Worked Example: Deterministic Ridge Experiment

This walkthrough uses the bundled `examples/deterministic-experiment` fixture.

## 1. Capture the Baseline Receipt

```shell
repro capture \
  --cwd examples/deterministic-experiment \
  --cmd "python run_ridge.py --input data/features.csv --out-metrics metrics.json --out-preds predictions.csv --seed 42" \
  --inputs data/features.csv \
  --outputs metrics.json predictions.csv \
  --seed 42 \
  --timeout 60 \
  --receipt repro-receipt.json
```

## 2. Verify with Bounded Rerun

```shell
repro verify --receipt examples/deterministic-experiment/repro-receipt.json --rerun --allow-dirty
```

Expected output:

```text
Verdict:    [VERIFIED_EXACT]
Notary:     Notarized. Every byte, digest, and git SHA matches the original ledger. I almost believe you.
```

## 3. Export a Reviewer Bundle and HTML Receipt

```shell
repro verify --receipt examples/deterministic-experiment/repro-receipt.json --allow-dirty --format html --output receipt.html
repro bundle --receipt examples/deterministic-experiment/repro-receipt.json --bundle-out repro-bundle.zip
```
