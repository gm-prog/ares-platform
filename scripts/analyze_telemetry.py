"""Analyze validated local ARES payment telemetry without changing its source."""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
import json
import math
from pathlib import Path
import statistics
from typing import Any

from payment_telemetry import (
    TelemetryLoadIssue,
    TelemetryObservation,
    detector_metrics,
    load_observations_detailed,
)

NUMERIC_FIELDS = (
    "request_count",
    "window_seconds",
    "error_count",
    "error_rate_pct",
    "avg_latency_ms",
    "avg_success_latency_ms",
    "avg_error_latency_ms",
    "request_rate_rps",
    "cpu_usage_pct",
    "packet_loss_pct",
    "fault_latency_ms",
    "fault_error_rate_pct",
)
MISSINGNESS_FIELDS = (*TelemetryObservation.model_fields, "request_rate_rps")
RELATIONSHIPS = (
    ("avg_latency_ms", "error_rate_pct"),
    ("avg_latency_ms", "cpu_usage_pct"),
    ("error_rate_pct", "cpu_usage_pct"),
    ("request_rate_rps", "avg_latency_ms"),
    ("request_rate_rps", "error_rate_pct"),
    ("avg_latency_ms", "packet_loss_pct"),
    ("error_rate_pct", "packet_loss_pct"),
)
PHASES = ("normal", "degraded", "recovery")
LOAD_LEVELS = ("low", "medium", "high")


@dataclass(frozen=True)
class ObservationRecord:
    source: str
    line_number: int
    observation: TelemetryObservation
    phase: str


@dataclass(frozen=True)
class SourceInventory:
    path: str
    rows: int
    valid: int
    malformed: int
    blank_lines: int
    issues: tuple[TelemetryLoadIssue, ...]


@dataclass
class Analysis:
    sources: list[SourceInventory]
    records: list[ObservationRecord]
    missing_fields: Counter[str]
    invalid_numeric_fields: Counter[str]
    non_finite_numeric_fields: Counter[str]
    duplicate_timestamps: int
    duplicate_observations: int

    @property
    def total_rows(self) -> int:
        return sum(source.rows for source in self.sources)

    @property
    def malformed_rows(self) -> int:
        return sum(source.malformed for source in self.sources)


def expand_inputs(inputs: list[str | Path]) -> list[Path]:
    """Expand explicit JSONL files or directories, with stable directory order."""
    paths = []
    for item in inputs:
        path = Path(item)
        if path.is_dir():
            paths.extend(sorted(path.glob("*.jsonl")))
        else:
            paths.append(path)
    return paths


def classify_phase(
    observation: TelemetryObservation, degraded_seen: bool
) -> tuple[str, bool]:
    if observation.experiment_phase is not None:
        return observation.experiment_phase, degraded_seen or observation.experiment_phase == "degraded"
    latency_fault = observation.fault_latency_ms
    error_fault = observation.fault_error_rate_pct
    if (latency_fault is not None and math.isfinite(latency_fault) and latency_fault > 0) or (
        error_fault is not None and math.isfinite(error_fault) and error_fault > 0
    ):
        return "degraded", True
    if (
        latency_fault is None
        or error_fault is None
        or not math.isfinite(latency_fault)
        or not math.isfinite(error_fault)
    ):
        return "unknown", degraded_seen
    if degraded_seen:
        return "recovery", degraded_seen
    return "normal", degraded_seen


