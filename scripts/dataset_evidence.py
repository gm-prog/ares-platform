"""Phase 0.22 — deterministic dataset evidence manifests and verification.

Phase 0.21 could compute an aggregate corpus hash, but that hash mixed absolute
local paths with raw bytes, so it identified a *machine* as much as a dataset,
and ARES had no first-class, independently verifiable description of the data an
experiment consumed. This module closes that gap.

A dataset evidence manifest records the identity of the telemetry files an
experiment used **without** containing the observations themselves:

* per-file SHA-256 over the raw file bytes (not over parsed JSON);
* byte size, parsed row count, ``experiment_phase`` counts;
* earliest/latest timezone-aware timestamps and source/run identities;
* a canonical aggregate corpus hash over portable paths, digests, and sizes.

Manifests contain only repository-relative ("portable") POSIX paths, so they are
safe to commit. The datasets themselves stay Git-ignored, and no manifest can
prove that data which no longer exists still exists — it proves the identity and
integrity of data that is *available* to the verifier.

Canonicalization (``ares-dataset-corpus-v1``)
---------------------------------------------

The aggregate ``corpus_sha256`` is the SHA-256 of this UTF-8 byte sequence:

1. the literal ASCII prefix ``ares-dataset-corpus-v1\\n``;
2. for each source file, ordered by portable POSIX path (code-point sort, which
   makes ordering independent of filesystem traversal order), one line
   ``<portable_path>\\t<file_sha256>\\t<size_bytes>\\n``.

Row counts, phase counts, and timestamps are deliberately excluded from the
digest: they are determined by the file bytes, which the digest already covers,
so the hash identifies bytes rather than parsing behaviour. Identical input
bytes therefore always produce the same aggregate hash on any machine.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterable, Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.code_provenance import code_provenance  # noqa: E402
from scripts.payment_telemetry import load_observations_detailed  # noqa: E402
from services.anomaly_service.artifact import sha256_file  # noqa: E402
from services.anomaly_service.schemas import FEATURE_ORDER  # noqa: E402

DATASET_MANIFEST_FORMAT_VERSION = 1
CANONICAL_PREFIX = b"ares-dataset-corpus-v1\n"
PHASES = ("normal", "degraded", "recovery")
UNLABELLED = "unlabelled"
#: Every manifest records all four keys so counts are self-describing and
#: legacy (unlabelled) telemetry stays visible instead of silently dropped.
PHASE_KEYS = (*PHASES, UNLABELLED)

DISCOVERY_RULE = (
    "each directory root contributes its *.jsonl files recursively; direct "
    "*/*.jsonl file roots are included as given; the resulting set is ordered by "
    "portable POSIX path (code-point sort), so discovery is independent of "
    "filesystem traversal order"
)
CANONICALIZATION_RULE = (
    "ares-dataset-corpus-v1: sha256 of the ASCII prefix "
    "'ares-dataset-corpus-v1\\n' followed by one UTF-8 line per source file, "
    "ordered by portable POSIX path, each line "
    "'<portable_path>\\t<file_sha256>\\t<size_bytes>\\n'"
)

REQUIRED_MANIFEST_KEYS = (
    "manifest_format_version",
    "dataset_id",
    "created_utc",
    "feature_order",
    "code_provenance",
    "input_roots",
    "discovery",
    "source_files",
    "aggregate",
    "corpus_sha256",
    "hash_algorithm",
    "canonicalization",
    "generation_command",
)

_FILE_REQUIRED_KEYS = (
    "source",
    "sha256",
    "size_bytes",
    "row_count",
    "phase_counts",
    "earliest_timestamp_utc",
    "latest_timestamp_utc",
    "source_runs",
)


class DatasetEvidenceError(RuntimeError):
    """A dataset-evidence problem, tagged with a machine-readable category."""

    def __init__(self, message: str, *, category: str = "dataset_error") -> None:
        super().__init__(message)
        self.category = category


# --- portable paths and discovery -------------------------------------------


def portable_path(path: str | Path, base: str | Path = PROJECT_ROOT) -> str:
    """Return a base-relative POSIX path; never absolute, never with ``..``."""
    resolved = Path(path).resolve()
    base_resolved = Path(base).resolve()
    try:
        relative = resolved.relative_to(base_resolved)
    except ValueError as exc:
        raise DatasetEvidenceError(
            f"input path is outside the dataset base directory and cannot be "
            f"recorded portably: {path}",
            category="non_portable_path",
        ) from exc
    text = relative.as_posix()
    if not text or text.startswith("/") or ".." in relative.parts:
        raise DatasetEvidenceError(
            f"input path is not portable: {path}", category="non_portable_path"
        )
    return text


def resolve_portable(portable: str, base: str | Path = PROJECT_ROOT) -> Path:
    """Resolve a recorded portable path back to a path under ``base``."""
    if not isinstance(portable, str) or not portable:
        raise DatasetEvidenceError("portable path must be a non-empty string")
    if portable.startswith("/") or ".." in Path(portable).parts:
        raise DatasetEvidenceError(
            f"recorded path is not portable: {portable!r}", category="malformed_manifest"
        )
    return Path(base).resolve() / portable


def portable_path_problem(text: object) -> str | None:
    """Why ``text`` is not a portable base-relative POSIX path, else ``None``.

    Used for every path-like value: recorded source files, input roots, candidate
    source references, and source/run identities. Rejecting absolute paths,
    Windows drive letters, backslashes, ``~``, and ``..`` segments keeps a
    manifest verifiable after the dataset tree is moved, and prevents a path
    from smuggling in an absolute local location or escaping the base directory.
    """
    if not isinstance(text, str):
        return f"expected a string, found {type(text).__name__}"
    if not text:
        return "expected a non-empty path"
    if text.startswith("/") or re.match(r"^[A-Za-z]:[\\/]", text):
        return "expected a portable base-relative path, found an absolute path"
    if "\\" in text:
        return "expected POSIX separators in a portable path"
    if text.startswith("~"):
        return "expected a path relative to the dataset base, not a home directory"
    parts = PurePosixPath(text).parts
    if ".." in parts:
        return "path must not escape the dataset base directory"
    if not parts or all(part in ("", ".") for part in parts):
        return "expected a file path"
    return None


def discover_inputs(
    roots: Sequence[str | Path], base: str | Path = PROJECT_ROOT
) -> list[Path]:
    """Expand roots to a deterministic, portable-path-ordered file list.

    Directories contribute every ``*.jsonl`` file beneath them; a ``*.jsonl``
    file root is included as given. Each discovered file is resolved, so files
    reachable only through a symlink that leaves ``base`` fail closed instead of
    silently joining the corpus, and paths are deduplicated by their resolved
    portable identity so the same logical file cannot appear twice.
    """
    if not roots:
        raise DatasetEvidenceError(
            "at least one input root is required", category="empty_input"
        )
    files: dict[str, Path] = {}
    for root in roots:
        root_path = Path(root)
        if not root_path.exists():
            raise DatasetEvidenceError(
                f"input path not found: {root_path}", category="missing_input"
            )
        if root_path.is_dir():
            candidates = [
                candidate
                for candidate in root_path.rglob("*.jsonl")
                if candidate.is_file()
            ]
        elif root_path.suffix == ".jsonl":
            candidates = [root_path]
        else:
            raise DatasetEvidenceError(
                f"input is neither a directory nor a .jsonl file: {root_path}",
                category="unsupported_input",
            )
        for candidate in candidates:
            portable = portable_path(candidate, base)
            files.setdefault(portable, (Path(base) / portable).resolve())
    if not files:
        raise DatasetEvidenceError(
            "no JSONL inputs were discovered under the given roots",
            category="empty_input",
        )
    return [files[portable] for portable in sorted(files)]


# --- file inventory ----------------------------------------------------------


@dataclass(frozen=True)
class SourceInventory:
    """Identity and shape of one JSONL source file (no observations included)."""

    source: str
    sha256: str
    size_bytes: int
    row_count: int
    phase_counts: dict[str, int]
    earliest_timestamp_utc: str | None
    latest_timestamp_utc: str | None
    source_runs: list[str]
    row_kind: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "row_count": self.row_count,
            "phase_counts": dict(self.phase_counts),
            "earliest_timestamp_utc": self.earliest_timestamp_utc,
            "latest_timestamp_utc": self.latest_timestamp_utc,
            "source_runs": list(self.source_runs),
            "row_kind": self.row_kind,
        }


def _is_candidate_file(path: Path) -> bool:
    """Whether the first non-blank row carries a prepared ``features`` vector."""
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                raise DatasetEvidenceError(
                    f"{path}: invalid JSON: {exc}", category="malformed_telemetry"
                ) from exc
            if not isinstance(item, dict):
                raise DatasetEvidenceError(
                    f"{path}: each row must be a JSON object",
                    category="malformed_telemetry",
                )
            return "features" in item
    raise DatasetEvidenceError(
        f"{path}: file contains no rows", category="empty_input"
    )


def _aware_utc(value: datetime, *, source: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise DatasetEvidenceError(
            f"{source}: timestamps must be timezone-aware",
            category="invalid_timestamp",
        )
    return value.astimezone(timezone.utc)


def _parse_timestamp_text(
    value: object, field: str, *, category: str = "malformed_manifest"
) -> datetime:
    """Parse an ISO-8601 string that must carry a timezone; never coerces."""
    if not isinstance(value, str) or not value:
        raise DatasetEvidenceError(
            f"{field}: expected a non-empty ISO-8601 timestamp string",
            category=category,
        )
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise DatasetEvidenceError(
            f"{field}: expected an ISO-8601 timestamp ({exc})", category=category
        ) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise DatasetEvidenceError(
            f"{field}: timestamps must be timezone-aware", category=category
        )
    return parsed.astimezone(timezone.utc)


def _phase_of(phase: str | None) -> str:
    return phase if phase in PHASES else UNLABELLED


def _inspect_telemetry(path: Path, portable: str) -> SourceInventory:
    """Inventory a raw telemetry JSONL file through the shared loader."""
    rows, issues, _blank_lines = load_observations_detailed(path)
    if issues:
        first = issues[0]
        raise DatasetEvidenceError(
            f"{portable}: malformed telemetry at line {first.line_number}: "
            f"{first.details}",
            category="malformed_telemetry",
        )
    if not rows:
        raise DatasetEvidenceError(
            f"{portable}: file contains no rows", category="empty_input"
        )
    phases: Counter[str] = Counter()
    timestamps: list[datetime] = []
    for row in rows:
        phases[_phase_of(row.observation.experiment_phase)] += 1
        timestamps.append(_aware_utc(row.observation.timestamp, source=portable))
    return SourceInventory(
        source=portable,
        sha256=sha256_file(path),
        size_bytes=path.stat().st_size,
        row_count=len(rows),
        phase_counts={key: phases.get(key, 0) for key in PHASE_KEYS},
        earliest_timestamp_utc=min(timestamps).isoformat(),
        latest_timestamp_utc=max(timestamps).isoformat(),
        # A JSONL file is the source/run identity used by the walk-forward
        # evaluation (group_source_runs groups by recorded source path).
        source_runs=[portable],
        row_kind="telemetry",
    )


def _resolve_candidate_source(
    recorded: object, base: Path, field: str
) -> tuple[str, Path]:
    """Resolve a candidate row's recorded source and prove it stays inside base.

    Relative references resolve against ``base`` — never against the current
    working directory — and absolute references are accepted only when they
    resolve inside ``base``, where they are relativized so the recorded identity
    stays portable.

    Containment is checked **after** filesystem resolution, by comparing
    resolved paths with ``Path.relative_to`` (never a string prefix test, which
    would confuse ``base`` with a sibling such as ``base-other``). A lexically
    portable reference that is a symlink to a target outside the dataset base is
    therefore rejected, and the resolved target — not the reference text — is
    what gets recorded as the portable identity.
    """
    if not isinstance(recorded, str) or not recorded:
        raise DatasetEvidenceError(
            f"{field}: candidate 'source' must be a non-empty path string",
            category="malformed_telemetry",
        )
    base_resolved = Path(base).resolve()
    # Windows absolute syntax (``C:\x`` or ``C:/x``) is rejected as a location
    # even on POSIX hosts, where it would otherwise be read as a relative name.
    if Path(recorded).is_absolute() or re.match(r"^[A-Za-z]:[\\/]", recorded):
        target = Path(recorded)
    else:
        problem = portable_path_problem(recorded)
        if problem:
            raise DatasetEvidenceError(
                f"{field}: candidate 'source': {problem}", category="malformed_telemetry"
            )
        target = base_resolved / recorded
    resolved = Path(target).resolve()
    try:
        portable = resolved.relative_to(base_resolved).as_posix()
    except ValueError as exc:
        raise DatasetEvidenceError(
            f"{field}: candidate 'source' resolves outside the dataset base "
            f"directory and cannot be used: {recorded}",
            category="malformed_telemetry",
        ) from exc
    if not portable or ".." in PurePosixPath(portable).parts:
        raise DatasetEvidenceError(
            f"{field}: candidate 'source' is not portable: {recorded}",
            category="malformed_telemetry",
        )
    return portable, resolved


def _candidate_source_rows(
    recorded: object, base: Path, field: str, cache: dict[str, dict[int, Any]]
) -> tuple[str, dict[int, Any]]:
    """Load (once per source) the telemetry rows a candidate refers to."""
    portable, resolved = _resolve_candidate_source(recorded, base, field)
    if portable in cache:
        return portable, cache[portable]
    if not resolved.is_file():
        raise DatasetEvidenceError(
            f"{field}: candidate source is missing under the dataset base: {portable}",
            category="missing_input",
        )
    rows, issues, _blank = load_observations_detailed(resolved)
    if issues:
        raise DatasetEvidenceError(
            f"{field}: malformed candidate source {portable}: {issues[0].details}",
            category="malformed_telemetry",
        )
    cache[portable] = {row.line_number: row.observation for row in rows}
    return portable, cache[portable]


def _candidate_row_values(item: dict[str, Any], field: str) -> tuple[Any, Any, Any]:
    missing = [
        key for key in ("source", "line_number", "timestamp", "features") if key not in item
    ]
    if missing:
        raise DatasetEvidenceError(
            f"{field}: candidate row is missing key(s) {missing}",
            category="malformed_telemetry",
        )
    line_number = item["line_number"]
    if isinstance(line_number, bool) or not isinstance(line_number, int) or line_number < 1:
        raise DatasetEvidenceError(
            f"{field}: candidate 'line_number' must be a positive integer",
            category="malformed_telemetry",
        )
    features = item["features"]
    if not isinstance(features, list) or len(features) != len(FEATURE_ORDER):
        raise DatasetEvidenceError(
            f"{field}: candidate 'features' must be an array of {len(FEATURE_ORDER)} numbers",
            category="malformed_telemetry",
        )
    values = []
    for position, value in enumerate(features):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise DatasetEvidenceError(
                f"{field}.features[{position}]: expected a number",
                category="malformed_telemetry",
            )
        if not math.isfinite(float(value)):
            raise DatasetEvidenceError(
                f"{field}.features[{position}]: expected a finite number",
                category="malformed_telemetry",
            )
        values.append(float(value))
    return item["source"], line_number, values


def _inspect_candidate(path: Path, portable: str, base: Path) -> SourceInventory:
    """Inventory a prepared candidate file with base-relative provenance.

    Candidate rows record the telemetry file and line they came from, so every
    row's ``experiment_phase`` is read from that source telemetry instead of
    being inferred from the candidate file. The checks mirror
    ``scripts.run_anomaly_experiment.load_candidates`` (explicit ``normal``
    source row, matching timestamp, matching feature vector); parity with that
    0.21 loader is asserted by test. Resolution of each candidate's ``source``
    goes through the manifest base directory rather than the repository root, so
    a relocated dataset tree verifies from any working directory.
    """
    cache: dict[str, dict[int, Any]] = {}
    phases: Counter[str] = Counter()
    runs: set[str] = set()
    timestamps: list[datetime] = []
    with path.open(encoding="utf-8") as stream:
        for position, line in enumerate(stream, 1):
            if not line.strip():
                continue
            field = f"{portable}:{position}"
            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                raise DatasetEvidenceError(
                    f"{field}: invalid JSON: {exc}", category="malformed_telemetry"
                ) from exc
            if not isinstance(item, dict):
                raise DatasetEvidenceError(
                    f"{field}: candidate rows must be JSON objects",
                    category="malformed_telemetry",
                )
            recorded, line_number, features = _candidate_row_values(item, field)
            run, source_rows = _candidate_source_rows(recorded, base, field, cache)
            observation = source_rows.get(line_number)
            if observation is None or observation.experiment_phase != "normal":
                raise DatasetEvidenceError(
                    f"{field}: not an explicit normal source row of {run}",
                    category="malformed_telemetry",
                )
            timestamp = _parse_timestamp_text(
                item["timestamp"], f"{field}.timestamp", category="malformed_telemetry"
            )
            if timestamp != observation.timestamp.astimezone(timezone.utc):
                raise DatasetEvidenceError(
                    f"{field}: candidate timestamp does not match its source row",
                    category="malformed_telemetry",
                )
            if tuple(features) != (
                observation.avg_latency_ms,
                observation.error_rate_pct,
            ):
                raise DatasetEvidenceError(
                    f"{field}: candidate features do not match its source row",
                    category="malformed_telemetry",
                )
            phases[_phase_of(observation.experiment_phase)] += 1
            timestamps.append(timestamp)
            runs.add(run)
    if not timestamps:
        raise DatasetEvidenceError(
            f"{portable}: file contains no candidate rows", category="empty_input"
        )
    return SourceInventory(
        source=portable,
        sha256=sha256_file(path),
        size_bytes=path.stat().st_size,
        row_count=len(timestamps),
        phase_counts={key: phases.get(key, 0) for key in PHASE_KEYS},
        earliest_timestamp_utc=min(timestamps).isoformat(),
        latest_timestamp_utc=max(timestamps).isoformat(),
        source_runs=sorted(runs),
        row_kind="candidate",
    )


def _output_label(path: str | Path, base: Path) -> str:
    """Portable label for a build output path.

    The output is where the manifest is written, not dataset content, so a label
    is enough: it is recorded relative to the base when it lives there and as a
    bare file name otherwise. An absolute path is never recorded.
    """
    try:
        return portable_path(path, base)
    except DatasetEvidenceError:
        return Path(path).name


def inspect_source_file(
    path: str | Path, base: str | Path = PROJECT_ROOT
) -> SourceInventory:
    """Inventory one JSONL file without recording any observation contents."""
    resolved = Path(path)
    if not resolved.exists():
        raise DatasetEvidenceError(
            f"input file not found: {resolved}", category="missing_input"
        )
    portable = portable_path(resolved, base)
    try:
        if _is_candidate_file(resolved):
            return _inspect_candidate(resolved, portable, Path(base))
        return _inspect_telemetry(resolved, portable)
    except DatasetEvidenceError:
        raise
    except OSError as exc:
        raise DatasetEvidenceError(
            f"{portable}: unreadable input: {exc}", category="unreadable_input"
        ) from exc


# --- canonical aggregate hash -----------------------------------------------


def canonical_corpus_sha256(entries: Iterable[dict[str, Any]]) -> str:
    """Aggregate hash over portable paths, file digests, and byte sizes.

    See the module docstring for the exact canonicalization procedure. The
    ordering is by portable POSIX path so the result never depends on
    dictionary or directory-traversal order.
    """
    ordered = sorted(entries, key=lambda item: str(item["source"]))
    digest = hashlib.sha256()
    digest.update(CANONICAL_PREFIX)
    for entry in ordered:
        line = (
            f"{entry['source']}\t{entry['sha256']}\t{int(entry['size_bytes'])}\n"
        )
        digest.update(line.encode("utf-8"))
    return digest.hexdigest()


def dataset_id_for(corpus_sha256: str) -> str:
    """Deterministic dataset identifier derived from the aggregate hash."""
    return f"ares-dataset-{corpus_sha256[:16]}"


# --- manifest construction ---------------------------------------------------


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _aggregate(inventories: Sequence[SourceInventory]) -> dict[str, Any]:
    totals: Counter[str] = Counter()
    for inventory in inventories:
        totals.update(inventory.phase_counts)
    earliest = [
        item.earliest_timestamp_utc
        for item in inventories
        if item.earliest_timestamp_utc is not None
    ]
    latest = [
        item.latest_timestamp_utc
        for item in inventories
        if item.latest_timestamp_utc is not None
    ]
    return {
        "file_count": len(inventories),
        "total_rows": sum(item.row_count for item in inventories),
        "normal_rows": totals.get("normal", 0),
        "degraded_rows": totals.get("degraded", 0),
        "recovery_rows": totals.get("recovery", 0),
        "unlabelled_rows": totals.get(UNLABELLED, 0),
        "earliest_timestamp_utc": min(earliest) if earliest else None,
        "latest_timestamp_utc": max(latest) if latest else None,
    }


def _generation_command(
    roots: Sequence[str | Path], output: str | Path, base: Path
) -> str:
    """A reproducible command line containing only portable paths.

    Roots are recorded exactly as the manifest records them (base-relative), so
    the same dataset produces the same command on any machine.
    """
    portable_roots = [portable_path(Path(item), base) for item in roots]
    return (
        "python scripts/build_dataset_manifest.py --input "
        + " ".join(portable_roots)
        + " --output "
        + _output_label(output, base)
    )


def build_manifest(
    *,
    roots: Sequence[str | Path],
    base: str | Path = PROJECT_ROOT,
    output: str | Path = "dataset-manifest.json",
    created_utc: str | None = None,
    execution_commit: str | None = None,
    generation_command: str | None = None,
    resolve_commit: bool = True,
) -> dict[str, Any]:
    """Build a deterministic dataset evidence manifest for the given roots.

    Corpus identity fields (``source_files``, ``aggregate``, ``corpus_sha256``,
    ``dataset_id``) are deterministic for the same bytes and canonical order and
    are machine-independent. ``created_utc``, ``code_provenance``, and
    ``generation_command`` are execution metadata that vary between runs: a
    byte-identical manifest requires controlling every one of them (see the
    determinism section of ``docs/phase-0.22-dataset-evidence-lineage.md``),
    not merely pinning ``created_utc``.

    ``resolve_commit=False`` records ``execution_commit`` exactly as given: pass
    ``None`` when Git cannot be read, so the provenance stays honestly null
    instead of being guessed.

    Supplied metadata is never silently defaulted: ``None`` for ``created_utc``
    or ``generation_command`` means "not supplied" and the builder generates the
    value, while an explicitly supplied empty or malformed value is preserved
    and rejected by validation rather than being replaced by a generated one.
    """
    base_path = Path(base)
    files = discover_inputs(roots, base_path)
    inventories = [inspect_source_file(path, base_path) for path in files]
    entries = [item.to_dict() for item in inventories]
    corpus_sha256 = canonical_corpus_sha256(entries)
    # Strict metadata semantics: only ``None`` means "not supplied". An
    # explicitly supplied empty string is caller-provided (invalid) metadata and
    # is rejected by the validation below, never replaced by a generated value.
    command = (
        generation_command
        if generation_command is not None
        else _generation_command(roots, output, base_path)
    )
    if resolve_commit and execution_commit is None:
        from scripts.code_provenance import read_git_commit

        execution_commit = read_git_commit()
    provenance = code_provenance(execution_commit)
    manifest = {
        "manifest_format_version": DATASET_MANIFEST_FORMAT_VERSION,
        "dataset_id": dataset_id_for(corpus_sha256),
        "created_utc": (
            created_utc if created_utc is not None else utc_now_iso()
        ),
        "feature_order": list(FEATURE_ORDER),
        "code_provenance": provenance,
        "input_roots": [portable_path(Path(item), base_path) for item in roots],
        "discovery": {
            "rule": DISCOVERY_RULE,
            "row_kind_detection": (
                "rows carrying a 'features' vector are treated as prepared "
                "candidate rows (validated against their recorded normal source "
                "rows); otherwise the shared telemetry loader is used"
            ),
        },
        "source_files": entries,
        "aggregate": _aggregate(inventories),
        "corpus_sha256": corpus_sha256,
        "hash_algorithm": "sha256",
        "canonicalization": CANONICALIZATION_RULE,
        "generation_command": command,
    }
    # The official builder must never emit a manifest that its own loader would
    # reject: constructed metadata (created_utc, execution_commit, and a custom
    # generation_command) is validated here, before the document is returned or
    # persisted, so the producer and the consumer share one contract.
    return _validate_manifest(manifest)


def write_manifest(path: str | Path, manifest: dict[str, Any]) -> Path:
    """Validate, then write a manifest as pretty, deterministic JSON.

    Validation runs before any filesystem change, so an invalid manifest can
    never reach disk: no parent directory is created, no partial file is left
    behind, and an existing manifest at ``path`` is left byte-for-byte intact
    when validation fails.
    """
    _validate_manifest(manifest)
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return destination


# --- strict manifest validation ---------------------------------------------
#
# Contract layering: ``schemas/dataset_evidence_manifest.schema.json`` defines
# the *structural and versioned* manifest contract (which keys exist, their
# primitive and container types, patterns, enums, and that unknown keys are
# refused). The checks below enforce that same contract and additionally
# enforce the *semantic, cross-field, and filesystem-aware* invariants that JSON
# Schema alone does not express: the dataset identifier is derived from the
# aggregate hash, source entries are ordered by portable path and unique, phase
# counts sum to the row count, the aggregate block agrees with the inventory,
# recorded paths are portable, candidate references stay inside the dataset
# base after resolution, and the canonical hash recomputes from the entries.
# Nothing is coerced: a malformed value is rejected with the offending field
# named, so schema-valid manifests are accepted and structurally invalid ones
# are refused instead of being partially trusted.

#: Which verification step owns which mismatch kind (used for the audit trail).
STEP_KINDS: dict[str, tuple[str, ...]] = {
    "manifest_integrity": (
        "manifest_identity_mismatch",
        "corpus_hash_mismatch",
        "aggregate_mismatch",
        "ordering_mismatch",
        "duplicate_source",
        "phase_count_mismatch",
    ),
    "feature_contract": ("feature_contract_mismatch",),
    "discovery": ("discovery_failure", "missing_file", "added_file"),
    "file_inventory": (
        "changed_file",
        "unreadable_input",
        "row_count_mismatch",
        "timestamp_mismatch",
        "source_runs_mismatch",
    ),
}

_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_COMMIT_PATTERN = re.compile(r"^[0-9a-f]{7,40}$")
_DATASET_ID_PATTERN = re.compile(r"^ares-dataset-[0-9a-f]{16}$")

TOP_LEVEL_KEYS = frozenset(REQUIRED_MANIFEST_KEYS)
SOURCE_FILE_KEYS = frozenset(_FILE_REQUIRED_KEYS) | {"row_kind"}
PROVENANCE_REQUIRED_KEYS = (
    "training_execution_commit",
    "working_tree_dirty",
    "artifact_source_commit",
)
PROVENANCE_KEYS = frozenset(PROVENANCE_REQUIRED_KEYS) | {"note"}
DISCOVERY_KEYS = frozenset({"rule", "row_kind_detection"})
AGGREGATE_REQUIRED_KEYS = (
    "file_count",
    "total_rows",
    "normal_rows",
    "degraded_rows",
    "recovery_rows",
    "unlabelled_rows",
    "earliest_timestamp_utc",
    "latest_timestamp_utc",
)
AGGREGATE_KEYS = frozenset(AGGREGATE_REQUIRED_KEYS)
ROW_KINDS = ("telemetry", "candidate")


def _invalid(label: str, problem: str) -> DatasetEvidenceError:
    return DatasetEvidenceError(
        f"manifest field {label!r}: {problem}", category="malformed_manifest"
    )


def _require_object(value: object, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _invalid(label, f"expected an object, found {type(value).__name__}")
    return value


def _require_string(value: object, label: str) -> str:
    if not isinstance(value, str):
        raise _invalid(label, f"expected a string, found {type(value).__name__}")
    if not value:
        raise _invalid(label, "expected a non-empty string")
    return value


def _require_integer(value: object, label: str, *, minimum: int) -> int:
    # A JSON boolean is an int subclass in Python but never a valid count.
    if isinstance(value, bool) or not isinstance(value, int):
        raise _invalid(label, f"expected an integer, found {type(value).__name__}")
    if value < minimum:
        raise _invalid(label, f"expected an integer >= {minimum}, found {value}")
    return value


def _require_boolean_or_none(value: object, label: str) -> bool | None:
    if value is not None and not isinstance(value, bool):
        raise _invalid(label, f"expected a boolean or null, found {type(value).__name__}")
    return value


def _require_array(value: object, label: str) -> list[Any]:
    if not isinstance(value, list):
        raise _invalid(label, f"expected an array, found {type(value).__name__}")
    return value


def _reject_unknown_keys(
    mapping: dict[str, Any], allowed: frozenset[str], label: str
) -> None:
    unknown = sorted(set(mapping) - set(allowed))
    if unknown:
        raise _invalid(
            label,
            f"unknown key(s) {unknown} for format version "
            f"{DATASET_MANIFEST_FORMAT_VERSION}",
        )


def _require_portable_path(value: object, label: str) -> str:
    problem = portable_path_problem(value)
    if problem:
        raise _invalid(label, problem)
    assert isinstance(value, str)
    return value


def _require_digest(value: object, label: str) -> str:
    text = _require_string(value, label)
    if not _SHA256_PATTERN.fullmatch(text):
        raise _invalid(label, "expected a lowercase 64-character SHA-256 hex digest")
    return text


def _require_commit_or_none(value: object, label: str) -> str | None:
    if value is None:
        return None
    text = _require_string(value, label)
    if not _COMMIT_PATTERN.fullmatch(text):
        raise _invalid(label, "expected a hexadecimal commit id (7-40 chars) or null")
    return text


def _reject_absolute_command_tokens(command: str) -> None:
    """``generation_command`` must be reproducible: no absolute path tokens."""
    for token in command.split():
        if token.startswith("/") or re.match(r"^[A-Za-z]:[\\/]", token):
            raise _invalid(
                "generation_command", f"must not contain an absolute path ({token!r})"
            )


def _validate_provenance(provenance: object, label: str = "code_provenance") -> None:
    mapping = _require_object(provenance, label)
    missing = [key for key in PROVENANCE_REQUIRED_KEYS if key not in mapping]
    if missing:
        raise _invalid(label, f"missing required key(s) {missing}")
    _reject_unknown_keys(mapping, PROVENANCE_KEYS, label)
    _require_commit_or_none(
        mapping["training_execution_commit"], f"{label}.training_execution_commit"
    )
    _require_boolean_or_none(
        mapping["working_tree_dirty"], f"{label}.working_tree_dirty"
    )
    _require_commit_or_none(
        mapping["artifact_source_commit"], f"{label}.artifact_source_commit"
    )
    if "note" in mapping:
        _require_string(mapping["note"], f"{label}.note")


def _integrity(
    drift: list[dict[str, Any]] | None,
    kind: str,
    source: str | None,
    detail: str,
    **extra: Any,
) -> None:
    """Raise for the strict loader, or record a drift mismatch for verification."""
    if drift is None:
        raise _invalid(source or kind, detail)
    record: dict[str, Any] = {"kind": kind, "source": source, "detail": detail}
    record.update(extra)
    drift.append(record)


def _validate_phase_counts(
    counts: object, label: str, row_count: int, drift: list[dict[str, Any]] | None = None
) -> None:
    mapping = _require_object(counts, label)
    missing = [key for key in PHASE_KEYS if key not in mapping]
    if missing:
        raise _invalid(label, f"missing phase key(s) {missing}")
    _reject_unknown_keys(mapping, frozenset(PHASE_KEYS), label)
    total = 0
    for key in PHASE_KEYS:
        total += _require_integer(mapping[key], f"{label}.{key}", minimum=0)
    if total != row_count:
        _integrity(
            drift,
            "phase_count_mismatch",
            None,
            f"{label}: phase counts sum to {total} but row_count is {row_count}",
            expected=row_count,
            actual=total,
        )


def _validate_source_entry(
    entry: object, index: int, drift: list[dict[str, Any]] | None = None
) -> tuple[str, datetime, datetime]:
    label = f"source_files[{index}]"
    mapping = _require_object(entry, label)
    missing = [key for key in _FILE_REQUIRED_KEYS if key not in mapping]
    if missing:
        raise _invalid(label, f"missing required key(s) {missing}")
    _reject_unknown_keys(mapping, SOURCE_FILE_KEYS, label)
    source = _require_portable_path(mapping["source"], f"{label}.source")
    _require_digest(mapping["sha256"], f"{label}.sha256")
    _require_integer(mapping["size_bytes"], f"{label}.size_bytes", minimum=0)
    row_count = _require_integer(mapping["row_count"], f"{label}.row_count", minimum=1)
    _validate_phase_counts(
        mapping["phase_counts"], f"{label}.phase_counts", row_count, drift
    )
    earliest = _parse_timestamp_text(
        mapping["earliest_timestamp_utc"], f"{label}.earliest_timestamp_utc"
    )
    latest = _parse_timestamp_text(
        mapping["latest_timestamp_utc"], f"{label}.latest_timestamp_utc"
    )
    if latest < earliest:
        raise _invalid(
            label, "latest_timestamp_utc is earlier than earliest_timestamp_utc"
        )
    runs = _require_array(mapping["source_runs"], f"{label}.source_runs")
    if not runs:
        raise _invalid(f"{label}.source_runs", "expected at least one source/run identity")
    for position, run in enumerate(runs):
        _require_portable_path(run, f"{label}.source_runs[{position}]")
    if "row_kind" in mapping and mapping["row_kind"] not in ROW_KINDS:
        raise _invalid(f"{label}.row_kind", f"expected one of {list(ROW_KINDS)}")
    return source, earliest, latest


def _validate_aggregate(
    aggregate: object,
    entries: list[dict[str, Any]],
    drift: list[dict[str, Any]] | None = None,
) -> None:
    label = "aggregate"
    mapping = _require_object(aggregate, label)
    missing = [key for key in AGGREGATE_REQUIRED_KEYS if key not in mapping]
    if missing:
        raise _invalid(label, f"missing required key(s) {missing}")
    _reject_unknown_keys(mapping, AGGREGATE_KEYS, label)
    file_count = _require_integer(mapping["file_count"], f"{label}.file_count", minimum=1)
    if file_count != len(entries):
        _integrity(
            drift,
            "aggregate_mismatch",
            f"{label}.file_count",
            f"expected {len(entries)} source files, found {file_count}",
            expected=len(entries),
            actual=file_count,
        )
    expected_rows = sum(int(entry["row_count"]) for entry in entries)
    total_rows = _require_integer(mapping["total_rows"], f"{label}.total_rows", minimum=0)
    if total_rows != expected_rows:
        _integrity(
            drift,
            "aggregate_mismatch",
            f"{label}.total_rows",
            f"expected {expected_rows} rows (sum of source row counts), found {total_rows}",
            expected=expected_rows,
            actual=total_rows,
        )
    for key, phase in (
        ("normal_rows", "normal"),
        ("degraded_rows", "degraded"),
        ("recovery_rows", "recovery"),
        ("unlabelled_rows", UNLABELLED),
    ):
        expected = sum(int(entry["phase_counts"][phase]) for entry in entries)
        found = _require_integer(mapping[key], f"{label}.{key}", minimum=0)
        if found != expected:
            _integrity(
                drift,
                "aggregate_mismatch",
                f"{label}.{key}",
                f"expected {expected} {phase} rows, found {found}",
                expected=expected,
                actual=found,
            )
    earliest = _parse_timestamp_text(
        mapping["earliest_timestamp_utc"], f"{label}.earliest_timestamp_utc"
    )
    latest = _parse_timestamp_text(
        mapping["latest_timestamp_utc"], f"{label}.latest_timestamp_utc"
    )
    inventory_earliest = min(
        _parse_timestamp_text(entry["earliest_timestamp_utc"], "earliest_timestamp_utc")
        for entry in entries
    )
    inventory_latest = max(
        _parse_timestamp_text(entry["latest_timestamp_utc"], "latest_timestamp_utc")
        for entry in entries
    )
    if earliest != inventory_earliest:
        _integrity(
            drift,
            "aggregate_mismatch",
            f"{label}.earliest_timestamp_utc",
            "does not match the earliest timestamp in the inventory",
            expected=inventory_earliest.isoformat(),
            actual=earliest.isoformat(),
        )
    if latest != inventory_latest:
        _integrity(
            drift,
            "aggregate_mismatch",
            f"{label}.latest_timestamp_utc",
            "does not match the latest timestamp in the inventory",
            expected=inventory_latest.isoformat(),
            actual=latest.isoformat(),
        )


def _validate_manifest(
    manifest: object, *, drift: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Structurally and invariantly validate a manifest (see section docstring).

    With ``drift`` provided, integrity violations that describe drift —
    identity derivation, ordering, duplicates, phase-count sums, aggregate
    agreement, and the canonical-hash agreement of the recorded entries — are
    appended to ``drift`` as mismatch records instead of raising, so the
    read-only verifier can report them. Structural violations (wrong types,
    missing keys, unknown keys, unparseable timestamps, unsupported version)
    always raise.
    """
    mapping = _require_object(manifest, "manifest")
    missing = [key for key in REQUIRED_MANIFEST_KEYS if key not in mapping]
    if missing:
        raise _invalid("manifest", f"missing required key(s) {missing}")
    _reject_unknown_keys(mapping, TOP_LEVEL_KEYS, "manifest")

    version = mapping["manifest_format_version"]
    if isinstance(version, bool) or not isinstance(version, int):
        raise _invalid(
            "manifest_format_version",
            f"expected an integer, found {type(version).__name__}",
        )
    if version != DATASET_MANIFEST_FORMAT_VERSION:
        raise DatasetEvidenceError(
            f"unsupported dataset manifest format version: {version!r}",
            category="unsupported_manifest_version",
        )

    corpus = _require_digest(mapping["corpus_sha256"], "corpus_sha256")
    dataset_id = _require_string(mapping["dataset_id"], "dataset_id")
    if not _DATASET_ID_PATTERN.fullmatch(dataset_id):
        raise _invalid("dataset_id", "expected 'ares-dataset-<16 lowercase hex digits>'")
    derived = dataset_id_for(corpus)
    if dataset_id != derived:
        _integrity(
            drift,
            "manifest_identity_mismatch",
            "dataset_id",
            f"does not derive from corpus_sha256 (expected {derived!r})",
            expected=derived,
            actual=dataset_id,
        )

    _parse_timestamp_text(mapping["created_utc"], "created_utc")

    feature_order = _require_array(mapping["feature_order"], "feature_order")
    if not feature_order or not all(
        isinstance(item, str) and item for item in feature_order
    ):
        raise _invalid("feature_order", "expected a non-empty array of strings")

    _validate_provenance(mapping["code_provenance"])

    roots = _require_array(mapping["input_roots"], "input_roots")
    if not roots:
        raise _invalid("input_roots", "expected at least one input root")
    for position, root in enumerate(roots):
        _require_portable_path(root, f"input_roots[{position}]")

    discovery = _require_object(mapping["discovery"], "discovery")
    if "rule" not in discovery:
        raise _invalid("discovery", "missing required key(s) ['rule']")
    _reject_unknown_keys(discovery, DISCOVERY_KEYS, "discovery")
    _require_string(discovery["rule"], "discovery.rule")
    if "row_kind_detection" in discovery:
        _require_string(discovery["row_kind_detection"], "discovery.row_kind_detection")

    algorithm = _require_string(mapping["hash_algorithm"], "hash_algorithm")
    if algorithm != "sha256":
        raise _invalid("hash_algorithm", "expected 'sha256' (lowercase)")

    _require_string(mapping["canonicalization"], "canonicalization")
    command = _require_string(mapping["generation_command"], "generation_command")
    _reject_absolute_command_tokens(command)

    entries = _require_array(mapping["source_files"], "source_files")
    if not entries:
        raise _invalid("source_files", "expected at least one source file entry")
    sources = [
        _validate_source_entry(entry, index, drift)[0]
        for index, entry in enumerate(entries)
    ]
    if sources != sorted(sources):
        _integrity(
            drift,
            "ordering_mismatch",
            "source_files",
            "entries must be ordered by portable path",
            expected=sorted(sources),
            actual=sources,
        )
    duplicates = sorted({source for source in sources if sources.count(source) > 1})
    if duplicates:
        _integrity(
            drift,
            "duplicate_source",
            "source_files",
            f"duplicate source path(s) {duplicates}",
        )

    recomputed = canonical_corpus_sha256(entries)
    if recomputed != corpus:
        _integrity(
            drift,
            "corpus_hash_mismatch",
            "corpus_sha256",
            "does not match the canonical hash of the recorded source_files entries",
            expected=recomputed,
            actual=corpus,
        )

    _validate_aggregate(mapping["aggregate"], entries, drift)
    return mapping


