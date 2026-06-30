"""Generate the latency-profile report + chart from `load_generator.py` output.

Reads `latency_results.json` (the structure written by load_generator.py),
renders a matplotlib chart of p50/p95/p99 vs load level, and emits a one-page
Markdown report containing the chart reference and a per-load-level table.
"""

from __future__ import annotations

import argparse
import json
import os
from typing import Any, Optional

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


def load_results(path: str) -> list[dict[str, Any]]:
    """Read the load-generator output and return its `results` list."""
    if not os.path.exists(path):
        raise FileNotFoundError(f"Results file not found: {path}")

    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Malformed JSON in {path}: {exc}") from exc

    if not isinstance(data, dict) or "results" not in data:
        raise ValueError(f"{path} does not contain a top-level 'results' key")
    if not isinstance(data["results"], list):
        raise ValueError(f"{path}['results'] must be a list")

    return data["results"]


def find_latency_knee(
    results: list[dict[str, Any]],
    ratio_threshold: float = 3.0,
    min_abs_derivative_ms: float = 1.0,
) -> Optional[dict[str, Any]]:
    """Identify the latency knee using a derivative-ratio criterion.

    The knee is the smallest load level at which the step-over-step
    derivative of p95 (Δp95 / Δload_level) exceeds `ratio_threshold` times
    the previous step's derivative. A floor of `min_abs_derivative_ms` is
    applied to the baseline derivative so that near-zero starting
    derivatives don't trigger spurious knees from noise alone.

    Falls back to the load level with the single largest derivative if no
    step crosses the threshold. Returns None if fewer than 3 levels exist.
    """
    if len(results) < 3:
        return None

    sorted_results = sorted(results, key=lambda r: r["load_level"])

    derivatives: list[float] = []
    for i in range(1, len(sorted_results)):
        prev, curr = sorted_results[i - 1], sorted_results[i]
        delta_load = curr["load_level"] - prev["load_level"]
        if delta_load <= 0:
            derivatives.append(0.0)
            continue
        derivatives.append((curr["p95_ms"] - prev["p95_ms"]) / delta_load)

    for i in range(1, len(derivatives)):
        baseline = max(derivatives[i - 1], min_abs_derivative_ms)
        if derivatives[i] > ratio_threshold * baseline:
            return {
                "load_level": sorted_results[i + 1]["load_level"],
                "derivative_ms_per_unit": derivatives[i],
                "prev_derivative_ms_per_unit": derivatives[i - 1],
                "ratio_threshold": ratio_threshold,
                "fallback": False,
            }

    if derivatives:
        max_idx = max(range(len(derivatives)), key=lambda i: derivatives[i])
        return {
            "load_level": sorted_results[max_idx + 1]["load_level"],
            "derivative_ms_per_unit": derivatives[max_idx],
            "prev_derivative_ms_per_unit": (
                derivatives[max_idx - 1] if max_idx > 0 else 0.0
            ),
            "ratio_threshold": ratio_threshold,
            "fallback": True,
        }

    return None


def render_chart(results: list[dict[str, Any]], chart_path: str) -> None:
    """Render p50/p95/p99 vs load_level to `chart_path` (PNG)."""
    sorted_results = sorted(results, key=lambda r: r["load_level"])
    load_levels = [r["load_level"] for r in sorted_results]
    p50 = [r["p50_ms"] for r in sorted_results]
    p95 = [r["p95_ms"] for r in sorted_results]
    p99 = [r["p99_ms"] for r in sorted_results]

    fig, ax = plt.subplots(figsize=(8, 5))
    ax.plot(load_levels, p50, marker="o", label="p50", color="#2ca02c")
    ax.plot(load_levels, p95, marker="o", label="p95", color="#ff7f0e")
    ax.plot(load_levels, p99, marker="o", label="p99", color="#d62728")

    knee = find_latency_knee(sorted_results)
    if knee is not None:
        knee_level = knee["load_level"]
        knee_result = next(r for r in sorted_results if r["load_level"] == knee_level)
        ax.axvline(knee_level, color="gray", linestyle="--", linewidth=1)
        ax.annotate(
            f"knee @ load={knee_level}",
            xy=(knee_level, knee_result["p95_ms"]),
            xytext=(10, 15),
            textcoords="offset points",
            arrowprops=dict(arrowstyle="->", color="gray"),
            fontsize=9,
            color="dimgray",
        )

    ax.set_xlabel("Concurrent load level (in-flight requests)")
    ax.set_ylabel("Latency (ms)")
    ax.set_title("Latency vs Load")
    ax.legend()
    ax.grid(True, alpha=0.3)
    fig.tight_layout()

    os.makedirs(os.path.dirname(chart_path) or ".", exist_ok=True)
    fig.savefig(chart_path, dpi=150)
    plt.close(fig)


