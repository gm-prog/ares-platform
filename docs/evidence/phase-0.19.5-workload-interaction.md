# Phase 0.19.5 — Workload-Interaction Attribution Evidence

## WHAT WAS MEASURED

Seven workload conditions under one **unmodified** scheduler (`wait_until_deadline`, fine-wait 20 ms,
gate 6.25 ms at 16 RPS). Only the workload varied. Each attempt was decomposed into:
planned start → wait return → task created → semaphore admission → task start → request → completion.

- Code commit: `857ad1ab33fdc6dcaa98536b697d38134a405b32`
- Harness: `scripts/test_phase_0_19_5_workload_interaction.py` (diagnostic only)
- No production scheduler, gate, detector, model, or payment-service change.

### Environment

- OS Linux 6.1.158+ x86_64 · Python 3.11.2 · 2 CPUs · event loop `_UnixSelectorEventLoop`
- httpx 0.28.1 · uvicorn 0.54.0 · Docker: not used
- payment service: separate uvicorn process on 127.0.0.1:8002 (separate process, loopback)
- Single environment; loopback HTTP is **not** equivalent to real network conditions, and no
  cross-OS generality is claimed.

### Configuration

16 RPS · 5 s windows · 80 planned starts/window · concurrency 64 · 3 runs × 4 windows per condition ·
GC quiescing ON · loop-lag ON · scheduler-tail diagnostics ON · one long-lived httpx client (pooling preserved).

**Inventory note.** The brief specified 12 windows per condition across 7 conditions and separately
stated a total of 72 windows / 5760 attempts; 7 × 12 = **84 windows / 6720 attempts**, which is what
was run. The per-condition configuration was followed exactly as predeclared; only the brief's total
was arithmetically inconsistent.

## WHAT WAS OBSERVED

### Scheduler lateness by condition (ms)

| cond | workload | mean | median | p95 | p99 | max | breach windows | breach requests | loop-lag max | saturation |
|---|---|---|---|---|---|---|---|---|---|---|
| S-N | trivial async | 0.052 | 0.045 | 0.085 | 0.169 | 0.486 | 0 | 0 | 9.66 | 0 |
| S-S | trivial async | 0.080 | 0.052 | 0.101 | 0.221 | 8.490 | 2 | 2 | 11.11 | 0 |
| S-L | 500 ms async sleep | 0.065 | 0.053 | 0.114 | 0.268 | 1.269 | 0 | 0 | 8.85 | 0 |
| S-E | deterministic 50% error | 0.057 | 0.048 | 0.089 | 0.181 | 0.502 | 0 | 0 | 10.32 | 0 |
| H-N | normal payment HTTP | 0.060 | 0.052 | 0.086 | 0.190 | 0.643 | 0 | 0 | 9.14 | 0 |
| H-L | 500 ms payment latency | 0.055 | 0.048 | 0.084 | 0.157 | 0.364 | 0 | 0 | 10.90 | 0 |
| H-E | 50% payment errors | 0.064 | 0.046 | 0.087 | 0.212 | 8.421 | 1 | 1 | 13.06 | 0 |

Descriptive ratios vs the S-N baseline (not a ranking):

| cond | p99 / S-N | max / S-N |
|---|---|---|
| S-N | 1.00 | 1.00 |
| S-S | 1.31 | 17.48 |
| S-L | 1.58 | 2.61 |
| S-E | 1.07 | 1.03 |
| H-N | 1.12 | 1.32 |
| H-L | 0.93 | 0.75 |
| H-E | 1.25 | 17.34 |

### Tail decomposition — worst attempt per condition (ms)

