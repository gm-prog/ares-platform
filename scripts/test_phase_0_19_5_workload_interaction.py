"""Phase 0.19.5 — workload-interaction attribution diagnostic.

Phase 0.19.3 localized the rare 16 RPS scheduler tail to the deadline-wait
return stage under the real payment workload. Phase 0.19.4 showed the existing
``wait_until_deadline`` is clean under isolated synthetic load. This harness
holds the scheduler constant and varies only the *workload*, to attribute the
tail among:

    pure coroutine scheduling
      -> task/semaphore lifecycle
        -> long-lived async work
          -> error/exception path
            -> real HTTP/payment interaction

Seven conditions, identical scheduler, identical deadline grid:

    S-N  no HTTP, no semaphore, trivial async task
    S-S  no HTTP, semaphore(64), trivial async task
    S-L  no HTTP, semaphore(64), 500 ms asyncio.sleep
    S-E  no HTTP, semaphore(64), deterministic 50% raising task
    H-N  real payment HTTP, semaphore(64), no faults
    H-L  real payment HTTP, semaphore(64), 500 ms injected latency
    H-E  real payment HTTP, semaphore(64), 50% injected errors

This file contains diagnostic code and its tests only. It does not modify the
production scheduler, the gate, the detector, or payment-service semantics.

Run the experiment (requires the payment service for the H-* conditions):

    python -m scripts.test_phase_0_19_5_workload_interaction --output-dir ...

Run the tests (no live service required):

    python -m pytest scripts/test_phase_0_19_5_workload_interaction.py -q
"""

from __future__ import annotations

import argparse
import asyncio
import json
import platform
import statistics
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Sequence

import pytest

from scripts.run_rate_preserved_fault_campaign import (
    DEFAULT_CONCURRENCY,
    CampaignError,
    FaultResetError,
    PaymentClient,
    _probe_event_loop_lag,
    FINE_WAIT_SECONDS,
    planned_start_offsets,
    quiesced_gc,
    scheduler_gate_ms,
    wait_until_deadline,
)

TARGET_RATE_RPS = 16.0
WINDOW_SECONDS = 5.0
CONCURRENCY = DEFAULT_CONCURRENCY  # 64
RUNS = 3
WINDOWS_PER_RUN = 4
GATE_MS = scheduler_gate_ms(TARGET_RATE_RPS)  # 6.25 ms, unchanged
PLANNED_STARTS = len(planned_start_offsets(TARGET_RATE_RPS, WINDOW_SECONDS))  # 80
SYNTHETIC_LATENCY_SECONDS = 0.5

# condition -> (uses_http, uses_semaphore, description, fault_latency_ms, fault_error_pct)
CONDITIONS: dict[str, tuple[bool, bool, str, float, float]] = {
    "S-N": (False, False, "trivial async", 0.0, 0.0),
    "S-S": (False, True, "trivial async", 0.0, 0.0),
    "S-L": (False, True, "500 ms async sleep", 0.0, 0.0),
    "S-E": (False, True, "deterministic 50% error", 0.0, 0.0),
    "H-N": (True, True, "normal payment HTTP", 0.0, 0.0),
    "H-L": (True, True, "500 ms payment latency", 500.0, 0.0),
    "H-E": (True, True, "50% payment errors", 0.0, 50.0),
}

STATUS_SUCCESS = "success"
STATUS_APPLICATION_ERROR = "application_error"
STATUS_TRANSPORT_ERROR = "transport_error"
STATUS_TIMEOUT = "timeout"
STATUS_OTHER_EXCEPTION = "other_exception"


class HarnessError(RuntimeError):
    """Fail-closed error: the experiment must stop rather than improvise."""


class SyntheticApplicationError(RuntimeError):
    """Deterministic synthetic failure, shaped like an application error."""


# --- per-attempt record ------------------------------------------------------


