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
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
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


def discover_inputs(
    roots: Sequence[str | Path], base: str | Path = PROJECT_ROOT
) -> list[Path]:
    """Expand roots to a deterministic, portable-path-ordered file list."""
    if not roots:
        raise DatasetEvidenceError(
            "at least one input root is required", category="empty_input"
        )
    files: set[Path] = set()
    for root in roots:
        root_path = Path(root)
        if not root_path.exists():
            raise DatasetEvidenceError(
                f"input path not found: {root_path}", category="missing_input"
            )
        if root_path.is_dir():
            files.update(
                candidate
                for candidate in root_path.rglob("*.jsonl")
                if candidate.is_file()
            )
        elif root_path.suffix == ".jsonl":
            files.add(root_path)
        else:
            raise DatasetEvidenceError(
                f"input is neither a directory nor a .jsonl file: {root_path}",
                category="unsupported_input",
            )
    if not files:
        raise DatasetEvidenceError(
            "no JSONL inputs were discovered under the given roots",
            category="empty_input",
        )
    ordered = sorted(files, key=lambda item: portable_path(item, base))
    return ordered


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


def _inspect_candidate(path: Path, portable: str, base: Path) -> SourceInventory:
    """Inventory a prepared candidate file, reusing candidate validation.

    Candidate rows carry their originating source path and line number, so the
    phase of every row is read from the source telemetry it was derived from
    instead of being inferred from the candidate file itself.
    """
    from scripts.run_anomaly_experiment import load_candidates

    try:
        candidates = load_candidates(path)
    except (ValueError, OSError, KeyError) as exc:
        raise DatasetEvidenceError(
            f"{portable}: invalid candidate file: {exc}",
            category="malformed_telemetry",
        ) from exc

    phase_by_source_line: dict[tuple[str, int], str] = {}
    phases: Counter[str] = Counter()
    for candidate in candidates:
        key = (candidate.source, candidate.line_number)
        if key not in phase_by_source_line:
            source_path = Path(candidate.source)
            if not source_path.exists():
                raise DatasetEvidenceError(
                    f"{portable}: candidate source is missing: {candidate.source}",
                    category="missing_input",
                )
            rows, issues, _blank = load_observations_detailed(source_path)
            if issues:
                raise DatasetEvidenceError(
                    f"{portable}: malformed candidate source {candidate.source}: "
                    f"{issues[0].details}",
                    category="malformed_telemetry",
                )
            for row in rows:
                phase_by_source_line[
                    (source_path.resolve().as_posix(), row.line_number)
                ] = _phase_of(row.observation.experiment_phase)
        phases[phase_by_source_line[key]] += 1

    runs = sorted({_portable_or_name(Path(item.source), base) for item in candidates})
    timestamps = [
        _aware_utc(item.timestamp, source=portable) for item in candidates
    ]
    return SourceInventory(
        source=portable,
        sha256=sha256_file(path),
        size_bytes=path.stat().st_size,
        row_count=len(candidates),
        phase_counts={key: phases.get(key, 0) for key in PHASE_KEYS},
        earliest_timestamp_utc=min(timestamps).isoformat(),
        latest_timestamp_utc=max(timestamps).isoformat(),
        source_runs=runs,
        row_kind="candidate",
    )


def _portable_or_name(path: Path, base: Path) -> str:
    try:
        return portable_path(path, base)
    except DatasetEvidenceError:
        return path.name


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
    """A reproducible command line containing only portable paths."""
    portable_roots = [_portable_or_name(Path(item), base) for item in roots]
    return (
        "python scripts/build_dataset_manifest.py --input "
        + " ".join(portable_roots)
        + " --output "
        + _portable_or_name(Path(output), base)
    )


def build_manifest(
    *,
    roots: Sequence[str | Path],
    base: str | Path = PROJECT_ROOT,
    output: str | Path = "dataset-manifest.json",
    created_utc: str | None = None,
    execution_commit: str | None = None,
    generation_command: str | None = None,
) -> dict[str, Any]:
    """Build a deterministic dataset evidence manifest for the given roots."""
    base_path = Path(base)
    files = discover_inputs(roots, base_path)
    inventories = [inspect_source_file(path, base_path) for path in files]
    entries = [item.to_dict() for item in inventories]
    corpus_sha256 = canonical_corpus_sha256(entries)
    command = generation_command or _generation_command(roots, output, base_path)
    if execution_commit is None:
        from scripts.code_provenance import read_git_commit

        execution_commit = read_git_commit()
    provenance = code_provenance(execution_commit)
    return {
        "manifest_format_version": DATASET_MANIFEST_FORMAT_VERSION,
        "dataset_id": dataset_id_for(corpus_sha256),
        "created_utc": created_utc or utc_now_iso(),
        "feature_order": list(FEATURE_ORDER),
        "code_provenance": provenance,
        "input_roots": [_portable_or_name(Path(item), base_path) for item in roots],
        "discovery": {
            "rule": DISCOVERY_RULE,
            "row_kind_detection": (
                "rows carrying a 'features' vector are treated as prepared "
                "candidate rows (validated through load_candidates); otherwise the "
                "shared telemetry loader is used"
            ),
        },
        "source_files": entries,
        "aggregate": _aggregate(inventories),
        "corpus_sha256": corpus_sha256,
        "hash_algorithm": "sha256",
        "canonicalization": CANONICALIZATION_RULE,
        "generation_command": command,
    }


