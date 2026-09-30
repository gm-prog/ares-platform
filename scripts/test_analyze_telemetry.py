import json

from scripts.analyze_telemetry import (
    analyze_paths,
    classify_phase,
    correlation,
    iqr_outliers,
    missingness,
    numeric_summary,
    render_report,
)
from scripts.payment_telemetry import TelemetryObservation


def observation(index=0, **overrides):
    values = {
        "timestamp": f"2026-09-30T12:00:{index:02d}+00:00",
        "service": "payment_service",
        "window_seconds": 1.0,
        "request_count": 10,
        "error_count": 0,
        "error_rate_pct": 0.0,
        "avg_latency_ms": 10.0,
        "cpu_usage_pct": 10.0,
        "packet_loss_pct": None,
        "fault_latency_ms": 0.0,
        "fault_error_rate_pct": 0.0,
        "detector_evaluated": False,
        "detector_result": None,
        "detector_skip_reason": "Missing required detector metrics: packet_loss_pct",
    }
    values.update(overrides)
    return TelemetryObservation(**values)


def write_dataset(path, observations):
    path.write_text(
        "".join(item.model_dump_json() + "\n" for item in observations),
        encoding="utf-8",
    )
    return path


def test_valid_and_malformed_rows_are_counted_with_reasons(tmp_path):
    path = tmp_path / "rows.jsonl"
    valid = observation().model_dump(mode="json")
    missing = observation(1).model_dump(mode="json")
    del missing["packet_loss_pct"]
    path.write_text(
        json.dumps(valid) + "\nnot-json\n" + json.dumps(missing) + "\n",
        encoding="utf-8",
    )

    result = analyze_paths([path])

    assert result.total_rows == 3
    assert len(result.records) == 1
    assert result.malformed_rows == 2
    assert result.missing_fields["packet_loss_pct"] == 2
    assert "json" in result.sources[0].issues[0].details.lower()
    assert "packet_loss_pct" in result.sources[0].issues[1].details


def test_non_finite_numeric_input_is_reported(tmp_path):
    row = observation().model_dump(mode="json")
    row["cpu_usage_pct"] = float("nan")
    path = tmp_path / "non-finite.jsonl"
    path.write_text(json.dumps(row) + "\n", encoding="utf-8")

    result = analyze_paths([path])

    assert result.malformed_rows == 1
    assert result.invalid_numeric_fields["cpu_usage_pct"] == 1
    assert result.non_finite_numeric_fields["cpu_usage_pct"] == 1


def test_missingness_counts_null_packet_loss_and_host_cpu(tmp_path):
    path = write_dataset(
        tmp_path / "missing.jsonl",
        [observation(), observation(1, cpu_usage_pct=None, packet_loss_pct=None)],
    )
    result = analyze_paths([path])

    packet = missingness(result, "packet_loss_pct")
    cpu = missingness(result, "cpu_usage_pct")
    assert packet == {"missing": 2, "percentage": 100.0, "available": 0}
    assert cpu == {"missing": 1, "percentage": 50.0, "available": 1}


def test_duplicate_timestamps_and_observations_are_reported(tmp_path):
    duplicate = observation()
    path = write_dataset(tmp_path / "duplicates.jsonl", [duplicate, duplicate])

    result = analyze_paths([path])

    assert result.duplicate_timestamps == 1
    assert result.duplicate_observations == 1


def test_latency_and_error_rate_statistics(tmp_path):
    path = write_dataset(
        tmp_path / "stats.jsonl",
        [
            observation(i, avg_latency_ms=latency, error_count=errors, error_rate_pct=errors * 10.0)
            for i, (latency, errors) in enumerate(
                [(10.0, 0), (20.0, 1), (30.0, 2), (40.0, 3), (100.0, 4)]
            )
        ],
    )
    result = analyze_paths([path])

    latency = numeric_summary(result.records, "avg_latency_ms")
    errors = numeric_summary(result.records, "error_rate_pct")
    assert (latency["min"], latency["max"], latency["mean"], latency["median"]) == (
        10.0,
        100.0,
        40.0,
        30.0,
    )
    assert errors["mean"] == 20.0
    assert errors["median"] == 20.0
    assert sum(record.observation.error_rate_pct == 0 for record in result.records) == 1
    assert sum(record.observation.error_rate_pct > 0 for record in result.records) == 4


def test_fault_metadata_classifies_normal_degraded_and_recovery():
    normal, state = classify_phase(observation(), False)
    degraded, state = classify_phase(
        observation(1, fault_latency_ms=500.0, fault_error_rate_pct=50.0), state
    )
    recovery, state = classify_phase(observation(2), state)

    assert [normal, degraded, recovery] == ["normal", "degraded", "recovery"]
    assert state is True


def test_explicit_phase_precedes_legacy_fault_inference_and_request_rate_is_derived(tmp_path):
    explicitly_normal = observation(
        fault_latency_ms=500.0,
        fault_error_rate_pct=50.0,
        experiment_phase="normal",
        request_count=8,
        window_seconds=2.0,
    )
    assert classify_phase(explicitly_normal, False) == ("normal", False)
    path = write_dataset(tmp_path / "rate.jsonl", [explicitly_normal])

    report = render_report(analyze_paths([path]))

    assert "Mean / SD request rate rps" in report
    assert "4.000 / n/a" in report


def test_explicit_normal_degraded_recovery_labels_are_used():
    phases = [
        classify_phase(observation(experiment_phase=phase), False)[0]
        for phase in ("normal", "degraded", "recovery")
    ]
    assert phases == ["normal", "degraded", "recovery"]


def test_iqr_flags_extreme_value_without_removing_it(tmp_path):
    path = write_dataset(
        tmp_path / "outliers.jsonl",
        [observation(i, avg_latency_ms=value) for i, value in enumerate([10, 11, 10, 11, 100])],
    )
    result = analyze_paths([path])

    flagged, bounds = iqr_outliers(result.records, "avg_latency_ms")

    assert bounds is not None
    assert len(flagged) == 1
    assert flagged[0].observation.avg_latency_ms == 100
    assert len(result.records) == 5


def test_small_samples_report_insufficient_spread_and_correlation(tmp_path):
    path = write_dataset(tmp_path / "small.jsonl", [observation(), observation(1)])
    result = analyze_paths([path])

    assert numeric_summary(result.records, "avg_latency_ms")["stdev"] is not None
    outliers, bounds = iqr_outliers(result.records, "avg_latency_ms")
    pairs, coefficient, note = correlation(result.records, "avg_latency_ms", "error_rate_pct")
    assert outliers == []
    assert bounds is None
    assert pairs == 2
    assert coefficient is None
    assert "fewer than 3" in note


def test_single_value_spread_is_not_calculated(tmp_path):
    path = write_dataset(tmp_path / "one.jsonl", [observation()])
    result = analyze_paths([path])
    assert numeric_summary(result.records, "avg_latency_ms")["stdev"] is None


def test_report_is_deterministic_and_states_detector_completeness(tmp_path):
    path = write_dataset(
        tmp_path / "phases.jsonl",
        [
            observation(),
            observation(1, fault_latency_ms=500.0, fault_error_rate_pct=50.0, avg_latency_ms=515.0),
            observation(2),
        ],
    )
    first = render_report(analyze_paths([path]))
    second = render_report(analyze_paths([path]))

    assert first == second
    assert "Normal vs degraded latency" in first
    assert "0/3" in first
    assert "packet-loss missingness of 100.0%" in first
    assert "p90" in first
    assert "not calculated (n < 10)" in first
