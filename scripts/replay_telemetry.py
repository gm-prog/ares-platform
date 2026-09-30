"""Inspect a recorded telemetry JSONL dataset and optionally re-evaluate it."""

import argparse

from payment_telemetry import load_observations, replay_observations


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", help="Path to a telemetry JSONL file")
    parser.add_argument("--evaluate", action="store_true", help="Send complete rows to the detector")
    parser.add_argument("--anomaly-url", default="http://127.0.0.1:8001")
    args = parser.parse_args()

    observations, errors = load_observations(args.dataset)
    evaluated = sum(item.detector_evaluated for item in observations)
    skipped = len(observations) - evaluated
    print(
        f"Loaded {len(observations)} observations; "
        f"originally detector-evaluated={evaluated}, skipped={skipped}, invalid={len(errors)}"
    )
    for error in errors:
        print(f"Invalid row: {error}")

    if args.evaluate:
        count, replay_errors = replay_observations(
            observations, evaluate=True, anomaly_service_url=args.anomaly_url
        )
        print(f"Re-evaluated {count} observations")
        for error in replay_errors:
            print(error)


if __name__ == "__main__":
    main()
