"""Phase 0.19.6 — per-event-loop tail correlation diagnostic.

Phase 0.19.5 showed the rare 16 RPS scheduler breaches (3 of 6720 attempts) were
not explained by HTTP, semaphore admission, or long-lived async work: they
occurred in two different conditions, at two different stages (pre-wait return
and post-wait task dispatch), while every condition showed 6-13 ms loop-lag
maxima. This harness holds the production scheduler, the gate, the rate, the
detector, and payment-service semantics constant and asks one correlation
question:

    are the rare gate breaches temporally associated with a measured
    event-loop stall, and can the exact stall be matched to the exact late
    request?

Two conditions only, the two most informative from Phase 0.19.5:

    S-S  no HTTP, semaphore(64), trivial async task
    H-E  real payment HTTP, semaphore(64), 50% injected HTTP errors

Predeclared configuration (fixed before the run, never tuned):

    16 RPS, 5 s windows, 80 starts/window, concurrency 64, GC quiescing ON,
    12 windows per condition, conditions interleaved deterministically as
    S-S, H-E, H-E, S-S, ... so no condition is measured in one contiguous block.
    The identical block is executed twice and *both* executions are reported in
    full: the breach event is rare (3 in 6720 attempts in Phase 0.19.5), so one
    1920-attempt block can plausibly observe none. The execution count is fixed
    at two before either execution runs, every execution is reported, and no
    execution, window, or outlier is discarded.

Per-attempt timeline recorded for every attempt (all 3840 across the two
executions):
planned_start -> wait_return -> task_created_at -> semaphore admission ->
actual_start -> request -> completion, plus the derived scheduler_lateness,
wait_overshoot, task_start_delay and semaphore_wait measures.

Loop-lag upgrade: the reused ``_probe_event_loop_lag`` returns bare lag values
and cannot say *when* a sample was taken, so this harness samples the same
5 ms cadence through ``probe_event_loop_lag_samples``, which records each
sample's intended monotonic deadline, observed monotonic wake, lag, and wall
clock. Every breach (``scheduler_lateness_ms > 6.25``) is then matched against a
predeclared +/-10 ms correlation window around the breach instant, and the
nearest lag *event* (lag > 3 ms, the Phase 0.19.2 stall threshold) is reported
with its signed offset and magnitude. Breaches whose +/-10 ms window is not
fully covered by samples are reported as *insufficient coverage*, never as
"no lag event".

Every measured stall is also examined in the other direction: which request
lateness intervals (planned_start -> actual_start) its unserviced interval
[deadline, observed] met, and what lateness those requests reached. This is what
separates "a stall happened" from "a stall happened where an arrival deadline
was waiting".

This is correlational evidence only. A nearby stall is not proof of causation,
and a breach without a nearby measured stall is not proof that no stall
occurred — the probe samples at 5 ms and only measures loop responsiveness.

This file contains diagnostic code and its tests only. It does not modify the
production scheduler, the fine wait, the gate, the detector, the model inputs,
or payment-service behavior.

Run the experiment (requires the payment service on 127.0.0.1:8002):

    python -m scripts.test_phase_0_19_6_event_loop_correlation --code-commit "$(git rev-parse HEAD)"

The report and raw telemetry default to ignored paths under ``data/telemetry/``;
keep committed historical evidence immutable. ``--payment-url`` must target an
HTTP loopback address (localhost, 127.0.0.1, or ::1).

Run the tests (no live service required):

    python -m pytest scripts/test_phase_0_19_6_event_loop_correlation.py -q
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import platform
import statistics
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Sequence
from urllib.parse import urlsplit

import pytest

from scripts.run_rate_preserved_fault_campaign import (
    DEFAULT_CONCURRENCY,
    FINE_WAIT_SECONDS,
    LOOP_LAG_PROBE_SECONDS,
    CampaignError,
    FaultResetError,
    PaymentClient,
    _probe_event_loop_lag,
    planned_start_offsets,
    quiesced_gc,
    scheduler_gate_ms,
    wait_until_deadline,
)

TARGET_RATE_RPS = 16.0
WINDOW_SECONDS = 5.0
CONCURRENCY = DEFAULT_CONCURRENCY  # 64, unchanged
WINDOWS_PER_CONDITION = 12
# Fixed before either execution runs: two full executions of the identical
# predeclared block, both reported. Never increased after seeing the outcome.
EXECUTIONS_PREDECLARED = 2
GATE_MS = scheduler_gate_ms(TARGET_RATE_RPS)  # 6.25 ms, unchanged
PLANNED_STARTS = len(planned_start_offsets(TARGET_RATE_RPS, WINDOW_SECONDS))  # 80
PAYMENT_URL = "http://127.0.0.1:8002"

# The two most informative Phase 0.19.5 conditions.
CONDITIONS = ("S-S", "H-E")
CONDITION_LABELS: dict[str, str] = {
    "S-S": "synthetic trivial async task + semaphore(64)",
    "H-E": "real payment HTTP + semaphore(64) + 50% HTTP errors",
}
CONDITION_FAULTS: dict[str, tuple[float, float]] = {
    "S-S": (0.0, 0.0),
    "H-E": (0.0, 50.0),
}
USES_SEMAPHORE: dict[str, bool] = {"S-S": True, "H-E": True}

# Deterministic interleave order, predeclared: S-S, H-E, H-E, S-S, repeated
# until both conditions have 12 windows. Never reordered after the fact.
INTERLEAVE_PATTERN = ("S-S", "H-E", "H-E", "S-S")

# Predeclared correlation parameters. Both are fixed before the run and are not
# tuned against the observed breaches.
# A lag sample counts as a stall "event" above this magnitude (the Phase 0.19.2
# stall-diagnostic threshold convention: every stall above 3 ms was examined).
LAG_EVENT_THRESHOLD_MS = 3.0
# +/- window around the breach instant searched for a lag event.
CORRELATION_WINDOW_MS = 10.0
# Maximum acceptable gap between adjacent lag samples for coverage to be
# considered complete. The probe cadence is 5 ms; we allow up to 2x cadence
# (10 ms) to accommodate minor jitter without penalizing normal operation.
# Gaps larger than this threshold indicate undersampling, and absence of a
# lag event cannot be concluded from such sparse coverage.
MAX_COVERAGE_GAP_MS = 10.0

# Configuration fields that must be identical in every reported execution.
CONFIG_IDENTITY_KEYS = (
    "target_rate_rps",
    "window_seconds",
    "planned_starts_per_window",
    "concurrency",
    "windows_per_condition",
    "interleave_schedule",
    "scheduler_gate_ms",
    "lag_event_threshold_ms",
    "correlation_window_ms",
)

STATUS_SUCCESS = "success"
STATUS_APPLICATION_ERROR = "application_error"
STATUS_TRANSPORT_ERROR = "transport_error"
STATUS_TIMEOUT = "timeout"
STATUS_OTHER_EXCEPTION = "other_exception"

# Stage labels mirror Phase 0.19.5 exactly, so breach attribution stays
# comparable across phases.
STAGE_BEFORE_WAIT_RETURNS = "before wait returns"
STAGE_WAIT_RETURN_TO_TASK_START = "wait return -> task start"
STAGE_SEMAPHORE_ADMISSION = "semaphore admission"

RUN_INDEX = 1  # one interleaved block per execution; windows numbered per condition


class HarnessError(RuntimeError):
    """Fail-closed error: the experiment must stop rather than improvise."""


# --- loop-lag diagnostics (upgraded: every sample carries its deadline) ------


@dataclass(frozen=True)
class LoopLagSample:
    """One loop-lag observation.

    ``deadline`` is the monotonic instant the probe intended to wake at,
    ``observed`` the monotonic instant it actually ran, ``lag_ms`` the
    non-negative difference, and ``wall_timestamp`` the UTC epoch seconds at
    observation. The interval ``[deadline, observed]`` is the interval during
    which the loop did not run this callback: a lower bound on a stall that
    overlapped it.
    """

    deadline: float
    observed: float
    lag_ms: float
    wall_timestamp: float

    def is_event(self, threshold_ms: float = LAG_EVENT_THRESHOLD_MS) -> bool:
        return self.lag_ms > threshold_ms

    def stall_interval_overlaps(self, start: float, end: float) -> bool:
        """True when the unserviced interval [deadline, observed] meets [start, end]."""
        return self.deadline <= end and self.observed >= start

    def row(self) -> dict[str, float]:
        return {
            "deadline": self.deadline,
            "observed": self.observed,
            "lag_ms": self.lag_ms,
            "wall_timestamp": self.wall_timestamp,
        }


async def probe_event_loop_lag_samples(
    stop: asyncio.Event, *, period_seconds: float = LOOP_LAG_PROBE_SECONDS
) -> list[LoopLagSample]:
    """Timestamped superset of ``_probe_event_loop_lag``.

    The reused helper returns bare lag magnitudes; this variant preserves its
    exact cadence and lag definition while also recording the intended deadline,
    the observed wake instant, and a wall clock for every sample, which is what
    makes per-breach correlation possible.
    """
    loop = asyncio.get_running_loop()
    samples: list[LoopLagSample] = []
    next_wake = loop.time() + period_seconds
    while not stop.is_set():
        await asyncio.sleep(max(0.0, next_wake - loop.time()))
        observed = loop.time()
        samples.append(
            LoopLagSample(
                deadline=next_wake,
                observed=observed,
                lag_ms=max(0.0, (observed - next_wake) * 1000.0),
                wall_timestamp=time.time(),
            )
        )
        next_wake += period_seconds
    return samples


async def _start_lag_probe(
    enabled: bool, *, period_seconds: float = LOOP_LAG_PROBE_SECONDS
) -> tuple[asyncio.Event | None, asyncio.Future[list[LoopLagSample]] | None]:
    if not enabled:
        return None, None
    stop = asyncio.Event()
    return stop, asyncio.ensure_future(
        probe_event_loop_lag_samples(stop, period_seconds=period_seconds)
    )


async def _collect_lag(
    stop: asyncio.Event | None,
    task: asyncio.Future[list[LoopLagSample]] | None,
) -> list[LoopLagSample]:
    """Finish the probe; diagnostics must never fail a window."""
    if stop is None or task is None:
        return []
    stop.set()
    try:
        return await task
    except asyncio.CancelledError:  # pragma: no cover - defensive
        return []


# --- per-attempt record ------------------------------------------------------


@dataclass(frozen=True)
class AttemptRecord:
    """One scheduled request, decomposed across the deadline-wait lifecycle.

    Field names mirror Phase 0.19.5 so the decomposition stays comparable.
    """

    execution: int
    condition: str
    run: int
    window: int
    slot: int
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
        """Wait return -> task body entered (event-loop dispatch + admission)."""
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

    def is_breach(self, gate_ms: float = GATE_MS) -> bool:
        return self.scheduler_lateness_ms > gate_ms

    def decomposition(self) -> dict[str, Any]:
        return {
            "execution": self.execution,
            "condition": self.condition,
            "run": self.run,
            "window": self.window,
            "slot": self.slot,
            "request_index": self.request_index,
            "status": self.status,
            "scheduler_lateness_ms": self.scheduler_lateness_ms,
            "wait_overshoot_ms": self.wait_overshoot_ms,
            "task_start_delay_ms": self.task_start_delay_ms,
            "semaphore_wait_ms": self.semaphore_wait_ms,
        }

    def row(self, *, planned_start_utc: str, actual_start_utc: str) -> dict[str, Any]:
        """Raw attempt timeline as persisted (one JSON object per attempt)."""
        return {
            "execution": self.execution,
            "condition": self.condition,
            "run": self.run,
            "window": self.window,
            "slot": self.slot,
            "request_index": self.request_index,
            "status": self.status,
            "planned_start": self.planned_start,
            "wait_return": self.wait_return,
            "task_created_at": self.task_created_at,
            "semaphore_wait_start": self.semaphore_wait_start,
            "semaphore_acquired_at": self.semaphore_acquired_at,
            "actual_start": self.actual_start,
            "request_start": self.request_start,
            "response_or_error_time": self.response_or_error_time,
            "completion": self.completed_at,
            "scheduler_lateness_ms": self.scheduler_lateness_ms,
            "wait_overshoot_ms": self.wait_overshoot_ms,
            "task_start_delay_ms": self.task_start_delay_ms,
            "semaphore_wait_ms": self.semaphore_wait_ms,
            "request_duration_ms": self.request_duration_ms,
            "completion_delay_ms": self.completion_delay_ms,
            "planned_start_utc": planned_start_utc,
            "actual_start_utc": actual_start_utc,
            "breach": self.is_breach(),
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
    execution: int
    condition: str
    run: int
    window: int
    slot: int
    window_monotonic_start: float = 0.0
    window_wall_start: float = 0.0
    window_seconds: float = 0.0
    attempts: list[AttemptRecord] = field(default_factory=list)
    lag_samples: list[LoopLagSample] = field(default_factory=list)
    concurrency_saturation_events: int = 0

    def series(self, measure: str) -> list[float]:
        return [getattr(a, measure) for a in self.attempts]

    def breaches(self) -> list[AttemptRecord]:
        return [a for a in self.attempts if a.is_breach()]

    def lag_events(self) -> list[LoopLagSample]:
        return [s for s in self.lag_samples if s.is_event()]

    def utc(self, monotonic: float) -> str:
        """Map a monotonic instant inside this window onto a UTC ISO timestamp."""
        wall = self.window_wall_start + (monotonic - self.window_monotonic_start)
        return datetime.fromtimestamp(wall, tz=timezone.utc).isoformat()

    def lag_summary(self) -> dict[str, Any]:
        lags = [s.lag_ms for s in self.lag_samples]
        worst = max(self.lag_samples, key=lambda s: s.lag_ms, default=None)
        return {
            "lag_samples": len(self.lag_samples),
            "lag_mean_ms": _mean(lags),
            "lag_max_ms": max(lags, default=0.0),
            "lag_max_utc": self.utc(worst.observed) if worst else None,
            "lag_event_count": len(self.lag_events()),
        }

    def row(self) -> dict[str, Any]:
        lateness = self.series("scheduler_lateness_ms")
        row: dict[str, Any] = {
            "execution": self.execution,
            "condition": self.condition,
            "run": self.run,
            "window": self.window,
            "slot": self.slot,
            "offered_request_rate_rps": TARGET_RATE_RPS,
            "planned_request_starts": PLANNED_STARTS,
            "completed_attempts": len(self.attempts),
            "window_seconds": self.window_seconds,
            "window_start_utc": datetime.fromtimestamp(
                self.window_wall_start, tz=timezone.utc
            ).isoformat(),
            "concurrency": CONCURRENCY,
            "scheduler_gate_ms": GATE_MS,
            "fine_wait_ms": FINE_WAIT_SECONDS * 1000.0,
            "concurrency_saturation_events": self.concurrency_saturation_events,
            "requests_over_gate": sum(1 for v in lateness if v > GATE_MS),
            "breach_request_indices": [
                a.request_index for a in self.breaches()
            ],
            "status_counts": status_counts(self.attempts),
        }
        row.update(self.lag_summary())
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
    if "Transport" in name or "Connect" in name or "Network" in name:
        return STATUS_TRANSPORT_ERROR
    if "HTTPStatus" in name or "HTTPError" in name:
        return STATUS_APPLICATION_ERROR
    return STATUS_OTHER_EXCEPTION


def locate_tail(attempt: AttemptRecord) -> str:
    """Which stage dominates one attempt's lateness (Phase 0.19.5 rule)."""
    stages = {
        STAGE_BEFORE_WAIT_RETURNS: attempt.wait_overshoot_ms,
        STAGE_WAIT_RETURN_TO_TASK_START: max(
            0.0, attempt.task_start_delay_ms - attempt.semaphore_wait_ms
        ),
        STAGE_SEMAPHORE_ADMISSION: attempt.semaphore_wait_ms,
    }
    return max(stages, key=lambda key: stages[key])


