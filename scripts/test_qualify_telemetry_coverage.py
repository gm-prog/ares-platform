from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import pytest

from scripts import qualify_telemetry_coverage as coverage
from scripts.payment_telemetry import TelemetryObservation


BASE_TIME = datetime(2026, 9, 1, tzinfo=timezone.utc)


def observation(
    index: int,
    phase: str | None,
    *,
    latency: float = 10.0,
    errors: float = 0.0,
    fault_latency: float | None = 0.0,
    fault_errors: float | None = 0.0,
    cpu: float | None = None,
    success_latency: float | None = None,
    error_latency: float | None = None,
) -> TelemetryObservation:
    return TelemetryObservation(
        timestamp=BASE_TIME + timedelta(seconds=index),
        service="payment_service",
        window_seconds=2.0,
        request_count=10,
        error_count=round(errors / 10),
        error_rate_pct=errors,
        avg_latency_ms=latency,
        avg_success_latency_ms=success_latency,
        avg_error_latency_ms=error_latency,
        cpu_usage_pct=cpu,
        packet_loss_pct=None,
        fault_latency_ms=fault_latency,
        fault_error_rate_pct=fault_errors,
        detector_evaluated=False,
        detector_result=None,
        detector_skip_reason="detector unavailable",
        experiment_phase=phase,
    )


def write_source(path, rows):
    path.write_text(
        "".join(row.model_dump_json() + "\n" for row in rows),
        encoding="utf-8",
        newline="\n",
    )
    return path


def test_source_groups_features_fault_contexts_and_recovery(tmp_path):
    first = write_source(
        tmp_path / "later-name.jsonl",
        [
            observation(0, "normal", latency=10, errors=0),
            observation(1, "normal", latency=20, errors=10),
            observation(2, "degraded", fault_latency=500, fault_errors=50),
            observation(3, "degraded", fault_latency=500, fault_errors=50),
            observation(4, "recovery"),
        ],
    )
    second = write_source(
        tmp_path / "earlier-name.jsonl",
        [observation(-20, "normal", latency=30)],
    )

    report = coverage.qualify_telemetry([first, second])

    assert report["source_ordering"] == [second.resolve().as_posix(), first.resolve().as_posix()]
    assert report["aggregate"]["normal_source_runs"] == 2
    assert report["aggregate"]["degraded_source_runs"] == 1
    assert report["aggregate"]["recovery_source_runs"] == 1
    assert report["aggregate"]["degraded_contexts"] == 1
    assert report["aggregate"]["recovery_windows"] == 1
    assert report["aggregate"]["sources_with_complete_normal_degraded_recovery_sequence"] == [
        first.resolve().as_posix()
    ]
    latency = report["normal_feature_statistics"]["avg_latency_ms"]
    assert (latency["min"], latency["max"], latency["mean"], latency["unique_values"]) == (
        10,
        30,
        20,
        [10, 20, 30],
    )
    assert report["normal_error_rate_nonzero_windows"] == 1
    assert report["aggregate"]["normal_request_rate_rps"]["mean"] == 5
    assert report["degraded_fault_profiles"] == [
        {
            "fault_latency_ms": 500.0,
            "fault_error_rate_pct": 50.0,
            "windows": 2,
            "contexts": 1,
        }
    ]
    assert report["degraded_contexts"][0]["windows"] == 2