@dataclass(frozen=True)
class AttemptRecord:
    condition: str
    run: int
    window: int
    request_index: int
    planned_start: float
    wait_return: float
    task_created_at: float
    semaphore_wait_start: float | None
    semaphore_acquired_at: float | None
    actual_start: float
    request_start: float
    response_or_error_time: float
    completed_at: float
    status: str

    @staticmethod
    def _ms(later: float, earlier: float) -> float:
        return max(0.0, (later - earlier) * 1000.0)

    @property
    def scheduler_lateness_ms(self) -> float:
        return self._ms(self.actual_start, self.planned_start)

    @property
    def wait_overshoot_ms(self) -> float:
        return self._ms(self.wait_return, self.planned_start)

    @property
    def task_start_delay_ms(self) -> float:
        """Wait return -> task body entered (event-loop dispatch)."""
        return self._ms(self.actual_start, self.task_created_at)

    @property
    def semaphore_wait_ms(self) -> float:
        if self.semaphore_wait_start is None or self.semaphore_acquired_at is None:
            return 0.0
        return self._ms(self.semaphore_acquired_at, self.semaphore_wait_start)

    @property
    def request_duration_ms(self) -> float:
        return self._ms(self.response_or_error_time, self.request_start)

    @property
    def completion_delay_ms(self) -> float:
        return self._ms(self.completed_at, self.response_or_error_time)

    @property
    def succeeded(self) -> bool:
        return self.status == STATUS_SUCCESS

    def decomposition(self) -> dict[str, Any]:
        return {
            "condition": self.condition,
            "run": self.run,
            "window": self.window,
            "request_index": self.request_index,
            "status": self.status,
            "scheduler_lateness_ms": self.scheduler_lateness_ms,
            "wait_overshoot_ms": self.wait_overshoot_ms,
            "task_start_delay_ms": self.task_start_delay_ms,
            "semaphore_wait_ms": self.semaphore_wait_ms,
            "request_duration_ms": self.request_duration_ms,
            "completion_delay_ms": self.completion_delay_ms,
        }


MEASURES = (
    "scheduler_lateness_ms",
    "wait_overshoot_ms",
    "task_start_delay_ms",
    "semaphore_wait_ms",
    "request_duration_ms",
    "completion_delay_ms",
)


@dataclass
class WindowRecord:
    condition: str
    run: int
    window: int
    attempts: list[AttemptRecord] = field(default_factory=list)
    concurrency_saturation_events: int = 0
    event_loop_lag_mean_ms: float | None = None
    event_loop_lag_max_ms: float | None = None

    def series(self, measure: str) -> list[float]:
        return [getattr(a, measure) for a in self.attempts]

    def row(self) -> dict[str, Any]:
        lateness = self.series("scheduler_lateness_ms")
        row: dict[str, Any] = {
            "condition": self.condition,
            "run": self.run,
            "window": self.window,
            "offered_request_rate_rps": TARGET_RATE_RPS,
            "planned_request_starts": PLANNED_STARTS,
            "completed_attempts": len(self.attempts),
            "concurrency": CONCURRENCY,
            "scheduler_gate_ms": GATE_MS,
            "concurrency_saturation_events": self.concurrency_saturation_events,
            "event_loop_lag_mean_ms": self.event_loop_lag_mean_ms,
            "event_loop_lag_max_ms": self.event_loop_lag_max_ms,
            "requests_over_gate": sum(1 for v in lateness if v > GATE_MS),
            "status_counts": status_counts(self.attempts),
        }
        for measure in MEASURES:
            row[f"{measure}_mean"] = _mean(self.series(measure))
            row[f"{measure}_max"] = max(self.series(measure), default=0.0)
        return row


def _mean(values: Sequence[float]) -> float:
    return (sum(values) / len(values)) if values else 0.0