# --- manifest loading and verification --------------------------------------


def load_manifest(path: str | Path) -> dict[str, Any]:
    """Load and strictly validate a dataset evidence manifest.

    Validation mirrors ``schemas/dataset_evidence_manifest.schema.json`` and the
    documented integrity invariants; see the validation section docstring.
    Field problems raise ``DatasetEvidenceError`` (category
    ``malformed_manifest``) naming the offending field, and an unsupported
    format version raises ``unsupported_manifest_version``. Malformed values are
    never coerced into valid ones.
    """
    source = Path(path)
    if not source.exists():
        raise DatasetEvidenceError(
            f"manifest not found: {source}", category="manifest_unreadable"
        )
    try:
        text = source.read_text(encoding="utf-8")
    except OSError as exc:
        raise DatasetEvidenceError(
            f"manifest could not be read: {exc}", category="manifest_unreadable"
        ) from exc
    try:
        manifest = json.loads(text)
    except json.JSONDecodeError as exc:
        raise DatasetEvidenceError(
            f"manifest is not valid JSON: {exc}", category="malformed_manifest"
        ) from exc
    return _validate_manifest(manifest)


def _mismatch(
    kind: str, source: str | None, detail: str, **extra: Any
) -> dict[str, Any]:
    payload: dict[str, Any] = {"kind": kind, "source": source, "detail": detail}
    payload.update(extra)
    return payload


