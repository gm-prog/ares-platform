from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path

import pytest

from scripts import analyze_telemetry_evidence as analysis
from scripts.payment_telemetry import TelemetryObservation


BASE = datetime(2026, 9, 1, tzinfo=timezone.utc)


def observation(
    index,
    phase,
    *,
    latency=10.0,
    error_rate=0.0,
    fault_latency=0.0,
    fault_error_rate=0.0,
    request_count=10,
    window_seconds=2.0,
    optional=True,
):
    error_count = round(request_count * error_rate / 100)
    return TelemetryObservation(
        timestamp=BASE + timedelta(seconds=index),
        service="payment_service",
        window_seconds=window_seconds,
        request_count=request_count,
        error_count=error_count,
        error_rate_pct=error_rate,
        avg_latency_ms=latency,
        avg_success_latency_ms=latency if optional else None,
        avg_error_latency_ms=latency if optional and error_count else None,
        cpu_usage_pct=20.0 if optional else None,
        packet_loss_pct=None,
        fault_latency_ms=fault_latency,
        fault_error_rate_pct=fault_error_rate,
        detector_evaluated=False,
        detector_result=None,
        detector_skip_reason="detector is not ready",
        experiment_phase=phase,
    )


def write_source(path: Path, rows):
    path.write_text(
        "".join(row.model_dump_json() + "\n" for row in rows),
        encoding="utf-8",
        newline="\n",
    )
    return path


def campaign_rows(
    start,
    *,
    normal_latencies=(10,),
    normal_errors=(0,),
    degraded_latencies=(30,),
    degraded_errors=(20,),
    recovery_latencies=(10,),
    recovery_errors=(0,),
    profile=(500.0, 50.0),
):
    rows = []
    for offset, (latency, error_rate) in enumerate(zip(normal_latencies, normal_errors)):
        rows.append(observation(start + offset, "normal", latency=latency, error_rate=error_rate))
    next_index = start + len(rows)
    for offset, (latency, error_rate) in enumerate(zip(degraded_latencies, degraded_errors)):
        rows.append(
            observation(
                next_index + offset,
                "degraded",
                latency=latency,
                error_rate=error_rate,
                fault_latency=profile[0],
                fault_error_rate=profile[1],
            )
        )
    next_index += len(degraded_latencies)
    for offset, (latency, error_rate) in enumerate(zip(recovery_latencies, recovery_errors)):
        rows.append(
            observation(next_index + offset, "recovery", latency=latency, error_rate=error_rate)
        )
    return rows


def test_inventory_chronology_hashes_and_source_local_statistics(tmp_path):
    later = write_source(
        tmp_path / "z-run.jsonl",
        campaign_rows(
            10,
            normal_latencies=(10, 20, 30),
            normal_errors=(0, 0, 0),
            degraded_latencies=(40, 60),
            degraded_errors=(50, 40),
            recovery_latencies=(11,),
            recovery_errors=(0,),
        ),
    )
    earlier = write_source(
        tmp_path / "a-run.jsonl",
        campaign_rows(0, normal_latencies=(5,), degraded_latencies=(10,), degraded_errors=(25,)),
    )
    before = {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in (later, earlier)}

    report = analysis.analyze_telemetry([later, earlier])

    assert report["source_ordering"] == [earlier.resolve().as_posix(), later.resolve().as_posix()]
    assert report["evidence_status"] == "INSUFFICIENT_EVIDENCE"
    assert report["feature_contract"]["detector_features"] == [
        "avg_latency_ms",
        "error_rate_pct",
    ]
    assert report["feature_contract"]["context_only_metrics"] == ["request_rate_rps"]
    assert [item["sha256"] for item in report["input_sources"]] == [
        before[path] for path in sorted((earlier, later), key=lambda item: item.resolve().as_posix())
    ]
    source = next(item for item in report["sources"] if item["source"] == later.resolve().as_posix())
    normal_latency = source["phase_statistics"]["normal"]["avg_latency_ms"]
    assert normal_latency["count"] == 3
    assert normal_latency["mean"] == 20
    assert normal_latency["median"] == 20
    assert normal_latency["population_sd"] == pytest.approx((200 / 3) ** 0.5)
    normal_rate = source["phase_statistics"]["normal"]["request_rate_rps"]
    assert normal_rate["count"] == 3
    assert normal_rate["mean"] == 5

    effects = source["degraded_vs_normal"]
    assert effects["avg_latency_ms"]["mean_delta"] == 30
    assert effects["avg_latency_ms"]["median_delta"] == 30
    assert effects["avg_latency_ms"]["mean_ratio"] == 2.5
    assert effects["error_rate_pct"]["mean_delta_percentage_points"] == 45
    assert effects["error_rate_pct"]["mean_delta"] == 45
    assert {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in (later, earlier)} == before


