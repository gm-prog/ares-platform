import sys

from scripts import collect_telemetry
from scripts.analyze_telemetry import (
    analyze_paths,
    correlation,
    load_group_summary,
    render_report,
)
from scripts.payment_telemetry import TelemetryObservation


def observation(index, *, window_seconds, latency, errors=0, cpu=20.0):
    request_count = 20
    return TelemetryObservation(
        timestamp=f"2026-09-30T12:00:{index:02d}+00:00",
        service="payment_service",
        window_seconds=window_seconds,
        request_count=request_count,
        error_count=errors,
        error_rate_pct=errors / request_count * 100,
        avg_latency_ms=latency,
        avg_success_latency_ms=latency if errors < request_count else None,
        avg_error_latency_ms=None if errors == 0 else latency * 2,
        cpu_usage_pct=cpu,
        packet_loss_pct=None,
        fault_latency_ms=0,
        fault_error_rate_pct=0,
        detector_evaluated=False,
        detector_result=None,
        detector_skip_reason="Missing required detector metrics: packet_loss_pct",
        experiment_phase="normal",
    )


def write_rows(path, rows):
    path.write_text("".join(row.model_dump_json() + "\n" for row in rows), encoding="utf-8")
    return path


def test_existing_collector_accepts_different_requested_traffic_profiles(tmp_path, monkeypatch):
    requested = []
    saved = []
    monkeypatch.setattr(collect_telemetry, "collect_observation", lambda **kwargs: requested.append(kwargs) or observation(0, window_seconds=1, latency=10))
    monkeypatch.setattr(collect_telemetry, "append_observation", lambda path, row: saved.append((path, row)))
    profiles = (("low", 0.20), ("medium", 0.10), ("high", 0.05))

    for level, interval in profiles:
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "collect_telemetry.py",
                "--phase",
                "normal",
                "--requests",
                "20",
                "--interval",
                str(interval),
                "--windows",
                "2",
                "--output",
                str(tmp_path / f"normal-load-{level}.jsonl"),
            ],
        )
        collect_telemetry.main()

    assert [(call["request_count"], call["request_interval_seconds"]) for call in requested] == [
        (20, 0.20), (20, 0.20), (20, 0.10), (20, 0.10), (20, 0.05), (20, 0.05)
    ]
    assert len(saved) == 6


def test_separate_load_files_group_and_report_measured_distributions(tmp_path):
    low = write_rows(
        tmp_path / "normal-load-low.jsonl",
        [observation(i, window_seconds=value, latency=10 + i) for i, value in enumerate((4, 5, 6))],
    )
    medium = write_rows(
        tmp_path / "normal-load-medium.jsonl",
        [observation(i + 3, window_seconds=value, latency=12 + i) for i, value in enumerate((2, 2.1, 2.2))],
    )
    high = write_rows(
        tmp_path / "normal-load-high.jsonl",
        [observation(i + 6, window_seconds=value, latency=15 + i) for i, value in enumerate((1, 1.1, 1.2))],
    )

    analysis = analyze_paths([low, medium, high])
    low_rate = load_group_summary(analysis.records, "low", "request_rate_rps")
    medium_rate = load_group_summary(analysis.records, "medium", "request_rate_rps")
    high_rate = load_group_summary(analysis.records, "high", "request_rate_rps")
    report = render_report(analysis)

    assert (low_rate["n"], medium_rate["n"], high_rate["n"]) == (3, 3, 3)
    assert low_rate["mean"] < medium_rate["mean"] < high_rate["mean"]
    assert "Normal-load profile comparison" in report
    assert "Success latency ms mean / median / SD / min / max" in report
    assert "Error latency ms mean / median / SD / min / max" in report
    assert "system-wide collector-host CPU, not payment-service CPU" in report
    assert "unavailable" in report.lower()
    assert "packet_loss_pct" in report
    assert "Current detector contract remains unchanged" not in report
    assert "Do not train" in report


def test_request_rate_correlations_and_existing_small_sample_safeguards(tmp_path):
    path = write_rows(
        tmp_path / "normal-load-high.jsonl",
        [
            observation(0, window_seconds=10, latency=10, errors=0),
            observation(1, window_seconds=5, latency=20, errors=1),
            observation(2, window_seconds=10 / 3, latency=30, errors=2),
        ],
    )
    records = analyze_paths([path]).records

    pairs, rate_latency, _note = correlation(records, "request_rate_rps", "avg_latency_ms")
    error_pairs, rate_errors, _note = correlation(records, "request_rate_rps", "error_rate_pct")
    assert pairs == error_pairs == 3
    assert rate_latency == 1.0
    assert rate_errors == 1.0

    too_few, coefficient, note = correlation(records[:2], "request_rate_rps", "avg_latency_ms")
    assert too_few == 2
    assert coefficient is None
    assert "fewer than 3" in note


def test_zero_error_rates_packet_loss_and_report_determinism(tmp_path):
    path = write_rows(
        tmp_path / "normal-load-low.jsonl",
        [observation(i, window_seconds=4 + i, latency=10 + i, errors=0) for i in range(3)],
    )
    analysis = analyze_paths([path])
    first = render_report(analysis)
    second = render_report(analysis)
    error_stats = load_group_summary(analysis.records, "low", "error_rate_pct")

    assert error_stats["min"] == error_stats["max"] == error_stats["mean"] == 0
    assert all(row.observation.packet_loss_pct is None for row in analysis.records)
    assert first == second
    assert "CPU is system-wide collector-host CPU, not payment-service CPU" in first
    assert "packet_loss_pct" in first