# --- workloads ---------------------------------------------------------------


async def trivial_task(index: int) -> bool:
    """S-S workload: no HTTP, no sleep, non-blocking."""
    await asyncio.sleep(0)
    return True


def workload_for(
    condition: str, payment: PaymentClient | None
) -> Callable[[int], Awaitable[bool]]:
    if condition == "S-S":
        return trivial_task
    if condition == "H-E":
        if payment is None:
            raise HarnessError("condition H-E requires a payment client")
        return payment.pay
    raise HarnessError(f"unknown condition: {condition}")


# --- the window runner (scheduler identical for both conditions) ------------


async def run_window(
    *,
    execution: int,
    condition: str,
    run: int,
    window: int,
    slot: int,
    workload: Callable[[int], Awaitable[bool]],
    use_semaphore: bool = True,
    target_rate_rps: float = TARGET_RATE_RPS,
    window_duration_seconds: float = WINDOW_SECONDS,
    concurrency: int = CONCURRENCY,
    fine_wait_seconds: float = FINE_WAIT_SECONDS,
    clock: Callable[[], float] = time.perf_counter,
    diagnose_loop_lag: bool = True,
    lag_sample_period_seconds: float = LOOP_LAG_PROBE_SECONDS,
) -> WindowRecord:
    """One open-loop window. Only the workload differs between conditions."""
    offsets = planned_start_offsets(target_rate_rps, window_duration_seconds)
    semaphore = asyncio.Semaphore(concurrency) if use_semaphore else None
    attempts: list[AttemptRecord] = []
    saturation = 0
    in_flight = 0

    probe_stop, probe_task = await _start_lag_probe(
        diagnose_loop_lag, period_seconds=lag_sample_period_seconds
    )
    window_monotonic_start = clock()
    window_wall_start = time.time()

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
                    execution=execution,
                    condition=condition,
                    run=run,
                    window=window,
                    slot=slot,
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
        deadline = window_monotonic_start + offset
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
        execution=execution,
        condition=condition,
        run=run,
        window=window,
        slot=slot,
        window_monotonic_start=window_monotonic_start,
        window_wall_start=window_wall_start,
        window_seconds=max(0.0, clock() - window_monotonic_start),
        attempts=sorted(attempts, key=lambda a: a.request_index),
        lag_samples=await _collect_lag(probe_stop, probe_task),
        concurrency_saturation_events=saturation,
    )
    return record


# --- interleave schedule -----------------------------------------------------


def interleave_schedule(
    windows_per_condition: int = WINDOWS_PER_CONDITION,
) -> tuple[str, ...]:
    """Deterministic interleave: S-S, H-E, H-E, S-S, repeated to fill both quotas.

    Conditions are never run as two contiguous blocks, so any drift in host
    conditions over the session is spread across both.
    """
    if windows_per_condition < 1:
        raise HarnessError("windows per condition must be positive")
    schedule: list[str] = []
    counts = {condition: 0 for condition in CONDITIONS}
    while any(counts[c] < windows_per_condition for c in CONDITIONS):
        for condition in INTERLEAVE_PATTERN:
            if counts[condition] < windows_per_condition:
                schedule.append(condition)
                counts[condition] += 1
    return tuple(schedule)


def max_consecutive_runs(schedule: Sequence[str]) -> int:
    longest = 0
    current = 0
    previous: str | None = None
    for condition in schedule:
        current = current + 1 if condition == previous else 1
        previous = condition
        longest = max(longest, current)
    return longest


# --- per-breach correlation --------------------------------------------------


def correlate_breach(
    attempt: AttemptRecord,
    samples: Sequence[LoopLagSample],
    *,
    threshold_ms: float = LAG_EVENT_THRESHOLD_MS,
    window_ms: float = CORRELATION_WINDOW_MS,
) -> dict[str, Any]:
    """Match one gate breach against the measured loop-lag samples around it.

    Correlation only. ``nearby_lag_event`` is None when the +/- window is not
    fully covered by samples: missing evidence is reported as insufficient
    coverage, never as the absence of a stall.
    """
    if not attempt.is_breach():
        raise ValueError("correlate_breach requires a gate breach")
    ordered = sorted(samples, key=lambda s: s.observed)
    breach_instant = attempt.actual_start  # the moment the late request started
    lower = breach_instant - window_ms / 1000.0
    upper = breach_instant + window_ms / 1000.0

    in_window = [s for s in ordered if lower <= s.observed <= upper]
    events_in_window = [s for s in in_window if s.is_event(threshold_ms)]

    # Treat the correlation window as covered only by adjacent observations
    # whose gap is within the predeclared tolerance. Clip each accepted interval
    # to the window; this checks internal gaps and both boundary-crossing gaps.
    # A distant sample outside either boundary cannot prove local coverage.
    window_duration = upper - lower
    covered_intervals: list[tuple[float, float]] = []
    for previous, current in zip(ordered, ordered[1:]):
        gap_ms = (current.observed - previous.observed) * 1000.0
        if gap_ms > MAX_COVERAGE_GAP_MS:
            continue

        interval_start = max(lower, previous.observed)
        interval_end = min(upper, current.observed)
        if interval_end > interval_start:
            covered_intervals.append((interval_start, interval_end))

    # Adjacent-pair intervals are monotonic and non-overlapping after clipping,
    # so their duration sum is the observed interval coverage within this window.
    total_covered = sum(end - start for start, end in covered_intervals)
    coverage_fraction = min(1.0, max(0.0, total_covered / window_duration))
    coverage_complete = total_covered >= window_duration - 1e-12

    # A detected event is evidence on its own; "no event" is only evidence of
    # absence when the whole correlation window was actually sampled.
    if events_in_window:
        nearby_lag_event: bool | None = True
    elif coverage_complete:
        nearby_lag_event = False
    else:
        nearby_lag_event = None

    nearest_event = (
        min(events_in_window, key=lambda s: abs(s.observed - breach_instant))
        if events_in_window
        else None
    )
    nearest_sample = (
        min(ordered, key=lambda s: abs(s.observed - breach_instant)) if ordered else None
    )
    overlapping = [
        s
        for s in ordered
        if s.is_event(threshold_ms)
        and s.stall_interval_overlaps(attempt.planned_start, breach_instant)
    ]

    def describe(sample: LoopLagSample) -> dict[str, Any]:
        return {
            "deadline": sample.deadline,
            "observed": sample.observed,
            "lag_ms": sample.lag_ms,
            "wall_timestamp": sample.wall_timestamp,
            "offset_ms": (sample.observed - breach_instant) * 1000.0,
        }

    return {
        "execution": attempt.execution,
        "condition": attempt.condition,
        "run": attempt.run,
        "window": attempt.window,
        "slot": attempt.slot,
        "request_index": attempt.request_index,
        "status": attempt.status,
        "planned_start": attempt.planned_start,
        "actual_start": attempt.actual_start,
        "breach_instant": breach_instant,
        "breach_instant_definition": "actual_start (the late request's real start)",
        "scheduler_lateness_ms": attempt.scheduler_lateness_ms,
        "wait_overshoot_ms": attempt.wait_overshoot_ms,
        "task_start_delay_ms": attempt.task_start_delay_ms,
        "semaphore_wait_ms": attempt.semaphore_wait_ms,
        "dominating_stage": locate_tail(attempt),
        "correlation_window_ms": window_ms,
        "lag_event_threshold_ms": threshold_ms,
        "samples_in_window": len(in_window),
        "lag_events_in_window": len(events_in_window),
        "nearby_lag_event": nearby_lag_event,
        "coverage_complete": coverage_complete,
        "coverage_fraction": coverage_fraction,
        "coverage_note": (
            "samples fully cover the correlation window"
            if coverage_complete
            else (
                "insufficient sample coverage; a detected event still counts, "
                "but no-event absence cannot be concluded"
            )
        ),
        "nearest_lag_event": describe(nearest_event) if nearest_event else None,
        "nearest_sample": describe(nearest_sample) if nearest_sample else None,
        "max_lag_in_window_ms": max(
            (s.lag_ms for s in in_window), default=None
        ),
        "lag_events_overlapping_lateness_interval": len(overlapping),
        "lag_event_overlaps_lateness_interval": bool(overlapping),
    }