| cond | scheduler lateness | wait overshoot | task-start delay | semaphore wait | request duration | completion delay | status |
|---|---|---|---|---|---|---|---|
| S-N | 0.486 | 0.042 | 0.443 | 0.000 | 0.01 | 0.000 | success |
| S-S | 8.490 | 8.425 | 0.065 | 0.006 | 0.02 | 0.000 | success |
| S-L | 1.269 | 0.545 | 0.724 | 0.020 | 501.13 | 0.000 | success |
| S-E | 0.502 | 0.002 | 0.499 | 0.005 | 0.10 | 0.000 | application_error |
| H-N | 0.643 | 0.372 | 0.270 | 0.006 | 4.17 | 0.000 | success |
| H-L | 0.364 | 0.005 | 0.358 | 0.006 | 505.62 | 0.000 | success |
| H-E | 8.421 | 0.623 | 7.798 | 0.005 | 8.60 | 0.000 | success |

### Every gate breach (3 of 6720 attempts, 3 of 84 windows)

| condition | run | window | max lateness | wait overshoot | task-start delay | semaphore wait | loop-lag max | saturation |
|---|---|---|---|---|---|---|---|---|
| S-S | 1 | 1 | 8.490 | 8.425 | 0.501 | 0.016 | 5.96 | 0 |
| S-S | 2 | 3 | 7.443 | 7.384 | 0.154 | 0.007 | 7.39 | 0 |
| H-E | 2 | 2 | 8.421 | 0.623 | 7.798 | 0.007 | 6.44 | 0 |

Stage attribution of the breaches: the two S-S breaches accumulated **before the wait returned**;
the H-E breach accumulated **between wait return and task start** (event-loop dispatch). Semaphore
admission was ≤0.02 ms in every breach, and concurrency saturation was zero everywhere.

### Fault evidence

preflight `[0.0, 0.0]` → final `[0.0, 0.0]` (verified before and after each HTTP condition and at the end).

### Integrity

21 files · 84 windows · 0 duplicate (condition, run, window) keys · 80/80 attempts in every window ·
concurrency 64 and gate 6.25 ms recorded in every window · 0 unexpected saturation · no window
discarded, no selective rerun · no payloads, headers, or credentials persisted.

## WHAT WAS INFERRED

- **HTTP is not necessary to produce the tail — NOT SUPPORTED that HTTP is required.** The largest
  breach in the whole matrix (8.490 ms) occurred in **S-S**, a no-HTTP, trivial-task condition.
- **Semaphore admission as the mechanism — NOT SUPPORTED.** Semaphore wait never exceeded 0.02 ms in
  any breach, despite S-S being the semaphore condition.
- **Long-lived async work (S-L) and the real latency path (H-L) — NOT SUPPORTED as tail drivers.**
  Both were clean; H-L actually had the lowest max lateness (0.364 ms) of all seven conditions.
- **Error/exception path — UNDETERMINED.** H-E breached once, but the synthetic error control S-E was
  clean (max 0.502 ms), so the exception path alone did not reproduce it.
- **Rare, stage-inconsistent interference — CONSISTENT WITH the data.** Three breaches out of 6720
  attempts, in two unrelated conditions, attributable to two *different* stages, with every condition
  showing loop-lag maxima of 6–13 ms regardless of workload.
- The earlier Phase 0.19.4 conclusion that the real HTTP/payment path is specifically implicated is
  **NOT SUPPORTED** by this decomposition: H-N and H-L were clean while a no-HTTP condition breached.

## WHAT WAS NOT PROVEN

No causal mechanism is established. This experiment does not prove that GC, the OS scheduler, CPU
contention, the event loop, or any HTTP subcomponent causes the tail. It cannot separate the
subcomponents of the HTTP path (client scheduling, transport, server processing, response handling).
With 3 breaches in 6720 attempts the event is rare and this matrix is not powered to localize it;
no significance testing was performed and none is claimed.

## SHA-256

```
95bff94b7b2816d74b72f9a426914dc876a0f41e5ed7027c688e6e6355118b2d  docs/evidence/phase-0.19.5-workload-interaction.json
ad13b707d3fb7e2b3a00ab9834c8f8538803329692e5cee4264283f5ccf75cb9  docs/evidence/phase-0.19.5-workload-interaction.jsonl
cf4d640e7a6650bef7268b5ba28b15605abd17fa855581ec18e03e40a48ecc77  data/telemetry/training/phase-0.19.5-workload/attribution.json
```

