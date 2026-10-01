"""Chronological expanding-window evaluation for the ARES anomaly experiment."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import Any, Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.run_anomaly_experiment import (  # noqa: E402
    Candidate, EPOCHS, LEARNING_RATE, SEED, autoencoder_errors, distribution,
    evaluate, load_candidates, load_degraded, mean_baseline_errors,
    normalized_vectors, sha256, train_autoencoder, training_threshold,
    _write_json,
)
from services.anomaly_service.normalization import DetectorNormalization  # noqa: E402
from services.anomaly_service.schemas import FEATURE_ORDER  # noqa: E402


def expanding_folds(rows: Sequence[Candidate], max_folds: int = 3) -> list[tuple[list[Candidate], list[Candidate]]]:
    """Make contiguous validation blocks after an initial chronological train window."""
    if max_folds < 1:
        raise ValueError("max_folds must be positive")
    ordered = sorted(rows, key=lambda row: (row.timestamp, row.source, row.line_number))
    initial = len(ordered) // 2
    remaining = len(ordered) - initial
    fold_count = min(max_folds, remaining)
    if initial < 2 or fold_count < 1:
        raise ValueError("at least four normal candidates are required to construct chronological folds")
    # Each validation observation appears once; each later fold adds all prior rows to training.
    base, extra = divmod(remaining, fold_count)
    result = []
    start = initial
    for index in range(fold_count):
        size = base + (1 if index < extra else 0)
        end = start + size
        result.append((ordered[:start], ordered[start:end]))
        start = end
    return result


def _method_result(train_errors: list[float], normal_errors: list[float], degraded_errors: list[float]) -> dict[str, Any]:
    result = evaluate(training_threshold(train_errors), normal_errors, degraded_errors)
    result["training_errors"] = distribution(train_errors)
    result["validation_normal_errors"] = result.pop("held_out_normal")
    return result


def run_backtest(candidate_path: Path, telemetry_paths: Sequence[Path]) -> dict[str, Any]:
    candidates = load_candidates(candidate_path)
    degraded = load_degraded(telemetry_paths)
    folds = expanding_folds(candidates)
    records = []
    for index, (train_rows, validation_rows) in enumerate(folds, 1):
        normalization = DetectorNormalization.fit_normal_vectors(row.raw for row in train_rows)
        train = normalized_vectors(train_rows, normalization)
        validation = normalized_vectors(validation_rows, normalization)
        degraded_vectors = normalized_vectors(degraded, normalization)

        model = train_autoencoder(train)
        ae = _method_result(autoencoder_errors(model, train), autoencoder_errors(model, validation), autoencoder_errors(model, degraded_vectors))
        baseline = _method_result(
            mean_baseline_errors(train, train),
            mean_baseline_errors(train, validation),
            mean_baseline_errors(train, degraded_vectors),
        )
        records.append({
            "fold": index,
            "boundaries": {
                "training_rows": len(train_rows), "validation_rows": len(validation_rows),
                "training_start_utc": train_rows[0].timestamp.isoformat(),
                "training_end_utc": train_rows[-1].timestamp.isoformat(),
                "validation_start_utc": validation_rows[0].timestamp.isoformat(),
                "validation_end_utc": validation_rows[-1].timestamp.isoformat(),
            },
            "normalization": normalization.to_dict(),
            "autoencoder": ae,
            "mean_baseline": baseline,
        })

    methods = {}
    for name in ("autoencoder", "mean_baseline"):
        counts = {key: sum(fold[name][key] for fold in records) for key in
                  ("false_positives", "false_negatives", "true_positives", "true_negatives")}
        tp, fp, fn = counts["true_positives"], counts["false_positives"], counts["false_negatives"]
        methods[name] = {
            **counts,
            "precision": tp / (tp + fp) if tp + fp else None,
            "recall": tp / (tp + fn) if tp + fn else None,
            "validation_normal_count": sum(fold[name]["validation_normal_errors"]["n"] for fold in records),
            "degraded_count": sum(fold[name]["degraded"]["n"] for fold in records),
        }

    sources = {
        candidate_path.resolve(),
        *(Path(row.source) for row in candidates + degraded),
        *(path.resolve() for path in telemetry_paths),
    }
    return {
        "experiment": "ARES Phase 0.12 chronological anomaly backtest",
        "candidate_path": candidate_path.resolve().as_posix(),
        "source_inputs": [{"path": path.as_posix(), "sha256": sha256(path)}
                          for path in sorted(sources, key=lambda item: item.as_posix())],
        "feature_order": list(FEATURE_ORDER),
        "architecture": [2, 4, 1, 4, 2],
        "training": {"seed": SEED, "epochs": EPOCHS, "optimizer": "Adam",
                     "learning_rate": LEARNING_RATE, "loss": "mean squared error",
                     "batching": "full batch", "device": "CPU"},
        "threshold_rule": "training reconstruction error mean + 3 x population SD",
        "folds": records,
        "aggregate": methods,
    }


def render_markdown(result: dict[str, Any]) -> str:
    lines = ["# ARES Phase 0.12 - Chronological Anomaly Backtesting", "",
             "> Evaluation evidence only. The live detector remains not ready.", "",
             "| Fold | Train n | Validation n | Method | Train error mean [min, max] | Threshold | Validation normal mean [min, max] | Degraded mean [min, max] | FP | FN | TP | TN | Precision | Recall |",
             "|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    def fmt(value: dict[str, Any]) -> str:
        return "n/a" if value["n"] == 0 else f"{value['mean']:.6g} [{value['min']:.6g}, {value['max']:.6g}]"
    for fold in result["folds"]:
        for key, label in (("autoencoder", "Autoencoder"), ("mean_baseline", "Mean-vector baseline")):
            row = fold[key]
            precision = "undefined" if row["precision"] is None else f"{row['precision']:.4f}"
            recall = "undefined" if row["recall"] is None else f"{row['recall']:.4f}"
            lines.append(f"| {fold['fold']} | {fold['boundaries']['training_rows']} | {fold['boundaries']['validation_rows']} | {label} | {fmt(row['training_errors'])} | {row['threshold']:.6g} | {fmt(row['validation_normal_errors'])} | {fmt(row['degraded'])} | {row['false_positives']} | {row['false_negatives']} | {row['true_positives']} | {row['true_negatives']} | {precision} | {recall} |")
    lines.extend(["", "## Aggregate counts across folds", "",
                  "| Method | Validation normals | Degraded evaluations | FP | FN | TP | TN | Precision | Recall |",
                  "|---|---:|---:|---:|---:|---:|---:|---:|---:|"])
    for key, label in (("autoencoder", "Autoencoder"), ("mean_baseline", "Mean-vector baseline")):
        row = result["aggregate"][key]
        precision = "undefined" if row["precision"] is None else f"{row['precision']:.4f}"
        recall = "undefined" if row["recall"] is None else f"{row['recall']:.4f}"
        lines.append(f"| {label} | {row['validation_normal_count']} | {row['degraded_count']} | {row['false_positives']} | {row['false_negatives']} | {row['true_positives']} | {row['true_negatives']} | {precision} | {recall} |")
    lines.extend(["", "The autoencoder has not demonstrated an advantage over the trivial baseline on the current small sample.", ""])
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", type=Path, default=PROJECT_ROOT / "data/telemetry/training/normal-candidate.jsonl")
    parser.add_argument("--telemetry", type=Path, nargs="+", default=sorted((PROJECT_ROOT / "data/telemetry").glob("*.jsonl")))
    parser.add_argument("--output-dir", type=Path, default=PROJECT_ROOT / "data/telemetry/training/phase-0.12")
    args = parser.parse_args()
    result = run_backtest(args.candidate, args.telemetry)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    _write_json(args.output_dir / "backtest.json", result)
    (args.output_dir / "backtest.md").write_text(render_markdown(result), encoding="utf-8", newline="\n")
    print(render_markdown(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
