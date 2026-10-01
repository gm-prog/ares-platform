"""Run a controlled normal/degraded/recovery payment telemetry campaign."""

from __future__ import annotations

import argparse
from collections import Counter
import math
from pathlib import Path
import sys

import requests

try:
    from payment_telemetry import (
        append_observation,
        collect_observation,
        load_observations_detailed,
        new_run_path,
    )
except ModuleNotFoundError:  # Importable as scripts.run_telemetry_campaign in tests.
    from scripts.payment_telemetry import (
        append_observation,
        collect_observation,
        load_observations_detailed,
        new_run_path,
    )

PHASES = (
    ("normal", 0.0, 0.0),
    ("degraded", 500.0, 50.0),
    ("recovery", 0.0, 0.0),
)


def check_services(payment_url: str, anomaly_url: str) -> None:
    for name, url in (("payment", payment_url), ("anomaly", anomaly_url)):
        response = requests.get(f"{url.rstrip('/')}/healthz", timeout=5)
        response.raise_for_status()
        print(f"{name} service available: {url}")


def configure_faults(payment_url: str, latency_ms: float, error_rate_pct: float) -> None:
    response = requests.post(
        f"{payment_url.rstrip('/')}/api/v1/faults/configure",
        json={"inject_latency_ms": latency_ms, "error_rate_pct": error_rate_pct},
        timeout=5,
    )
    response.raise_for_status()


def campaign(
    *,
    payment_url: str,
    anomaly_url: str,
    output: Path,
    windows_per_phase: int,
    request_count: int,
    interval_seconds: float,
    degraded_latency_ms: float = 500.0,
    degraded_error_rate_pct: float = 50.0,
) -> dict[str, int | float | bool | None]:
    if not math.isfinite(degraded_latency_ms) or degraded_latency_ms < 0:
        raise ValueError("degraded latency must be finite and nonnegative")
    if (
        not math.isfinite(degraded_error_rate_pct)
        or not 0 <= degraded_error_rate_pct <= 100
    ):
        raise ValueError("degraded error rate must be between 0 and 100")
    check_services(payment_url, anomaly_url)
    if output.exists() and output.stat().st_size:
        raise FileExistsError(f"Refusing to append a campaign to existing data: {output}")

    try:
        phases = (
            PHASES[0],
            ("degraded", degraded_latency_ms, degraded_error_rate_pct),
            PHASES[2],
        )
        for phase, latency_ms, error_rate_pct in phases:
            configure_faults(payment_url, latency_ms, error_rate_pct)
            for index in range(windows_per_phase):
                observation = collect_observation(
                    payment_service_url=payment_url,
                    anomaly_service_url=anomaly_url,
                    request_count=request_count,
                    request_interval_seconds=interval_seconds,
                    experiment_phase=phase,
                )
                append_observation(output, observation)
                request_rate = observation.request_count / observation.window_seconds if observation.window_seconds else None
                print(
                    f"{phase} {index + 1}/{windows_per_phase}: "
                    f"requests={observation.request_count} errors={observation.error_count} "
                    f"latency_ms={observation.avg_latency_ms:.2f} "
                    f"request_rate_rps={request_rate if request_rate is not None else 'n/a'}"
                )
    finally:
        configure_faults(payment_url, 0.0, 0.0)

    return inventory(output)


def inventory(path: Path) -> dict[str, int | float | bool | None]:
    rows, issues, _blank_lines = load_observations_detailed(path)
    if issues:
        for issue in issues:
            print(f"Invalid observation: {issue}", file=sys.stderr)
    observations = [row.observation for row in rows]
    phases = Counter(item.experiment_phase for item in observations)
    total_requests = sum(item.request_count for item in observations)
    total_errors = sum(item.error_count for item in observations)
    rates = [item.request_count / item.window_seconds for item in observations if item.window_seconds > 0]
    return {
        "total_observations": len(observations),
        "normal_observations": phases["normal"],
        "degraded_observations": phases["degraded"],
        "recovery_observations": phases["recovery"],
        "total_requests": total_requests,
        "total_errors": total_errors,
        "packet_loss_available": sum(item.packet_loss_pct is not None for item in observations),
        "cpu_available": sum(item.cpu_usage_pct is not None for item in observations),
        "average_request_rate_rps": sum(rates) / len(rates) if rates else None,
        "valid_jsonl": not issues and len(observations) > 0,
        "phase_metadata_present": all(item.experiment_phase is not None for item in observations),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--payment-url", default="http://127.0.0.1:8002")
    parser.add_argument("--anomaly-url", default="http://127.0.0.1:8001")
    parser.add_argument("--windows-per-phase", type=int, default=10)
    parser.add_argument("--requests", type=int, default=10, dest="request_count")
    parser.add_argument("--interval", type=float, default=0.1, dest="interval_seconds")
    parser.add_argument("--degraded-latency-ms", type=float, default=500.0)
    parser.add_argument("--degraded-error-rate-pct", type=float, default=50.0)
    parser.add_argument("--output")
    args = parser.parse_args()
    if args.windows_per_phase < 1 or args.request_count < 1 or args.interval_seconds < 0:
        parser.error("windows and requests must be positive; interval must be nonnegative")
    if not math.isfinite(args.degraded_latency_ms) or args.degraded_latency_ms < 0:
        parser.error("--degraded-latency-ms must be finite and nonnegative")
    if (
        not math.isfinite(args.degraded_error_rate_pct)
        or not 0 <= args.degraded_error_rate_pct <= 100
    ):
        parser.error("--degraded-error-rate-pct must be between 0 and 100")

    output = Path(args.output) if args.output else new_run_path()
    try:
        result = campaign(
            payment_url=args.payment_url,
            anomaly_url=args.anomaly_url,
            output=output,
            windows_per_phase=args.windows_per_phase,
            request_count=args.request_count,
            interval_seconds=args.interval_seconds,
            degraded_latency_ms=args.degraded_latency_ms,
            degraded_error_rate_pct=args.degraded_error_rate_pct,
        )
    except (requests.RequestException, OSError, RuntimeError) as exc:
        print(f"Campaign failed: {exc}", file=sys.stderr)
        return 1

    print(f"Dataset: {output}")
    for key, value in result.items():
        print(f"{key}: {value}")
    return 0 if result["valid_jsonl"] and result["phase_metadata_present"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
