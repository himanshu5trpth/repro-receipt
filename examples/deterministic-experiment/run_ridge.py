"""Zero-dependency deterministic ridge regression example for Repro Receipt."""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
from pathlib import Path


def solve_linear_system(a: list[list[float]], b: list[float]) -> list[float]:
    """Gaussian elimination with partial pivoting (pure Python stdlib)."""
    n = len(b)
    mat = [row[:] + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(mat[r][col]))
        mat[col], mat[piv] = mat[piv], mat[col]
        diag = mat[col][col]
        if abs(diag) < 1e-12:
            raise ValueError("Singular matrix in ridge solver.")
        for j in range(col, n + 1):
            mat[col][j] /= diag
        for r in range(n):
            if r == col:
                continue
            factor = mat[r][col]
            for j in range(col, n + 1):
                mat[r][j] -= factor * mat[col][j]
    return [mat[i][n] for i in range(n)]


def fit_ridge(
    rows: list[dict[str, str]],
    *,
    alpha: float = 0.1,
    seed: int = 42,
    jitter: float = 0.0,
) -> tuple[dict[str, float], list[dict[str, float | int]]]:
    rng = random.Random(seed)
    indices = list(range(len(rows)))
    # Deterministic seeded shuffle for train/val split
    rng.shuffle(indices)
    split = max(1, int(0.8 * len(indices)))
    train_idx = indices[:split]
    val_idx = indices[split:] or indices[:split]

    def _row_x(r: dict[str, str]) -> list[float]:
        return [1.0, float(r["x1"]), float(r["x2"]), float(r["x3"])]

    x_train = [_row_x(rows[i]) for i in train_idx]
    y_train = [float(rows[i]["y"]) for i in train_idx]

    p = len(x_train[0])
    xtx = [[0.0] * p for _ in range(p)]
    xty = [0.0] * p
    for x, y in zip(x_train, y_train):
        for i in range(p):
            xty[i] += x[i] * y
            for j in range(p):
                xtx[i][j] += x[i] * x[j]
    for i in range(1, p):  # do not penalize intercept
        xtx[i][i] += alpha

    weights = solve_linear_system(xtx, xty)

    preds: list[dict[str, float | int]] = []
    sq_err = 0.0
    abs_err = 0.0
    for i in range(len(rows)):
        x = _row_x(rows[i])
        y_true = float(rows[i]["y"])
        y_hat = sum(w * v for w, v in zip(weights, x))
        if jitter > 0.0:
            y_hat += ((i % 3) - 1) * jitter
        preds.append(
            {
                "sample_id": int(rows[i]["id"]),
                "split": 0 if i in train_idx else 1,
                "y_true": round(y_true, 8),
                "y_pred": round(y_hat, 8),
                "residual": round(y_true - y_hat, 8),
            }
        )

    val_preds = [preds[i] for i in val_idx]
    for item in val_preds:
        err = float(item["y_true"]) - float(item["y_pred"])
        sq_err += err * err
        abs_err += abs(err)

    rmse = math.sqrt(sq_err / len(val_preds))
    mae = abs_err / len(val_preds)
    mean_y = sum(float(p_item["y_true"]) for p_item in val_preds) / len(val_preds)
    ss_tot = sum((float(p_item["y_true"]) - mean_y) ** 2 for p_item in val_preds)
    r2 = 1.0 - (sq_err / ss_tot) if ss_tot > 1e-12 else 1.0

    metrics = {
        "seed": seed,
        "alpha": alpha,
        "train_rows": len(train_idx),
        "val_rows": len(val_idx),
        "rmse": round(rmse, 8),
        "mae": round(mae, 8),
        "r2": round(r2, 8),
        "intercept": round(weights[0], 8),
        "coef_x1": round(weights[1], 8),
        "coef_x2": round(weights[2], 8),
        "coef_x3": round(weights[3], 8),
    }
    return metrics, preds


def main() -> int:
    parser = argparse.ArgumentParser(description="Deterministic pure-Python ridge regression.")
    parser.add_argument("--input", default="data/features.csv", help="Input CSV path.")
    parser.add_argument("--out-metrics", default="metrics.json", help="Output metrics JSON path.")
    parser.add_argument("--out-preds", default="predictions.csv", help="Output predictions CSV path.")
    parser.add_argument("--alpha", type=float, default=0.1, help="L2 regularization strength.")
    parser.add_argument("--seed", type=int, default=42, help="Deterministic split seed.")
    parser.add_argument("--jitter", type=float, default=0.0, help="Optional deterministic numeric perturbation.")
    args = parser.parse_args()

    in_path = Path(args.input)
    with in_path.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))

    metrics, preds = fit_ridge(rows, alpha=args.alpha, seed=args.seed, jitter=args.jitter)

    out_m = Path(args.out_metrics)
    out_m.parent.mkdir(parents=True, exist_ok=True)
    out_m.write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")

    out_p = Path(args.out_preds)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    with out_p.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=["sample_id", "split", "y_true", "y_pred", "residual"])
        writer.writeheader()
        writer.writerows(preds)

    print(f"Ridge fit complete (seed={args.seed}, rmse={metrics['rmse']:.6f}, r2={metrics['r2']:.6f})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