def verify_manifest(
    manifest: dict[str, Any],
    *,
    base: str | Path = PROJECT_ROOT,
    roots: Sequence[str | Path] | None = None,
    manifest_sha256: str | None = None,
    inspect_files: bool = True,
) -> dict[str, Any]:
    """Read-only verification of a manifest against the dataset on disk.

    The pass runs in fixed, auditable steps and never writes anything:

    1. structural + integrity validation of the manifest itself;
    2. resolution of the dataset roots against ``base`` (or explicit ``roots``);
    3. re-discovery of the JSONL set, compared with the recorded inventory;
    4. recomputation of per-file SHA-256 over the raw bytes;
    5. recomputation of the canonical aggregate corpus identity;
    6. comparison of row counts, phase counts, timestamp bounds, and
       source/run identities;
    7. comparison of the frozen feature contract.

    Any deviation is reported as a machine-readable mismatch with a ``kind``;
    ``verified`` is true only when the mismatch list is empty. The ``steps``
    field records which steps ran so a consumed report is auditable.
    """
    base_path = Path(base).resolve()
    mismatches: list[dict[str, Any]] = []
    step_details: list[tuple[str, str]] = []

    # Step 1 — the manifest must satisfy the format contract. Structural
    # problems raise (the CLI maps that to exit code 2); integrity drift is
    # collected as mismatches and verified below.
    drift: list[dict[str, Any]] = []
    _validate_manifest(manifest, drift=drift)
    mismatches.extend(drift)
    step_details.append(
        (
            "manifest_integrity",
            f"format version {manifest['manifest_format_version']}, "
            f"{len(manifest['source_files'])} recorded source files",
        )
    )

    recorded = {str(entry["source"]): entry for entry in manifest["source_files"]}

    # Step 7 (contract) — the dataset must be valid for the frozen features.
    if list(manifest["feature_order"]) != list(FEATURE_ORDER):
        mismatches.append(
            _mismatch(
                "feature_contract_mismatch",
                None,
                "manifest feature_order does not match the frozen detector contract",
                expected=list(FEATURE_ORDER),
                actual=list(manifest["feature_order"]),
            )
        )
        step_details.append(("feature_contract", "frozen feature order mismatch"))
    else:
        step_details.append(("feature_contract", "frozen feature order matches"))

    # Step 2/3 — resolve the declared roots (or explicit overrides) and
    # re-discover the dataset, so added files cannot slip in unnoticed.
    if roots is not None:
        root_paths: list[Path] = [Path(item) for item in roots]
        declared_roots = [_output_label(item, base_path) for item in root_paths]
    else:
        declared_roots = [str(item) for item in manifest["input_roots"]]
        root_paths = [resolve_portable(item, base_path) for item in declared_roots]
    try:
        discovered_paths = discover_inputs(root_paths, base_path)
        discovery_error: DatasetEvidenceError | None = None
    except DatasetEvidenceError as exc:
        discovered_paths = []
        discovery_error = exc
        mismatches.append(
            _mismatch("discovery_failure", None, f"{exc.category}: {exc}")
        )
    step_details.append(
        (
            "discovery",
            f"{len(discovered_paths)} JSONL file(s) under {declared_roots}",
        )
    )

    discovered = {portable_path(path, base_path): path for path in discovered_paths}
    for source in sorted(set(recorded) - set(discovered)):
        if discovery_error is None:
            mismatches.append(
                _mismatch(
                    "missing_file", source, "recorded input file is no longer present"
                )
            )
    for source in sorted(set(discovered) - set(recorded)):
        mismatches.append(
            _mismatch(
                "added_file", source, "input file is not recorded in the manifest"
            )
        )

    # Step 4/6 — re-hash every recorded file and compare its parsed inventory.
    actual_entries: list[dict[str, Any]] = []
    for source in sorted(discovered):
        path = discovered[source]
        entry = recorded.get(source)
        if entry is None:
            continue  # already reported as added_file
        digest = sha256_file(path)
        size = path.stat().st_size
        if digest != entry["sha256"]:
            mismatches.append(
                _mismatch(
                    "changed_file",
                    source,
                    "file bytes changed: sha256 mismatch",
                    expected=entry["sha256"],
                    actual=digest,
                )
            )
        elif int(entry["size_bytes"]) != size:
            mismatches.append(
                _mismatch(
                    "changed_file",
                    source,
                    "file size changed",
                    expected=int(entry["size_bytes"]),
                    actual=size,
                )
            )
        if not inspect_files:
            actual_entries.append(
                {"source": source, "sha256": digest, "size_bytes": size}
            )
            continue
        try:
            inventory = inspect_source_file(path, base_path).to_dict()
        except DatasetEvidenceError as exc:
            mismatches.append(
                _mismatch("unreadable_input", source, f"{exc.category}: {exc}")
            )
            continue
        actual_entries.append(
            {
                "source": inventory["source"],
                "sha256": inventory["sha256"],
                "size_bytes": inventory["size_bytes"],
            }
        )
        if inventory["row_count"] != int(entry["row_count"]):
            mismatches.append(
                _mismatch(
                    "row_count_mismatch",
                    source,
                    "parsed row count changed",
                    expected=int(entry["row_count"]),
                    actual=inventory["row_count"],
                )
            )
        if dict(inventory["phase_counts"]) != dict(entry["phase_counts"]):
            mismatches.append(
                _mismatch(
                    "phase_count_mismatch",
                    source,
                    "experiment_phase counts changed",
                    expected=dict(entry["phase_counts"]),
                    actual=dict(inventory["phase_counts"]),
                )
            )
        if [
            inventory["earliest_timestamp_utc"],
            inventory["latest_timestamp_utc"],
        ] != [
            entry["earliest_timestamp_utc"],
            entry["latest_timestamp_utc"],
        ]:
            mismatches.append(
                _mismatch(
                    "timestamp_mismatch",
                    source,
                    "observation timestamp bounds changed",
                    expected=[
                        entry["earliest_timestamp_utc"],
                        entry["latest_timestamp_utc"],
                    ],
                    actual=[
                        inventory["earliest_timestamp_utc"],
                        inventory["latest_timestamp_utc"],
                    ],
                )
            )
        if list(inventory["source_runs"]) != list(entry["source_runs"]):
            mismatches.append(
                _mismatch(
                    "source_runs_mismatch",
                    source,
                    "source/run identities changed",
                    expected=list(entry["source_runs"]),
                    actual=list(inventory["source_runs"]),
                )
            )
    step_details.append(
        (
            "file_inventory",
            f"{len(discovered)} file(s) hashed and inspected"
            if inspect_files
            else f"{len(discovered)} file(s) hashed (content inspection skipped)",
        )
    )

    # Step 5 — recompute the canonical corpus identity from the files present.
    if inspect_files and actual_entries:
        actual_hash = canonical_corpus_sha256(actual_entries)
        if actual_hash != manifest["corpus_sha256"]:
            already_reported = any(
                item["kind"] in ("changed_file", "missing_file", "added_file")
                for item in mismatches
            )
            if not already_reported:
                mismatches.append(
                    _mismatch(
                        "corpus_hash_mismatch",
                        None,
                        "aggregate corpus hash changed",
                        expected=manifest["corpus_sha256"],
                        actual=actual_hash,
                    )
                )
        step_details.append(("corpus_identity", f"recomputed corpus_sha256 {actual_hash}"))
    else:
        step_details.append(
            (
                "corpus_identity",
                "skipped: the canonical hash needs per-file hashes of every file",
            )
        )

    categories = [item["kind"] for item in mismatches]
    failed_steps = {
        step
        for step, kinds in STEP_KINDS.items()
        if any(category in kinds for category in categories)
    }
    steps = [
        {
            "step": name,
            "status": "failed" if name in failed_steps else "ok",
            "detail": detail,
        }
        for name, detail in step_details
    ]
    return {
        "verified": not mismatches,
        "category": "verified" if not mismatches else categories[0],
        "categories": categories,
        "mismatch_count": len(mismatches),
        "manifest": str(manifest["dataset_id"]),
        "manifest_sha256": manifest_sha256,
        "manifest_format_version": manifest["manifest_format_version"],
        "dataset_id": manifest["dataset_id"],
        "corpus_sha256": manifest["corpus_sha256"],
        "feature_order": list(manifest["feature_order"]),
        "declared_roots": declared_roots,
        "checked_file_count": len(discovered),
        "expected_file_count": len(recorded),
        "mismatches": mismatches,
        "steps": steps,
    }
