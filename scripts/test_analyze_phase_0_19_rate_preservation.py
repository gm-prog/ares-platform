"""Unit tests for the Phase 0.19 rate-preservation analysis."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.analyze_phase_0_19_rate_preservation import (
    INVALID,
    NOT_PRESERVED,
    PRESERVED,
    analyze_campaign,
    analyze_source_run,
    discover_source_runs,
    main,
)


def row(
    *,
    phase: str,
    offered: float | None = 10.0,
    request_count: int = 50,
    window_seconds: float = 5.0,
    latency_ms: float = 12.0,
    error_rate_pct: float = 0.0,
    fault_latency_ms: float = 0.0,
    fault_error_rate_pct: float = 0.0,
    mean_lateness: float | None = 1.0,
    max_lateness: float | None = 2.0,
    saturation: int | None = 0,
    loop_lag_max: float | None = None,
) -> dict:
    return {
        "timestamp": "2026-10-01T00:00:00Z",
        "service": "payment_service",
        "window_seconds": window_seconds,
        "request_count": request_count,
        "error_count": int(request_count * error_rate_pct / 100.0),
        "error_rate_pct": error_rate_pct,
        "avg_latency_ms": latency_ms,
        "avg_success_latency_ms": latency_ms,
        "avg_error_latency_ms": None,
        "cpu_usage_pct": None,
        "packet_loss_pct": None,
        "fault_latency_ms": fault_latency_ms,
        "fault_error_rate_pct": fault_error_rate_pct,
        "detector_evaluated": False,
        "detector_result": None,
        "detector_skip_reason": "skipped",
        "experiment_phase": phase,
        "offered_request_rate_rps": offered,
        "scheduler_mean_lateness_ms": mean_lateness,
        "scheduler_max_lateness_ms": max_lateness,
        "concurrency_saturation_events": saturation,
        "event_loop_lag_mean_ms": None,
        "event_loop_lag_max_ms": loop_lag_max,
    }


def write_source_run(root: Path, rate: str, profile: str, run: int, rows: list[dict]) -> Path:
    path = root / rate / profile / f"independent-{run:02d}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(item) + "\n" for item in rows), encoding="utf-8")
    return path


def good_rows(windows: int = 2, profile: str = "latency-only") -> list[dict]:
    faults = {"latency-only": (500.0, 0.0), "error-only": (0.0, 50.0), "combined": (500.0, 50.0)}
    latency_ms, error_pct = faults[profile]
    rows: list[dict] = []
    rows += [row(phase="normal") for _ in range(windows)]
    rows += [
        row(
            phase="degraded",
            latency_ms=510.0,
            error_rate_pct=error_pct,
            fault_latency_ms=latency_ms,
            fault_error_rate_pct=error_pct,
            request_count=45,
        )
        for _ in range(windows)
    ]
    rows += [row(phase="recovery") for _ in range(windows)]
    return rows


def test_preserved_source_run_reports_offered_and_achieved_rates(tmp_path: Path):
    path = write_source_run(tmp_path, "medium", "latency-only", 1, good_rows())
    summary = analyze_source_run(path, windows_per_phase=2, expected_rate_rps=10.0)
    assert summary.classification == PRESERVED
    assert summary.offered_request_rate_rps == 10.0
    assert summary.normal_achieved_rps == pytest.approx(10.0)
    assert summary.degraded_achieved_rps == pytest.approx(9.0)
    assert summary.degraded_minus_normal_rps == pytest.approx(-1.0)
    assert summary.degraded_over_normal_ratio == pytest.approx(0.9)
    assert summary.recovery_minus_normal_rps == pytest.approx(0.0)
    assert summary.scheduler_valid and summary.concurrency_valid
    assert summary.rate_name == "medium" and summary.profile == "latency-only"
    assert summary.run == 1


def test_scheduler_gate_failure_is_not_preserved(tmp_path: Path):
    rows = good_rows()
    rows[0]["scheduler_max_lateness_ms"] = 99.0
    path = write_source_run(tmp_path, "medium", "latency-only", 1, rows)
    summary = analyze_source_run(path, windows_per_phase=2)
    assert summary.classification == NOT_PRESERVED
    assert summary.scheduler_valid is False
    assert any("lateness" in reason for reason in summary.reasons)


def test_complete_persisted_evidence_overrides_the_caller_hint(tmp_path: Path):
    """With full persisted evidence the telemetry is authoritative, not the hint."""
    path = write_source_run(tmp_path, "medium", "latency-only", 1, good_rows())
    summary = analyze_source_run(path, windows_per_phase=2, concurrency_saturated=True)
    assert summary.concurrency_saturation_events == 0
    assert summary.concurrency_valid is True
    assert summary.classification == PRESERVED


def test_zero_persisted_saturation_is_concurrency_valid(tmp_path: Path):
    path = write_source_run(tmp_path, "medium", "latency-only", 1, good_rows())
    summary = analyze_source_run(path, windows_per_phase=2)
    assert summary.concurrency_saturation_events == 0
    assert summary.concurrency_valid is True
    assert summary.classification == PRESERVED


def test_persisted_saturation_drives_not_preserved_without_caller_hint(tmp_path: Path):
    """The analyzer must read saturation from telemetry, not assume zero."""
    rows = good_rows()
    rows[3]["concurrency_saturation_events"] = 4
    path = write_source_run(tmp_path, "medium", "latency-only", 1, rows)
    summary = analyze_source_run(path, windows_per_phase=2)  # no concurrency_saturated arg
    assert summary.concurrency_saturation_events == 4
    assert summary.concurrency_valid is False
    assert summary.classification == NOT_PRESERVED
    assert any("concurrency saturation" in reason for reason in summary.reasons)


def test_mixed_saturation_counts_are_summed_across_windows(tmp_path: Path):
    rows = good_rows()
    rows[0]["concurrency_saturation_events"] = 1
    rows[2]["concurrency_saturation_events"] = 2
    rows[5]["concurrency_saturation_events"] = 0
    path = write_source_run(tmp_path, "medium", "latency-only", 1, rows)
    summary = analyze_source_run(path, windows_per_phase=2)
    assert summary.concurrency_saturation_events == 3
    assert summary.classification == NOT_PRESERVED


def test_mixed_persisted_and_missing_saturation_is_invalid(tmp_path: Path):
    """Partial concurrency evidence must fail closed, never be discarded."""
    rows = good_rows()
    del rows[1]["concurrency_saturation_events"]
    path = write_source_run(tmp_path, "medium", "latency-only", 1, rows)
    summary = analyze_source_run(path, windows_per_phase=2)
    assert summary.classification == INVALID
    assert any("evidence incomplete" in reason for reason in summary.reasons)


def test_mixed_evidence_is_invalid_even_when_persisted_values_are_zero(tmp_path: Path):
    rows = good_rows()
    for item in rows[:3]:
        del item["concurrency_saturation_events"]
    path = write_source_run(tmp_path, "medium", "error-only", 1, rows)
    summary = analyze_source_run(path, windows_per_phase=2)
    assert summary.classification == INVALID


def test_legacy_rows_without_saturation_field_stay_loadable(tmp_path: Path):
    rows = good_rows()
    for item in rows:
        del item["concurrency_saturation_events"]
        del item["event_loop_lag_mean_ms"]
        del item["event_loop_lag_max_ms"]
    path = write_source_run(tmp_path, "medium", "latency-only", 1, rows)
    summary = analyze_source_run(path, windows_per_phase=2)
    assert summary.concurrency_saturation_events is None
    assert summary.concurrency_valid is True  # unknown, caller hint absent
    assert summary.classification == PRESERVED
    # Legacy datasets still honour the explicit caller hint.
    hinted = analyze_source_run(path, windows_per_phase=2, concurrency_saturated=True)
    assert hinted.classification == NOT_PRESERVED


def test_event_loop_lag_is_reported_when_present(tmp_path: Path):
    rows = good_rows()
    rows[2]["event_loop_lag_max_ms"] = 12.5
    path = write_source_run(tmp_path, "medium", "latency-only", 1, rows)
    summary = analyze_source_run(path, windows_per_phase=2)
    assert summary.event_loop_lag_max_ms == 12.5


def test_inconsistent_offered_rate_is_invalid(tmp_path: Path):
    rows = good_rows()
    rows[-1]["offered_request_rate_rps"] = 16.0
    path = write_source_run(tmp_path, "medium", "latency-only", 1, rows)
    summary = analyze_source_run(path, windows_per_phase=2)
    assert summary.classification == INVALID
    assert summary.offered_rate_consistent is False


def test_wrong_window_counts_are_invalid(tmp_path: Path):
    rows = good_rows()[:-1]
    path = write_source_run(tmp_path, "medium", "latency-only", 1, rows)
    assert analyze_source_run(path, windows_per_phase=2).classification == INVALID


def test_fault_metadata_mismatch_is_invalid(tmp_path: Path):
    rows = good_rows(profile="error-only")
    rows[2]["fault_latency_ms"] = 500.0
    path = write_source_run(tmp_path, "medium", "error-only", 1, rows)
    summary = analyze_source_run(path, windows_per_phase=2)
    assert summary.classification == INVALID
    assert any("fault" in reason for reason in summary.reasons)


def test_malformed_rows_are_invalid(tmp_path: Path):
    path = write_source_run(tmp_path, "medium", "combined", 1, good_rows(profile="combined"))
    with path.open("a", encoding="utf-8") as handle:
        handle.write("{not json}\n")
    assert analyze_source_run(path, windows_per_phase=2).classification == INVALID


def test_campaign_aggregates_by_rate_and_profile(tmp_path: Path):
    for rate in ("low", "medium", "high"):
        for profile in ("latency-only", "error-only", "combined"):
            offered = {"low": 5.0, "medium": 10.0, "high": 16.0}[rate]
            rows = good_rows(profile=profile)
            for item in rows:
                item["offered_request_rate_rps"] = offered
                item["scheduler_max_lateness_ms"] = 1.0
                item["scheduler_mean_lateness_ms"] = 0.5
            write_source_run(tmp_path, rate, profile, 1, rows)
    report = analyze_campaign(tmp_path, windows_per_phase=2)
    assert report["inventory"]["source_runs"] == 9
    assert report["inventory"]["windows"] == 54
    assert report["inventory"]["normal_windows"] == 18
    assert report["classification_counts"][PRESERVED] == 9
    assert set(report["by_workload_rate"]) == {"low", "medium", "high"}
    assert set(report["by_fault_profile"]) == {"latency-only", "error-only", "combined"}
    assert report["by_workload_rate"]["low"]["offered_request_rate_rps"] == [5.0]
    assert len(discover_source_runs(tmp_path)) == 9


def test_main_writes_report_and_fails_on_missing_input(tmp_path: Path):
    write_source_run(tmp_path, "medium", "latency-only", 1, good_rows())
    report_path = tmp_path / "out" / "rate-preservation.json"
    code = main(
        [
            "--input-dir",
            str(tmp_path),
            "--report",
            str(report_path),
            "--windows-per-phase",
            "2",
        ]
    )
    assert code == 0
    payload = json.loads(report_path.read_text(encoding="utf-8"))
    assert payload["inventory"]["source_runs"] == 1
    assert main(["--input-dir", str(tmp_path / "missing"), "--report", str(report_path)]) == 1


# --- Regression tests for integrity gaps ---


def test_wrong_offered_rate_for_workload_is_invalid(tmp_path: Path):
    """All rows consistently report the wrong rate for the workload directory."""
    rows = good_rows()
    # Set offered rate to 16.0 but workload directory is "medium" (expected 10.0)
    for item in rows:
        item["offered_request_rate_rps"] = 16.0
    path = write_source_run(tmp_path, "medium", "latency-only", 1, rows)
    summary = analyze_source_run(path, windows_per_phase=2, expected_rate_rps=10.0)
    assert summary.classification == INVALID
    assert summary.offered_rate_consistent is False
    assert any("does not match expected" in reason for reason in summary.reasons)


def test_missing_offered_rate_metadata_is_invalid(tmp_path: Path):
    """One row has missing offered-request-rate metadata."""
    rows = good_rows()
    del rows[2]["offered_request_rate_rps"]
    path = write_source_run(tmp_path, "medium", "latency-only", 1, rows)
    summary = analyze_source_run(path, windows_per_phase=2)
    assert summary.classification == INVALID
    assert any("missing offered_request_rate_rps" in reason for reason in summary.reasons)


def test_missing_scheduler_lateness_is_invalid(tmp_path: Path):
    """One row has missing scheduler mean and/or max lateness."""
    rows = good_rows()
    rows[1]["scheduler_mean_lateness_ms"] = None
    path = write_source_run(tmp_path, "medium", "latency-only", 1, rows)
    summary = analyze_source_run(path, windows_per_phase=2)
    assert summary.classification == INVALID
    assert summary.scheduler_evidence_complete is False
    assert any("scheduler evidence incomplete" in reason for reason in summary.reasons)


def test_unknown_rate_directory_is_invalid(tmp_path: Path):
    """Unknown rate directory name cannot produce PRESERVED."""
    rows = good_rows()
    path = write_source_run(tmp_path, "ultra", "latency-only", 1, rows)
    summary = analyze_source_run(path, windows_per_phase=2)
    assert summary.classification == INVALID
    assert any("unknown rate directory" in reason for reason in summary.reasons)


def test_unknown_fault_profile_is_invalid(tmp_path: Path):
    """Unknown fault-profile directory name cannot produce PRESERVED."""
    rows = good_rows()
    path = write_source_run(tmp_path, "medium", "unknown-profile", 1, rows)
    summary = analyze_source_run(path, windows_per_phase=2)
    assert summary.classification == INVALID
    assert any("unknown fault profile" in reason for reason in summary.reasons)


def test_unknown_experiment_phase_is_invalid(tmp_path: Path):
    """An extra unknown-phase row cannot be ignored."""
    rows = good_rows()
    rows.append(row(phase="unknown-phase"))
    path = write_source_run(tmp_path, "medium", "latency-only", 1, rows)
    summary = analyze_source_run(path, windows_per_phase=2)
    assert summary.classification == INVALID
    # Unknown phase is caught by Pydantic validation as malformed telemetry
    assert any("malformed telemetry" in reason for reason in summary.reasons)


def test_zero_duration_window_is_invalid(tmp_path: Path):
    """Zero-duration evidence cannot be PRESERVED."""
    rows = good_rows()
    rows[0]["window_seconds"] = 0.0
    path = write_source_run(tmp_path, "medium", "latency-only", 1, rows)
    summary = analyze_source_run(path, windows_per_phase=2)
    assert summary.classification == INVALID
    assert any("duration <= 0" in reason for reason in summary.reasons)


def test_valid_complete_run_still_preserved(tmp_path: Path):
    """A valid complete run is still PRESERVED after the integrity fixes."""
    path = write_source_run(tmp_path, "medium", "latency-only", 1, good_rows())
    summary = analyze_source_run(path, windows_per_phase=2, expected_rate_rps=10.0)
    assert summary.classification == PRESERVED
    assert summary.scheduler_evidence_complete is True
    assert summary.offered_rate_consistent is True


def test_complete_run_with_gate_breach_still_not_preserved(tmp_path: Path):
    """A complete run with a genuine max-lateness breach is still NOT_PRESERVED."""
    rows = good_rows()
    rows[0]["scheduler_max_lateness_ms"] = 99.0
    path = write_source_run(tmp_path, "medium", "latency-only", 1, rows)
    summary = analyze_source_run(path, windows_per_phase=2, expected_rate_rps=10.0)
    assert summary.classification == NOT_PRESERVED
    assert summary.scheduler_evidence_complete is True
    assert summary.scheduler_valid is False


def test_medium_run_with_wrong_offered_rate_is_invalid_without_explicit_expected(tmp_path: Path):
    """A medium/ run whose rows all report 16 RPS is INVALID even without explicit expected_rate_rps.

    The analyzer must enforce the expected rate from RATES[rate_name] whenever the rate
    directory is recognized, even when expected_rate_rps is omitted by the caller.
    """
    rows = good_rows()
    # Set all rows to report 16 RPS (which is the "high" rate, not "medium")
    for item in rows:
        item["offered_request_rate_rps"] = 16.0
    path = write_source_run(tmp_path, "medium", "latency-only", 1, rows)
    # Call without expected_rate_rps - analyzer should look up RATES["medium"] = 10.0
    summary = analyze_source_run(path, windows_per_phase=2)
    assert summary.classification == INVALID
    assert summary.offered_rate_consistent is False
    assert any("does not match expected" in reason for reason in summary.reasons)
    assert any("10.0" in reason for reason in summary.reasons)
