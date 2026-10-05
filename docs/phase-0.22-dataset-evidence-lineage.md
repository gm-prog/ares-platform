# Phase 0.22 — Reproducible Dataset & Evidence Lineage

Phase 0.22 adds a deterministic **dataset corpus identity**, carried by a
**dataset evidence manifest**, and a read-only **verification path** for the
telemetry JSONL files that the Phase 0.21 runtime detector training pipeline
consumes. The corpus identity is a pure function of the input bytes and the
documented canonical order; the manifest that carries it also records execution
metadata that legitimately changes between runs (see §4). It changes no detector behaviour: the
runtime contract, feature order, threshold rule, training configuration, and
promotion status are untouched, and the detector still reports
`detector_not_ready` until an artifact is explicitly approved.

The success criterion for this phase is narrow and testable:

> Given the same input dataset bytes, the same manifest, and the same
> source/configuration, ARES can verify that the experiment is operating on
> exactly the dataset it claims to use.

---

## 1. Why lineage is needed after Phase 0.21

Phase 0.21 introduced a training pipeline that evaluates a runtime-compatible
autoencoder and emits a **draft** artifact. It already recorded a corpus hash,
but that legacy hash mixes absolute local paths with file bytes
(`corpus_hash()` in `scripts/train_runtime_detector.py`), so it identifies a
*machine* as much as a dataset: the same bytes copied to a different directory
produce a different hash, and two different machines cannot compare hashes at
all. It also recorded no per-file inventory, no row or phase counts, no
timestamp bounds, and no source/run identities, so a corrupted, truncated, or
swapped input file could not be detected after the fact.

That matters because the Phase 0.21 raw corpus is **not tracked in Git** and has
since been lost from this workspace (`data/telemetry/**` is Git-ignored and the
tracked evidence files record only summaries). Phase 0.22 therefore does two
things at once:

1. it defines a portable, machine-independent dataset identity that future
   experiments can record and re-check; and
2. it documents, without rewriting history, that the *historical* corpus is a
   summary record — a manifest can only ever describe the dataset that is
   available to the verifier.

Phase 0.22 does **not** regenerate the Phase 0.21 evidence, and does not claim
the original 0.21 dataset still exists.

## 2. Manifest structure

The format is defined in `schemas/dataset_evidence_manifest.schema.json` and
implemented in `scripts/dataset_evidence.py`. A manifest is a single JSON
document:

| Field | Meaning |
| --- | --- |
| `manifest_format_version` | Currently `1`. |
| `dataset_id` | `ares-dataset-` + first 16 hex digits of `corpus_sha256`. |
| `created_utc` | Timezone-aware creation timestamp — execution metadata. Pin it with `--created-utc` for reproducible regeneration, remembering that the provenance fields and the `generation_command` output label are also execution metadata. |
| `feature_order` | The frozen detector feature contract (`avg_latency_ms`, `error_rate_pct`). |
| `code_provenance` | Execution metadata: `training_execution_commit`, `working_tree_dirty`, `artifact_source_commit` (always `null`), and an explanatory `note`. `training_execution_commit` is `null` when Git cannot be read — never guessed — and is read without shelling out, including from a linked worktree. |
| `input_roots` | Portable roots that were expanded, so added-file detection can re-expand them. |
| `discovery` | The discovery rule and row-kind detection rule, recorded verbatim. |
| `source_files[]` | One entry per file, ordered by portable path (see §4). |
| `aggregate` | `file_count`, `total_rows`, `normal_rows`, `degraded_rows`, `recovery_rows`, `unlabelled_rows`, and earliest/latest timestamp bounds. |
| `corpus_sha256` | Canonical aggregate hash (see §3). |
| `hash_algorithm` | Required manifest-v1 field: the digest algorithm, always `sha256` (lowercase). A manifest without it is structurally invalid. |
| `canonicalization` | The exact canonicalization description for the aggregate hash. |
| `generation_command` | The reproducible command line, containing **only** portable paths. |

Each `source_files[]` entry records:

* `source` — a base-relative **portable POSIX path** (never absolute, never
  containing `..`);
* `sha256` — the SHA-256 of the raw file bytes;
* `size_bytes`;
* `row_count` — parsed rows, using the existing telemetry loader;
* `phase_counts` — `experiment_phase` counts for `normal`, `degraded`,
  `recovery`, plus `unlabelled` so legacy rows without a phase stay visible and
  are never silently dropped;
* `earliest_timestamp_utc` / `latest_timestamp_utc` — timezone-aware bounds;
* `source_runs[]` — the source/run identities the file contributes to the
  walk-forward evaluation (for raw telemetry, the recording file itself);
* `row_kind` — `telemetry` or `candidate`.

The manifest never contains observations, metric payloads, thresholds, model
weights, environment variables, tokens, credentials, usernames, or absolute
paths. Only file identities, counts, digests, and timestamps are recorded.

