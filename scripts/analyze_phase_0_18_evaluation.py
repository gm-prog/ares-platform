"""Stratify Phase 0.18 source-aware detector decisions by measured workload."""

from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import statistics
import sys
from typing import Any, Sequence

try:
    from payment_telemetry import LoadedTelemetryRow, load_observations_detailed
except ModuleNotFoundError:  # Importable as scripts.analyze_phase_0_18_evaluation.
    from scripts.payment_telemetry import LoadedTelemetryRow, load_observations_detailed

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "data/telemetry/training/phase-0.18"
METHODS = ("autoencoder", "mean_baseline")
BANDS = ("LOW", "MEDIUM", "HIGH")
LOW_MAX_RPS = 7.0
MEDIUM_MAX_RPS = 12.0
PHASES = {"normal": "normal", "degraded": "degraded"}


def _source_key(value: str | Path) -> str:
    return Path(value).resolve().as_posix().casefold()


def classify_workload_band(request_rate_rps: float) -> str:
    if request_rate_rps < LOW_MAX_RPS:
        return "LOW"
    if request_rate_rps < MEDIUM_MAX_RPS:
        return "MEDIUM"
    return "HIGH"


def _request_rate(row: LoadedTelemetryRow) -> float:
    observation = row.observation
    if observation.window_seconds <= 0:
        raise ValueError(
            f"telemetry source line {row.line_number} has no derivable request rate"
        )
    rate = observation.request_count / observation.window_seconds
    if not math.isfinite(rate):
        raise ValueError(
            f"telemetry source line {row.line_number} has non-finite request rate"
        )
    return rate


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _summary(values: Sequence[float]) -> dict[str, Any]:
    ordered = sorted(float(value) for value in values)
    if not ordered:
        return {
            "count": 0,
            "min": None,
            "max": None,
            "mean": None,
            "median": None,
            "population_sd": None,
        }
    return {
        "count": len(ordered),
        "min": ordered[0],
        "max": ordered[-1],
        "mean": statistics.fmean(ordered),
        "median": statistics.median(ordered),
        "population_sd": statistics.pstdev(ordered),
    }


def _profile(observation: Any) -> tuple[float | None, float | None]:
    return observation.fault_latency_ms, observation.fault_error_rate_pct


def _profile_key(profile: tuple[float | None, float | None]) -> tuple[Any, ...]:
    return tuple((value is None, 0.0 if value is None else value) for value in profile)


def _profile_dict(profile: tuple[float | None, float | None]) -> dict[str, Any]:
    return {
        "fault_latency_ms": profile[0],
        "fault_error_rate_pct": profile[1],
        "known": profile[0] is not None and profile[1] is not None,
    }


