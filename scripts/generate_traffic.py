import argparse
import asyncio
import logging

import httpx


DEFAULT_ENDPOINTS = ("/api/v1/resource", "/health")


async def request_loop(base_url: str, interval_sec: float) -> None:
    async with httpx.AsyncClient(base_url=base_url, timeout=10.0) as client:
        while True:
            for endpoint in DEFAULT_ENDPOINTS:
                try:
                    response = await client.get(endpoint)
                    logging.info(
                        "requested %s status=%s", endpoint, response.status_code
                    )
                except httpx.HTTPError as exc:
                    logging.warning("request failed %s error=%s", endpoint, exc)

            await asyncio.sleep(interval_sec)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate baseline ARES traffic.")
    parser.add_argument(
        "--base-url",
        default="http://localhost:8000",
        help="Base URL for the ARES service.",
    )
    parser.add_argument(
        "--interval-sec",
        type=float,
        default=1.0,
        help="Delay between request batches.",
    )
    return parser.parse_args()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    args = parse_args()
    asyncio.run(request_loop(args.base_url, args.interval_sec))


if __name__ == "__main__":
    main()