## 3. Hashing algorithm

Two distinct hashes are used, at two different levels:

1. **Per-file:** SHA-256 over the **exact file bytes**, computed with the
   existing `sha256_file()` helper. Hashing raw bytes (not parsed JSON) means a
   changed whitespace, ordering, or encoding is detected even when the parsed
   rows would look identical, and means the digest is independent of the
   parser.
2. **Aggregate:** `corpus_sha256` is the SHA-256 of this UTF-8 byte sequence:

   ```
   ares-dataset-corpus-v1\n
   <portable_path>\t<file_sha256>\t<size_bytes>\n      (one line per file)
   ...
   ```

   The lines are written in canonical order (see §4). The `\t` separators and
   `\n` terminators are literal ASCII bytes.

Parsed metadata (row counts, phase counts, timestamps) is deliberately **not**
part of the aggregate digest: those values are derived from the file bytes the
digest already covers, and including them would make the identity depend on
parser behaviour rather than on the data itself. Metadata is still verified
separately (§5), so a hand-edited count is detected even when the bytes are
intact.

## 4. Canonical ordering

* Every JSONL file is expanded deterministically: a directory root contributes
  all `*.jsonl` files beneath it (recursive), a `*.jsonl` file root is included
  as given, and the union is sorted by its **portable POSIX path** using a
  code-point sort. Filesystem traversal order, dictionary iteration order, and
  the order in which roots are passed on the command line therefore cannot
  affect the manifest: passing the same roots in a different order produces the
  identical `source_files` list and the identical `corpus_sha256`.
* Discovery resolves each candidate file and deduplicates by resolved portable
  path, so the same logical file cannot be counted twice under two names, and a
  symlink that leaves the dataset base fails closed instead of silently joining
  the corpus.
* Output JSON is written with sorted keys, 2-space indent, and a trailing
  newline, so the field order and formatting are stable regardless of the
  platform or the Python version.

### What is deterministic, and what is execution metadata

Phase 0.22 makes two different guarantees, and they must not be conflated:

| Deterministic corpus identity | Execution metadata (varies per run) |
| --- | --- |
| `source_files[]` in canonical order: `source`, `sha256`, `size_bytes`, `row_count`, `phase_counts`, `earliest_timestamp_utc`, `latest_timestamp_utc`, `source_runs`, `row_kind` | `created_utc` |
| `aggregate` (all counts and timestamp bounds) | `code_provenance.training_execution_commit` |
| `corpus_sha256`, `dataset_id` | `code_provenance.working_tree_dirty` |
| `feature_order`, `hash_algorithm`, `canonicalization`, `discovery.rule` | `generation_command` (it embeds the `--output` label) |

* Same input bytes + same canonical order ⇒ **the same `source_files` inventory,
  the same `aggregate`, the same `corpus_sha256`, and the same `dataset_id`, on
  any machine.** That is the guarantee verification depends on, and it is
  unchanged by anything in this section.
* The complete manifest document is **not** byte-identical across executions:
  `created_utc` and the provenance fields record *when* and *from which checkout*
  the manifest was built, which is exactly what makes them useful evidence.
  Pin `--created-utc` and build from a clean checkout at a known commit when a
  byte-identical manifest is required; the table above lists every field that
  must be controlled.

## 5. Verification semantics

`python scripts/verify_dataset_manifest.py --manifest <json>` is **strictly
read-only**: it never rewrites, repairs, or regenerates a manifest.

The manifest is first validated against the format contract. The JSON Schema
(`schemas/dataset_evidence_manifest.schema.json`) defines the **structural and
versioned** contract — which keys exist, their types, fixed values, patterns,
enums, item counts, and that unknown keys are refused — while
`scripts/dataset_evidence.py` enforces that contract *plus* the **semantic,
cross-field, and filesystem-aware** integrity invariants JSON Schema alone
cannot express: the dataset identifier is derived from the aggregate hash,
aggregate counts and timestamp bounds agree with the inventory, phase counts sum
to the row count, entries are ordered and unique, candidate references stay
inside the dataset base after resolution, and the canonical hash recomputes from
the recorded entries. The builder applies the same validation before writing
(§6), so a manifest produced by the official path is always loadable by the
official loader.
A malformed, mistyped, or unknown-key manifest is refused with exit code 2 and
the offending field named; values are never coerced into validity.

Verification then re-expands the recorded roots, re-hashes every file, re-parses
every row through the same loader used for generation, and reports each
deviation as a machine-readable mismatch with a `kind`:

