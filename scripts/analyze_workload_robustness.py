"""Describe normal telemetry robustness across achieved workload bands."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import glob
import hashlib
import json
import math
from pathlib import Path
import statistics
import sys
from typing import Any, Sequence

try:
    from payment_telemetry import LoadedTelemetryRow, load_observations_detailed
    from qualify_telemetry_coverage import qualify_telemetry
    from run_workload_normal_campaign import WORKLOAD_PRESETS
except ModuleNotFoundError:  # Importable as scripts.analyze_workload_robustness.
    from scripts.payment_telemetry import LoadedTelemetryRow, load_observations_detailed
    from scripts.qualify_telemetry_coverage import qualify_telemetry
    from scripts.run_workload_normal_campaign import WORKLOAD_PRESETS

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "data/telemetry/training/phase-0.17"
DEFAULT_LOW_MAX_RPS = 7.0
DEFAULT_MEDIUM_MAX_RPS = 12.0
WORKLOAD_BANDS = ("LOW", "MEDIUM", "HIGH")
PHASES = ("normal", "degraded", "recovery")
DETECTOR_FEATURES = ("avg_latency_ms", "error_rate_pct")


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _timestamp_key(row: LoadedTelemetryRow) -> tuple[datetime, int]:
    return _utc(row.observation.timestamp), row.line_number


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


def _safe_ratio(numerator: float | None, denominator: float | None) -> float | None:
    if numerator is None or denominator in (None, 0):
        return None
    return numerator / denominator


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _format(value: Any) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:.6g}"
    return str(value)


def _write_json(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _expand_inputs(patterns: Sequence[str]) -> list[str]:
    expanded = []
    for pattern in patterns:
        matches = sorted(glob.glob(pattern, recursive=True))
        expanded.extend(matches if matches else [pattern])
    return expanded


def _validate_band_boundaries(low_max_rps: float, medium_max_rps: float) -> None:
    if not math.isfinite(low_max_rps) or not math.isfinite(medium_max_rps):
        raise ValueError("workload band boundaries must be finite")
    if low_max_rps <= 0:
        raise ValueError("low band boundary must be positive")
    if medium_max_rps <= low_max_rps:
        raise ValueError("medium band boundary must exceed the low band boundary")


def classify_workload_band(
    request_rate_rps: float, *, low_max_rps: float, medium_max_rps: float
) -> str:
    """Classify one achieved request rate into an engineering analysis band."""
    if request_rate_rps < low_max_rps:
        return "LOW"
    if request_rate_rps < medium_max_rps:
        return "MEDIUM"
    return "HIGH"


def _request_rate(row: LoadedTelemetryRow) -> float | None:
    observation = row.observation
    if observation.window_seconds <= 0:
        return None
    return observation.request_count / observation.window_seconds


def _band_of(
    row: LoadedTelemetryRow, *, low_max_rps: float, medium_max_rps: float
) -> str | None:
    rate = _request_rate(row)
    if rate is None:
        return None
    return classify_workload_band(rate, low_max_rps=low_max_rps, medium_max_rps=medium_max_rps)


def _requested_preset_from_path(path: Path) -> str | None:
    parts = {part.casefold() for part in path.parts}
    for preset in WORKLOAD_PRESETS:
        if preset in parts:
            return preset
    return None


def _source_record(
    path: Path,
    input_path: str,
    base: dict[str, Any],
    rows: Sequence[LoadedTelemetryRow],
    *,
    low_max_rps: float,
    medium_max_rps: float,
) -> dict[str, Any]:
    band_rows: dict[str, list[LoadedTelemetryRow]] = {band: [] for band in WORKLOAD_BANDS}
    unclassifiable = 0
    for row in rows:
        band = _band_of(row, low_max_rps=low_max_rps, medium_max_rps=medium_max_rps)
        if band is None:
            unclassifiable += 1
        else:
            band_rows[band].append(row)

    phase_counts = Counter(row.observation.experiment_phase for row in rows)
    rates_by_phase: dict[str, list[float]] = {phase: [] for phase in (*PHASES, "unlabelled")}
    for row in rows:
        rate = _request_rate(row)
        if rate is None:
            continue
        phase = row.observation.experiment_phase or "unlabelled"
        rates_by_phase[phase].append(rate)

    return {
        "source": path.as_posix(),
        "input_path": input_path,
        "sha256": base["sha256"],
        "requested_workload_preset": _requested_preset_from_path(path),
        "valid_rows": len(rows),
        "windows_by_experiment_phase": {
            "normal": phase_counts["normal"],
            "degraded": phase_counts["degraded"],
            "recovery": phase_counts["recovery"],
            "unlabelled": phase_counts[None],
        },
        "windows_by_achieved_band": {band: len(band_rows[band]) for band in WORKLOAD_BANDS},
        "unclassifiable_windows": unclassifiable,
        "request_rate_rps": _summary(
            [rate for values in rates_by_phase.values() for rate in values]
        ),
        "request_rate_rps_by_phase": {
            phase: _summary(values) for phase, values in rates_by_phase.items()
        },
        "feature_statistics_by_band": {
            band: {
                feature: _summary(
                    [getattr(row.observation, feature) for row in band_rows[band]]
                )
                for feature in DETECTOR_FEATURES
            }
            for band in WORKLOAD_BANDS
        },
        "start_utc": base["start_utc"],
        "end_utc": base["end_utc"],
        "duration_seconds": base["duration_seconds"],
    }


def _source_band_records(
    rows_by_source: dict[Path, list[LoadedTelemetryRow]],
    *,
    low_max_rps: float,
    medium_max_rps: float,
) -> dict[str, list[dict[str, Any]]]:
    """Summarize normal windows within each source and achieved band."""
    records: dict[str, list[dict[str, Any]]] = {band: [] for band in WORKLOAD_BANDS}
    for path in sorted(rows_by_source, key=lambda item: item.as_posix()):
        rows_by_band: dict[str, list[LoadedTelemetryRow]] = {
            band: [] for band in WORKLOAD_BANDS
        }
        for row in rows_by_source[path]:
            if row.observation.experiment_phase != "normal":
                continue
            band = _band_of(
                row, low_max_rps=low_max_rps, medium_max_rps=medium_max_rps
            )
            if band is not None:
                rows_by_band[band].append(row)
        for band in WORKLOAD_BANDS:
            selected = rows_by_band[band]
            if not selected:
                continue
            records[band].append(
                {
                    "source": path.as_posix(),
                    "requested_workload_preset": _requested_preset_from_path(path),
                    "normal_windows": len(selected),
                    "mean_request_rate_rps": _summary(
                        [rate for row in selected if (rate := _request_rate(row)) is not None]
                    )["mean"],
                    "mean_avg_latency_ms": _summary(
                        [row.observation.avg_latency_ms for row in selected]
                    )["mean"],
                    "mean_error_rate_pct": _summary(
                        [row.observation.error_rate_pct for row in selected]
                    )["mean"],
                }
            )
    return records


def _pairwise_workload_comparisons(
    source_bands: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    """Compare achieved bands using one source-level mean per source and band."""
    comparisons = (
        ("medium_minus_low", "LOW", "MEDIUM"),
        ("high_minus_medium", "MEDIUM", "HIGH"),
        ("high_minus_low", "LOW", "HIGH"),
    )
    metrics = (
        ("request_rate_rps", "mean_request_rate_rps", "delta_rps", False),
        ("avg_latency_ms", "mean_avg_latency_ms", "delta_ms", True),
        (
            "error_rate_pct",
            "mean_error_rate_pct",
            "delta_percentage_points",
            False,
        ),
    )
    output = []
    for name, lower_band, higher_band in comparisons:
        lower_sources = source_bands[lower_band]
        higher_sources = source_bands[higher_band]
        metric_results = {}
        for metric, field, delta_field, ratio_allowed in metrics:
            lower_values = [item[field] for item in lower_sources if item[field] is not None]
            higher_values = [item[field] for item in higher_sources if item[field] is not None]
            lower_mean = statistics.fmean(lower_values) if lower_values else None
            higher_mean = statistics.fmean(higher_values) if higher_values else None
            delta = (
                higher_mean - lower_mean
                if higher_mean is not None and lower_mean is not None
                else None
            )
            result = {
                "lower_band": lower_mean,
                "higher_band": higher_mean,
                delta_field: delta,
                "lower_band_source_runs": len(lower_values),
                "higher_band_source_runs": len(higher_values),
            }
            if ratio_allowed:
                result["ratio"] = _safe_ratio(higher_mean, lower_mean)
            metric_results[metric] = result
        output.append(
            {
                "comparison": name,
                "lower_band": lower_band,
                "higher_band": higher_band,
                "weighting": "unweighted summary of eligible source-level means",
                "lower_band_source_runs": len(lower_sources),
                "higher_band_source_runs": len(higher_sources),
                "metrics": metric_results,
            }
        )
    return output


def _fault_profile(row: LoadedTelemetryRow) -> tuple[float | None, float | None]:
    observation = row.observation
    return observation.fault_latency_ms, observation.fault_error_rate_pct


def _profile_key(profile: tuple[float | None, float | None]) -> tuple[Any, ...]:
    return tuple((value is None, 0.0 if value is None else value) for value in profile)


def _profile_object(profile: tuple[float | None, float | None]) -> dict[str, Any]:
    return {
        "fault_latency_ms": profile[0],
        "fault_error_rate_pct": profile[1],
        "known": profile[0] is not None and profile[1] is not None,
    }


def _request_rate_stats(rows: Sequence[LoadedTelemetryRow]) -> dict[str, Any]:
    rates = [rate for row in rows if (rate := _request_rate(row)) is not None]
    return _summary(rates)


def _fault_workload_audit(
    paths: Sequence[str | Path] | None,
    *,
    low_max_rps: float,
    medium_max_rps: float,
) -> dict[str, Any]:
    if not paths:
        return {"status": "not_requested"}

    coverage = qualify_telemetry(paths)
    source_level_effects = []
    grouped: dict[tuple[float | None, float | None], list[dict[str, Any]]] = {}
    for source in coverage["sources"]:
        path = Path(source["source"])
        rows, _issues, _blank_lines = load_observations_detailed(path)
        normal_rows = [
            row for row in rows if row.observation.experiment_phase == "normal"
        ]
        degraded_by_profile: dict[
            tuple[float | None, float | None], list[LoadedTelemetryRow]
        ] = {}
        for row in rows:
            if row.observation.experiment_phase == "degraded":
                degraded_by_profile.setdefault(_fault_profile(row), []).append(row)

        normal_rates = _request_rate_stats(normal_rows)
        for profile in sorted(degraded_by_profile, key=_profile_key):
            degraded_rows = degraded_by_profile[profile]
            degraded_rates = _request_rate_stats(degraded_rows)
            eligible = (
                bool(normal_rows)
                and normal_rates["mean"] is not None
                and degraded_rates["mean"] is not None
            )
            delta = (
                degraded_rates["mean"] - normal_rates["mean"] if eligible else None
            )
            ratio = _safe_ratio(degraded_rates["mean"], normal_rates["mean"])
            normal_median = normal_rates["median"]
            degraded_median = degraded_rates["median"]
            normal_band = (
                classify_workload_band(
                    normal_median,
                    low_max_rps=low_max_rps,
                    medium_max_rps=medium_max_rps,
                )
                if normal_median is not None
                else None
            )
            degraded_band = (
                classify_workload_band(
                    degraded_median,
                    low_max_rps=low_max_rps,
                    medium_max_rps=medium_max_rps,
                )
                if degraded_median is not None
                else None
            )
            record = {
                "source": path.as_posix(),
                "sha256": source["sha256"],
                "configured_fault_profile": _profile_object(profile),
                "normal_window_count": len(normal_rows),
                "normal_request_rate_rps": normal_rates,
                "degraded_window_count": len(degraded_rows),
                "degraded_request_rate_rps": degraded_rates,
                "degraded_minus_normal_request_rate_delta_rps": delta,
                "degraded_to_normal_request_rate_ratio": ratio,
                "normal_band": normal_band,
                "degraded_band": degraded_band,
                "workload_band_shift": (
                    normal_band != degraded_band
                    if normal_band is not None and degraded_band is not None
                    else None
                ),
                "eligible_for_source_level_effect": eligible,
                "normal_line_numbers": [row.line_number for row in normal_rows],
                "degraded_line_numbers": [row.line_number for row in degraded_rows],
            }
            source_level_effects.append(record)
            if eligible:
                grouped.setdefault(profile, []).append(record)

    profile_aggregates = []
    for profile in sorted(grouped, key=_profile_key):
        entries = grouped[profile]
        deltas = [entry["degraded_minus_normal_request_rate_delta_rps"] for entry in entries]
        profile_aggregates.append(
            {
                "configured_fault_profile": _profile_object(profile),
                "eligible_source_runs": len(entries),
                "source_level_request_rate_delta_rps": _summary(deltas),
                "runs_where_degraded_request_rate_increased": sum(value > 0 for value in deltas),
                "runs_where_degraded_request_rate_decreased": sum(value < 0 for value in deltas),
                "runs_where_delta_is_zero": sum(value == 0 for value in deltas),
                "workload_band_shifts": sum(
                    entry["workload_band_shift"] is True for entry in entries
                ),
                "band_shift_source_runs": sum(
                    entry["workload_band_shift"] is not None for entry in entries
                ),
            }
        )

    issue_counts = coverage["quality"]
    for source in coverage["input_sources"]:
        path = Path(source["source"])
        if _sha256(path) != source["sha256"]:
            raise RuntimeError(f"fault telemetry changed while analysis was running: {path}")
    return {
        "status": "available",
        "input_sources": coverage["input_sources"],
        "source_ordering": coverage["source_ordering"],
        "data_quality": issue_counts,
        "source_level_effects": source_level_effects,
        "profile_aggregates": profile_aggregates,
        "band_shift_summary": {
            "eligible_source_profiles": sum(
                entry["workload_band_shift"] is not None
                for entry in source_level_effects
            ),
            "source_profiles_with_shift": sum(
                entry["workload_band_shift"] is True
                for entry in source_level_effects
            ),
            "source_profiles_without_shift": sum(
                entry["workload_band_shift"] is False
                for entry in source_level_effects
            ),
        },
        "interpretation": (
            "A controlled fault that coincides with a change in achieved request rate "
            "means degraded observations were collected under a different workload "
            "condition than the corresponding normal observations. This is descriptive "
            "experimental-design context, not a causal estimate."
        ),
    }


def analyze_workload_robustness(
    paths: Sequence[str | Path],
    *,
    fault_paths: Sequence[str | Path] | None = None,
    low_max_rps: float = DEFAULT_LOW_MAX_RPS,
    medium_max_rps: float = DEFAULT_MEDIUM_MAX_RPS,
) -> dict[str, Any]:
    """Build a deterministic workload-stratified report with source/run as its unit.

    Workload bands use achieved request rate (request_count / window_seconds),
    never the requested interval. The requested preset is experiment metadata
    recovered from the source path and is reported separately from achieved bands.
    """
    _validate_band_boundaries(low_max_rps, medium_max_rps)
    normal_paths = {Path(path).resolve() for path in paths}
    fault_source_paths = {Path(path).resolve() for path in (fault_paths or ())}
    overlap = normal_paths & fault_source_paths
    if overlap:
        raise ValueError(
            "normal workload and fault telemetry inputs must be separate; "
            f"source supplied to both: {min(overlap, key=lambda item: item.as_posix())}"
        )
    coverage = qualify_telemetry(paths)
    original_paths: dict[str, str] = {}
    for value in paths:
        path = Path(value)
        canonical = path.resolve().as_posix()
        original = path.as_posix()
        original_paths[canonical] = min(original_paths.get(canonical, original), original)
    base_sources = {item["source"]: item for item in coverage["sources"]}
    ordered_paths = [Path(source) for source in coverage["source_ordering"]]
    rows_by_source: dict[Path, list[LoadedTelemetryRow]] = {}
    source_records = []
    for path in ordered_paths:
        rows, _issues, _blank_lines = load_observations_detailed(path)
        rows_by_source[path] = rows
        source_records.append(
            _source_record(
                path,
                original_paths.get(path.as_posix(), path.as_posix()),
                base_sources[path.as_posix()],
                rows,
                low_max_rps=low_max_rps,
                medium_max_rps=medium_max_rps,
            )
        )

    all_rows = [(path, row) for path, rows in rows_by_source.items() for row in rows]
    normal_source_bands = _source_band_records(
        rows_by_source,
        low_max_rps=low_max_rps,
        medium_max_rps=medium_max_rps,
    )
    band_summary = {}
    for band in WORKLOAD_BANDS:
        band_rows = [
            (path, row)
            for path, row in all_rows
            if _band_of(row, low_max_rps=low_max_rps, medium_max_rps=medium_max_rps) == band
        ]
        band_summary[band] = {
            "windows": len(band_rows),
            "source_runs": len({path for path, _row in band_rows}),
            "request_rate_rps": _summary(
                [
                    rate
                    for _path, row in band_rows
                    if (rate := _request_rate(row)) is not None
                ]
            ),
            "avg_latency_ms": _summary(
                [row.observation.avg_latency_ms for _path, row in band_rows]
            ),
            "error_rate_pct": _summary(
                [row.observation.error_rate_pct for _path, row in band_rows]
            ),
        }

    phase_summary = {}
    for phase in (*PHASES, "unlabelled"):
        phase_rows = [
            (path, row)
            for path, row in all_rows
            if (row.observation.experiment_phase or "unlabelled") == phase
        ]
        phase_summary[phase] = {
            "windows": len(phase_rows),
            "source_runs": len({path for path, _row in phase_rows}),
            "request_rate_rps": _summary(
                [
                    rate
                    for _path, row in phase_rows
                    if (rate := _request_rate(row)) is not None
                ]
            ),
        }

    preset_cross: dict[str, dict[str, Any]] = {}
    for source in source_records:
        preset = source["requested_workload_preset"]
        if preset is None:
            continue
        entry = preset_cross.setdefault(
            preset,
            {
                "sources": 0,
                "windows": 0,
                "windows_by_achieved_band": {band: 0 for band in WORKLOAD_BANDS},
            },
        )
        entry["sources"] += 1
        for band in WORKLOAD_BANDS:
            count = source["windows_by_achieved_band"][band]
            entry["windows"] += count
            entry["windows_by_achieved_band"][band] += count
    preset_cross = {
        preset: preset_cross[preset] for preset in WORKLOAD_PRESETS if preset in preset_cross
    }

    quality = coverage["quality"]
    issue_rows = quality["malformed_rows"] + quality["invalid_rows"]
    valid_rows = sum(source["valid_rows"] for source in source_records)
    quality_affected = any(quality.values())
    for source in coverage["input_sources"]:
        input_path = Path(source["source"])
        if _sha256(input_path) != source["sha256"]:
            raise RuntimeError(f"source changed while analysis was running: {input_path}")

    return {
        "experiment": (
            "ARES Phase 0.17 workload-stratified normal robustness "
            "and fault/workload confounding audit"
        ),
        "input_sources": [
            {
                **source,
                "input_path": original_paths.get(source["source"], source["source"]),
            }
            for source in coverage["input_sources"]
        ],
        "source_ordering": coverage["source_ordering"],
        "coverage_summary": coverage["aggregate"],
        "workload_band_config": {
            "classification_metric": "request_rate_rps = request_count / window_seconds",
            "low_max_rps": low_max_rps,
            "medium_max_rps": medium_max_rps,
            "bands": {
                "LOW": f"achieved request rate < {low_max_rps} rps",
                "MEDIUM": f"achieved request rate >= {low_max_rps} and < {medium_max_rps} rps",
                "HIGH": f"achieved request rate >= {medium_max_rps} rps",
            },
            "basis": (
                "Default boundaries are engineering analysis bands based on ARES's "
                "earlier empirical normal-load observations. They are not universal "
                "production limits or detector thresholds and are not silently "
                "changed based on new data."
            ),
        },
        "feature_contract": {
            "detector_features": list(DETECTOR_FEATURES),
            "context_only_metrics": ["request_rate_rps"],
        },
        "analysis_unit": {
            "primary": "source/run",
            "secondary": "window",
            "independence_statement": (
                "Source files are separate run contexts, not proof of statistical independence."
            ),
        },
        "sources": source_records,
        "band_summary": band_summary,
        "normal_source_means_by_achieved_band": normal_source_bands,
        "pairwise_normal_workload_comparisons": _pairwise_workload_comparisons(
            normal_source_bands
        ),
        "requested_preset_vs_achieved_band": preset_cross,
        "phase_request_rate_summary": phase_summary,
        "fault_workload_confounding": _fault_workload_audit(
            fault_paths,
            low_max_rps=low_max_rps,
            medium_max_rps=medium_max_rps,
        ),
        "data_quality": {
            "counts": quality,
            "valid_rows_analyzed": valid_rows,
            "malformed_or_invalid_rows_excluded_by_loader": issue_rows,
            "valid_rows_used_despite_load_issues": bool(issue_rows and valid_rows),
            "duplicate_valid_observations_retained": True,
            "issues_could_affect_descriptive_analysis": quality_affected,
            "analysis_note": (
                "Schema-valid rows are summarized. Malformed and invalid rows are "
                "counted and excluded by the shared loader; duplicate valid rows are "
                "retained, not deduplicated."
            ),
        },
        "interpretation_limits": [
            "Workload bands are engineering analysis bands derived from achieved "
            "request rate (request_count / window_seconds); they are not detector "
            "thresholds or universal production limits.",
            "Default band boundaries are based on ARES's earlier empirical normal-load "
            "observations and are not silently changed based on new data.",
            "Requested intervals are experiment metadata recovered from source paths; "
            "they are never treated as achieved request rates.",
            "Window counts and window distributions describe measurements nested within "
            "source/runs; they are not independent experiment counts.",
            "Source files are separate run contexts, not proof of statistical independence.",
            "Phase-level request-rate differences describe measured confounding between "
            "controlled fault injection and achieved workload; they are not causal "
            "estimates and no significance tests are performed.",
            "Configured fault values come only from fault metadata and are never "
            "inferred from measured outcomes.",
            "Pairwise normal workload comparisons summarize one normal mean per "
            "eligible source/run and describe association, not causation.",
            "The detector feature contract remains avg_latency_ms, error_rate_pct; "
            "request_rate_rps is workload context only and is excluded from "
            "detector-feature comparisons.",
            "This is descriptive evidence analysis: no p-values, confidence intervals, "
            "causal inference, classifier fitting, or model comparison are performed.",
            "EVALUATION_READY is an experiment-coverage status, not model approval, "
            "detector readiness, or production readiness.",
        ],
    }


def render_markdown(report: dict[str, Any]) -> str:
    config = report["workload_band_config"]
    lines = [
        "# Phase 0.17 Workload-Stratified Normal Robustness Analysis",
        "",
        f"**Coverage status: {report['coverage_summary']['evidence_status']}**",
        "",
        "This is descriptive analysis of achieved request rate "
        "(`request_count / window_seconds`) as workload context. Workload bands are "
        "engineering analysis bands, not detector thresholds or universal production limits.",
        "",
        "## Workload band configuration",
        "",
        f"- Classification metric: {config['classification_metric']}",
        f"- LOW: {config['bands']['LOW']}",
        f"- MEDIUM: {config['bands']['MEDIUM']}",
        f"- HIGH: {config['bands']['HIGH']}",
        f"- Basis: {config['basis']}",
        "",
        "## Source/run inventory",
        "",
        "| Source | Requested preset | Valid rows | LOW | MEDIUM | HIGH | Normal | Degraded | Recovery | Mean request rate (rps) |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for source in report["sources"]:
        bands = source["windows_by_achieved_band"]
        phases = source["windows_by_experiment_phase"]
        lines.append(
            f"| {source['source']} | {source['requested_workload_preset'] or 'n/a'} | "
            f"{source['valid_rows']} | {bands['LOW']} | {bands['MEDIUM']} | {bands['HIGH']} | "
            f"{phases['normal']} | {phases['degraded']} | {phases['recovery']} | "
            f"{_format(source['request_rate_rps']['mean'])} |"
        )
    lines.extend(
        [
            "",
            "## Detector feature statistics by achieved workload band",
            "",
            "Windows are nested observations within source/runs, not independent experiments.",
            "",
            "| Band | Windows | Source runs | Metric | Mean | Median | Population SD | Min | Max |",
            "|---|---:|---:|---|---:|---:|---:|---:|---:|",
        ]
    )
    for band in WORKLOAD_BANDS:
        entry = report["band_summary"][band]
        for metric in DETECTOR_FEATURES:
            stats = entry[metric]
            lines.append(
                f"| {band} | {entry['windows']} | {entry['source_runs']} | {metric} | "
                f"{_format(stats['mean'])} | {_format(stats['median'])} | "
                f"{_format(stats['population_sd'])} | {_format(stats['min'])} | {_format(stats['max'])} |"
            )
    lines.extend(
        [
            "",
            "## Requested preset vs achieved workload band",
            "",
            "The requested preset is experiment metadata recovered from the source path; "
            "the achieved band comes only from measured request rate.",
            "",
            "| Requested preset | Sources | Windows | LOW | MEDIUM | HIGH |",
            "|---|---:|---:|---:|---:|---:|",
        ]
    )
    if not report["requested_preset_vs_achieved_band"]:
        lines.append("| n/a | 0 | 0 | 0 | 0 | 0 |")
    for preset, entry in report["requested_preset_vs_achieved_band"].items():
        bands = entry["windows_by_achieved_band"]
        lines.append(
            f"| {preset} | {entry['sources']} | {entry['windows']} | "
            f"{bands['LOW']} | {bands['MEDIUM']} | {bands['HIGH']} |"
        )
    lines.extend(
        [
            "",
            "## Achieved request rate by experiment phase",
            "",
            "Phase-level differences describe measured confounding between controlled "
            "fault injection and achieved workload; they are not causal estimates.",
            "",
            "| Phase | Windows | Source runs | Mean | Median | Population SD | Min | Max |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for phase, entry in report["phase_request_rate_summary"].items():
        stats = entry["request_rate_rps"]
        lines.append(
            f"| {phase} | {entry['windows']} | {entry['source_runs']} | "
            f"{_format(stats['mean'])} | {_format(stats['median'])} | "
            f"{_format(stats['population_sd'])} | {_format(stats['min'])} | {_format(stats['max'])} |"
        )
    lines.extend(
        [
            "",
            "## Pairwise normal workload comparisons",
            "",
            "Each band value is an unweighted mean of eligible source/run means; windows "
            "are not pooled across runs. These comparisons describe observed association "
            "between achieved workload and telemetry and do not establish causation.",
            "",
            "| Comparison | Metric | Lower-band mean of source means | Higher-band mean of source means | Delta | Ratio |",
            "|---|---|---:|---:|---:|---:|",
        ]
    )
    for comparison in report["pairwise_normal_workload_comparisons"]:
        for metric, entry in comparison["metrics"].items():
            delta_key = {
                "request_rate_rps": "delta_rps",
                "avg_latency_ms": "delta_ms",
                "error_rate_pct": "delta_percentage_points",
            }[metric]
            ratio = _format(entry["ratio"]) if "ratio" in entry else "n/a"
            lines.append(
                f"| {comparison['comparison']} | {metric} | "
                f"{_format(entry['lower_band'])} | {_format(entry['higher_band'])} | "
                f"{_format(entry[delta_key])} | {ratio} |"
            )
    lines.extend(
        [
            "",
            "## Fault/workload confounding audit",
            "",
        ]
    )
    audit = report["fault_workload_confounding"]
    if audit["status"] == "not_requested":
        lines.append("Not requested; no Phase 0.15 fault results are included.")
    else:
        lines.extend(
            [
                audit["interpretation"],
                "",
                "### Source-level effects",
                "",
                "| Source | Configured profile | Normal mean rps | Degraded mean rps | Delta rps | Ratio | Normal band | Degraded band | Shift |",
                "|---|---|---:|---:|---:|---:|---|---|---|",
            ]
        )
        for entry in audit["source_level_effects"]:
            profile = entry["configured_fault_profile"]
            profile_label = (
                f"({profile['fault_latency_ms']}, {profile['fault_error_rate_pct']})"
                if profile["known"]
                else "unknown"
            )
            lines.append(
                f"| {entry['source']} | {profile_label} | "
                f"{_format(entry['normal_request_rate_rps']['mean'])} | "
                f"{_format(entry['degraded_request_rate_rps']['mean'])} | "
                f"{_format(entry['degraded_minus_normal_request_rate_delta_rps'])} | "
                f"{_format(entry['degraded_to_normal_request_rate_ratio'])} | "
                f"{entry['normal_band'] or 'n/a'} | {entry['degraded_band'] or 'n/a'} | "
                f"{entry['workload_band_shift'] if entry['workload_band_shift'] is not None else 'n/a'} |"
            )
        lines.extend(
            [
                "",
                "### Profile-level aggregates",
                "",
                "Each eligible source/run contributes one request-rate delta, irrespective "
                "of its number of windows. Direction counts are descriptive, not statistical tests.",
                "",
                "| Configured profile | Eligible source runs | Mean delta rps | Median | Population SD | Min | Max | Increased | Decreased | Zero |",
                "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for entry in audit["profile_aggregates"]:
            profile = entry["configured_fault_profile"]
            profile_label = (
                f"({profile['fault_latency_ms']}, {profile['fault_error_rate_pct']})"
                if profile["known"]
                else "unknown"
            )
            stats = entry["source_level_request_rate_delta_rps"]
            lines.append(
                f"| {profile_label} | {entry['eligible_source_runs']} | "
                f"{_format(stats['mean'])} | {_format(stats['median'])} | "
                f"{_format(stats['population_sd'])} | {_format(stats['min'])} | "
                f"{_format(stats['max'])} | "
                f"{entry['runs_where_degraded_request_rate_increased']} | "
                f"{entry['runs_where_degraded_request_rate_decreased']} | "
                f"{entry['runs_where_delta_is_zero']} |"
            )
        lines.extend(
            [
                "",
                "### Workload-band shifts",
                "",
                f"{audit['band_shift_summary']['source_profiles_with_shift']} of "
                f"{audit['band_shift_summary']['eligible_source_profiles']} eligible "
                "source/profile comparisons changed band, using median achieved request rate.",
                "",
                "Fault/request-rate differences are descriptive context. A fault condition "
                "that coincides with a rate change means normal and degraded observations "
                "were collected under different achieved workloads; this is not a causal estimate.",
            ]
        )
    lines.extend(
        [
            "",
            "## Data quality",
            "",
            "| Measure | Count |",
            "|---|---:|",
        ]
    )
    for key, count in report["data_quality"]["counts"].items():
        lines.append(f"| {key} | {count} |")
    lines.extend(
        [
            "",
            report["data_quality"]["analysis_note"],
            "Issues could affect descriptive summaries: "
            f"{report['data_quality']['issues_could_affect_descriptive_analysis']}.",
            "",
            "## Limitations",
            "",
        ]
    )
    lines.extend(f"- {item}" for item in report["interpretation_limits"])
    lines.extend(
        [
            "",
            "Phase 0.17 is descriptive workload-stratified evidence analysis. It does not "
            "prove detector generalization, statistical independence, production readiness, "
            "or superiority of any model.",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", help="Telemetry JSONL files or shell-style globs")
    parser.add_argument(
        "--fault-telemetry",
        nargs="+",
        default=None,
        help="Separate Phase 0.15 source files/globs for the fault/workload audit",
    )
    parser.add_argument(
        "--low-max-rps",
        type=float,
        default=DEFAULT_LOW_MAX_RPS,
        help="Upper boundary (exclusive) of the LOW achieved request-rate band",
    )
    parser.add_argument(
        "--medium-max-rps",
        type=float,
        default=DEFAULT_MEDIUM_MAX_RPS,
        help="Upper boundary (exclusive) of the MEDIUM achieved request-rate band",
    )
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    args = parser.parse_args()
    try:
        report = analyze_workload_robustness(
            _expand_inputs(args.paths),
            fault_paths=(
                _expand_inputs(args.fault_telemetry) if args.fault_telemetry else None
            ),
            low_max_rps=args.low_max_rps,
            medium_max_rps=args.medium_max_rps,
        )
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Workload robustness analysis failed: {exc}", file=sys.stderr)
        return 1
    args.output_dir.mkdir(parents=True, exist_ok=True)
    json_path = args.output_dir / "workload-robustness.json"
    markdown_path = args.output_dir / "workload-robustness.md"
    _write_json(json_path, report)
    markdown_path.write_text(render_markdown(report), encoding="utf-8", newline="\n")
    print(f"Analyzed {len(report['sources'])} source/run files")
    print(f"JSON: {json_path}")
    print(f"Markdown: {markdown_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
