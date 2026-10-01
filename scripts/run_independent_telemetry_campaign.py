"""Collect multiple controlled campaigns into separate source/run files."""

from __future__ import annotations

import argparse
import math
from pathlib import Path
import sys
from typing import Any

try:
    from run_telemetry_campaign import campaign
except ModuleNotFoundError:  # Importable as scripts.run_independent_telemetry_campaign.
    from scripts.run_telemetry_campaign import campaign


class CampaignRunError(RuntimeError):
    """Identify which numbered campaign failed so partial evidence is explicit."""


def run_independent_campaigns(
    *,
    runs: int,
    output_dir: Path,
    payment_url: str = "http://127.0.0.1:8002",
    anomaly_url: str = "http://127.0.0.1:8001",
    windows_per_phase: int = 10,
    request_count: int = 10,
    interval_seconds: float = 0.1,
    degraded_latency_ms: float = 500.0,
    degraded_error_rate_pct: float = 50.0,
) -> list[dict[str, Any]]:
    """Run sequential campaigns, preserving one source file per invocation."""
    if type(runs) is not int or runs < 1:
        raise ValueError("runs must be a positive integer")
    if windows_per_phase < 1 or request_count < 1 or interval_seconds < 0:
        raise ValueError("windows and requests must be positive; interval must be nonnegative")
    if not math.isfinite(degraded_latency_ms) or degraded_latency_ms < 0:
        raise ValueError("degraded latency must be finite and nonnegative")
    if (
        not math.isfinite(degraded_error_rate_pct)
        or not 0 <= degraded_error_rate_pct <= 100
    ):
        raise ValueError("degraded error rate must be between 0 and 100")
    output_dir.mkdir(parents=True, exist_ok=True)
    outputs = [output_dir / f"independent-{index:02d}.jsonl" for index in range(1, runs + 1)]
    existing = [path for path in outputs if path.exists() and path.stat().st_size > 0]
    if existing:
        raise FileExistsError(f"Refusing to overwrite non-empty run file: {existing[0]}")

    results = []
    for index, output in enumerate(outputs, 1):
        try:
            inventory = campaign(
                payment_url=payment_url,
                anomaly_url=anomaly_url,
                output=output,
                windows_per_phase=windows_per_phase,
                request_count=request_count,
                interval_seconds=interval_seconds,
                degraded_latency_ms=degraded_latency_ms,
                degraded_error_rate_pct=degraded_error_rate_pct,
            )
            if not inventory.get("valid_jsonl") or not inventory.get("phase_metadata_present"):
                raise RuntimeError("campaign output failed JSONL or phase metadata validation")
        except Exception as exc:
            raise CampaignRunError(
                f"run {index}/{runs} failed ({output}): {exc}"
            ) from exc
        results.append({"run": index, "source": output.as_posix(), "inventory": inventory})
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=6)
    parser.add_argument("--output-dir", type=Path, default=Path("data/telemetry/phase-0.15"))
    parser.add_argument("--payment-url", default="http://127.0.0.1:8002")
    parser.add_argument("--anomaly-url", default="http://127.0.0.1:8001")
    parser.add_argument("--windows-per-phase", type=int, default=8)
    parser.add_argument("--requests", type=int, default=10, dest="request_count")
    parser.add_argument("--interval", type=float, default=0.1, dest="interval_seconds")
    parser.add_argument("--degraded-latency-ms", type=float, default=500.0)
    parser.add_argument("--degraded-error-rate-pct", type=float, default=50.0)
    args = parser.parse_args()
    try:
        results = run_independent_campaigns(
            runs=args.runs,
            output_dir=args.output_dir,
            payment_url=args.payment_url,
            anomaly_url=args.anomaly_url,
            windows_per_phase=args.windows_per_phase,
            request_count=args.request_count,
            interval_seconds=args.interval_seconds,
            degraded_latency_ms=args.degraded_latency_ms,
            degraded_error_rate_pct=args.degraded_error_rate_pct,
        )
    except (CampaignRunError, FileExistsError, OSError, ValueError) as exc:
        print(f"Independent campaign collection failed: {exc}", file=sys.stderr)
        return 1
    for result in results:
        print(f"Run {result['run']}: {result['source']}")
        for key, value in result["inventory"].items():
            print(f"  {key}: {value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