def test_contexts_are_contiguous_and_never_cross_source_boundaries(tmp_path):
    one = tmp_path / "one.jsonl"
    one.write_text(
        "\n".join(
            [
                observation(0, "degraded").model_dump_json(),
                observation(1, "normal").model_dump_json(),
                observation(2, "degraded").model_dump_json(),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    two = write_source(tmp_path / "two.jsonl", [observation(3, "degraded")])

    report = coverage.qualify_telemetry([one, two])

    assert report["aggregate"]["degraded_contexts"] == 3
    assert report["aggregate"]["degraded_source_runs"] == 2
    assert report["degraded_contexts_by_source"] == [
        {"source": one.resolve().as_posix(), "contexts": 2},
        {"source": two.resolve().as_posix(), "contexts": 1},
    ]


def test_missing_optional_fields_and_quality_issues_are_reported(tmp_path):
    row = observation(0, "normal").model_dump(mode="json")
    invalid = dict(row)
    del invalid["avg_latency_ms"]
    path = tmp_path / "quality.jsonl"
    path.write_text(
        json.dumps(row)
        + "\n\nnot json\n"
        + json.dumps(invalid)
        + "\n"
        + json.dumps(row)
        + "\n",
        encoding="utf-8",
    )

    report = coverage.qualify_telemetry([path])

    assert report["quality"] == {
        "blank_lines": 1,
        "duplicate_timestamps": 1,
        "exact_duplicate_observations": 1,
        "invalid_rows": 1,
        "load_issues": 2,
        "malformed_rows": 1,
    }
    assert report["optional_field_availability"]["packet_loss_pct"] == {
        "available": 0,
        "missing": 2,
        "total_valid_rows": 2,
    }
    assert report["optional_field_availability"]["cpu_usage_pct"]["missing"] == 2


def test_missing_fault_metadata_is_not_inferred_from_observed_outcomes(tmp_path):
    path = write_source(
        tmp_path / "unknown-profile.jsonl",
        [
            observation(0, "degraded", latency=800, errors=50, fault_latency=None, fault_errors=None)
        ],
    )

    report = coverage.qualify_telemetry([path])

    assert report["degraded_fault_profiles"] == [
        {
            "fault_latency_ms": None,
            "fault_error_rate_pct": None,
            "windows": 1,
            "contexts": 1,
        }
    ]
    assert report["aggregate"]["distinct_degraded_fault_profiles"] == 0


def test_evidence_status_obeys_explicit_project_targets(tmp_path):
    insufficient = [write_source(tmp_path / "one.jsonl", [observation(0, "normal")])]
    assert coverage.qualify_telemetry(insufficient)["aggregate"]["evidence_status"] == (
        "INSUFFICIENT_EVIDENCE"
    )

    partial_paths = []
    for source_index in range(6):
        partial_paths.append(
            write_source(
                tmp_path / f"partial-{source_index}.jsonl",
                [observation(source_index * 10, "normal")],
            )
        )
    assert coverage.qualify_telemetry(partial_paths)["aggregate"]["evidence_status"] == (
        "PARTIAL_EVIDENCE"
    )

    ready_paths = []
    for source_index in range(6):
        rows = [observation(source_index * 100 + index, "normal") for index in range(8)]
        if source_index < 3:
            profile = (500.0, 50.0) if source_index < 2 else (0.0, 50.0)
            rows.extend(
                [
                    observation(source_index * 100 + 8, "degraded", fault_latency=profile[0], fault_errors=profile[1]),
                    observation(source_index * 100 + 9, "recovery"),
                ]
            )
        ready_paths.append(write_source(tmp_path / f"ready-{source_index}.jsonl", rows))
    assert coverage.qualify_telemetry(ready_paths)["aggregate"]["evidence_status"] == (
        "EVALUATION_READY"
    )


def test_reports_and_hashes_are_byte_deterministic(tmp_path, monkeypatch):
    source = write_source(
        tmp_path / "source.jsonl",
        [observation(0, "normal"), observation(1, "degraded", fault_latency=0, fault_errors=50)],
    )
    original_source = source.read_bytes()
    output_dir = tmp_path / "report"
    monkeypatch.setattr(
        "sys.argv",
        ["qualify_telemetry_coverage.py", str(source), "--output-dir", str(output_dir)],
    )
    assert coverage.main() == 0
    first_json = (output_dir / "coverage.json").read_bytes()
    first_markdown = (output_dir / "coverage.md").read_bytes()
    assert coverage.main() == 0
    assert (output_dir / "coverage.json").read_bytes() == first_json
    assert (output_dir / "coverage.md").read_bytes() == first_markdown
    assert json.loads(first_json)["input_sources"][0]["sha256"]
    assert source.read_bytes() == original_source


def test_cli_expands_unquoted_style_globs(tmp_path, monkeypatch):
    source_dir = tmp_path / "sources"
    source_dir.mkdir()
    write_source(source_dir / "b.jsonl", [observation(1, "normal")])
    write_source(source_dir / "a.jsonl", [observation(0, "normal")])
    output_dir = tmp_path / "glob-report"
    monkeypatch.setattr(
        "sys.argv",
        [
            "qualify_telemetry_coverage.py",
            str(source_dir / "*.jsonl"),
            "--output-dir",
            str(output_dir),
        ],
    )

    assert coverage.main() == 0

    report = json.loads((output_dir / "coverage.json").read_text(encoding="utf-8"))
    assert [Path(item["source"]).name for item in report["input_sources"]] == [
        "a.jsonl",
        "b.jsonl",
    ]


def test_no_source_paths_fails_clearly():
    with pytest.raises(ValueError, match="at least one"):
        coverage.qualify_telemetry([])
