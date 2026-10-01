"""Descriptively analyze controlled telemetry by source/run and fault profile."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import glob
import hashlib
import json
from pathlib import Path
import statistics
import sys
from typing import Any, Sequence

try:
    from payment_telemetry import LoadedTelemetryRow, load_observations_detailed
    from qualify_telemetry_coverage import qualify_telemetry
except ModuleNotFoundError:  # Importable as scripts.analyze_telemetry_evidence.
    from scripts.payment_telemetry import LoadedTelemetryRow, load_observations_detailed
    from scripts.qualify_telemetry_coverage import qualify_telemetry

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "data/telemetry/training/phase-0.16"
PHASES = ("normal", "degraded", "recovery")
METRICS = ("avg_latency_ms", "error_rate_pct", "request_rate_rps")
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


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _metric_value(row: LoadedTelemetryRow, metric: str) -> float | None:
    observation = row.observation
    if metric == "request_rate_rps":
        if observation.window_seconds <= 0:
            return None
        return observation.request_count / observation.window_seconds
    return float(getattr(observation, metric))


def _phase_statistics(rows: Sequence[LoadedTelemetryRow]) -> dict[str, Any]:
    result = {
        metric: _summary(
            [value for row in rows if (value := _metric_value(row, metric)) is not None]
        )
        for metric in METRICS
    }
    result["windows"] = len(rows)
    result["source_line_range"] = (
        {"first": min(row.line_number for row in rows), "last": max(row.line_number for row in rows)}
        if rows
        else None
    )
    return result


def _profile(row: LoadedTelemetryRow) -> tuple[float | None, float | None]:
    return row.observation.fault_latency_ms, row.observation.fault_error_rate_pct


def _profile_sort_key(profile: tuple[float | None, float | None]) -> tuple[Any, ...]:
    return tuple((value is None, 0.0 if value is None else value) for value in profile)


def _profile_object(profile: tuple[float | None, float | None]) -> dict[str, Any]:
    return {
        "fault_latency_ms": profile[0],
        "fault_error_rate_pct": profile[1],
        "complete_configured_profile": profile[0] is not None and profile[1] is not None,
    }


def _effects(normal: dict[str, Any], degraded: dict[str, Any]) -> dict[str, Any]:
    effects = {}
    for metric in DETECTOR_FEATURES:
        before = normal[metric]
        after = degraded[metric]
        mean_delta = (
            after["mean"] - before["mean"]
            if before["mean"] is not None and after["mean"] is not None
            else None
        )
        median_delta = (
            after["median"] - before["median"]
            if before["median"] is not None and after["median"] is not None
            else None
        )
        effect = {"mean_delta": mean_delta, "median_delta": median_delta}
        if metric == "avg_latency_ms":
            effect["mean_ratio"] = (
                after["mean"] / before["mean"]
                if before["mean"] not in (None, 0)
                and after["mean"] is not None
                else None
            )
        else:
            effect["mean_delta_percentage_points"] = mean_delta
            effect["median_delta_percentage_points"] = median_delta
        effects[metric] = effect
    return effects


def _recovery_comparison(
    normal: dict[str, Any],
    degraded: dict[str, Any],
    recovery: dict[str, Any],
    *,
    sequence_complete: bool,
) -> dict[str, Any]:
    comparisons = {}
    for metric in DETECTOR_FEATURES:
        normal_mean = normal[metric]["mean"]
        degraded_mean = degraded[metric]["mean"]
        recovery_mean = recovery[metric]["mean"]
        if normal_mean is None or degraded_mean is None or recovery_mean is None:
            distance_normal = None
            distance_degraded = None
            classification = "inconclusive"
        else:
            distance_normal = abs(recovery_mean - normal_mean)
            distance_degraded = abs(recovery_mean - degraded_mean)
            if not sequence_complete:
                classification = "inconclusive"
            elif distance_normal < distance_degraded:
                classification = "returned_toward_normal"
            elif distance_normal > distance_degraded:
                classification = "remained_degraded"
            else:
                classification = "inconclusive"
        comparisons[metric] = {
            "recovery_mean_minus_normal_mean": (
                recovery_mean - normal_mean
                if recovery_mean is not None and normal_mean is not None
                else None
            ),
            "recovery_mean_minus_degraded_mean": (
                recovery_mean - degraded_mean
                if recovery_mean is not None and degraded_mean is not None
                else None
            ),
            "distance_to_normal_mean": distance_normal,
            "distance_to_degraded_mean": distance_degraded,
            "classification": classification,
        }
    return comparisons


def _source_record(
    path: Path,
    input_path: str,
    base: dict[str, Any],
    rows: Sequence[LoadedTelemetryRow],
) -> dict[str, Any]:
    phases = {
        phase: sorted(
            (row for row in rows if row.observation.experiment_phase == phase),
            key=_timestamp_key,
        )
        for phase in PHASES
    }
    complete_sequence = False
    if all(phases[phase] for phase in PHASES):
        complete_sequence = (
            _timestamp_key(phases["normal"][-1]) <= _timestamp_key(phases["degraded"][0])
            and _timestamp_key(phases["degraded"][-1]) <= _timestamp_key(phases["recovery"][0])
        )

    phase_stats = {phase: _phase_statistics(phases[phase]) for phase in PHASES}
    normal_stats = phase_stats["normal"]
    degraded_stats = phase_stats["degraded"]
    recovery_stats = phase_stats["recovery"]
    effects = _effects(normal_stats, degraded_stats)
    recovery = _recovery_comparison(
        normal_stats,
        degraded_stats,
        recovery_stats,
        sequence_complete=complete_sequence,
    )

    degraded_by_profile: dict[tuple[float | None, float | None], list[LoadedTelemetryRow]] = defaultdict(list)
    for row in phases["degraded"]:
        degraded_by_profile[_profile(row)].append(row)
    profiles = []
    last_degraded_key = max(
        (_timestamp_key(row) for row in phases["degraded"]), default=None
    )
    for profile in sorted(degraded_by_profile, key=_profile_sort_key):
        profile_stats = _phase_statistics(degraded_by_profile[profile])
        profile_effects = _effects(normal_stats, profile_stats)
        profile_is_last = max(
            (_timestamp_key(row) for row in degraded_by_profile[profile]), default=None
        ) == last_degraded_key
        profile_sequence_complete = complete_sequence and profile_is_last
        profile_recovery = _recovery_comparison(
            normal_stats,
            profile_stats,
            recovery_stats,
            sequence_complete=profile_sequence_complete,
        )
        profiles.append(
            {
                "configured_fault_profile": _profile_object(profile),
                "degraded_windows": len(degraded_by_profile[profile]),
                "degraded_statistics": profile_stats,
                "effects_vs_normal": profile_effects,
                "recovery_vs_profile": profile_recovery,
                "recovery_comparison_eligible": profile_sequence_complete,
            }
        )

    return {
        "source": path.as_posix(),
        "input_path": input_path,
        "sha256": base["sha256"],
        "valid_rows": len(rows),
        "normal_windows": len(phases["normal"]),
        "degraded_windows": len(phases["degraded"]),
        "recovery_windows": len(phases["recovery"]),
        "unlabelled_windows": sum(
            row.observation.experiment_phase is None for row in rows
        ),
        "has_normal_phase": bool(phases["normal"]),
        "has_degraded_phase": bool(phases["degraded"]),
        "has_recovery_phase": bool(phases["recovery"]),
        "complete_normal_degraded_recovery_sequence": complete_sequence,
        "start_utc": base["start_utc"],
        "end_utc": base["end_utc"],
        "duration_seconds": base["duration_seconds"],
        "normal_request_rate_summary": normal_stats["request_rate_rps"],
        "phase_statistics": phase_stats,
        "degraded_by_configured_profile": profiles,
        "degraded_vs_normal": effects,
        "recovery_vs_normal_and_degraded": recovery,
    }


def _recovery_classification_counts(
    source_records: Sequence[dict[str, Any]], metric: str
) -> dict[str, int]:
    counts = Counter()
    for source in source_records:
        comparison = source["recovery_vs_normal_and_degraded"][metric]
        if source["complete_normal_degraded_recovery_sequence"]:
            counts[comparison["classification"]] += 1
    return dict(sorted(counts.items()))


def _profile_aggregates(source_records: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    by_profile: dict[tuple[float | None, float | None], list[tuple[dict[str, Any], dict[str, Any]]]] = defaultdict(list)
    for source in source_records:
        for profile_record in source["degraded_by_configured_profile"]:
            configured = profile_record["configured_fault_profile"]
            key = (configured["fault_latency_ms"], configured["fault_error_rate_pct"])
            if source["has_normal_phase"]:
                by_profile[key].append((source, profile_record))

    results = []
    for profile in sorted(by_profile, key=_profile_sort_key):
        source_entries = by_profile[profile]
        directional = {}
        source_effects = {}
        recovery_directions = {}
        for metric in DETECTOR_FEATURES:
            deltas = [
                entry["effects_vs_normal"][metric]["mean_delta"]
                for _source, entry in source_entries
                if entry["effects_vs_normal"][metric]["mean_delta"] is not None
            ]
            increased = sum(delta > 0 for delta in deltas)
            source_effects[metric] = {
                "source_level_mean_delta": _summary(deltas),
                "minimum_source_level_delta": min(deltas) if deltas else None,
                "maximum_source_level_delta": max(deltas) if deltas else None,
            }
            directional[metric] = {
                "eligible_source_runs": len(deltas),
                "degraded_greater_than_normal_source_runs": increased,
                "directional_consistency": increased / len(deltas) if deltas else None,
            }

            recovery_entries = [
                (source, entry)
                for source, entry in source_entries
                if entry["recovery_comparison_eligible"]
            ]
            recovery_counts = Counter(
                entry["recovery_vs_profile"][metric]["classification"]
                for _source, entry in recovery_entries
            )
            recovery_directions[metric] = {
                "eligible_source_runs": len(recovery_entries),
                "classification_counts": dict(sorted(recovery_counts.items())),
                "returned_toward_normal_source_runs": recovery_counts["returned_toward_normal"],
                "returned_toward_normal_proportion": (
                    recovery_counts["returned_toward_normal"] / len(recovery_entries)
                    if recovery_entries
                    else None
                ),
            }

        results.append(
            {
                "configured_fault_profile": _profile_object(profile),
                "source_runs": len(source_entries),
                "degraded_windows": sum(entry["degraded_windows"] for _source, entry in source_entries),
                "source_level_effects": source_effects,
                "directional_consistency": directional,
                "recovery_toward_normal": recovery_directions,
            }
        )
    return results


def _phase_aggregates(
    source_records: Sequence[dict[str, Any]], rows_by_source: dict[Path, list[LoadedTelemetryRow]]
) -> dict[str, Any]:
    source_level = {}
    window_level = {}
    for phase in PHASES:
        phase_rows = [
            row
            for rows in rows_by_source.values()
            for row in rows
            if row.observation.experiment_phase == phase
        ]
        phase_sources = [source for source in source_records if source[f"has_{phase}_phase"]]
        source_level[phase] = {"source_runs": len(phase_sources), "metrics": {}}
        window_level[phase] = {"windows": len(phase_rows), "metrics": {}}
        for metric in METRICS:
            source_means = [
                source["phase_statistics"][phase][metric]["mean"]
                for source in phase_sources
                if source["phase_statistics"][phase][metric]["mean"] is not None
            ]
            window_values = [
                value
                for row in phase_rows
                if (value := _metric_value(row, metric)) is not None
            ]
            source_level[phase]["metrics"][metric] = _summary(source_means)
            window_level[phase]["metrics"][metric] = _summary(window_values)
    return {
        "source_level_means": source_level,
        "window_level_descriptive_only": window_level,
    }


def analyze_telemetry(paths: Sequence[str | Path]) -> dict[str, Any]:
    """Build a deterministic empirical report with source/run as its main unit."""
    original_paths: dict[str, str] = {}
    for value in paths:
        path = Path(value)
        canonical = path.resolve().as_posix()
        original = path.as_posix()
        original_paths[canonical] = min(original_paths.get(canonical, original), original)
    coverage = qualify_telemetry(paths)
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
            )
        )

    profile_results = _profile_aggregates(source_records)
    phase_results = _phase_aggregates(source_records, rows_by_source)
    quality = coverage["quality"]
    issue_rows = quality["malformed_rows"] + quality["invalid_rows"]
    valid_rows = sum(source["valid_rows"] for source in source_records)
    quality_affected = any(quality.values())
    for source in coverage["input_sources"]:
        input_path = Path(source["source"])
        if _sha256(input_path) != source["sha256"]:
            raise RuntimeError(f"source changed while analysis was running: {input_path}")

    return {
        "input_sources": [
            {
                **source,
                "input_path": original_paths.get(source["source"], source["source"]),
            }
            for source in coverage["input_sources"]
        ],
        "source_ordering": coverage["source_ordering"],
        "evidence_status": coverage["aggregate"]["evidence_status"],
        "evidence_targets": coverage["evidence_targets"],
        "coverage_summary": coverage["aggregate"],
        "analysis_unit": {
            "primary": "source/run",
            "secondary": "window",
            "independence_statement": "Source files are separate run contexts, not proof of statistical independence.",
        },
        "feature_contract": {
            "detector_features": list(DETECTOR_FEATURES),
            "context_only_metrics": ["request_rate_rps"],
        },
        "sources": source_records,
        "phase_aggregates": phase_results,
        "configured_fault_profile_analysis": profile_results,
        "recovery_classification_counts_by_feature": {
            metric: _recovery_classification_counts(source_records, metric)
            for metric in DETECTOR_FEATURES
        },
        "optional_field_availability": coverage["optional_field_availability"],
        "data_quality": {
            "counts": quality,
            "valid_rows_analyzed": valid_rows,
            "malformed_or_invalid_rows_excluded_by_loader": issue_rows,
            "valid_rows_used_despite_load_issues": bool(issue_rows and valid_rows),
            "duplicate_valid_observations_retained": True,
            "issues_could_affect_descriptive_analysis": quality_affected,
            "analysis_note": "Schema-valid rows are summarized. Malformed and invalid rows are counted and excluded by the shared loader; duplicate valid rows are retained, not deduplicated.",
        },
        "interpretation_limits": [
            "Window counts and window distributions describe measurements nested within source/runs; they are not independent experiment counts.",
            "Profile-level effects summarize one effect per eligible source/run, so a run with more windows does not receive more across-run weight.",
            "Configured fault profiles come only from fault metadata. Missing metadata remains unknown and is never inferred from measured outcomes.",
            "Recovery classification compares absolute distance of the recovery mean to the source-local normal and degraded means. A tie is inconclusive; no tolerance is applied.",
            "Descriptive consistency is not a statistical significance test and does not establish causation.",
            "Rows without an explicit experiment_phase remain counted as valid source rows but are not assigned to a phase.",
            "request_rate_rps is workload context only and is excluded from detector-feature comparisons.",
            "packet_loss_pct remains unavailable unless directly measured on the relevant network flow; HTTP errors and timeouts are not packet loss.",
            "cpu_usage_pct is collector-host diagnostic CPU, not payment-service CPU.",
            "EVALUATION_READY is an experiment-coverage status, not model approval, detector readiness, or production readiness.",
        ],
    }


def _format(value: Any) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:.6g}"
    return str(value)


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Phase 0.16 Empirical Telemetry Evidence Analysis",
        "",
        f"**Phase 0.15 evidence status: {report['evidence_status']}**",
        "",
        "This is descriptive analysis. A source/run is the primary analysis unit; windows are secondary measurements nested within that run and are not independent experiments.",
        "",
        "## Source/run inventory",
        "",
        "| Source | SHA-256 | Valid rows | Normal | Degraded | Recovery | Complete sequence | Start UTC | End UTC | Duration s |",
        "|---|---|---:|---:|---:|---:|---|---|---|---:|",
    ]
    for source in report["sources"]:
        lines.append(
            f"| {source['source']} | {source['sha256']} | {source['valid_rows']} | {source['normal_windows']} | {source['degraded_windows']} | {source['recovery_windows']} | {source['complete_normal_degraded_recovery_sequence']} | {source['start_utc'] or 'n/a'} | {source['end_utc'] or 'n/a'} | {_format(source['duration_seconds'])} |"
        )
    lines.extend(["", "## Per-source phase statistics", "", "Mean, median and population SD are calculated over valid windows within each source/run. The row count is window count, not independent experiment count.", ""])
    for source in report["sources"]:
        lines.extend([f"### {source['source']}", "", "| Phase | Metric | Windows | Mean | Median | Population SD | Min | Max |", "|---|---|---:|---:|---:|---:|---:|---:|"])
        for phase in PHASES:
            for metric in METRICS:
                stats = source["phase_statistics"][phase][metric]
                lines.append(
                    f"| {phase} | {metric} | {stats['count']} | {_format(stats['mean'])} | {_format(stats['median'])} | {_format(stats['population_sd'])} | {_format(stats['min'])} | {_format(stats['max'])} |"
                )
        lines.extend(["", "| Detector feature | Degraded mean delta | Degraded median delta | Latency mean ratio |", "|---|---:|---:|---:|"])
        for metric in DETECTOR_FEATURES:
            effect = source["degraded_vs_normal"][metric]
            lines.append(
                f"| {metric} | {_format(effect['mean_delta'])}{' pp' if metric == 'error_rate_pct' and effect['mean_delta'] is not None else ''} | {_format(effect['median_delta'])}{' pp' if metric == 'error_rate_pct' and effect['median_delta'] is not None else ''} | {_format(effect.get('mean_ratio')) if metric == 'avg_latency_ms' else 'n/a'} |"
            )
        lines.append("")

    lines.extend(["## Configured degraded profile analysis", "", "Across-profile deltas give each eligible source/run one contribution, regardless of its number of windows. Latency deltas are milliseconds; error-rate deltas are percentage points. Fault settings are metadata and are not inferred from observations.", ""])
    if not report["configured_fault_profile_analysis"]:
        lines.append("No degraded source/run with a normal baseline and profile metadata was available.")
    for profile in report["configured_fault_profile_analysis"]:
        configured = profile["configured_fault_profile"]
        lines.extend([
            f"### Fault profile: latency={_format(configured['fault_latency_ms'])} ms, error rate={_format(configured['fault_error_rate_pct'])}%",
            "",
            f"- Source/runs: {profile['source_runs']}; degraded windows: {profile['degraded_windows']} (windows are not independent samples).",
            "",
            "| Feature | Source-level mean delta: mean / median / population SD | Min | Max | Increased vs normal (n/N) | Consistency | Recovery toward normal (n/N) |",
            "|---|---|---:|---:|---:|---:|---:|",
        ])
        for metric in DETECTOR_FEATURES:
            effects = profile["source_level_effects"][metric]
            summary = effects["source_level_mean_delta"]
            direction = profile["directional_consistency"][metric]
            recovery = profile["recovery_toward_normal"][metric]
            increased = (
                f"{direction['degraded_greater_than_normal_source_runs']}/{direction['eligible_source_runs']}"
                if direction["eligible_source_runs"]
                else "n/a"
            )
            returned = (
                f"{recovery['returned_toward_normal_source_runs']}/{recovery['eligible_source_runs']}"
                if recovery["eligible_source_runs"]
                else "n/a"
            )
            lines.append(
                f"| {metric} | {_format(summary['mean'])} / {_format(summary['median'])} / {_format(summary['population_sd'])} | {_format(effects['minimum_source_level_delta'])} | {_format(effects['maximum_source_level_delta'])} | {increased} | {_format(direction['directional_consistency'])} | {returned} |"
            )
        lines.append("")

    lines.extend(["## Recovery", "", "For each source and detector feature, recovery is classified by comparing its absolute distance to that source's normal and degraded means. Closer to normal means `returned_toward_normal`; closer to degraded means `remained_degraded`; equal distances or unavailable means are `inconclusive`. No arbitrary tolerance is used.", ""])
    lines.extend(["| Source | Feature | Recovery − normal | Recovery − degraded | Distance to normal | Distance to degraded | Classification |", "|---|---|---:|---:|---:|---:|---|"])
    for source in report["sources"]:
        for metric in DETECTOR_FEATURES:
            result = source["recovery_vs_normal_and_degraded"][metric]
            suffix = " pp" if metric == "error_rate_pct" else " ms"
            lines.append(
                f"| {source['source']} | {metric} | {_format(result['recovery_mean_minus_normal_mean'])}{suffix if result['recovery_mean_minus_normal_mean'] is not None else ''} | {_format(result['recovery_mean_minus_degraded_mean'])}{suffix if result['recovery_mean_minus_degraded_mean'] is not None else ''} | {_format(result['distance_to_normal_mean'])} | {_format(result['distance_to_degraded_mean'])} | {result['classification']} |"
            )
    lines.extend(["", "## Source-level phase summaries", "", "Each source contributes its phase mean once. Window-level summaries below are descriptive only.", "", "| Phase | Metric | Source runs | Across-source mean of source means | Median | Population SD |", "|---|---|---:|---:|---:|---:|"])
    for phase in PHASES:
        aggregate = report["phase_aggregates"]["source_level_means"][phase]
        for metric in METRICS:
            summary = aggregate["metrics"][metric]
            lines.append(
                f"| {phase} | {metric} | {aggregate['source_runs']} | {_format(summary['mean'])} | {_format(summary['median'])} | {_format(summary['population_sd'])} |"
            )

    lines.extend(["", "## Optional telemetry and data quality", "", "| Optional field | Available | Missing | Valid rows |", "|---|---:|---:|---:|"])
    for field, availability in report["optional_field_availability"].items():
        lines.append(
            f"| {field} | {availability['available']} | {availability['missing']} | {availability['total_valid_rows']} |"
        )
    lines.extend(["", "`packet_loss_pct` remains unavailable unless measured directly on the relevant network flow. `cpu_usage_pct` is collector-host diagnostic CPU, not payment-service CPU.", "", f"Quality counts: {json.dumps(report['data_quality']['counts'], sort_keys=True)}", "", report["data_quality"]["analysis_note"], f"Issues could affect descriptive summaries: {report['data_quality']['issues_could_affect_descriptive_analysis']}.", "", "## Evidence interpretation", "", f"Phase 0.15 coverage status: **{report['evidence_status']}**. `EVALUATION_READY` means only that project evidence targets were met; it does not approve a model or establish detector or production readiness.", "", "## Limitations", ""])
    lines.extend(f"- {item}" for item in report["interpretation_limits"])
    lines.extend(["", "Phase 0.16 is descriptive empirical evidence analysis. It does not prove detector generalization, statistical independence, production readiness, or superiority of any model.", ""])
    return "\n".join(lines)


def _expand_inputs(patterns: Sequence[str]) -> list[str]:
    expanded = []
    for pattern in patterns:
        matches = sorted(glob.glob(pattern))
        expanded.extend(matches if matches else [pattern])
    return expanded


def _write_json(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", help="Telemetry JSONL files or shell-style globs")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    args = parser.parse_args()
    try:
        report = analyze_telemetry(_expand_inputs(args.paths))
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Telemetry evidence analysis failed: {exc}", file=sys.stderr)
        return 1
    args.output_dir.mkdir(parents=True, exist_ok=True)
    json_path = args.output_dir / "evidence-analysis.json"
    markdown_path = args.output_dir / "evidence-analysis.md"
    _write_json(json_path, report)
    markdown_path.write_text(render_markdown(report), encoding="utf-8", newline="\n")
    print(f"Evidence status: {report['evidence_status']}")
    print(f"Analyzed {len(report['sources'])} source/run files")
    print(f"JSON: {json_path}")
    print(f"Markdown: {markdown_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