def _decision_records(
    decisions: Sequence[dict[str, Any]],
    *,
    method: str,
    phase: str,
    rows_by_key: dict[tuple[str, int], LoadedTelemetryRow],
    expected_source: str | None = None,
) -> list[dict[str, Any]]:
    selected = []
    seen: set[tuple[str, int]] = set()
    for decision in decisions:
        if decision.get("method") != method:
            raise ValueError(f"decision method mismatch; expected {method}")
        try:
            key = (_source_key(decision["source"]), int(decision["line_number"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("decision is missing valid source/line provenance") from exc
        if key in seen:
            raise ValueError(
                f"duplicate {phase} decision for source/line: "
                f"{decision['source']}:{decision['line_number']}"
            )
        seen.add(key)
        if expected_source is not None and key[0] != expected_source:
            raise ValueError("validation decision references a different source/run")
        row = rows_by_key.get(key)
        if row is None:
            raise ValueError(
                f"no telemetry row matches decision provenance: "
                f"{decision['source']}:{decision['line_number']}"
            )
        if row.observation.experiment_phase != phase:
            raise ValueError(
                f"decision source line {row.line_number} is not explicitly {phase}"
            )
        timestamp = decision.get("timestamp")
        try:
            decision_time = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        except (AttributeError, ValueError) as exc:
            raise ValueError("decision has an invalid timestamp") from exc
        row_time = row.observation.timestamp
        if decision_time.tzinfo is None:
            raise ValueError("decision timestamp must include a timezone")
        if row_time.tzinfo is None:
            row_time = row_time.replace(tzinfo=timezone.utc)
        if decision_time.astimezone(timezone.utc) != row_time.astimezone(timezone.utc):
            raise ValueError("decision timestamp does not match its source telemetry row")

        rate = _request_rate(row)
        verdict = decision.get("verdict")
        if verdict not in ("NORMAL", "ANOMALOUS"):
            raise ValueError(f"unexpected detector verdict: {verdict}")
        selected.append(
            {
                "source": decision["source"],
                "line_number": row.line_number,
                "timestamp": row.observation.timestamp.isoformat(),
                "request_rate_rps": rate,
                "workload_band": classify_workload_band(rate),
                "verdict": verdict,
                "is_anomaly": verdict == "ANOMALOUS",
                "fault_profile": _profile_dict(_profile(row.observation)),
            }
        )
    return selected


def _quality_counts(
    paths: Sequence[Path],
) -> tuple[dict[tuple[str, int], LoadedTelemetryRow], dict[str, int], list[dict[str, Any]]]:
    rows_by_key: dict[tuple[str, int], LoadedTelemetryRow] = {}
    quality = {
        "blank_lines": 0,
        "load_issues": 0,
        "valid_rows": 0,
    }
    inputs = []
    seen_paths: set[str] = set()
    for path in sorted((item.resolve() for item in paths), key=lambda item: item.as_posix()):
        key_path = path.as_posix().casefold()
        if key_path in seen_paths:
            raise ValueError(f"duplicate telemetry input path: {path}")
        seen_paths.add(key_path)
        rows, issues, blank_lines = load_observations_detailed(path)
        quality["blank_lines"] += blank_lines
        quality["load_issues"] += len(issues)
        quality["valid_rows"] += len(rows)
        source_key = _source_key(path)
        for row in rows:
            key = (source_key, row.line_number)
            if key in rows_by_key:
                raise ValueError(f"duplicate telemetry source/line key: {path}:{row.line_number}")
            rows_by_key[key] = row
        inputs.append({"path": path.as_posix(), "sha256": _sha256(path)})
    return rows_by_key, quality, inputs


def _normal_summaries(
    by_source_band: dict[tuple[str, str], dict[str, Any]],
) -> dict[str, Any]:
    result = {}
    for band in BANDS:
        source_entries = [
            value for (source, source_band), value in sorted(by_source_band.items())
            if source_band == band
        ]
        windows = sum(entry["validation_windows"] for entry in source_entries)
        false_positives = sum(entry["false_positives"] for entry in source_entries)
        source_rates = [entry["false_positive_rate"] for entry in source_entries]
        result[band] = {
            "eligible_validation_source_runs": len(source_entries),
            "validation_windows": windows,
            "false_positives": false_positives,
            "false_positive_rate": false_positives / windows if windows else None,
            "mean_source_run_false_positive_rate": (
                statistics.fmean(source_rates) if source_rates else None
            ),
            "per_source_run": source_entries,
        }
    return result


def analyze_evaluation(
    evaluation: dict[str, Any], telemetry_paths: Sequence[str | Path]
) -> dict[str, Any]:
    """Join fold decisions to their original telemetry and summarize by measured band."""
    if evaluation.get("feature_order") != ["avg_latency_ms", "error_rate_pct"]:
        raise ValueError("evaluation feature order differs from the frozen detector contract")
    folds = evaluation.get("folds")
    source_groups = evaluation.get("source_group_order")
    if not isinstance(folds, list) or not isinstance(source_groups, list):
        raise ValueError("evaluation report is missing source-aware folds/provenance")
    if len(folds) != len(source_groups) - 1:
        raise ValueError("evaluation fold count does not match its source-group count")
    candidate = evaluation.get("candidate")
    if not isinstance(candidate, dict) or not candidate.get("path"):
        raise ValueError("evaluation report is missing candidate provenance")
    candidate_path = Path(candidate["path"])
    if not candidate_path.is_file():
        raise ValueError(f"normal candidate is missing: {candidate_path}")
    if _sha256(candidate_path) != candidate.get("sha256"):
        raise ValueError("normal candidate SHA-256 differs from backtest provenance")

    paths = [Path(path) for path in telemetry_paths]
    if not paths:
        raise ValueError("at least one raw telemetry source is required")
    rows_by_key, quality, input_sources = _quality_counts(paths)
    expected_hashes = {
        _source_key(item["path"]): item["sha256"]
        for item in evaluation.get("source_telemetry", [])
    }
    for item in input_sources:
        expected = expected_hashes.get(_source_key(item["path"]))
        if expected is None:
            raise ValueError(f"telemetry source is absent from backtest provenance: {item['path']}")
        if expected != item["sha256"]:
            raise ValueError(f"telemetry SHA-256 differs from backtest provenance: {item['path']}")

    normal_rows_by_source: dict[str, set[int]] = defaultdict(set)
    degraded_rows_by_key: set[tuple[str, int]] = set()
    for (source, line_number), row in rows_by_key.items():
        if row.observation.experiment_phase == "normal":
            normal_rows_by_source[source].add(line_number)
        elif row.observation.experiment_phase == "degraded":
            degraded_rows_by_key.add((source, line_number))

    group_keys = [_source_key(group["source"]) for group in source_groups]
    if len(set(group_keys)) != len(group_keys):
        raise ValueError("candidate source groups contain duplicate source paths")
    for source in group_keys:
        if source not in normal_rows_by_source:
            raise ValueError("candidate source group has no explicit normal telemetry rows")

    normal_by_method: dict[str, dict[tuple[str, str], dict[str, Any]]] = {
        method: {} for method in METHODS
    }
    degraded_by_method_fold: dict[str, list[dict[str, Any]]] = {
        method: [] for method in METHODS
    }
    seen_validation_sources: set[str] = set()
    expected_degraded_keys: set[tuple[str, int]] | None = None
    threshold_values: dict[str, list[float]] = {method: [] for method in METHODS}
    fold_comparisons = []

    for fold in folds:
        fold_number = int(fold["fold"])
        validation_key = _source_key(fold["validation_source"]["source"])
        if validation_key in seen_validation_sources:
            raise ValueError("a validation source/run appears in more than one fold")
        seen_validation_sources.add(validation_key)
        validation_index = group_keys.index(validation_key) if validation_key in group_keys else -1
        training_keys = [_source_key(item["source"]) for item in fold["training_sources"]]
        if validation_index < 1 or training_keys != group_keys[:validation_index]:
            raise ValueError("fold does not use all and only strictly earlier whole source groups")
        if validation_key in training_keys:
            raise ValueError("validation source overlaps fold training sources")

        fold_method_decisions = {}
        for method in METHODS:
            result = fold.get(method)
            if not isinstance(result, dict):
                raise ValueError(f"fold is missing method result: {method}")
            threshold = result.get("threshold")
            if not isinstance(threshold, (int, float)) or not math.isfinite(threshold):
                raise ValueError(f"fold {fold_number} has invalid {method} threshold")
            threshold_values[method].append(float(threshold))
            normal_decisions = _decision_records(
                result.get("validation_decisions", []),
                method=method,
                phase="normal",
                rows_by_key=rows_by_key,
                expected_source=validation_key,
            )
            expected_normal = normal_rows_by_source.get(validation_key, set())
            actual_normal = {entry["line_number"] for entry in normal_decisions}
            if actual_normal != expected_normal:
                raise ValueError("validation decisions do not cover the complete normal source/run")
            degraded_decisions = _decision_records(
                result.get("degraded_decisions", []),
                method=method,
                phase="degraded",
                rows_by_key=rows_by_key,
            )
            degraded_keys = {
                (_source_key(entry["source"]), entry["line_number"])
                for entry in degraded_decisions
            }
            if expected_degraded_keys is None:
                expected_degraded_keys = degraded_keys
            elif degraded_keys != expected_degraded_keys:
                raise ValueError("degraded source rows differ across folds")
            if degraded_keys != degraded_rows_by_key:
                raise ValueError("degraded decisions do not cover all explicit degraded source rows")
            fold_method_decisions[method] = (normal_decisions, degraded_decisions)

        auto_normal, auto_degraded = fold_method_decisions["autoencoder"]
        base_normal, base_degraded = fold_method_decisions["mean_baseline"]
        def decision_keys(entries: Sequence[dict[str, Any]]) -> set[tuple[str, int]]:
            return {
                (_source_key(entry["source"]), entry["line_number"])
                for entry in entries
            }

        if decision_keys(auto_normal) != decision_keys(base_normal):
            raise ValueError("methods evaluated different validation normal rows in a fold")
        if decision_keys(auto_degraded) != decision_keys(base_degraded):
            raise ValueError("methods evaluated different degraded rows in a fold")

        for method in METHODS:
            normal_decisions, _ = fold_method_decisions[method]
            for band in BANDS:
                rows = [entry for entry in normal_decisions if entry["workload_band"] == band]
                if not rows:
                    continue
                false_positives = sum(entry["is_anomaly"] for entry in rows)
                key = (validation_key, band)
                if key in normal_by_method[method]:
                    raise ValueError("validation source/band appears more than once")
                normal_by_method[method][key] = {
                    "source": fold["validation_source"]["source"],
                    "fold": fold_number,
                    "workload_band": band,
                    "validation_windows": len(rows),
                    "false_positives": false_positives,
                    "false_positive_rate": false_positives / len(rows),
                }

            _, degraded_decisions = fold_method_decisions[method]
            grouped: dict[tuple[str, tuple[float | None, float | None], str], list[dict[str, Any]]] = defaultdict(list)
            for entry in degraded_decisions:
                grouped[(entry["source"], (entry["fault_profile"]["fault_latency_ms"], entry["fault_profile"]["fault_error_rate_pct"]), entry["workload_band"])].append(entry)
            for (source, profile, band), entries in sorted(
                grouped.items(),
                key=lambda item: (
                    item[0][0], _profile_key(item[0][1]), BANDS.index(item[0][2])
                ),
            ):
                tp = sum(entry["is_anomaly"] for entry in entries)
                fn = len(entries) - tp
                degraded_by_method_fold[method].append(
                    {
                        "fold": fold_number,
                        "source": source,
                        "configured_fault_profile": _profile_dict(profile),
                        "achieved_workload_band": band,
                        "degraded_windows": len(entries),
                        "true_positives": tp,
                        "false_negatives": fn,
                        "recall": tp / len(entries) if entries else None,
                    }
                )

        autoencoder = fold["autoencoder"]
        baseline = fold["mean_baseline"]
        fold_comparisons.append(
            {
                "fold": fold_number,
                "validation_source": fold["validation_source"]["source"],
                "autoencoder_false_positives": autoencoder["false_positives"],
                "autoencoder_true_positives": autoencoder["true_positives"],
                "mean_baseline_false_positives": baseline["false_positives"],
                "mean_baseline_true_positives": baseline["true_positives"],
            }
        )

    if seen_validation_sources != set(group_keys[1:]):
        raise ValueError("folds do not validate every later source group exactly once")

    degraded_by_method = {}
    for method in METHODS:
        rows = degraded_by_method_fold[method]
        by_source_profile_band: dict[tuple[str, tuple[float | None, float | None], str], list[dict[str, Any]]] = defaultdict(list)
        for entry in rows:
            profile = entry["configured_fault_profile"]
            by_source_profile_band[(
                entry["source"],
                (profile["fault_latency_ms"], profile["fault_error_rate_pct"]),
                entry["achieved_workload_band"],
            )].append(entry)
        source_contexts = []
        for (source, profile, band), fold_rows in sorted(
            by_source_profile_band.items(),
            key=lambda item: (
                item[0][0], _profile_key(item[0][1]), BANDS.index(item[0][2])
            ),
        ):
            recalls = [entry["recall"] for entry in fold_rows if entry["recall"] is not None]
            source_contexts.append(
                {
                    "source": source,
                    "configured_fault_profile": _profile_dict(profile),
                    "achieved_workload_band": band,
                    "fold_by_fold": fold_rows,
                    "minimum_recall": min(recalls) if recalls else None,
                    "maximum_recall": max(recalls) if recalls else None,
                }
            )
        degraded_by_method[method] = {
            "fold_source_profile_band": rows,
            "source_profile_band": source_contexts,
        }

    thresholds = {
        method: _summary(values) for method, values in threshold_values.items()
    }
    all_telemetry_paths = {item["path"]: item["sha256"] for item in input_sources}
    return {
        "experiment": "ARES Phase 0.18 workload-stratified source-aware evaluation",
        "candidate": evaluation["candidate"],
        "candidate_source_groups": evaluation["source_group_order"],
        "evaluation_source_telemetry": evaluation.get("source_telemetry", []),
        "analyzed_telemetry": [
            {"path": path, "sha256": digest}
            for path, digest in sorted(all_telemetry_paths.items())
        ],
        "feature_order": evaluation["feature_order"],
        "context_only": {
            "request_rate_rps": "request_count / window_seconds; not a detector feature",
            "workload_bands": {
                "LOW": "< 7.0 rps",
                "MEDIUM": ">= 7.0 and < 12.0 rps",
                "HIGH": ">= 12.0 rps",
            },
        },
        "analysis_unit": {
            "primary": "source/run",
            "windows_are_nested": True,
            "repeated_degraded_evaluations": True,
            "degraded_reuse_note": (
                "The same Phase 0.15 degraded rows are re-evaluated in each fold; "
                "fold/context results are not independent samples."
            ),
        },
        "fold_count": len(folds),
        "validation_normal": {
            method: {"by_workload_band": _normal_summaries(normal_by_method[method])}
            for method in METHODS
        },
        "degraded_evaluation": degraded_by_method,
        "threshold_stability": thresholds,
        "observed_fold_comparison": {
            "existing_evaluator_comparison": evaluation.get("comparison"),
            "fold_by_fold": fold_comparisons,
        },
        "quality": quality,
        "limitations": [
            "This is descriptive evaluation; no causal inference, significance testing, or threshold tuning is performed.",
            "Phase 0.17 HIGH workload is normal validation evidence and is never relabeled as a fault.",
            "The repeated degraded rows are not counted as independent experiments across folds.",
            "Recovery windows are not evaluated by the Phase 0.18 detector backtest.",
            "No production weights are created and live detector readiness is unchanged.",
        ],
    }


def analyze_evaluation_files(
    evaluation_path: str | Path, telemetry_paths: Sequence[str | Path]
) -> dict[str, Any]:
    path = Path(evaluation_path).resolve()
    evaluation = json.loads(path.read_text(encoding="utf-8"))
    report = analyze_evaluation(evaluation, telemetry_paths)
    report["evaluation_artifact"] = {"path": path.as_posix(), "sha256": _sha256(path)}
    return report


def _format(value: Any) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:.6g}"
    return str(value)


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Phase 0.18 Workload-Stratified Detector Evaluation",
        "",
        "> Offline evaluation only. The live detector remains not ready.",
        "",
        f"- Walk-forward folds: {report['fold_count']}",
        f"- Candidate normal source/runs: {len(report['candidate_source_groups'])}",
        f"- Detector features: `{', '.join(report['feature_order'])}`",
        "- Request rate is measured workload context only.",
        "",
        "The same degraded telemetry is evaluated in every fold. Fold results are repeated evaluations, not independent fault samples.",
        "",
        "## Validation-normal false positives by achieved workload band",
        "",
        "Each per-source rate is computed within its validation source/run. The band summary shows window counts and both the descriptive window rate and equal-weight mean of source/run rates.",
        "",
        "| Method | Band | Validation source/runs | Windows | FP | Window FP rate | Mean source/run FP rate |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for method in METHODS:
        for band in BANDS:
            item = report["validation_normal"][method]["by_workload_band"][band]
            lines.append(
                f"| {method} | {band} | {item['eligible_validation_source_runs']} | "
                f"{item['validation_windows']} | {item['false_positives']} | "
                f"{_format(item['false_positive_rate'])} | "
                f"{_format(item['mean_source_run_false_positive_rate'])} |"
            )
    lines.extend(
        [
            "",
            "### Validation source/run details",
            "",
            "| Method | Fold | Source | Band | Windows | FP | FP rate |",
            "|---|---:|---|---|---:|---:|---:|",
        ]
    )
    for method in METHODS:
        for band in BANDS:
            for item in report["validation_normal"][method]["by_workload_band"][band]["per_source_run"]:
                lines.append(
                    f"| {method} | {item['fold']} | {Path(item['source']).name} | {band} | "
                    f"{item['validation_windows']} | {item['false_positives']} | "
                    f"{_format(item['false_positive_rate'])} |"
                )
    lines.extend(
        [
            "",
            "## Degraded results by source, configured profile, band, and fold",
            "",
            "Each row below summarizes a source/profile/band across folds; the fold list retains TP/FN/recall per repeated evaluation.",
            "",
            "| Method | Source | Fault profile (latency ms, error %) | Achieved band | Fold: TP/FN/recall | Min recall | Max recall |",
            "|---|---|---|---|---|---:|---:|",
        ]
    )
    for method in METHODS:
        for context in report["degraded_evaluation"][method]["source_profile_band"]:
            profile = context["configured_fault_profile"]
            profile_text = (
                f"({profile['fault_latency_ms']}, {profile['fault_error_rate_pct']})"
                if profile["known"]
                else "unknown"
            )
            fold_text = "; ".join(
                f"{item['fold']}: {item['true_positives']}/{item['false_negatives']}/{_format(item['recall'])}"
                for item in context["fold_by_fold"]
            )
            lines.append(
                f"| {method} | {Path(context['source']).name} | {profile_text} | "
                f"{context['achieved_workload_band']} | {fold_text} | "
                f"{_format(context['minimum_recall'])} | {_format(context['maximum_recall'])} |"
            )
    lines.extend(
        [
            "",
            "## Threshold stability",
            "",
            "Thresholds are the existing training-error mean + 3 × population SD rule; this summary is descriptive and no retuning is performed.",
            "",
            "| Method | Folds | Min | Max | Mean | Median |",
            "|---|---:|---:|---:|---:|---:|",
        ]
    )
    for method in METHODS:
        stats = report["threshold_stability"][method]
        lines.append(
            f"| {method} | {stats['count']} | {_format(stats['min'])} | "
            f"{_format(stats['max'])} | {_format(stats['mean'])} | {_format(stats['median'])} |"
        )
    lines.extend(
        [
            "",
            "## Existing fold comparison",
            "",
            f"Assessment from the existing evaluator: **{report['observed_fold_comparison']['existing_evaluator_comparison']['assessment']}**.",
            report["observed_fold_comparison"]["existing_evaluator_comparison"]["rationale"],
            "",
            "| Fold | Validation source | AE FP | AE TP | Baseline FP | Baseline TP |",
            "|---:|---|---:|---:|---:|---:|",
        ]
    )
    for item in report["observed_fold_comparison"]["fold_by_fold"]:
        lines.append(
            f"| {item['fold']} | {Path(item['validation_source']).name} | "
            f"{item['autoencoder_false_positives']} | {item['autoencoder_true_positives']} | "
            f"{item['mean_baseline_false_positives']} | {item['mean_baseline_true_positives']} |"
        )
    lines.extend(["", "## Data quality", "", json.dumps(report["quality"], sort_keys=True)])
    lines.extend(["", "## Limitations", ""])
    lines.extend(f"- {item}" for item in report["limitations"])
    lines.append("")
    return "\n".join(lines)


def _write_json(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evaluation", type=Path, required=True)
    parser.add_argument("--telemetry", type=Path, nargs="+", required=True)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    args = parser.parse_args()
    try:
        report = analyze_evaluation_files(args.evaluation, args.telemetry)
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
        print(f"Phase 0.18 evaluation analysis failed: {exc}", file=sys.stderr)
        return 1
    args.output_dir.mkdir(parents=True, exist_ok=True)
    json_path = args.output_dir / "workload-stratified.json"
    markdown_path = args.output_dir / "workload-stratified.md"
    _write_json(json_path, report)
    markdown_path.write_text(render_markdown(report), encoding="utf-8", newline="\n")
    print(f"Analyzed {report['fold_count']} source-aware folds")
    print(f"JSON: {json_path}")
    print(f"Markdown: {markdown_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