| `kind` | Detected condition |
| --- | --- |
| `missing_file` | A recorded input no longer exists. |
| `added_file` | An unrecorded `*.jsonl` appeared under the recorded roots. |
| `changed_file` | File bytes changed (SHA-256 or size differs). |
| `row_count_mismatch` | The parsed row count changed. |
| `phase_count_mismatch` | `experiment_phase` counts changed. |
| `timestamp_mismatch` | Earliest/latest timestamp bounds changed. |
| `source_runs_mismatch` | Source/run identities changed. |
| `feature_contract_mismatch` | `feature_order` no longer matches the frozen contract. |
| `corpus_hash_mismatch` | The manifest contradicts its own entries, or the recomputed aggregate differs. |
| `manifest_identity_mismatch` | `dataset_id` is not derived from the recorded `corpus_sha256`. |
| `aggregate_mismatch` | The `aggregate` block disagrees with the inventory (counts, phase sums, or timestamp bounds). |
| `ordering_mismatch` / `duplicate_source` | Source entries are unordered or repeated. |
| `discovery_failure` / `unreadable_input` | A root or file could not be read. |

Exit codes: `0` verified, `1` dataset does not match (the full mismatch list is
printed to stdout as JSON), `2` the manifest itself is missing, unreadable, or
malformed. A byte-identical dataset verifies with `mismatches: []`.

The report is auditable: it echoes the manifest digest it verified against
(`manifest_sha256`), the `dataset_id`/`corpus_sha256` it checked, the mismatch
count, and a `steps` array recording which of the fixed steps ran and whether it
passed (`manifest_integrity`, `feature_contract`, `discovery`, `file_inventory`,
`corpus_identity`).

### Path resolution contract

Every recorded path is resolved against an explicit base directory — the
manifest's `input_roots` are portable paths resolved against `--base-dir`
(default: the repository root), and a candidate row's recorded `source` is
resolved against that same base. Nothing is ever resolved against the current
working directory, so a manifest copied together with its dataset tree verifies
from any working directory and after the tree is relocated. An absolute
reference is accepted only when it lies inside the base, where it is
relativized so the recorded identity stays portable; anything that escapes the
base is rejected.

`--skip-content-inspection` restricts verification to file identity and the
aggregate hash (useful when the parsing step is expensive and only byte-level
integrity is in question).

## 6. Training integration

`scripts/train_runtime_detector.py` accepts an optional manifest:

```bash
python scripts/train_runtime_detector.py \
    --input data/telemetry/phase-0.21-independent data/telemetry/phase-0.21-workload \
    --dataset-manifest data/telemetry/manifests/phase-0.22.json
```

Behaviour:

* Without the flag, the pipeline behaves exactly as in Phase 0.21 (verified by
  `test_training_without_manifest_is_unchanged`, which asserts the evidence is
  byte-for-byte the same shape as before, with `dataset_manifest_version: null`
  and the legacy local corpus hash).
* With the flag, the manifest is loaded (strictly validated), the **supplied
  inputs** are verified against it (so a mismatched `--input` is caught), and the
  pipeline then trains on exactly the files the manifest records — never on a
  silently different dataset. Any mismatch — including a structurally invalid
  manifest — raises before any data is loaded for training, no artifact is
  written, and no evidence file is produced.
* The evidence JSON gains a `dataset` block recording
  `dataset_manifest_version`, `dataset_manifest_sha256` (the SHA-256 of the
  manifest file itself), `dataset_id`, `corpus_sha256` and its
  `corpus_sha256_kind`, `input_file_count`, the verified per-file inventory, and
  the verification outcome; the legacy local hash is retained separately as
  `legacy_local_corpus_sha256` so the two identities can never be confused.
  The evidence Markdown gains a "Dataset identity" section.

The manifest builder validates its own output with the same strict loader
contract before anything is written, so a manifest that fails the v1 contract
(for example an invalid custom `--created-utc`, a malformed
`--execution-commit`, or a `generation_command` containing an absolute path) is
refused with an exit code of `2` and the offending field named: no file is
created, no parent directory is created, and an existing manifest at that path
is left byte-for-byte unchanged.

No architecture, feature order, normalization, threshold rule, epoch, batch,
learning-rate, seed, or comparison semantic is altered by this integration.

## 7. What a manifest proves

A manifest that verifies proves that:

* the dataset **available to the verifier** consists of exactly the recorded
  files, byte for byte (SHA-256 over raw bytes);
* its shape matches the record: row counts, `experiment_phase` counts,
  timestamp bounds, and source/run identities;
* the aggregate `corpus_sha256` recomputes from those files;
* the dataset claims the frozen feature contract; and
* the manifest can be tied to a code state (`training_execution_commit`,
  `working_tree_dirty`) recorded without retroactive edits.

## 8. What a manifest does NOT prove

* It does not prove that the historical Phase 0.21 dataset still exists. The
  0.21 raw corpus is lost in this workspace; the tracked 0.21 evidence remains a
  *summary* record, and a manifest can only describe data present at
  verification time.
