# Latency Profile Report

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

| load_level | p50 | p95 | p99 | error_rate |
|---|---|---|---|---|
| 1 | 26.63 ms | 35.39 ms | 41.96 ms | 0.00% |
| 5 | 13.53 ms | 35.46 ms | 41.70 ms | 1.00% |
| 10 | 37.77 ms | 71.86 ms | 89.85 ms | 1.00% |
| 25 | 123.85 ms | 403.09 ms | 593.67 ms | 1.00% |
| 50 | 200.75 ms | 499.77 ms | 546.62 ms | 2.00% |

![Latency vs Load](charts/latency-vs-load.png)

## Latency Knee

The latency knee occurs at **load level 10**. It was identified with a derivative-ratio criterion: the smallest load level at which the step-over-step derivative of p95 (`Δp95 / Δload`) exceeds **3.0x** the prior step's derivative, with a 1.0 ms/unit floor applied to the baseline derivative so near-zero starting slopes don't trigger a false positive. At the knee, `Δp95/Δload` = **7.28 ms per unit of concurrency**, versus **0.02 ms per unit** at the prior step.

## Analysis

As concurrency increases, p95 and p99 latency grow faster than p50, which is
expected: a small number of slow requests queue behind the bulk of fast ones
once the service approaches saturation. The peak observed error rate across all load levels was **2.00%**. Errors began appearing as load increased, suggesting the service is shedding or failing requests under saturation rather than only queueing them.

Taken together, the knee location is the practical capacity boundary for
this service under the tested workload: load levels below the knee can be
served with predictable tail latency, while load levels at or above the
knee show disproportionate tail-latency growth and should trigger
autoscaling, request shedding, or capacity planning review.
