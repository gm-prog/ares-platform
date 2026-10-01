"""Inventory controlled telemetry coverage without changing source observations."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import timezone
import glob
import hashlib
import json
from pathlib import Path
import statistics
import sys
from typing import Any, Sequence

try:
    from payment_telemetry import LoadedTelemetryRow, load_observations_detailed
except ModuleNotFoundError:  # Importable as scripts.qualify_telemetry_coverage.
    from scripts.payment_telemetry import LoadedTelemetryRow, load_observations_detailed

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "data/telemetry/training/phase-0.15"
EVIDENCE_TARGETS = {
    "normal_source_runs": 6,
    "minimum_normal_windows_per_source": 8,
    "degraded_source_runs": 3,
    "degraded_contexts": 3,
    "distinct_degraded_fault_profiles": 2,
}
DETECTOR_FEATURES = ("avg_latency_ms", "error_rate_pct")
OPTIONAL_FIELDS = (
    "packet_loss_pct",
    "cpu_usage_pct",
    "avg_success_latency_ms",
    "avg_error_latency_ms",
)
PHASES = ("normal", "degraded", "recovery")


def _timestamp_key(value: Any) -> str:
    parsed = value.timestamp
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _summary(values: Sequence[float]) -> dict[str, Any]:
    ordered = sorted(float(value) for value in values)
    if not ordered:
        return {
            "count": 0,
            "min": None,
            "max": None,
            "mean": None,
            "population_sd": None,
            "sample_sd": None,
            "unique_values": [],
        }
    return {
        "count": len(ordered),
        "min": ordered[0],
        "max": ordered[-1],
        "mean": statistics.fmean(ordered),
        "population_sd": statistics.pstdev(ordered),
        "sample_sd": statistics.stdev(ordered) if len(ordered) > 1 else None,
        "unique_values": sorted(set(ordered)),
    }


def _profile(observation: Any) -> tuple[float | None, float | None]:
    return observation.fault_latency_ms, observation.fault_error_rate_pct


def _profile_sort_key(profile: tuple[float | None, float | None]) -> tuple[Any, ...]:
    return tuple((value is None, 0.0 if value is None else value) for value in profile)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _issue_counts(path: Path, issues: Sequence[Any]) -> tuple[int, int]:
    malformed = 0
    invalid = 0
    with path.open("r", encoding="utf-8") as source:
        lines = source.readlines()
    for issue in issues:
        try:
            json.loads(lines[issue.line_number - 1])
        except (json.JSONDecodeError, IndexError):
            malformed += 1
        else:
            invalid += 1
    return malformed, invalid


def _row_identity(row: LoadedTelemetryRow) -> str:
    return json.dumps(
        row.observation.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _source_record(path: Path, rows: Sequence[LoadedTelemetryRow]) -> dict[str, Any]:
    by_phase = Counter(row.observation.experiment_phase for row in rows)
    ordered = sorted(rows, key=lambda row: (_timestamp_key(row.observation), row.line_number))
    start = _timestamp_key(ordered[0].observation) if ordered else None
    end = _timestamp_key(ordered[-1].observation) if ordered else None
    duration = None
    if ordered:
        first = ordered[0].observation.timestamp
        last = ordered[-1].observation.timestamp
        if first.tzinfo is None:
            first = first.replace(tzinfo=timezone.utc)
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        duration = (last - first).total_seconds()

    normal = [row.observation for row in rows if row.observation.experiment_phase == "normal"]
    rates = [
        item.request_count / item.window_seconds
        for item in normal
        if item.window_seconds > 0
    ]
    return {
        "source": path.as_posix(),
        "sha256": _sha256(path),
        "rows": len(rows),
        "normal_windows": by_phase["normal"],
        "degraded_windows": by_phase["degraded"],
        "recovery_windows": by_phase["recovery"],
        "unlabelled_windows": by_phase[None],
        "start_utc": start,
        "end_utc": end,
        "duration_seconds": duration,
        "normal_request_rate_rps": _summary(rates),
        "normal_request_rate_available_windows": len(rates),
    }


def _degraded_contexts(
    source_rows: dict[Path, list[LoadedTelemetryRow]],
) -> list[dict[str, Any]]:
    contexts: list[dict[str, Any]] = []
    for path in sorted(source_rows, key=lambda item: item.as_posix()):
        current: list[LoadedTelemetryRow] = []
        blocks: list[list[LoadedTelemetryRow]] = []
        for row in source_rows[path]:
            if row.observation.experiment_phase == "degraded":
                if current and row.line_number != current[-1].line_number + 1:
                    blocks.append(current)
                    current = []
                current.append(row)
            elif current:
                blocks.append(current)
                current = []
        if current:
            blocks.append(current)
        for index, block in enumerate(blocks, 1):
            counts = Counter(_profile(row.observation) for row in block)
            contexts.append(
                {
                    "source": path.as_posix(),
                    "context": index,
                    "windows": len(block),
                    "start_utc": min(_timestamp_key(row.observation) for row in block),
                    "end_utc": max(_timestamp_key(row.observation) for row in block),
                    "fault_profiles": [
                        {
                            "fault_latency_ms": profile[0],
                            "fault_error_rate_pct": profile[1],
                            "windows": count,
                        }
                        for profile, count in sorted(counts.items(), key=lambda pair: _profile_sort_key(pair[0]))
                    ],
                }
            )
    return sorted(
        contexts,
        key=lambda context: (context["start_utc"], context["source"], context["context"]),
    )


def _status(aggregate: dict[str, Any], source_records: Sequence[dict[str, Any]]) -> str:
    if aggregate["normal_source_runs"] < EVIDENCE_TARGETS["normal_source_runs"]:
        return "INSUFFICIENT_EVIDENCE"
    normal_depth_met = all(
        source["normal_windows"] >= EVIDENCE_TARGETS["minimum_normal_windows_per_source"]
        for source in source_records
        if source["normal_windows"] > 0
    )
    if (
        normal_depth_met
        and aggregate["degraded_source_runs"] >= EVIDENCE_TARGETS["degraded_source_runs"]
        and aggregate["degraded_contexts"] >= EVIDENCE_TARGETS["degraded_contexts"]
        and aggregate["distinct_degraded_fault_profiles"]
        >= EVIDENCE_TARGETS["distinct_degraded_fault_profiles"]
    ):
        return "EVALUATION_READY"
    return "PARTIAL_EVIDENCE"


def qualify_telemetry(paths: Sequence[str | Path]) -> dict[str, Any]:
    """Return deterministic source, feature, fault, and quality coverage."""
    resolved = sorted({Path(path).resolve() for path in paths}, key=lambda path: path.as_posix())
    if not resolved:
        raise ValueError("at least one telemetry JSONL source file is required")
    missing = [path for path in resolved if not path.is_file()]
    if missing:
        raise FileNotFoundError(f"telemetry source file does not exist: {missing[0]}")

    rows_by_source: dict[Path, list[LoadedTelemetryRow]] = {}
    quality = Counter()
    timestamp_counts: Counter[str] = Counter()
    identity_counts: Counter[str] = Counter()
    for path in resolved:
        rows, issues, blank_lines = load_observations_detailed(path)
        rows_by_source[path] = rows
        malformed, invalid = _issue_counts(path, issues)
        quality["malformed_rows"] += malformed
        quality["invalid_rows"] += invalid
        quality["blank_lines"] += blank_lines
        quality["load_issues"] += len(issues)
        for row in rows:
            timestamp_counts[_timestamp_key(row.observation)] += 1
            identity_counts[_row_identity(row)] += 1

    source_records = [_source_record(path, rows_by_source[path]) for path in resolved]
    source_records.sort(
        key=lambda source: (
            source["start_utc"] is None,
            source["start_utc"] or "",
            source["source"],
        )
    )
    all_rows = [
        (path, row)
        for path, rows in rows_by_source.items()
        for row in rows
    ]
    all_rows.sort(
        key=lambda item: (
            _timestamp_key(item[1].observation),
            item[0].as_posix(),
            item[1].line_number,
        )
    )
    normal_rows = [
        (path, row)
        for path, row in all_rows
        if row.observation.experiment_phase == "normal"
    ]
    degraded_rows = [
        (path, row)
        for path, row in all_rows
        if row.observation.experiment_phase == "degraded"
    ]
    recovery_rows = [
        (path, row)
        for path, row in all_rows
        if row.observation.experiment_phase == "recovery"
    ]

    feature_stats = {
        feature: _summary([getattr(row.observation, feature) for _path, row in normal_rows])
        for feature in DETECTOR_FEATURES
    }
    feature_stats["error_rate_pct"]["nonzero_normal_windows"] = sum(
        row.observation.error_rate_pct != 0 for _path, row in normal_rows
    )
    normal_rates = [
        row.observation.request_count / row.observation.window_seconds
        for _path, row in normal_rows
        if row.observation.window_seconds > 0
    ]
    optional_availability = {}
    for field in OPTIONAL_FIELDS:
        available = sum(getattr(row.observation, field) is not None for _path, row in all_rows)
        optional_availability[field] = {
            "available": available,
            "missing": len(all_rows) - available,
            "total_valid_rows": len(all_rows),
        }

    profiles = Counter(_profile(row.observation) for _path, row in degraded_rows)
    known_profiles = {profile for profile in profiles if None not in profile}
    contexts = _degraded_contexts(rows_by_source)
    degraded_sources = {
        path for path, row in degraded_rows if row.observation.experiment_phase == "degraded"
    }
    recovery_sources = {path for path, _row in recovery_rows}
    complete_sources = []
    for path, rows in rows_by_source.items():
        phases = {
            phase: [row for row in rows if row.observation.experiment_phase == phase]
            for phase in PHASES
        }
        if all(phases.values()):
            latest_normal = max(_timestamp_key(row.observation) for row in phases["normal"])
            earliest_degraded = min(_timestamp_key(row.observation) for row in phases["degraded"])
            latest_degraded = max(_timestamp_key(row.observation) for row in phases["degraded"])
            earliest_recovery = min(_timestamp_key(row.observation) for row in phases["recovery"])
            if latest_normal <= earliest_degraded and latest_degraded <= earliest_recovery:
                complete_sources.append(path.as_posix())
    complete_sources.sort()

    profile_contexts: Counter[tuple[float | None, float | None]] = Counter()
    profile_context_windows: Counter[tuple[float | None, float | None]] = Counter()
    contexts_by_source = Counter(context["source"] for context in contexts)
    for context in contexts:
        for profile_item in context["fault_profiles"]:
            profile = (
                profile_item["fault_latency_ms"],
                profile_item["fault_error_rate_pct"],
            )
            profile_contexts[profile] += 1
            profile_context_windows[profile] += profile_item["windows"]

    quality["duplicate_timestamps"] = sum(count - 1 for count in timestamp_counts.values() if count > 1)
    quality["exact_duplicate_observations"] = sum(
        count - 1 for count in identity_counts.values() if count > 1
    )
    normal_per_source = [source["normal_windows"] for source in source_records if source["normal_windows"]]
    aggregate = {
        "source_files": len(resolved),
        "normal_source_runs": sum(source["normal_windows"] > 0 for source in source_records),
        "degraded_source_runs": len(degraded_sources),
        "recovery_source_runs": len(recovery_sources),
        "total_normal_windows": len(normal_rows),
        "min_normal_windows_per_source": min(normal_per_source) if normal_per_source else None,
        "median_normal_windows_per_source": statistics.median(normal_per_source) if normal_per_source else None,
        "max_normal_windows_per_source": max(normal_per_source) if normal_per_source else None,
        "total_degraded_windows": len(degraded_rows),
        "degraded_contexts": len(contexts),
        "recovery_windows": len(recovery_rows),
        "sources_with_complete_normal_degraded_recovery_sequence_count": len(complete_sources),
        "sources_with_complete_normal_degraded_recovery_sequence": complete_sources,
        "distinct_degraded_fault_profiles": len(known_profiles),
        "normal_request_rate_rps": _summary(normal_rates),
        "normal_request_rate_available_windows": len(normal_rates),
    }
    aggregate["evidence_status"] = _status(aggregate, source_records)

    return {
        "input_sources": [
            {"source": path.as_posix(), "sha256": _sha256(path)} for path in resolved
        ],
        "evidence_targets": EVIDENCE_TARGETS,
        "source_ordering": [source["source"] for source in source_records],
        "sources": source_records,
        "aggregate": aggregate,
        "normal_feature_statistics": feature_stats,
        "normal_error_rate_nonzero_windows": feature_stats["error_rate_pct"]["nonzero_normal_windows"],
        "optional_field_availability": optional_availability,
        "degraded_fault_profiles": [
            {
                "fault_latency_ms": profile[0],
                "fault_error_rate_pct": profile[1],
                "windows": count,
                "contexts": profile_contexts[profile],
            }
            for profile, count in sorted(profiles.items(), key=lambda pair: _profile_sort_key(pair[0]))
        ],
        "degraded_contexts_by_fault_profile": [
            {
                "fault_latency_ms": profile[0],
                "fault_error_rate_pct": profile[1],
                "contexts": profile_contexts[profile],
                "windows": profile_context_windows[profile],
            }
            for profile in sorted(profile_contexts, key=_profile_sort_key)
        ],
        "degraded_contexts_by_source": [
            {"source": source, "contexts": count}
            for source, count in sorted(contexts_by_source.items())
        ],
        "degraded_contexts": contexts,
        "quality": dict(sorted(quality.items())),
        "limitations": [
            "A source file is a separate run context for ARES evaluation; this does not prove statistical independence.",
            "Evidence targets are practical prototype gates, not statistical guarantees or confidence thresholds.",
            "Configured fault values describe experiment settings and are never detector inputs; observed outcomes remain measured telemetry.",
            "packet_loss_pct remains unavailable unless network-layer loss is directly measured; HTTP errors and timeouts are not packet-loss measurements.",
            "cpu_usage_pct is collector-host diagnostic CPU, not payment-service CPU.",
            "Coverage status is not production readiness and does not establish detector generalization.",
        ],
    }


def render_markdown(report: dict[str, Any]) -> str:
    aggregate = report["aggregate"]
    lines = [
        "# Phase 0.15 Telemetry Evidence Coverage",
        "",
        f"**Evidence status: {aggregate['evidence_status']}**",
        "",
        "This status qualifies experiment coverage only. It is not detector or production readiness.",
        "",
        "## Source/run coverage",
        "",
        f"- Source files: {aggregate['source_files']}",
        f"- Normal source runs: {aggregate['normal_source_runs']}",
        f"- Degraded source runs: {aggregate['degraded_source_runs']}",
        f"- Recovery source runs: {aggregate['recovery_source_runs']}",
        f"- Normal windows: {aggregate['total_normal_windows']}",
        f"- Normal windows/source (min / median / max): {aggregate['min_normal_windows_per_source']} / {aggregate['median_normal_windows_per_source']} / {aggregate['max_normal_windows_per_source']}",
        f"- Degraded contexts/windows: {aggregate['degraded_contexts']} / {aggregate['total_degraded_windows']}",
        f"- Recovery windows: {aggregate['recovery_windows']}",
        f"- Complete normal → degraded → recovery sources: {len(aggregate['sources_with_complete_normal_degraded_recovery_sequence'])}",
        "",
        "## Sources",
        "",
        "| Source | Normal | Degraded | Recovery | Start UTC | End UTC | Duration seconds |",
        "|---|---:|---:|---:|---|---|---:|",
    ]
    for source in report["sources"]:
        lines.append(
            f"| {source['source']} | {source['normal_windows']} | {source['degraded_windows']} | {source['recovery_windows']} | {source['start_utc'] or 'n/a'} | {source['end_utc'] or 'n/a'} | {source['duration_seconds'] if source['duration_seconds'] is not None else 'n/a'} |"
        )
    lines.extend(["", "## Normal feature coverage", "", "| Feature | n | Min | Max | Mean | Population SD | Sample SD | Unique values |", "|---|---:|---:|---:|---:|---:|---:|---|"])
    for field, stats in report["normal_feature_statistics"].items():
        if field == "nonzero_normal_windows":
            continue
        lines.append(
            f"| {field} | {stats['count']} | {stats['min']} | {stats['max']} | {stats['mean']} | {stats['population_sd']} | {stats['sample_sd']} | {', '.join(map(str, stats['unique_values'])) or 'n/a'} |"
        )
    lines.extend(
        [
            "",
            f"Nonzero normal error-rate windows: {report['normal_error_rate_nonzero_windows']}",
            f"Normal request-rate distribution (derived request_count / window_seconds): {report['aggregate']['normal_request_rate_rps']}",
            "Request rate is workload context and is not part of the two-feature detector contract.",
            "",
            "## Optional telemetry availability",
            "",
            "| Field | Available | Missing | Valid rows |",
            "|---|---:|---:|---:|",
        ]
    )
    for field, availability in report["optional_field_availability"].items():
        lines.append(
            f"| {field} | {availability['available']} | {availability['missing']} | {availability['total_valid_rows']} |"
        )
    lines.extend(["", "## Configured degraded fault profiles", "", "Configured profile values are experiment metadata; measured error and latency remain observed outcomes.", "", "| Fault latency ms | Fault error rate % | Degraded windows | Contexts |", "|---:|---:|---:|---:|"])
    for profile in report["degraded_fault_profiles"]:
        lines.append(
            f"| {profile['fault_latency_ms'] if profile['fault_latency_ms'] is not None else 'unknown'} | {profile['fault_error_rate_pct'] if profile['fault_error_rate_pct'] is not None else 'unknown'} | {profile['windows']} | {profile['contexts']} |"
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
    for key, count in report["quality"].items():
        lines.append(f"| {key} | {count} |")
    lines.extend(["", "## Evidence targets", "", "These are project-specific engineering targets, not statistical guarantees.", ""])
    for target, value in report["evidence_targets"].items():
        lines.append(f"- {target}: {value}")
    lines.extend(["", "## Limitations", ""])
    lines.extend(f"- {limitation}" for limitation in report["limitations"])
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", help="Telemetry JSONL source files")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    args = parser.parse_args()
    paths = []
    for pattern in args.paths:
        matches = sorted(glob.glob(pattern))
        paths.extend(matches if matches else [pattern])
    try:
        report = qualify_telemetry(paths)
    except (OSError, ValueError) as exc:
        print(f"Coverage qualification failed: {exc}", file=sys.stderr)
        return 1
    args.output_dir.mkdir(parents=True, exist_ok=True)
    json_path = args.output_dir / "coverage.json"
    markdown_path = args.output_dir / "coverage.md"
    _write_json(json_path, report)
    markdown_path.write_text(render_markdown(report), encoding="utf-8", newline="\n")
    print(f"Evidence status: {report['aggregate']['evidence_status']}")
    print(f"JSON: {json_path}")
    print(f"Markdown: {markdown_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