def collect_breaches(
    windows: Sequence[WindowRecord],
    *,
    threshold_ms: float = LAG_EVENT_THRESHOLD_MS,
    window_ms: float = CORRELATION_WINDOW_MS,
) -> list[dict[str, Any]]:
    """Every gate breach across the experiment, correlated and timestamped."""
    breaches: list[dict[str, Any]] = []
    ordered = sorted(windows, key=lambda w: (w.execution, w.slot, w.window))
    for window in ordered:
        for attempt in window.breaches():
            entry = correlate_breach(
                attempt,
                window.lag_samples,
                threshold_ms=threshold_ms,
                window_ms=window_ms,
            )
            entry["planned_start_utc"] = window.utc(attempt.planned_start)
            entry["breach_instant_utc"] = window.utc(attempt.actual_start)
            entry["window_start_utc"] = datetime.fromtimestamp(
                window.window_wall_start, tz=timezone.utc
            ).isoformat()
            breaches.append(entry)
    return breaches


def _nearest_breach(
    observed: float, breaches: Sequence[dict[str, Any]]
) -> dict[str, Any] | None:
    """Nearest breach to one lag sample, with a signed offset (descriptive only)."""
    if not breaches:
        return None
    closest = min(breaches, key=lambda b: abs(b["breach_instant"] - observed))
    return {
        "execution": closest["execution"],
        "condition": closest["condition"],
        "run": closest["run"],
        "window": closest["window"],
        "request_index": closest["request_index"],
        "scheduler_lateness_ms": closest["scheduler_lateness_ms"],
        "offset_ms": (observed - closest["breach_instant"]) * 1000.0,
    }


def analyze_breaches(
    windows: Sequence[WindowRecord],
    *,
    threshold_ms: float = LAG_EVENT_THRESHOLD_MS,
    window_ms: float = CORRELATION_WINDOW_MS,
) -> dict[str, Any]:
    """Summarize the breach/lag correlation; correlational language only."""
    breaches = collect_breaches(windows, threshold_ms=threshold_ms, window_ms=window_ms)
    nearby = [b for b in breaches if b["nearby_lag_event"] is True]
    without = [
        b
        for b in breaches
        if b["nearby_lag_event"] is False and b["coverage_complete"]
    ]
    insufficient = [b for b in breaches if b["nearby_lag_event"] is None]
    overlapping = [
        b for b in breaches if b["lag_event_overlaps_lateness_interval"]
    ]
    stage_counts = Counter(b["dominating_stage"] for b in breaches)
    all_samples = [s for w in windows for s in w.lag_samples]
    events = [s for s in all_samples if s.is_event(threshold_ms)]
    worst = max(all_samples, key=lambda s: s.lag_ms, default=None)
    annotated = [(w, s) for w in windows for s in w.lag_samples]
    annotated.sort(key=lambda item: item[1].lag_ms, reverse=True)
    largest = [
        {
            "execution": window.execution,
            "condition": window.condition,
            "run": window.run,
            "window": window.window,
            "slot": window.slot,
            "lag_ms": sample.lag_ms,
            "observed_utc": datetime.fromtimestamp(
                sample.wall_timestamp, tz=timezone.utc
            ).isoformat(),
            "nearest_breach": _nearest_breach(sample.observed, breaches),
        }
        for window, sample in annotated[:10]
    ]
    return {
        "thresholds": {
            "gate_ms": GATE_MS,
            "breach_definition": "scheduler_lateness_ms > gate_ms",
            "lag_event_threshold_ms": threshold_ms,
            "correlation_window_ms": window_ms,
        },
        "total_breaches": len(breaches),
        "breaches_with_nearby_lag_event": len(nearby),
        "breaches_without_nearby_lag_event": len(without),
        "breaches_with_insufficient_lag_coverage": len(insufficient),
        "breaches_with_stall_interval_overlap": len(overlapping),
        "breaches_without_nearby_lag_event_detail": [
            {
                "execution": b["execution"],
                "condition": b["condition"],
                "run": b["run"],
                "window": b["window"],
                "request_index": b["request_index"],
                "scheduler_lateness_ms": b["scheduler_lateness_ms"],
                "dominating_stage": b["dominating_stage"],
                "max_lag_in_window_ms": b["max_lag_in_window_ms"],
                "nearest_sample": b["nearest_sample"],
            }
            for b in without
        ],
        "dominating_stage_counts": dict(stage_counts),
        "breaches": breaches,
        "loop_lag_series": {
            "samples": len(all_samples),
            "events_over_threshold": len(events),
            "event_windows": sum(1 for w in windows if w.lag_events()),
            "mean_ms": _mean([s.lag_ms for s in all_samples]),
            "max_ms": worst.lag_ms if worst else None,
            "max_utc": (
                datetime.fromtimestamp(worst.wall_timestamp, tz=timezone.utc).isoformat()
                if worst
                else None
            ),
            "largest_samples": largest,
        },
        "correlation_only": True,
        "causality_claimed": False,
        "note": (
            "Temporal association only. The probe samples the loop every "
            f"{LOOP_LAG_PROBE_SECONDS * 1000.0:.0f} ms, so it cannot exclude "
            "unmeasured stalls, and a nearby stall is not evidence that the "
            "stall caused the breach."
        ),
    }


def analyze_lag_event_alignment(
    windows: Sequence[WindowRecord], *, threshold_ms: float = LAG_EVENT_THRESHOLD_MS
) -> dict[str, Any]:
    """For every measured stall, which request lateness intervals it met.

    The stall -> request direction: each event's unserviced interval
    [deadline, observed] is compared with every attempt's lateness interval
    [planned_start, actual_start] in the same window, and with the sharper test
    of whether an arrival instant (planned_start) fell inside the stall at all.
    A stall that covers no arrival instant cannot delay the open-loop grid; the
    nearest-arrival gap quantifies how far each stall was from mattering.
    """
    events: list[dict[str, Any]] = []
    for window in sorted(windows, key=lambda w: (w.execution, w.slot, w.window)):
        for sample in window.lag_samples:
            if not sample.is_event(threshold_ms):
                continue
            met = [
                attempt
                for attempt in window.attempts
                if sample.stall_interval_overlaps(
                    attempt.planned_start, attempt.actual_start
                )
            ]
            lateness = [attempt.scheduler_lateness_ms for attempt in met]
            due_inside = [
                attempt
                for attempt in window.attempts
                if sample.deadline <= attempt.planned_start <= sample.observed
            ]
            if due_inside or not window.attempts:
                nearest_gap_ms = (
                    0.0 if due_inside else None
                )
            else:
                nearest_gap_ms = min(
                    min(
                        abs(attempt.planned_start - sample.deadline),
                        abs(attempt.planned_start - sample.observed),
                    )
                    for attempt in window.attempts
                ) * 1000.0
            events.append(
                {
                    "execution": window.execution,
                    "condition": window.condition,
                    "run": window.run,
                    "window": window.window,
                    "slot": window.slot,
                    "lag_ms": sample.lag_ms,
                    "observed_utc": datetime.fromtimestamp(
                        sample.wall_timestamp, tz=timezone.utc
                    ).isoformat(),
                    "lateness_intervals_met": len(met),
                    "request_indices_met": [a.request_index for a in met],
                    "max_lateness_of_met_requests_ms": max(lateness, default=None),
                    "any_met_request_breached": any(a.is_breach() for a in met),
                    "planned_starts_within_stall": len(due_inside),
                    "nearest_planned_start_gap_ms": nearest_gap_ms,
                }
            )
    met_events = [event for event in events if event["lateness_intervals_met"]]
    unmet_events = [event for event in events if not event["lateness_intervals_met"]]
    gaps = [
        event["nearest_planned_start_gap_ms"]
        for event in events
        if event["nearest_planned_start_gap_ms"] is not None
    ]
    return {
        "threshold_ms": threshold_ms,
        "events_total": len(events),
        "events_with_planned_start_inside_stall": sum(
            1 for event in events if event["planned_starts_within_stall"]
        ),
        "min_gap_to_planned_start_ms": min(gaps, default=None),
        "median_gap_to_planned_start_ms": statistics.median(gaps) if gaps else None,
        "events_meeting_a_lateness_interval": len(met_events),
        "events_meeting_no_lateness_interval": len(unmet_events),
        "max_lag_ms_meeting_interval": max(
            (event["lag_ms"] for event in met_events), default=None
        ),
        "max_lag_ms_meeting_no_interval": max(
            (event["lag_ms"] for event in unmet_events), default=None
        ),
        "max_lateness_of_any_met_request_ms": max(
            (event["max_lateness_of_met_requests_ms"] for event in met_events),
            default=None,
        ),
        "events": events,
        "note": (
            "Temporal overlap only. A stall meeting a lateness interval is a "
            "candidate contributor, not a proven cause of that request's lateness. "
            "A stall that covers no arrival instant cannot have delayed the "
            "open-loop deadline grid, but an unmeasured stall still could."
        ),
    }


# --- aggregation -------------------------------------------------------------