def test_profiles_are_metadata_only_and_missing_profile_is_not_inferred(tmp_path):
    first = write_source(
        tmp_path / "profile-a.jsonl",
        campaign_rows(0, degraded_latencies=(800,), degraded_errors=(50,), profile=(500.0, 0.0)),
    )
    second_rows = campaign_rows(20, degraded_latencies=(900,), degraded_errors=(60,))
    second_rows[1] = second_rows[1].model_copy(
        update={"fault_latency_ms": None, "fault_error_rate_pct": None}
    )
    second = write_source(tmp_path / "unknown-profile.jsonl", second_rows)

    report = analysis.analyze_telemetry([first, second])
    source = next(item for item in report["sources"] if item["source"].endswith("unknown-profile.jsonl"))
    profile = source["degraded_by_configured_profile"][0]["configured_fault_profile"]

    assert profile == {
        "fault_latency_ms": None,
        "fault_error_rate_pct": None,
        "complete_configured_profile": False,
    }
    assert len(report["configured_fault_profile_analysis"]) == 2
    assert any(
        not item["configured_fault_profile"]["complete_configured_profile"]
        for item in report["configured_fault_profile_analysis"]
    )


def test_profile_aggregation_weights_source_runs_not_window_counts(tmp_path):
    many = write_source(
        tmp_path / "many-windows.jsonl",
        campaign_rows(0, degraded_latencies=(20,) * 12, degraded_errors=(10,) * 12),
    )
    one = write_source(
        tmp_path / "one-window.jsonl",
        campaign_rows(100, normal_latencies=(10,), degraded_latencies=(30,), degraded_errors=(20,)),
    )

    report = analysis.analyze_telemetry([many, one])
    profile = report["configured_fault_profile_analysis"][0]

    assert profile["source_runs"] == 2
    assert profile["degraded_windows"] == 13
    latency = profile["source_level_effects"]["avg_latency_ms"]["source_level_mean_delta"]
    assert latency["count"] == 2
    assert latency["mean"] == 15
    assert profile["directional_consistency"]["avg_latency_ms"] == {
        "eligible_source_runs": 2,
        "degraded_greater_than_normal_source_runs": 2,
        "directional_consistency": 1.0,
    }


@pytest.mark.parametrize(
    ("recovery_latency", "recovery_error", "expected"),
    [(11, 0, "returned_toward_normal"), (29, 19, "remained_degraded"), (20, 10, "inconclusive")],
)
def test_recovery_classification_uses_distance_to_source_states(
    tmp_path, recovery_latency, recovery_error, expected
):
    path = write_source(
        tmp_path / f"recovery-{expected}.jsonl",
        campaign_rows(
            0,
            normal_latencies=(10,),
            normal_errors=(0,),
            degraded_latencies=(30,),
            degraded_errors=(20,),
            recovery_latencies=(recovery_latency,),
            recovery_errors=(recovery_error,),
        ),
    )

    report = analysis.analyze_telemetry([path])

    source = report["sources"][0]
    assert source["recovery_vs_normal_and_degraded"]["avg_latency_ms"]["classification"] == expected
    assert source["recovery_vs_normal_and_degraded"]["error_rate_pct"]["classification"] == expected


def test_out_of_order_phase_timestamps_make_recovery_inconclusive(tmp_path):
    rows = campaign_rows(10)
    rows[-1] = rows[-1].model_copy(
        update={"timestamp": BASE + timedelta(seconds=0)}
    )
    path = write_source(tmp_path / "out-of-order.jsonl", rows)

    report = analysis.analyze_telemetry([path])

    source = report["sources"][0]
    assert source["complete_normal_degraded_recovery_sequence"] is False
    assert source["recovery_vs_normal_and_degraded"]["avg_latency_ms"]["classification"] == (
        "inconclusive"
    )


