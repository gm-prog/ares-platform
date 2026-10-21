"""Phase 0.19.4 — synthetic 16 RPS scheduler attribution diagnostic.

Question: does the 16 RPS scheduler-lateness tail come from the deadline-wait
mechanism itself, or from event-loop/host timing variability that the wait
merely observes?

This harness drives the *existing* ``wait_until_deadline`` (Condition A) and an
absolute event-loop timer control (Condition B) over the identical deadline
grid, in the same process and event loop, with a trivial synthetic task. No
HTTP, no payment service, no semaphore, no third-party load tool.

The production scheduler is NOT modified by this file; it only measures.

Run the experiment:

    python scripts/test_phase_0_19_4_synthetic_scheduler.py --output-dir ...

Run the tests:

    python -m pytest scripts/test_phase_0_19_4_synthetic_scheduler.py -q
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable, Sequence

import pytest

from scripts.run_rate_preserved_fault_campaign import (
    FINE_WAIT_SECONDS,
    _probe_event_loop_lag,
    planned_start_offsets,
    quiesced_gc,
    scheduler_gate_ms,
    wait_until_deadline,
)

TARGET_RATE_RPS = 16.0
WINDOW_SECONDS = 5.0
WINDOWS_PER_RUN = 10
RUNS = 3
GATE_MS = scheduler_gate_ms(TARGET_RATE_RPS)  # 6.25 ms, unchanged.


@dataclass(frozen=True)
class SyntheticAttempt:
    """One scheduled synthetic request, with the Phase 0.19.3 decomposition."""

    index: int
    planned_start: float
    wait_return: float
    dispatch_at: float
    actual_start: float

    @property
    def lateness_ms(self) -> float:
        return max(0.0, (self.actual_start - self.planned_start) * 1000.0)

    @property
    def wait_overshoot_ms(self) -> float:
        return max(0.0, (self.wait_return - self.planned_start) * 1000.0)

    @property
    def dispatch_delay_ms(self) -> float:
        return max(0.0, (self.actual_start - self.dispatch_at) * 1000.0)


@dataclass
class SyntheticWindow:
    condition: str
    run: int
    window: int
    attempts: list[SyntheticAttempt]
    event_loop_lag_mean_ms: float | None = None
    event_loop_lag_max_ms: float | None = None

    def series(self, name: str) -> list[float]:
        return [getattr(a, name) for a in self.attempts]

    def row(self) -> dict[str, Any]:
        lateness = self.series("lateness_ms")
        wait = self.series("wait_overshoot_ms")
        dispatch = self.series("dispatch_delay_ms")
        return {
            "condition": self.condition,
            "run": self.run,
            "window": self.window,
            "offered_request_rate_rps": TARGET_RATE_RPS,
            "planned_request_starts": len(self.attempts),
            "scheduler_gate_ms": GATE_MS,
            "scheduler_mean_lateness_ms": _mean(lateness),
            "scheduler_max_lateness_ms": max(lateness, default=0.0),
            "scheduler_wait_overshoot_mean_ms": _mean(wait),
            "scheduler_wait_overshoot_max_ms": max(wait, default=0.0),
            "scheduler_dispatch_delay_mean_ms": _mean(dispatch),
            "scheduler_dispatch_delay_max_ms": max(dispatch, default=0.0),
            "event_loop_lag_mean_ms": self.event_loop_lag_mean_ms,
            "event_loop_lag_max_ms": self.event_loop_lag_max_ms,
            "requests_over_gate": sum(1 for value in lateness if value > GATE_MS),
            "lateness_ms": [round(value, 6) for value in lateness],
        }


async def synthetic_request(index: int) -> bool:
    """Trivial async unit of work: no network, no lock, no payload."""
    await asyncio.sleep(0)
    return True


def _mean(values: Sequence[float]) -> float:
    return (sum(values) / len(values)) if values else 0.0


def percentile(values: Sequence[float], fraction: float) -> float:
    """Nearest-rank percentile; deterministic and dependency-free."""
    if not values:
        return 0.0
    if not 0.0 < fraction <= 1.0:
        raise ValueError("fraction must be in (0, 1]")
    ordered = sorted(values)
    rank = max(1, min(len(ordered), int(-(-fraction * len(ordered) // 1))))
    return ordered[rank - 1]


async def _collect_lag(
    probe_task: asyncio.Future[list[float]] | None,
    probe_stop: asyncio.Event | None,
    window: SyntheticWindow,
) -> None:
    if probe_task is None or probe_stop is None:
        return
    probe_stop.set()
    try:
        lags = await probe_task
    except asyncio.CancelledError:  # Diagnostics must never fail a window.
        lags = []
    if lags:
        window.event_loop_lag_mean_ms = _mean(lags)
        window.event_loop_lag_max_ms = max(lags)


def _start_probe(
    diagnose_loop_lag: bool,
) -> tuple[asyncio.Event | None, asyncio.Future[list[float]] | None]:
    if not diagnose_loop_lag:
        return None, None
    stop = asyncio.Event()
    return stop, asyncio.ensure_future(_probe_event_loop_lag(stop))


async def run_condition_a_window(
    *,
    run: int,
    window: int,
    target_rate_rps: float = TARGET_RATE_RPS,
    window_duration_seconds: float = WINDOW_SECONDS,
    fine_wait_seconds: float = FINE_WAIT_SECONDS,
    task: Callable[[int], Awaitable[bool]] = synthetic_request,
    clock: Callable[[], float] = time.perf_counter,
    diagnose_loop_lag: bool = True,
) -> SyntheticWindow:
    """Condition A: the existing production ``wait_until_deadline`` loop."""
    offsets = planned_start_offsets(target_rate_rps, window_duration_seconds)
    attempts: list[SyntheticAttempt] = []
    probe_stop, probe_task = _start_probe(diagnose_loop_lag)
    window_start = clock()

    async def attempt(
        index: int, planned_start: float, wait_return: float, dispatch_at: float
    ) -> None:
        actual_start = clock()
        await task(index)
        attempts.append(
            SyntheticAttempt(
                index=index,
                planned_start=planned_start,
                wait_return=wait_return,
                dispatch_at=dispatch_at,
                actual_start=actual_start,
            )
        )

    tasks: list[asyncio.Task[None]] = []
    for index, offset in enumerate(offsets):
        deadline = window_start + offset
        await wait_until_deadline(
            deadline, clock=clock, fine_wait_seconds=fine_wait_seconds
        )
        wait_return = clock()
        dispatch_at = clock()
        tasks.append(
            asyncio.ensure_future(attempt(index, deadline, wait_return, dispatch_at))
        )
    if tasks:
        await asyncio.gather(*tasks)

    result = SyntheticWindow(
        condition="A-wait-loop",
        run=run,
        window=window,
        attempts=sorted(attempts, key=lambda item: item.index),
    )
    await _collect_lag(probe_task, probe_stop, result)
    return result


async def run_condition_b_window(
    *,
    run: int,
    window: int,
    target_rate_rps: float = TARGET_RATE_RPS,
    window_duration_seconds: float = WINDOW_SECONDS,
    task: Callable[[int], Awaitable[bool]] = synthetic_request,
    clock: Callable[[], float] = time.perf_counter,
    diagnose_loop_lag: bool = True,
) -> SyntheticWindow:
    """Condition B: diagnostic-only absolute event-loop timer control.

    Same deadline grid, same clock for measurement, same synthetic task. This
    is a control for attribution; it does not replace the production scheduler.
    """
    offsets = planned_start_offsets(target_rate_rps, window_duration_seconds)
    loop = asyncio.get_running_loop()
    attempts: list[SyntheticAttempt] = []
    probe_stop, probe_task = _start_probe(diagnose_loop_lag)

    window_start = clock()
    # Same monotonic basis, expressed on the loop's clock for call_at.
    loop_offset = loop.time() - clock()
    pending: list[asyncio.Task[None]] = []
    done = asyncio.Event()

    async def attempt(
        index: int, planned_start: float, wait_return: float, dispatch_at: float
    ) -> None:
        actual_start = clock()
        await task(index)
        attempts.append(
            SyntheticAttempt(
                index=index,
                planned_start=planned_start,
                wait_return=wait_return,
                dispatch_at=dispatch_at,
                actual_start=actual_start,
            )
        )
        if len(attempts) == len(offsets):
            done.set()

    def fire(index: int, planned_start: float) -> None:
        # The timer callback IS the wait returning, for this condition.
        wait_return = clock()
        dispatch_at = clock()
        pending.append(
            asyncio.ensure_future(attempt(index, planned_start, wait_return, dispatch_at))
        )

    for index, offset in enumerate(offsets):
        deadline = window_start + offset
        loop.call_at(deadline + loop_offset, fire, index, deadline)

    if offsets:
        await done.wait()
        await asyncio.gather(*pending)

    result = SyntheticWindow(
        condition="B-call-at-control",
        run=run,
        window=window,
        attempts=sorted(attempts, key=lambda item: item.index),
    )
    await _collect_lag(probe_task, probe_stop, result)
    return result


def summarize(windows: Sequence[SyntheticWindow]) -> dict[str, Any]:
    """Distribution summary, not just maxima."""
    lateness: list[float] = []
    wait: list[float] = []
    dispatch: list[float] = []
    lags: list[float] = []
    for window in windows:
        lateness.extend(window.series("lateness_ms"))
        wait.extend(window.series("wait_overshoot_ms"))
        dispatch.extend(window.series("dispatch_delay_ms"))
        if window.event_loop_lag_max_ms is not None:
            lags.append(window.event_loop_lag_max_ms)
    windows_over_gate = sum(
        1 for w in windows if max(w.series("lateness_ms"), default=0.0) > GATE_MS
    )
    return {
        "windows": len(windows),
        "requests": len(lateness),
        "scheduler_gate_ms": GATE_MS,
        "lateness_mean_ms": _mean(lateness),
        "lateness_median_ms": statistics.median(lateness) if lateness else 0.0,
        "lateness_p95_ms": percentile(lateness, 0.95),
        "lateness_p99_ms": percentile(lateness, 0.99),
        "lateness_max_ms": max(lateness, default=0.0),
        "wait_overshoot_mean_ms": _mean(wait),
        "wait_overshoot_p95_ms": percentile(wait, 0.95),
        "wait_overshoot_p99_ms": percentile(wait, 0.99),
        "wait_overshoot_max_ms": max(wait, default=0.0),
        "dispatch_delay_mean_ms": _mean(dispatch),
        "dispatch_delay_max_ms": max(dispatch, default=0.0),
        "event_loop_lag_max_ms": max(lags, default=None) if lags else None,
        "windows_over_gate": windows_over_gate,
        "requests_over_gate": sum(1 for value in lateness if value > GATE_MS),
    }


async def run_experiment(
    *,
    output_dir: Path,
    runs: int = RUNS,
    windows_per_run: int = WINDOWS_PER_RUN,
    quiesce_gc: bool = True,
    progress: Callable[[str], None] = lambda message: None,
) -> dict[str, Any]:
    """Both conditions, sequentially, in one process and one event loop."""
    collected: dict[str, list[SyntheticWindow]] = {}
    conditions = (
        ("A-wait-loop", run_condition_a_window),
        ("B-call-at-control", run_condition_b_window),
    )
    for name, runner in conditions:
        windows: list[SyntheticWindow] = []
        for run in range(1, runs + 1):
            path = output_dir / name / f"run-{run:02d}.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists() and path.stat().st_size > 0:
                raise RuntimeError(f"refusing to overwrite existing evidence: {path}")
            for window in range(1, windows_per_run + 1):
                with quiesced_gc(quiesce_gc):
                    result = await runner(run=run, window=window)
                windows.append(result)
                with path.open("a", encoding="utf-8") as sink:
                    sink.write(json.dumps(result.row()) + "\n")
                progress(
                    f"{name} run-{run:02d} window {window}/{windows_per_run}: "
                    f"max_lateness_ms={max(result.series('lateness_ms'), default=0.0):.3f}"
                )
        collected[name] = windows
    return {
        "configuration": {
            "target_rate_rps": TARGET_RATE_RPS,
            "window_seconds": WINDOW_SECONDS,
            "planned_starts_per_window": len(
                planned_start_offsets(TARGET_RATE_RPS, WINDOW_SECONDS)
            ),
            "runs": runs,
            "windows_per_run": windows_per_run,
            "fine_wait_ms": FINE_WAIT_SECONDS * 1000.0,
            "scheduler_gate_ms": GATE_MS,
            "gc_quiescing": quiesce_gc,
            "loop_lag_diagnostics": True,
            "scheduler_tail_diagnostics": True,
            "workload": "synthetic asyncio task, no HTTP/network/semaphore",
        },
        "conditions": {name: summarize(w) for name, w in collected.items()},
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir", type=Path, default=Path("data/telemetry/phase-0.19.4-synthetic")
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=Path("data/telemetry/training/phase-0.19.4-synthetic/attribution.json"),
    )
    parser.add_argument("--runs", type=int, default=RUNS)
    parser.add_argument("--windows-per-run", type=int, default=WINDOWS_PER_RUN)
    args = parser.parse_args(argv)

    summary = asyncio.run(
        run_experiment(
            output_dir=args.output_dir,
            runs=args.runs,
            windows_per_run=args.windows_per_run,
            progress=print,
        )
    )
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary["conditions"], indent=2))
    return 0


# --- focused tests -----------------------------------------------------------


def test_synthetic_attempt_decomposes_lateness():
    attempt = SyntheticAttempt(
        index=0,
        planned_start=10.0,
        wait_return=10.004,
        dispatch_at=10.0045,
        actual_start=10.006,
    )
    assert attempt.lateness_ms == pytest.approx(6.0)
    assert attempt.wait_overshoot_ms == pytest.approx(4.0)
    assert attempt.dispatch_delay_ms == pytest.approx(1.5)


def test_early_timestamps_floor_at_zero():
    attempt = SyntheticAttempt(
        index=0,
        planned_start=10.0,
        wait_return=9.999,
        dispatch_at=10.001,
        actual_start=10.0,
    )
    assert attempt.wait_overshoot_ms == 0.0
    assert attempt.dispatch_delay_ms == 0.0
    assert attempt.lateness_ms == 0.0


def test_percentile_is_nearest_rank_and_deterministic():
    values = [float(n) for n in range(1, 101)]
    assert percentile(values, 0.95) == 95.0
    assert percentile(values, 0.99) == 99.0
    assert percentile(values, 1.0) == 100.0
    assert percentile([], 0.95) == 0.0
    with pytest.raises(ValueError):
        percentile(values, 0.0)


def test_both_conditions_use_the_same_deadline_grid():
    offsets = planned_start_offsets(TARGET_RATE_RPS, WINDOW_SECONDS)
    assert len(offsets) == 80
    assert offsets[1] - offsets[0] == pytest.approx(1.0 / TARGET_RATE_RPS)
    assert GATE_MS == pytest.approx(6.25)


def test_condition_a_schedules_every_planned_start():
    window = asyncio.run(
        run_condition_a_window(
            run=1, window=1, window_duration_seconds=0.5, diagnose_loop_lag=False
        )
    )
    assert len(window.attempts) == 8
    assert [a.index for a in window.attempts] == list(range(8))
    assert all(a.lateness_ms >= 0.0 for a in window.attempts)
    assert window.condition == "A-wait-loop"


def test_condition_b_control_schedules_every_planned_start():
    window = asyncio.run(
        run_condition_b_window(
            run=1, window=1, window_duration_seconds=0.5, diagnose_loop_lag=False
        )
    )
    assert len(window.attempts) == 8
    assert [a.index for a in window.attempts] == list(range(8))
    assert all(a.lateness_ms >= 0.0 for a in window.attempts)
    assert window.condition == "B-call-at-control"


def test_summary_reports_distribution_and_gate_breaches():
    attempts = [
        SyntheticAttempt(
            index=i,
            planned_start=0.0,
            wait_return=0.0,
            dispatch_at=0.0,
            actual_start=value / 1000.0,
        )
        for i, value in enumerate([0.1] * 99 + [9.0])
    ]
    window = SyntheticWindow(condition="A", run=1, window=1, attempts=attempts)
    summary = summarize([window])
    assert summary["requests"] == 100
    assert summary["lateness_max_ms"] == pytest.approx(9.0)
    assert summary["lateness_median_ms"] == pytest.approx(0.1)
    assert summary["requests_over_gate"] == 1
    assert summary["windows_over_gate"] == 1


def test_harness_performs_no_http_or_network_calls():
    """The synthetic workload must not import or reach any transport."""
    import ast
    import sys

    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert not imported & {"httpx", "requests", "aiohttp", "socket", "urllib"}
    module = sys.modules[__name__]
    assert not hasattr(module, "PaymentClient")


def test_synthetic_task_is_trivial_and_awaitable():
    assert asyncio.run(synthetic_request(0)) is True


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    raise SystemExit(main())
