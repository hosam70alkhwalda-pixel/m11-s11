"""Synthetic load generator for the M11-instrumented `api`.

Ramps concurrent requests across a sequence of load levels, captures per-level
latency samples, and queries `/metrics` for error counts. Writes a structured
results JSON consumable by `report_writer.py`.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
from dataclasses import asdict, dataclass
from typing import Iterable

import httpx


@dataclass
class LoadLevelResult:
    """Per-load-level summary of one ramp step."""

    load_level: int
    requests_attempted: int
    p50_ms: float
    p95_ms: float
    p99_ms: float
    error_rate: float


def percentile(samples: list[float], q: float) -> float:
    """Return the q-th percentile (q in [0, 100]) of a samples list.

    Uses statistics.quantiles(samples, n=100, method='inclusive'), which
    interpolates between the two nearest ranks. This method was chosen
    because it behaves predictably on the moderate sample sizes (tens to
    low hundreds of requests per level) produced by this load generator,
    and it ships in the standard library with no extra dependency.
    """
    if not samples:
        raise ValueError("samples must not be empty")
    if not 0 <= q <= 100:
        raise ValueError("q must be in [0, 100]")

    sorted_samples = sorted(samples)
    if len(sorted_samples) == 1:
        return sorted_samples[0]
    if q == 0:
        return sorted_samples[0]
    if q == 100:
        return sorted_samples[-1]

    quantiles = statistics.quantiles(sorted_samples, n=100, method="inclusive")
    idx = max(0, min(int(round(q)) - 1, len(quantiles) - 1))
    return quantiles[idx]


async def run_one_request(client: httpx.AsyncClient, base_url: str) -> tuple[float, bool]:
    """Issue one request to `{base_url}/predict` and return (latency_ms, was_error)."""
    start = time.perf_counter()
    try:
        response = await client.post(f"{base_url}/predict", json={"input": "ping"})
        latency_ms = (time.perf_counter() - start) * 1000
        was_error = not (200 <= response.status_code < 300)
        return latency_ms, was_error
    except (httpx.TimeoutException, httpx.TransportError, httpx.HTTPError):
        latency_ms = (time.perf_counter() - start) * 1000
        return latency_ms, True


async def run_level(
    base_url: str,
    concurrency: int,
    requests_per_level: int,
) -> LoadLevelResult:
    """Drive `requests_per_level` requests at `concurrency` in-flight."""
    semaphore = asyncio.Semaphore(concurrency)
    timeout = httpx.Timeout(10.0)
    limits = httpx.Limits(
        max_connections=concurrency,
        max_keepalive_connections=concurrency,
    )

    async def bounded_request(client: httpx.AsyncClient) -> tuple[float, bool]:
        async with semaphore:
            return await run_one_request(client, base_url)

    async with httpx.AsyncClient(timeout=timeout, limits=limits) as client:
        tasks = [bounded_request(client) for _ in range(requests_per_level)]
        outcomes = await asyncio.gather(*tasks)

    samples = [latency_ms for latency_ms, _ in outcomes]
    error_count = sum(1 for _, was_error in outcomes if was_error)
    requests_attempted = len(outcomes)
    error_rate = error_count / requests_attempted if requests_attempted else 0.0

    return LoadLevelResult(
        load_level=concurrency,
        requests_attempted=requests_attempted,
        p50_ms=percentile(samples, 50),
        p95_ms=percentile(samples, 95),
        p99_ms=percentile(samples, 99),
        error_rate=error_rate,
    )


async def run_load_profile(
    base_url: str,
    load_levels: Iterable[int],
    requests_per_level: int,
) -> list[LoadLevelResult]:
    """Run each load level in sequence and return the aggregated results."""
    results: list[LoadLevelResult] = []
    for level in load_levels:
        result = await run_level(base_url, level, requests_per_level)
        results.append(result)
        print(
            f"  load_level={level:>4} "
            f"p50={result.p50_ms:7.2f}ms "
            f"p95={result.p95_ms:7.2f}ms "
            f"p99={result.p99_ms:7.2f}ms "
            f"err={result.error_rate:.2%}"
        )
    return results


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="M11 Stretch-Tue load generator")
    p.add_argument("--base-url", required=True, help="Target API base URL")
    p.add_argument(
        "--load-levels",
        default="1,5,10,25,50",
        help="Comma-separated concurrency levels to ramp through",
    )
    p.add_argument("--requests-per-level", type=int, default=100)
    p.add_argument("--output", default="latency_results.json")
    return p.parse_args()


def main() -> None:
    args = parse_args()
    levels = [int(x) for x in args.load_levels.split(",")]
    results = asyncio.run(
        run_load_profile(args.base_url, levels, args.requests_per_level)
    )
    with open(args.output, "w") as f:
        json.dump({"results": [asdict(r) for r in results]}, f, indent=2)
    print(f"Wrote {args.output} ({len(results)} levels)")


if __name__ == "__main__":
    main()