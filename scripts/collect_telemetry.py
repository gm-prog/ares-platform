"""Collect one real payment-traffic window into a JSONL dataset."""

import argparse

try:
    from payment_telemetry import append_observation, collect_observation, new_run_path
except ModuleNotFoundError:  # Importable as scripts.collect_telemetry in tests.
    from scripts.payment_telemetry import (
        append_observation,
        collect_observation,
        new_run_path,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--payment-url", default="http://127.0.0.1:8002")
    parser.add_argument("--anomaly-url", default="http://127.0.0.1:8001")
    parser.add_argument("--requests", type=int, default=20, dest="request_count")
    parser.add_argument("--interval", type=float, default=0.1, dest="interval_seconds")
    parser.add_argument("--windows", type=int, default=1, help="Number of windows to append")
    parser.add_argument("--phase", required=True, choices=("normal", "degraded", "recovery"))
    parser.add_argument("--output", help="Append to this JSONL path")
    args = parser.parse_args()
    if args.windows < 1:
        parser.error("--windows must be at least 1")

    output = args.output or str(new_run_path())
    for index in range(args.windows):
        observation = collect_observation(
            payment_service_url=args.payment_url,
            anomaly_service_url=args.anomaly_url,
            request_count=args.request_count,
            request_interval_seconds=args.interval_seconds,
            experiment_phase=args.phase,
        )
        append_observation(output, observation)
        print(
            f"Saved observation {index + 1}/{args.windows} to {output}: "
            f"requests={observation.request_count} errors={observation.error_count} "
            f"error_rate_pct={observation.error_rate_pct:.2f} "
            f"avg_latency_ms={observation.avg_latency_ms:.2f}"
        )
        if observation.detector_evaluated:
            print(f"Detector result: {observation.detector_result}")
        else:
            print(f"Detector skipped: {observation.detector_skip_reason}")


if __name__ == "__main__":
    main()