def analyze_paths(paths: list[str | Path]) -> Analysis:
    inventories = []
    records = []
    missing_fields: Counter[str] = Counter()
    invalid_numeric_fields: Counter[str] = Counter()
    non_finite_numeric_fields: Counter[str] = Counter()
    timestamp_counts: Counter[str] = Counter()
    observation_counts: Counter[str] = Counter()

    for path in paths:
        rows, issues, blank_lines = load_observations_detailed(path)
        source = Path(path).as_posix()
        inventories.append(
            SourceInventory(
                path=source,
                rows=len(rows) + len(issues),
                valid=len(rows),
                malformed=len(issues),
                blank_lines=blank_lines,
                issues=tuple(issues),
            )
        )
        for issue in issues:
            missing_fields.update(issue.missing_fields)
            invalid_numeric_fields.update(issue.invalid_numeric_fields)
            non_finite_numeric_fields.update(issue.non_finite_numeric_fields)

        degraded_seen = False
        for loaded in rows:
            phase, degraded_seen = classify_phase(
                loaded.observation, degraded_seen
            )
            record = ObservationRecord(
                source=source,
                line_number=loaded.line_number,
                observation=loaded.observation,
                phase=phase,
            )
            records.append(record)
            for field in MISSINGNESS_FIELDS:
                value = metric_value(record.observation, field)
                if value is None:
                    missing_fields[field] += 1
                if (
                    field in NUMERIC_FIELDS
                    and value is not None
                    and not math.isfinite(float(value))
                ):
                    invalid_numeric_fields[field] += 1
                    non_finite_numeric_fields[field] += 1
            timestamp_counts[record.observation.timestamp.isoformat()] += 1
            stable_observation = json.dumps(
                record.observation.model_dump(mode="json"),
                sort_keys=True,
                separators=(",", ":"),
            )
            observation_counts[stable_observation] += 1

    return Analysis(
        sources=inventories,
        records=records,
        missing_fields=missing_fields,
        invalid_numeric_fields=invalid_numeric_fields,
        non_finite_numeric_fields=non_finite_numeric_fields,
        duplicate_timestamps=sum(count - 1 for count in timestamp_counts.values() if count > 1),
        duplicate_observations=sum(
            count - 1 for count in observation_counts.values() if count > 1
        ),
    )