def write_manifest(path: str | Path, manifest: dict[str, Any]) -> Path:
    """Write a manifest as pretty, deterministic JSON (sorted keys)."""
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return destination


# --- manifest loading and verification --------------------------------------


def load_manifest(path: str | Path) -> dict[str, Any]:
    """Load and structurally validate a dataset evidence manifest."""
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
    if not isinstance(manifest, dict):
        raise DatasetEvidenceError(
            "manifest must be a JSON object", category="malformed_manifest"
        )
    missing = [key for key in REQUIRED_MANIFEST_KEYS if key not in manifest]
    if missing:
        raise DatasetEvidenceError(
            f"manifest is missing required keys: {missing}", category="malformed_manifest"
        )
    if manifest["manifest_format_version"] != DATASET_MANIFEST_FORMAT_VERSION:
        raise DatasetEvidenceError(
            "unsupported dataset manifest format version: "
            f"{manifest['manifest_format_version']!r}",
            category="unsupported_manifest_version",
        )
    entries = manifest["source_files"]
    if not isinstance(entries, list) or not entries:
        raise DatasetEvidenceError(
            "manifest must list at least one source file", category="malformed_manifest"
        )
    for entry in entries:
        if not isinstance(entry, dict):
            raise DatasetEvidenceError(
                "each source_files entry must be an object",
                category="malformed_manifest",
            )
        absent = [key for key in _FILE_REQUIRED_KEYS if key not in entry]
        if absent:
            raise DatasetEvidenceError(
                f"source_files entry {entry.get('source')!r} is missing keys: {absent}",
                category="malformed_manifest",
            )
    return manifest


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

    Detects: missing files, added files, changed bytes, row-count changes,
    phase-count changes, timestamp changes, source/run changes, feature-contract
    drift, and aggregate-hash drift. Never regenerates or rewrites a manifest.
    """
    base_path = Path(base)
    mismatches: list[dict[str, Any]] = []
    recorded = {str(entry["source"]): entry for entry in manifest["source_files"]}

    if list(manifest.get("feature_order", [])) != list(FEATURE_ORDER):
        mismatches.append(
            _mismatch(
                "feature_contract_mismatch",
                None,
                "manifest feature_order does not match the frozen detector contract",
                expected=list(FEATURE_ORDER),
                actual=list(manifest.get("feature_order", [])),
            )
        )

    # Recompute the aggregate hash from the manifest's own entries first: this
    # catches a hand-edited manifest even when the files on disk are intact.
    recorded_hash = canonical_corpus_sha256(list(manifest["source_files"]))
    if recorded_hash != manifest["corpus_sha256"]:
        mismatches.append(
            _mismatch(
                "corpus_hash_mismatch",
                None,
                "manifest corpus_sha256 does not match its own source_files entries",
                expected=recorded_hash,
                actual=manifest["corpus_sha256"],
            )
        )

    # Re-discover the dataset: recorded roots are portable strings (resolved
    # against the base), while explicit overrides are local filesystem paths.
    root_paths: list[Path] | None = None
    if roots is not None:
        root_paths = [Path(item) for item in roots]
        declared_roots = [_portable_or_name(item, base_path) for item in root_paths]
    else:
        declared_roots = [str(item) for item in manifest["input_roots"]]
    try:
        if root_paths is None:
            root_paths = [resolve_portable(item, base_path) for item in declared_roots]
        discovered_paths = discover_inputs(root_paths, base_path)
        discovery_error: DatasetEvidenceError | None = None
    except DatasetEvidenceError as exc:
        discovered_paths = []
        discovery_error = exc
        mismatches.append(
            _mismatch("discovery_failure", None, f"{exc.category}: {exc}")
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

    actual_entries: list[dict[str, Any]] = []
    for source in sorted(discovered):
        path = discovered[source]
        entry = recorded.get(source)
        digest = sha256_file(path)
        size = path.stat().st_size
        if entry is None:
            continue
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
                {
                    "source": source,
                    "sha256": digest,
                    "size_bytes": size,
                }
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

    if inspect_files and actual_entries:
        actual_hash = canonical_corpus_sha256(actual_entries)
        if actual_hash != manifest["corpus_sha256"] and not any(
            item["kind"] in ("changed_file", "missing_file", "added_file")
            for item in mismatches
        ):
            mismatches.append(
                _mismatch(
                    "corpus_hash_mismatch",
                    None,
                    "aggregate corpus hash changed",
                    expected=manifest["corpus_sha256"],
                    actual=actual_hash,
                )
            )

    categories = [item["kind"] for item in mismatches]
    return {
        "verified": not mismatches,
        "category": "verified" if not mismatches else categories[0],
        "categories": categories,
        "manifest": str(manifest.get("dataset_id", "unknown")),
        "manifest_sha256": manifest_sha256,
        "manifest_format_version": manifest.get("manifest_format_version"),
        "dataset_id": manifest.get("dataset_id"),
        "corpus_sha256": manifest.get("corpus_sha256"),
        "feature_order": list(manifest.get("feature_order", [])),
        "declared_roots": declared_roots,
        "checked_file_count": len(discovered),
        "expected_file_count": len(recorded),
        "mismatches": mismatches,
    }
