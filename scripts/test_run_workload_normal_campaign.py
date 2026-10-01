from __future__ import annotations

import sys

import pytest

from scripts import run_workload_normal_campaign as runner
from scripts.payment_telemetry import TelemetryObservation


def make_observation(
    *,
    phase="normal",
    request_count=10,
    window_seconds=2.0,
    latency=10.0,
):
    return TelemetryObservation(
        timestamp="2026-09-30T12:00:00+00:00",
        service="payment_service",
        window_seconds=window_seconds,
        request_count=request_count,
        error_count=0,
        error_rate_pct=0.0,
        avg_latency_ms=latency,
        avg_success_latency_ms=latency,
        avg_error_latency_ms=None,
        cpu_usage_pct=None,
        packet_loss_pct=None,
        fault_latency_ms=0.0,
        fault_error_rate_pct=0.0,
        detector_evaluated=False,
        detector_result=None,
        detector_skip_reason="detector is not ready",
        experiment_phase=phase,
    )


def test_presets_collect_sequential_normal_runs_into_separate_files(tmp_path, monkeypatch):
    collected = []
    monkeypatch.setattr(runner, "check_services", lambda *_args: None)
    monkeypatch.setattr(
        runner,
        "collect_observation",
        lambda **kwargs: collected.append(kwargs) or make_observation(),
    )

    results = runner.run_workload_normal_campaigns(
        output_dir=tmp_path / "phase-0.17",
        runs_per_preset=2,
        windows_per_run=3,
        request_count=10,
    )

    assert len(collected) == 3 * 2 * 3
    assert all(call["experiment_phase"] == "normal" for call in collected)
    assert all(call["request_count"] == 10 for call in collected)
    # Sequential order: all low runs, then medium, then high.
    assert [call["request_interval_seconds"] for call in collected] == [0.20] * 6 + [0.10] * 6 + [0.05] * 6
    assert [result["preset"] for result in results] == ["low"] * 2 + ["medium"] * 2 + ["high"] * 2
    assert [result["run"] for result in results] == [1, 2, 1, 2, 1, 2]
    assert all(result["inventory"]["valid_jsonl"] for result in results)
    assert all(result["inventory"]["all_normal_phase"] for result in results)
    assert all(result["inventory"]["total_observations"] == 3 for result in results)
    output_dir = tmp_path / "phase-0.17"
    for preset in ("low", "medium", "high"):
        for run in (1, 2):
            assert (output_dir / preset / f"independent-{run:02d}.jsonl").is_file()


def test_refuses_to_overwrite_nonempty_planned_run_file(tmp_path, monkeypatch):
    target = tmp_path / "phase-0.17" / "medium" / "independent-02.jsonl"
    target.parent.mkdir(parents=True)
    target.write_text("existing\n", encoding="utf-8")
    monkeypatch.setattr(
        runner,
        "collect_observation",
        lambda **_kwargs: pytest.fail("preflight must happen before collection"),
    )

    with pytest.raises(FileExistsError, match="independent-02.jsonl"):
        runner.run_workload_normal_campaigns(output_dir=tmp_path / "phase-0.17")


def test_failure_identifies_preset_and_run_and_preserves_earlier_files(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "check_services", lambda *_args: None)
    medium_calls = 0

    def fail_medium_run_two(**kwargs):
        nonlocal medium_calls
        if kwargs["request_interval_seconds"] == 0.10:
            medium_calls += 1
            if medium_calls == 3:  # medium run 2, window 1 (run 1 has 2 windows)
                raise RuntimeError("service stopped")
        return make_observation()

    monkeypatch.setattr(runner, "collect_observation", fail_medium_run_two)

    with pytest.raises(
        runner.WorkloadCampaignError,
        match=r"medium run 2/3 failed.*service stopped",
    ):
        runner.run_workload_normal_campaigns(
            output_dir=tmp_path / "phase-0.17",
            runs_per_preset=3,
            windows_per_run=2,
            request_count=10,
        )

    output_dir = tmp_path / "phase-0.17"
    # Earlier successfully collected files are preserved.
    for run in (1, 2, 3):
        assert (output_dir / "low" / f"independent-{run:02d}.jsonl").is_file()
    assert (output_dir / "medium" / "independent-01.jsonl").is_file()
    # The failed run and later runs are not completed.
    assert not (output_dir / "medium" / "independent-03.jsonl").exists()
    assert not (output_dir / "high").exists()


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ({"runs_per_preset": 0}, "positive integer"),
        ({"runs_per_preset": 2.5}, "positive integer"),
        ({"runs_per_preset": True}, "positive integer"),
        ({"windows_per_run": 0}, "positive integer"),
        ({"request_count": 0}, "positive integer"),
        ({"low_interval_seconds": -0.1}, "nonnegative"),
        ({"medium_interval_seconds": float("nan")}, "nonnegative"),
        ({"high_interval_seconds": float("inf")}, "nonnegative"),
    ],
)
def test_rejects_invalid_settings_before_collection(tmp_path, monkeypatch, settings, message):
    monkeypatch.setattr(
        runner,
        "collect_observation",
        lambda **_kwargs: pytest.fail("invalid settings must be rejected before collection"),
    )

    with pytest.raises(ValueError, match=message):
        runner.run_workload_normal_campaigns(output_dir=tmp_path, **settings)


