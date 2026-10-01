"""Evaluate ARES anomaly methods across chronological independent telemetry runs."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import Any, Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.run_anomaly_experiment import (  # noqa: E402
    Candidate, EPOCHS, LEARNING_RATE, SEED, _write_json, autoencoder_errors,
    distribution, evaluate, load_candidates, load_degraded, mean_baseline_errors,
    normalized_vectors, sha256, train_autoencoder, training_threshold,
)
from services.anomaly_service.normalization import DetectorNormalization  # noqa: E402
from services.anomaly_service.schemas import FEATURE_ORDER  # noqa: E402


def group_source_runs(rows: Sequence[Candidate]) -> list[tuple[str, list[Candidate]]]:
    """Group by recorded source path and order groups by first normal timestamp."""
    groups: dict[str, list[Candidate]] = {}
    for row in rows:
        groups.setdefault(Path(row.source).as_posix(), []).append(row)
    ordered = []
    for source, group in groups.items():
        group.sort(key=lambda row: (row.timestamp, row.line_number))
        ordered.append((source, group))
    return sorted(ordered, key=lambda item: (item[1][0].timestamp, item[0]))


def walk_forward_folds(
    groups: Sequence[tuple[str, list[Candidate]]],
) -> list[tuple[list[tuple[str, list[Candidate]]], tuple[str, list[Candidate]]]]:
    """Train on all eligible prior groups and validate on each whole later group."""
    if len(groups) < 3:
        raise ValueError(
            f"at least 3 distinct normal source groups are required; found {len(groups)}"
        )
    folds = []
    for index in range(1, len(groups)):
        training_groups = list(groups[:index])
        training_rows = [row for _, group in training_groups for row in group]
        if len(training_rows) < 2:
            continue
        folds.append((training_groups, groups[index]))
    if not folds:
        raise ValueError(
            "no independent-run folds can be constructed: prior source groups "
            "must contain at least two normal rows for normalization"
        )
    return folds


def _method_result(
    train_errors: list[float], normal_errors: list[float], degraded_errors: list[float]
) -> dict[str, Any]:
    result = evaluate(training_threshold(train_errors), normal_errors, degraded_errors)
    result["training_errors"] = distribution(train_errors)
    result["validation_normal_errors"] = result.pop("held_out_normal")
    return result


def _decision_records(
    rows: Sequence[Candidate], scores: Sequence[float], threshold: float, method: str
) -> list[dict[str, Any]]:
    """Keep chronological per-observation evidence alongside existing summaries."""
    if len(rows) != len(scores):
        raise ValueError("decision rows and scores must have matching lengths")
    return [
        {
            "timestamp": row.timestamp.isoformat(),
            "source": row.source,
            "line_number": row.line_number,
            "method": method,
            "score": score,
            "threshold": threshold,
            "verdict": "ANOMALOUS" if score > threshold else "NORMAL",
            "is_anomaly": score > threshold,
        }
        for row, score in zip(rows, scores, strict=True)
    ]


def _group_metadata(source: str, rows: Sequence[Candidate]) -> dict[str, Any]:
    return {
        "source": source,
        "rows": len(rows),
        "start_utc": rows[0].timestamp.isoformat(),
        "end_utc": rows[-1].timestamp.isoformat(),
    }


def _aggregate(folds: Sequence[dict[str, Any]], method: str) -> dict[str, Any]:
    normal_count = sum(fold[method]["validation_normal_errors"]["n"] for fold in folds)
    false_positives = sum(fold[method]["false_positives"] for fold in folds)
    degraded_by_fold = []
    for fold in folds:
        result = fold[method]
        degraded_n = result["degraded"]["n"]
        degraded_by_fold.append({
            "fold": fold["fold"],
            "validation_source": fold["validation_source"]["source"],
            "degraded_rows_evaluated": degraded_n,
            "true_positives": result["true_positives"],
            "false_negatives": result["false_negatives"],
            "recall": result["recall"],
        })
    recalls = [entry["recall"] for entry in degraded_by_fold if entry["recall"] is not None]
    return {
        "unseen_normal_validation_rows": normal_count,
        "normal_false_positives": false_positives,
        "normal_false_positive_rate": false_positives / normal_count if normal_count else None,
        "degraded_results_by_fold": degraded_by_fold,
        "degraded_recall_min": min(recalls) if recalls else None,
        "degraded_recall_max": max(recalls) if recalls else None,
    }


def _comparison(folds: Sequence[dict[str, Any]]) -> dict[str, str]:
    comparisons = []
    for fold in folds:
        ae, baseline = fold["autoencoder"], fold["mean_baseline"]
        comparisons.append((ae["false_positives"], ae["true_positives"],
                            baseline["false_positives"], baseline["true_positives"]))
    advantage_folds = sum(
        ae_fp <= base_fp and ae_tp >= base_tp and (ae_fp < base_fp or ae_tp > base_tp)
        for ae_fp, ae_tp, base_fp, base_tp in comparisons
    )
    if len(folds) >= 2 and advantage_folds >= 2 and all(ae_fp <= base_fp for ae_fp, _, base_fp, _ in comparisons):
        return {"assessment": "AE demonstrates a repeated advantage",
                "rationale": f"The autoencoder improved the observed tradeoff in {advantage_folds} folds without increasing normal false positives."}
    if all(ae_fp == base_fp and ae_tp == base_tp for ae_fp, ae_tp, base_fp, base_tp in comparisons):
        return {"assessment": "No demonstrated advantage",
                "rationale": "Both methods produced the same normal false-positive and degraded true-positive counts in every run-level fold."}
    return {"assessment": "Inconclusive",
            "rationale": "The independent-run folds are too few or the results do not show a repeated, consistent advantage without extra normal false positives."}


def run_backtest(candidate_path: Path, telemetry_paths: Sequence[Path]) -> dict[str, Any]:
    candidates = load_candidates(candidate_path)
    groups = group_source_runs(candidates)
    if len(groups) < 3:
        raise ValueError(
            f"at least 3 distinct normal source groups are required; found {len(groups)}"
        )
    degraded = load_degraded(telemetry_paths)
    folds = walk_forward_folds(groups)
    records = []
    for index, (training_groups, validation_group) in enumerate(folds, 1):
        train_rows = [row for _, group in training_groups for row in group]
        validation_source, validation_rows = validation_group
        normalization = DetectorNormalization.fit_normal_vectors(row.raw for row in train_rows)
        train = normalized_vectors(train_rows, normalization)
        validation = normalized_vectors(validation_rows, normalization)
        degraded_vectors = normalized_vectors(degraded, normalization)

        model = train_autoencoder(train)
        ae_train_errors = autoencoder_errors(model, train)
        ae_validation_errors = autoencoder_errors(model, validation)
        ae_degraded_errors = autoencoder_errors(model, degraded_vectors)
        ae = _method_result(ae_train_errors, ae_validation_errors, ae_degraded_errors)
        ae["validation_decisions"] = _decision_records(
            validation_rows, ae_validation_errors, ae["threshold"], "autoencoder"
        )
        ae["degraded_decisions"] = _decision_records(
            degraded, ae_degraded_errors, ae["threshold"], "autoencoder"
        )

        baseline_train_errors = mean_baseline_errors(train, train)
        baseline_validation_errors = mean_baseline_errors(train, validation)
        baseline_degraded_errors = mean_baseline_errors(train, degraded_vectors)
        baseline = _method_result(
            baseline_train_errors, baseline_validation_errors, baseline_degraded_errors
        )
        baseline["validation_decisions"] = _decision_records(
            validation_rows, baseline_validation_errors, baseline["threshold"], "mean_baseline"
        )
        baseline["degraded_decisions"] = _decision_records(
            degraded, baseline_degraded_errors, baseline["threshold"], "mean_baseline"
        )
        records.append({
            "fold": index,
            "training_sources": [_group_metadata(source, rows) for source, rows in training_groups],
            "validation_source": _group_metadata(validation_source, validation_rows),
            "training_rows": len(train_rows),
            "validation_rows": len(validation_rows),
            "training_start_utc": train_rows[0].timestamp.isoformat(),
            "training_end_utc": train_rows[-1].timestamp.isoformat(),
            "normalization": normalization.to_dict(),
            "autoencoder": ae,
            "mean_baseline": baseline,
        })

    source_paths = {candidate_path.resolve(), *(Path(row.source) for row in candidates + degraded),
                    *(path.resolve() for path in telemetry_paths)}
    return {
        "experiment": "ARES Phase 0.13 independent-run anomaly backtest",
        "candidate": {"path": candidate_path.resolve().as_posix(), "sha256": sha256(candidate_path)},
        "source_telemetry": [{"path": path.as_posix(), "sha256": sha256(path)}
                             for path in sorted(source_paths - {candidate_path.resolve()}, key=lambda item: item.as_posix())],
        "source_group_order": [_group_metadata(source, rows) for source, rows in groups],
        "feature_order": list(FEATURE_ORDER),
        "architecture": [2, 4, 1, 4, 2],
        "training": {"seed": SEED, "epochs": EPOCHS, "optimizer": "Adam",
                     "learning_rate": LEARNING_RATE, "loss": "mean squared error",
                     "batching": "full batch", "device": "CPU"},
        "threshold_rule": "training reconstruction error mean + 3 x population SD",
        "folds": records,
        "aggregate": {
            "autoencoder": _aggregate(records, "autoencoder"),
            "mean_baseline": _aggregate(records, "mean_baseline"),
        },
        "comparison": _comparison(records),
    }


def render_markdown(result: dict[str, Any]) -> str:
    lines = [
        "# ARES Phase 0.13 - Independent-Run Generalization Check", "",
        "> Evaluation evidence only. The live detector remains not ready.", "",
        "| Fold | Training sources | Train n | Validation source | Validation n | Method | Train error (mean; range) | Threshold | Validation normal error (mean; range) | Degraded error (mean; range) | FP | FN | TP | TN | Precision | Recall |",
        "|---:|---:|---:|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    def fmt(dist: dict[str, Any]) -> str:
        return "n/a" if dist["n"] == 0 else f"{dist['mean']:.6g} ({dist['min']:.6g}; {dist['max']:.6g})"
    def metric(value: float | None) -> str:
        return "undefined" if value is None else f"{value:.4f}"
    for fold in result["folds"]:
        train_sources = ", ".join(Path(item["source"]).name for item in fold["training_sources"])
        validation_source = Path(fold["validation_source"]["source"]).name
        for method, label in (("autoencoder", "Autoencoder"), ("mean_baseline", "Mean-vector baseline")):
            item = fold[method]
            lines.append(
                f"| {fold['fold']} | {train_sources} | {fold['training_rows']} | {validation_source} | {fold['validation_rows']} | {label} | {fmt(item['training_errors'])} | {item['threshold']:.6g} | {fmt(item['validation_normal_errors'])} | {fmt(item['degraded'])} | {item['false_positives']} | {item['false_negatives']} | {item['true_positives']} | {item['true_negatives']} | {metric(item['precision'])} | {metric(item['recall'])} |"
            )
    lines.extend(["", "## Unseen normal totals", "",
                  "| Method | Unseen normal rows | Normal FP | Normal FP rate | Degraded recall min | Degraded recall max |",
                  "|---|---:|---:|---:|---:|---:|"])
    for method, label in (("autoencoder", "Autoencoder"), ("mean_baseline", "Mean-vector baseline")):
        item = result["aggregate"][method]
        lines.append(f"| {label} | {item['unseen_normal_validation_rows']} | {item['normal_false_positives']} | {metric(item['normal_false_positive_rate'])} | {metric(item['degraded_recall_min'])} | {metric(item['degraded_recall_max'])} |")
    lines.extend(["", "## Degraded results per fold", "",
                  "The same degraded rows are repeated evaluations and are not pooled as independent samples.", "",
                  "| Method | Fold | Validation source | Degraded rows | TP | FN | Recall |",
                  "|---|---:|---|---:|---:|---:|---:|"])
    for method, label in (("autoencoder", "Autoencoder"), ("mean_baseline", "Mean-vector baseline")):
        for degraded_fold in result["aggregate"][method]["degraded_results_by_fold"]:
            source = Path(degraded_fold["validation_source"]).name
            lines.append(f"| {label} | {degraded_fold['fold']} | {source} | {degraded_fold['degraded_rows_evaluated']} | {degraded_fold['true_positives']} | {degraded_fold['false_negatives']} | {metric(degraded_fold['recall'])} |")
    lines.extend(["", "## AE vs baseline", "", f"**{result['comparison']['assessment']}.** {result['comparison']['rationale']}", ""])
    if result["comparison"]["assessment"] == "AE demonstrates a repeated advantage":
        lines.append("This run-level evidence provides an initial reproducible advantage in this sample; broader independent runs are still needed to establish generalization.")
    else:
        lines.append("The autoencoder has not yet demonstrated a reproducible advantage over the trivial baseline.")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", type=Path, default=PROJECT_ROOT / "data/telemetry/training/normal-candidate.jsonl")
    parser.add_argument("--telemetry", type=Path, nargs="+", default=sorted((PROJECT_ROOT / "data/telemetry").glob("*.jsonl")))
    parser.add_argument("--output-dir", type=Path, default=PROJECT_ROOT / "data/telemetry/training/phase-0.13")
    args = parser.parse_args()
    result = run_backtest(args.candidate, args.telemetry)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    _write_json(args.output_dir / "independent-run.json", result)
    (args.output_dir / "independent-run.md").write_text(render_markdown(result), encoding="utf-8", newline="\n")
    print(render_markdown(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
