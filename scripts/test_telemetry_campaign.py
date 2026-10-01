import pytest

from scripts import run_telemetry_campaign as campaign_module
from scripts.payment_telemetry import TelemetryObservation


def sample_observation(phase):
    return TelemetryObservation(
        timestamp="2026-09-30T12:00:00+00:00",
        service="payment_service",
        window_seconds=2.0,
        request_count=4,
        error_count=1,
        error_rate_pct=25.0,
        avg_latency_ms=20.0,
        avg_success_latency_ms=10.0,
        avg_error_latency_ms=50.0,
        cpu_usage_pct=None,
        packet_loss_pct=None,
        fault_latency_ms=0.0,
        fault_error_rate_pct=0.0,
        detector_evaluated=False,
        detector_result=None,
        detector_skip_reason="Missing required detector metrics: cpu_usage_pct, packet_loss_pct",
        experiment_phase=phase,
    )


def test_campaign_propagates_configured_profile_and_writes_inventory(tmp_path, monkeypatch):
    output = tmp_path / "campaign.jsonl"
    configured = []
    observed_phases = []
    monkeypatch.setattr(campaign_module, "check_services", lambda *_args: None)
    monkeypatch.setattr(
        campaign_module,
        "configure_faults",
        lambda _url, latency, errors: configured.append((latency, errors)),
    )

    def collect(**kwargs):
        observed_phases.append(kwargs["experiment_phase"])
        return sample_observation(kwargs["experiment_phase"])

    monkeypatch.setattr(campaign_module, "collect_observation", collect)
    inventory = campaign_module.campaign(
        payment_url="http://payment",
        anomaly_url="http://anomaly",
        output=output,
        windows_per_phase=2,
        request_count=4,
        interval_seconds=0,
        degraded_latency_ms=725,
        degraded_error_rate_pct=12.5,
    )

    assert observed_phases == ["normal"] * 2 + ["degraded"] * 2 + ["recovery"] * 2
    assert configured == [(0.0, 0.0), (725, 12.5), (0.0, 0.0), (0.0, 0.0)]
    assert inventory["total_observations"] == 6
    assert inventory["phase_metadata_present"] is True
    assert inventory["average_request_rate_rps"] == 2.0


def test_campaign_restores_faults_when_collection_fails(tmp_path, monkeypatch):
    configured = []
    monkeypatch.setattr(campaign_module, "check_services", lambda *_args: None)
    monkeypatch.setattr(
        campaign_module,
        "configure_faults",
        lambda _url, latency, errors: configured.append((latency, errors)),
    )

    calls = 0

    def fail_collect(**_kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("collection failed")
        return sample_observation("normal")

    monkeypatch.setattr(campaign_module, "collect_observation", fail_collect)
    with pytest.raises(RuntimeError, match="collection failed"):
        campaign_module.campaign(
            payment_url="http://payment",
            anomaly_url="http://anomaly",
            output=tmp_path / "failed.jsonl",
            windows_per_phase=1,
            request_count=1,
            interval_seconds=0,
        )

    assert configured == [(0.0, 0.0), (500.0, 50.0), (0.0, 0.0)]


@pytest.mark.parametrize(
    ("latency", "errors", "message"),
    [(-1, 0, "latency"), (0, -0.1, "error rate"), (0, 100.1, "error rate")],
)
def test_campaign_rejects_invalid_degraded_profile_before_service_checks(
    tmp_path, monkeypatch, latency, errors, message
):
    monkeypatch.setattr(
        campaign_module,
        "check_services",
        lambda *_args: pytest.fail("services should not be checked for invalid input"),
    )
    with pytest.raises(ValueError, match=message):
        campaign_module.campaign(
            payment_url="http://payment",
            anomaly_url="http://anomaly",
            output=tmp_path / "invalid.jsonl",
            windows_per_phase=1,
            request_count=1,
            interval_seconds=0,
            degraded_latency_ms=latency,
            degraded_error_rate_pct=errors,
        )