def summarize_condition(
    condition: str, windows: Sequence[WindowRecord]
) -> dict[str, Any]:
    attempts = [a for w in windows for a in w.attempts]
    pooled: dict[str, list[float]] = {m: [] for m in MEASURES}
    for attempt in attempts:
        for measure in MEASURES:
            pooled[measure].append(getattr(attempt, measure))
    lag_samples = [s for w in windows for s in w.lag_samples]
    breach_windows = [w for w in windows if w.breaches()]
    worst = max(attempts, key=lambda a: a.scheduler_lateness_ms, default=None)
    summary: dict[str, Any] = {
        "condition": condition,
        "label": CONDITION_LABELS[condition],
        "uses_http": condition == "H-E",
        "uses_semaphore": USES_SEMAPHORE[condition],
        "window_count": len(windows),
        "attempts": len(attempts),
        "scheduler_gate_ms": GATE_MS,
        "gate_breach_windows": len(breach_windows),
        "gate_breach_requests": sum(len(w.breaches()) for w in windows),
        "breach_details": [
            {
                "execution": w.execution,
                "run": w.run,
                "window": w.window,
                "slot": w.slot,
                "request_index": a.request_index,
                "scheduler_lateness_ms": a.scheduler_lateness_ms,
                "dominating_stage": locate_tail(a),
            }
            for w in windows
            for a in w.breaches()
        ],
        "event_loop_lag_max_ms": max((s.lag_ms for s in lag_samples), default=None),
        "lag_event_count": sum(1 for s in lag_samples if s.is_event()),
        "concurrency_saturation_events": sum(
            w.concurrency_saturation_events for w in windows
        ),
        "status_counts": status_counts(attempts),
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
    summary["worst_attempt"] = (
        worst.decomposition()
        if worst is not None and worst.is_breach()
        else (worst.decomposition() if worst else None)
    )
    return summary


# --- fail-closed validation --------------------------------------------------


def validate_window(
    record: WindowRecord,
    *,
    expected_starts: int = PLANNED_STARTS,
    require_lag_samples: bool = True,
) -> None:
    """Fail closed; never silently discard or reinterpret a bad window."""
    if len(record.attempts) != expected_starts:
        raise HarnessError(
            f"{record.condition} window {record.window}: expected "
            f"{expected_starts} attempts, got {len(record.attempts)}"
        )
    indices = [a.request_index for a in record.attempts]
    if indices != list(range(expected_starts)):
        raise HarnessError(
            f"{record.condition} window {record.window}: duplicate or missing "
            "request indices"
        )
    if record.concurrency_saturation_events:
        raise HarnessError(
            f"{record.condition} window {record.window}: unexpected concurrency "
            f"saturation ({record.concurrency_saturation_events} events)"
        )
    if require_lag_samples and not record.lag_samples:
        raise HarnessError(
            f"{record.condition} window {record.window}: missing loop-lag samples"
        )


def validate_configuration(
    *,
    target_rate_rps: float,
    concurrency: int,
    windows_per_condition: int,
) -> None:
    if target_rate_rps != TARGET_RATE_RPS:
        raise HarnessError(f"target rate must be {TARGET_RATE_RPS} RPS")
    if concurrency != CONCURRENCY:
        raise HarnessError(f"concurrency must be {CONCURRENCY}")
    if windows_per_condition < 1:
        raise HarnessError("windows per condition must be positive")
    if scheduler_gate_ms(target_rate_rps) != GATE_MS:
        raise HarnessError("scheduler gate changed; refusing to run")


def validate_payment_url(payment_url: str) -> None:
    """Keep this fault-injection experiment confined to a local payment service."""
    try:
        parsed = urlsplit(payment_url)
        port = parsed.port
    except (TypeError, ValueError) as exc:
        raise HarnessError("payment URL must be a valid loopback HTTP URL") from exc
    host = (parsed.hostname or "").lower()
    if (
        parsed.scheme != "http"
        or host not in {"127.0.0.1", "localhost", "::1"}
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or (port is not None and not 1 <= port <= 65535)
    ):
        raise HarnessError(
            "payment URL must be plain HTTP to loopback (localhost, "
            "127.0.0.1, or ::1), without credentials, path, query, or fragment"
        )


def validate_unchanged_production_parameters() -> dict[str, Any]:
    """Prove the frozen production constants this harness depends on."""
    if FINE_WAIT_SECONDS != 0.02:
        raise HarnessError(f"fine wait changed: {FINE_WAIT_SECONDS}")
    if scheduler_gate_ms(TARGET_RATE_RPS) != 6.25:
        raise HarnessError("scheduler gate changed")
    if TARGET_RATE_RPS != 16.0:
        raise HarnessError("target rate changed")
    return {
        "fine_wait_ms": FINE_WAIT_SECONDS * 1000.0,
        "scheduler_gate_ms": GATE_MS,
        "target_rate_rps": TARGET_RATE_RPS,
        "concurrency": CONCURRENCY,
        "planned_starts_per_window": PLANNED_STARTS,
        "scheduler": "unmodified wait_until_deadline for both conditions",
        "detector": "not invoked; detector inputs/model untouched",
        "payment_behavior": "unmodified payment service, 50% injected errors only",
    }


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


# --- environment and artifacts ----------------------------------------------


def environment_info(payment_url: str = PAYMENT_URL) -> dict[str, Any]:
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
    try:
        load_average = list(os.getloadavg())
    except (OSError, AttributeError):  # pragma: no cover - platform dependent
        load_average = None
    return {
        "os": f"{platform.system()} {platform.release()} {platform.machine()}",
        "python_version": platform.python_version(),
        "event_loop": type(asyncio.new_event_loop()).__name__,
        "cpu_count": os.cpu_count(),
        "load_average_at_start": load_average,
        "httpx_version": httpx_version,
        "uvicorn_version": uvicorn_version,
        "docker_used": False,
        "payment_service_runtime": f"separate uvicorn process at {payment_url}",
        "processor": platform.processor() or "unknown",
        "loop_lag_sample_period_ms": LOOP_LAG_PROBE_SECONDS * 1000.0,
        "note": (
            "Single Linux sandbox, loopback HTTP only. Results are not "
            "generalizable to other operating systems or to real network paths."
        ),
    }


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def source_hash(module: Any) -> str | None:
    """SHA-256 of a module's source file, so the exact scheduler is recorded."""
    path = getattr(module, "__file__", None)
    if not path:
        return None
    return sha256_file(Path(path))


def artifact_record(path: Path) -> dict[str, Any]:
    return {
        "path": str(path),
        "bytes": path.stat().st_size,
        "sha256": sha256_file(path),
    }


# --- experiment driver -------------------------------------------------------


def expected_raw_paths(
    output_dir: Path, conditions: Sequence[str], execution_index: int
) -> list[Path]:
    """Raw layout: <output_dir>/exec-NN/<condition>/<artifact>.jsonl."""
    root = output_dir / f"exec-{execution_index:02d}"
    paths: list[Path] = []
    for condition in conditions:
        paths.append(root / condition / f"run-{RUN_INDEX:02d}.jsonl")
        paths.append(root / condition / f"attempts-{RUN_INDEX:02d}.jsonl")
        paths.append(root / condition / f"lag-samples-{RUN_INDEX:02d}.jsonl")
    return paths


def _default_client_factory() -> Any:
    import httpx

    return httpx.AsyncClient(timeout=30.0)


async def run_execution(
    *,
    output_dir: Path,
    execution_index: int,
    windows_per_condition: int = WINDOWS_PER_CONDITION,
    payment_url: str = PAYMENT_URL,
    client_factory: Callable[[], Any] | None = None,
    progress: Callable[[str], None] = lambda message: None,
) -> tuple[dict[str, Any], list[WindowRecord]]:
    """One complete execution of the predeclared interleaved block.

    Requires the payment service for H-E windows. Writes raw per-window,
    per-attempt and per-lag-sample JSONL under ``output_dir/exec-NN`` and
    returns this execution's report plus its windows for pooled analysis.
    """
    validate_payment_url(payment_url)
    validate_configuration(
        target_rate_rps=TARGET_RATE_RPS,
        concurrency=CONCURRENCY,
        windows_per_condition=windows_per_condition,
    )
    unchanged = validate_unchanged_production_parameters()
    schedule = interleave_schedule(windows_per_condition)
    raw_paths = expected_raw_paths(output_dir, CONDITIONS, execution_index)
    for path in raw_paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        ensure_absent_output(path)

    factory = client_factory or _default_client_factory
    client = factory()
    payment = PaymentClient(client, payment_url)
    fault_evidence: dict[str, Any] = {}
    try:
        await payment.healthz()
        initial = await payment.read_fault_config()
        validate_fault_state(initial, (0.0, 0.0), stage="preflight")
    except BaseException:
        # Preflight has not taken ownership of fault state: close the client,
        # but never issue a reset that could mutate an existing/shared target.
        aclose = getattr(client, "aclose", None)
        if aclose is not None:
            try:
                await aclose()
            except Exception:
                pass
        raise
    fault_evidence["preflight"] = list(initial)

    windows: list[WindowRecord] = []
    window_index = {condition: 0 for condition in CONDITIONS}
    try:
        for slot, condition in enumerate(schedule, start=1):
            faults = CONDITION_FAULTS[condition]
            if condition == "H-E":
                await payment.configure_faults(*faults)
                validate_fault_state(
                    await payment.read_fault_config(),
                    faults,
                    stage=f"before {condition} slot {slot}",
                )
            workload = workload_for(condition, payment if condition == "H-E" else None)
            window_index[condition] += 1
            with quiesced_gc(True):
                record = await run_window(
                    execution=execution_index,
                    condition=condition,
                    run=RUN_INDEX,
                    window=window_index[condition],
                    slot=slot,
                    workload=workload,
                    use_semaphore=USES_SEMAPHORE[condition],
                )
            validate_window(record)
            windows.append(record)
            window_path = (
                output_dir
                / f"exec-{execution_index:02d}"
                / condition
                / f"run-{RUN_INDEX:02d}.jsonl"
            )
            with window_path.open("a", encoding="utf-8") as sink:
                sink.write(json.dumps(record.row()) + "\n")
            attempts_path = (
                output_dir
                / f"exec-{execution_index:02d}"
                / condition
                / f"attempts-{RUN_INDEX:02d}.jsonl"
            )
            with attempts_path.open("a", encoding="utf-8") as sink:
                for attempt in record.attempts:
                    sink.write(
                        json.dumps(
                            attempt.row(
                                planned_start_utc=record.utc(attempt.planned_start),
                                actual_start_utc=record.utc(attempt.actual_start),
                            )
                        )
                        + "\n"
                    )
            lag_path = (
                output_dir
                / f"exec-{execution_index:02d}"
                / condition
                / f"lag-samples-{RUN_INDEX:02d}.jsonl"
            )
            with lag_path.open("a", encoding="utf-8") as sink:
                for sample in record.lag_samples:
                    sink.write(
                        json.dumps(
                            {
                                "execution": execution_index,
                                "condition": condition,
                                "run": RUN_INDEX,
                                "window": record.window,
                                "slot": slot,
                                **sample.row(),
                            }
                        )
                        + "\n"
                    )
            if condition == "H-E":
                await payment.configure_faults(0.0, 0.0)
                validate_fault_state(
                    await payment.read_fault_config(),
                    (0.0, 0.0),
                    stage=f"after {condition} slot {slot}",
                )
            progress(
                f"exec {execution_index} slot {slot:02d}/{len(schedule)} {condition} "
                f"window {record.window:02d}/{windows_per_condition}: "
                f"max_lateness_ms="
                f"{max(record.series('scheduler_lateness_ms'), default=0.0):.3f} "
                f"lag_events={len(record.lag_events())} "
                f"breaches={len(record.breaches())}"
            )
    finally:
        try:
            await payment.configure_faults(0.0, 0.0)
            final = await payment.read_fault_config()
            fault_evidence["final"] = list(final)
            validate_fault_reset(final)
        finally:
            aclose = getattr(client, "aclose", None)
            if aclose is not None:
                await aclose()

    breaches = analyze_breaches(windows)
    summaries = {
        condition: summarize_condition(
            condition, [w for w in windows if w.condition == condition]
        )
        for condition in CONDITIONS
    }
    harness_hash = sha256_file(Path(__file__).resolve())
    execution_report: dict[str, Any] = {
        "execution": execution_index,
        "harness": {
            "path": str(Path(__file__).resolve()),
            "sha256": harness_hash,
        },
        "configuration": {
            "execution": execution_index,
            "target_rate_rps": TARGET_RATE_RPS,
            "window_seconds": WINDOW_SECONDS,
            "planned_starts_per_window": PLANNED_STARTS,
            "concurrency": CONCURRENCY,
            "windows_per_condition": windows_per_condition,
            "conditions": list(CONDITIONS),
            "interleave_schedule": list(schedule),
            "max_consecutive_same_condition": max_consecutive_runs(schedule),
            "gc_quiescing": True,
            "loop_lag_diagnostics": True,
            "loop_lag_sample_period_ms": LOOP_LAG_PROBE_SECONDS * 1000.0,
            "lag_event_threshold_ms": LAG_EVENT_THRESHOLD_MS,
            "correlation_window_ms": CORRELATION_WINDOW_MS,
            "scheduler_gate_ms": GATE_MS,
            "fine_wait_ms": FINE_WAIT_SECONDS * 1000.0,
            "scheduler_tail_diagnostics": True,
            "detector_evaluated": False,
        },
        "inventory": {
            "conditions": list(CONDITIONS),
            "slots": len(schedule),
            "windows": len(windows),
            "attempts": sum(len(w.attempts) for w in windows),
            "lag_samples": sum(len(w.lag_samples) for w in windows),
        },
        "fault_evidence": fault_evidence,
        "conditions": summaries,
        "breach_correlation": breaches,
        "lag_event_alignment": analyze_lag_event_alignment(windows),
        "per_window": [
            w.row() for w in sorted(windows, key=lambda w: (w.slot, w.window))
        ],
        "artifacts": {
            "raw_telemetry": [artifact_record(path) for path in raw_paths],
        },
    }
    execution_report["integrity_checks"] = integrity_checks(
        windows=windows,
        per_window_rows=execution_report["per_window"],
        breach_analysis=breaches,
        windows_per_condition=windows_per_condition,
        executions=1,
        executions_meta=[
            {
                "execution": execution_index,
                "harness_sha256": harness_hash,
                "configuration": execution_report["configuration"],
            }
        ],
        fault_evidence={f"exec-{execution_index:02d}": fault_evidence},
        unchanged=unchanged,
    )
    return execution_report, windows


async def run_experiment(
    *,
    output_dir: Path,
    executions: int = EXECUTIONS_PREDECLARED,
    windows_per_condition: int = WINDOWS_PER_CONDITION,
    payment_url: str = PAYMENT_URL,
    client_factory: Callable[[], Any] | None = None,
    code_commit: str | None = None,
    progress: Callable[[str], None] = lambda message: None,
) -> dict[str, Any]:
    """Run ``executions`` identical blocks; every execution is reported in full."""
    if type(executions) is not int or executions < 1:
        raise HarnessError("executions must be a positive integer")
    validate_configuration(
        target_rate_rps=TARGET_RATE_RPS,
        concurrency=CONCURRENCY,
        windows_per_condition=windows_per_condition,
    )
    unchanged = validate_unchanged_production_parameters()
    schedule = interleave_schedule(windows_per_condition)
    for index in range(1, executions + 1):
        for path in expected_raw_paths(output_dir, CONDITIONS, index):
            ensure_absent_output(path)

    execution_reports: list[dict[str, Any]] = []
    all_windows: list[WindowRecord] = []
    for index in range(1, executions + 1):
        progress(f"execution {index}/{executions} starting")
        report, windows = await run_execution(
            output_dir=output_dir,
            execution_index=index,
            windows_per_condition=windows_per_condition,
            payment_url=payment_url,
            client_factory=client_factory,
            progress=progress,
        )
        execution_reports.append(report)
        all_windows.extend(windows)

    pooled_breaches = analyze_breaches(all_windows)
    report = {
        "phase": "0.19.6",
        "objective": (
            "Correlate each rare 16 RPS scheduler gate breach with the measured "
            "event-loop lag samples around it; do not modify production behavior."
        ),
        "code_commit": code_commit,
        "harness": {
            "path": str(Path(__file__).resolve()),
            "sha256": sha256_file(Path(__file__).resolve()),
        },
        "scheduler_module": {
            "path": "scripts/run_rate_preserved_fault_campaign.py",
            "sha256": source_hash(sys.modules[wait_until_deadline.__module__]),
        },
        "unchanged_production_parameters": unchanged,
        "configuration": {
            "target_rate_rps": TARGET_RATE_RPS,
            "window_seconds": WINDOW_SECONDS,
            "planned_starts_per_window": PLANNED_STARTS,
            "concurrency": CONCURRENCY,
            "windows_per_condition": windows_per_condition,
            "executions": executions,
            "executions_predeclared": executions,
            "execution_note": (
                "The identical predeclared block is executed more than once "
                "because the breach event is rare; every execution is reported in "
                "full, the count is fixed before the first execution runs, and no "
                "execution, window, or outlier is discarded."
            ),
            "conditions": list(CONDITIONS),
            "condition_labels": CONDITION_LABELS,
            "condition_faults": {
                key: list(value) for key, value in CONDITION_FAULTS.items()
            },
            "interleave_pattern": list(INTERLEAVE_PATTERN),
            "interleave_schedule": list(schedule),
            "max_consecutive_same_condition": max_consecutive_runs(schedule),
            "gc_quiescing": True,
            "loop_lag_diagnostics": True,
            "loop_lag_sample_period_ms": LOOP_LAG_PROBE_SECONDS * 1000.0,
            "lag_event_threshold_ms": LAG_EVENT_THRESHOLD_MS,
            "correlation_window_ms": CORRELATION_WINDOW_MS,
            "scheduler_gate_ms": GATE_MS,
            "fine_wait_ms": FINE_WAIT_SECONDS * 1000.0,
            "scheduler_tail_diagnostics": True,
            "detector_evaluated": False,
        },
        "environment": environment_info(payment_url),
        "inventory": {
            "conditions": list(CONDITIONS),
            "executions": executions,
            "slots_per_execution": len(schedule),
            "windows": len(all_windows),
            "attempts": sum(len(w.attempts) for w in all_windows),
            "lag_samples": sum(len(w.lag_samples) for w in all_windows),
        },
        "executions": execution_reports,
        "breach_correlation_pooled": pooled_breaches,
        "lag_event_alignment_pooled": analyze_lag_event_alignment(all_windows),
        "artifacts": {
            "raw_telemetry": [
                record
                for execution in execution_reports
                for record in execution["artifacts"]["raw_telemetry"]
            ],
        },
    }
    report["integrity_checks_pooled"] = integrity_checks(
        windows=all_windows,
        per_window_rows=[
            row for execution in execution_reports for row in execution["per_window"]
        ],
        breach_analysis=pooled_breaches,
        windows_per_condition=windows_per_condition,
        executions=executions,
        executions_meta=[
            {
                "execution": execution["execution"],
                "harness_sha256": execution["harness"]["sha256"],
                "configuration": execution["configuration"],
            }
            for execution in execution_reports
        ],
        fault_evidence={
            f"exec-{execution['execution']:02d}": execution["fault_evidence"]
            for execution in execution_reports
        },
        unchanged=unchanged,
    )
    return report


def executions_with_all_planned_windows(
    windows: Sequence[WindowRecord], windows_per_condition: int
) -> int:
    """Count executions that recorded every planned window, per condition."""
    complete = 0
    for index in sorted({w.execution for w in windows}):
        subset = [w for w in windows if w.execution == index]
        if len(subset) != windows_per_condition * len(CONDITIONS):
            continue
        if all(
            sum(1 for w in subset if w.condition == condition)
            == windows_per_condition
            for condition in CONDITIONS
        ):
            complete += 1
    return complete


def integrity_checks(
    *,
    windows: Sequence[WindowRecord],
    per_window_rows: Sequence[dict[str, Any]],
    breach_analysis: dict[str, Any],
    windows_per_condition: int,
    executions: int,
    executions_meta: Sequence[dict[str, Any]],
    fault_evidence: dict[str, Any],
    unchanged: dict[str, Any],
) -> dict[str, Any]:
    """Fail-closed integrity summary computed from the recorded windows."""
    attempts = [a for w in windows for a in w.attempts]
    lag_samples = [s for w in windows for s in w.lag_samples]
    keys = [(w.execution, w.condition, w.run, w.window) for w in windows]
    slot_keys = [(w.execution, w.slot) for w in windows]
    expected_windows = windows_per_condition * len(CONDITIONS) * executions
    harness_hashes = {meta["harness_sha256"] for meta in executions_meta}
    configuration_identities = {
        json.dumps(
            {key: meta["configuration"][key] for key in CONFIG_IDENTITY_KEYS},
            sort_keys=True,
        )
        for meta in executions_meta
    }
    fault_states = {
        label: {
            "preflight": state.get("preflight"),
            "final": state.get("final"),
        }
        for label, state in fault_evidence.items()
    }
    return {
        "executions": executions,
        "windows_expected": expected_windows,
        "windows_recorded": len(windows),
        "attempts_recorded": len(attempts),
        "attempts_expected": expected_windows * PLANNED_STARTS,
        "duplicate_window_keys": len(keys) - len(set(keys)),
        "duplicate_slot_keys": len(slot_keys) - len(set(slot_keys)),
        "windows_with_all_planned_attempts": sum(
            1 for w in windows if len(w.attempts) == PLANNED_STARTS
        ),
        "concurrency_recorded_everywhere": all(
            row["concurrency"] == CONCURRENCY for row in per_window_rows
        ),
        "planned_starts_recorded_everywhere": all(
            row["planned_request_starts"] == PLANNED_STARTS
            for row in per_window_rows
        ),
        "gate_recorded_everywhere_ms": GATE_MS,
        "unexpected_saturation_events": sum(
            w.concurrency_saturation_events for w in windows
        ),
        "lag_samples_recorded": len(lag_samples),
        "windows_with_lag_samples": sum(1 for w in windows if w.lag_samples),
        "windows_with_lag_event": sum(1 for w in windows if w.lag_events()),
        "breaches_total": breach_analysis["total_breaches"],
        "breaches_with_nearby_lag_event": breach_analysis[
            "breaches_with_nearby_lag_event"
        ],
        "breaches_without_nearby_lag_event": breach_analysis[
            "breaches_without_nearby_lag_event"
        ],
        "breaches_with_insufficient_lag_coverage": breach_analysis[
            "breaches_with_insufficient_lag_coverage"
        ],
        "breaches_with_stall_interval_overlap": breach_analysis[
            "breaches_with_stall_interval_overlap"
        ],
        "fault_states": fault_states,
        "fault_states_all_clean": all(
            state["preflight"] == [0.0, 0.0] and state["final"] == [0.0, 0.0]
            for state in fault_states.values()
        ),
        "unchanged_production_parameters_gate_ms": unchanged["scheduler_gate_ms"],
        "executions_reported": executions,
        "executions_with_all_planned_windows": (
            executions_with_all_planned_windows(windows, windows_per_condition)
        ),
        "all_executions_same_harness": len(harness_hashes) == 1,
        "all_executions_same_configuration": len(configuration_identities) == 1,
        "windows_discarded_within_reported_executions": 0,
        "outliers_removed": 0,
        "detector_evaluations": 0,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data/telemetry/phase-0.19.6-event-loop"),
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=Path("data/telemetry/training/phase-0.19.6-event-loop/correlation.json"),
    )
    parser.add_argument(
        "--windows-per-condition", type=int, default=WINDOWS_PER_CONDITION
    )
    parser.add_argument(
        "--executions",
        type=int,
        default=EXECUTIONS_PREDECLARED,
        help="executions of the identical predeclared block, all reported",
    )
    parser.add_argument("--payment-url", default=PAYMENT_URL)
    parser.add_argument("--code-commit", default=None)
    args = parser.parse_args(argv)

    try:
        ensure_absent_output(args.report)
        for index in range(1, args.executions + 1):
            for path in expected_raw_paths(args.output_dir, CONDITIONS, index):
                ensure_absent_output(path)
        report = asyncio.run(
            run_experiment(
                output_dir=args.output_dir,
                executions=args.executions,
                windows_per_condition=args.windows_per_condition,
                payment_url=args.payment_url,
                code_commit=args.code_commit,
                progress=print,
            )
        )
    except FaultResetError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (HarnessError, CampaignError) as exc:
        print(f"Phase 0.19.6 experiment stopped: {exc}", file=sys.stderr)
        return 1

    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    pooled = report["breach_correlation_pooled"]
    print(
        json.dumps(
            {
                "executions": report["inventory"]["executions"],
                "windows": report["inventory"]["windows"],
                "attempts": report["inventory"]["attempts"],
                "total_breaches": pooled["total_breaches"],
                "nearby_lag_event": pooled["breaches_with_nearby_lag_event"],
                "without_nearby_lag_event": pooled[
                    "breaches_without_nearby_lag_event"
                ],
                "insufficient_coverage": pooled[
                    "breaches_with_insufficient_lag_coverage"
                ],
                "lag_events_total": report["lag_event_alignment_pooled"][
                    "events_total"
                ],
                "lag_events_meeting_a_lateness_interval": report[
                    "lag_event_alignment_pooled"
                ]["events_meeting_a_lateness_interval"],
            },
            indent=2,
        )
    )
    return 0


# --- focused tests (no live payment service required) ------------------------


def _attempt(**overrides: Any) -> AttemptRecord:
    base: dict[str, Any] = dict(
        execution=1,
        condition="S-S",
        run=RUN_INDEX,
        window=1,
        slot=1,
        request_index=0,
        planned_start=10.0,
        wait_return=10.0,
        task_created_at=10.0,
        semaphore_wait_start=10.0,
        semaphore_acquired_at=10.0,
        actual_start=10.0,
        request_start=10.0,
        response_or_error_time=10.0,
        completed_at=10.0,
        status=STATUS_SUCCESS,
    )
    base.update(overrides)
    return AttemptRecord(**base)


def _sample(
    observed: float,
    lag_ms: float = 0.05,
    *,
    deadline: float | None = None,
    wall_timestamp: float = 0.0,
) -> LoopLagSample:
    deadline = observed - lag_ms / 1000.0 if deadline is None else deadline
    return LoopLagSample(
        deadline=deadline,
        observed=observed,
        lag_ms=max(0.0, (observed - deadline) * 1000.0),
        wall_timestamp=wall_timestamp,
    )


def _window(
    *,
    execution: int = 1,
    condition: str = "S-S",
    window: int = 1,
    slot: int = 1,
    attempts: Sequence[AttemptRecord] = (),
    lag_samples: Sequence[LoopLagSample] = (),
    window_monotonic_start: float = 0.0,
    window_wall_start: float = 1_700_000_000.0,
) -> WindowRecord:
    return WindowRecord(
        execution=execution,
        condition=condition,
        run=RUN_INDEX,
        window=window,
        slot=slot,
        window_monotonic_start=window_monotonic_start,
        window_wall_start=window_wall_start,
        window_seconds=WINDOW_SECONDS,
        attempts=list(attempts),
        lag_samples=list(lag_samples),
        concurrency_saturation_events=0,
    )


def test_production_parameters_are_unchanged():
    assert TARGET_RATE_RPS == 16.0
    assert WINDOW_SECONDS == 5.0
    assert CONCURRENCY == 64
    assert GATE_MS == pytest.approx(6.25)
    assert PLANNED_STARTS == 80
    assert FINE_WAIT_SECONDS == 0.02
    assert CONDITIONS == ("S-S", "H-E")
    assert WINDOWS_PER_CONDITION == 12
    assert EXECUTIONS_PREDECLARED == 2


def test_interleave_schedule_is_deterministic_and_balanced():
    schedule = interleave_schedule(12)
    assert schedule[:4] == ("S-S", "H-E", "H-E", "S-S")
    assert len(schedule) == 24
    assert schedule.count("S-S") == 12
    assert schedule.count("H-E") == 12
    # Conditions are genuinely interleaved, never one contiguous block.
    assert max_consecutive_runs(schedule) == 2
    assert schedule == interleave_schedule(12)  # deterministic
    with pytest.raises(HarnessError):
        interleave_schedule(0)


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


def test_breach_predicate_is_strictly_over_the_gate():
    assert not _attempt(actual_start=10.0 + 0.006250).is_breach()
    assert _attempt(actual_start=10.0 + 0.006251).is_breach()


def test_locate_tail_matches_phase_0195_stage_labels():
    pre_wait = _attempt(
        planned_start=10.0,
        wait_return=10.008,
        task_created_at=10.0081,
        semaphore_wait_start=10.0081,
        semaphore_acquired_at=10.0082,
        actual_start=10.0085,
    )
    assert locate_tail(pre_wait) == STAGE_BEFORE_WAIT_RETURNS
    dispatch = _attempt(
        planned_start=10.0,
        wait_return=10.0005,
        task_created_at=10.0006,
        semaphore_wait_start=10.0006,
        semaphore_acquired_at=10.0007,
        actual_start=10.008,
    )
    assert locate_tail(dispatch) == STAGE_WAIT_RETURN_TO_TASK_START
    admission = _attempt(
        planned_start=10.0,
        wait_return=10.0005,
        task_created_at=10.0006,
        semaphore_wait_start=10.0006,
        semaphore_acquired_at=10.009,
        actual_start=10.0091,
    )
    assert locate_tail(admission) == STAGE_SEMAPHORE_ADMISSION


def test_lag_sample_derives_lag_and_floors_negative_noise():
    sample = _sample(10.005, 4.0)
    assert sample.lag_ms == pytest.approx(4.0)
    assert sample.is_event()
    floored = _sample(10.0, -1.0, deadline=10.001)
    assert floored.lag_ms == 0.0
    assert not floored.is_event()


def test_lag_event_threshold_is_strict():
    at_threshold = LoopLagSample(
        deadline=9.997, observed=10.0, lag_ms=3.0, wall_timestamp=0.0
    )
    above_threshold = LoopLagSample(
        deadline=9.997, observed=10.0, lag_ms=3.0001, wall_timestamp=0.0
    )
    assert not at_threshold.is_event(LAG_EVENT_THRESHOLD_MS)
    assert above_threshold.is_event(LAG_EVENT_THRESHOLD_MS)
    assert not at_threshold.is_event()  # predeclared threshold applies by default


def test_stall_interval_overlap_requires_meeting_the_interval():
    overlapping = _sample(10.005, 5.0)  # unserviced [9.995, 10.005]
    assert overlapping.stall_interval_overlaps(9.999, 10.004)
    disjoint = _sample(10.050, 5.0)  # unserviced [10.045, 10.050]
    assert not disjoint.stall_interval_overlaps(9.999, 10.004)


def test_timestamped_probe_records_ordered_samples_with_deadlines():
    async def scenario() -> list[LoopLagSample]:
        stop = asyncio.Event()
        task = asyncio.ensure_future(probe_event_loop_lag_samples(stop))
        await asyncio.sleep(0.12)
        stop.set()
        return await task

    samples = asyncio.run(scenario())
    assert len(samples) >= 5
    deadlines = [s.deadline for s in samples]
    observed = [s.observed for s in samples]
    assert deadlines == sorted(deadlines)
    assert observed == sorted(observed)
    assert all(s.observed >= s.deadline for s in samples)
    assert all(s.lag_ms >= 0.0 for s in samples)
    assert all(
        s.lag_ms == pytest.approx((s.observed - s.deadline) * 1000.0, abs=1e-9)
        for s in samples
    )
    # Deadlines advance on the reused 5 ms cadence.
    steps = [b - a for a, b in zip(deadlines, deadlines[1:])]
    assert all(step == pytest.approx(LOOP_LAG_PROBE_SECONDS) for step in steps)
    assert all(s.wall_timestamp > 0.0 for s in samples)


def test_upgraded_probe_is_compatible_with_reused_reference_probe():
    """The upgrade preserves the reference probe's lag definition and cadence."""

    async def scenario() -> tuple[list[float], list[LoopLagSample]]:
        reference_stop = asyncio.Event()
        reference_task = asyncio.ensure_future(
            _probe_event_loop_lag(reference_stop)
        )
        await asyncio.sleep(0.1)
        reference_stop.set()
        reference = await reference_task

        upgraded_stop = asyncio.Event()
        upgraded_task = asyncio.ensure_future(
            probe_event_loop_lag_samples(upgraded_stop)
        )
        await asyncio.sleep(0.1)
        upgraded_stop.set()
        upgraded = await upgraded_task
        return reference, upgraded

    reference, upgraded = asyncio.run(scenario())
    assert reference and upgraded
    assert all(lag >= 0.0 for lag in reference)
    assert all(sample.lag_ms >= 0.0 for sample in upgraded)
    ratio = len(upgraded) / len(reference)
    assert 0.5 <= ratio <= 2.0


def _bracketing_samples(start: float = 9.998, count: int = 14) -> list[LoopLagSample]:
    """A 2 ms sample grid spanning past both edges of a +/-10 ms window."""
    return [_sample(start + 0.002 * i) for i in range(count)]


def test_correlate_breach_finds_nearby_lag_event():
    breach = _attempt(planned_start=10.0, actual_start=10.010)
    samples = _bracketing_samples()
    samples.append(_sample(10.014, 4.5))  # event 4 ms after the breach instant
    result = correlate_breach(breach, samples)
    assert result["nearby_lag_event"] is True
    assert result["coverage_complete"] is True
    assert result["coverage_fraction"] == pytest.approx(1.0)
    assert result["lag_events_in_window"] == 1
    assert result["nearest_lag_event"]["lag_ms"] == pytest.approx(4.5)
    assert result["nearest_lag_event"]["offset_ms"] == pytest.approx(4.0)


def test_correlate_breach_reports_no_nearby_event_with_complete_coverage():
    breach = _attempt(planned_start=10.0, actual_start=10.010)
    result = correlate_breach(breach, _bracketing_samples())
    assert result["nearby_lag_event"] is False
    assert result["coverage_complete"] is True
    assert result["lag_events_in_window"] == 0
    assert result["nearest_lag_event"] is None
    assert result["nearest_sample"] is not None
    assert result["nearest_sample"]["lag_ms"] < LAG_EVENT_THRESHOLD_MS


def test_correlate_breach_flags_insufficient_coverage():
    breach = _attempt(planned_start=10.0, actual_start=10.055)
    # Window is [10.045, 10.065]; sampling stops at 10.058.
    samples = [_sample(10.040 + 0.002 * i) for i in range(10)]
    result = correlate_breach(breach, samples)
    assert result["coverage_complete"] is False
    assert result["nearby_lag_event"] is None
    assert 0.0 < result["coverage_fraction"] < 1.0
    assert "insufficient" in result["coverage_note"]


def test_correlate_breach_reports_event_even_under_partial_coverage():
    breach = _attempt(planned_start=10.0, actual_start=10.055)
    samples = [_sample(10.040 + 0.002 * i) for i in range(10)]
    samples.append(_sample(10.050, 8.0))  # inside the window, late half
    result = correlate_breach(breach, samples)
    assert result["coverage_complete"] is False
    assert result["lag_events_in_window"] == 1
    assert result["nearby_lag_event"] is True


def test_correlate_breach_ignores_events_outside_the_window():
    breach = _attempt(planned_start=10.0, actual_start=10.010)
    samples = _bracketing_samples()
    samples.append(_sample(10.040, 9.0))  # 30 ms after the breach instant
    result = correlate_breach(breach, samples)
    assert result["lag_events_in_window"] == 0
    assert result["nearby_lag_event"] is False
    assert result["nearest_lag_event"] is None


def test_correlate_breach_detects_stall_interval_overlap():
    breach = _attempt(planned_start=10.0, actual_start=10.020)
    samples = [
        _sample(10.005, 0.02),
        # Unserviced [10.006, 10.020]: overlaps the lateness interval.
        LoopLagSample(deadline=10.006, observed=10.020, lag_ms=14.0, wall_timestamp=0.0),
        _sample(10.035, 0.02),
    ]
    result = correlate_breach(breach, samples)
    assert result["lag_event_overlaps_lateness_interval"] is True
    assert result["lag_events_overlapping_lateness_interval"] == 1


def test_correlate_breach_rejects_non_breaches():
    with pytest.raises(ValueError):
        correlate_breach(_attempt(), [])


def test_correlate_breach_sparse_internal_gap_reports_incomplete_coverage():
    """Samples bracket the window but have a large internal gap spanning it.

    This proves that endpoint bracketing alone is insufficient: the coverage
    algorithm must detect internal gaps and report incomplete coverage.
    """
    breach = _attempt(planned_start=10.0, actual_start=10.010)
    # Window is [10.000, 10.020]
    # Samples before and after the window, but with a large gap inside
    samples = [
        _sample(9.995),   # before lower boundary
        _sample(9.998),   # before lower boundary
        _sample(10.001),  # inside window, early edge
        # Large gap: no samples from 10.001 to 10.019 (18ms gap > MAX_COVERAGE_GAP_MS)
        _sample(10.019),  # inside window, late edge
        _sample(10.022),  # after upper boundary
        _sample(10.025),  # after upper boundary
    ]
    result = correlate_breach(breach, samples)
    # Coverage is incomplete due to the internal gap
    assert result["coverage_complete"] is False
    # No event observed, but coverage is incomplete, so nearby_lag_event is None
    assert result["nearby_lag_event"] is None
    # Coverage fraction should be conservative (< 1.0)
    assert result["coverage_fraction"] < 1.0
    assert "insufficient" in result["coverage_note"]


def test_correlate_breach_dense_sampling_reports_complete_negative():
    """Samples densely cover the window with no qualifying event.

    This proves that when coverage is genuinely complete (no large gaps),
    the algorithm can confidently report no nearby event.
    """
    breach = _attempt(planned_start=10.0, actual_start=10.010)
    # Window is [10.000, 10.020]
    # Dense sampling at 2ms intervals (well within MAX_COVERAGE_GAP_MS=10ms)
    samples = [
        _sample(9.998),   # before lower boundary
        _sample(10.000),  # at lower boundary
        _sample(10.002),  # inside window
        _sample(10.004),  # inside window
        _sample(10.006),  # inside window
        _sample(10.008),  # inside window
        _sample(10.010),  # at breach instant
        _sample(10.012),  # inside window
        _sample(10.014),  # inside window
        _sample(10.016),  # inside window
        _sample(10.018),  # inside window
        _sample(10.020),  # at upper boundary
        _sample(10.022),  # after upper boundary
    ]
    result = correlate_breach(breach, samples)
    # Coverage is complete: bracketed + all gaps < MAX_COVERAGE_GAP_MS
    assert result["coverage_complete"] is True
    # No event observed and coverage is complete, so nearby_lag_event is False
    assert result["nearby_lag_event"] is False
    assert result["coverage_fraction"] == pytest.approx(1.0)
    assert result["lag_events_in_window"] == 0


def test_correlate_breach_positive_event_with_partial_coverage():
    """A qualifying event is observed inside the window, but coverage is incomplete.

    This proves that an observed event still counts even when other portions
    of the window are undersampled, but coverage_complete remains False.
    """
    breach = _attempt(planned_start=10.0, actual_start=10.010)
    # Window is [10.000, 10.020]
    samples = [
        _sample(9.998),   # before lower boundary
        _sample(10.001),  # inside window, early edge
        # Gap from 10.001 to 10.013 (12ms > MAX_COVERAGE_GAP_MS=10ms)
        _sample(10.013, 5.0),  # event inside window (lag_ms > threshold)
        _sample(10.019),  # inside window, late edge
        _sample(10.022),  # after upper boundary
    ]
    result = correlate_breach(breach, samples)
    # Event is observed, so nearby_lag_event is True
    assert result["nearby_lag_event"] is True
    assert result["lag_events_in_window"] == 1
    # But coverage is incomplete due to the gap
    assert result["coverage_complete"] is False
    assert "insufficient" in result["coverage_note"]


def test_correlate_breach_distant_outer_samples_do_not_certify_boundary_coverage():
    """Far-away outside samples cannot hide gaps at both correlation boundaries."""
    breach = _attempt(planned_start=10.0, actual_start=10.010)
    # Correlation window is [10.000, 10.020]. Interior samples are dense, but
    # outer samples sit 22 ms away from the nearest in-window sample on each side.
    samples = [
        _sample(9.980),
        _sample(10.002),
        _sample(10.004),
        _sample(10.006),
        _sample(10.008),
        _sample(10.010),
        _sample(10.012),
        _sample(10.014),
        _sample(10.016),
        _sample(10.018),
        _sample(10.040),
    ]
    result = correlate_breach(breach, samples)
    assert result["coverage_complete"] is False
    assert result["coverage_fraction"] == pytest.approx(0.8)
    assert result["nearby_lag_event"] is None


def test_correlate_breach_boundary_gap_reports_incomplete():
    """Internal samples are dense but the window is not adequately bracketed.

    This proves that boundary gaps also cause incomplete coverage.
    """
    breach = _attempt(planned_start=10.0, actual_start=10.010)
    # Window is [10.000, 10.020]
    # No samples before the lower boundary (boundary gap)
    samples = [
        _sample(10.002),  # inside window, but no bracketing sample before
        _sample(10.004),  # inside window
        _sample(10.006),  # inside window
        _sample(10.008),  # inside window
        _sample(10.010),  # at breach instant
        _sample(10.012),  # inside window
        _sample(10.014),  # inside window
        _sample(10.016),  # inside window
        _sample(10.018),  # inside window
        _sample(10.020),  # at upper boundary
        _sample(10.022),  # after upper boundary
    ]
    result = correlate_breach(breach, samples)
    # Coverage is incomplete: no sample before lower boundary
    assert result["coverage_complete"] is False
    # No event observed, coverage incomplete, so nearby_lag_event is None
    assert result["nearby_lag_event"] is None
    assert "insufficient" in result["coverage_note"]


def test_correlate_breach_exact_threshold_gap_behavior():
    """Gap exactly at MAX_COVERAGE_GAP_MS should be handled consistently.

    This proves the boundary condition: a gap equal to the maximum is acceptable,
    but a gap just above makes coverage incomplete.
    """
    breach = _attempt(planned_start=10.0, actual_start=10.010)
    # Window is [10.000, 10.020]

    # Test 1: Gap exactly at MAX_COVERAGE_GAP_MS (10ms) - should be complete
    samples_exact = [
        _sample(9.998),   # before lower boundary
        _sample(10.000),  # at lower boundary
        _sample(10.010),  # 10ms gap (exactly MAX_COVERAGE_GAP_MS)
        _sample(10.020),  # at upper boundary
        _sample(10.022),  # after upper boundary
    ]
    result_exact = correlate_breach(breach, samples_exact)
    assert result_exact["coverage_complete"] is True
    assert result_exact["nearby_lag_event"] is False

    # Test 2: Gap just above MAX_COVERAGE_GAP_MS (10.1ms) - should be incomplete
    samples_over = [
        _sample(9.998),   # before lower boundary
        _sample(10.000),  # at lower boundary
        _sample(10.0101), # 10.1ms gap (> MAX_COVERAGE_GAP_MS)
        _sample(10.020),  # at upper boundary
        _sample(10.022),  # after upper boundary
    ]
    result_over = correlate_breach(breach, samples_over)
    assert result_over["coverage_complete"] is False
    assert result_over["nearby_lag_event"] is None


def test_analyze_breaches_counts_breaches_and_their_stages():
    breached = _attempt(
        request_index=7,
        planned_start=10.0,
        wait_return=10.009,
        task_created_at=10.0091,
        semaphore_wait_start=10.0091,
        semaphore_acquired_at=10.0092,
        actual_start=10.0095,
    )
    clean = _attempt(request_index=8, actual_start=10.0005)
    samples = _bracketing_samples(9.997, 14)
    window = _window(attempts=[breached, clean], lag_samples=samples)
    analysis = analyze_breaches([window])
    assert analysis["total_breaches"] == 1
    assert analysis["breaches_with_nearby_lag_event"] == 0
    assert analysis["breaches_without_nearby_lag_event"] == 1
    assert analysis["breaches_with_insufficient_lag_coverage"] == 0
    assert analysis["dominating_stage_counts"] == {STAGE_BEFORE_WAIT_RETURNS: 1}
    assert analysis["correlation_only"] is True
    assert analysis["causality_claimed"] is False
    assert analysis["loop_lag_series"]["largest_samples"]
    nearest = analysis["loop_lag_series"]["largest_samples"][0]["nearest_breach"]
    assert nearest["request_index"] == 7
    assert abs(nearest["offset_ms"]) < 100.0
    entry = analysis["breaches"][0]
    assert entry["condition"] == "S-S"
    assert entry["dominating_stage"] == STAGE_BEFORE_WAIT_RETURNS
    assert entry["planned_start_utc"].startswith("2023-")
    assert entry["breach_instant_utc"].startswith("2023-")


def test_analyze_breaches_flags_nearby_events_and_insufficient_coverage():
    near = _attempt(request_index=1, planned_start=10.0, actual_start=10.010)
    far = _attempt(request_index=2, planned_start=10.0, actual_start=10.500)
    samples = [_sample(10.000 + 0.002 * i) for i in range(150)]
    samples.append(_sample(10.012, 7.0))
    window = _window(attempts=[near, far], lag_samples=samples)
    analysis = analyze_breaches([window])
    assert analysis["total_breaches"] == 2
    assert analysis["breaches_with_nearby_lag_event"] == 1
    assert analysis["breaches_with_insufficient_lag_coverage"] == 1
    assert analysis["loop_lag_series"]["events_over_threshold"] == 1


def test_window_validation_fails_closed_on_incomplete_windows():
    record = _window()
    with pytest.raises(HarnessError):
        validate_window(record, expected_starts=80)
    saturated = _window(
        attempts=[_attempt(request_index=i) for i in range(2)],
        lag_samples=[_sample(10.0)],
    )
    saturated.concurrency_saturation_events = 1
    with pytest.raises(HarnessError):
        validate_window(saturated, expected_starts=2)
    no_lag = _window(attempts=[_attempt(request_index=i) for i in range(2)])
    with pytest.raises(HarnessError):
        validate_window(no_lag, expected_starts=2)


def test_configuration_validation_rejects_wrong_settings():
    validate_configuration(
        target_rate_rps=16.0, concurrency=64, windows_per_condition=12
    )
    with pytest.raises(HarnessError):
        validate_configuration(
            target_rate_rps=10.0, concurrency=64, windows_per_condition=12
        )
    with pytest.raises(HarnessError):
        validate_configuration(
            target_rate_rps=16.0, concurrency=32, windows_per_condition=12
        )
    with pytest.raises(HarnessError):
        validate_configuration(
            target_rate_rps=16.0, concurrency=64, windows_per_condition=0
        )


def test_unchanged_production_parameters_are_reported():
    unchanged = validate_unchanged_production_parameters()
    assert unchanged["fine_wait_ms"] == pytest.approx(20.0)
    assert unchanged["scheduler_gate_ms"] == pytest.approx(6.25)
    assert unchanged["target_rate_rps"] == 16.0
    assert unchanged["concurrency"] == 64


def test_duplicate_output_protection(tmp_path: Path):
    path = tmp_path / "evidence.json"
    ensure_absent_output(path)  # absent is fine
    path.write_text("{}", encoding="utf-8")
    with pytest.raises(HarnessError):
        ensure_absent_output(path)


def test_fault_state_validation_helpers():
    validate_fault_state((0.0, 50.0), (0.0, 50.0), stage="test")
    with pytest.raises(HarnessError):
        validate_fault_state((0.0, 0.0), (0.0, 50.0), stage="test")
    validate_fault_reset((0.0, 0.0))
    with pytest.raises(FaultResetError):
        validate_fault_reset((0.0, 50.0))


def test_synthetic_condition_runs_with_all_stages_and_lag_samples():
    record = asyncio.run(
        run_window(
            execution=1,
            condition="S-S",
            run=RUN_INDEX,
            window=1,
            slot=1,
            workload=trivial_task,
            use_semaphore=True,
            window_duration_seconds=0.5,
        )
    )
    validate_window(record, expected_starts=8)
    assert record.concurrency_saturation_events == 0
    assert all(a.status == STATUS_SUCCESS for a in record.attempts)
    assert all(a.semaphore_wait_start is not None for a in record.attempts)
    assert all(a.semaphore_acquired_at is not None for a in record.attempts)
    assert all(a.semaphore_wait_ms >= 0.0 for a in record.attempts)
    assert all(a.scheduler_lateness_ms >= 0.0 for a in record.attempts)
    assert record.lag_samples
    assert record.lag_summary()["lag_samples"] == len(record.lag_samples)
    row = record.row()
    assert row["planned_request_starts"] == PLANNED_STARTS
    assert row["concurrency"] == 64
    assert row["scheduler_gate_ms"] == pytest.approx(6.25)
    attempt_row = record.attempts[0].row(
        planned_start_utc=record.utc(record.attempts[0].planned_start),
        actual_start_utc=record.utc(record.attempts[0].actual_start),
    )
    for field_name in (
        "planned_start",
        "wait_return",
        "task_created_at",
        "actual_start",
        "semaphore_acquired_at",
        "completion",
        "scheduler_lateness_ms",
        "wait_overshoot_ms",
        "task_start_delay_ms",
        "semaphore_wait_ms",
    ):
        assert field_name in attempt_row


def test_http_condition_uses_payment_client_without_a_live_service():
    """A fake transport proves the H-E path exercises PaymentClient + errors."""

    class FakeResponse:
        def __init__(self, status_code: int) -> None:
            self.status_code = status_code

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
            return FakeResponse(500 if self.calls % 2 else 200)

    client = FakeClient()
    payment = PaymentClient(client, "http://payment")
    record = asyncio.run(
        run_window(
            execution=1,
            condition="H-E",
            run=RUN_INDEX,
            window=1,
            slot=2,
            workload=payment.pay,
            use_semaphore=True,
            window_duration_seconds=0.5,
        )
    )
    assert client.calls == 8
    counts = status_counts(record.attempts)
    assert counts[STATUS_SUCCESS] == 4
    assert counts[STATUS_APPLICATION_ERROR] == 4


def test_workload_selection_requires_payment_for_http_condition():
    assert workload_for("S-S", None) is trivial_task
    with pytest.raises(HarnessError):
        workload_for("H-E", None)
    with pytest.raises(HarnessError):
        workload_for("S-N", None)


def test_environment_info_has_no_secrets():
    info = environment_info()
    assert info["python_version"]
    assert info["event_loop"].endswith("EventLoop")
    assert info["docker_used"] is False
    assert info["loop_lag_sample_period_ms"] == pytest.approx(5.0)
    assert not any("token" in key or "password" in key for key in info)


def test_sha256_file_matches_hashlib(tmp_path: Path):
    path = tmp_path / "artifact.txt"
    path.write_text("ares", encoding="utf-8")
    assert sha256_file(path) == hashlib.sha256(b"ares").hexdigest()


def test_expected_raw_paths_are_execution_scoped(tmp_path: Path):
    paths = expected_raw_paths(tmp_path, CONDITIONS, 2)
    assert len(paths) == 3 * len(CONDITIONS)
    assert all("exec-02" in str(path) for path in paths)
    assert paths[0] == tmp_path / "exec-02" / "S-S" / "run-01.jsonl"
    assert paths[3] == tmp_path / "exec-02" / "H-E" / "run-01.jsonl"
    first = expected_raw_paths(tmp_path, CONDITIONS, 1)
    assert not set(paths) & set(first)


def test_lag_event_alignment_separates_stalls_meeting_a_deadline():
    breached = _attempt(planned_start=10.0, actual_start=10.008)
    # Covers the arrival instant: the request could not start on time.
    covering = LoopLagSample(
        deadline=9.998, observed=10.006, lag_ms=8.0, wall_timestamp=1.0
    )
    # Overlaps the overdue period but starts after the arrival instant.
    trailing = LoopLagSample(
        deadline=10.002, observed=10.010, lag_ms=8.0, wall_timestamp=1.0
    )
    # Nowhere near any arrival instant in the window.
    elsewhere = LoopLagSample(
        deadline=10.500, observed=10.510, lag_ms=10.0, wall_timestamp=1.0
    )
    window = _window(
        attempts=[breached], lag_samples=[covering, trailing, elsewhere]
    )
    alignment = analyze_lag_event_alignment([window])
    assert alignment["events_total"] == 3
    assert alignment["events_meeting_a_lateness_interval"] == 2
    assert alignment["events_meeting_no_lateness_interval"] == 1
    assert alignment["events_with_planned_start_inside_stall"] == 1
    assert alignment["min_gap_to_planned_start_ms"] == 0.0
    assert alignment["max_lag_ms_meeting_interval"] == pytest.approx(8.0)
    assert alignment["max_lag_ms_meeting_no_interval"] == pytest.approx(10.0)
    assert alignment["max_lateness_of_any_met_request_ms"] == pytest.approx(8.0)

    covering_event = [
        e for e in alignment["events"] if e["planned_starts_within_stall"] == 1
    ][0]
    assert covering_event["request_indices_met"] == [0]
    assert covering_event["any_met_request_breached"] is True
    assert covering_event["nearest_planned_start_gap_ms"] == 0.0

    trailing_event = [
        e for e in alignment["events"] if e["lag_ms"] == pytest.approx(8.0)
        and e["planned_starts_within_stall"] == 0
    ][0]
    assert trailing_event["lateness_intervals_met"] == 1
    assert trailing_event["nearest_planned_start_gap_ms"] == pytest.approx(2.0)

    elsewhere_event = [
        e for e in alignment["events"] if e["lateness_intervals_met"] == 0
    ][0]
    assert elsewhere_event["planned_starts_within_stall"] == 0
    assert elsewhere_event["nearest_planned_start_gap_ms"] == pytest.approx(500.0)


def test_lag_event_alignment_is_empty_without_events():
    window = _window(
        attempts=[_attempt(planned_start=10.0, actual_start=10.001)],
        lag_samples=[_sample(10.000 + 0.002 * i) for i in range(5)],
    )
    alignment = analyze_lag_event_alignment([window])
    assert alignment["events_total"] == 0
    assert alignment["max_lag_ms_meeting_interval"] is None
    assert alignment["events_with_planned_start_inside_stall"] == 0
    assert alignment["min_gap_to_planned_start_ms"] is None


def test_pooled_breach_analysis_spans_executions():
    first = _window(
        execution=1,
        attempts=[_attempt(execution=1, request_index=0, actual_start=10.0005)],
        lag_samples=_bracketing_samples(9.997, 14),
    )
    breached = _attempt(
        execution=2, request_index=3, planned_start=10.0, actual_start=10.020
    )
    second = _window(
        execution=2,
        slot=2,
        attempts=[breached],
        lag_samples=_bracketing_samples(9.997, 20),
    )
    analysis = analyze_breaches([first, second])
    assert analysis["total_breaches"] == 1
    entry = analysis["breaches"][0]
    assert entry["execution"] == 2
    assert entry["request_index"] == 3
    assert analysis["breaches_without_nearby_lag_event"] == 1


def _executions_meta(
    windows: Sequence[WindowRecord], harness_sha256: str = "hash"
) -> list[dict[str, Any]]:
    return [
        {
            "execution": index,
            "harness_sha256": harness_sha256,
            "configuration": {
                "target_rate_rps": TARGET_RATE_RPS,
                "window_seconds": WINDOW_SECONDS,
                "planned_starts_per_window": PLANNED_STARTS,
                "concurrency": CONCURRENCY,
                "windows_per_condition": 1,
                "interleave_schedule": list(interleave_schedule(1)),
                "scheduler_gate_ms": GATE_MS,
                "lag_event_threshold_ms": LAG_EVENT_THRESHOLD_MS,
                "correlation_window_ms": CORRELATION_WINDOW_MS,
            },
        }
        for index in sorted({w.execution for w in windows})
    ]


def test_integrity_checks_account_for_every_execution():
    windows = [
        _window(
            execution=index,
            attempts=[
                _attempt(execution=index, request_index=i, actual_start=10.0001 * i)
                for i in range(2)
            ],
            lag_samples=[_sample(10.0 + 0.002 * i) for i in range(4)],
        )
        for index in (1, 2)
    ]
    rows = [w.row() for w in windows]
    unchanged = validate_unchanged_production_parameters()
    checks = integrity_checks(
        windows=windows,
        per_window_rows=rows,
        breach_analysis=analyze_breaches(windows),
        windows_per_condition=1,
        executions=2,
        executions_meta=_executions_meta(windows),
        fault_evidence={
            "exec-01": {"preflight": [0.0, 0.0], "final": [0.0, 0.0]},
            "exec-02": {"preflight": [0.0, 0.0], "final": [0.0, 0.0]},
        },
        unchanged=unchanged,
    )
    assert checks["executions"] == 2
    assert checks["windows_expected"] == 4
    assert checks["windows_recorded"] == 2
    assert checks["duplicate_window_keys"] == 0
    assert checks["duplicate_slot_keys"] == 0  # slots are unique per execution
    assert checks["fault_states_all_clean"] is True
    assert checks["executions_reported"] == 2
    assert checks["executions_with_all_planned_windows"] == 0  # one window each
    assert checks["all_executions_same_harness"] is True
    assert checks["all_executions_same_configuration"] is True
    assert checks["windows_discarded_within_reported_executions"] == 0
    assert checks["outliers_removed"] == 0


def test_integrity_checks_flag_duplicate_slots_within_an_execution():
    windows = [
        _window(execution=1, window=1, slot=1, attempts=[], lag_samples=[]),
        _window(execution=1, window=2, slot=1, attempts=[], lag_samples=[]),
    ]
    checks = integrity_checks(
        windows=windows,
        per_window_rows=[w.row() for w in windows],
        breach_analysis=analyze_breaches(windows),
        windows_per_condition=2,
        executions=1,
        executions_meta=_executions_meta(windows),
        fault_evidence={
            "exec-01": {"preflight": [0.0, 0.0], "final": [0.0, 0.0]}
        },
        unchanged=validate_unchanged_production_parameters(),
    )
    assert checks["duplicate_slot_keys"] == 1
    assert checks["duplicate_window_keys"] == 0


def test_integrity_checks_flag_a_dirty_fault_state():
    windows = [_window(attempts=[], lag_samples=[])]
    checks = integrity_checks(
        windows=windows,
        per_window_rows=[windows[0].row()],
        breach_analysis=analyze_breaches(windows),
        windows_per_condition=1,
        executions=1,
        executions_meta=_executions_meta(windows),
        fault_evidence={
            "exec-01": {"preflight": [0.0, 50.0], "final": [0.0, 0.0]}
        },
        unchanged=validate_unchanged_production_parameters(),
    )
    assert checks["fault_states_all_clean"] is False


def test_run_experiment_nondefault_execution_count_metadata_is_consistent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """A supported non-default count must agree across all report inventories."""
    async def fake_run_execution(**kwargs):
        execution_index = kwargs["execution_index"]
        windows_per_condition = kwargs["windows_per_condition"]
        schedule = interleave_schedule(windows_per_condition)
        windows = [
            _window(
                execution=execution_index,
                condition=condition,
                window=1,
                slot=slot,
                attempts=[],
                lag_samples=[],
            )
            for slot, condition in enumerate(schedule, start=1)
        ]
        configuration = {
            "target_rate_rps": TARGET_RATE_RPS,
            "window_seconds": WINDOW_SECONDS,
            "planned_starts_per_window": PLANNED_STARTS,
            "concurrency": CONCURRENCY,
            "windows_per_condition": windows_per_condition,
            "interleave_schedule": list(schedule),
            "scheduler_gate_ms": GATE_MS,
            "lag_event_threshold_ms": LAG_EVENT_THRESHOLD_MS,
            "correlation_window_ms": CORRELATION_WINDOW_MS,
        }
        return (
            {
                "execution": execution_index,
                "per_window": [window.row() for window in windows],
                "harness": {"sha256": "synthetic-test-harness-hash"},
                "configuration": configuration,
                "fault_evidence": {
                    "preflight": [0.0, 0.0],
                    "final": [0.0, 0.0],
                },
                "artifacts": {"raw_telemetry": []},
            },
            windows,
        )

    monkeypatch.setattr(sys.modules[__name__], "run_execution", fake_run_execution)
    report = asyncio.run(
        run_experiment(
            output_dir=tmp_path,
            executions=3,
            windows_per_condition=1,
            progress=lambda _message: None,
        )
    )

    assert report["configuration"]["executions"] == 3
    assert report["configuration"]["executions_predeclared"] == 3
    assert report["inventory"]["executions"] == 3
    assert len(report["executions"]) == 3
    assert [entry["execution"] for entry in report["executions"]] == [1, 2, 3]
    assert report["inventory"]["windows"] == 6
    checks = report["integrity_checks_pooled"]
    assert checks["executions_reported"] == 3
    assert checks["windows_expected"] == 6
    assert checks["windows_recorded"] == 6
    assert checks["executions_with_all_planned_windows"] == 3


def test_run_experiment_rejects_invalid_execution_count(tmp_path: Path):
    with pytest.raises(HarnessError):
        asyncio.run(run_experiment(output_dir=tmp_path, executions=0))


def test_run_experiment_rejects_negative_execution_count(tmp_path: Path):
    """Verify negative execution counts are rejected before any side effects."""
    with pytest.raises(HarnessError, match="executions must be a positive integer"):
        asyncio.run(run_experiment(output_dir=tmp_path, executions=-1))


def test_run_experiment_rejects_zero_execution_count(tmp_path: Path):
    """Verify zero execution count is rejected before any side effects."""
    with pytest.raises(HarnessError, match="executions must be a positive integer"):
        asyncio.run(run_experiment(output_dir=tmp_path, executions=0))


@pytest.mark.parametrize(
    "payment_url",
    [
        "https://127.0.0.1:8002",
        "http://example.com:8002",
        "http://127.0.0.1.evil:8002",
        "http://user@127.0.0.1:8002",
        "http://localhost:0",
        "http://localhost:8002/path",
        "http://localhost:8002?target=other",
    ],
)
def test_payment_url_rejects_non_loopback_or_ambiguous_targets(payment_url: str):
    with pytest.raises(HarnessError):
        validate_payment_url(payment_url)


@pytest.mark.parametrize(
    "payment_url",
    ["http://127.0.0.1:8002", "http://localhost:8002", "http://[::1]:8002"],
)
def test_payment_url_accepts_loopback_targets(payment_url: str):
    validate_payment_url(payment_url)


def test_preflight_rejection_closes_client_without_resetting_existing_faults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    class FakeClient:
        def __init__(self) -> None:
            self.closed = False

        async def aclose(self) -> None:
            self.closed = True

    class FakePayment:
        def __init__(self, client: FakeClient, base_url: str) -> None:
            self.client = client
            self.configure_calls: list[tuple[float, float]] = []
            self.base_url = base_url

        async def healthz(self) -> None:
            return None

        async def read_fault_config(self) -> tuple[float, float]:
            return (0.0, 50.0)

        async def configure_faults(self, latency_ms: float, error_rate: float) -> None:
            self.configure_calls.append((latency_ms, error_rate))

    client = FakeClient()
    payment_instances: list[FakePayment] = []

    def payment_factory(fake_client: FakeClient, base_url: str) -> FakePayment:
        instance = FakePayment(fake_client, base_url)
        payment_instances.append(instance)
        return instance

    monkeypatch.setattr(sys.modules[__name__], "PaymentClient", payment_factory)
    with pytest.raises(HarnessError, match="fault configuration mismatch preflight"):
        asyncio.run(
            run_execution(
                output_dir=tmp_path,
                execution_index=1,
                windows_per_condition=1,
                client_factory=lambda: client,
            )
        )

    assert client.closed is True
    assert len(payment_instances) == 1
    assert payment_instances[0].configure_calls == []


if __name__ == "__main__":
    sys.exit(main())