def test_invalid_jsonl_output_fails_run_and_identifies_it(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "check_services", lambda *_args: None)
    monkeypatch.setattr(runner, "collect_observation", lambda **_kwargs: make_observation())
    def write_garbage(path, _observation):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("not json\n", encoding="utf-8")

    monkeypatch.setattr(runner, "append_observation", write_garbage)

    with pytest.raises(
        runner.WorkloadCampaignError,
        match=r"low run 1/1 failed.*JSONL validation",
    ):
        runner.run_workload_normal_campaigns(
            output_dir=tmp_path / "phase-0.17",
            runs_per_preset=1,
            windows_per_run=1,
        )


def test_non_normal_observation_fails_run(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "check_services", lambda *_args: None)
    monkeypatch.setattr(
        runner,
        "collect_observation",
        lambda **_kwargs: make_observation(phase="degraded"),
    )

    with pytest.raises(
        runner.WorkloadCampaignError,
        match=r"low run 1/1 failed.*non-normal",
    ):
        runner.run_workload_normal_campaigns(
            output_dir=tmp_path / "phase-0.17",
            runs_per_preset=1,
            windows_per_run=1,
        )


def test_checks_services_before_collecting(tmp_path, monkeypatch):
    checked = []
    monkeypatch.setattr(runner, "check_services", lambda *args: checked.append(args))
    monkeypatch.setattr(runner, "collect_observation", lambda **_kwargs: make_observation())

    runner.run_workload_normal_campaigns(
        output_dir=tmp_path,
        runs_per_preset=1,
        windows_per_run=1,
        payment_url="http://payment",
        anomaly_url="http://anomaly",
    )

    assert checked == [("http://payment", "http://anomaly")]


def test_service_check_failure_aborts_before_collection(tmp_path, monkeypatch):
    def fail_check(*_args):
        raise runner.requests.ConnectionError("payment unavailable")

    monkeypatch.setattr(runner, "check_services", fail_check)
    monkeypatch.setattr(
        runner,
        "collect_observation",
        lambda **_kwargs: pytest.fail("collection must not start"),
    )

    with pytest.raises(runner.requests.ConnectionError, match="payment unavailable"):
        runner.run_workload_normal_campaigns(output_dir=tmp_path)


def test_main_reports_failure_and_returns_nonzero(tmp_path, monkeypatch, capsys):
    def fail(**_kwargs):
        raise runner.WorkloadCampaignError(
            "high run 2/3 failed (data/telemetry/phase-0.17/high/independent-02.jsonl): "
            "service stopped"
        )

    monkeypatch.setattr(runner, "run_workload_normal_campaigns", fail)
    monkeypatch.setattr(
        sys,
        "argv",
        ["run_workload_normal_campaign.py", "--output-dir", str(tmp_path)],
    )

    assert runner.main() == 1
    assert "high run 2/3 failed" in capsys.readouterr().err


def test_main_prints_run_inventory_on_success(tmp_path, monkeypatch, capsys):
    fake_result = [
        {
            "preset": "low",
            "requested_interval_seconds": 0.2,
            "run": 1,
            "source": "data/telemetry/phase-0.17/low/independent-01.jsonl",
            "inventory": {
                "total_observations": 8,
                "valid_jsonl": True,
                "all_normal_phase": True,
            },
        }
    ]
    monkeypatch.setattr(runner, "run_workload_normal_campaigns", lambda **_kwargs: fake_result)
    monkeypatch.setattr(
        sys,
        "argv",
        ["run_workload_normal_campaign.py", "--output-dir", str(tmp_path)],
    )

    assert runner.main() == 0
    out = capsys.readouterr().out
    assert "low run 1" in out
    assert "total_observations: 8" in out