def render_report(
    results: list[dict[str, Any]],
    chart_relpath: str,
    report_path: str,
) -> None:
    """Write the one-page Markdown report with table + chart reference."""
    sorted_results = sorted(results, key=lambda r: r["load_level"])

    table_lines = [
        "| load_level | p50 | p95 | p99 | error_rate |",
        "|---|---|---|---|---|",
    ]
    for r in sorted_results:
        table_lines.append(
            f"| {r['load_level']} | {r['p50_ms']:.2f} ms | {r['p95_ms']:.2f} ms | "
            f"{r['p99_ms']:.2f} ms | {r['error_rate']:.2%} |"
        )
    table_md = "\n".join(table_lines)

    knee = find_latency_knee(sorted_results)
    if knee is not None:
        knee_section = (
            f"The latency knee occurs at **load level {knee['load_level']}**. "
            "It was identified with a derivative-ratio criterion: the smallest "
            "load level at which the step-over-step derivative of p95 "
            f"(`Δp95 / Δload`) exceeds **{knee['ratio_threshold']}x** the prior "
            "step's derivative, with a 1.0 ms/unit floor applied to the "
            "baseline derivative so near-zero starting slopes don't trigger a "
            "false positive. At the knee, `Δp95/Δload` = "
            f"**{knee['derivative_ms_per_unit']:.2f} ms per unit of concurrency**, "
            f"versus **{knee['prev_derivative_ms_per_unit']:.2f} ms per unit** "
            "at the prior step."
        )
        if knee.get("fallback"):
            knee_section += (
                " No step crossed the configured ratio threshold, so the load "
                "level with the single largest p95 derivative is reported "
                "instead."
            )
    else:
        knee_section = (
            "Insufficient data points to compute a derivative-based knee "
            "(at least 3 load levels are required)."
        )

    max_error_rate = max((r["error_rate"] for r in sorted_results), default=0.0)
    error_note = (
        f"The peak observed error rate across all load levels was "
        f"**{max_error_rate:.2%}**. "
    )
    if max_error_rate < 0.01:
        error_note += (
            "Errors stayed near zero throughout the ramp, indicating the "
            "service degrades on latency before it degrades on availability."
        )
    else:
        error_note += (
            "Errors began appearing as load increased, suggesting the service "
            "is shedding or failing requests under saturation rather than "
            "only queueing them."
        )

    report = f"""# Latency Profile Report

## Summary

This report profiles the `/predict` endpoint's latency and error behavior
across a ramp of concurrent load levels, using p50/p95/p99 latency samples
collected by `load_generator.py` and error counts derived from per-request
response status.

Percentiles were computed with `statistics.quantiles(samples, n=100,
method='inclusive')`, which interpolates between the two nearest ranks and
is well suited to the moderate sample sizes (tens to low hundreds of
requests per level) used here.

## Results

{table_md}

![Latency vs Load]({chart_relpath})

## Latency Knee

{knee_section}

## Analysis

As concurrency increases, p95 and p99 latency grow faster than p50, which is
expected: a small number of slow requests queue behind the bulk of fast ones
once the service approaches saturation. {error_note}

Taken together, the knee location is the practical capacity boundary for
this service under the tested workload: load levels below the knee can be
served with predictable tail latency, while load levels at or above the
knee show disproportionate tail-latency growth and should trigger
autoscaling, request shedding, or capacity planning review.
"""

    os.makedirs(os.path.dirname(report_path) or ".", exist_ok=True)
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(report)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="M11 Stretch-Tue report writer")
    p.add_argument("--input", default="latency_results.json")
    p.add_argument("--report-out", default="latency-profile-report.md")
    p.add_argument("--chart-out", default="charts/latency-vs-load.png")
    return p.parse_args()


def main() -> None:
    args = parse_args()
    results = load_results(args.input)
    os.makedirs(os.path.dirname(args.chart_out) or ".", exist_ok=True)
    render_chart(results, args.chart_out)
    chart_relpath = os.path.relpath(
    args.chart_out, start=os.path.dirname(args.report_out) or "."
    ).replace(os.sep, "/")
    render_report(results, chart_relpath, args.report_out)
    print(f"Wrote {args.report_out} and {args.chart_out}")


if __name__ == "__main__":
    main()