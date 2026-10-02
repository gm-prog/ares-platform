# Phase 0.19.2 — Full Matrix Validation Evidence

## Identity

- Phase: 0.19.2 (rate-preserved fault campaign, full validation matrix)
- Validated code HEAD: `8c4b01a9acce3cf1777e3df29512c6802fda5da3`
- CI for the validated code commit (#23): successful
- PR #1: open, not merged at time of validation
- No application, scheduler, analyzer, detector, gate, or dependency changes were made for this validation.

## Environment

- OS: Linux 6.1.158+ x86_64
- Python: 3.11.2
- Docker: unavailable
- Execution mode: host processes under uvicorn — payment service on `:8002`, anomaly service on `:8001`
  (the anomaly service was health-checked only; the detector was not evaluated)
- A single, consistent environment was used for all 27 source-runs.

## Experimental configuration

| parameter | value |
|---|---|
| workload rates | 5 / 10 / 16 RPS (`low` / `medium` / `high`) |
| fault profiles | latency-only (500 ms) / error-only (50 %) / combined (500 ms + 50 %) |
| independent runs per cell | 3 |
| phases | normal → degraded → recovery |
| windows per phase | 8 |
| window duration | 5 s |
| client concurrency | 64 |
| scheduler fine-wait | 20 ms |
| GC quiescing | ON |
| loop-lag diagnostics | ON |
| execution | sequential, no parameter tuning mid-matrix |

Scheduler lateness gate (unchanged, 10 % of inter-arrival interval, **both** mean and max required):
20.00 ms @ 5 RPS, 10.00 ms @ 10 RPS, 6.25 ms @ 16 RPS.

## Final inventory

```
27 source-runs
648 windows
216 normal
216 degraded
216 recovery
```

## Final classification (analyzer output, unmodified)

```
PRESERVED      = 25
NOT_PRESERVED  =  2
INVALID        =  0
```

### Source-runs that did not preserve the offered rate

| source-run | rate | profile | gate (ms) | mean lateness (ms) | max lateness (ms) |
|---|---|---|---|---|---|
| `high/error-only/independent-02.jsonl` | 16 RPS | error-only | 6.25 | 0.068 | 6.429 |
| `high/latency-only/independent-01.jsonl` | 16 RPS | latency-only | 6.25 | 0.064 | 7.157 |

Both failures are **max-lateness** breaches only; mean lateness was within gate in every source-run.
Both failed runs are retained in the evidence; no run was rerun, replaced, or discarded.

## Scheduler result by rate (worst of 9 source-runs per rate)

| rate | gate (ms) | worst mean (ms) | worst max (ms) | PRESERVED / NOT_PRESERVED |
|---|---|---|---|---|
| 5 RPS | 20.00 | 0.083 | 5.829 | 9 / 0 |
| 10 RPS | 10.00 | 0.072 | 8.677 | 9 / 0 |
| 16 RPS | 6.25 | 0.072 | 7.157 | 7 / 2 |

By profile: latency-only 8/1 (worst max 7.157 ms), error-only 8/1 (worst max 8.677 ms), combined 9/0 (worst max 5.829 ms).

Per-window audit: **2 of 648 windows exceeded their gate** —
`high/error-only/independent-02` (degraded, 6.429 ms) and `high/latency-only/independent-01` (recovery, 7.157 ms).

## Concurrency

```
0 concurrency saturation events
```
Total across the matrix, and 0 for every rate and every source-run.
The persisted `concurrency_saturation_events` field was present and numeric on all 648 rows.

## Diagnostics (correlational only)

Event-loop lag maxima, recorded for diagnosis only — **no causal claim is made**:

- worst by rate: 18.99 ms (5 RPS), 20.12 ms (10 RPS), 19.43 ms (16 RPS)
- worst by profile: latency-only 18.99 ms, error-only 20.12 ms, combined 17.94 ms
- highest source-run: `medium/error-only/independent-03` at 20.12 ms — classified PRESERVED
  (its max lateness, 8.677 ms, was within its 10.00 ms gate)

The highest loop-lag source-run was **not** one of the two gate failures, so loop-lag maxima and
scheduler failures did not coincide in this matrix. Generational GC remains a candidate mechanism
only; this evidence does not establish causality.

## Integrity audit (raw JSONL, not aggregates)

| check | result |
|---|---|
| source-runs / windows | 27 / 648 |
| phase structure | 8 / 8 / 8 in every source-run (216 / 216 / 216 total) |
| malformed rows | 0 |
| blank rows | 0 |
| duplicate rows | 0 |
| offered rate constant within each source-run | yes (5.0 / 10.0 / 16.0) |
| fault metadata | exact — degraded 500/0, 0/50, 500/50; normal and recovery 0/0 |
| `detector_evaluated` | `false` on all 648 rows |
| concurrency evidence present | all 648 rows |
| loop-lag diagnostics present | all 648 rows |
| existing files overwritten | none |

## Fault reset

Payment fault state verified after collection: `inject_latency_ms = 0.0`, `error_rate_pct = 0.0`.

## Paths

- Raw telemetry (git-ignored, not committed): `data/telemetry/phase-0.19.2-full/`
- Analyzer report (git-ignored, not committed): `data/telemetry/training/phase-0.19.2-full/rate-preservation.json`
- Tracked verbatim copy of the analyzer report: `docs/evidence/phase-0.19.2-full-validation.json`

Raw telemetry remains git-ignored by design and is not committed; it exists only in the execution
sandbox and is not durable. The SHA-256 records below are the durable integrity link to it.

## SHA-256 integrity records

Tracked evidence file:

```
ca5fe14457034691be6d45cdec398d663a238b1f7702d856f22a3e25ed9e7ad0  docs/evidence/phase-0.19.2-full-validation.json
```

Ignored analyzer report (byte-identical to the tracked copy):

```
ca5fe14457034691be6d45cdec398d663a238b1f7702d856f22a3e25ed9e7ad0  data/telemetry/training/phase-0.19.2-full/rate-preservation.json
```

Ignored raw telemetry, deterministic sorted path order:

| file | sha256 |
|---|---|
| `data/telemetry/phase-0.19.2-full/high/combined/independent-01.jsonl` | `8abe0162e08a9c27f603ab71c5c897fe650d2040fcb55aba9dd4ae2685901962` |
| `data/telemetry/phase-0.19.2-full/high/combined/independent-02.jsonl` | `e0633f254129ee8ce9fb0fb5a81cd3ee35f1086c3403729e78a25386c3cfddc1` |
| `data/telemetry/phase-0.19.2-full/high/combined/independent-03.jsonl` | `f59b678557c3c417118df4fb214e008688c4bacd2dd6a1c4aeeb5f7d0e2d2332` |
| `data/telemetry/phase-0.19.2-full/high/error-only/independent-01.jsonl` | `dddfaaf2c43522e1bbec29c89ab4e5d8411cb9fc4a94c441c40209ce730447fb` |
| `data/telemetry/phase-0.19.2-full/high/error-only/independent-02.jsonl` | `1945b97fd6c4748b84f9a91c7c5fa1e50e2713e2fac95eeb40f1cf18abe38f68` |
| `data/telemetry/phase-0.19.2-full/high/error-only/independent-03.jsonl` | `9b59e5bda81e9cfc8a106c644d6d0c63bcf6bf943a9ed1d6bccc4318636fa345` |
| `data/telemetry/phase-0.19.2-full/high/latency-only/independent-01.jsonl` | `ed637e8d802c2dd5e736435788e10961c891c153c80d67025b4aec5f22741141` |
| `data/telemetry/phase-0.19.2-full/high/latency-only/independent-02.jsonl` | `024d304466e7e4b662e8a82d1bb654a8c3f0acb1e9fbb2565c3b9d4c30c799a3` |
| `data/telemetry/phase-0.19.2-full/high/latency-only/independent-03.jsonl` | `966091dbe22ae880b22c0f552a7c3f6edef505efb7233186eb1a72578bcd3d3b` |
| `data/telemetry/phase-0.19.2-full/low/combined/independent-01.jsonl` | `2e91a68dd1a9a3195a7c91ba2666099674169473cf90bf1b5b4feb8c6365eebc` |
| `data/telemetry/phase-0.19.2-full/low/combined/independent-02.jsonl` | `02bba4120176324f9018b6056035af13c9bc2173592604cc3b2950b672b5a1b5` |
| `data/telemetry/phase-0.19.2-full/low/combined/independent-03.jsonl` | `e64229fba16c5e24bcf57e377361cf89c5e2528e653ea5eab6b733033fc7b3c3` |
| `data/telemetry/phase-0.19.2-full/low/error-only/independent-01.jsonl` | `41e0fd0af17a2ea99af652e18ca2dcae091753d8b3c02f50b0c2c363398a71aa` |
| `data/telemetry/phase-0.19.2-full/low/error-only/independent-02.jsonl` | `ccd576bbdfa8ffc80228fc0c239204fdc252792317a7af3277ea0375c8c6fd8d` |
| `data/telemetry/phase-0.19.2-full/low/error-only/independent-03.jsonl` | `c26e403a392f92f286275fc44604b6be530aa5f1de08b76f9b0afa903ab72923` |
| `data/telemetry/phase-0.19.2-full/low/latency-only/independent-01.jsonl` | `67f5f83e4b91debfed480eaf2a62182b07e8a08f1c45f0e22116a2bb67aff4dd` |
| `data/telemetry/phase-0.19.2-full/low/latency-only/independent-02.jsonl` | `6bb8940c9491b76a7923af1bed536b485458e0220d8f8e70bbcbf6b14ac66388` |
| `data/telemetry/phase-0.19.2-full/low/latency-only/independent-03.jsonl` | `630c88637b9ae7d0f0110e4fc67d4d99d62a4d48eff7c56adeebc659b8309e74` |
| `data/telemetry/phase-0.19.2-full/medium/combined/independent-01.jsonl` | `eaad72458a40b2e766e7cd046ddcd1142b6264d2a4cc5fe520aba5c064e10431` |
| `data/telemetry/phase-0.19.2-full/medium/combined/independent-02.jsonl` | `1818a72097a136da9076246b80e9dc5ddb5e45dfe6bf21f8f8d3b64d3a30d129` |
| `data/telemetry/phase-0.19.2-full/medium/combined/independent-03.jsonl` | `c47b8b96e4c111ea12b3fd520abfca27a69a7bccd07128da025d96039e16a3ee` |
| `data/telemetry/phase-0.19.2-full/medium/error-only/independent-01.jsonl` | `1e7cf9cf85103cddb62ec5156fd9a299e3a8ccac201975121b497d9f93b9a65d` |
| `data/telemetry/phase-0.19.2-full/medium/error-only/independent-02.jsonl` | `95da11e6634abbc2cc17e5f40a1cf686f885a58b36ff944e3c31ce6310e471cd` |
| `data/telemetry/phase-0.19.2-full/medium/error-only/independent-03.jsonl` | `e6d3d41efe1bbc4d647e5669bc5a8995c48a7ab21e488355f2eafd8912935211` |
| `data/telemetry/phase-0.19.2-full/medium/latency-only/independent-01.jsonl` | `bc2ecdce42913ad02ef70085aaca23209f402cab21a229309336e6ba28f0f91e` |
| `data/telemetry/phase-0.19.2-full/medium/latency-only/independent-02.jsonl` | `f6f4b6383e6bab61e3ba28396c4ed83a6601c80cbe32b44abca89aca94b463d7` |
| `data/telemetry/phase-0.19.2-full/medium/latency-only/independent-03.jsonl` | `ce5e498767293ba1b495cdecb617282a4572ec9e478907ed15c9d36d06deabfc` |

## Historical comparison

The documented Phase 0.19.1 full matrix recorded:

```
25/27 PRESERVED
 2/27 NOT_PRESERVED
```

with failures at `10 RPS + combined` and `16 RPS + error-only`.

The present matrix also recorded 25/27 PRESERVED, but with a different pair of failing conditions
(`16 RPS + error-only` and `16 RPS + latency-only`), and with substantially smaller breaches.

The Phase 0.19.1 raw telemetry is not present in this sandbox. This is therefore a **documented
historical comparison only, not a fresh raw-data reanalysis**, and the two matrices are separate
executions rather than paired measurements.

## Conclusion

```
PHASE 0.19.2 FULL MATRIX: NOT FULLY PRESERVED (25/27)
```

The predefined full-matrix pass condition (27/27 PRESERVED) was not met: two 16 RPS source-runs
exceeded the max-lateness gate. Classification used the analyzer's existing rules; the gate was not
weakened, no parameters were tuned, and no run was rerun or discarded to improve the result.

Phase 0.19 is recorded as an experiment-quality validation phase. No detector or model promotion is
implied by this result, and no causality or production-readiness claim is made.