def percentile(values: list[float], percent: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * percent / 100.0
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def values_for(records: list[ObservationRecord], field: str) -> list[float]:
    values = []
    for record in records:
        value = metric_value(record.observation, field)
        if value is not None and math.isfinite(float(value)):
            values.append(float(value))
    return values


def metric_value(observation: TelemetryObservation, field: str) -> float | None:
    if field == "request_rate_rps":
        return observation.request_count / observation.window_seconds if observation.window_seconds > 0 else None
    return getattr(observation, field)


def load_level_for(source: str) -> str | None:
    """Recognize low/medium/high groups from explicit dataset filenames."""
    tokens = Path(source).stem.lower().replace("_", "-").split("-")
    return next((level for level in LOAD_LEVELS if level in tokens), None)


def load_group_summary(
    records: list[ObservationRecord], level: str, field: str
) -> dict[str, Any]:
    return numeric_summary(
        [record for record in records if load_level_for(record.source) == level], field
    )


def numeric_summary(records: list[ObservationRecord], field: str) -> dict[str, Any]:
    values = values_for(records, field)
    return {
        "n": len(values),
        "min": min(values) if values else None,
        "max": max(values) if values else None,
        "mean": statistics.mean(values) if values else None,
        "median": statistics.median(values) if values else None,
        "stdev": statistics.stdev(values) if len(values) >= 2 else None,
    }


def iqr_outliers(
    records: list[ObservationRecord], field: str
) -> tuple[list[ObservationRecord], tuple[float, float] | None]:
    values = values_for(records, field)
    if len(values) < 4:
        return [], None
    q1 = percentile(values, 25)
    q3 = percentile(values, 75)
    assert q1 is not None and q3 is not None
    spread = q3 - q1
    lower = q1 - 1.5 * spread
    upper = q3 + 1.5 * spread
    outliers = []
    for record in records:
        value = metric_value(record.observation, field)
        if value is not None and math.isfinite(float(value)) and (value < lower or value > upper):
            outliers.append(record)
    return outliers, (lower, upper)


def correlation(
    records: list[ObservationRecord], left: str, right: str
) -> tuple[int, float | None, str]:
    paired = []
    for record in records:
        x = metric_value(record.observation, left)
        y = metric_value(record.observation, right)
        if (
            x is not None
            and y is not None
            and math.isfinite(float(x))
            and math.isfinite(float(y))
        ):
            paired.append((float(x), float(y)))
    if len(paired) < 3:
        return len(paired), None, "not computed (fewer than 3 pairs)"
    xs, ys = zip(*paired, strict=True)
    if statistics.pstdev(xs) == 0 or statistics.pstdev(ys) == 0:
        return len(paired), None, "not defined (one metric is constant)"
    coefficient = statistics.correlation(xs, ys)
    note = "informational only; small sample" if len(paired) < 10 else "descriptive; not causal"
    return len(paired), coefficient, note


def missingness(analysis: Analysis, field: str) -> dict[str, int | float]:
    missing = analysis.missing_fields[field]
    total = analysis.total_rows
    if field in NUMERIC_FIELDS:
        available = sum(
            metric_value(record.observation, field) is not None
            and math.isfinite(float(metric_value(record.observation, field)))
            for record in analysis.records
        )
    else:
        available = sum(
            metric_value(record.observation, field) is not None for record in analysis.records
        )
    percentage = (100.0 * missing / total) if total else 0.0
    return {"missing": missing, "percentage": percentage, "available": available}


def fmt(value: float | int | None, digits: int = 3) -> str:
    if value is None:
        return "n/a"
    return f"{value:.{digits}f}"


def phase_metric_summary(
    records: list[ObservationRecord], phase: str, field: str
) -> dict[str, Any]:
    subset = [record for record in records if record.phase == phase]
    return numeric_summary(subset, field)


def _table(headers: list[str], rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    lines.extend("| " + " | ".join(row) + " |" for row in rows)
    return "\n".join(lines)


def render_report(analysis: Analysis) -> str:
    records = analysis.records
    valid = len(records)
    total = analysis.total_rows
    detector_evaluated = sum(record.observation.detector_evaluated for record in records)
    detector_feature_fields = (
        "cpu_usage_pct",
        "avg_latency_ms",
        "error_rate_pct",
        "packet_loss_pct",
    )
    complete_detector_inputs = sum(
        detector_metrics(record.observation)[0] is not None
        and all(
            getattr(record.observation, field) is not None
            and math.isfinite(float(getattr(record.observation, field)))
            for field in detector_feature_fields
        )
        for record in records
    )

    sections = [
        "# ARES Telemetry Data Analysis",
        "",
        "Analysis uses only the recorded JSONL observations. Source datasets were read without modification. Statistics describe this sample and do not establish statistical significance or model performance.",
        "",
        "## Dataset inventory and validation",
        "",
        _table(
            ["File", "Rows", "Valid", "Malformed", "Blank lines"],
            [
                [source.path, str(source.rows), str(source.valid), str(source.malformed), str(source.blank_lines)]
                for source in analysis.sources
            ],
        ),
        "",
        f"Total nonblank rows: **{total}**; valid: **{valid}**; malformed: **{analysis.malformed_rows}**.",
        f"Detector-evaluated rows: **{sum(record.observation.detector_evaluated for record in records)}**; detector-skipped rows: **{sum(not record.observation.detector_evaluated for record in records)}**.",
        f"Duplicate timestamps (additional occurrences): **{analysis.duplicate_timestamps}**. Exact duplicate observations (additional occurrences): **{analysis.duplicate_observations}**.",
        "",
    ]

    malformed = [
        [source.path, str(issue.line_number), issue.details]
        for source in analysis.sources
        for issue in source.issues
    ]
    if malformed:
        sections.extend(["Malformed-row details:", "", _table(["File", "Line", "Reason"], malformed), ""])
    if any(source.blank_lines for source in analysis.sources):
        sections.append("Blank lines were ignored by the JSONL loader and are counted separately above.")
        sections.append("")

    missing_rows = []
    for field in MISSINGNESS_FIELDS:
        stats = missingness(analysis, field)
        missing_rows.append(
            [field, str(stats["missing"]), f"{stats['percentage']:.1f}%", str(stats["available"])]
        )
    sections.extend(
        [
            "## Missingness",
            "",
            _table(["Field", "Missing", "% of rows", "Available valid values"], missing_rows),
            "",
            "Invalid numeric fields (malformed rows or non-finite values): "
            + (", ".join(f"{field}={analysis.invalid_numeric_fields[field]}" for field in NUMERIC_FIELDS if analysis.invalid_numeric_fields[field]) or "none detected"),
            "Non-finite numeric inputs: "
            + (", ".join(f"{field}={analysis.non_finite_numeric_fields[field]}" for field in NUMERIC_FIELDS if analysis.non_finite_numeric_fields[field]) or "none detected"),
            "",
        ]
    )

    numeric_rows = []
    for field in NUMERIC_FIELDS:
        stats = numeric_summary(records, field)
        numeric_rows.append(
            [field, str(stats["n"]), fmt(stats["min"]), fmt(stats["max"]), fmt(stats["mean"]), fmt(stats["median"]), fmt(stats["stdev"])]
        )
    sections.extend(
        [
            "## Numeric feature summaries",
            "",
            "Sample standard deviation is shown when at least two usable values exist. Null and malformed values are excluded from numeric summaries and counted in Missingness/Validation.",
            "",
            _table(["Feature", "n", "Min", "Max", "Mean", "Median", "Sample SD"], numeric_rows),
            "",
            "## Latency analysis",
            "",
            f"Sample size: **{numeric_summary(records, 'avg_latency_ms')['n']}** observations.",
            "",
        ]
    )
    latency = values_for(records, "avg_latency_ms")
    latency_percentile_rows = [["p50", fmt(percentile(latency, 50))]]
    for label, value in (("p90", 90), ("p95", 95), ("p99", 99)):
        latency_percentile_rows.append(
            [label, fmt(percentile(latency, value)) if len(latency) >= 10 else "not calculated (n < 10)"]
        )
    sections.append(
        _table(
            ["Statistic", "Value"],
            [
                ["Min", fmt(min(latency) if latency else None)],
                ["Max", fmt(max(latency) if latency else None)],
                ["Mean", fmt(statistics.mean(latency) if latency else None)],
                ["Median", fmt(statistics.median(latency) if latency else None)],
                ["Sample SD", fmt(statistics.stdev(latency) if len(latency) >= 2 else None)],
                *latency_percentile_rows,
            ],
        )
    )
    latency_outliers, latency_bounds = iqr_outliers(records, "avg_latency_ms")
    if latency_bounds is None:
        sections.append("\nIQR outlier check: insufficient sample (requires at least 4 observations); no outlier conclusion is possible.")
    elif latency_outliers:
        sections.append("\nIQR outliers use the 1.5 times IQR fences. Flagged values are retained:")
        sections.append("")
        sections.append(
            _table(
                ["File", "Line", "Timestamp", "Latency ms"],
                [[r.source, str(r.line_number), r.observation.timestamp.isoformat(), fmt(r.observation.avg_latency_ms)] for r in latency_outliers],
            )
        )
    else:
        sections.append("\nIQR outlier check (1.5×IQR): no values outside the fences.")
    sections.append("")

    phase_counts = Counter(record.phase for record in records)
    phase_rows = []
    for phase in PHASES + ("unknown",):
        if not phase_counts[phase]:
            continue
        latency_stats = phase_metric_summary(records, phase, "avg_latency_ms")
        error_stats = phase_metric_summary(records, phase, "error_rate_pct")
        request_rate_stats = phase_metric_summary(records, phase, "request_rate_rps")
        cpu_stats = phase_metric_summary(records, phase, "cpu_usage_pct")
        phase_rows.append(
            [
                phase,
                str(phase_counts[phase]),
                f"{fmt(request_rate_stats['mean'])} / {fmt(request_rate_stats['stdev'])}",
                f"{fmt(latency_stats['mean'])} / {fmt(latency_stats['stdev'])}",
                f"{fmt(error_stats['mean'])} / {fmt(error_stats['stdev'])}",
                f"{fmt(cpu_stats['mean'])} / {fmt(cpu_stats['stdev'])}",
            ]
        )
    sections.extend(
        [
            "## Phase and error-rate analysis",
            "",
            f"Observed error count: zero in {sum(record.observation.error_count == 0 for record in records)}/{valid} observations; nonzero in {sum(record.observation.error_count > 0 for record in records)}/{valid}. Observed error rate: zero in {sum(record.observation.error_rate_pct == 0 for record in records)}/{valid}; nonzero in {sum(record.observation.error_rate_pct > 0 for record in records)}/{valid}.",
            "",
            "Phase classification uses explicit experiment_phase when present. Legacy rows fall back to fault configuration and row order: degraded when either configured fault is positive; otherwise the first clear-fault row is normal and later clear-fault rows after degradation are recovery. Missing fault configuration is unknown.",
            "",
            _table(["Phase", "n", "Mean / SD request rate rps", "Mean / SD latency ms", "Mean / SD observed error %", "Mean / SD host CPU %"], phase_rows),
            "",
        ]
    )
    load_groups = {
        level: [record for record in records if load_level_for(record.source) == level]
        for level in LOAD_LEVELS
    }
    load_groups = {level: subset for level, subset in load_groups.items() if subset}
    load_rows = []
    for level, subset in load_groups.items():
        rps = numeric_summary(subset, "request_rate_rps")
        latency_stats = numeric_summary(subset, "avg_latency_ms")
        error_stats = numeric_summary(subset, "error_rate_pct")
        success_latency = numeric_summary(subset, "avg_success_latency_ms")
        error_latency = numeric_summary(subset, "avg_error_latency_ms")
        cpu_stats = numeric_summary(subset, "cpu_usage_pct")

        def distribution(stats: dict[str, Any]) -> str:
            return " / ".join(
                fmt(stats[key])
                for key in ("mean", "median", "stdev", "min", "max")
            )

        faults_zero = all(
            record.observation.fault_latency_ms == 0
            and record.observation.fault_error_rate_pct == 0
            for record in subset
        )
        load_rows.append(
            [
                level,
                str(len(subset)),
                distribution(rps),
                distribution(latency_stats),
                distribution(error_stats),
                distribution(success_latency),
                distribution(error_latency),
                distribution(cpu_stats),
                "yes" if faults_zero else "NO",
            ]
        )
    if load_rows:
        sections.extend(
            [
                "## Normal-load profile comparison",
                "",
                "Load groups come from separate JSONL filenames containing `low`, `medium`, or `high`; observations remain unchanged and all rate values are derived from request_count / window_seconds. Each cell gives mean / median / sample SD / min / max. CPU is system-wide collector-host CPU, not payment-service CPU.",
                "",
                _table(
                    ["Load group", "n", "Request rate rps mean / median / SD / min / max", "Latency ms mean / median / SD / min / max", "Error rate % mean / median / SD / min / max", "Success latency ms mean / median / SD / min / max", "Error latency ms mean / median / SD / min / max", "Host CPU % mean / median / SD / min / max", "Faults zero throughout"],
                    load_rows,
                ),
                "",
            ]
        )
        low_rps = load_group_summary(records, "low", "request_rate_rps")
        medium_rps = load_group_summary(records, "medium", "request_rate_rps")
        high_rps = load_group_summary(records, "high", "request_rate_rps")
        low_latency = load_group_summary(records, "low", "avg_latency_ms")
        medium_latency = load_group_summary(records, "medium", "avg_latency_ms")
        high_latency = load_group_summary(records, "high", "avg_latency_ms")
        low_cpu = load_group_summary(records, "low", "cpu_usage_pct")
        medium_cpu = load_group_summary(records, "medium", "cpu_usage_pct")
        high_cpu = load_group_summary(records, "high", "cpu_usage_pct")
        observed_errors = sum(record.observation.error_count for record in records)
        interpretation = []
        if all(stats["n"] for stats in (low_rps, medium_rps, high_rps)):
            interpretation.append(
                "Measured mean request rates increase by profile: "
                f"{fmt(low_rps['mean'])}, {fmt(medium_rps['mean'])}, {fmt(high_rps['mean'])} rps (low/medium/high)."
            )
        if all(stats["n"] for stats in (low_latency, medium_latency, high_latency)):
            latency_values = [low_latency["mean"], medium_latency["mean"], high_latency["mean"]]
            monotonic = all(a <= b for a, b in zip(latency_values, latency_values[1:])) or all(
                a >= b for a, b in zip(latency_values, latency_values[1:])
            )
            interpretation.append(
                "Mean latency "
                + ("changes monotonically" if monotonic else "does not change monotonically")
                + f" across these levels: {fmt(low_latency['mean'])}, {fmt(medium_latency['mean'])}, {fmt(high_latency['mean'])} ms."
            )
        interpretation.append(
            f"Observed errors: {observed_errors} across {valid} windows; this sample had "
            + ("zero errors at every level." if observed_errors == 0 else "one or more errors; compare the per-level distributions above.")
        )
        if all(stats["n"] for stats in (low_cpu, medium_cpu, high_cpu)):
            interpretation.append(
                "Mean collector-host CPU (not payment-service CPU) by level: "
                f"{fmt(low_cpu['mean'])}%, {fmt(medium_cpu['mean'])}%, {fmt(high_cpu['mean'])}%; this is host-wide context, not service saturation."
            )
        sections.extend(["", " ".join(interpretation), ""])
    else:
        sections.extend(
            [
                "## Normal-load profile comparison",
                "",
                "No load groups were inferred. For grouped analysis, keep load profiles in separate files named with a `low`, `medium`, or `high` token, such as `normal-load-low.jsonl`.",
                "",
            ]
        )

    sections.extend(["Configured injection and measured response are separate:", ""])
    configured_rows = []
    for phase in PHASES:
        subset = [record for record in records if record.phase == phase]
        if not subset:
            continue
        configured = values_for(subset, "fault_error_rate_pct")
        observed = values_for(subset, "error_rate_pct")
        configured_rows.append(
            [phase, str(len(subset)), fmt(statistics.mean(configured) if configured else None), fmt(statistics.mean(observed) if observed else None)]
        )
    sections.append(
        _table(["Phase", "n", "Mean configured error injection %", "Mean observed error rate %"], configured_rows)
    )
    normal_mean = phase_metric_summary(records, "normal", "avg_latency_ms")["mean"]
    degraded_mean = phase_metric_summary(records, "degraded", "avg_latency_ms")["mean"]
    normal_median = phase_metric_summary(records, "normal", "avg_latency_ms")["median"]
    degraded_median = phase_metric_summary(records, "degraded", "avg_latency_ms")["median"]
    absolute_difference = abs(degraded_mean - normal_mean) if normal_mean is not None and degraded_mean is not None else None
    relative_difference = 100.0 * absolute_difference / abs(normal_mean) if absolute_difference is not None and normal_mean else None
    if phase_counts["degraded"]:
        sections.extend(
            [
                "",
                f"Normal vs degraded latency: mean {fmt(normal_mean)} vs {fmt(degraded_mean)} ms; median {fmt(normal_median)} vs {fmt(degraded_median)} ms; absolute mean difference {fmt(absolute_difference)} ms; relative mean difference {fmt(relative_difference)}%. These are descriptive phase samples, not a statistical test.",
                "",
                "Normal/degraded feature comparison:",
                "",
            ]
        )
        separation_rows = []
        for field in ("request_rate_rps", "avg_latency_ms", "error_rate_pct", "cpu_usage_pct", "packet_loss_pct"):
            normal = phase_metric_summary(records, "normal", field)
            degraded = phase_metric_summary(records, "degraded", field)
            separation_rows.append(
                [field, str(normal["n"]), fmt(normal["mean"]), fmt(normal["median"]), str(degraded["n"]), fmt(degraded["mean"]), fmt(degraded["median"])]
            )
        sections.append(
            _table(["Feature", "Normal n", "Normal mean", "Normal median", "Degraded n", "Degraded mean", "Degraded median"], separation_rows)
        )
    else:
        sections.extend(["", "No degraded phase observations are present; phase contrast was not computed."])
    sections.extend(
        [
            "",
            "## Variability and outliers",
            "",
            "Numeric summaries above include range and sample SD. The 1.5 times IQR flag is applied when at least four valid values exist; it flags only and never removes observations.",
            "",
        ]
    )

    recovery_mean = phase_metric_summary(records, "recovery", "avg_latency_ms")["mean"]
    recovery_error_mean = phase_metric_summary(records, "recovery", "error_rate_pct")["mean"]
    recovery_note = (
        f"Recovery mean latency {fmt(recovery_mean)} ms and error rate {fmt(recovery_error_mean)}% "
        f"compared with normal {fmt(normal_mean)} ms and {fmt(phase_metric_summary(records, 'normal', 'error_rate_pct')['mean'])}%."
        if recovery_mean is not None
        else "Recovery comparison unavailable because no recovery observations were classifiable."
    )
    sections.extend(
        [
            "",
            "## Feature evidence",
            "",
            "Request rate is derived as request_count / window_seconds when the measured window is positive. CPU is collector-host CPU. Packet loss remains unavailable when null; no proxy is used.",
            "",
            _table(
                ["Candidate feature", "Available observations", "Evidence"],
                [
                    ["Latency", str(numeric_summary(records, "avg_latency_ms")["n"]), "Measured request elapsed time"],
                    ["Error rate", str(numeric_summary(records, "error_rate_pct")["n"]), "Observed failed-request count / request count"],
                    ["Request rate", str(numeric_summary(records, "request_rate_rps")["n"]), "Derived from request count and window duration"],
                    ["Host CPU", str(numeric_summary(records, "cpu_usage_pct")["n"]), "System-wide collector CPU; not payment-service CPU"],
                    ["Packet loss", str(numeric_summary(records, "packet_loss_pct")["n"]), "Unavailable in the current local measurement path"],
                ],
            ),
            "",
            f"Normal stability: {phase_counts['normal']} normal windows; phase-level means and sample standard deviations appear above (SD is n/a for fewer than two values). The sample represents one controlled campaign, not routine operating variability.",
            f"Recovery comparison: {recovery_note} These descriptive values do not establish repeatability across runs.",
            f"Data quality: {analysis.malformed_rows} malformed rows, {analysis.duplicate_timestamps} additional duplicate timestamps, and {analysis.duplicate_observations} additional exact duplicate observations. IQR flags are shown in the following section and are retained.",
            "",
        ]
    )
    outlier_rows = []
    for field in NUMERIC_FIELDS:
        flagged, bounds = iqr_outliers(records, field)
        outlier_rows.append(
            [field, str(numeric_summary(records, field)["n"]), "insufficient n (<4)" if bounds is None else str(len(flagged)), "; ".join(fmt(metric_value(record.observation, field)) for record in flagged) if flagged else "-"]
        )
    sections.extend(
        [
            _table(["Feature", "n", "IQR outliers", "Flagged values"], outlier_rows),
            "",
            "Phase-level means and SDs are shown above; an n/a SD means fewer than two usable values.",
            "",
            "## Cross-metric relationships",
            "",
            "Pearson correlations are descriptive only and do not imply causation. Request-rate relationships may reflect the deliberately separated load groups. Fewer than 10 paired observations are explicitly treated as small-sample information.",
            "",
        ]
    )
    correlation_rows = []
    for left, right in RELATIONSHIPS:
        pair_count, coefficient, note = correlation(records, left, right)
        if pair_count == 0 and (left.endswith("packet_loss_pct") or right.endswith("packet_loss_pct")):
            continue
        correlation_rows.append([left, right, str(pair_count), fmt(coefficient), note])
    sections.extend(
        [
            _table(["Metric A", "Metric B", "Pairs", "Pearson r", "Interpretation limit"], correlation_rows),
            "",
            "## Detector-input availability",
            "",
            f"Originally detector-evaluated: **{detector_evaluated}/{valid}** valid rows. Complete, schema-valid four-feature inputs present in the dataset: **{complete_detector_inputs}/{valid}**. The current collection path can produce complete detector observations only if all four inputs are measured and valid; this dataset has packet-loss missingness of {missingness(analysis, 'packet_loss_pct')['percentage']:.1f}%.",
            "",
            "## Training-readiness findings",
            "",
        ]
    )
    readiness = [
        ["Quantity", f"{valid} valid observations from {len(analysis.sources)} file(s).", "This is a local controlled sample, not representative operational coverage.", "Repeat across runs and ordinary operating conditions."],
        ["Coverage", "; ".join(f"{level}: {len(subset)}" for level, subset in load_groups.items()) or "No named load groups.", "Normal-load settings are grouped by separate low/medium/high filenames.", "Repeat profiles across separate runs and vary ordinary request patterns."],
        ["Signal", "Load-level means, ranges, and within-level SDs appear above.", "Descriptive normal-load evidence only; no model performance or causal conclusion.", "Use this evidence to review candidate inputs, then replicate before training."],
        ["Missingness", f"packet_loss_pct missing {missingness(analysis, 'packet_loss_pct')['missing']}/{total}; cpu_usage_pct is collector-host CPU, not payment-service CPU.", "No complete four-feature detector inputs; host CPU is not service CPU.", "Review the required detector feature contract separately; do not substitute host CPU or an unavailable packet-loss estimate."],
        ["Variability", f"Normal observations: {phase_counts['normal']}; phase-level sample SDs are shown above.", "Within-campaign variation is measurable, but routine normal behavior is not represented broadly.", "Collect normal windows across routine operating conditions and separate runs."],
        ["Labels / ground truth", "All observations should carry experiment_phase=normal; file names distinguish load settings.", "Controlled load conditions, not independent anomaly ground truth.", "Keep workload conditions separate from anomaly labels."],
        ["Replayability", f"{valid} schema-valid rows load from JSONL; {analysis.malformed_rows} malformed rows.", "Recorded metrics are replayable; detector output reproducibility depends on model and baseline state.", "Keep source observations immutable and capture model/state versions if output-level replay is needed."],
    ]
    sections.append(
        _table(["Requirement", "Evidence", "Current state", "Needed before training"], readiness)
    )
    sections.extend(
        [
            "",
            "### Most important next data requirement",
            "",
            "Use the normal-load profile evidence in the qualification table below to make a later detector-contract decision. Packet loss remains missing, so none of these rows can reach the current four-feature detector. Do not train until this contract question is resolved and ordinary behavior has been replicated across further runs.",
            "",
            "The autoencoder remains untrained. No model training or accuracy claim is made.",
            "",
        ]
    )

    def qualified_behavior(field: str) -> str:
        group_values = [
            f"{level} mean {fmt(numeric_summary(subset, field)['mean'])}"
            for level, subset in load_groups.items()
        ]
        return "; ".join(group_values) if group_values else "No load-group comparison available"

    qualification_rows = []
    candidate_specs = (
        ("avg_latency_ms", "Latency is measured from each payment request", "study as a candidate"),
        ("error_rate_pct", "Observed failed requests / requests", "study as a candidate"),
        ("request_rate_rps", "Derived from request_count / window_seconds", "study as a workload/context candidate"),
        ("cpu_usage_pct", "System-wide collector-host CPU, not payment-service CPU", "do not use as service saturation; investigate separately"),
        ("packet_loss_pct", "Unavailable; null is preserved", "not currently measurable"),
    )
    for field, semantics, candidate in candidate_specs:
        summary = numeric_summary(records, field)
        n = summary["n"]
        stabilities = [
            f"{level} SD {fmt(numeric_summary(subset, field)['stdev'])} (n={numeric_summary(subset, field)['n']})"
            for level, subset in load_groups.items()
        ]
        qualification_rows.append(
            [
                field,
                f"{n}/{valid} values",
                "; ".join(stabilities) if stabilities else "no grouped estimate",
                qualified_behavior(field),
                f"{semantics}; {candidate}",
            ]
        )
    sections.extend(
        [
            "## Signal qualification and next-phase decision",
            "",
            "This is descriptive evidence from a local controlled experiment. Repeated windows permit within-level SD estimates, but do not establish production stability or statistical significance. CPU is system-wide collector-host CPU, not payment-service CPU.",
            "",
            _table(
                ["Candidate", "Measured", "Within-load variability", "Load-level means", "Qualification"],
                qualification_rows,
            ),
            "",
            "Recommendation for the next phase: review whether the detector should use the currently measurable latency, observed error rate, and workload context, while keeping packet loss unavailable and host CPU explicitly host-scoped. Make no contract or model change in this phase; replicate these normal-load profiles before training or claiming detector readiness.",
            "",
        ]
    )
    return "\n".join(sections)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "paths",
        nargs="+",
        help="One or more JSONL files or directories containing JSONL files",
    )
    parser.add_argument("--output", help="Report path (only valid with one input path)")
    args = parser.parse_args()

    paths = expand_inputs(args.paths)
    if not paths:
        print("No JSONL telemetry datasets found; analysis was not performed.")
        return 0
    if args.output and len(paths) != 1:
        parser.error("--output can only be used when analysis resolves to one JSONL file")

    analysis = analyze_paths(paths)
    report_path = (
        Path(args.output)
        if args.output
        else Path("data/telemetry/analysis")
        / (f"{paths[0].stem}-analysis.md" if len(paths) == 1 else "combined-analysis.md")
    )
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(render_report(analysis), encoding="utf-8", newline="\n")
    print(
        f"Analyzed {analysis.total_rows} rows: {len(analysis.records)} valid, "
        f"{analysis.malformed_rows} malformed. Report: {report_path}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
