# Phase 0.19.4 — Synthetic Scheduler Attribution Evidence

## Identity

- Phase: 0.19.4 (synthetic A/B scheduler attribution)
- Code commit: `857ad1ab33fdc6dcaa98536b697d38134a405b32`
- Scheduler, gate, fine-wait, rates: unchanged; this is a measurement-only harness
  (`scripts/test_phase_0_19_4_synthetic_scheduler.py`).

**Provenance note.** The original Phase 0.19.4 run's output was git-ignored and was lost when the
sandbox rolled back. It was re-executed unchanged in a later session; the numbers below are from
that re-execution, not from the earlier report. They differ from the earlier reported figures (see
"Comparison with the first execution"), which is itself evidence about run-to-run variability.

## Environment

- OS: Linux 6.1.158+ x86_64 · Python 3.11.2 · 2 CPUs · Docker unavailable
- No HTTP, no payment service, no network: synthetic asyncio workload only.

## Configuration

| parameter | value |
|---|---|
| target rate | 16 RPS |
| window | 5 s |
| planned starts / window | 80 |
| runs × windows | 3 × 10 per condition |
| fine-wait | 20 ms |
| scheduler gate | 6.25 ms (unchanged) |
| GC quiescing | ON |
| loop-lag + tail diagnostics | ON |
| workload | `await asyncio.sleep(0)`; no HTTP, no semaphore |

Both conditions ran in the same process, same event loop, same `perf_counter` clock, over the
identical deadline grid, sequentially.

## Inventory

```
Condition A (existing wait_until_deadline): 30 windows, 2400 attempts
Condition B (loop.call_at control):         30 windows, 2400 attempts
```

## Results — scheduler lateness (ms)

| condition | mean | median | p95 | p99 | max | breach windows | breach requests | loop-lag max |
|---|---|---|---|---|---|---|---|---|
| A — wait loop (production) | 0.046 | 0.040 | 0.072 | 0.146 | 0.333 | 0 | 0 | 4.26 |
| B — call_at control | 0.664 | 0.661 | 1.115 | 1.172 | 1.427 | 0 | 0 | 2.93 |

Wait overshoot: A mean 0.002 / p99 0.014 / max 0.084 ms ·
B mean 0.623 / p99 1.120 / max 1.286 ms

Dispatch delay: A mean 0.044 / max 0.329 ms ·
B mean 0.040 / max 0.151 ms

## Integrity

- 6 raw files, 60 windows, no duplicate (condition, run, window) keys
- every window contains exactly 80 planned starts and 80 recorded attempts
- raw-vs-summary cross-check of max lateness and gate-breach counts: consistent
- gate recorded as 6.25 ms in every window

## Observations

- The production wait loop stayed far below the gate: max 0.333 ms against 6.25 ms.
- The `call_at` control was consistently and materially later (p99 1.172 ms vs 0.146 ms),
  though in this execution it produced no gate breach.
- Under synthetic load neither condition reproduced the ~10 ms tail seen with the real HTTP workload.

## Comparison with the first execution

The first (lost) execution reported for Condition A: mean 0.053, p99 0.168, max 0.658 ms, 0 breaches;
and for Condition B: mean 0.690, p99 1.206, max 10.669 ms, 4 breach windows / 4 requests. The
re-execution reproduces the direction (A materially tighter than B) and A's clean result, but B's
extreme tail did not recur. Treat B's maximum as unstable across executions; the A-vs-B ordering is
the reproducible part.

## What is not proven

No causal claim. This does not establish that `call_at` is unsuitable in general, nor that the
real-workload tail is absent from the wait loop — only that the wait loop did not generate it under
isolated synthetic load in this environment.

## SHA-256

```
b24c8c9389e09a0723de704adecdcc8a5b755fdaccb1beebc558d1a1b886b803  docs/evidence/phase-0.19.4-synthetic-attribution.json
8e7d1e20b035f2a1cc04adc9d67d482add8caec2141fec386d1d50f30b97ae4f  data/telemetry/training/phase-0.19.4-synthetic/attribution.json
```

Raw ignored telemetry, deterministic sorted path order:

```
192c2833001a365ccece81375a1837636314d28d96eb5b4d3a0a60efe987fc8a  data/telemetry/phase-0.19.4-synthetic/A-wait-loop/run-01.jsonl
b8e26c9d3804a993e4cbfc6c49db9b87f07575769d00c8bc817ad5d480933d70  data/telemetry/phase-0.19.4-synthetic/A-wait-loop/run-02.jsonl
363b5ab8c96848060e4509cbf190a47d271b3ab12422043a149169c4129df0f9  data/telemetry/phase-0.19.4-synthetic/A-wait-loop/run-03.jsonl
da0cf9ecdc78aeb1f9dae598930d5a5c6674e1a8198c4098ba371b95222bc07e  data/telemetry/phase-0.19.4-synthetic/B-call-at-control/run-01.jsonl
93dd9deaccb34e2ddd2d34817d63d0d1698bd99a197b3fa0c283ce81cb59c2d6  data/telemetry/phase-0.19.4-synthetic/B-call-at-control/run-02.jsonl
c2fc1e4e72732f1e56312dd85de09bdf28a58c014f52d870dae96ee8968c66da  data/telemetry/phase-0.19.4-synthetic/B-call-at-control/run-03.jsonl
```
