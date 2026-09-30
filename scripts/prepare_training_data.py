"""Prepare a deterministic, normal-only candidate from real telemetry JSONL."""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import statistics
import sys
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.payment_telemetry import (  # noqa: E402
    TelemetryLoadIssue,
    detector_metrics,
    load_observations_detailed,
)
from services.anomaly_service.schemas import FEATURE_ORDER  # noqa: E402
from services.anomaly_service.normalization import DetectorNormalization  # noqa: E402

DEFAULT_OUTPUT = PROJECT_ROOT / "data" / "telemetry" / "training" / "normal-candidate.jsonl"


@dataclass(frozen=True)
class SourceFile:
    path: Path
    label: str


@dataclass(frozen=True)
class PreparedRow:
    timestamp: datetime
    source: str
    line_number: int
    features: tuple[float, ...]
    observation_json: str

    def output_record(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp.isoformat(),
            "source": self.source,
            "line_number": self.line_number,
            "features": list(self.features),
        }


@dataclass
class Preparation:
    source_rows: int
    blank_lines: int
    normal_rows: list[PreparedRow]
    excluded: Counter[str]
    invalid_rows: list[tuple[str, int, str]]
    load_issues: list[tuple[str, TelemetryLoadIssue]]
    duplicate_timestamps: list[tuple[str, ...]]
    duplicate_observations: list[tuple[str, ...]]
    feature_stats: dict[str, dict[str, int | float | None]]
    normalization: DetectorNormalization | None
    readiness_reasons: list[str]

    @property
    def training_ready(self) -> bool:
        return not self.readiness_reasons


def expand_inputs(inputs: list[str | Path]) -> list[SourceFile]:
    """Expand files/directories in stable order; keep project paths portable."""
    paths: set[Path] = set()
    for item in inputs:
        path = Path(item)
        if path.is_dir():
            paths.update(child for child in path.glob("*.jsonl") if child.is_file())
        else:
            paths.add(path)

    result = []
    for path in sorted(paths, key=lambda value: str(value.resolve()).casefold()):
        resolved = path.resolve()
        try:
            label = resolved.relative_to(PROJECT_ROOT).as_posix()
        except ValueError:
            label = resolved.as_posix()
        result.append(SourceFile(path=resolved, label=label))
    return result


def _duplicates(rows: list[PreparedRow], *, by_timestamp: bool) -> list[tuple[str, ...]]:
    groups: dict[str, list[str]] = {}
    for row in rows:
        key = (
            row.timestamp.astimezone(timezone.utc).isoformat()
            if by_timestamp
            else row.observation_json
        )
        groups.setdefault(key, []).append(f"{row.source}:{row.line_number}")
    return [tuple(locations) for _key, locations in sorted(groups.items()) if len(locations) > 1]


def _feature_summary(values: list[float]) -> dict[str, int | float | None]:
    return {
        "n": len(values),
        "min": min(values) if values else None,
        "max": max(values) if values else None,
        "mean": statistics.mean(values) if values else None,
        "median": statistics.median(values) if values else None,
        "sample_sd": statistics.stdev(values) if len(values) >= 2 else None,
        "unique_values": len(set(values)),
    }


def prepare(inputs: list[str | Path]) -> Preparation:
    sources = expand_inputs(inputs)
    if not sources:
        raise ValueError("no JSONL source files found")

    normal_rows: list[PreparedRow] = []
    excluded: Counter[str] = Counter()
    invalid_rows: list[tuple[str, int, str]] = []
    load_issues: list[tuple[str, TelemetryLoadIssue]] = []
    source_rows = 0
    blank_lines = 0

    for source in sources:
        rows, issues, blanks = load_observations_detailed(source.path)
        source_rows += len(rows) + len(issues)
        blank_lines += blanks
        load_issues.extend((source.label, issue) for issue in issues)

        for loaded in rows:
            observation = loaded.observation
            if observation.experiment_phase != "normal":
                phase_name = observation.experiment_phase or "unlabelled"
                excluded[phase_name] += 1
                continue

            timestamp = observation.timestamp
            if timestamp.tzinfo is None or timestamp.utcoffset() is None:
                invalid_rows.append(
                    (source.label, loaded.line_number, "normal observation timestamp must include a timezone")
                )
                continue

            metrics, reason = detector_metrics(observation)
            if metrics is None:
                invalid_rows.append((source.label, loaded.line_number, reason or "invalid detector features"))
                continue
            features = tuple(metrics.to_vector())
            if len(features) != len(FEATURE_ORDER) or not all(math.isfinite(value) for value in features):
                invalid_rows.append(
                    (source.label, loaded.line_number, "detector features must be finite and follow FEATURE_ORDER")
                )
                continue

            observation_json = json.dumps(
                observation.model_dump(mode="json"),
                sort_keys=True,
                separators=(",", ":"),
            )
            normal_rows.append(
                PreparedRow(
                    timestamp=timestamp,
                    source=source.label,
                    line_number=loaded.line_number,
                    features=features,
                    observation_json=observation_json,
                )
            )

    normal_rows.sort(
        key=lambda row: (row.timestamp.astimezone(timezone.utc), row.source, row.line_number)
    )
    duplicate_timestamps = _duplicates(normal_rows, by_timestamp=True)
    duplicate_observations = _duplicates(normal_rows, by_timestamp=False)
    feature_stats = {
        feature: _feature_summary([row.features[index] for row in normal_rows])
        for index, feature in enumerate(FEATURE_ORDER)
    }

    readiness_reasons = []
    if load_issues:
        readiness_reasons.append("source contains malformed rows")
    if invalid_rows:
        readiness_reasons.append("normal candidate contains invalid rows")
    if duplicate_timestamps:
        readiness_reasons.append("normal candidate contains duplicate timestamps")
    if duplicate_observations:
        readiness_reasons.append("normal candidate contains exact duplicate observations")
    if len(normal_rows) < 2:
        readiness_reasons.append("at least two valid normal rows are needed to fit latency spread")
    normalization = None
    try:
        normalization = DetectorNormalization.fit_normal_vectors(
            [row.features for row in normal_rows]
        )
    except ValueError as exc:
        readiness_reasons.append(f"normalization parameters cannot be fit: {exc}")

    return Preparation(
        source_rows=source_rows,
        blank_lines=blank_lines,
        normal_rows=normal_rows,
        excluded=excluded,
        invalid_rows=invalid_rows,
        load_issues=load_issues,
        duplicate_timestamps=duplicate_timestamps,
        duplicate_observations=duplicate_observations,
        feature_stats=feature_stats,
        normalization=normalization,
        readiness_reasons=readiness_reasons,
    )