def test_zero_normal_error_uses_percentage_points_without_a_ratio(tmp_path):
    path = write_source(
        tmp_path / "zero-baseline-error.jsonl",
        campaign_rows(0, normal_errors=(0,), degraded_errors=(50,)),
    )

    report = analysis.analyze_telemetry([path])
    effect = report["sources"][0]["degraded_vs_normal"]["error_rate_pct"]

    assert effect["mean_delta_percentage_points"] == 50
    assert effect["median_delta_percentage_points"] == 50
    assert "mean_ratio" not in effect


def test_quality_findings_are_reported_and_valid_duplicates_retained(tmp_path):
    valid = observation(0, "normal").model_dump(mode="json")
    duplicate_time = observation(0, "normal", latency=12).model_dump(mode="json")
    invalid = dict(valid)
    del invalid["avg_latency_ms"]
    path = tmp_path / "quality.jsonl"
    path.write_text(
        json.dumps(valid)
        + "\n\nnot-json\n"
        + json.dumps(invalid)
        + "\n"
        + json.dumps(valid)
        + "\n"
        + json.dumps(duplicate_time)
        + "\n",
        encoding="utf-8",
    )

    report = analysis.analyze_telemetry([path])
    quality = report["data_quality"]

    assert quality["counts"]["blank_lines"] == 1
    assert quality["counts"]["malformed_rows"] == 1
    assert quality["counts"]["invalid_rows"] == 1
    assert quality["counts"]["load_issues"] == 2
    assert quality["counts"]["duplicate_timestamps"] == 2
    assert quality["counts"]["exact_duplicate_observations"] == 1
    assert quality["valid_rows_analyzed"] == 3
    assert quality["malformed_or_invalid_rows_excluded_by_loader"] == 2
    assert quality["valid_rows_used_despite_load_issues"] is True
    assert quality["duplicate_valid_observations_retained"] is True
    assert report["sources"][0]["phase_statistics"]["normal"]["avg_latency_ms"]["count"] == 3


def test_optional_fields_unknown_values_do_not_crash_and_are_counted(tmp_path):
    path = write_source(
        tmp_path / "optional.jsonl",
        [observation(0, "normal", optional=False)],
    )

    report = analysis.analyze_telemetry([path])

    assert report["optional_field_availability"]["packet_loss_pct"]["available"] == 0
    assert report["optional_field_availability"]["cpu_usage_pct"]["missing"] == 1
    assert report["sources"][0]["phase_statistics"]["normal"]["avg_latency_ms"]["mean"] == 10


def test_outputs_repeat_byte_identically_and_sources_remain_unchanged(tmp_path, monkeypatch):
    source = write_source(tmp_path / "run.jsonl", campaign_rows(0))
    source_bytes = source.read_bytes()
    output_dir = tmp_path / "out"
    monkeypatch.setattr(
        "sys.argv",
        ["analyze_telemetry_evidence.py", str(source), "--output-dir", str(output_dir)],
    )

    assert analysis.main() == 0
    json_first = (output_dir / "evidence-analysis.json").read_bytes()
    markdown_first = (output_dir / "evidence-analysis.md").read_bytes()
    assert analysis.main() == 0

    assert (output_dir / "evidence-analysis.json").read_bytes() == json_first
    assert (output_dir / "evidence-analysis.md").read_bytes() == markdown_first
    source_hash = json.loads(json_first)["input_sources"][0]["sha256"]
    assert source_hash in markdown_first.decode("utf-8")
    assert source.read_bytes() == source_bytes


def test_cli_expands_glob_patterns_deterministically(tmp_path, monkeypatch):
    source_dir = tmp_path / "sources"
    source_dir.mkdir()
    write_source(source_dir / "b.jsonl", campaign_rows(10))
    write_source(source_dir / "a.jsonl", campaign_rows(0))
    output_dir = tmp_path / "glob-output"
    monkeypatch.setattr(
        "sys.argv",
        [
            "analyze_telemetry_evidence.py",
            str(source_dir / "*.jsonl"),
            "--output-dir",
            str(output_dir),
        ],
    )

    assert analysis.main() == 0

    report = json.loads((output_dir / "evidence-analysis.json").read_text(encoding="utf-8"))
    assert [Path(item["source"]).name for item in report["sources"]] == [
        "a.jsonl",
        "b.jsonl",
    ]


def test_no_sources_and_missing_paths_fail_clearly(tmp_path):
    with pytest.raises(ValueError, match="at least one"):
        analysis.analyze_telemetry([])
    with pytest.raises(FileNotFoundError, match="does not exist"):
        analysis.analyze_telemetry([tmp_path / "absent.jsonl"])