Raw ignored telemetry, deterministic sorted path order:

```
209389df6ad96c85537e4ad4e9ffb950f9123752584f571b1b683af6be05ab6b  data/telemetry/phase-0.19.5-workload/H-E/run-01.jsonl
686f3798a76c8f7c7a40a27ed8724825e15734280dc43eff5aa5aeb9c0ce36c0  data/telemetry/phase-0.19.5-workload/H-E/run-02.jsonl
c35571ce76e60f8f222c5825f6a2b9e8de719c30863cdb2ce068f3b5cb0b0ffc  data/telemetry/phase-0.19.5-workload/H-E/run-03.jsonl
c641d7488ac060fd2e740fdef0f7cf2e5afc84aa07b1156a0f73e1e50bd73065  data/telemetry/phase-0.19.5-workload/H-L/run-01.jsonl
d386297926a0ff8f1ac85550448ddcd0e474013a4d4bf4521ec88844612e3114  data/telemetry/phase-0.19.5-workload/H-L/run-02.jsonl
b4c5a4be5829e20ff96093e86c7897b562da821e5604929564f60a76428665e8  data/telemetry/phase-0.19.5-workload/H-L/run-03.jsonl
123f739ad284b316e9a3ceb1238f31c77fce579d9660c49d002d828077f758a9  data/telemetry/phase-0.19.5-workload/H-N/run-01.jsonl
90db605bb86f0a98353f9c587599cf3d6f82fd23da3a95766ed0bd8da2b64085  data/telemetry/phase-0.19.5-workload/H-N/run-02.jsonl
f20c95786b0cd9e918d28f569d75ca5163eca83dd0ecf091b6c42c54c827fb37  data/telemetry/phase-0.19.5-workload/H-N/run-03.jsonl
929009277f05e7e6988ebcbaff728436f1e7282805cd7b49d8d384d8c036b871  data/telemetry/phase-0.19.5-workload/S-E/run-01.jsonl
50b843b7a61720b6b7620c7d9086b67b98831c775de33837a0b58af8d1ac9536  data/telemetry/phase-0.19.5-workload/S-E/run-02.jsonl
7042a8d32be227d858b25ca66aa56c30000674186c85e85c93fd3cde8f9b0934  data/telemetry/phase-0.19.5-workload/S-E/run-03.jsonl
27fced6becb4a09775fec88ca87a648cada633d134dd3f33fb30bc609dfb06b2  data/telemetry/phase-0.19.5-workload/S-L/run-01.jsonl
1de8541847cbc53f1740c640c33bece2f394ff5c885750246d2777a90f8076a8  data/telemetry/phase-0.19.5-workload/S-L/run-02.jsonl
22225056c858b480e9a15213ab11e7fe6924137cce7e61dcb050fcc7f3d4f011  data/telemetry/phase-0.19.5-workload/S-L/run-03.jsonl
4791f6325dd22be14bbe93cde4ad6e5a42424c71c479730ce717a0b0d5260e11  data/telemetry/phase-0.19.5-workload/S-N/run-01.jsonl
5fa4ae780250a3d46b1fa5f91a63b4716acb65fa894455facd36f330506326d3  data/telemetry/phase-0.19.5-workload/S-N/run-02.jsonl
daa99e9b36b129ec789db95d8583d44be537ee619fd1ed8590645322a476d860  data/telemetry/phase-0.19.5-workload/S-N/run-03.jsonl
30cafd317682e2bce2707af2fbbe9830ad50720eb1f1c82c97877054311fa618  data/telemetry/phase-0.19.5-workload/S-S/run-01.jsonl
c3498d45c20a3233b9f026f2b18317e64fc8a9cfb90717db6ff0e8063bc1c4a2  data/telemetry/phase-0.19.5-workload/S-S/run-02.jsonl
3f41630c80162381e3b5dad23a3ee687704cdafcffbbe3a38c701af7146531fa  data/telemetry/phase-0.19.5-workload/S-S/run-03.jsonl
```