def percentile(values: Sequence[float], fraction: float) -> float:
    """Nearest-rank percentile; deterministic, dependency-free."""
    if not values:
        return 0.0
    if not 0.0 < fraction <= 1.0:
        raise ValueError("fraction must be in (0, 1]")
    ordered = sorted(values)
    rank = max(1, min(len(ordered), int(-(-fraction * len(ordered) // 1))))
    return ordered[rank - 1]


def status_counts(attempts: Sequence[AttemptRecord]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for attempt in attempts:
        counts[attempt.status] = counts.get(attempt.status, 0) + 1
    return counts


def classify_exception(error: BaseException) -> str:
    """Compact status classification; never records payloads or headers."""
    if isinstance(error, asyncio.TimeoutError):
        return STATUS_TIMEOUT
    name = type(error).__name__
    if "Timeout" in name:
        return STATUS_TIMEOUT
    if isinstance(error, SyntheticApplicationError):
        return STATUS_APPLICATION_ERROR
    if "Transport" in name or "Connect" in name or "Network" in name:
        return STATUS_TRANSPORT_ERROR
    if "HTTPStatus" in name or "HTTPError" in name:
        return STATUS_APPLICATION_ERROR
    return STATUS_OTHER_EXCEPTION


# --- workloads ---------------------------------------------------------------


async def trivial_task(index: int) -> bool:
    await asyncio.sleep(0)
    return True


async def latency_task(index: int) -> bool:
    await asyncio.sleep(SYNTHETIC_LATENCY_SECONDS)
    return True


async def deterministic_error_task(index: int) -> bool:
    """Deterministic alternation: even index succeeds, odd index raises."""
    await asyncio.sleep(0)
    if index % 2 == 1:
        raise SyntheticApplicationError("synthetic deterministic failure")
    return True


# --- the window runner (scheduler identical for every condition) -------------


async def run_window(
    *,
    condition: str,
    run: int,
    window: int,
    workload: Callable[[int], Awaitable[bool]],
    use_semaphore: bool,
    target_rate_rps: float = TARGET_RATE_RPS,
    window_duration_seconds: float = WINDOW_SECONDS,
    concurrency: int = CONCURRENCY,
    fine_wait_seconds: float = FINE_WAIT_SECONDS,
    clock: Callable[[], float] = time.perf_counter,
    diagnose_loop_lag: bool = True,
) -> WindowRecord:
    """One open-loop window. Only the workload differs between conditions."""
    offsets = planned_start_offsets(target_rate_rps, window_duration_seconds)
    semaphore = asyncio.Semaphore(concurrency) if use_semaphore else None
    attempts: list[AttemptRecord] = []
    saturation = 0
    in_flight = 0

    probe_stop: asyncio.Event | None = None
    probe_task: asyncio.Future[list[float]] | None = None
    if diagnose_loop_lag:
        probe_stop = asyncio.Event()
        probe_task = asyncio.ensure_future(_probe_event_loop_lag(probe_stop))

    window_start = clock()

    async def attempt(
        index: int, planned_start: float, wait_return: float, task_created_at: float
    ) -> None:
        semaphore_wait_start: float | None = None
        semaphore_acquired_at: float | None = None
        if semaphore is not None:
            semaphore_wait_start = clock()
            await semaphore.acquire()
            semaphore_acquired_at = clock()
        try:
            actual_start = clock()
            request_start = actual_start
            status = STATUS_SUCCESS
            try:
                succeeded = await workload(index)
                if not succeeded:
                    status = STATUS_APPLICATION_ERROR
            except Exception as error:  # Same wrapper semantics as production.
                status = classify_exception(error)
            response_or_error_time = clock()
            completed_at = clock()
            attempts.append(
                AttemptRecord(
                    condition=condition,
                    run=run,
                    window=window,
                    request_index=index,
                    planned_start=planned_start,
                    wait_return=wait_return,
                    task_created_at=task_created_at,
                    semaphore_wait_start=semaphore_wait_start,
                    semaphore_acquired_at=semaphore_acquired_at,
                    actual_start=actual_start,
                    request_start=request_start,
                    response_or_error_time=response_or_error_time,
                    completed_at=completed_at,
                    status=status,
                )
            )
        finally:
            if semaphore is not None:
                semaphore.release()

    def track(task: asyncio.Task[None]) -> None:
        nonlocal in_flight
        in_flight -= 1

    tasks: list[asyncio.Task[None]] = []
    for index, offset in enumerate(offsets):
        deadline = window_start + offset
        await wait_until_deadline(
            deadline, clock=clock, fine_wait_seconds=fine_wait_seconds
        )
        wait_return = clock()
        if in_flight >= concurrency:
            saturation += 1
        in_flight += 1
        task_created_at = clock()
        task = asyncio.ensure_future(
            attempt(index, deadline, wait_return, task_created_at)
        )
        task.add_done_callback(track)
        tasks.append(task)

    if tasks:
        await asyncio.gather(*tasks)

    record = WindowRecord(
        condition=condition,
        run=run,
        window=window,
        attempts=sorted(attempts, key=lambda a: a.request_index),
        concurrency_saturation_events=saturation,
    )
    if probe_task is not None and probe_stop is not None:
        probe_stop.set()
        try:
            lags = await probe_task
        except asyncio.CancelledError:  # Diagnostics never fail a window.
            lags = []
        if lags:
            record.event_loop_lag_mean_ms = _mean(lags)
            record.event_loop_lag_max_ms = max(lags)
    return record


# --- fail-closed validation --------------------------------------------------


def validate_window(record: WindowRecord, *, expected_starts: int = PLANNED_STARTS) -> None:
    """Fail closed; never silently discard or reinterpret a bad window."""
    if len(record.attempts) != expected_starts:
        raise HarnessError(
            f"{record.condition} run-{record.run} window {record.window}: "
            f"expected {expected_starts} attempts, got {len(record.attempts)}"
        )
    indices = [a.request_index for a in record.attempts]
    if indices != list(range(expected_starts)):
        raise HarnessError(
            f"{record.condition} run-{record.run} window {record.window}: "
            "duplicate or missing request indices"
        )
    if record.concurrency_saturation_events:
        raise HarnessError(
            f"{record.condition} run-{record.run} window {record.window}: "
            f"unexpected concurrency saturation "
            f"({record.concurrency_saturation_events} events)"
        )
    if record.event_loop_lag_max_ms is None:
        raise HarnessError(
            f"{record.condition} run-{record.run} window {record.window}: "
            "missing loop-lag diagnostics"
        )


def validate_configuration(
    *, target_rate_rps: float, concurrency: int, runs: int, windows_per_run: int
) -> None:
    if target_rate_rps != TARGET_RATE_RPS:
        raise HarnessError(f"target rate must be {TARGET_RATE_RPS} RPS")
    if concurrency != CONCURRENCY:
        raise HarnessError(f"concurrency must be {CONCURRENCY}")
    if runs < 1 or windows_per_run < 1:
        raise HarnessError("runs and windows-per-run must be positive")
    if scheduler_gate_ms(target_rate_rps) != GATE_MS:
        raise HarnessError("scheduler gate changed; refusing to run")


def ensure_absent_output(path: Path) -> None:
    if path.exists() and path.stat().st_size > 0:
        raise HarnessError(f"refusing to overwrite existing evidence: {path}")


def validate_fault_state(
    observed: tuple[float, float], expected: tuple[float, float], *, stage: str
) -> None:
    if observed != expected:
        raise HarnessError(
            f"fault configuration mismatch {stage}: expected {expected}, got {observed}"
        )


def validate_fault_reset(observed: tuple[float, float]) -> None:
    """Reset failure invalidates the experiment; it is never reinterpreted."""
    if observed != (0.0, 0.0):
        raise FaultResetError(
            "payment faults were not reset to 0 ms / 0% after the experiment: "
            f"{observed}. EXPERIMENT INVALID."
        )


# --- aggregation -------------------------------------------------------------


def summarize_condition(
    condition: str, windows: Sequence[WindowRecord]
) -> dict[str, Any]:
    pooled: dict[str, list[float]] = {m: [] for m in MEASURES}
    lags: list[float] = []
    saturation = 0
    statuses: dict[str, int] = {}
    for window in windows:
        for measure in MEASURES:
            pooled[measure].extend(window.series(measure))
        if window.event_loop_lag_max_ms is not None:
            lags.append(window.event_loop_lag_max_ms)
        saturation += window.concurrency_saturation_events
        for key, value in status_counts(window.attempts).items():
            statuses[key] = statuses.get(key, 0) + value

    lateness = pooled["scheduler_lateness_ms"]
    breach_windows = [
        {"run": w.run, "window": w.window,
         "max_scheduler_lateness_ms": max(w.series("scheduler_lateness_ms"), default=0.0)}
        for w in windows
        if max(w.series("scheduler_lateness_ms"), default=0.0) > GATE_MS
    ]
    summary: dict[str, Any] = {
        "condition": condition,
        "uses_http": CONDITIONS[condition][0],
        "uses_semaphore": CONDITIONS[condition][1],
        "workload": CONDITIONS[condition][2],
        "windows": len(windows),
        "attempts": len(lateness),
        "scheduler_gate_ms": GATE_MS,
        "gate_breach_windows": len(breach_windows),
        "gate_breach_requests": sum(1 for v in lateness if v > GATE_MS),
        "breach_window_details": breach_windows,
        "event_loop_lag_max_ms": max(lags, default=None) if lags else None,
        "concurrency_saturation_events": saturation,
        "status_counts": statuses,
    }
    for measure in MEASURES:
        values = pooled[measure]
        summary[measure] = {
            "mean": _mean(values),
            "median": statistics.median(values) if values else 0.0,
            "p95": percentile(values, 0.95),
            "p99": percentile(values, 0.99),
            "max": max(values, default=0.0),
        }
    worst = worst_attempt(windows)
    summary["worst_attempt"] = worst.decomposition() if worst else None
    return summary


def worst_attempt(windows: Sequence[WindowRecord]) -> AttemptRecord | None:
    candidates = [a for w in windows for a in w.attempts]
    if not candidates:
        return None
    return max(candidates, key=lambda a: a.scheduler_lateness_ms)


def descriptive_ratios(
    summaries: dict[str, dict[str, Any]], baseline: str = "S-N"
) -> dict[str, dict[str, float | None]]:
    """Descriptive ratios against the synthetic baseline; not a ranking."""
    base = summaries.get(baseline)
    if base is None:
        return {}
    base_p99 = base["scheduler_lateness_ms"]["p99"]
    base_max = base["scheduler_lateness_ms"]["max"]
    ratios: dict[str, dict[str, float | None]] = {}
    for name, summary in summaries.items():
        ratios[name] = {
            "p99_over_baseline": (
                summary["scheduler_lateness_ms"]["p99"] / base_p99
                if base_p99 > 0
                else None
            ),
            "max_over_baseline": (
                summary["scheduler_lateness_ms"]["max"] / base_max
                if base_max > 0
                else None
            ),
        }
    return ratios


def locate_tail(attempt: AttemptRecord) -> str:
    """Which stage dominates one attempt's lateness."""
    stages = {
        "before wait returns": attempt.wait_overshoot_ms,
        "wait return -> task start": max(
            0.0, attempt.task_start_delay_ms - attempt.semaphore_wait_ms
        ),
        "semaphore admission": attempt.semaphore_wait_ms,
    }
    return max(stages, key=lambda key: stages[key])


# --- experiment driver -------------------------------------------------------


def workload_for(
    condition: str, payment: PaymentClient | None
) -> Callable[[int], Awaitable[bool]]:
    if condition in ("S-N", "S-S"):
        return trivial_task
    if condition == "S-L":
        return latency_task
    if condition == "S-E":
        return deterministic_error_task
    if payment is None:
        raise HarnessError(f"condition {condition} requires a payment client")
    return payment.pay


async def run_condition(
    *,
    condition: str,
    output_dir: Path,
    payment: PaymentClient | None,
    runs: int = RUNS,
    windows_per_run: int = WINDOWS_PER_RUN,
    progress: Callable[[str], None] = lambda message: None,
) -> list[WindowRecord]:
    uses_http, uses_semaphore, _label, fault_latency, fault_errors = CONDITIONS[condition]
    workload = workload_for(condition, payment)
    if uses_http:
        if payment is None:
            raise HarnessError(f"condition {condition} requires a payment client")
        await payment.configure_faults(fault_latency, fault_errors)
        validate_fault_state(
            await payment.read_fault_config(),
            (fault_latency, fault_errors),
            stage=f"before {condition}",
        )
    windows: list[WindowRecord] = []
    for run in range(1, runs + 1):
        path = output_dir / condition / f"run-{run:02d}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        ensure_absent_output(path)
        for window in range(1, windows_per_run + 1):
            with quiesced_gc(True):
                record = await run_window(
                    condition=condition,
                    run=run,
                    window=window,
                    workload=workload,
                    use_semaphore=uses_semaphore,
                )
            validate_window(record)
            windows.append(record)
            with path.open("a", encoding="utf-8") as sink:
                sink.write(json.dumps(record.row()) + "\n")
            progress(
                f"{condition} run-{run:02d} window {window}/{windows_per_run}: "
                f"max_lateness_ms="
                f"{max(record.series('scheduler_lateness_ms'), default=0.0):.3f}"
            )
    if uses_http and payment is not None:
        await payment.configure_faults(0.0, 0.0)
        validate_fault_state(
            await payment.read_fault_config(), (0.0, 0.0), stage=f"after {condition}"
        )
    return windows


def environment_info() -> dict[str, Any]:
    try:
        import httpx

        httpx_version = httpx.__version__
    except Exception:  # pragma: no cover - diagnostics must not fail
        httpx_version = None
    try:
        import uvicorn

        uvicorn_version = uvicorn.__version__
    except Exception:  # pragma: no cover
        uvicorn_version = None
    return {
        "os": f"{platform.system()} {platform.release()} {platform.machine()}",
        "python_version": platform.python_version(),
        "event_loop": type(asyncio.new_event_loop()).__name__,
        "httpx_version": httpx_version,
        "uvicorn_version": uvicorn_version,
        "docker_used": False,
        "payment_service_runtime": "separate uvicorn process on 127.0.0.1:8002",
        "processor": platform.processor() or "unknown",
        "note": (
            "Single Linux environment, loopback HTTP only. Results are not "
            "generalizable to other operating systems or to real network paths."
        ),
    }


async def run_experiment(
    *,
    output_dir: Path,
    conditions: Sequence[str] = tuple(CONDITIONS),
    runs: int = RUNS,
    windows_per_run: int = WINDOWS_PER_RUN,
    payment_url: str = "http://127.0.0.1:8002",
    client_factory: Callable[[], Any] | None = None,
    progress: Callable[[str], None] = lambda message: None,
) -> dict[str, Any]:
    validate_configuration(
        target_rate_rps=TARGET_RATE_RPS,
        concurrency=CONCURRENCY,
        runs=runs,
        windows_per_run=windows_per_run,
    )
    needs_http = any(CONDITIONS[c][0] for c in conditions)
    client: Any | None = None
    payment: PaymentClient | None = None
    fault_evidence: dict[str, Any] = {}
    if needs_http:
        if client_factory is None:
            import httpx

            # One long-lived client for the whole experiment: pooling preserved.
            def client_factory() -> Any:  # noqa: E306
                return httpx.AsyncClient(timeout=30.0)

        client = client_factory()
        payment = PaymentClient(client, payment_url)
        await payment.healthz()
        initial = await payment.read_fault_config()
        validate_fault_state(initial, (0.0, 0.0), stage="preflight")
        fault_evidence["preflight"] = list(initial)

    summaries: dict[str, dict[str, Any]] = {}
    all_windows: dict[str, list[WindowRecord]] = {}
    try:
        for condition in conditions:
            windows = await run_condition(
                condition=condition,
                output_dir=output_dir,
                payment=payment,
                runs=runs,
                windows_per_run=windows_per_run,
                progress=progress,
            )
            all_windows[condition] = windows
            summaries[condition] = summarize_condition(condition, windows)
    finally:
        if payment is not None:
            try:
                await payment.configure_faults(0.0, 0.0)
                final = await payment.read_fault_config()
                fault_evidence["final"] = list(final)
                validate_fault_reset(final)
            finally:
                aclose = getattr(client, "aclose", None)
                if aclose is not None:
                    await aclose()

    total_windows = sum(len(w) for w in all_windows.values())
    total_attempts = sum(len(w.attempts) for ws in all_windows.values() for w in ws)
    return {
        "code_commit": None,  # filled in by the caller
        "configuration": {
            "target_rate_rps": TARGET_RATE_RPS,
            "window_seconds": WINDOW_SECONDS,
            "planned_starts_per_window": PLANNED_STARTS,
            "concurrency": CONCURRENCY,
            "runs_per_condition": runs,
            "windows_per_run": windows_per_run,
            "scheduler_gate_ms": GATE_MS,
            "fine_wait_ms": FINE_WAIT_SECONDS * 1000.0,
            "gc_quiescing": True,
            "loop_lag_diagnostics": True,
            "scheduler_tail_diagnostics": True,
            "synthetic_latency_ms": SYNTHETIC_LATENCY_SECONDS * 1000.0,
            "scheduler": "unmodified wait_until_deadline for every condition",
        },
        "environment": environment_info(),
        "inventory": {
            "conditions": list(conditions),
            "windows": total_windows,
            "attempts": total_attempts,
        },
        "fault_evidence": fault_evidence,
        "conditions": summaries,
        "descriptive_ratios": descriptive_ratios(summaries),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir", type=Path, default=Path("data/telemetry/phase-0.19.5-workload")
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=Path("data/telemetry/training/phase-0.19.5-workload/attribution.json"),
    )
    parser.add_argument("--runs", type=int, default=RUNS)
    parser.add_argument("--windows-per-run", type=int, default=WINDOWS_PER_RUN)
    parser.add_argument("--payment-url", default="http://127.0.0.1:8002")
    parser.add_argument(
        "--conditions", nargs="+", default=list(CONDITIONS), choices=list(CONDITIONS)
    )
    parser.add_argument("--code-commit", default=None)
    args = parser.parse_args(argv)

    try:
        summary = asyncio.run(
            run_experiment(
                output_dir=args.output_dir,
                conditions=args.conditions,
                runs=args.runs,
                windows_per_run=args.windows_per_run,
                payment_url=args.payment_url,
                progress=print,
            )
        )
    except FaultResetError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (HarnessError, CampaignError) as exc:
        print(f"Phase 0.19.5 experiment stopped: {exc}", file=sys.stderr)
        return 1

    summary["code_commit"] = args.code_commit
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary["conditions"], indent=2))
    return 0


# --- focused tests (no live payment service required) ------------------------


def _attempt(**overrides: Any) -> AttemptRecord:
    base: dict[str, Any] = dict(
        condition="S-N",
        run=1,
        window=1,
        request_index=0,
        planned_start=10.0,
        wait_return=10.0,
        task_created_at=10.0,
        semaphore_wait_start=None,
        semaphore_acquired_at=None,
        actual_start=10.0,
        request_start=10.0,
        response_or_error_time=10.0,
        completed_at=10.0,
        status=STATUS_SUCCESS,
    )
    base.update(overrides)
    return AttemptRecord(**base)


def test_timing_decomposition_is_exact():
    attempt = _attempt(
        planned_start=10.0,
        wait_return=10.001,
        task_created_at=10.0011,
        semaphore_wait_start=10.0012,
        semaphore_acquired_at=10.0030,
        actual_start=10.0035,
        request_start=10.0035,
        response_or_error_time=10.0100,
        completed_at=10.0105,
    )
    assert attempt.scheduler_lateness_ms == pytest.approx(3.5)
    assert attempt.wait_overshoot_ms == pytest.approx(1.0)
    assert attempt.task_start_delay_ms == pytest.approx(2.4)
    assert attempt.semaphore_wait_ms == pytest.approx(1.8)
    assert attempt.request_duration_ms == pytest.approx(6.5)
    assert attempt.completion_delay_ms == pytest.approx(0.5)


def test_decomposition_floors_negative_noise_at_zero():
    attempt = _attempt(planned_start=10.0, wait_return=9.999, actual_start=9.9995)
    assert attempt.wait_overshoot_ms == 0.0
    assert attempt.scheduler_lateness_ms == 0.0
    assert attempt.semaphore_wait_ms == 0.0


def test_gate_is_unchanged_six_point_two_five_ms():
    assert GATE_MS == pytest.approx(6.25)
    assert scheduler_gate_ms(5.0) == pytest.approx(20.0)
    assert scheduler_gate_ms(10.0) == pytest.approx(10.0)
    assert PLANNED_STARTS == 80


def test_percentile_is_nearest_rank():
    values = [float(n) for n in range(1, 101)]
    assert percentile(values, 0.95) == 95.0
    assert percentile(values, 0.99) == 99.0
    assert percentile([], 0.99) == 0.0
    with pytest.raises(ValueError):
        percentile(values, 1.5)


def test_synthetic_normal_condition_runs_without_semaphore():
    record = asyncio.run(
        run_window(
            condition="S-N",
            run=1,
            window=1,
            workload=trivial_task,
            use_semaphore=False,
            window_duration_seconds=0.5,
            diagnose_loop_lag=False,
        )
    )
    assert len(record.attempts) == 8
    assert all(a.semaphore_wait_ms == 0.0 for a in record.attempts)
    assert all(a.status == STATUS_SUCCESS for a in record.attempts)
    assert record.concurrency_saturation_events == 0


def test_semaphore_condition_records_admission_timestamps():
    record = asyncio.run(
        run_window(
            condition="S-S",
            run=1,
            window=1,
            workload=trivial_task,
            use_semaphore=True,
            window_duration_seconds=0.5,
            diagnose_loop_lag=False,
        )
    )
    assert len(record.attempts) == 8
    assert all(a.semaphore_wait_start is not None for a in record.attempts)
    assert all(a.semaphore_acquired_at is not None for a in record.attempts)
    assert all(a.semaphore_wait_ms >= 0.0 for a in record.attempts)


def test_synthetic_latency_condition_keeps_requests_in_flight():
    record = asyncio.run(
        run_window(
            condition="S-L",
            run=1,
            window=1,
            workload=latency_task,
            use_semaphore=True,
            window_duration_seconds=0.5,
            diagnose_loop_lag=False,
        )
    )
    assert len(record.attempts) == 8
    assert all(
        a.request_duration_ms >= SYNTHETIC_LATENCY_SECONDS * 1000.0 * 0.9
        for a in record.attempts
    )
    # Long-lived work must not delay the open-loop deadline grid.
    assert record.concurrency_saturation_events == 0


def test_deterministic_error_workload_alternates_and_is_classified():
    record = asyncio.run(
        run_window(
            condition="S-E",
            run=1,
            window=1,
            workload=deterministic_error_task,
            use_semaphore=True,
            window_duration_seconds=0.5,
            diagnose_loop_lag=False,
        )
    )
    counts = status_counts(record.attempts)
    assert counts[STATUS_SUCCESS] == 4
    assert counts[STATUS_APPLICATION_ERROR] == 4
    assert [a.status for a in record.attempts][:4] == [
        STATUS_SUCCESS,
        STATUS_APPLICATION_ERROR,
        STATUS_SUCCESS,
        STATUS_APPLICATION_ERROR,
    ]


def test_exception_classification_buckets():
    assert classify_exception(asyncio.TimeoutError()) == STATUS_TIMEOUT
    assert (
        classify_exception(SyntheticApplicationError("x")) == STATUS_APPLICATION_ERROR
    )

    class ConnectError(Exception):
        pass

    class WeirdError(Exception):
        pass

    assert classify_exception(ConnectError()) == STATUS_TRANSPORT_ERROR
    assert classify_exception(WeirdError()) == STATUS_OTHER_EXCEPTION


def test_http_workload_uses_payment_client_without_a_live_service():
    """A fake transport proves the HTTP path is exercised through PaymentClient."""

    class FakeResponse:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {"status": "ok"}

    class FakeClient:
        def __init__(self) -> None:
            self.calls = 0

        async def post(
            self, url: str, json: dict | None = None, timeout: float | None = None
        ) -> FakeResponse:
            self.calls += 1
            await asyncio.sleep(0)
            return FakeResponse()

    client = FakeClient()
    payment = PaymentClient(client, "http://payment")
    record = asyncio.run(
        run_window(
            condition="H-N",
            run=1,
            window=1,
            workload=payment.pay,
            use_semaphore=True,
            window_duration_seconds=0.5,
            diagnose_loop_lag=False,
        )
    )
    assert client.calls == 8
    assert len(record.attempts) == 8
    assert all(a.status == STATUS_SUCCESS for a in record.attempts)


def test_aggregation_reports_distribution_and_breaches():
    attempts = [
        _attempt(request_index=i, planned_start=0.0, actual_start=value / 1000.0)
        for i, value in enumerate([0.1] * 79 + [9.0])
    ]
    window = WindowRecord(
        condition="S-N", run=1, window=1, attempts=attempts, event_loop_lag_max_ms=1.0
    )
    summary = summarize_condition("S-N", [window])
    assert summary["attempts"] == 80
    assert summary["gate_breach_requests"] == 1
    assert summary["gate_breach_windows"] == 1
    assert summary["scheduler_lateness_ms"]["max"] == pytest.approx(9.0)
    assert summary["scheduler_lateness_ms"]["median"] == pytest.approx(0.1)
    assert summary["worst_attempt"]["scheduler_lateness_ms"] == pytest.approx(9.0)


def test_descriptive_ratios_are_relative_to_the_synthetic_baseline():
    def summary_for(p99: float, maximum: float) -> dict[str, Any]:
        return {"scheduler_lateness_ms": {"p99": p99, "max": maximum}}

    ratios = descriptive_ratios(
        {"S-N": summary_for(0.1, 1.0), "H-N": summary_for(0.5, 10.0)}
    )
    assert ratios["H-N"]["p99_over_baseline"] == pytest.approx(5.0)
    assert ratios["H-N"]["max_over_baseline"] == pytest.approx(10.0)


def test_locate_tail_picks_the_dominant_stage():
    wait_dominant = _attempt(
        planned_start=10.0, wait_return=10.009, task_created_at=10.009,
        actual_start=10.0095,
    )
    assert locate_tail(wait_dominant) == "before wait returns"
    sem_dominant = _attempt(
        planned_start=10.0,
        wait_return=10.0001,
        task_created_at=10.0001,
        semaphore_wait_start=10.0001,
        semaphore_acquired_at=10.0080,
        actual_start=10.0081,
    )
    assert locate_tail(sem_dominant) == "semaphore admission"


def test_validation_fails_closed_on_incomplete_windows():
    window = WindowRecord(
        condition="S-N",
        run=1,
        window=1,
        attempts=[_attempt(request_index=i) for i in range(79)],
        event_loop_lag_max_ms=1.0,
    )
    with pytest.raises(HarnessError, match="expected 80 attempts"):
        validate_window(window)


def test_validation_fails_closed_on_unexpected_saturation():
    window = WindowRecord(
        condition="S-S",
        run=1,
        window=1,
        attempts=[_attempt(request_index=i) for i in range(80)],
        concurrency_saturation_events=3,
        event_loop_lag_max_ms=1.0,
    )
    with pytest.raises(HarnessError, match="unexpected concurrency saturation"):
        validate_window(window)


def test_validation_fails_closed_on_duplicate_indices():
    attempts = [_attempt(request_index=i) for i in range(79)] + [_attempt(request_index=0)]
    window = WindowRecord(
        condition="S-N", run=1, window=1, attempts=attempts, event_loop_lag_max_ms=1.0
    )
    with pytest.raises(HarnessError, match="duplicate or missing"):
        validate_window(window)


def test_configuration_validation_rejects_wrong_rate_or_concurrency():
    with pytest.raises(HarnessError, match="target rate"):
        validate_configuration(
            target_rate_rps=10.0, concurrency=CONCURRENCY, runs=1, windows_per_run=1
        )
    with pytest.raises(HarnessError, match="concurrency"):
        validate_configuration(
            target_rate_rps=TARGET_RATE_RPS, concurrency=8, runs=1, windows_per_run=1
        )


def test_duplicate_output_protection(tmp_path: Path):
    path = tmp_path / "run-01.jsonl"
    path.write_text("{}\n", encoding="utf-8")
    with pytest.raises(HarnessError, match="refusing to overwrite"):
        ensure_absent_output(path)
    ensure_absent_output(tmp_path / "fresh.jsonl")


def test_fault_state_and_reset_validation():
    validate_fault_state((500.0, 0.0), (500.0, 0.0), stage="before H-L")
    with pytest.raises(HarnessError, match="fault configuration mismatch"):
        validate_fault_state((0.0, 0.0), (500.0, 0.0), stage="before H-L")
    validate_fault_reset((0.0, 0.0))
    with pytest.raises(FaultResetError, match="EXPERIMENT INVALID"):
        validate_fault_reset((500.0, 0.0))


def test_condition_matrix_is_predeclared():
    assert list(CONDITIONS) == ["S-N", "S-S", "S-L", "S-E", "H-N", "H-L", "H-E"]
    assert [c for c, v in CONDITIONS.items() if v[0]] == ["H-N", "H-L", "H-E"]
    assert CONDITIONS["S-N"][1] is False
    assert all(CONDITIONS[c][1] for c in ["S-S", "S-L", "S-E", "H-N", "H-L", "H-E"])
    assert CONDITIONS["H-L"][3] == 500.0
    assert CONDITIONS["H-E"][4] == 50.0


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    raise SystemExit(main())
