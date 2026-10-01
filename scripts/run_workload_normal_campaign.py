"""Collect repeated normal-only telemetry runs at requested workload presets."""

from __future__ import annotations

import argparse
import math
from pathlib import Path
import sys
from typing import Any

import requests

try:
    from payment_telemetry import (
        append_observation,
        collect_observation,
        load_observations_detailed,
    )
except ModuleNotFoundError:  # Importable as scripts.run_workload_normal_campaign in tests.
    from scripts.payment_telemetry import (
        append_observation,
        collect_observation,
        load_observations_detailed,
    )

WORKLOAD_PRESETS: dict[str, float] = {
    "low": 0.20,
    "medium": 0.10,
    "high": 0.05,
}


class WorkloadCampaignError(RuntimeError):
    """Identify which workload preset and run failed so partial evidence is explicit."""


def _require_positive_int(name: str, value: Any) -> None:
    if type(value) is not int or value < 1:
        raise ValueError(f"{name} must be a positive integer")


def _require_nonnegative_interval(name: str, value: float) -> None:
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be finite and nonnegative")


def check_services(payment_url: str, anomaly_url: str) -> None:
    for name, url in (("payment", payment_url), ("anomaly", anomaly_url)):
        response = requests.get(f"{url.rstrip('/')}/healthz", timeout=5)
        response.raise_for_status()
        print(f"{name} service available: {url}")


def run_path(output_dir: Path, preset: str, run: int) -> Path:
    return output_dir / preset / f"independent-{run:02d}.jsonl"


def _run_inventory(path: Path) -> dict[str, Any]:
    rows, issues, _blank_lines = load_observations_detailed(path)
    for issue in issues:
        print(f"Invalid observation: {issue}", file=sys.stderr)
    observations = [row.observation for row in rows]
    if issues or not observations:
        raise RuntimeError(f"campaign output failed JSONL validation: {path}")
    non_normal = sum(item.experiment_phase != "normal" for item in observations)
    if non_normal:
        raise RuntimeError(f"campaign output contains {non_normal} non-normal observation(s)")
    rates = [
        item.request_count / item.window_seconds
        for item in observations
        if item.window_seconds > 0
    ]
    return {
        "total_observations": len(observations),
        "total_requests": sum(item.request_count for item in observations),
        "total_errors": sum(item.error_count for item in observations),
        "average_request_rate_rps": sum(rates) / len(rates) if rates else None,
        "valid_jsonl": True,
        "all_normal_phase": True,
    }


def run_workload_normal_campaigns(
    *,
    output_dir: Path,
    runs_per_preset: int = 3,
    windows_per_run: int = 8,
    request_count: int = 10,
    low_interval_seconds: float = WORKLOAD_PRESETS["low"],
    medium_interval_seconds: float = WORKLOAD_PRESETS["medium"],
    high_interval_seconds: float = WORKLOAD_PRESETS["high"],
    payment_url: str = "http://127.0.0.1:8002",
    anomaly_url: str = "http://127.0.0.1:8001",
) -> list[dict[str, Any]]:
    """Collect normal-only runs sequentially with one source file per run.

    Intervals are requested traffic settings only; achieved request rate is
    derived later from recorded telemetry. Payment fault configuration is
    never changed by this normal-load campaign.
    """
    _require_positive_int("runs_per_preset", runs_per_preset)
    _require_positive_int("windows_per_run", windows_per_run)
    _require_positive_int("request_count", request_count)
    intervals = {
        "low": low_interval_seconds,
        "medium": medium_interval_seconds,
        "high": high_interval_seconds,
    }
    for preset, interval in intervals.items():
        _require_nonnegative_interval(f"{preset} interval", interval)

    planned = [
        run_path(output_dir, preset, run)
        for preset in WORKLOAD_PRESETS
        for run in range(1, runs_per_preset + 1)
    ]
    existing = [path for path in planned if path.exists() and path.stat().st_size > 0]
    if existing:
        raise FileExistsError(f"Refusing to overwrite non-empty run file: {existing[0]}")

    check_services(payment_url, anomaly_url)

    results = []
    for preset in WORKLOAD_PRESETS:
        interval = intervals[preset]
        for run in range(1, runs_per_preset + 1):
            output = run_path(output_dir, preset, run)
            try:
                for window in range(1, windows_per_run + 1):
                    observation = collect_observation(
                        payment_service_url=payment_url,
                        anomaly_service_url=anomaly_url,
                        request_count=request_count,
                        request_interval_seconds=interval,
                        experiment_phase="normal",
                    )
                    append_observation(output, observation)
                    request_rate = (
                        observation.request_count / observation.window_seconds
                        if observation.window_seconds > 0
                        else None
                    )
                    print(
                        f"{preset} run {run}/{runs_per_preset} window {window}/{windows_per_run}: "
                        f"requests={observation.request_count} errors={observation.error_count} "
                        f"error_rate_pct={observation.error_rate_pct:.2f} "
                        f"avg_latency_ms={observation.avg_latency_ms:.2f} "
                        f"request_rate_rps={request_rate if request_rate is not None else 'n/a'}"
                    )
                inventory = _run_inventory(output)
            except Exception as exc:
                raise WorkloadCampaignError(
                    f"{preset} run {run}/{runs_per_preset} failed ({output}): {exc}"
                ) from exc
            results.append(
                {
                    "preset": preset,
                    "requested_interval_seconds": interval,
                    "run": run,
                    "source": output.as_posix(),
                    "inventory": inventory,
                }
            )
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=Path("data/telemetry/phase-0.17"))
    parser.add_argument("--runs-per-preset", type=int, default=3)
    parser.add_argument("--windows", type=int, default=8, dest="windows_per_run")
    parser.add_argument("--requests", type=int, default=10, dest="request_count")
    parser.add_argument(
        "--low-interval",
        type=float,
        default=WORKLOAD_PRESETS["low"],
        dest="low_interval_seconds",
        help="Requested seconds between requests for the low preset (default: 0.20)",
    )
    parser.add_argument(
        "--medium-interval",
        type=float,
        default=WORKLOAD_PRESETS["medium"],
        dest="medium_interval_seconds",
        help="Requested seconds between requests for the medium preset (default: 0.10)",
    )
    parser.add_argument(
        "--high-interval",
        type=float,
        default=WORKLOAD_PRESETS["high"],
        dest="high_interval_seconds",
        help="Requested seconds between requests for the high preset (default: 0.05)",
    )
    parser.add_argument("--payment-url", default="http://127.0.0.1:8002")
    parser.add_argument("--anomaly-url", default="http://127.0.0.1:8001")
    args = parser.parse_args()
    try:
        results = run_workload_normal_campaigns(
            output_dir=args.output_dir,
            runs_per_preset=args.runs_per_preset,
            windows_per_run=args.windows_per_run,
            request_count=args.request_count,
            low_interval_seconds=args.low_interval_seconds,
            medium_interval_seconds=args.medium_interval_seconds,
            high_interval_seconds=args.high_interval_seconds,
            payment_url=args.payment_url,
            anomaly_url=args.anomaly_url,
        )
    except (
        WorkloadCampaignError,
        FileExistsError,
        OSError,
        ValueError,
        requests.RequestException,
    ) as exc:
        print(f"Normal workload campaign collection failed: {exc}", file=sys.stderr)
        return 1
    for result in results:
        print(f"{result['preset']} run {result['run']}: {result['source']}")
        for key, value in result["inventory"].items():
            print(f"  {key}: {value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
