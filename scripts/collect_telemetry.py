"""Collect one real payment-traffic window into a JSONL dataset.

The local JSONL record is always written first and is never modified by
ingestion. Passing ``--incident-service-url`` additionally publishes the
operational subset of each observation to the Phase 0.24 incident service; a
failed publication is reported and makes the command exit non-zero, while the
locally recorded observation is kept exactly as written.
"""

import argparse
import sys
from pathlib import Path

try:
    from payment_telemetry import (
        append_observation,
        collect_observation,
        new_run_path,
        publish_observation,
    )
except ModuleNotFoundError:  # Importable as scripts.collect_telemetry in tests.
    from scripts.payment_telemetry import (
        append_observation,
        collect_observation,
        new_run_path,
        publish_observation,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--payment-url", default="http://127.0.0.1:8002")
    parser.add_argument("--anomaly-url", default="http://127.0.0.1:8001")
    parser.add_argument("--requests", type=int, default=20, dest="request_count")
    parser.add_argument("--interval", type=float, default=0.1, dest="interval_seconds")
    parser.add_argument("--windows", type=int, default=1, help="Number of windows to append")
    parser.add_argument("--phase", required=True, choices=("normal", "degraded", "recovery"))
    parser.add_argument("--output", help="Append to this JSONL path")
    parser.add_argument(
        "--incident-service-url",
        default=None,
        help=(
            "Optional incident service base URL; when supplied, each operational "
            "observation is published there in one bounded attempt"
        ),
    )
    parser.add_argument(
        "--ingest-timeout",
        type=float,
        default=5.0,
        help="Timeout in seconds for each ingestion request",
    )
    parser.add_argument(
        "--source-run",
        default=None,
        help="Optional run label sent as source_run (defaults to the output file name)",
    )
    args = parser.parse_args()
    if args.windows < 1:
        parser.error("--windows must be at least 1")
    if args.ingest_timeout <= 0:
        parser.error("--ingest-timeout must be greater than 0")

    output = args.output or str(new_run_path())
    publication_failures = 0
    for index in range(args.windows):
        observation = collect_observation(
            payment_service_url=args.payment_url,
            anomaly_service_url=args.anomaly_url,
            request_count=args.request_count,
            request_interval_seconds=args.interval_seconds,
            experiment_phase=args.phase,
        )
        # Durable local record first: ingestion never rewrites or removes it.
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

        if args.incident_service_url:
            source_run = args.source_run or Path(output).stem
            outcome = publish_observation(
                observation,
                incident_service_url=args.incident_service_url,
                source_run=source_run,
                timeout_seconds=args.ingest_timeout,
            )
            print(outcome.describe())
            if not outcome.ok:
                publication_failures += 1
                print(
                    f"Ingestion failure {publication_failures}: the local observation "
                    f"was already appended to {output} and was left unchanged",
                    file=sys.stderr,
                )

    if publication_failures:
        print(
            f"Ingestion failed for {publication_failures} of {args.windows} "
            "observation(s); local records are unchanged",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
