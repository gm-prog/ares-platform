"""Phase 0.19 analysis: did the open-loop campaign hold offered workload constant?

This script answers only the experiment-quality question. It does not evaluate,
train, tune, or score the detector.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import sys
from typing import Any, Sequence

try:
    from payment_telemetry import load_observations_detailed
    from run_rate_preserved_fault_campaign import (
        FAULT_PROFILES,
        RATES,
        WINDOWS_PER_PHASE,
        scheduler_gate_ms,
    )
except ModuleNotFoundError:  # Importable as scripts.analyze_phase_0_19_...
    from scripts.payment_telemetry import load_observations_detailed
    from scripts.run_rate_preserved_fault_campaign import (
        FAULT_PROFILES,
        RATES,
        WINDOWS_PER_PHASE,
        scheduler_gate_ms,
    )

PHASES = ("normal", "degraded", "recovery")
PRESERVED = "PRESERVED"
NOT_PRESERVED = "NOT_PRESERVED"
INVALID = "INVALID"


@dataclass(frozen=True)
class SourceRunSummary:
    source: str
    rate_name: str
    profile: str
    run: int
    offered_request_rate_rps: float | None
    windows: int
    normal_windows: int
    degraded_windows: int
    recovery_windows: int
    normal_achieved_rps: float | None
    degraded_achieved_rps: float | None
    recovery_achieved_rps: float | None
    degraded_minus_normal_rps: float | None
    recovery_minus_normal_rps: float | None
    degraded_over_normal_ratio: float | None
    recovery_over_normal_ratio: float | None
    mean_lateness_ms: float | None
    max_lateness_ms: float | None
    scheduler_gate_ms: float | None
    concurrency_saturation_events: int | None
    event_loop_lag_max_ms: float | None
    scheduler_valid: bool
    scheduler_evidence_complete: bool
    concurrency_valid: bool
    offered_rate_consistent: bool
    classification: str
    reasons: tuple[str, ...]


def _mean(values: Sequence[float]) -> float | None:
    return sum(values) / len(values) if values else None


def analyze_source_run(
    path: Path,
    *,
    windows_per_phase: int = WINDOWS_PER_PHASE,
    expected_rate_rps: float | None = None,
    concurrency_saturated: bool = False,
) -> SourceRunSummary:
    """Classify one source/run as PRESERVED, NOT_PRESERVED, or INVALID."""
    rate_name = path.parent.parent.name
    profile = path.parent.name
    try:
        run = int(path.stem.split("-")[-1])
    except ValueError:
        run = 0
    rows, issues, _blank = load_observations_detailed(path)
    observations = [row.observation for row in rows]
    reasons: list[str] = []
    if issues:
        reasons.append(f"{len(issues)} malformed telemetry rows")

    # Check that rate and profile are recognized
    rate_valid = rate_name in RATES
    profile_valid = profile in FAULT_PROFILES
    if not rate_valid:
        reasons.append(f"unknown rate directory: {rate_name}")
    if not profile_valid:
        reasons.append(f"unknown fault profile: {profile}")

    by_phase = {phase: [o for o in observations if o.experiment_phase == phase] for phase in PHASES}
    # Check for unknown phases
    unknown_phases = [o.experiment_phase for o in observations if o.experiment_phase not in PHASES]
    if unknown_phases:
        reasons.append(f"unknown experiment phases: {set(unknown_phases)}")
    counts = {phase: len(items) for phase, items in by_phase.items()}
    if any(count != windows_per_phase for count in counts.values()):
        reasons.append(f"unexpected window counts {counts}")

    # Check window_seconds > 0
    zero_duration = [o for o in observations if o.window_seconds <= 0]
    if zero_duration:
        reasons.append(f"{len(zero_duration)} windows with duration <= 0")

    offered_values = {
        o.offered_request_rate_rps for o in observations if o.offered_request_rate_rps
    }
    # Check for missing offered rate
    missing_offered = [o for o in observations if o.offered_request_rate_rps is None]
    if missing_offered:
        reasons.append(f"{len(missing_offered)} rows missing offered_request_rate_rps")
    offered = next(iter(offered_values)) if len(offered_values) == 1 else None
    offered_consistent = len(offered_values) == 1 and not missing_offered
    if not offered_consistent and len(offered_values) > 1:
        reasons.append(f"offered rate not constant across phases: {sorted(offered_values)}")
    # Determine the expected rate: use explicit value if provided, otherwise look up from RATES
    effective_expected_rate = expected_rate_rps
    if rate_valid and effective_expected_rate is None:
        effective_expected_rate = RATES[rate_name]
    # Check offered rate matches expected (if expected is known)
    if effective_expected_rate is not None:
        if not missing_offered and offered != effective_expected_rate:
            reasons.append(f"offered rate {offered} does not match expected {effective_expected_rate}")
            offered_consistent = False
        elif missing_offered:
            offered_consistent = False

    fault_ok = True
    if profile in FAULT_PROFILES:
        latency_ms, error_rate_pct = FAULT_PROFILES[profile]
        for observation in observations:
            expected = (
                (latency_ms, error_rate_pct)
                if observation.experiment_phase == "degraded"
                else (0.0, 0.0)
            )
            actual = (observation.fault_latency_ms, observation.fault_error_rate_pct)
            if actual != expected:
                fault_ok = False
        if not fault_ok:
            reasons.append("configured fault metadata does not match the profile")

    def achieved(phase: str) -> float | None:
        return _mean(
            [
                o.request_count / o.window_seconds
                for o in by_phase[phase]
                if o.window_seconds > 0
            ]
        )

    normal_rps = achieved("normal")
    degraded_rps = achieved("degraded")
    recovery_rps = achieved("recovery")
    # Check scheduler measurement completeness
    missing_scheduler_mean = [o for o in observations if o.scheduler_mean_lateness_ms is None]
    missing_scheduler_max = [o for o in observations if o.scheduler_max_lateness_ms is None]
    scheduler_evidence_complete = not missing_scheduler_mean and not missing_scheduler_max
    if missing_scheduler_mean or missing_scheduler_max:
        reasons.append(
            f"scheduler evidence incomplete: {len(missing_scheduler_mean)} rows missing mean, "
            f"{len(missing_scheduler_max)} rows missing max"
        )
    # Only compute stats if evidence is complete
    if scheduler_evidence_complete:
        lateness_mean = _mean([o.scheduler_mean_lateness_ms for o in observations])
        lateness_max_values = [o.scheduler_max_lateness_ms for o in observations]
        lateness_max = max(lateness_max_values) if lateness_max_values else None
    else:
        lateness_mean = None
        lateness_max = None
    # Gate must be based on offered rate (or expected rate if offered is missing but expected is known)
    gate_rate = offered if offered is not None else (expected_rate_rps if rate_valid else None)
    gate = scheduler_gate_ms(gate_rate) if gate_rate else None

    scheduler_valid = bool(
        scheduler_evidence_complete
        and gate is not None
        and lateness_max is not None
        and lateness_mean is not None
        and lateness_max <= gate
        and lateness_mean <= gate
    )
    if gate is not None and not scheduler_valid and scheduler_evidence_complete:
        reasons.append(
            f"scheduler lateness exceeds gate ({lateness_max} ms max vs {gate} ms gate)"
        )
    # Phase 0.19.2: concurrency validity is derived from persisted telemetry when
    # present, so it is independently auditable instead of assumed by the caller.
    # Policy: all None -> legacy fallback; all numeric -> derive from telemetry;
    # mixed -> INVALID, because partial evidence must never be silently dropped.
    persisted_saturation = [
        o.concurrency_saturation_events
        for o in observations
        if o.concurrency_saturation_events is not None
    ]
    missing_saturation = sum(
        1 for o in observations if o.concurrency_saturation_events is None
    )
    saturation_evidence_complete = bool(persisted_saturation) and missing_saturation == 0
    saturation_evidence_mixed = bool(persisted_saturation) and missing_saturation > 0
    saturation_total = sum(persisted_saturation) if persisted_saturation else None
    if saturation_evidence_mixed:
        reasons.append(
            "concurrency saturation evidence incomplete: mixed persisted and "
            f"missing values ({len(persisted_saturation)} persisted, "
            f"{missing_saturation} missing)"
        )
    if saturation_evidence_complete:
        concurrency_saturated_observed = bool(saturation_total)
    else:  # Legacy dataset (all None): fall back to the caller hint only.
        concurrency_saturated_observed = concurrency_saturated
    concurrency_valid = not concurrency_saturated_observed
    if concurrency_saturated_observed:
        reasons.append(
            "concurrency saturation observed"
            + (f" ({saturation_total} events)" if saturation_total else "")
        )
    lag_values = [
        o.event_loop_lag_max_ms for o in observations if o.event_loop_lag_max_ms is not None
    ]
    event_loop_lag_max = max(lag_values) if lag_values else None

    integrity_ok = (
        not issues
        and rate_valid
        and profile_valid
        and not unknown_phases
        and not zero_duration
        and all(count == windows_per_phase for count in counts.values())
        and not missing_offered
        and offered_consistent
        and fault_ok
        and not saturation_evidence_mixed
        and scheduler_evidence_complete
    )
    if not integrity_ok:
        classification = INVALID
    elif scheduler_valid and concurrency_valid:
        classification = PRESERVED
    else:
        classification = NOT_PRESERVED

    def delta(value: float | None) -> float | None:
        if value is None or normal_rps is None:
            return None
        return value - normal_rps

    def ratio(value: float | None) -> float | None:
        if value is None or not normal_rps:
            return None
        return value / normal_rps

    return SourceRunSummary(
        source=path.as_posix(),
        rate_name=rate_name,
        profile=profile,
        run=run,
        offered_request_rate_rps=offered,
        windows=len(observations),
        normal_windows=counts["normal"],
        degraded_windows=counts["degraded"],
        recovery_windows=counts["recovery"],
        normal_achieved_rps=normal_rps,
        degraded_achieved_rps=degraded_rps,
        recovery_achieved_rps=recovery_rps,
        degraded_minus_normal_rps=delta(degraded_rps),
        recovery_minus_normal_rps=delta(recovery_rps),
        degraded_over_normal_ratio=ratio(degraded_rps),
        recovery_over_normal_ratio=ratio(recovery_rps),
        mean_lateness_ms=lateness_mean,
        max_lateness_ms=lateness_max,
        scheduler_gate_ms=gate,
        concurrency_saturation_events=saturation_total,
        event_loop_lag_max_ms=event_loop_lag_max,
        scheduler_valid=scheduler_valid,
        scheduler_evidence_complete=scheduler_evidence_complete,
        concurrency_valid=concurrency_valid,
        offered_rate_consistent=offered_consistent,
        classification=classification,
        reasons=tuple(reasons),
    )


def discover_source_runs(root: Path) -> list[Path]:
    return sorted(root.glob("*/*/independent-*.jsonl"))


def analyze_campaign(root: Path, *, windows_per_phase: int = WINDOWS_PER_PHASE) -> dict[str, Any]:
    """Summarize every source/run plus rate and fault-profile level aggregates."""
    sources = discover_source_runs(root)
    if not sources:
        raise FileNotFoundError(f"no Phase 0.19 source/run files under {root}")
    summaries = [
        analyze_source_run(
            path,
            windows_per_phase=windows_per_phase,
            expected_rate_rps=RATES.get(path.parent.parent.name),
        )
        for path in sources
    ]

    def group(key: str) -> dict[str, Any]:
        groups: dict[str, list[SourceRunSummary]] = {}
        for summary in summaries:
            groups.setdefault(getattr(summary, key), []).append(summary)
        output = {}
        for name, items in sorted(groups.items()):
            output[name] = {
                "source_runs": len(items),
                "preserved": sum(1 for i in items if i.classification == PRESERVED),
                "not_preserved": sum(1 for i in items if i.classification == NOT_PRESERVED),
                "invalid": sum(1 for i in items if i.classification == INVALID),
                "offered_request_rate_rps": sorted(
                    {i.offered_request_rate_rps for i in items if i.offered_request_rate_rps}
                ),
                "mean_normal_achieved_rps": _mean(
                    [i.normal_achieved_rps for i in items if i.normal_achieved_rps is not None]
                ),
                "mean_degraded_achieved_rps": _mean(
                    [i.degraded_achieved_rps for i in items if i.degraded_achieved_rps is not None]
                ),
                "mean_recovery_achieved_rps": _mean(
                    [i.recovery_achieved_rps for i in items if i.recovery_achieved_rps is not None]
                ),
                "mean_degraded_minus_normal_rps": _mean(
                    [
                        i.degraded_minus_normal_rps
                        for i in items
                        if i.degraded_minus_normal_rps is not None
                    ]
                ),
                "mean_degraded_over_normal_ratio": _mean(
                    [
                        i.degraded_over_normal_ratio
                        for i in items
                        if i.degraded_over_normal_ratio is not None
                    ]
                ),
                "max_scheduler_lateness_ms": max(
                    [i.max_lateness_ms for i in items if i.max_lateness_ms is not None],
                    default=None,
                ),
                "scheduler_valid_source_runs": sum(1 for i in items if i.scheduler_valid),
                "concurrency_valid_source_runs": sum(1 for i in items if i.concurrency_valid),
                "total_concurrency_saturation_events": sum(
                    i.concurrency_saturation_events or 0 for i in items
                ),
                "max_event_loop_lag_ms": max(
                    [i.event_loop_lag_max_ms for i in items if i.event_loop_lag_max_ms is not None],
                    default=None,
                ),
            }
        return output

    return {
        "root": root.as_posix(),
        "inventory": {
            "source_runs": len(summaries),
            "windows": sum(i.windows for i in summaries),
            "normal_windows": sum(i.normal_windows for i in summaries),
            "degraded_windows": sum(i.degraded_windows for i in summaries),
            "recovery_windows": sum(i.recovery_windows for i in summaries),
        },
        "classification_counts": {
            PRESERVED: sum(1 for i in summaries if i.classification == PRESERVED),
            NOT_PRESERVED: sum(1 for i in summaries if i.classification == NOT_PRESERVED),
            INVALID: sum(1 for i in summaries if i.classification == INVALID),
        },
        "by_workload_rate": group("rate_name"),
        "by_fault_profile": group("profile"),
        "source_runs": [asdict(summary) for summary in summaries],
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, default=Path("data/telemetry/phase-0.19"))
    parser.add_argument(
        "--report", type=Path, default=Path("data/telemetry/training/phase-0.19/rate-preservation.json")
    )
    parser.add_argument("--windows-per-phase", type=int, default=WINDOWS_PER_PHASE)
    args = parser.parse_args(argv)

    try:
        report = analyze_campaign(args.input_dir, windows_per_phase=args.windows_per_phase)
    except (FileNotFoundError, OSError, ValueError) as exc:
        print(f"Phase 0.19 analysis failed: {exc}", file=sys.stderr)
        return 1

    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Report: {args.report.as_posix()}")
    print(json.dumps(report["inventory"], indent=2))
    print(json.dumps(report["classification_counts"], indent=2))
    for name, stats in report["by_workload_rate"].items():
        print(
            f"{name}: offered={stats['offered_request_rate_rps']} "
            f"normal={stats['mean_normal_achieved_rps']} "
            f"degraded={stats['mean_degraded_achieved_rps']} "
            f"max_lateness_ms={stats['max_scheduler_lateness_ms']}"
        )
    return 0 if report["classification_counts"][INVALID] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
