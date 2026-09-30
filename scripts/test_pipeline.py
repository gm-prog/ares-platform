"""Run normal, degraded, and recovery traffic windows against local ARES services."""

import argparse
from pathlib import Path
import sys

import requests

from payment_telemetry import append_observation, collect_observation, new_run_path

PAYMENT_SERVICE_URL = "http://127.0.0.1:8002"
ANOMALY_SERVICE_URL = "http://127.0.0.1:8001"


def check_service_health(payment_url: str, anomaly_url: str) -> None:
    for name, url in (
        ("Payment Target", payment_url),
        ("Anomaly Detector", anomaly_url),
    ):
        try:
            response = requests.get(f"{url.rstrip('/')}/healthz", timeout=3)
            response.raise_for_status()
        except requests.RequestException as exc:
            raise RuntimeError(f"Could not connect to {name} at {url}: {exc}") from exc
        print(f"[OK] {name} is available at {url}")


def configure_faults(payment_url: str, latency_ms: float, error_rate_pct: float) -> None:
    response = requests.post(
        f"{payment_url.rstrip('/')}/api/v1/faults/configure",
        json={"inject_latency_ms": latency_ms, "error_rate_pct": error_rate_pct},
        timeout=5,
    )
    response.raise_for_status()


def run_traffic_cycle(
    name: str,
    phase: str,
    *,
    payment_url: str,
    anomaly_url: str,
    output_path: Path,
    request_count: int,
    interval_seconds: float,
) -> None:
    observation = collect_observation(
        payment_service_url=payment_url,
        anomaly_service_url=anomaly_url,
        request_count=request_count,
        request_interval_seconds=interval_seconds,
        experiment_phase=phase,
    )
    append_observation(output_path, observation)
    print(
        f"{name}: requests={observation.request_count}, "
        f"errors={observation.error_count}, "
        f"error_rate={observation.error_rate_pct:.1f}%, "
        f"avg_latency={observation.avg_latency_ms:.1f} ms"
    )
    if observation.detector_evaluated:
        print(f"  detector: {observation.detector_result}")
    else:
        print(f"  detector skipped: {observation.detector_skip_reason}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--payment-url", default=PAYMENT_SERVICE_URL)
    parser.add_argument("--anomaly-url", default=ANOMALY_SERVICE_URL)
    parser.add_argument("--requests", type=int, default=20, dest="request_count")
    parser.add_argument("--interval", type=float, default=0.1, dest="interval_seconds")
    parser.add_argument("--output", help="Append observations to this JSONL file")
    args = parser.parse_args()

    output_path = Path(args.output) if args.output else new_run_path()
    try:
        check_service_health(args.payment_url, args.anomaly_url)
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 1

    phases = (
        ("Normal", "normal", 0.0, 0.0),
        ("Degraded", "degraded", 500.0, 50.0),
        ("Recovery", "recovery", 0.0, 0.0),
    )
    try:
        for name, phase, latency_ms, error_rate_pct in phases:
            configure_faults(args.payment_url, latency_ms, error_rate_pct)
            run_traffic_cycle(
                name,
                phase,
                payment_url=args.payment_url,
                anomaly_url=args.anomaly_url,
                output_path=output_path,
                request_count=args.request_count,
                interval_seconds=args.interval_seconds,
            )
    finally:
        configure_faults(args.payment_url, 0.0, 0.0)

    print(f"Saved three observations to {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