* It does not prove the data is correct, representative, or sufficient — only
  that it is the data that was identified.
* It does not authenticate the manifest: there is no signature or key, so it
  provides integrity relative to a trusted copy of the manifest, not
  authenticity. Anyone who modifies both the data and the manifest can forge a
  consistent pair.
* It does not by itself prove that a particular training run used the dataset.
  The training integration is what binds a run to the dataset: the run verifies
  the manifest **and** records the manifest identity in its evidence. A manifest
  lying next to an artifact proves nothing.
* It does not make Git-tracked evidence out of Git-ignored data, and it does not
  change the ignored-data policy.

## 9. Why raw telemetry and weights stay outside Git

The raw corpus is machine-local experiment data: it is large, environment
specific, and contains per-request timing series that should not be committed as
repository content. Model weights are binary artifacts with the same
characteristics, and committing them would blur the draft/approval boundary of
the Phase 0.20 artifact contract. The repository therefore tracks only:

* the source code, schema, tests, and this document;
* small, human-readable evidence summaries for phases whose runs are complete.

The manifest is the bridge: it is small, text-only, portable, and safe to
commit, yet it pins the identity of data that stays outside Git.
`data/telemetry/**` and `.venv/**` remain Git-ignored and unchanged.

## 10. Example commands

Build a manifest for the Phase 0.21 corpus layout:

```bash
python scripts/build_dataset_manifest.py \
    --input data/telemetry/phase-0.21-independent data/telemetry/phase-0.21-workload \
    --output data/telemetry/manifests/phase-0.22.json
```

Verify an existing manifest (read-only):

```bash
python scripts/verify_dataset_manifest.py \
    --manifest data/telemetry/manifests/phase-0.22.json
```

Verify file identity only, without re-parsing every row:

```bash
python scripts/verify_dataset_manifest.py \
    --manifest data/telemetry/manifests/phase-0.22.json \
    --skip-content-inspection
```

Train with a verified dataset (fails closed on any mismatch, before training):

```bash
python scripts/train_runtime_detector.py \
    --input data/telemetry/phase-0.21-independent data/telemetry/phase-0.21-workload \
    --dataset-manifest data/telemetry/manifests/phase-0.22.json \
    --output-dir data/telemetry/training/phase-0.21/artifact \
    --evidence-dir data/telemetry/training/phase-0.21
```

Regenerate a manifest byte-for-byte (every execution field must be controlled:
the creation timestamp, the recorded commit and dirty state, and the output label
that appears in `generation_command`):

```bash
python scripts/build_dataset_manifest.py \
    --input <dataset-root> --output <manifest.json> \
    --created-utc 2026-10-03T00:00:00+00:00 \
    --execution-commit <commit> \
    --generation-command "python scripts/build_dataset_manifest.py --input <root> --output <manifest.json>"
```

### Supplying metadata: omitted means generated, empty means rejected

`--created-utc`, `--execution-commit`, and `--generation-command` are optional
metadata overrides. Omitting one passes `None`, which is the only value that
means "not supplied" and makes the builder generate it (the current UTC
timestamp, the checked-out commit, and the reconstructed command line). An
explicitly supplied value is recorded as given and validated: an empty string or
a malformed value fails validation with exit code `2` and the offending field
named, rather than being silently replaced by a generated default. No file is
written and an existing manifest at that path is left byte-for-byte unchanged.

## Limitations

* The *corpus identity* (`source_files`, `aggregate`, `corpus_sha256`,
  `dataset_id`) is deterministic for identical bytes and machine-independent;
  the *manifest document* is not, because `created_utc`, `code_provenance`, and
  the `generation_command` output label are execution metadata. Byte-identical
  output requires pinning **all** of them — `--created-utc`, a recorded commit
  and dirty state you control, and the output path — not just the timestamp.
* Manifest validation is strict by design: unknown keys, mistyped values,
  unordered or duplicated inventory entries, and aggregate/inventory
  disagreement are rejected rather than repaired. Manifest *drift* that the
  format defines as a comparison (identity derivation, aggregate disagreement,
  ordering, duplicate entries) is reported as a mismatch by the verifier instead
  of raising, so a single run can report several problems at once.
* The aggregate hash covers bytes, not parsed metadata; metadata drift is
  detected by the separate inventory checks, which do depend on parser
  behaviour. A change in the telemetry loader will surface as
  `row_count_mismatch` / `phase_count_mismatch` even when the file bytes are
  unchanged — that is intentional, and `changed_file` remains the authoritative
  byte-level signal.
* Prepared candidate files (`row_kind: candidate`) resolve row phases through
  their recorded source telemetry; if those sources are missing, verification
  reports `missing_input` rather than guessing a phase.
* Verification requires a trusted copy of the manifest (no signature).