def write_candidate(path: str | Path, rows: list[PreparedRow]) -> None:
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    records = [
        json.dumps(row.output_record(), sort_keys=True, separators=(",", ":"), allow_nan=False)
        for row in rows
    ]
    content = "\n".join(records)
    if records:
        content += "\n"
    output_path.write_text(content, encoding="utf-8", newline="\n")


def render_report(result: Preparation, output: str | Path) -> str:
    lines = [
        "ARES normal-only training candidate preparation",
        f"Feature order: {', '.join(FEATURE_ORDER)}",
        f"Source rows: {result.source_rows}",
        f"Eligible explicitly normal rows: {len(result.normal_rows)}",
        f"Excluded degraded rows: {result.excluded['degraded']}",
        f"Excluded recovery rows: {result.excluded['recovery']}",
        f"Excluded legacy/unlabelled rows: {result.excluded['unlabelled']}",
        f"Other excluded phases: {sum(count for phase, count in result.excluded.items() if phase not in {'degraded', 'recovery', 'unlabelled'})}",
        f"Malformed source rows: {len(result.load_issues)}",
        f"Invalid normal rows: {len(result.invalid_rows)}",
        f"Blank lines (ignored): {result.blank_lines}",
        f"Duplicate timestamps (candidate groups): {len(result.duplicate_timestamps)}",
        f"Exact duplicate observations (candidate groups): {len(result.duplicate_observations)}",
        f"Final candidate rows: {len(result.normal_rows)}",
        "",
        "Feature summary:",
        "feature | n | min | max | mean | median | sample SD | unique values",
        "--- | ---: | ---: | ---: | ---: | ---: | ---: | ---:",
    ]
    for feature in FEATURE_ORDER:
        stats = result.feature_stats[feature]
        lines.append(
            f"{feature} | {stats['n']} | {stats['min']} | {stats['max']} | {stats['mean']} | "
            f"{stats['median']} | {stats['sample_sd']} | {stats['unique_values']}"
        )
    lines.extend(["", f"Candidate JSONL: {output}"])
    lines.extend(
        [
            "",
            "Normalization policy: latency z-score using population SD fitted on explicit normal rows; error rate divided by 100; no clipping.",
        ]
    )
    if result.normalization is not None:
        lines.append(f"Candidate-fit parameters (not persisted): {result.normalization.to_dict()}")

    if result.load_issues or result.invalid_rows:
        lines.extend(["", "Invalid rows:"])
        lines.extend(
            f"- {source}:{issue.line_number}: {issue.details}"
            for source, issue in result.load_issues
        )
        lines.extend(
            f"- {source}:{line_number}: {reason}"
            for source, line_number, reason in result.invalid_rows
        )
    for title, groups in (
        ("Duplicate timestamp locations", result.duplicate_timestamps),
        ("Exact duplicate observation locations", result.duplicate_observations),
    ):
        if groups:
            lines.extend(["", f"{title}:"])
            lines.extend(f"- {', '.join(group)}" for group in groups)

    lines.extend(
        [
            "",
            f"TRAINING READY FOR FIRST PROTOTYPE: {'TRUE' if result.training_ready else 'FALSE'}",
            f"Normalization: {'DEFINED; fit parameters available' if result.normalization else 'DEFERRED'}",
        ]
    )
    if result.readiness_reasons:
        lines.extend(f"- {reason}" for reason in result.readiness_reasons)
    lines.append(
        "This readiness permits only an initial prototype fit; it does not establish generalization, accuracy, or production readiness."
    )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="+", help="JSONL files and/or directories of JSONL files")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT), help="candidate JSONL output path")
    args = parser.parse_args()

    try:
        result = prepare(args.inputs)
        write_candidate(args.output, result.normal_rows)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    print(render_report(result, args.output))
    return 0 if result.training_ready else 2


if __name__ == "__main__":
    raise SystemExit(main())
