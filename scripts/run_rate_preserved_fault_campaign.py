"""Phase 0.19: open-loop, rate-preserved payment fault telemetry campaign.

Phase 0.15 used a closed-loop generator (send -> await response -> sleep), so an
injected latency fault reduced the offered workload itself. This campaign
schedules request *start* times from a monotonic clock, independently of
response completion, so the offered rate stays fixed across normal, degraded,
and recovery phases. Achieved completion rate (request_count / window_seconds)
keeps its existing telemetry semantics and is reported separately.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import gc
from dataclasses import dataclass, field
from datetime import datetime, timezone
import math
from pathlib import Path
import sys
import time
from typing import Any, Awaitable, Callable, Iterable, Literal, Sequence

try:
    from payment_telemetry import (
        TelemetryObservation,
        append_observation,
        load_observations_detailed,
    )
except ModuleNotFoundError:  # Importable as scripts.run_rate_preserved_fault_campaign.
    from scripts.payment_telemetry import (
        TelemetryObservation,
        append_observation,
        load_observations_detailed,
    )

# Deterministic Phase 0.19 experiment configuration. Do not auto-tune these.
WINDOW_DURATION_SECONDS = 5.0
WINDOWS_PER_PHASE = 8
RUNS_PER_PROFILE = 3
DEFAULT_CONCURRENCY = 64
DEGRADED_LATENCY_MS = 500.0
DEGRADED_ERROR_RATE_PCT = 50.0
REQUEST_TIMEOUT_SECONDS = 10.0
# Phase 0.19.1: width of the cooperative fine-wait phase before each arrival
# deadline. Coarse sleeping stops this far out; the remainder is yielded away.
FINE_WAIT_SECONDS = 0.02
# Phase 0.19.2 diagnostic probe cadence (opt-in only).
LOOP_LAG_PROBE_SECONDS = 0.005

RATES: dict[str, float] = {"low": 5.0, "medium": 10.0, "high": 16.0}
FAULT_PROFILES: dict[str, tuple[float, float]] = {
    "latency-only": (DEGRADED_LATENCY_MS, 0.0),
    "error-only": (0.0, DEGRADED_ERROR_RATE_PCT),
    "combined": (DEGRADED_LATENCY_MS, DEGRADED_ERROR_RATE_PCT),
}
PHASES: tuple[Literal["normal", "degraded", "recovery"], ...] = (
    "normal",
    "degraded",
    "recovery",
)
# Scheduler-quality gate: lateness must stay under 10% of the inter-arrival period.
SCHEDULER_LATENESS_GATE_FRACTION = 0.10

DETECTOR_SKIP_REASON = (
    "Detector evaluation intentionally skipped for the Phase 0.19 "
    "rate-preserved fault experiment"
)


class CampaignError(RuntimeError):
    """Raised when the campaign cannot produce trustworthy evidence."""


class FaultResetError(RuntimeError):
    """Raised when payment faults could not be returned to a zero state."""


@dataclass(frozen=True)
class RequestAttempt:
    index: int
    planned_start: float
    actual_start: float
    completed_at: float
    succeeded: bool
    # Phase 0.19.3 scheduler-tail diagnostics (None when not instrumented).
    wait_return: float | None = None
    dispatch_at: float | None = None

    @property
    def wait_overshoot_ms(self) -> float | None:
        """How late ``wait_until_deadline`` itself returned past the deadline."""
        if self.wait_return is None:
            return None
        return max(0.0, (self.wait_return - self.planned_start) * 1000.0)

    @property
    def dispatch_delay_ms(self) -> float | None:
        """Delay between dispatching the task and the task actually starting."""
        if self.dispatch_at is None:
            return None
        return max(0.0, (self.actual_start - self.dispatch_at) * 1000.0)

    @property
    def lateness_ms(self) -> float:
        return max(0.0, (self.actual_start - self.planned_start) * 1000.0)

    @property
    def latency_ms(self) -> float:
        return max(0.0, (self.completed_at - self.actual_start) * 1000.0)


@dataclass
class WindowResult:
    offered_request_rate_rps: float
    planned_request_starts: int
    attempts: list[RequestAttempt] = field(default_factory=list)
    window_seconds: float = 0.0
    concurrency_saturation_events: int = 0
    event_loop_lag_mean_ms: float | None = None
    event_loop_lag_max_ms: float | None = None

    @property
    def request_count(self) -> int:
        return len(self.attempts)

    @property
    def error_count(self) -> int:
        return sum(1 for attempt in self.attempts if not attempt.succeeded)

    @property
    def mean_lateness_ms(self) -> float:
        if not self.attempts:
            return 0.0
        return sum(a.lateness_ms for a in self.attempts) / len(self.attempts)

    @property
    def max_lateness_ms(self) -> float:
        if not self.attempts:
            return 0.0
        return max(a.lateness_ms for a in self.attempts)

    def _diagnostic_stats(self, name: str) -> tuple[float | None, float | None]:
        values = [
            value
            for value in (getattr(a, name) for a in self.attempts)
            if value is not None
        ]
        if not values:
            return None, None
        return sum(values) / len(values), max(values)

    @property
    def wait_overshoot_mean_ms(self) -> float | None:
        return self._diagnostic_stats("wait_overshoot_ms")[0]

    @property
    def wait_overshoot_max_ms(self) -> float | None:
        return self._diagnostic_stats("wait_overshoot_ms")[1]

    @property
    def dispatch_delay_mean_ms(self) -> float | None:
        return self._diagnostic_stats("dispatch_delay_ms")[0]

    @property
    def dispatch_delay_max_ms(self) -> float | None:
        return self._diagnostic_stats("dispatch_delay_ms")[1]

    @property
    def achieved_request_rate_rps(self) -> float | None:
        if self.window_seconds <= 0:
            return None
        return self.request_count / self.window_seconds


def validate_parameters(
    *,
    rates: Sequence[float],
    window_duration: float,
    windows_per_phase: int,
    runs_per_profile: int,
    concurrency: int,
) -> None:
    """Reject experiment parameters that cannot produce valid evidence."""
    if not rates:
        raise ValueError("at least one target rate is required")
    for rate in rates:
        if not math.isfinite(rate) or rate <= 0:
            raise ValueError("target rates must be finite and positive")
    if not math.isfinite(window_duration) or window_duration <= 0:
        raise ValueError("window duration must be finite and positive")
    if type(windows_per_phase) is not int or windows_per_phase < 1:
        raise ValueError("windows per phase must be a positive integer")
    if type(runs_per_profile) is not int or runs_per_profile < 1:
        raise ValueError("runs per profile must be a positive integer")
    if type(concurrency) is not int or concurrency < 1:
        raise ValueError("concurrency must be a positive integer")


def planned_start_offsets(
    target_rate_rps: float, window_duration_seconds: float
) -> tuple[float, ...]:
    """Deterministic open-loop arrival offsets: start_i = i / target_rate."""
    if not math.isfinite(target_rate_rps) or target_rate_rps <= 0:
        raise ValueError("target rate must be finite and positive")
    if not math.isfinite(window_duration_seconds) or window_duration_seconds <= 0:
        raise ValueError("window duration must be finite and positive")
    count = int(round(target_rate_rps * window_duration_seconds))
    if count < 1:
        raise ValueError("target rate and window duration yield no request starts")
    return tuple(index / target_rate_rps for index in range(count))


def scheduler_gate_ms(target_rate_rps: float) -> float:
    """10% of the inter-arrival period, in milliseconds."""
    return (1000.0 / target_rate_rps) * SCHEDULER_LATENESS_GATE_FRACTION


def source_run_path(output_dir: Path, rate_name: str, profile: str, run: int) -> Path:
    """Deterministic source/run layout: <rate>/<profile>/independent-NN.jsonl."""
    if rate_name not in RATES:
        raise ValueError(f"unknown workload rate name: {rate_name}")
    if profile not in FAULT_PROFILES:
        raise ValueError(f"unknown fault profile: {profile}")
    if run < 1:
        raise ValueError("run index must be at least 1")
    return Path(output_dir) / rate_name / profile / f"independent-{run:02d}.jsonl"


def ensure_absent_outputs(paths: Iterable[Path]) -> None:
    for path in paths:
        if path.exists() and path.stat().st_size > 0:
            raise FileExistsError(f"Refusing to overwrite non-empty run file: {path}")


@contextlib.contextmanager
def quiesced_gc(enabled: bool = True):
    """Collect before a window and suspend automatic GC during it.

    Phase 0.19.2 diagnostics observed every event-loop stall above 3 ms
    coinciding with a generational GC pause (worst 12.6 ms), which makes GC a
    candidate mechanism associated with the rare scheduler max-lateness spikes
    rather than a proven cause. Collecting immediately before the window and
    suspending automatic collection during it moves that pause outside the
    measured observation instead of hiding it. The previous GC state is always
    restored, and the 5 s window bounds any garbage accumulation.
    """
    if not enabled:
        yield
        return
    was_enabled = gc.isenabled()
    gc.collect()
    gc.disable()
    try:
        yield
    finally:
        # Restore the caller's state exactly; never force GC back on.
        if was_enabled:
            gc.enable()
        else:
            gc.disable()


async def _probe_event_loop_lag(
    stop: asyncio.Event, *, period_seconds: float = LOOP_LAG_PROBE_SECONDS
) -> list[float]:
    """Opt-in diagnostic: how late the loop runs a periodic timer callback.

    This is correlational evidence about event-loop responsiveness only; it
    never proves causality for a given scheduler spike.
    """
    loop = asyncio.get_running_loop()
    lags: list[float] = []
    next_wake = loop.time() + period_seconds
    while not stop.is_set():
        await asyncio.sleep(max(0.0, next_wake - loop.time()))
        lags.append(max(0.0, (loop.time() - next_wake) * 1000.0))
        next_wake += period_seconds
    return lags


async def wait_until_deadline(
    deadline: float,
    *,
    clock: Callable[[], float] = time.perf_counter,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    fine_wait_seconds: float = FINE_WAIT_SECONDS,
) -> None:
    """Wait to a monotonic deadline: coarse sleep far out, cooperative yields near.

    One coarse ``asyncio.sleep`` to the deadline inherits OS timer granularity and
    event-loop wakeup overshoot, which is what broke the Phase 0.19 lateness gate.
    Sleeping only to ``deadline - fine_wait_seconds`` and then yielding control
    (``sleep(0)``) until the deadline keeps the wait cooperative — in-flight HTTP
    responses still progress — without a blocking busy-spin, and never waits on a
    response. The deadline itself is unchanged.
    """
    if fine_wait_seconds < 0:
        raise ValueError("fine wait window cannot be negative")
    coarse_target = deadline - fine_wait_seconds
    while True:
        remaining = coarse_target - clock()
        if remaining <= 0:
            break
        await sleep(remaining)
    while clock() < deadline:
        await sleep(0)  # Cooperative yield: no blocking spin, no CPU monopoly.


async def run_open_loop_window(
    *,
    send_request: Callable[[int], Awaitable[bool]],
    target_rate_rps: float,
    window_duration_seconds: float,
    concurrency: int,
    clock: Callable[[], float] = time.perf_counter,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    fine_wait_seconds: float = FINE_WAIT_SECONDS,
    diagnose_loop_lag: bool = False,
    diagnose_scheduler_tail: bool = False,
) -> WindowResult:
    """Schedule request starts on a fixed deadline grid, independent of responses."""
    offsets = planned_start_offsets(target_rate_rps, window_duration_seconds)
    if concurrency < 1:
        raise ValueError("concurrency must be at least 1")

    semaphore = asyncio.Semaphore(concurrency)
    result = WindowResult(
        offered_request_rate_rps=target_rate_rps,
        planned_request_starts=len(offsets),
    )
    attempts: list[RequestAttempt] = []
    probe_stop: asyncio.Event | None = None
    probe_task: asyncio.Future[list[float]] | None = None
    if diagnose_loop_lag:
        probe_stop = asyncio.Event()
        probe_task = asyncio.ensure_future(_probe_event_loop_lag(probe_stop))
    window_start = clock()

    async def attempt(
        index: int,
        planned_start: float,
        wait_return: float | None = None,
        dispatch_at: float | None = None,
    ) -> None:
        async with semaphore:
            actual_start = clock()
            try:
                succeeded = await send_request(index)
            except Exception:  # Transport failures count as errors, never as gaps.
                succeeded = False
            completed_at = clock()
            attempts.append(
                RequestAttempt(
                    index=index,
                    planned_start=planned_start,
                    actual_start=actual_start,
                    completed_at=completed_at,
                    succeeded=bool(succeeded),
                    wait_return=wait_return,
                    dispatch_at=dispatch_at,
                )
            )

    tasks: list[asyncio.Task[None]] = []
    in_flight = 0
    saturation = 0

    def track(task: asyncio.Task[None]) -> None:
        nonlocal in_flight
        in_flight -= 1

    for index, offset in enumerate(offsets):
        deadline = window_start + offset
        await wait_until_deadline(
            deadline,
            clock=clock,
            sleep=sleep,
            fine_wait_seconds=fine_wait_seconds,
        )
        wait_return = clock() if diagnose_scheduler_tail else None
        if in_flight >= concurrency:
            saturation += 1
        in_flight += 1
        dispatch_at = clock() if diagnose_scheduler_tail else None
        task = asyncio.ensure_future(
            attempt(index, deadline, wait_return, dispatch_at)
        )
        task.add_done_callback(track)
        tasks.append(task)

    if tasks:
        await asyncio.gather(*tasks)
    result.window_seconds = max(0.0, clock() - window_start)
    result.attempts = sorted(attempts, key=lambda item: item.index)
    result.concurrency_saturation_events = saturation
    if probe_task is not None and probe_stop is not None:
        probe_stop.set()
        try:
            lags = await probe_task
        except asyncio.CancelledError:  # Diagnostics must never fail a window.
            lags = []
        if lags:
            result.event_loop_lag_mean_ms = sum(lags) / len(lags)
            result.event_loop_lag_max_ms = max(lags)
    return result


def build_observation(
    *,
    window: WindowResult,
    experiment_phase: Literal["normal", "degraded", "recovery"],
    fault_latency_ms: float | None,
    fault_error_rate_pct: float | None,
    cpu_usage_pct: float | None = None,
    timestamp: datetime | None = None,
) -> TelemetryObservation:
    """Map one open-loop window onto the existing telemetry schema."""
    if window.request_count < 1:
        raise CampaignError("window produced no completed request attempts")
    latencies = [attempt.latency_ms for attempt in window.attempts]
    successes = [a.latency_ms for a in window.attempts if a.succeeded]
    failures = [a.latency_ms for a in window.attempts if not a.succeeded]
    return TelemetryObservation(
        timestamp=timestamp or datetime.now(timezone.utc),
        service="payment_service",
        window_seconds=window.window_seconds,
        request_count=window.request_count,
        error_count=window.error_count,
        error_rate_pct=(window.error_count / window.request_count) * 100.0,
        avg_latency_ms=sum(latencies) / len(latencies),
        avg_success_latency_ms=(sum(successes) / len(successes)) if successes else None,
        avg_error_latency_ms=(sum(failures) / len(failures)) if failures else None,
        cpu_usage_pct=cpu_usage_pct,
        packet_loss_pct=None,
        fault_latency_ms=fault_latency_ms,
        fault_error_rate_pct=fault_error_rate_pct,
        detector_evaluated=False,
        detector_result=None,
        detector_skip_reason=DETECTOR_SKIP_REASON,
        experiment_phase=experiment_phase,
        offered_request_rate_rps=window.offered_request_rate_rps,
        scheduler_mean_lateness_ms=window.mean_lateness_ms,
        scheduler_max_lateness_ms=window.max_lateness_ms,
        concurrency_saturation_events=window.concurrency_saturation_events,
        event_loop_lag_mean_ms=window.event_loop_lag_mean_ms,
        event_loop_lag_max_ms=window.event_loop_lag_max_ms,
        scheduler_wait_overshoot_mean_ms=window.wait_overshoot_mean_ms,
        scheduler_wait_overshoot_max_ms=window.wait_overshoot_max_ms,
        scheduler_dispatch_delay_mean_ms=window.dispatch_delay_mean_ms,
        scheduler_dispatch_delay_max_ms=window.dispatch_delay_max_ms,
    )


class PaymentClient:
    """Thin async payment-service client used by the scheduler."""

    def __init__(self, client: Any, payment_url: str) -> None:
        self._client = client
        self._url = payment_url.rstrip("/")

    async def healthz(self) -> None:
        response = await self._client.get(f"{self._url}/healthz", timeout=5.0)
        response.raise_for_status()

    async def read_fault_config(self) -> tuple[float, float]:
        response = await self._client.get(
            f"{self._url}/api/v1/faults/config", timeout=5.0
        )
        response.raise_for_status()
        config = response.json()
        return float(config["inject_latency_ms"]), float(config["error_rate_pct"])

    async def configure_faults(self, latency_ms: float, error_rate_pct: float) -> None:
        response = await self._client.post(
            f"{self._url}/api/v1/faults/configure",
            json={
                "inject_latency_ms": float(latency_ms),
                "error_rate_pct": float(error_rate_pct),
            },
            timeout=5.0,
        )
        response.raise_for_status()

    async def pay(self, index: int) -> bool:
        response = await self._client.post(
            f"{self._url}/api/v1/pay",
            json={"account_id": f"ares-phase-0-19-{index}", "amount_usd": 49.99},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        return 200 <= response.status_code < 300


async def preflight(
    *, payment: PaymentClient, anomaly_health: Callable[[], Awaitable[None]]
) -> None:
    """Verify services and require a zero-fault payment state before collecting."""
    await payment.healthz()
    await anomaly_health()
    latency_ms, error_rate_pct = await payment.read_fault_config()
    if latency_ms != 0.0 or error_rate_pct != 0.0:
        raise CampaignError(
            "payment service must start at 0 ms / 0% faults, found "
            f"{latency_ms} ms / {error_rate_pct}%"
        )


async def run_source_run(
    *,
    payment: PaymentClient,
    output: Path,
    target_rate_rps: float,
    profile: str,
    windows_per_phase: int,
    window_duration_seconds: float,
    concurrency: int,
    fine_wait_seconds: float = FINE_WAIT_SECONDS,
    diagnose_loop_lag: bool = False,
    diagnose_scheduler_tail: bool = False,
    quiesce_gc: bool = True,
    progress: Callable[[str], None] = lambda message: None,
) -> dict[str, Any]:
    """Collect one source/run: normal, degraded, and recovery at one offered rate."""
    if profile not in FAULT_PROFILES:
        raise ValueError(f"unknown fault profile: {profile}")
    ensure_absent_outputs([output])
    fault_latency_ms, fault_error_rate_pct = FAULT_PROFILES[profile]
    phase_faults = {
        "normal": (0.0, 0.0),
        "degraded": (fault_latency_ms, fault_error_rate_pct),
        "recovery": (0.0, 0.0),
    }
    gate_ms = scheduler_gate_ms(target_rate_rps)
    windows: list[dict[str, Any]] = []
    try:
        for phase in PHASES:
            latency_ms, error_rate_pct = phase_faults[phase]
            await payment.configure_faults(latency_ms, error_rate_pct)
            configured = await payment.read_fault_config()
            if configured != (latency_ms, error_rate_pct):
                raise CampaignError(
                    f"fault configuration mismatch for {phase}: {configured}"
                )
            for index in range(windows_per_phase):
                with quiesced_gc(quiesce_gc):
                    window = await run_open_loop_window(
                        send_request=payment.pay,
                        target_rate_rps=target_rate_rps,
                        window_duration_seconds=window_duration_seconds,
                        concurrency=concurrency,
                        fine_wait_seconds=fine_wait_seconds,
                        diagnose_loop_lag=diagnose_loop_lag,
                        diagnose_scheduler_tail=diagnose_scheduler_tail,
                    )
                observation = build_observation(
                    window=window,
                    experiment_phase=phase,
                    fault_latency_ms=latency_ms,
                    fault_error_rate_pct=error_rate_pct,
                )
                append_observation(output, observation)
                windows.append(
                    {
                        "phase": phase,
                        "offered_request_rate_rps": target_rate_rps,
                        "planned_request_starts": window.planned_request_starts,
                        "request_count": window.request_count,
                        "achieved_request_rate_rps": window.achieved_request_rate_rps,
                        "mean_lateness_ms": window.mean_lateness_ms,
                        "max_lateness_ms": window.max_lateness_ms,
                        "scheduler_gate_ms": gate_ms,
                        "scheduler_gate_passed": window.max_lateness_ms <= gate_ms,
                        "concurrency_saturation_events": (
                            window.concurrency_saturation_events
                        ),
                    }
                )
                progress(
                    f"{output.as_posix()} {phase} {index + 1}/{windows_per_phase}: "
                    f"offered={target_rate_rps:.1f} rps "
                    f"achieved={window.achieved_request_rate_rps:.2f} rps "
                    f"errors={window.error_count} "
                    f"max_lateness_ms={window.max_lateness_ms:.2f}"
                )
    finally:
        await reset_faults(payment)

    rows, issues, _blank = load_observations_detailed(output)
    if issues or len(rows) != windows_per_phase * len(PHASES):
        raise CampaignError(f"source/run failed JSONL validation: {output}")
    return {
        "source": output.as_posix(),
        "windows": len(rows),
        "profile": profile,
        "offered_request_rate_rps": target_rate_rps,
        "scheduler_gate_ms": gate_ms,
        "scheduler_gate_passed": all(item["scheduler_gate_passed"] for item in windows),
        "concurrency_saturation_events": sum(
            item["concurrency_saturation_events"] for item in windows
        ),
        "window_details": windows,
    }


async def reset_faults(payment: PaymentClient) -> None:
    """Always return the payment service to 0 ms / 0% and verify it."""
    try:
        await payment.configure_faults(0.0, 0.0)
        latency_ms, error_rate_pct = await payment.read_fault_config()
    except Exception as exc:  # noqa: BLE001 - must be reported prominently.
        raise FaultResetError(
            f"CRITICAL: failed to reset payment faults to 0 ms / 0%: {exc}"
        ) from exc
    if (latency_ms, error_rate_pct) != (0.0, 0.0):
        raise FaultResetError(
            "CRITICAL: payment service left faulted at "
            f"{latency_ms} ms / {error_rate_pct}%"
        )


async def run_campaign(
    *,
    output_dir: Path,
    rate_names: Sequence[str],
    profiles: Sequence[str],
    runs_per_profile: int = RUNS_PER_PROFILE,
    windows_per_phase: int = WINDOWS_PER_PHASE,
    window_duration_seconds: float = WINDOW_DURATION_SECONDS,
    concurrency: int = DEFAULT_CONCURRENCY,
    fine_wait_seconds: float = FINE_WAIT_SECONDS,
    diagnose_loop_lag: bool = False,
    diagnose_scheduler_tail: bool = False,
    quiesce_gc: bool = True,
    payment_url: str = "http://127.0.0.1:8002",
    anomaly_url: str = "http://127.0.0.1:8001",
    client_factory: Callable[[], Any] | None = None,
    progress: Callable[[str], None] = print,
) -> list[dict[str, Any]]:
    """Run the Phase 0.19 matrix: rates x fault profiles x independent runs."""
    rates = [RATES[name] for name in rate_names]
    validate_parameters(
        rates=rates,
        window_duration=window_duration_seconds,
        windows_per_phase=windows_per_phase,
        runs_per_profile=runs_per_profile,
        concurrency=concurrency,
    )
    for profile in profiles:
        if profile not in FAULT_PROFILES:
            raise ValueError(f"unknown fault profile: {profile}")

    planned = [
        (name, profile, run)
        for name in rate_names
        for profile in profiles
        for run in range(1, runs_per_profile + 1)
    ]
    outputs = [source_run_path(output_dir, *item) for item in planned]
    ensure_absent_outputs(outputs)

    if client_factory is None:
        import httpx

        def client_factory() -> Any:
            limits = httpx.Limits(
                max_connections=max(concurrency * 2, 128),
                max_keepalive_connections=max(concurrency, 64),
            )
            return httpx.AsyncClient(limits=limits)

    client = client_factory()
    payment = PaymentClient(client, payment_url)

    async def anomaly_health() -> None:
        response = await client.get(f"{anomaly_url.rstrip('/')}/healthz", timeout=5.0)
        response.raise_for_status()

    results: list[dict[str, Any]] = []
    preflight_succeeded = False
    try:
        await preflight(payment=payment, anomaly_health=anomaly_health)
        preflight_succeeded = True
        for (rate_name, profile, run), output in zip(planned, outputs):
            output.parent.mkdir(parents=True, exist_ok=True)
            results.append(
                await run_source_run(
                    payment=payment,
                    output=output,
                    target_rate_rps=RATES[rate_name],
                    profile=profile,
                    windows_per_phase=windows_per_phase,
                    window_duration_seconds=window_duration_seconds,
                    concurrency=concurrency,
                    fine_wait_seconds=fine_wait_seconds,
                    diagnose_loop_lag=diagnose_loop_lag,
                    diagnose_scheduler_tail=diagnose_scheduler_tail,
                    quiesce_gc=quiesce_gc,
                    progress=progress,
                )
            )
    finally:
        try:
            if preflight_succeeded:
                await reset_faults(payment)
        finally:
            aclose = getattr(client, "aclose", None)
            if aclose is not None:
                await aclose()
    return results


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=Path("data/telemetry/phase-0.19"))
    parser.add_argument("--payment-url", default="http://127.0.0.1:8002")
    parser.add_argument("--anomaly-url", default="http://127.0.0.1:8001")
    parser.add_argument("--runs-per-profile", type=int, default=RUNS_PER_PROFILE)
    parser.add_argument("--windows-per-phase", type=int, default=WINDOWS_PER_PHASE)
    parser.add_argument(
        "--window-duration", type=float, default=WINDOW_DURATION_SECONDS
    )
    parser.add_argument("--concurrency", type=int, default=DEFAULT_CONCURRENCY)
    parser.add_argument(
        "--fine-wait-ms", type=float, default=FINE_WAIT_SECONDS * 1000.0
    )
    parser.add_argument(
        "--diagnose-loop-lag",
        action="store_true",
        help="record optional event-loop lag diagnostics per window",
    )
    parser.add_argument(
        "--diagnose-scheduler-tail",
        action="store_true",
        help=(
            "record optional scheduler wait-overshoot and task dispatch-delay "
            "diagnostics per window"
        ),
    )
    parser.add_argument(
        "--no-gc-quiesce",
        action="store_true",
        help="keep automatic GC running during measured windows",
    )
    parser.add_argument("--rates", nargs="+", default=list(RATES), choices=list(RATES))
    parser.add_argument(
        "--profiles", nargs="+", default=list(FAULT_PROFILES), choices=list(FAULT_PROFILES)
    )
    args = parser.parse_args(argv)

    try:
        results = asyncio.run(
            run_campaign(
                output_dir=args.output_dir,
                rate_names=args.rates,
                profiles=args.profiles,
                runs_per_profile=args.runs_per_profile,
                windows_per_phase=args.windows_per_phase,
                window_duration_seconds=args.window_duration,
                concurrency=args.concurrency,
                fine_wait_seconds=args.fine_wait_ms / 1000.0,
                diagnose_loop_lag=args.diagnose_loop_lag,
                diagnose_scheduler_tail=args.diagnose_scheduler_tail,
                quiesce_gc=not args.no_gc_quiesce,
                payment_url=args.payment_url,
                anomaly_url=args.anomaly_url,
            )
        )
    except FaultResetError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - CLI boundary reports one failure.
        print(f"Phase 0.19 campaign failed: {exc}", file=sys.stderr)
        return 1

    for result in results:
        print(
            f"{result['source']}: windows={result['windows']} "
            f"offered={result['offered_request_rate_rps']} "
            f"scheduler_gate_passed={result['scheduler_gate_passed']} "
            f"concurrency_saturation={result['concurrency_saturation_events']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
