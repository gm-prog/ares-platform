"""Unit tests for the Phase 0.19 open-loop rate-preserved fault campaign."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from scripts.payment_telemetry import TelemetryObservation, load_observations_detailed
from scripts.run_rate_preserved_fault_campaign import (
    DEFAULT_CONCURRENCY,
    FAULT_PROFILES,
    RATES,
    CampaignError,
    FaultResetError,
    PaymentClient,
    WindowResult,
    build_observation,
    ensure_absent_outputs,
    planned_start_offsets,
    preflight,
    reset_faults,
    run_campaign,
    run_open_loop_window,
    run_source_run,
    scheduler_gate_ms,
    source_run_path,
    validate_parameters,
    wait_until_deadline,
    quiesced_gc,
)


class FakeResponse:
    def __init__(self, status_code: int = 200, payload: dict | None = None) -> None:
        self.status_code = status_code
        self._payload = payload or {}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self) -> dict:
        return self._payload


class FakeClient:
    """Async payment/anomaly stand-in; never touches Docker or the network."""

    def __init__(self, *, latency_s: float = 0.0, fail_every: int | None = None) -> None:
        self.fault_config = {"inject_latency_ms": 0.0, "error_rate_pct": 0.0}
        self.configure_calls: list[dict] = []
        self.pay_calls = 0
        self.max_in_flight = 0
        self._in_flight = 0
        self.latency_s = latency_s
        self.fail_every = fail_every
        self.closed = False

    async def get(self, url: str, timeout: float = 5.0) -> FakeResponse:
        if url.endswith("/healthz"):
            return FakeResponse(200, {"status": "healthy"})
        if url.endswith("/api/v1/faults/config"):
            return FakeResponse(200, dict(self.fault_config))
        raise AssertionError(f"unexpected GET {url}")

    async def post(self, url: str, json: dict, timeout: float = 5.0) -> FakeResponse:
        if url.endswith("/api/v1/faults/configure"):
            self.fault_config = dict(json)
            self.configure_calls.append(dict(json))
            return FakeResponse(200, dict(self.fault_config))
        if url.endswith("/api/v1/pay"):
            self.pay_calls += 1
            index = self.pay_calls
            self._in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self._in_flight)
            try:
                delay = self.latency_s + self.fault_config["inject_latency_ms"] / 1000.0
                if delay:
                    await asyncio.sleep(delay)
            finally:
                self._in_flight -= 1
            if self.fail_every and index % self.fail_every == 0:
                return FakeResponse(500)
            return FakeResponse(200, {"status": "SUCCESS"})
        raise AssertionError(f"unexpected POST {url}")

    async def aclose(self) -> None:
        self.closed = True


def test_loop_lag_diagnostic_is_disabled_by_default():
    client = FakeClient()
    payment = PaymentClient(client, "http://payment")
    window = asyncio.run(
        run_open_loop_window(
            send_request=payment.pay,
            target_rate_rps=10.0,
            window_duration_seconds=0.3,
            concurrency=8,
        )
    )
    assert window.event_loop_lag_mean_ms is None
    assert window.event_loop_lag_max_ms is None


def test_loop_lag_diagnostic_records_lag_and_cleans_up_when_enabled():
    client = FakeClient(latency_s=0.01)
    payment = PaymentClient(client, "http://payment")
    window = asyncio.run(
        run_open_loop_window(
            send_request=payment.pay,
            target_rate_rps=20.0,
            window_duration_seconds=0.4,
            concurrency=16,
            diagnose_loop_lag=True,
        )
    )
    assert window.event_loop_lag_mean_ms is not None
    assert window.event_loop_lag_max_ms is not None
    assert window.event_loop_lag_max_ms >= window.event_loop_lag_mean_ms >= 0.0
    # The probe must not disturb the experiment itself.
    assert window.request_count == 8
    assert window.concurrency_saturation_events == 0


def test_loop_lag_diagnostic_does_not_prevent_window_completion():
    """A window with diagnostics still finishes and awaits every request."""
    client = FakeClient(latency_s=0.05, fail_every=2)
    payment = PaymentClient(client, "http://payment")
    window = asyncio.run(
        run_open_loop_window(
            send_request=payment.pay,
            target_rate_rps=10.0,
            window_duration_seconds=0.5,
            concurrency=8,
            diagnose_loop_lag=True,
        )
    )
    assert window.request_count == 5
    assert window.error_count == 2
    assert window.window_seconds > 0


def test_quiesced_gc_restores_the_previously_enabled_state():
    import gc

    assert gc.isenabled()
    with quiesced_gc(True):
        assert not gc.isenabled()  # Suspended only inside the measured window.
    assert gc.isenabled()

    with quiesced_gc(False):
        assert gc.isenabled()  # Opt-out keeps automatic collection running.
    assert gc.isenabled()


def test_quiesced_gc_restores_a_previously_disabled_state():
    """A caller that had GC off must still have it off afterwards."""
    import gc

    gc.disable()
    try:
        with quiesced_gc(True):
            assert not gc.isenabled()
        assert not gc.isenabled()  # Never force-enable the caller's GC.

        with quiesced_gc(False):
            assert not gc.isenabled()
        assert not gc.isenabled()
    finally:
        gc.enable()


def test_quiesced_gc_restores_state_after_an_exception():
    import gc

    assert gc.isenabled()
    with pytest.raises(RuntimeError):
        with quiesced_gc(True):
            assert not gc.isenabled()
            raise RuntimeError("window failed")
    assert gc.isenabled()  # Restored even when the window raises.

    gc.disable()
    try:
        with pytest.raises(RuntimeError):
            with quiesced_gc(True):
                raise RuntimeError("window failed")
        assert not gc.isenabled()
    finally:
        gc.enable()


def test_window_persists_concurrency_saturation_into_the_observation():
    client = FakeClient(latency_s=0.2)
    payment = PaymentClient(client, "http://payment")
    saturated = asyncio.run(
        run_open_loop_window(
            send_request=payment.pay,
            target_rate_rps=50.0,
            window_duration_seconds=0.4,
            concurrency=3,
        )
    )
    assert saturated.concurrency_saturation_events > 0
    observation = build_observation(
        window=saturated,
        experiment_phase="degraded",
        fault_latency_ms=500.0,
        fault_error_rate_pct=0.0,
    )
    assert observation.concurrency_saturation_events == saturated.concurrency_saturation_events

    clean = asyncio.run(
        run_open_loop_window(
            send_request=PaymentClient(FakeClient(), "http://payment").pay,
            target_rate_rps=10.0,
            window_duration_seconds=0.3,
            concurrency=64,
        )
    )
    clean_observation = build_observation(
        window=clean,
        experiment_phase="normal",
        fault_latency_ms=0.0,
        fault_error_rate_pct=0.0,
    )
    assert clean_observation.concurrency_saturation_events == 0
    assert clean_observation.event_loop_lag_max_ms is None


def test_wait_until_deadline_uses_coarse_sleep_then_cooperative_fine_yields():
    """Far from the deadline: one coarse sleep. Near it: cooperative yields."""
    now = {"t": 100.0}
    calls: list[float] = []

    def clock() -> float:
        return now["t"]

    async def sleep(delay: float) -> None:
        calls.append(delay)
        # A coarse sleep overshoots slightly, as a real OS timer would.
        now["t"] += (delay + 0.001) if delay > 0 else 0.0005

    asyncio.run(
        wait_until_deadline(
            100.5, clock=clock, sleep=sleep, fine_wait_seconds=0.02
        )
    )
    assert calls[0] == pytest.approx(0.48)  # Coarse: deadline - fine window.
    assert calls[1:] and all(delay == 0 for delay in calls[1:])  # Fine: yields only.
    assert now["t"] >= 100.5


def test_wait_until_deadline_returns_at_or_after_the_deadline():
    now = {"t": 0.0}

    def clock() -> float:
        return now["t"]

    async def sleep(delay: float) -> None:
        now["t"] += delay if delay > 0 else 0.0001

    asyncio.run(wait_until_deadline(0.25, clock=clock, sleep=sleep, fine_wait_seconds=0.02))
    assert clock() >= 0.25
    # An already-passed deadline must not sleep or hang.
    before = clock()
    asyncio.run(wait_until_deadline(before - 1.0, clock=clock, sleep=sleep))
    assert clock() == before


def test_fine_wait_yields_through_the_injected_sleep_and_never_busy_spins():
    """The fine phase must hand control back to the loop, not block it."""
    now = {"t": 0.0}
    yields = {"count": 0}

    def clock() -> float:
        return now["t"]

    async def sleep(delay: float) -> None:
        if delay == 0:
            yields["count"] += 1
            now["t"] += 0.002  # Other loop work progresses during each yield.
        else:
            now["t"] += delay

    progressed: list[int] = []

    async def background() -> None:
        for _ in range(3):
            await asyncio.sleep(0)
            progressed.append(1)

    async def scenario() -> None:
        task = asyncio.ensure_future(background())
        await wait_until_deadline(0.1, clock=clock, sleep=sleep, fine_wait_seconds=0.02)
        await task

    asyncio.run(scenario())
    assert yields["count"] >= 2  # Fine phase really yielded repeatedly.
    assert progressed == [1, 1, 1]  # In-flight work was never starved.


def test_wait_until_deadline_rejects_negative_fine_window():
    with pytest.raises(ValueError):
        asyncio.run(wait_until_deadline(0.0, fine_wait_seconds=-0.001))


def test_scheduler_gate_fraction_is_unchanged():
    from scripts.run_rate_preserved_fault_campaign import SCHEDULER_LATENESS_GATE_FRACTION

    assert SCHEDULER_LATENESS_GATE_FRACTION == 0.10


def test_planned_start_offsets_are_deterministic_and_fixed_rate():
    assert planned_start_offsets(5.0, 5.0) == tuple(i / 5.0 for i in range(25))
    assert len(planned_start_offsets(10.0, 5.0)) == 50
    assert len(planned_start_offsets(16.0, 5.0)) == 80
    offsets = planned_start_offsets(16.0, 5.0)
    gaps = {round(b - a, 9) for a, b in zip(offsets, offsets[1:])}
    assert gaps == {round(1 / 16.0, 9)}


def test_planned_start_offsets_reject_invalid_parameters():
    for rate, duration in ((0.0, 5.0), (-1.0, 5.0), (float("nan"), 5.0), (5.0, 0.0)):
        with pytest.raises(ValueError):
            planned_start_offsets(rate, duration)


def test_scheduler_gate_is_ten_percent_of_inter_arrival_period():
    assert scheduler_gate_ms(5.0) == pytest.approx(20.0)
    assert scheduler_gate_ms(10.0) == pytest.approx(10.0)
    assert scheduler_gate_ms(16.0) == pytest.approx(6.25)


def test_scheduler_uses_injected_monotonic_clock_and_does_not_wait_for_responses():
    """Slow responses must not delay later scheduled arrivals (open-loop)."""
    now = {"t": 1000.0}
    slept: list[float] = []

    def clock() -> float:
        return now["t"]

    async def sleep(delay: float) -> None:
        slept.append(delay)
        await asyncio.sleep(0)  # Let already-scheduled requests start.
        # Even a zero-delay cooperative yield consumes real time.
        now["t"] += delay if delay > 0 else 0.0005

    started: list[float] = []

    async def send_request(index: int) -> bool:
        started.append(now["t"])
        await asyncio.sleep(0)  # In flight across scheduler iterations.
        return True

    result = asyncio.run(
        run_open_loop_window(
            send_request=send_request,
            target_rate_rps=10.0,
            window_duration_seconds=1.0,
            concurrency=16,
            clock=clock,
            sleep=sleep,
        )
    )
    assert result.planned_request_starts == 10
    assert result.request_count == 10
    coarse = [delay for delay in slept if delay > 0]
    # One coarse sleep per arrival, stopping short by the fine-wait window.
    assert coarse == pytest.approx([0.1 - 0.02] * 9, abs=1e-3)
    assert any(delay == 0 for delay in slept)  # Fine phase yielded.
    assert result.max_lateness_ms < scheduler_gate_ms(10.0)
    assert result.mean_lateness_ms < scheduler_gate_ms(10.0)
    assert result.offered_request_rate_rps == 10.0


def test_scheduler_lateness_normalizes_negative_noise_and_measures_delay():
    now = {"t": 0.0}

    def clock() -> float:
        return now["t"]

    async def sleep(delay: float) -> None:
        await asyncio.sleep(0)
        if delay == 0:
            now["t"] += 0.0005
            return
        now["t"] += delay + 0.05  # Oversleep: 50 ms of lateness per arrival.

    async def send_request(index: int) -> bool:
        return True

    result = asyncio.run(
        run_open_loop_window(
            send_request=send_request,
            target_rate_rps=10.0,
            window_duration_seconds=0.5,
            concurrency=8,
            clock=clock,
            sleep=sleep,
        )
    )
    assert result.max_lateness_ms > scheduler_gate_ms(10.0)
    assert result.mean_lateness_ms >= 0.0
    assert min(a.lateness_ms for a in result.attempts) >= 0.0


def test_bounded_concurrency_limits_in_flight_requests_and_flags_saturation():
    client = FakeClient(latency_s=0.2)
    payment = PaymentClient(client, "http://payment")
    result = asyncio.run(
        run_open_loop_window(
            send_request=payment.pay,
            target_rate_rps=50.0,
            window_duration_seconds=0.4,
            concurrency=3,
        )
    )
    assert client.max_in_flight <= 3
    assert result.concurrency_saturation_events > 0
    assert result.request_count == 20


def test_window_awaits_outstanding_requests_and_records_errors():
    client = FakeClient(latency_s=0.02, fail_every=2)
    payment = PaymentClient(client, "http://payment")
    result = asyncio.run(
        run_open_loop_window(
            send_request=payment.pay,
            target_rate_rps=20.0,
            window_duration_seconds=0.5,
            concurrency=DEFAULT_CONCURRENCY,
        )
    )
    assert result.request_count == 10
    assert result.error_count == 5
    assert result.window_seconds > 0
    assert result.achieved_request_rate_rps == pytest.approx(
        result.request_count / result.window_seconds
    )


def test_transport_exceptions_count_as_errors():
    async def send_request(index: int) -> bool:
        raise RuntimeError("connection reset")

    result = asyncio.run(
        run_open_loop_window(
            send_request=send_request,
            target_rate_rps=10.0,
            window_duration_seconds=0.3,
            concurrency=8,
        )
    )
    assert result.request_count == 3
    assert result.error_count == 3


def test_build_observation_carries_offered_rate_metadata_and_achieved_rate():
    client = FakeClient()
    payment = PaymentClient(client, "http://payment")
    window = asyncio.run(
        run_open_loop_window(
            send_request=payment.pay,
            target_rate_rps=10.0,
            window_duration_seconds=0.5,
            concurrency=8,
        )
    )
    observation = build_observation(
        window=window,
        experiment_phase="degraded",
        fault_latency_ms=500.0,
        fault_error_rate_pct=50.0,
    )
    assert observation.offered_request_rate_rps == 10.0
    assert observation.scheduler_mean_lateness_ms is not None
    assert observation.scheduler_max_lateness_ms is not None
    assert observation.request_count == window.request_count
    achieved = observation.request_count / observation.window_seconds
    assert achieved == pytest.approx(window.achieved_request_rate_rps)
    assert observation.detector_evaluated is False
    assert observation.fault_latency_ms == 500.0


def test_fault_profile_mapping_is_fixed():
    assert FAULT_PROFILES == {
        "latency-only": (500.0, 0.0),
        "error-only": (0.0, 50.0),
        "combined": (500.0, 50.0),
    }
    assert RATES == {"low": 5.0, "medium": 10.0, "high": 16.0}


def test_source_run_naming_is_deterministic(tmp_path: Path):
    path = source_run_path(tmp_path, "medium", "latency-only", 3)
    assert path == tmp_path / "medium" / "latency-only" / "independent-03.jsonl"
    with pytest.raises(ValueError):
        source_run_path(tmp_path, "huge", "latency-only", 1)
    with pytest.raises(ValueError):
        source_run_path(tmp_path, "low", "cpu-only", 1)


def test_refuses_to_overwrite_non_empty_outputs(tmp_path: Path):
    existing = tmp_path / "independent-01.jsonl"
    existing.write_text("{}\n", encoding="utf-8")
    with pytest.raises(FileExistsError):
        ensure_absent_outputs([existing])
    empty = tmp_path / "independent-02.jsonl"
    empty.touch()
    ensure_absent_outputs([empty])


def test_validate_parameters_rejects_invalid_configuration():
    good = dict(
        rates=[5.0],
        window_duration=5.0,
        windows_per_phase=8,
        runs_per_profile=3,
        concurrency=64,
    )
    validate_parameters(**good)
    for bad in (
        {"rates": []},
        {"rates": [0.0]},
        {"window_duration": 0.0},
        {"windows_per_phase": 0},
        {"runs_per_profile": 0},
        {"concurrency": 0},
    ):
        with pytest.raises(ValueError):
            validate_parameters(**{**good, **bad})


def test_preflight_rejects_non_zero_initial_faults():
    client = FakeClient()
    client.fault_config = {"inject_latency_ms": 500.0, "error_rate_pct": 0.0}
    payment = PaymentClient(client, "http://payment")

    async def anomaly_health() -> None:
        return None

    with pytest.raises(CampaignError):
        asyncio.run(preflight(payment=payment, anomaly_health=anomaly_health))


def test_reset_faults_reports_failure_prominently():
    class BrokenClient(FakeClient):
        async def post(self, url: str, json: dict, timeout: float = 5.0):
            if url.endswith("/api/v1/faults/configure"):
                raise RuntimeError("service unreachable")
            return await super().post(url, json, timeout)

    payment = PaymentClient(BrokenClient(), "http://payment")
    with pytest.raises(FaultResetError):
        asyncio.run(reset_faults(payment))


def test_source_run_writes_phases_and_resets_faults(tmp_path: Path):
    client = FakeClient(latency_s=0.001)
    payment = PaymentClient(client, "http://payment")
    output = source_run_path(tmp_path, "low", "combined", 1)
    output.parent.mkdir(parents=True, exist_ok=True)
    result = asyncio.run(
        run_source_run(
            payment=payment,
            output=output,
            target_rate_rps=20.0,
            profile="combined",
            windows_per_phase=2,
            window_duration_seconds=0.2,
            concurrency=16,
        )
    )
    rows, issues, _blank = load_observations_detailed(output)
    observations = [row.observation for row in rows]
    assert not issues
    assert result["windows"] == 6
    assert [o.experiment_phase for o in observations] == [
        "normal",
        "normal",
        "degraded",
        "degraded",
        "recovery",
        "recovery",
    ]
    degraded = [o for o in observations if o.experiment_phase == "degraded"]
    assert all(o.fault_latency_ms == 500.0 for o in degraded)
    assert all(o.fault_error_rate_pct == 50.0 for o in degraded)
    assert all(o.offered_request_rate_rps == 20.0 for o in observations)
    assert client.fault_config == {"inject_latency_ms": 0.0, "error_rate_pct": 0.0}


def test_source_run_resets_faults_when_a_window_fails(tmp_path: Path):
    class FailingClient(FakeClient):
        async def post(self, url: str, json: dict, timeout: float = 5.0):
            if url.endswith("/api/v1/pay") and self.fault_config["inject_latency_ms"]:
                raise KeyboardInterrupt("interrupted mid-campaign")
            return await super().post(url, json, timeout)

    client = FailingClient()
    payment = PaymentClient(client, "http://payment")
    output = tmp_path / "high" / "latency-only" / "independent-01.jsonl"
    output.parent.mkdir(parents=True, exist_ok=True)
    with pytest.raises(BaseException):
        asyncio.run(
            run_source_run(
                payment=payment,
                output=output,
                target_rate_rps=10.0,
                profile="latency-only",
                windows_per_phase=1,
                window_duration_seconds=0.2,
                concurrency=8,
            )
        )
    assert client.fault_config == {"inject_latency_ms": 0.0, "error_rate_pct": 0.0}


def test_campaign_matrix_creates_one_file_per_source_run(tmp_path: Path):
    client = FakeClient()
    results = asyncio.run(
        run_campaign(
            output_dir=tmp_path,
            rate_names=["low", "medium"],
            profiles=["latency-only", "error-only"],
            runs_per_profile=2,
            windows_per_phase=1,
            window_duration_seconds=0.2,
            concurrency=8,
            client_factory=lambda: client,
            progress=lambda message: None,
        )
    )
    assert len(results) == 8
    files = sorted(p.as_posix() for p in tmp_path.glob("*/*/independent-*.jsonl"))
    assert len(files) == 8
    assert client.closed is True
    assert client.fault_config == {"inject_latency_ms": 0.0, "error_rate_pct": 0.0}


def test_jsonl_rows_stay_schema_compatible_with_earlier_phases(tmp_path: Path):
    """New metadata is optional, so legacy rows without it remain loadable."""
    legacy = {
        "timestamp": "2026-01-01T00:00:00Z",
        "service": "payment_service",
        "window_seconds": 2.0,
        "request_count": 10,
        "error_count": 1,
        "error_rate_pct": 10.0,
        "avg_latency_ms": 12.0,
        "avg_success_latency_ms": 11.0,
        "avg_error_latency_ms": 20.0,
        "cpu_usage_pct": 5.0,
        "packet_loss_pct": None,
        "fault_latency_ms": 0.0,
        "fault_error_rate_pct": 0.0,
        "detector_evaluated": False,
        "detector_result": None,
        "detector_skip_reason": "pending",
        "experiment_phase": "normal",
    }
    path = tmp_path / "legacy.jsonl"
    path.write_text(json.dumps(legacy) + "\n", encoding="utf-8")
    rows, issues, _blank = load_observations_detailed(path)
    assert not issues
    assert rows[0].observation.offered_request_rate_rps is None
    assert rows[0].observation.scheduler_mean_lateness_ms is None
    assert rows[0].observation.concurrency_saturation_events is None
    assert rows[0].observation.event_loop_lag_max_ms is None
    assert TelemetryObservation.model_validate(legacy).scheduler_max_lateness_ms is None


# --- Phase 0.19.3 scheduler-tail diagnostics ---------------------------------


def test_scheduler_tail_diagnostics_are_disabled_by_default():
    """Defaults stay null so the diagnostics are strictly opt-in."""
    client = FakeClient()
    payment = PaymentClient(client, "http://payment")
    window = asyncio.run(
        run_open_loop_window(
            send_request=payment.pay,
            target_rate_rps=10.0,
            window_duration_seconds=0.3,
            concurrency=8,
        )
    )
    assert window.wait_overshoot_mean_ms is None
    assert window.wait_overshoot_max_ms is None
    assert window.dispatch_delay_mean_ms is None
    assert window.dispatch_delay_max_ms is None
    assert all(a.wait_overshoot_ms is None for a in window.attempts)
    assert all(a.dispatch_delay_ms is None for a in window.attempts)
    observation = build_observation(
        window=window,
        experiment_phase="normal",
        fault_latency_ms=0.0,
        fault_error_rate_pct=0.0,
    )
    assert observation.scheduler_wait_overshoot_mean_ms is None
    assert observation.scheduler_wait_overshoot_max_ms is None
    assert observation.scheduler_dispatch_delay_mean_ms is None
    assert observation.scheduler_dispatch_delay_max_ms is None


def test_wait_overshoot_is_measured_from_the_planned_deadline():
    """Overshoot is the wait-return time minus the deadline, floored at zero."""
    from scripts.run_rate_preserved_fault_campaign import RequestAttempt

    late = RequestAttempt(
        index=0,
        planned_start=10.0,
        actual_start=10.004,
        completed_at=10.01,
        succeeded=True,
        wait_return=10.003,
    )
    assert late.wait_overshoot_ms == pytest.approx(3.0)
    early = RequestAttempt(
        index=1,
        planned_start=10.0,
        actual_start=10.0,
        completed_at=10.01,
        succeeded=True,
        wait_return=9.9995,
    )
    assert early.wait_overshoot_ms == 0.0


def test_dispatch_delay_is_measured_from_dispatch_to_task_start():
    """Dispatch delay isolates event-loop task scheduling from the timing wait."""
    from scripts.run_rate_preserved_fault_campaign import RequestAttempt

    attempt = RequestAttempt(
        index=0,
        planned_start=10.0,
        actual_start=10.0075,
        completed_at=10.02,
        succeeded=True,
        wait_return=10.0005,
        dispatch_at=10.001,
    )
    assert attempt.dispatch_delay_ms == pytest.approx(6.5)
    assert attempt.wait_overshoot_ms == pytest.approx(0.5)
    # The two diagnostics decompose, but never exceed, total lateness.
    assert attempt.lateness_ms == pytest.approx(7.5)


def test_scheduler_tail_diagnostics_are_recorded_and_persisted_when_enabled():
    client = FakeClient(latency_s=0.01)
    payment = PaymentClient(client, "http://payment")
    window = asyncio.run(
        run_open_loop_window(
            send_request=payment.pay,
            target_rate_rps=20.0,
            window_duration_seconds=0.4,
            concurrency=16,
            diagnose_scheduler_tail=True,
        )
    )
    assert window.request_count == 8
    assert window.wait_overshoot_max_ms is not None
    assert window.dispatch_delay_max_ms is not None
    assert window.wait_overshoot_max_ms >= window.wait_overshoot_mean_ms >= 0.0
    assert window.dispatch_delay_max_ms >= window.dispatch_delay_mean_ms >= 0.0
    observation = build_observation(
        window=window,
        experiment_phase="normal",
        fault_latency_ms=0.0,
        fault_error_rate_pct=0.0,
    )
    assert observation.scheduler_wait_overshoot_max_ms == pytest.approx(
        window.wait_overshoot_max_ms
    )
    assert observation.scheduler_dispatch_delay_max_ms == pytest.approx(
        window.dispatch_delay_max_ms
    )


def test_scheduler_tail_diagnostics_do_not_change_scheduling_behaviour():
    """Enabling the diagnostics must not alter the deadline grid or results."""
    def run(enabled: bool):
        client = FakeClient(latency_s=0.01)
        payment = PaymentClient(client, "http://payment")
        return asyncio.run(
            run_open_loop_window(
                send_request=payment.pay,
                target_rate_rps=20.0,
                window_duration_seconds=0.4,
                concurrency=16,
                diagnose_scheduler_tail=enabled,
            )
        )

    off, on = run(False), run(True)
    assert off.request_count == on.request_count == 8
    assert off.planned_request_starts == on.planned_request_starts
    assert off.error_count == on.error_count == 0
    assert off.concurrency_saturation_events == on.concurrency_saturation_events == 0


def test_tail_diagnostic_fields_stay_backward_compatible(tmp_path: Path):
    """Rows written before Phase 0.19.3 still load with null tail diagnostics."""
    legacy = {
        "timestamp": "2026-01-01T00:00:00Z",
        "service": "payment_service",
        "window_seconds": 5.0,
        "request_count": 80,
        "error_count": 0,
        "error_rate_pct": 0.0,
        "avg_latency_ms": 12.0,
        "avg_success_latency_ms": 12.0,
        "avg_error_latency_ms": None,
        "cpu_usage_pct": None,
        "packet_loss_pct": None,
        "fault_latency_ms": 0.0,
        "fault_error_rate_pct": 0.0,
        "detector_evaluated": False,
        "detector_result": None,
        "detector_skip_reason": "pending",
        "experiment_phase": "normal",
        "offered_request_rate_rps": 16.0,
        "scheduler_mean_lateness_ms": 0.05,
        "scheduler_max_lateness_ms": 0.4,
        "concurrency_saturation_events": 0,
        "event_loop_lag_mean_ms": 0.3,
        "event_loop_lag_max_ms": 4.2,
    }
    path = tmp_path / "pre-0193.jsonl"
    path.write_text(json.dumps(legacy) + "\n", encoding="utf-8")
    rows, issues, _blank = load_observations_detailed(path)
    assert not issues
    observation = rows[0].observation
    assert observation.event_loop_lag_max_ms == 4.2
    assert observation.scheduler_wait_overshoot_mean_ms is None
    assert observation.scheduler_wait_overshoot_max_ms is None
    assert observation.scheduler_dispatch_delay_mean_ms is None
    assert observation.scheduler_dispatch_delay_max_ms is None


def test_campaign_preflight_failure_does_not_call_reset_faults(tmp_path: Path):
    """Preflight failure must not mutate existing fault configuration."""
    client = FakeClient()
    client.fault_config = {"inject_latency_ms": 500.0, "error_rate_pct": 0.0}
    reset_called = False
    original_reset = reset_faults

    async def tracking_reset(payment):
        nonlocal reset_called
        reset_called = True
        return await original_reset(payment)

    async def anomaly_health() -> None:
        return None

    import scripts.run_rate_preserved_fault_campaign as campaign_module
    campaign_module.reset_faults = tracking_reset
    try:
        with pytest.raises(CampaignError):
            asyncio.run(
                run_campaign(
                    output_dir=tmp_path,
                    rate_names=["low"],
                    profiles=["latency-only"],
                    runs_per_profile=1,
                    windows_per_phase=1,
                    window_duration_seconds=0.1,
                    concurrency=4,
                    payment_url="http://payment",
                    anomaly_url="http://anomaly",
                    client_factory=lambda: client,
                    progress=lambda msg: None,
                )
            )
        assert not reset_called, "reset_faults must not be called after preflight failure"
        assert client.fault_config == {"inject_latency_ms": 500.0, "error_rate_pct": 0.0}
    finally:
        campaign_module.reset_faults = original_reset


def test_campaign_after_successful_preflight_still_resets_on_failure(tmp_path: Path):
    """After successful preflight and degraded fault activation, a campaign failure still resets faults to zero."""
    from scripts.run_rate_preserved_fault_campaign import RequestAttempt
    client = FakeClient(latency_s=0.001)
    reset_called = False
    original_reset = reset_faults
    original_run_window = run_open_loop_window

    # Track which phase we're in by counting window calls
    window_call_count = 0

    async def failing_degraded_window(*args, **kwargs):
        """Raise during the degraded window (2nd window: normal=1st, degraded=2nd)."""
        nonlocal window_call_count
        window_call_count += 1
        if window_call_count == 2:
            raise RuntimeError("Simulated failure during degraded window execution")
        # For other windows, use a simple mock that returns valid results
        # Create minimal attempts for the properties to work
        attempts = [
            RequestAttempt(
                index=i,
                planned_start=float(i) * 0.1,
                actual_start=float(i) * 0.1,
                completed_at=float(i) * 0.1 + 0.01,
                succeeded=True,
            )
            for i in range(10)
        ]
        return WindowResult(
            offered_request_rate_rps=kwargs.get("target_rate_rps", 10.0),
            planned_request_starts=10,
            attempts=attempts,
            window_seconds=1.0,
            concurrency_saturation_events=0,
        )

    async def tracking_reset(payment):
        nonlocal reset_called
        reset_called = True
        return await original_reset(payment)

    import scripts.run_rate_preserved_fault_campaign as campaign_module
    campaign_module.reset_faults = tracking_reset
    campaign_module.run_open_loop_window = failing_degraded_window
    try:
        with pytest.raises(RuntimeError, match="Simulated failure during degraded window"):
            asyncio.run(
                run_campaign(
                    output_dir=tmp_path,
                    rate_names=["low"],
                    profiles=["latency-only"],
                    runs_per_profile=1,
                    windows_per_phase=1,
                    window_duration_seconds=1.0,
                    concurrency=4,
                    payment_url="http://payment",
                    anomaly_url="http://anomaly",
                    client_factory=lambda: client,
                    progress=lambda msg: None,
                )
            )
        # Verify that:
        # 1. Reset was attempted after failure
        assert reset_called, "reset_faults must be called after campaign failure"
        # 2. Fault configuration is exactly 0 ms / 0%
        assert client.fault_config == {"inject_latency_ms": 0.0, "error_rate_pct": 0.0}
        # 3. The failure occurred after degraded faults were activated
        # (window_call_count == 2 means normal window succeeded, degraded window raised)
        assert window_call_count == 2, "Failure must occur during degraded window"
        # 4. Degraded faults were successfully configured before the failure
        # For "latency-only" profile, degraded config is (500.0, 0.0)
        degraded_config = {"inject_latency_ms": 500.0, "error_rate_pct": 0.0}
        assert degraded_config in client.configure_calls, "Degraded faults must be configured"
        # 5. Reset was called with zero faults
        reset_config = {"inject_latency_ms": 0.0, "error_rate_pct": 0.0}
        assert reset_config in client.configure_calls, "Reset must configure zero faults"
    finally:
        campaign_module.reset_faults = original_reset
        campaign_module.run_open_loop_window = original_run_window
