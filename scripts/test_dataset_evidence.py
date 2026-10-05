"""Phase 0.22 — tests for dataset evidence manifests and verification."""

from __future__ import annotations

import dataclasses
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

from scripts.build_dataset_manifest import main as build_main
from scripts.dataset_evidence import (
    CANONICAL_PREFIX,
    DATASET_MANIFEST_FORMAT_VERSION,
    DatasetEvidenceError,
    build_manifest,
    canonical_corpus_sha256,
    dataset_id_for,
    discover_inputs,
    inspect_source_file,
    load_manifest,
    portable_path,
    resolve_portable,
    verify_manifest,
    write_manifest,
)
from scripts.code_provenance import read_git_commit, working_tree_dirty
from scripts.payment_telemetry import TelemetryObservation, load_observations_detailed
from scripts.verify_dataset_manifest import main as verify_main
from services.anomaly_service.model import AnomalyDetector
from services.anomaly_service.schemas import FEATURE_ORDER

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PINNED_CREATED = "2026-10-03T00:00:00+00:00"
#: Test-only commit id (hex shaped so it satisfies the manifest contract).
TEST_COMMIT = "0123456789abcdef0123456789abcdef01234567"
SCHEMA_PATH = PROJECT_ROOT / "schemas" / "dataset_evidence_manifest.schema.json"


# --- fixtures ----------------------------------------------------------------


def sha256_of_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_raw_manifest(path: Path, manifest: dict) -> Path:
    """Persist a manifest *without* validation.

    The official writer validates before writing (see ``write_manifest``), so
    tests that must place a deliberately invalid or hand-edited manifest on disk
    use this helper to simulate an artifact produced outside the builder.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return path


def observation(
    timestamp: str,
    phase: str | None = "normal",
    latency: float = 12.0,
    error_rate: float = 0.0,
) -> TelemetryObservation:
    return TelemetryObservation(
        timestamp=timestamp,
        service="payment_service",
        window_seconds=1.0,
        request_count=10,
        error_count=int(round(error_rate / 10)),
        error_rate_pct=error_rate,
        avg_latency_ms=latency,
        avg_success_latency_ms=latency,
        avg_error_latency_ms=None,
        cpu_usage_pct=None,
        packet_loss_pct=None,
        fault_latency_ms=0.0,
        fault_error_rate_pct=0.0,
        detector_evaluated=False,
        detector_result=None,
        detector_skip_reason="detector not ready",
        experiment_phase=phase,
    )


def write_rows(path: Path, rows) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(row.model_dump_json() + "\n" for row in rows), encoding="utf-8"
    )
    return path


def build_dataset(root: Path) -> Path:
    """Three normal source/runs plus degraded and recovery windows."""
    source = root / "telemetry"
    write_rows(
        source / "normal-a.jsonl",
        [
            observation(f"2026-10-01T10:00:{index:02d}+00:00", latency=10.0 + index * 0.1)
            for index in range(6)
        ],
    )
    write_rows(
        source / "normal-b.jsonl",
        [
            observation(f"2026-10-01T11:00:{index:02d}+00:00", latency=11.0 + index * 0.1)
            for index in range(6)
        ],
    )
    write_rows(
        source / "normal-c.jsonl",
        [
            observation(f"2026-10-01T12:00:{index:02d}+00:00", latency=12.0 + index * 0.1)
            for index in range(6)
        ],
    )
    write_rows(
        source / "mixed-degraded.jsonl",
        [
            observation(
                f"2026-10-01T13:00:{index:02d}+00:00",
                phase="degraded",
                latency=500.0,
                error_rate=50.0,
            )
            for index in range(4)
        ],
    )
    write_rows(
        source / "mixed-recovery.jsonl",
        [
            observation(
                f"2026-10-01T14:00:{index:02d}+00:00",
                phase="recovery",
                latency=14.0,
                error_rate=2.0,
            )
            for index in range(4)
        ],
    )
    return source


def build_manifest_for(source: Path, output: Path, **overrides):
    manifest = build_manifest(
        roots=[source],
        base=source.parent,
        output=output,
        created_utc=PINNED_CREATED,
        execution_commit=TEST_COMMIT,
        **overrides,
    )
    write_manifest(output, manifest)
    return manifest


# --- determinism and ordering ------------------------------------------------


def test_same_bytes_produce_identical_manifest_and_hash(tmp_path):
    source = build_dataset(tmp_path)
    first = build_manifest_for(source, tmp_path / "m.json")
    first_bytes = (tmp_path / "m.json").read_bytes()
    second = build_manifest_for(source, tmp_path / "m.json")
    assert first == second
    assert first["corpus_sha256"] == second["corpus_sha256"]
    assert first_bytes == (tmp_path / "m.json").read_bytes()
    assert first["created_utc"] == PINNED_CREATED
    assert first["dataset_id"] == dataset_id_for(first["corpus_sha256"])


def test_one_byte_change_changes_the_file_digest_and_aggregate_hash(tmp_path):
    source = build_dataset(tmp_path)
    before = build_manifest_for(source, tmp_path / "m.json")
    target = source / "normal-a.jsonl"
    original = target.read_bytes()
    mutated = original.replace(b'"avg_latency_ms":10.1', b'"avg_latency_ms":10.9', 1)
    assert mutated != original and len(mutated) == len(original)
    target.write_bytes(mutated)
    after = build_manifest_for(source, tmp_path / "m.json")
    first = {entry["source"]: entry for entry in before["source_files"]}
    second = {entry["source"]: entry for entry in after["source_files"]}
    changed = "telemetry/normal-a.jsonl"
    assert first[changed]["sha256"] != second[changed]["sha256"]
    assert before["corpus_sha256"] != after["corpus_sha256"]


def test_input_root_order_does_not_change_manifest_ordering(tmp_path):
    source = build_dataset(tmp_path)
    roots = [source, source / "normal-a.jsonl"]
    forward = build_manifest(
        roots=roots, base=source.parent, output="m.json", created_utc=PINNED_CREATED
    )
    reversed_order = build_manifest(
        roots=list(reversed(roots)),
        base=source.parent,
        output="m.json",
        created_utc=PINNED_CREATED,
    )
    assert forward["source_files"] == reversed_order["source_files"]
    assert forward["corpus_sha256"] == reversed_order["corpus_sha256"]
    paths = [entry["source"] for entry in forward["source_files"]]
    assert paths == sorted(paths)


def test_discovery_order_is_independent_of_directory_traversal(tmp_path):
    source = build_dataset(tmp_path)
    discovered = discover_inputs([source], source.parent)
    portables = [portable_path(path, source.parent) for path in discovered]
    assert portables == sorted(portables)
    assert len(portables) == len(set(portables))


def test_canonical_hash_is_documented_and_order_independent():
    entries = [
        {"source": "b.jsonl", "sha256": "b" * 64, "size_bytes": 2},
        {"source": "a.jsonl", "sha256": "a" * 64, "size_bytes": 1},
    ]
    digest = hashlib.sha256()
    digest.update(CANONICAL_PREFIX)
    digest.update(b"a.jsonl\t" + b"a" * 64 + b"\t1\n")
    digest.update(b"b.jsonl\t" + b"b" * 64 + b"\t2\n")
    assert canonical_corpus_sha256(entries) == digest.hexdigest()
    assert canonical_corpus_sha256(list(reversed(entries))) == digest.hexdigest()


# --- inventory ---------------------------------------------------------------


def test_inventory_records_counts_phases_and_timestamps(tmp_path):
    source = build_dataset(tmp_path)
    manifest = build_manifest_for(source, tmp_path / "m.json")
    entries = {entry["source"]: entry for entry in manifest["source_files"]}
    normal = entries["telemetry/normal-a.jsonl"]
    assert normal["row_count"] == 6
    assert normal["phase_counts"] == {
        "normal": 6,
        "degraded": 0,
        "recovery": 0,
        "unlabelled": 0,
    }
    assert normal["earliest_timestamp_utc"] == "2026-10-01T10:00:00+00:00"
    assert normal["latest_timestamp_utc"] == "2026-10-01T10:00:05+00:00"
    assert normal["source_runs"] == ["telemetry/normal-a.jsonl"]
    assert normal["row_kind"] == "telemetry"
    assert manifest["aggregate"] == {
        "file_count": 5,
        "total_rows": 26,
        "normal_rows": 18,
        "degraded_rows": 4,
        "recovery_rows": 4,
        "unlabelled_rows": 0,
        "earliest_timestamp_utc": "2026-10-01T10:00:00+00:00",
        "latest_timestamp_utc": "2026-10-01T14:00:03+00:00",
    }
    assert manifest["feature_order"] == list(FEATURE_ORDER)


def test_legacy_rows_without_phase_stay_visible(tmp_path):
    source = tmp_path / "telemetry"
    legacy = observation("2026-10-01T10:00:00+00:00").model_dump(mode="json")
    legacy.pop("experiment_phase")
    path = source / "legacy.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(legacy) + "\n", encoding="utf-8")
    inventory = inspect_source_file(path, tmp_path)
    assert inventory.row_count == 1
    assert inventory.phase_counts["unlabelled"] == 1


# --- verification ------------------------------------------------------------


def test_unchanged_dataset_verifies(tmp_path):
    source = build_dataset(tmp_path)
    build_manifest_for(source, tmp_path / "m.json")
    manifest = load_manifest(tmp_path / "m.json")
    outcome = verify_manifest(manifest, base=tmp_path)
    assert outcome["verified"] is True
    assert outcome["category"] == "verified"
    assert outcome["mismatches"] == []
    assert outcome["checked_file_count"] == 5


def test_modified_byte_fails_verification(tmp_path):
    source = build_dataset(tmp_path)
    build_manifest_for(source, tmp_path / "m.json")
    manifest = load_manifest(tmp_path / "m.json")
    target = source / "normal-b.jsonl"  # same-size tamper keeps byte length equal
    original = target.read_bytes()
    mutated = original.replace(b'"avg_latency_ms":11.1', b'"avg_latency_ms":11.9', 1)
    assert mutated != original and len(mutated) == len(original)
    target.write_bytes(mutated)
    assert target.stat().st_size == len(original)
    outcome = verify_manifest(manifest, base=tmp_path)
    assert outcome["verified"] is False
    assert "changed_file" in outcome["categories"]


def test_row_count_change_without_size_change_fails(tmp_path):
    source = build_dataset(tmp_path)
    build_manifest_for(source, tmp_path / "m.json")
    manifest = load_manifest(tmp_path / "m.json")
    target = source / "normal-c.jsonl"
    text = target.read_text(encoding="utf-8")
    # Same byte length, different row structure: 12.0 -> 1.2 shifts a digit only.
    mutated = text.replace('"avg_latency_ms":12.0', '"avg_latency_ms":1.20')
    assert len(mutated) == len(text)
    target.write_text(mutated, encoding="utf-8")
    outcome = verify_manifest(manifest, base=tmp_path)
    assert outcome["verified"] is False
    assert "changed_file" in outcome["categories"]


def test_deleted_file_fails_verification(tmp_path):
    source = build_dataset(tmp_path)
    build_manifest_for(source, tmp_path / "m.json")
    manifest = load_manifest(tmp_path / "m.json")
    (source / "normal-a.jsonl").unlink()
    outcome = verify_manifest(manifest, base=tmp_path)
    assert outcome["verified"] is False
    assert "missing_file" in outcome["categories"]


def test_added_file_fails_verification(tmp_path):
    source = build_dataset(tmp_path)
    build_manifest_for(source, tmp_path / "m.json")
    manifest = load_manifest(tmp_path / "m.json")
    write_rows(
        source / "normal-d.jsonl",
        [observation("2026-10-01T15:00:00+00:00", latency=13.0)],
    )
    outcome = verify_manifest(manifest, base=tmp_path)
    assert outcome["verified"] is False
    assert "added_file" in outcome["categories"]
    added = [item for item in outcome["mismatches"] if item["kind"] == "added_file"]
    assert added[0]["source"] == "telemetry/normal-d.jsonl"


def test_phase_change_fails_verification(tmp_path):
    source = build_dataset(tmp_path)
    build_manifest_for(source, tmp_path / "m.json")
    manifest = load_manifest(tmp_path / "m.json")
    write_rows(
        source / "normal-a.jsonl",
        [
            observation(f"2026-10-01T10:00:{index:02d}+00:00", phase="degraded", latency=10.0)
            for index in range(6)
        ],
    )
    outcome = verify_manifest(manifest, base=tmp_path)
    assert outcome["verified"] is False
    kinds = outcome["categories"]
    assert "changed_file" in kinds or "phase_count_mismatch" in kinds


def test_timestamp_change_fails_verification(tmp_path):
    source = build_dataset(tmp_path)
    build_manifest_for(source, tmp_path / "m.json")
    manifest = load_manifest(tmp_path / "m.json")
    write_rows(
        source / "normal-a.jsonl",
        [
            observation(f"2026-10-09T10:00:{index:02d}+00:00", latency=10.0 + index * 0.1)
            for index in range(6)
        ],
    )
    outcome = verify_manifest(manifest, base=tmp_path)
    assert outcome["verified"] is False
    assert any(
        kind in outcome["categories"]
        for kind in ("timestamp_mismatch", "changed_file")
    )


def test_metadata_only_tampering_is_detected(tmp_path):
    """Hand-edited manifest metadata must fail even when file bytes are intact."""
    source = build_dataset(tmp_path)
    manifest = build_manifest_for(source, tmp_path / "m.json")
    mutations = {
        "row_count_mismatch": lambda m: m["source_files"][0].__setitem__(
            "row_count", 999
        ),
        "phase_count_mismatch": lambda m: m["source_files"][0]["phase_counts"].__setitem__(
            "degraded", 7
        ),
        "timestamp_mismatch": lambda m: m["source_files"][0].__setitem__(
            "earliest_timestamp_utc", "2020-01-01T00:00:00+00:00"
        ),
    }
    for expected_kind, mutate in mutations.items():
        tampered = json.loads(json.dumps(manifest))
        mutate(tampered)
        outcome = verify_manifest(tampered, base=tmp_path)
        assert outcome["verified"] is False, expected_kind
        assert expected_kind in outcome["categories"], expected_kind


def test_hand_edited_corpus_hash_is_detected(tmp_path):
    source = build_dataset(tmp_path)
    manifest = build_manifest_for(source, tmp_path / "m.json")
    tampered = json.loads(json.dumps(manifest))
    tampered["corpus_sha256"] = "0" * 64
    outcome = verify_manifest(tampered, base=tmp_path)
    assert outcome["verified"] is False
    assert "corpus_hash_mismatch" in outcome["categories"]


def test_feature_contract_drift_is_detected(tmp_path):
    source = build_dataset(tmp_path)
    manifest = build_manifest_for(source, tmp_path / "m.json")
    tampered = json.loads(json.dumps(manifest))
    tampered["feature_order"] = ["avg_latency_ms"]
    outcome = verify_manifest(tampered, base=tmp_path)
    assert outcome["verified"] is False
    assert "feature_contract_mismatch" in outcome["categories"]


def test_verification_is_read_only(tmp_path):
    source = build_dataset(tmp_path)
    manifest_path = tmp_path / "m.json"
    build_manifest_for(source, manifest_path)
    before = manifest_path.read_bytes()
    verify_manifest(load_manifest(manifest_path), base=tmp_path)
    assert manifest_path.read_bytes() == before


# --- portable paths and safety ----------------------------------------------


def test_manifest_contains_no_absolute_paths_or_home_directories(tmp_path):
    source = build_dataset(tmp_path)
    manifest = build_manifest_for(source, tmp_path / "m.json")
    text = (tmp_path / "m.json").read_text(encoding="utf-8")
    assert str(tmp_path) not in text
    assert "/home/" not in text
    assert "/tmp/" not in text
    assert str(Path.home()) not in text
    for entry in manifest["source_files"]:
        assert not entry["source"].startswith("/")
        assert ".." not in Path(entry["source"]).parts
    for root in manifest["input_roots"]:
        assert not root.startswith("/")
    # Every recorded path is relative; no JSON string value may start with "/".
    assert '": "/' not in text
    assert "python scripts/build_dataset_manifest.py --input telemetry" in manifest[
        "generation_command"
    ]


def test_paths_outside_the_base_directory_are_rejected(tmp_path):
    outside = tmp_path / "outside"
    base = tmp_path / "base"
    base.mkdir()
    write_rows(
        outside / "d.jsonl", [observation("2026-10-01T10:00:00+00:00")]
    )
    with pytest.raises(DatasetEvidenceError) as error:
        build_manifest(roots=[outside], base=base, output="m.json")
    assert error.value.category == "non_portable_path"


def test_recorded_paths_resolve_inside_the_base_directory(tmp_path):
    resolved = resolve_portable("telemetry/normal-a.jsonl", tmp_path)
    assert resolved == (tmp_path / "telemetry" / "normal-a.jsonl").resolve()
    with pytest.raises(DatasetEvidenceError):
        resolve_portable("/etc/passwd", tmp_path)
    with pytest.raises(DatasetEvidenceError):
        resolve_portable("../escape.jsonl", tmp_path)


def test_manifest_contains_no_secrets_or_observation_payloads(tmp_path):
    source = build_dataset(tmp_path)
    build_manifest_for(source, tmp_path / "m.json")
    text = (tmp_path / "m.json").read_text(encoding="utf-8")
    for forbidden in ("token", "api_key", "password", "secret", "Bearer "):
        assert forbidden.lower() not in text.lower()
    # No metric payloads: only counts, digests, and timestamps are recorded.
    assert "avg_latency_ms" not in text.replace('"avg_latency_ms",', "")
    assert "request_count" not in text


# --- error handling ----------------------------------------------------------


def test_empty_discovery_fails(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(DatasetEvidenceError) as error:
        build_manifest(roots=[empty], base=tmp_path, output="m.json")
    assert error.value.category == "empty_input"


def test_missing_input_path_fails(tmp_path):
    with pytest.raises(DatasetEvidenceError) as error:
        build_manifest(roots=[tmp_path / "absent"], base=tmp_path, output="m.json")
    assert error.value.category == "missing_input"


def test_malformed_telemetry_fails_with_loader_semantics(tmp_path):
    source = tmp_path / "telemetry"
    write_rows(source / "good.jsonl", [observation("2026-10-01T10:00:00+00:00")])
    (source / "bad.jsonl").write_text(
        json.dumps({"timestamp": "2026-10-01T10:00:00+00:00"}) + "\n", encoding="utf-8"
    )
    with pytest.raises(DatasetEvidenceError) as error:
        build_manifest(roots=[source], base=tmp_path, output="m.json")
    assert error.value.category == "malformed_telemetry"


def test_naive_timestamps_are_rejected(tmp_path):
    source = tmp_path / "telemetry"
    row = observation("2026-10-01T10:00:00+00:00").model_dump(mode="json")
    row["timestamp"] = "2026-10-01T10:00:00"  # naive: no timezone
    path = source / "naive.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(row) + "\n", encoding="utf-8")
    with pytest.raises(DatasetEvidenceError) as error:
        inspect_source_file(path, tmp_path)
    assert error.value.category == "invalid_timestamp"


def test_malformed_manifest_fails_to_load(tmp_path):
    manifest_path = tmp_path / "m.json"
    manifest_path.write_text('{"manifest_format_version": 1}\n', encoding="utf-8")
    with pytest.raises(DatasetEvidenceError) as error:
        load_manifest(manifest_path)
    assert error.value.category == "malformed_manifest"
    missing = tmp_path / "absent.json"
    with pytest.raises(DatasetEvidenceError) as error:
        load_manifest(missing)
    assert error.value.category == "manifest_unreadable"


def test_unsupported_manifest_version_fails(tmp_path):
    source = build_dataset(tmp_path)
    manifest = build_manifest_for(source, tmp_path / "m.json")
    manifest["manifest_format_version"] = 99
    write_raw_manifest(tmp_path / "m2.json", manifest)
    with pytest.raises(DatasetEvidenceError) as error:
        load_manifest(tmp_path / "m2.json")
    assert error.value.category == "unsupported_manifest_version"


# --- provenance --------------------------------------------------------------


def test_provenance_never_synthesises_a_future_commit(tmp_path):
    source = build_dataset(tmp_path)
    manifest = build_manifest_for(source, tmp_path / "m.json")
    provenance = manifest["code_provenance"]
    assert provenance["training_execution_commit"] == TEST_COMMIT
    assert provenance["artifact_source_commit"] is None
    assert provenance["working_tree_dirty"] in (True, False, None)
    unknown = build_manifest(
        roots=[source],
        base=tmp_path,
        output="m.json",
        created_utc=PINNED_CREATED,
        execution_commit=None,
    )
    # build_manifest falls back to reading HEAD, which must never be invented.
    assert unknown["code_provenance"]["artifact_source_commit"] is None
    assert unknown["code_provenance"]["training_execution_commit"] is None or re.fullmatch(
        r"[0-9a-f]{40}", unknown["code_provenance"]["training_execution_commit"]
    )


def test_schema_file_matches_the_implemented_format():
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert schema["properties"]["manifest_format_version"]["const"] == (
        DATASET_MANIFEST_FORMAT_VERSION
    )
    assert schema["required"] == [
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
    ]
    assert schema["properties"]["source_files"]["items"]["required"] == [
        "source",
        "sha256",
        "size_bytes",
        "row_count",
        "phase_counts",
        "earliest_timestamp_utc",
        "latest_timestamp_utc",
        "source_runs",
    ]


# --- CLI behaviour -----------------------------------------------------------


def test_build_cli_writes_manifest_and_reports_identity(tmp_path, capsys):
    source = build_dataset(tmp_path)
    output = tmp_path / "manifests" / "m.json"
    code = build_main(
        [
            "--input",
            str(source),
            "--output",
            str(output),
            "--base-dir",
            str(tmp_path),
            "--created-utc",
            PINNED_CREATED,
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["written"] is True
    assert payload["file_count"] == 5
    assert output.exists()


def test_build_cli_empty_input_exits_with_data_error(tmp_path, capsys):
    empty = tmp_path / "empty"
    empty.mkdir()
    code = build_main(
        ["--input", str(empty), "--output", str(tmp_path / "m.json"), "--base-dir", str(tmp_path)]
    )
    assert code == 2
    assert json.loads(capsys.readouterr().err)["category"] == "empty_input"


def test_build_cli_malformed_input_exits_with_data_error(tmp_path, capsys):
    write_rows(tmp_path / "bad.jsonl", [observation("2026-10-01T10:00:00+00:00")])
    (tmp_path / "bad.jsonl").write_text("not json\n", encoding="utf-8")
    code = build_main(
        [
            "--input",
            str(tmp_path / "bad.jsonl"),
            "--output",
            str(tmp_path / "m.json"),
            "--base-dir",
            str(tmp_path),
        ]
    )
    assert code == 2
    assert json.loads(capsys.readouterr().err)["category"] == "malformed_telemetry"


def test_verify_cli_exit_codes(tmp_path, capsys):
    source = build_dataset(tmp_path)
    manifest = build_manifest_for(source, tmp_path / "m.json")
    args = [
        "--manifest",
        str(tmp_path / "m.json"),
        "--base-dir",
        str(tmp_path),
    ]
    assert verify_main(args) == 0
    assert json.loads(capsys.readouterr().out)["verified"] is True

    (source / "normal-a.jsonl").unlink()
    assert verify_main(args) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["verified"] is False
    assert payload["manifest_sha256"] == hashlib.sha256(
        (tmp_path / "m.json").read_bytes()
    ).hexdigest()
    assert manifest["corpus_sha256"] == payload["corpus_sha256"]

    (tmp_path / "m.json").write_text("{not json", encoding="utf-8")
    assert verify_main(args) == 2
    assert json.loads(capsys.readouterr().err)["category"] == "malformed_manifest"


def test_verify_cli_accepts_input_override(tmp_path, capsys):
    source = build_dataset(tmp_path)
    build_manifest_for(source, tmp_path / "m.json")
    args = [
        "--manifest",
        str(tmp_path / "m.json"),
        "--base-dir",
        str(tmp_path),
        "--input",
        str(source),
    ]
    assert verify_main(args) == 0
    capsys.readouterr()


def test_cli_subprocess_round_trip(tmp_path):
    source = build_dataset(tmp_path)
    manifest_path = tmp_path / "m.json"
    build_cmd = [
        sys.executable,
        str(PROJECT_ROOT / "scripts" / "build_dataset_manifest.py"),
        "--input",
        str(source),
        "--output",
        str(manifest_path),
        "--base-dir",
        str(tmp_path),
        "--created-utc",
        PINNED_CREATED,
    ]
    built = subprocess.run(build_cmd, capture_output=True, text=True)
    assert built.returncode == 0, built.stderr
    first = manifest_path.read_bytes()
    # Rebuilding with the same pinned timestamp must be byte-identical.
    assert subprocess.run(build_cmd, capture_output=True, text=True).returncode == 0
    assert manifest_path.read_bytes() == first

    verify_cmd = [
        sys.executable,
        str(PROJECT_ROOT / "scripts" / "verify_dataset_manifest.py"),
        "--manifest",
        str(manifest_path),
        "--base-dir",
        str(tmp_path),
    ]
    verified = subprocess.run(verify_cmd, capture_output=True, text=True)
    assert verified.returncode == 0, verified.stdout + verified.stderr

    (source / "normal-a.jsonl").write_bytes(
        (source / "normal-a.jsonl").read_bytes() + b"\n"
    )
    failed = subprocess.run(verify_cmd, capture_output=True, text=True)
    assert failed.returncode == 1
    assert "changed_file" in failed.stdout


# --- training integration ----------------------------------------------------


def test_training_accepts_a_verified_manifest(tmp_path, capsys):
    from scripts.train_runtime_detector import main as train_main

    source = build_dataset(tmp_path)
    manifest_path = tmp_path / "m.json"
    build_manifest_for(source, manifest_path)
    evidence = tmp_path / "evidence"
    code = train_main(
        [
            "--input",
            str(source),
            "--output-dir",
            str(tmp_path / "artifact"),
            "--evidence-dir",
            str(evidence),
            "--epochs",
            "3",
            "--batch-size",
            "4",
            "--learning-rate",
            "0.02",
            "--seed",
            "7",
            "--dataset-manifest",
            str(manifest_path),
            "--dataset-base-dir",
            str(tmp_path),
        ]
    )
    capsys.readouterr()
    assert code == 0
    report = json.loads(
        (evidence / "runtime-detector-evaluation.json").read_text(encoding="utf-8")
    )
    dataset = report["dataset"]
    assert dataset["dataset_manifest_version"] == DATASET_MANIFEST_FORMAT_VERSION
    assert dataset["input_file_count"] == 5
    assert dataset["corpus_sha256_kind"] == "portable_dataset_manifest_v1"
    assert dataset["verification"]["verified"] is True
    assert len(dataset["input_files"]) == 5
    assert dataset["dataset_manifest_sha256"] == hashlib.sha256(
        manifest_path.read_bytes()
    ).hexdigest()
    assert dataset["corpus_sha256"] != dataset["legacy_local_corpus_sha256"]
    assert report["code_provenance"]["artifact_source_commit"] is None
    markdown = (evidence / "runtime-detector-evaluation.md").read_text(encoding="utf-8")
    assert "## Dataset identity" in markdown
    assert dataset["dataset_manifest_sha256"] in markdown


def test_training_fails_closed_on_manifest_mismatch(tmp_path, capsys):
    from scripts.train_runtime_detector import main as train_main

    source = build_dataset(tmp_path)
    manifest_path = tmp_path / "m.json"
    build_manifest_for(source, manifest_path)
    # Tamper with the dataset after the manifest was written.
    write_rows(
        source / "normal-b.jsonl",
        [
            observation(f"2026-10-01T11:00:{index:02d}+00:00", latency=99.0 + index)
            for index in range(6)
        ],
    )
    output = tmp_path / "artifact"
    code = train_main(
        [
            "--input",
            str(source),
            "--output-dir",
            str(output),
            "--evidence-dir",
            str(tmp_path / "evidence"),
            "--epochs",
            "3",
            "--dataset-manifest",
            str(manifest_path),
            "--dataset-base-dir",
            str(tmp_path),
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "verification failed" in captured.err
    assert not (output / "weights.pt").exists()
    assert not (tmp_path / "evidence" / "runtime-detector-evaluation.json").exists()


def test_training_fails_closed_when_manifest_inputs_differ(tmp_path, capsys):
    from scripts.train_runtime_detector import main as train_main

    source = build_dataset(tmp_path)
    manifest_path = tmp_path / "m.json"
    build_manifest_for(source, manifest_path)
    other = tmp_path / "other"
    write_rows(
        other / "normal-z.jsonl",
        [observation("2026-10-01T20:00:00+00:00", latency=20.0)],
    )
    code = train_main(
        [
            "--input",
            str(other),
            "--output-dir",
            str(tmp_path / "artifact"),
            "--evidence-dir",
            str(tmp_path / "evidence"),
            "--epochs",
            "3",
            "--dataset-manifest",
            str(manifest_path),
            "--dataset-base-dir",
            str(tmp_path),
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "verification failed" in captured.err


def test_training_without_manifest_is_unchanged(tmp_path, capsys):
    from scripts.train_runtime_detector import main as train_main

    source = build_dataset(tmp_path)
    evidence = tmp_path / "evidence"
    code = train_main(
        [
            "--input",
            str(source),
            "--output-dir",
            str(tmp_path / "artifact"),
            "--evidence-dir",
            str(evidence),
            "--epochs",
            "3",
            "--batch-size",
            "4",
            "--learning-rate",
            "0.02",
            "--seed",
            "7",
        ]
    )
    capsys.readouterr()
    assert code == 0
    report = json.loads(
        (evidence / "runtime-detector-evaluation.json").read_text(encoding="utf-8")
    )
    dataset = report["dataset"]
    assert dataset["dataset_manifest_version"] is None
    assert dataset["dataset_manifest_sha256"] is None
    assert dataset["corpus_sha256_kind"] == "legacy_absolute_path_v1"
    assert dataset["corpus_sha256"] == report["corpus_inventory"]["corpus_sha256"]
    assert dataset["input_file_count"] == 5
    assert dataset["verification"] is None


# --- runtime and artifact safety --------------------------------------------


def test_manifest_work_never_readies_the_detector(tmp_path):
    source = build_dataset(tmp_path)
    build_manifest_for(source, tmp_path / "m.json")
    verify_manifest(load_manifest(tmp_path / "m.json"), base=tmp_path)
    detector = AnomalyDetector()
    assert detector.is_ready is False
    assert detector.artifact_manifest is None
    assert detector.status() == {"ready": False, "artifact": None}


def test_phase_0_22_adds_no_autoloading_or_promotion(tmp_path):
    for name in (
        "dataset_evidence.py",
        "build_dataset_manifest.py",
        "verify_dataset_manifest.py",
        "code_provenance.py",
    ):
        source = (PROJECT_ROOT / "scripts" / name).read_text(encoding="utf-8")
        assert "os.environ" not in source
        assert "getenv" not in source
        # No promotion or approval path exists in the Phase 0.22 tooling.
        assert "promotion_status" not in source
        assert "approved" not in source
    model_source = (PROJECT_ROOT / "services" / "anomaly_service" / "model.py").read_text(
        encoding="utf-8"
    )
    assert "os.environ" not in model_source
    assert "dataset_manifest" not in model_source


def test_artifact_validation_behaviour_is_unchanged(tmp_path):
    """Phase 0.20 promotion semantics must not be altered by Phase 0.22."""
    from services.anomaly_service.artifact import ArtifactPromotionError, load_detector_artifact

    manifest_path = tmp_path / "artifact" / "manifest.json"
    manifest_path.parent.mkdir(parents=True)
    manifest_path.write_text(
        json.dumps(
            {
                "format_version": 1,
                "artifact_id": "ares-test",
                "model_type": "metric_autoencoder",
                "architecture": [2, 8, 2, 8, 2],
                "feature_order": list(FEATURE_ORDER),
                "normalization": {
                    "format_version": 1,
                    "feature_order": list(FEATURE_ORDER),
                    "avg_latency_ms": {"mean": 1.0, "population_sd": 0.5},
                    "error_rate_pct": {"divisor": 100.0},
                },
                "threshold_rule": {
                    "kind": "dynamic_baseline",
                    "statistic": "mean_plus_multiplier_times_population_stdev",
                    "warmup_samples": 50,
                    "fallback_threshold": 0.5,
                    "multiplier": 3.0,
                    "baseline_update": "sub_threshold_only",
                    "max_observations": 1000,
                },
                "promotion_status": "draft",
                "training_provenance": {
                    "source": "test",
                    "created_utc": PINNED_CREATED,
                },
                "weights_sha256": "0" * 64,
                "weights_file": "weights.pt",
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ArtifactPromotionError) as error:
        load_detector_artifact(manifest_path=manifest_path)
    assert error.value.category == "unapproved_artifact"


def test_manifest_round_trip_is_stable_for_dataclass_inventory(tmp_path):
    """The dataclass payload and the manifest entry must agree exactly."""
    source = build_dataset(tmp_path)
    manifest = build_manifest_for(source, tmp_path / "m.json")
    for path, entry in zip(
        discover_inputs([source], tmp_path), manifest["source_files"]
    ):
        inventory = inspect_source_file(path, tmp_path)
        assert inventory.to_dict() == entry
        assert dataclasses.asdict(inventory)["source"] == entry["source"]


# =============================================================================
# Phase 0.22 corrective hardening — strict validation, portable candidate
# resolution, discovery safety, auditability, and provenance honesty.
# =============================================================================


def fresh_manifest(tmp_path: Path) -> dict:
    """A freshly built, structurally valid manifest (accepted baseline)."""
    source = build_dataset(tmp_path)
    manifest = build_manifest_for(source, tmp_path / "m.json")
    return json.loads(json.dumps(manifest))


def rejection(manifest: dict, tmp_path: Path) -> DatasetEvidenceError:
    """Write ``manifest`` and assert the loader rejects it; return the error."""
    path = tmp_path / "tampered.json"
    write_raw_manifest(path, manifest)
    with pytest.raises(DatasetEvidenceError) as error:
        load_manifest(path)
    return error.value


def test_freshly_built_manifest_is_accepted_by_the_loader(tmp_path):
    manifest = fresh_manifest(tmp_path)
    loaded = load_manifest(tmp_path / "m.json")
    assert loaded == manifest


@pytest.mark.parametrize(
    "removed", ["created_utc", "source_files", "aggregate", "code_provenance", "corpus_sha256"]
)
def test_missing_required_top_level_field_is_rejected(tmp_path, removed):
    manifest = fresh_manifest(tmp_path)
    del manifest[removed]
    error = rejection(manifest, tmp_path)
    assert error.category == "malformed_manifest"
    assert removed in str(error)


@pytest.mark.parametrize(
    "field,value",
    [
        ("manifest_format_version", "1"),
        ("dataset_id", 7),
        ("created_utc", 1234567890),
        ("feature_order", "avg_latency_ms"),
        ("input_roots", "telemetry"),
        ("source_files", {"source": "telemetry/normal-a.jsonl"}),
        ("corpus_sha256", 5),
        ("canonicalization", None),
        ("generation_command", 42),
        ("aggregate", []),
        ("code_provenance", "0" * 40),
    ],
)
def test_wrong_top_level_types_are_rejected(tmp_path, field, value):
    manifest = fresh_manifest(tmp_path)
    manifest[field] = value
    error = rejection(manifest, tmp_path)
    assert error.category == "malformed_manifest"
    assert field in str(error)


@pytest.mark.parametrize(
    "field,value",
    [
        ("row_count", "6"),
        ("row_count", True),
        ("size_bytes", "123"),
        ("size_bytes", -1),
        ("sha256", "a" * 63),
        ("sha256", "A" * 64),
        ("sha256", "z" * 64),
        ("sha256", 1),
        ("phase_counts", {}),
        ("phase_counts", []),
        ("earliest_timestamp_utc", 1),
        ("earliest_timestamp_utc", "2026-10-01T10:00:00"),
        ("source", "/etc/passwd"),
        ("source", "../outside.jsonl"),
        ("source", "C:\\\\data\\\\normal.jsonl"),
        ("source", "telemetry\\\\normal-a.jsonl"),
        ("source_runs", []),
        ("source_runs", "telemetry/normal-a.jsonl"),
        ("source_runs", ["../run.jsonl"]),
        ("row_kind", "telemetry_extra"),
    ],
)
def test_invalid_source_entry_values_are_rejected(tmp_path, field, value):
    manifest = fresh_manifest(tmp_path)
    manifest["source_files"][0][field] = value
    error = rejection(manifest, tmp_path)
    assert error.category == "malformed_manifest"
    assert field in str(error)


def test_structurally_broken_inventory_entries_are_rejected(tmp_path):
    manifest = fresh_manifest(tmp_path)
    manifest["source_files"] = "telemetry"
    assert "source_files" in str(rejection(manifest, tmp_path))

    manifest = fresh_manifest(tmp_path)
    manifest["source_files"] = []
    assert "source_files" in str(rejection(manifest, tmp_path))

    manifest = fresh_manifest(tmp_path)
    entry = manifest["source_files"][0]
    del entry["source_runs"]
    assert "source_runs" in str(rejection(manifest, tmp_path))

    manifest = fresh_manifest(tmp_path)
    del manifest["source_files"][0]["phase_counts"]["unlabelled"]
    assert "phase_counts" in str(rejection(manifest, tmp_path))

    manifest = fresh_manifest(tmp_path)
    manifest["source_files"][0]["phase_counts"]["normal"] += 1
    assert "phase_counts" in str(rejection(manifest, tmp_path))


def test_unordered_or_duplicated_inventory_is_rejected(tmp_path):
    manifest = fresh_manifest(tmp_path)
    manifest["source_files"] = list(reversed(manifest["source_files"]))
    assert "source_files" in str(rejection(manifest, tmp_path))

    # Keep the list ordered so the duplicate check (not the ordering check) fires.
    manifest = fresh_manifest(tmp_path)
    manifest["source_files"].insert(
        1, json.loads(json.dumps(manifest["source_files"][0]))
    )
    assert "duplicate" in str(rejection(manifest, tmp_path))


@pytest.mark.parametrize(
    "dataset_id", ["ares-dataset-0123456789abcdef", "ares-dataset-0123456789ABCDEF", "other-1"]
)
def test_invalid_dataset_identity_is_rejected(tmp_path, dataset_id):
    manifest = fresh_manifest(tmp_path)
    manifest["dataset_id"] = dataset_id
    error = rejection(manifest, tmp_path)
    assert "dataset_id" in str(error)


def test_dataset_id_not_derived_from_the_corpus_hash_is_rejected(tmp_path):
    manifest = fresh_manifest(tmp_path)
    manifest["dataset_id"] = "ares-dataset-" + "0" * 16
    error = rejection(manifest, tmp_path)
    assert "dataset_id" in str(error) and "corpus_sha256" in str(error)


@pytest.mark.parametrize(
    "field,value",
    [
        ("file_count", 99),
        ("total_rows", 7),
        ("normal_rows", 0),
        ("degraded_rows", 0),
        ("recovery_rows", 0),
        ("unlabelled_rows", 3),
        ("earliest_timestamp_utc", "2020-01-01T00:00:00+00:00"),
        ("latest_timestamp_utc", "2030-01-01T00:00:00+00:00"),
    ],
)
def test_aggregate_disagreement_is_rejected(tmp_path, field, value):
    manifest = fresh_manifest(tmp_path)
    manifest["aggregate"][field] = value
    error = rejection(manifest, tmp_path)
    assert error.category == "malformed_manifest"
    assert field in str(error)


@pytest.mark.parametrize("where", ["top_level", "source_entry", "provenance", "discovery"])
def test_unknown_keys_are_rejected(tmp_path, where):
    manifest = fresh_manifest(tmp_path)
    if where == "top_level":
        manifest["extra"] = 1
    elif where == "source_entry":
        manifest["source_files"][0]["extra"] = 1
    elif where == "provenance":
        manifest["code_provenance"]["extra"] = 1
    else:
        manifest["discovery"]["extra"] = 1
    error = rejection(manifest, tmp_path)
    assert "unknown key" in str(error)


def test_unsupported_version_and_hash_algorithm_are_rejected(tmp_path):
    manifest = fresh_manifest(tmp_path)
    manifest["manifest_format_version"] = 2
    error = rejection(manifest, tmp_path)
    assert error.category == "unsupported_manifest_version"

    manifest = fresh_manifest(tmp_path)
    manifest["hash_algorithm"] = "md5"
    assert "hash_algorithm" in str(rejection(manifest, tmp_path))


def test_invalid_created_utc_text_is_rejected(tmp_path):
    manifest = fresh_manifest(tmp_path)
    manifest["created_utc"] = "2026-10-03T00:00:00"  # naive
    assert "created_utc" in str(rejection(manifest, tmp_path))

    manifest = fresh_manifest(tmp_path)
    manifest["created_utc"] = "yesterday"
    assert "created_utc" in str(rejection(manifest, tmp_path))


def test_absolute_generation_command_is_rejected(tmp_path):
    manifest = fresh_manifest(tmp_path)
    manifest["generation_command"] = "python scripts/build_dataset_manifest.py --input /tmp/x"
    assert "generation_command" in str(rejection(manifest, tmp_path))


def test_malformed_provenance_is_rejected_without_coercion(tmp_path):
    manifest = fresh_manifest(tmp_path)
    manifest["code_provenance"]["working_tree_dirty"] = "yes"
    assert "working_tree_dirty" in str(rejection(manifest, tmp_path))

    manifest = fresh_manifest(tmp_path)
    manifest["code_provenance"]["training_execution_commit"] = "not-a-commit"
    assert "training_execution_commit" in str(rejection(manifest, tmp_path))

    manifest = fresh_manifest(tmp_path)
    manifest["code_provenance"]["artifact_source_commit"] = "later"
    assert "artifact_source_commit" in str(rejection(manifest, tmp_path))


def test_loader_never_coerces_string_numbers(tmp_path):
    """A string that looks numeric must not be silently accepted as an integer."""
    manifest = fresh_manifest(tmp_path)
    manifest["aggregate"]["total_rows"] = str(manifest["aggregate"]["total_rows"])
    assert "total_rows" in str(rejection(manifest, tmp_path))
    manifest = fresh_manifest(tmp_path)
    manifest["source_files"][0]["size_bytes"] = str(manifest["source_files"][0]["size_bytes"])
    assert "size_bytes" in str(rejection(manifest, tmp_path))


def test_schema_and_loader_contracts_agree(tmp_path):
    """Guard against a second, contradictory contract (schema vs loader)."""
    from scripts import dataset_evidence as module

    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert set(schema["required"]) == set(module.REQUIRED_MANIFEST_KEYS)
    assert set(schema["properties"]) == set(module.TOP_LEVEL_KEYS)
    assert (
        set(schema["properties"]["code_provenance"]["required"])
        == set(module.PROVENANCE_REQUIRED_KEYS)
    )
    assert set(schema["properties"]["code_provenance"]["properties"]) == set(
        module.PROVENANCE_KEYS
    )
    assert set(schema["properties"]["source_files"]["items"]["properties"]) == set(
        module.SOURCE_FILE_KEYS
    )
    assert set(schema["properties"]["aggregate"]["required"]) == set(
        module.AGGREGATE_REQUIRED_KEYS
    )
    assert set(schema["properties"]["aggregate"]["required"]) == set(
        module.AGGREGATE_KEYS
    )
    assert set(schema["properties"]["discovery"]["properties"]) == set(
        module.DISCOVERY_KEYS
    )
    phase_required = schema["properties"]["source_files"]["items"]["properties"][
        "phase_counts"
    ]["required"]
    assert set(phase_required) == set(module.PHASE_KEYS)
    assert schema["properties"]["manifest_format_version"]["const"] == (
        module.DATASET_MANIFEST_FORMAT_VERSION
    )
    assert schema["properties"]["hash_algorithm"]["enum"] == ["sha256"]


# --- portable candidate path resolution --------------------------------------


def build_candidate_dataset(
    root: Path, *, relative_labels: bool = True
) -> tuple[Path, Path]:
    """Telemetry with normal windows plus a prepared candidate file.

    The candidate file is written with the real Phase 0.21 writer
    (``prepare_training_data.write_candidate``) so the fixture matches the
    production record shape: ``{"features", "line_number", "source",
    "timestamp"}``. ``relative_labels`` mirrors what
    ``prepare_training_data.expand_inputs`` records: repo/base-relative labels
    for inputs inside the project (relocatable, the default here) and absolute
    labels for inputs outside it.
    """
    from scripts.prepare_training_data import PreparedRow, write_candidate

    telemetry = root / "telemetry"
    rows = [
        observation(f"2026-10-01T10:00:{index:02d}+00:00", latency=10.0 + index)
        for index in range(6)
    ]
    write_rows(telemetry / "normal-a.jsonl", rows)
    write_rows(
        telemetry / "normal-b.jsonl",
        [
            observation(f"2026-10-01T11:00:{index:02d}+00:00", latency=20.0 + index)
            for index in range(6)
        ],
    )
    source_label = (
        "telemetry/normal-a.jsonl"
        if relative_labels
        else (telemetry / "normal-a.jsonl").as_posix()
    )
    prepared = [
        PreparedRow(
            timestamp=row.timestamp,
            source=source_label,
            line_number=position,
            features=(row.avg_latency_ms, row.error_rate_pct),
            observation_json="{}",
        )
        for position, row in enumerate(rows, 1)
    ]
    candidates = root / "candidates" / "normal-candidate.jsonl"
    write_candidate(candidates, prepared)
    return telemetry, candidates


def candidate_manifest(tmp_path: Path, roots: list[Path]) -> dict:
    manifest = build_manifest(
        roots=roots,
        base=tmp_path,
        output=tmp_path / "m.json",
        created_utc=PINNED_CREATED,
        execution_commit=TEST_COMMIT,
    )
    write_manifest(tmp_path / "m.json", manifest)
    return manifest


def test_candidate_inventory_uses_recorded_normal_source_rows(tmp_path):
    telemetry, candidates = build_candidate_dataset(tmp_path)
    manifest = candidate_manifest(tmp_path, [telemetry, candidates])
    entries = {entry["source"]: entry for entry in manifest["source_files"]}
    candidate = entries["candidates/normal-candidate.jsonl"]
    assert candidate["row_kind"] == "candidate"
    assert candidate["row_count"] == 6
    assert candidate["phase_counts"] == {
        "normal": 6,
        "degraded": 0,
        "recovery": 0,
        "unlabelled": 0,
    }
    assert candidate["source_runs"] == ["telemetry/normal-a.jsonl"]
    assert candidate["earliest_timestamp_utc"] == "2026-10-01T10:00:00+00:00"
    assert entries["telemetry/normal-a.jsonl"]["row_kind"] == "telemetry"


def test_candidate_inventory_agrees_with_the_phase_0_21_loader(tmp_path):
    """Parity with ``run_anomaly_experiment.load_candidates`` (0.21 semantics)."""
    from scripts.run_anomaly_experiment import load_candidates

    # Absolute labels are what the 0.21 pipeline records for data outside the
    # project root, so the 0.21 loader can be exercised directly here.
    telemetry, candidates = build_candidate_dataset(tmp_path, relative_labels=False)
    expected = load_candidates(candidates)  # must not raise: valid 0.21 input
    inventory = inspect_source_file(candidates, tmp_path)
    assert inventory.row_count == len(expected)
    # Phase 0.22 records the portable identity; 0.21 keeps the label it loaded.
    expected_runs = sorted({portable_path(Path(row.source), tmp_path) for row in expected})
    assert inventory.source_runs == expected_runs == ["telemetry/normal-a.jsonl"]
    assert inventory.phase_counts["normal"] == len(expected)


def test_candidate_manifest_verifies_from_the_repository_root(tmp_path):
    telemetry, candidates = build_candidate_dataset(tmp_path)
    candidate_manifest(tmp_path, [telemetry, candidates])
    outcome = verify_manifest(load_manifest(tmp_path / "m.json"), base=tmp_path)
    assert outcome["verified"] is True, outcome["mismatches"]
    assert outcome["checked_file_count"] == 3


def test_candidate_manifest_verifies_from_an_unrelated_working_directory(tmp_path, monkeypatch):
    telemetry, candidates = build_candidate_dataset(tmp_path)
    candidate_manifest(tmp_path, [telemetry, candidates])
    unrelated = tmp_path.parent / "unrelated-cwd"
    unrelated.mkdir(exist_ok=True)
    monkeypatch.chdir(unrelated)
    assert Path.cwd() != tmp_path
    outcome = verify_manifest(
        load_manifest(tmp_path / "m.json"), base=tmp_path, roots=[telemetry, candidates]
    )
    assert outcome["verified"] is True, outcome["mismatches"]

    monkeypatch.chdir(PROJECT_ROOT)
    outcome = verify_manifest(load_manifest(tmp_path / "m.json"), base=tmp_path)
    assert outcome["verified"] is True, outcome["mismatches"]


def test_verification_never_depends_on_the_current_working_directory(tmp_path, monkeypatch):
    """Candidate sources resolve against the manifest base, not the CWD."""
    outside = tmp_path / "elsewhere"
    (outside / "telemetry").mkdir(parents=True)
    write_rows(
        outside / "telemetry" / "normal-a.jsonl",
        [observation(f"2026-10-01T10:00:{index:02d}+00:00", latency=90.0 + index) for index in range(6)],
    )
    dataset = tmp_path / "dataset"
    telemetry, candidates = build_candidate_dataset(dataset)
    candidate_manifest(dataset, [telemetry, candidates])
    # Same relative layout exists under an unrelated CWD with different bytes.
    monkeypatch.chdir(outside)
    outcome = verify_manifest(load_manifest(dataset / "m.json"), base=dataset)
    assert outcome["verified"] is True, outcome["mismatches"]
    assert outcome["mismatches"] == []


def test_candidate_manifest_verifies_after_relocating_the_tree(tmp_path):
    original = tmp_path / "original"
    telemetry, candidates = build_candidate_dataset(original)
    manifest = candidate_manifest(original, [telemetry, candidates])

    relocated = tmp_path / "relocated"
    shutil.copytree(original, relocated)
    manifest_path = relocated / "m.json"
    outcome = verify_manifest(load_manifest(manifest_path), base=relocated)
    assert outcome["verified"] is True, outcome["mismatches"]
    # Identical bytes in a new location must still yield the same identity.
    assert load_manifest(manifest_path)["corpus_sha256"] == manifest["corpus_sha256"]
    assert load_manifest(manifest_path)["dataset_id"] == manifest["dataset_id"]


def test_relocated_tree_with_a_changed_candidate_file_fails(tmp_path):
    original = tmp_path / "original"
    telemetry, candidates = build_candidate_dataset(original)
    candidate_manifest(original, [telemetry, candidates])
    relocated = tmp_path / "relocated"
    shutil.copytree(original, relocated)
    target = relocated / "candidates" / "normal-candidate.jsonl"
    text = target.read_text(encoding="utf-8")
    target.write_text(text.replace("10.0", "10.5", 1), encoding="utf-8")
    outcome = verify_manifest(load_manifest(relocated / "m.json"), base=relocated)
    assert outcome["verified"] is False
    assert "changed_file" in outcome["categories"]


def test_candidate_source_escaping_the_base_directory_is_rejected(tmp_path):
    telemetry, candidates = build_candidate_dataset(tmp_path)
    outside = tmp_path.parent / "outside-normal.jsonl"
    write_rows(outside, [observation("2026-10-01T10:00:00+00:00")])
    lines = candidates.read_text(encoding="utf-8").splitlines()
    first = json.loads(lines[0])
    first["source"] = "../outside-normal.jsonl"
    candidates.write_text(
        "\n".join([json.dumps(first), *lines[1:]]) + "\n", encoding="utf-8"
    )
    with pytest.raises(DatasetEvidenceError) as error:
        inspect_source_file(candidates, tmp_path)
    assert error.value.category == "malformed_telemetry"
    assert "portable" in str(error.value) or "escape" in str(error.value)


def test_absolute_candidate_source_inside_base_is_relativized(tmp_path):
    telemetry, candidates = build_candidate_dataset(tmp_path)
    lines = candidates.read_text(encoding="utf-8").splitlines()
    first = json.loads(lines[0])
    first["source"] = (tmp_path / "telemetry" / "normal-a.jsonl").as_posix()
    candidates.write_text(
        "\n".join([json.dumps(first), *lines[1:]]) + "\n", encoding="utf-8"
    )
    inventory = inspect_source_file(candidates, tmp_path)
    assert inventory.source_runs == ["telemetry/normal-a.jsonl"]
    assert inventory.row_count == 6


def test_absolute_candidate_source_outside_base_is_rejected(tmp_path):
    telemetry, candidates = build_candidate_dataset(tmp_path)
    lines = candidates.read_text(encoding="utf-8").splitlines()
    first = json.loads(lines[0])
    first["source"] = (PROJECT_ROOT / "scripts" / "payment_telemetry.py").as_posix()
    candidates.write_text(
        "\n".join([json.dumps(first), *lines[1:]]) + "\n", encoding="utf-8"
    )
    with pytest.raises(DatasetEvidenceError) as error:
        inspect_source_file(candidates, tmp_path)
    assert error.value.category == "malformed_telemetry"


def test_manifest_with_an_absolute_candidate_source_is_rejected_by_the_loader(tmp_path):
    telemetry, candidates = build_candidate_dataset(tmp_path)
    manifest = candidate_manifest(tmp_path, [telemetry, candidates])
    for entry in manifest["source_files"]:
        if entry["row_kind"] == "candidate":
            entry["source_runs"] = ["/abs/telemetry/normal-a.jsonl"]
    assert "source_runs" in str(rejection(manifest, tmp_path))


def test_candidate_row_provenance_mismatch_is_rejected(tmp_path):
    telemetry, candidates = build_candidate_dataset(tmp_path)
    lines = candidates.read_text(encoding="utf-8").splitlines()
    first = json.loads(lines[0])
    first["features"] = [999.0, first["features"][1]]
    candidates.write_text(
        "\n".join([json.dumps(first), *lines[1:]]) + "\n", encoding="utf-8"
    )
    with pytest.raises(DatasetEvidenceError) as error:
        inspect_source_file(candidates, tmp_path)
    assert "features" in str(error.value)

    telemetry, candidates = build_candidate_dataset(tmp_path / "second")
    lines = candidates.read_text(encoding="utf-8").splitlines()
    first = json.loads(lines[0])
    first["line_number"] = 999
    candidates.write_text(
        "\n".join([json.dumps(first), *lines[1:]]) + "\n", encoding="utf-8"
    )
    with pytest.raises(DatasetEvidenceError) as error:
        inspect_source_file(candidates, tmp_path / "second")
    assert "normal source row" in str(error.value)


def test_candidate_verification_cli_from_another_working_directory(tmp_path):
    telemetry, candidates = build_candidate_dataset(tmp_path)
    candidate_manifest(tmp_path, [telemetry, candidates])
    command = [
        sys.executable,
        str(PROJECT_ROOT / "scripts" / "verify_dataset_manifest.py"),
        "--manifest",
        str(tmp_path / "m.json"),
        "--base-dir",
        str(tmp_path),
    ]
    here = subprocess.run(command, capture_output=True, text=True, cwd=PROJECT_ROOT)
    assert here.returncode == 0, here.stdout + here.stderr
    for cwd in (tmp_path, Path("/tmp")):
        result = subprocess.run(command, capture_output=True, text=True, cwd=cwd)
        assert result.returncode == 0, result.stdout + result.stderr
        assert json.loads(result.stdout)["verified"] is True


def test_relative_base_dir_resolves_against_the_working_directory(tmp_path, monkeypatch):
    """A relative --base-dir is made absolute before use, not mixed with CWD math."""
    dataset = tmp_path / "dataset"
    telemetry, candidates = build_candidate_dataset(dataset)
    candidate_manifest(dataset, [telemetry, candidates])
    monkeypatch.chdir(tmp_path)
    outcome = verify_manifest(load_manifest("dataset/m.json"), base="dataset")
    assert outcome["verified"] is True, outcome["mismatches"]


# --- discovery safety --------------------------------------------------------


def test_byte_size_change_changes_inventory_and_identity(tmp_path):
    source = build_dataset(tmp_path)
    before = build_manifest_for(source, tmp_path / "m.json")
    target = source / "normal-a.jsonl"
    original = target.read_bytes()
    target.write_bytes(original + b"\n")  # size change, still valid telemetry
    after = build_manifest_for(source, tmp_path / "m.json")
    first = {entry["source"]: entry for entry in before["source_files"]}
    second = {entry["source"]: entry for entry in after["source_files"]}
    changed = "telemetry/normal-a.jsonl"
    assert second[changed]["size_bytes"] == first[changed]["size_bytes"] + 1
    assert second[changed]["sha256"] != first[changed]["sha256"]
    assert before["corpus_sha256"] != after["corpus_sha256"]
    assert before["dataset_id"] != after["dataset_id"]


def test_file_addition_and_removal_change_the_corpus_hash(tmp_path):
    source = build_dataset(tmp_path)
    baseline = build_manifest_for(source, tmp_path / "m.json")

    added = source / "normal-d.jsonl"
    write_rows(added, [observation("2026-10-01T16:00:00+00:00", latency=17.0)])
    with_added = build_manifest_for(source, tmp_path / "m.json")
    assert with_added["corpus_sha256"] != baseline["corpus_sha256"]

    added.unlink()
    after_removal = build_manifest_for(source, tmp_path / "m.json")
    assert after_removal["corpus_sha256"] == baseline["corpus_sha256"]


def test_discovery_is_independent_of_filesystem_creation_order(tmp_path):
    """Two byte-identical trees built in different orders share one identity."""
    first = tmp_path / "first"
    second = tmp_path / "second"
    names = ["zulu.jsonl", "alpha.jsonl", "mike/nested.jsonl", "kilo.jsonl"]
    payload = json.dumps(
        observation("2026-10-01T10:00:00+00:00").model_dump(mode="json"),
        sort_keys=True,
    )
    for name in names:  # created in one order
        path = first / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(payload + "\n", encoding="utf-8")
    for name in reversed(names):  # created in the opposite order
        path = second / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(payload + "\n", encoding="utf-8")

    first_manifest = build_manifest(
        roots=[first], base=tmp_path, output="m.json", created_utc=PINNED_CREATED
    )
    second_manifest = build_manifest(
        roots=[second], base=tmp_path, output="m.json", created_utc=PINNED_CREATED
    )
    first_sources = [entry["source"] for entry in first_manifest["source_files"]]
    second_sources = [
        entry["source"].replace("second/", "first/", 1)
        for entry in second_manifest["source_files"]
    ]
    assert first_sources == second_sources == sorted(
        f"first/{name}" for name in names
    )
    # Canonical identity is a function of the inventory, not of the prefix.
    rekeyed = [
        {**entry, "source": entry["source"].replace("second/", "first/", 1)}
        for entry in second_manifest["source_files"]
    ]
    assert canonical_corpus_sha256(rekeyed) == first_manifest["corpus_sha256"]


def test_nested_jsonl_files_are_discovered_in_portable_order(tmp_path):
    source = tmp_path / "telemetry"
    payload = json.dumps(observation("2026-10-01T10:00:00+00:00").model_dump(mode="json"))
    for name in ("b/deep/one.jsonl", "a/two.jsonl", "top.jsonl"):
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(payload + "\n", encoding="utf-8")
    portable = [portable_path(path, tmp_path) for path in discover_inputs([source], tmp_path)]
    assert portable == [
        "telemetry/a/two.jsonl",
        "telemetry/b/deep/one.jsonl",
        "telemetry/top.jsonl",
    ]


def test_symlinked_alias_does_not_duplicate_a_source(tmp_path):
    source = build_dataset(tmp_path)
    alias = source / "alias.jsonl"
    alias.symlink_to(source / "normal-a.jsonl")
    manifest = build_manifest_for(source, tmp_path / "m.json")
    sources = [entry["source"] for entry in manifest["source_files"]]
    # A link to a file inside the tree resolves to that file's canonical
    # portable identity, so the corpus counts it once instead of twice under
    # two names: discovery is deduplicated by resolved portable path.
    assert len(sources) == len(set(sources))
    assert "telemetry/alias.jsonl" not in sources
    assert sources == sorted(sources)
    assert manifest["aggregate"]["file_count"] == 5
    single_root = build_manifest(
        roots=[source], base=tmp_path, output="m.json", created_utc=PINNED_CREATED
    )
    assert single_root["aggregate"]["file_count"] == 5


def test_symlink_escaping_the_base_directory_is_rejected(tmp_path):
    base = tmp_path / "dataset"
    source = base / "telemetry"
    write_rows(source / "normal.jsonl", [observation("2026-10-01T10:00:00+00:00")])
    outside = tmp_path / "outside.jsonl"
    write_rows(outside, [observation("2026-10-01T11:00:00+00:00")])
    (source / "escape.jsonl").symlink_to(outside)
    with pytest.raises(DatasetEvidenceError) as error:
        build_manifest(roots=[source], base=base, output="m.json")
    assert error.value.category == "non_portable_path"


def test_passing_the_same_file_twice_does_not_duplicate_it(tmp_path):
    source = build_dataset(tmp_path)
    target = source / "normal-a.jsonl"
    duplicate_roots = build_manifest(
        roots=[target, target, source],
        base=tmp_path,
        output="m.json",
        created_utc=PINNED_CREATED,
    )
    single_root = build_manifest(
        roots=[source], base=tmp_path, output="m.json", created_utc=PINNED_CREATED
    )
    assert duplicate_roots["corpus_sha256"] == single_root["corpus_sha256"]


# --- verification auditability ----------------------------------------------


def test_verification_report_records_every_step(tmp_path):
    source = build_dataset(tmp_path)
    build_manifest_for(source, tmp_path / "m.json")
    manifest = load_manifest(tmp_path / "m.json")
    report = verify_manifest(manifest, base=tmp_path, manifest_sha256="f" * 64)
    assert report["verified"] is True
    assert [step["step"] for step in report["steps"]] == [
        "manifest_integrity",
        "feature_contract",
        "discovery",
        "file_inventory",
        "corpus_identity",
    ]
    assert all(step["status"] == "ok" for step in report["steps"])
    assert report["mismatch_count"] == 0
    assert report["manifest_sha256"] == "f" * 64
    assert report["expected_file_count"] == report["checked_file_count"] == 5


def test_failed_verification_marks_the_failing_steps(tmp_path):
    source = build_dataset(tmp_path)
    build_manifest_for(source, tmp_path / "m.json")
    manifest = load_manifest(tmp_path / "m.json")
    (source / "normal-a.jsonl").unlink()
    write_rows(source / "extra.jsonl", [observation("2026-10-01T18:00:00+00:00")])
    report = verify_manifest(manifest, base=tmp_path)
    assert report["verified"] is False
    assert set(report["categories"]) >= {"missing_file", "added_file"}
    statuses = {step["step"]: step["status"] for step in report["steps"]}
    assert statuses["discovery"] == "failed"
    assert report["mismatch_count"] == len(report["mismatches"])


def test_manifest_identity_tamper_is_detected(tmp_path):
    source = build_dataset(tmp_path)
    build_manifest_for(source, tmp_path / "m.json")
    manifest = load_manifest(tmp_path / "m.json")
    manifest["dataset_id"] = "ares-dataset-" + "f" * 16
    report = verify_manifest(manifest, base=tmp_path)
    assert report["verified"] is False
    assert "manifest_identity_mismatch" in report["categories"]


def test_aggregate_tamper_is_detected(tmp_path):
    source = build_dataset(tmp_path)
    build_manifest_for(source, tmp_path / "m.json")
    manifest = load_manifest(tmp_path / "m.json")
    manifest["aggregate"]["total_rows"] += 1
    report = verify_manifest(manifest, base=tmp_path)
    assert report["verified"] is False
    assert "aggregate_mismatch" in report["categories"]


def test_verification_writes_nothing_at_all(tmp_path):
    source = build_dataset(tmp_path)
    build_manifest_for(source, tmp_path / "m.json")
    before = {
        path: (path.read_bytes(), path.stat().st_mtime_ns)
        for path in sorted(tmp_path.rglob("*"))
        if path.is_file()
    }
    manifest = load_manifest(tmp_path / "m.json")
    verify_manifest(manifest, base=tmp_path)
    manifest["aggregate"]["total_rows"] += 1
    verify_manifest(manifest, base=tmp_path)
    after = {
        path: (path.read_bytes(), path.stat().st_mtime_ns)
        for path in sorted(tmp_path.rglob("*"))
        if path.is_file()
    }
    assert set(before) == set(after)
    assert before == after


def test_added_file_in_a_nested_directory_is_detected(tmp_path):
    source = build_dataset(tmp_path)
    build_manifest_for(source, tmp_path / "m.json")
    manifest = load_manifest(tmp_path / "m.json")
    nested = source / "nested" / "deeper"
    nested.mkdir(parents=True)
    write_rows(nested / "sneaky.jsonl", [observation("2026-10-01T19:00:00+00:00")])
    report = verify_manifest(manifest, base=tmp_path)
    assert report["verified"] is False
    assert "added_file" in report["categories"]
    added = [item for item in report["mismatches"] if item["kind"] == "added_file"]
    assert added[0]["source"] == "telemetry/nested/deeper/sneaky.jsonl"


def test_changed_file_in_a_relocated_tree_is_detected(tmp_path):
    source = build_dataset(tmp_path / "original")
    build_manifest_for(source, tmp_path / "original" / "m.json")
    relocated = tmp_path / "relocated"
    shutil.copytree(tmp_path / "original", relocated)
    target = relocated / "telemetry" / "normal-b.jsonl"
    target.write_bytes(target.read_bytes().replace(b'"avg_latency_ms":11.2', b'"avg_latency_ms":11.8'))
    report = verify_manifest(load_manifest(relocated / "m.json"), base=relocated)
    assert report["verified"] is False
    assert "changed_file" in report["categories"]


# --- provenance honesty ------------------------------------------------------


def test_read_git_commit_matches_git_rev_parse_head():
    actual = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=PROJECT_ROOT, capture_output=True, text=True
    )
    if actual.returncode != 0:
        pytest.skip("Git is unavailable in this environment")
    assert read_git_commit() == actual.stdout.strip()
    assert re.fullmatch(r"[0-9a-f]{40}", read_git_commit())


def test_read_git_commit_returns_none_when_git_cannot_be_read(tmp_path):
    assert read_git_commit(tmp_path) is None  # no .git at all
    bogus = tmp_path / "bogus"
    (bogus / ".git").mkdir(parents=True)
    (bogus / ".git" / "HEAD").write_text("not a ref or a sha\n", encoding="utf-8")
    assert read_git_commit(bogus) is None  # malformed HEAD is never a commit


def test_read_git_commit_supports_a_linked_worktree(tmp_path):
    """A ``.git`` file pointing at a worktree resolves refs via ``commondir``."""
    common = tmp_path / "common"
    worktree = common / ".git" / "worktrees" / "wt"
    worktree.mkdir(parents=True)
    sha = "a" * 40
    (worktree / "commondir").write_text("../..\n", encoding="utf-8")
    (worktree / "HEAD").write_text("ref: refs/heads/feature\n", encoding="utf-8")
    (common / ".git" / "refs" / "heads").mkdir(parents=True, exist_ok=True)
    (common / ".git" / "refs" / "heads" / "feature").write_text(sha + "\n", encoding="utf-8")
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    (checkout / ".git").write_text(f"gitdir: {worktree}\n", encoding="utf-8")
    assert read_git_commit(checkout) == sha
    # A packed ref in the common dir resolves too.
    (common / ".git" / "refs" / "heads" / "feature").unlink()
    (common / ".git" / "packed-refs").write_text(
        f"# pack-refs with: peeled fully-peeled sorted\n{sha} refs/heads/feature\n",
        encoding="utf-8",
    )
    assert read_git_commit(checkout) == sha


def test_working_tree_dirty_reflects_git_status_porcelain():
    actual = subprocess.run(
        ["git", "status", "--porcelain"], cwd=PROJECT_ROOT, capture_output=True, text=True
    )
    if actual.returncode != 0:
        pytest.skip("Git is unavailable in this environment")
    assert working_tree_dirty() is bool(actual.stdout.strip())


def test_provenance_never_fabricates_a_commit_or_source_commit(tmp_path):
    source = build_dataset(tmp_path)
    manifest = build_manifest(
        roots=[source],
        base=tmp_path,
        output="m.json",
        created_utc=PINNED_CREATED,
        execution_commit=read_git_commit(),
    )
    provenance = manifest["code_provenance"]
    assert provenance["artifact_source_commit"] is None
    assert provenance["working_tree_dirty"] in (True, False, None)
    commit = provenance["training_execution_commit"]
    # Real repository -> a real HEAD; unfathomable Git -> honest null.
    assert commit is None or re.fullmatch(r"[0-9a-f]{40}", commit)

    # A manifest built where Git cannot be read must record null, not a guess.
    unknown = build_manifest(
        roots=[source],
        base=tmp_path,
        output="m.json",
        created_utc=PINNED_CREATED,
        execution_commit=None,
        resolve_commit=False,
    )
    assert unknown["code_provenance"]["training_execution_commit"] is None
    assert unknown["code_provenance"]["artifact_source_commit"] is None
    load_manifest_path = tmp_path / "unknown.json"
    write_manifest(load_manifest_path, unknown)
    assert load_manifest(load_manifest_path)["code_provenance"][
        "training_execution_commit"
    ] is None


def test_manifest_records_the_dataset_digest_without_claiming_the_manifest_digest(
    tmp_path,
):
    source = build_dataset(tmp_path)
    manifest = build_manifest_for(source, tmp_path / "m.json")
    assert manifest["corpus_sha256"] != sha256_of_file(tmp_path / "m.json")
    assert "manifest_sha256" not in manifest
    report = verify_manifest(
        load_manifest(tmp_path / "m.json"),
        base=tmp_path,
        manifest_sha256=sha256_of_file(tmp_path / "m.json"),
    )
    assert report["manifest_sha256"] == sha256_of_file(tmp_path / "m.json")
    assert report["corpus_sha256"] == manifest["corpus_sha256"]


def test_verify_cli_rejects_a_structurally_invalid_manifest_with_exit_code_2(tmp_path, capsys):
    """A parseable but structurally invalid manifest is a manifest error, not a dataset trip."""
    source = build_dataset(tmp_path)
    manifest = build_manifest_for(source, tmp_path / "m.json")
    manifest["source_files"][0]["row_count"] = str(manifest["source_files"][0]["row_count"])
    write_raw_manifest(tmp_path / "bad.json", manifest)
    code = verify_main(
        ["--manifest", str(tmp_path / "bad.json"), "--base-dir", str(tmp_path)]
    )
    captured = capsys.readouterr()
    assert code == 2
    payload = json.loads(captured.err)
    assert payload["category"] == "malformed_manifest"
    assert "row_count" in payload["error"]
    assert payload["verified"] is False
    assert captured.out == ""


# =============================================================================
# Phase 0.22 final hardening — builder self-validation (Issue A),
# candidate resolved-path containment (Issue B), and contract closure (C/D/E).
# =============================================================================


# --- Issue A: the official builder never emits an invalid manifest -----------


def test_build_manifest_rejects_invalid_created_utc(tmp_path):
    source = build_dataset(tmp_path)
    for value in ("yesterday", "not-a-date", "2026-13-45T99:99:99+00:00"):
        with pytest.raises(DatasetEvidenceError) as error:
            build_manifest(
                roots=[source],
                base=tmp_path,
                output=tmp_path / "m.json",
                created_utc=value,
            )
        assert error.value.category == "malformed_manifest"
        assert "created_utc" in str(error.value)


def test_build_manifest_rejects_naive_created_utc(tmp_path):
    source = build_dataset(tmp_path)
    with pytest.raises(DatasetEvidenceError) as error:
        build_manifest(
            roots=[source],
            base=tmp_path,
            output=tmp_path / "m.json",
            created_utc="2026-10-03T00:00:00",  # no timezone
        )
    assert error.value.category == "malformed_manifest"
    assert "created_utc" in str(error.value)
    assert "timezone" in str(error.value)


def test_build_manifest_accepts_timezone_aware_created_utc(tmp_path):
    source = build_dataset(tmp_path)
    manifest = build_manifest(
        roots=[source],
        base=tmp_path,
        output=tmp_path / "m.json",
        created_utc="2026-10-03T05:30:00+05:30",  # aware, non-UTC offset
        execution_commit=TEST_COMMIT,
    )
    assert manifest["created_utc"] == "2026-10-03T05:30:00+05:30"
    assert manifest["hash_algorithm"] == "sha256"


def test_build_manifest_rejects_invalid_execution_commit(tmp_path):
    source = build_dataset(tmp_path)
    for value in ("not-a-commit", "abcXYZ", "future", "0" * 41, "A" * 40):
        with pytest.raises(DatasetEvidenceError) as error:
            build_manifest(
                roots=[source],
                base=tmp_path,
                output=tmp_path / "m.json",
                created_utc=PINNED_CREATED,
                execution_commit=value,
            )
        assert error.value.category == "malformed_manifest"
        assert "training_execution_commit" in str(error.value)


def test_build_manifest_accepts_hex_commit_and_honest_null(tmp_path):
    source = build_dataset(tmp_path)
    valid = build_manifest(
        roots=[source],
        base=tmp_path,
        output=tmp_path / "m.json",
        created_utc=PINNED_CREATED,
        execution_commit="fb0c3a5b12d3f0e1a2b3c4d5e6f708192a3b4c5d",
    )
    assert valid["code_provenance"]["training_execution_commit"] == (
        "fb0c3a5b12d3f0e1a2b3c4d5e6f708192a3b4c5d"
    )
    unknown = build_manifest(
        roots=[source],
        base=tmp_path,
        output=tmp_path / "m.json",
        created_utc=PINNED_CREATED,
        execution_commit=None,
        resolve_commit=False,
    )
    assert unknown["code_provenance"]["training_execution_commit"] is None


def test_build_manifest_rejects_invalid_generation_command(tmp_path):
    source = build_dataset(tmp_path)
    for command in (
        "python scripts/build_dataset_manifest.py --input /tmp/data",
        "python scripts/build_dataset_manifest.py --input C:/data",
        "python scripts/build_dataset_manifest.py --output /home/user/m.json",
    ):
        with pytest.raises(DatasetEvidenceError) as error:
            build_manifest(
                roots=[source],
                base=tmp_path,
                output=tmp_path / "m.json",
                created_utc=PINNED_CREATED,
                generation_command=command,
            )
        assert error.value.category == "malformed_manifest"
        assert "generation_command" in str(error.value)


def test_build_manifest_accepts_a_portable_generation_command(tmp_path):
    source = build_dataset(tmp_path)
    manifest = build_manifest(
        roots=[source],
        base=tmp_path,
        output=tmp_path / "m.json",
        created_utc=PINNED_CREATED,
        execution_commit=TEST_COMMIT,
        generation_command=(
            "python scripts/build_dataset_manifest.py --input telemetry "
            "--output manifests/phase-0.22.json"
        ),
    )
    assert manifest["generation_command"].startswith("python scripts/")


def test_builder_output_loads_through_load_manifest(tmp_path):
    """Producer/consumer symmetry: everything the builder emits is loadable."""
    source = build_dataset(tmp_path)
    output = tmp_path / "manifests" / "m.json"
    # Default execution metadata: live timestamp, live HEAD, generated command.
    manifest = build_manifest(roots=[source], base=tmp_path, output=output)
    write_manifest(output, manifest)
    assert load_manifest(output) == manifest
    assert manifest["hash_algorithm"] == "sha256"

    # Every pinned combination must load too, including the honest-null commit.
    variants = [
        {"created_utc": PINNED_CREATED, "execution_commit": TEST_COMMIT},
        {"created_utc": PINNED_CREATED, "execution_commit": None, "resolve_commit": False},
        {"created_utc": PINNED_CREATED, "execution_commit": None},
    ]
    for variant in variants:
        variant = dict(variant)
        resolve_commit = variant.pop("resolve_commit", True)
        built = build_manifest(
            roots=[source],
            base=tmp_path,
            output=output,
            resolve_commit=resolve_commit,
            **variant,
        )
        write_manifest(output, built)
        assert load_manifest(output) == built


def test_failed_builder_does_not_create_invalid_output(tmp_path, capsys):
    source = build_dataset(tmp_path)
    output = tmp_path / "brand-new-dir" / "m.json"
    code = build_main(
        [
            "--input",
            str(source),
            "--output",
            str(output),
            "--base-dir",
            str(tmp_path),
            "--created-utc",
            "yesterday",
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    payload = json.loads(captured.err)
    assert payload["written"] is False
    assert "created_utc" in payload["error"]
    assert not output.exists()
    # Validation precedes any filesystem change: no parent directory either.
    assert not output.parent.exists()


def test_failed_builder_does_not_overwrite_existing_manifest(tmp_path, capsys):
    source = build_dataset(tmp_path)
    output = tmp_path / "m.json"
    assert build_main(
        [
            "--input",
            str(source),
            "--output",
            str(output),
            "--base-dir",
            str(tmp_path),
            "--created-utc",
            PINNED_CREATED,
            "--execution-commit",
            TEST_COMMIT,
        ]
    ) == 0
    capsys.readouterr()
    before = output.read_bytes()

    for extra, expected in (
        (["--created-utc", "2026-10-03T00:00:00"], "created_utc"),
        (["--execution-commit", "not-a-commit"], "training_execution_commit"),
    ):
        code = build_main(
            [
                "--input",
                str(source),
                "--output",
                str(output),
                "--base-dir",
                str(tmp_path),
                *extra,
            ]
        )
        captured = capsys.readouterr()
        assert code == 2
        assert expected in json.loads(captured.err)["error"]

    assert output.read_bytes() == before
    load_manifest(output)  # the surviving manifest is still valid


def test_write_manifest_validation_precedes_filesystem_changes(tmp_path):
    source = build_dataset(tmp_path)
    manifest = build_manifest_for(source, tmp_path / "m.json")
    manifest["corpus_sha256"] = "f" * 64  # invalid: identity no longer derives
    target = tmp_path / "new-directory" / "broken.json"
    with pytest.raises(DatasetEvidenceError):
        write_manifest(target, manifest)
    assert not target.exists()
    assert not target.parent.exists()


# --- Issue B: candidate resolved-path containment ----------------------------


def write_candidate_file(
    path: Path, telemetry_path: Path, source_label: str
) -> Path:
    """Write a prepared candidate file that references ``source_label``."""
    from scripts.prepare_training_data import PreparedRow, write_candidate

    rows, issues, _blank = load_observations_detailed(telemetry_path)
    assert not issues and rows
    prepared = [
        PreparedRow(
            timestamp=row.observation.timestamp,
            source=source_label,
            line_number=row.line_number,
            features=(
                row.observation.avg_latency_ms,
                row.observation.error_rate_pct,
            ),
            observation_json="{}",
        )
        for row in rows
    ]
    write_candidate(path, prepared)
    return path


def candidate_fixture(tmp_path: Path, source_label: str) -> tuple[Path, Path]:
    """A base directory with telemetry plus a candidate referencing ``source_label``."""
    base = tmp_path / "dataset"
    telemetry = base / "telemetry"
    rows = [
        observation(f"2026-10-01T10:00:{index:02d}+00:00", latency=10.0 + index)
        for index in range(6)
    ]
    write_rows(telemetry / "normal-a.jsonl", rows)
    candidates = base / "candidates" / "normal-candidate.jsonl"
    write_candidate_file(candidates, telemetry / "normal-a.jsonl", source_label)
    return base, candidates


def test_candidate_relative_source_inside_base(tmp_path):
    base, candidates = candidate_fixture(tmp_path, "telemetry/normal-a.jsonl")
    inventory = inspect_source_file(candidates, base)
    assert inventory.row_kind == "candidate"
    assert inventory.source == "candidates/normal-candidate.jsonl"
    assert inventory.source_runs == ["telemetry/normal-a.jsonl"]
    assert inventory.row_count == 6
    assert inventory.phase_counts["normal"] == 6


def test_candidate_symlink_inside_base_is_allowed(tmp_path):
    base, candidates = candidate_fixture(tmp_path, "telemetry/alias.jsonl")
    (base / "telemetry" / "alias.jsonl").symlink_to(base / "telemetry" / "normal-a.jsonl")
    inventory = inspect_source_file(candidates, base)
    # The resolved target, not the alias text, is the recorded identity, so the
    # same logical file is not counted twice under two names.
    assert inventory.source_runs == ["telemetry/normal-a.jsonl"]
    assert inventory.row_count == 6
    manifest = build_manifest(
        roots=[base / "candidates"],
        base=base,
        output=base / "m.json",
        created_utc=PINNED_CREATED,
        execution_commit=TEST_COMMIT,
    )
    assert manifest["aggregate"]["file_count"] == 1
    assert manifest["source_files"][0]["source_runs"] == ["telemetry/normal-a.jsonl"]


def test_candidate_symlink_outside_base_is_rejected(tmp_path):
    base, candidates = candidate_fixture(tmp_path, "telemetry/external.jsonl")
    outside = tmp_path / "outside"
    outside.mkdir()
    write_rows(
        outside / "external.jsonl",
        [observation(f"2026-10-01T09:00:{index:02d}+00:00", latency=99.0) for index in range(6)],
    )
    link = base / "telemetry" / "external.jsonl"
    link.symlink_to(outside / "external.jsonl")  # absolute link escaping the base

    with pytest.raises(DatasetEvidenceError) as error:
        inspect_source_file(candidates, base)
    assert error.value.category == "malformed_telemetry"
    assert "outside the dataset base" in str(error.value)

    # The escaping target must not be silently accepted by the build path either.
    output = tmp_path / "manifests" / "m.json"
    code = build_main(
        [
            "--input",
            str(base / "candidates"),
            "--output",
            str(output),
            "--base-dir",
            str(base),
        ]
    )
    assert code == 2
    assert not output.exists()

    # The same holds for a relative link that walks out of the base.
    link.unlink()
    link.symlink_to(Path("..") / ".." / "outside" / "external.jsonl")
    with pytest.raises(DatasetEvidenceError) as error:
        inspect_source_file(candidates, base)
    assert "outside the dataset base" in str(error.value)


def test_candidate_absolute_inside_base_is_relativized(tmp_path):
    base, candidates = candidate_fixture(tmp_path, "telemetry/normal-a.jsonl")
    absolute = (base / "telemetry" / "normal-a.jsonl").as_posix()
    write_candidate_file(candidates, base / "telemetry" / "normal-a.jsonl", absolute)
    inventory = inspect_source_file(candidates, base)
    assert inventory.source_runs == ["telemetry/normal-a.jsonl"]


def test_candidate_absolute_outside_base_is_rejected(tmp_path):
    outside = tmp_path / "outside.jsonl"
    write_rows(outside, [observation("2026-10-01T10:00:00+00:00")])
    base, candidates = candidate_fixture(tmp_path, outside.as_posix())
    with pytest.raises(DatasetEvidenceError) as error:
        inspect_source_file(candidates, base)
    assert error.value.category == "malformed_telemetry"
    assert "outside the dataset base" in str(error.value)


def test_candidate_parent_traversal_is_rejected(tmp_path):
    outside = tmp_path / "outside.jsonl"
    write_rows(outside, [observation("2026-10-01T10:00:00+00:00")])
    base, candidates = candidate_fixture(tmp_path, "../outside.jsonl")
    write_candidate_file(candidates, base / "telemetry" / "normal-a.jsonl", "../outside.jsonl")
    with pytest.raises(DatasetEvidenceError) as error:
        inspect_source_file(candidates, base)
    assert error.value.category == "malformed_telemetry"
    assert "escape" in str(error.value) or "portable" in str(error.value)


def test_candidate_windows_absolute_path_is_rejected(tmp_path):
    base, candidates = candidate_fixture(tmp_path, "telemetry/normal-a.jsonl")
    for label in ("C:\\outside\\file.jsonl", "C:/outside/file.jsonl"):
        write_candidate_file(candidates, base / "telemetry" / "normal-a.jsonl", label)
        with pytest.raises(DatasetEvidenceError) as error:
            inspect_source_file(candidates, base)
        assert error.value.category == "malformed_telemetry"


def test_candidate_verifies_after_dataset_relocation(tmp_path):
    base, candidates = candidate_fixture(tmp_path, "telemetry/alias.jsonl")
    # A relative link keeps the tree self-contained and therefore relocatable.
    (base / "telemetry" / "alias.jsonl").symlink_to("normal-a.jsonl")
    manifest = candidate_manifest(base, [base / "candidates"])
    relocated = tmp_path / "relocated"
    shutil.copytree(base, relocated, symlinks=True)
    outcome = verify_manifest(load_manifest(relocated / "m.json"), base=relocated)
    assert outcome["verified"] is True, outcome["mismatches"]
    assert load_manifest(relocated / "m.json")["corpus_sha256"] == (
        manifest["corpus_sha256"]
    )


def test_candidate_absolute_symlink_into_the_old_tree_fails_after_relocation(tmp_path):
    """Containment is decided on the resolved target, not on lexical portability."""
    base, candidates = candidate_fixture(tmp_path, "telemetry/alias.jsonl")
    (base / "telemetry" / "alias.jsonl").symlink_to(base / "telemetry" / "normal-a.jsonl")
    candidate_manifest(base, [base / "candidates"])
    relocated = tmp_path / "relocated"
    shutil.copytree(base, relocated, symlinks=True)
    outcome = verify_manifest(load_manifest(relocated / "m.json"), base=relocated)
    assert outcome["verified"] is False
    assert "unreadable_input" in outcome["categories"]
    detail = outcome["mismatches"][0]["detail"]
    assert "outside the dataset base" in detail


# --- Issues C/D: one agreed contract between schema and loader --------------


def test_missing_hash_algorithm_is_rejected(tmp_path):
    manifest = fresh_manifest(tmp_path)
    del manifest["hash_algorithm"]
    error = rejection(manifest, tmp_path)
    assert error.category == "malformed_manifest"
    assert "hash_algorithm" in str(error)


def test_invalid_hash_algorithm_is_rejected(tmp_path):
    for value in ("md5", "SHA256", "sha512", ""):
        manifest = fresh_manifest(tmp_path)
        manifest["hash_algorithm"] = value
        error = rejection(manifest, tmp_path)
        assert error.category == "malformed_manifest"
        assert "hash_algorithm" in str(error)


def test_valid_hash_algorithm_is_accepted(tmp_path):
    manifest = fresh_manifest(tmp_path)
    assert manifest["hash_algorithm"] == "sha256"
    assert load_manifest(tmp_path / "m.json")["hash_algorithm"] == "sha256"


def test_schema_and_loader_required_fields_agree():
    """Required/optional status must match in the schema and the loader."""
    from scripts import dataset_evidence as module

    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert set(schema["required"]) == set(module.REQUIRED_MANIFEST_KEYS)
    assert set(schema["properties"]) == set(module.TOP_LEVEL_KEYS)
    assert set(module.TOP_LEVEL_KEYS) == set(module.REQUIRED_MANIFEST_KEYS)
    assert schema["properties"]["code_provenance"]["required"] == list(
        module.PROVENANCE_REQUIRED_KEYS
    )
    assert set(schema["properties"]["code_provenance"]["properties"]) == set(
        module.PROVENANCE_KEYS
    )
    items = schema["properties"]["source_files"]["items"]
    assert set(items["required"]) == set(module._FILE_REQUIRED_KEYS)
    assert set(items["properties"]) == set(module.SOURCE_FILE_KEYS)
    assert set(items["required"]) < set(items["properties"])  # row_kind optional
    assert schema["properties"]["aggregate"]["required"] == list(
        module.AGGREGATE_REQUIRED_KEYS
    )
    assert set(schema["properties"]["aggregate"]["properties"]) == set(
        module.AGGREGATE_KEYS
    )
    assert schema["properties"]["source_files"]["items"]["properties"]["phase_counts"][
        "required"
    ] == list(module.PHASE_KEYS)
    assert set(schema["properties"]["discovery"]["properties"]) == set(
        module.DISCOVERY_KEYS
    )


def test_schema_and_loader_fixed_contract_values_agree():
    from scripts import dataset_evidence as module

    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    properties = schema["properties"]
    assert properties["manifest_format_version"]["const"] == (
        module.DATASET_MANIFEST_FORMAT_VERSION
    )
    assert properties["hash_algorithm"]["enum"] == ["sha256"]
    assert properties["dataset_id"]["pattern"] == module._DATASET_ID_PATTERN.pattern
    assert properties["corpus_sha256"]["pattern"] == module._SHA256_PATTERN.pattern
    assert properties["feature_order"]["minItems"] == 1
    entry = properties["source_files"]["items"]["properties"]
    assert entry["sha256"]["pattern"] == module._SHA256_PATTERN.pattern
    assert entry["size_bytes"]["minimum"] == 0
    assert entry["row_count"]["minimum"] == 1
    assert entry["source_runs"]["minItems"] == 1
    assert entry["row_kind"]["enum"] == list(module.ROW_KINDS)
    assert properties["source_files"]["minItems"] == 1
    assert properties["input_roots"]["minItems"] == 1
    provenance = properties["code_provenance"]["properties"]
    assert provenance["training_execution_commit"]["pattern"] == (
        module._COMMIT_PATTERN.pattern
    )
    assert provenance["artifact_source_commit"]["pattern"] == (
        module._COMMIT_PATTERN.pattern
    )
    # Unknown keys are refused at every level the loader rejects them.
    assert schema["additionalProperties"] is False
    assert properties["source_files"]["items"]["additionalProperties"] is False
    assert properties["aggregate"]["additionalProperties"] is False
    assert properties["code_provenance"]["additionalProperties"] is False
    assert properties["discovery"]["additionalProperties"] is False
    assert (
        properties["source_files"]["items"]["properties"]["phase_counts"][
            "additionalProperties"
        ]
        is False
    )


# --- Issue E: one determinism model across docs, schema, and README ----------

PHASE_0_22_SURFACES = (
    PROJECT_ROOT / "docs" / "phase-0.22-dataset-evidence-lineage.md",
    SCHEMA_PATH,
    PROJECT_ROOT / "README.md",
    PROJECT_ROOT / "scripts" / "dataset_evidence.py",
    PROJECT_ROOT / "scripts" / "build_dataset_manifest.py",
)

STALE_SINGLE_FIELD_CLAIMS = (
    r"only\s+non[- ]deterministic",
    r"only\s+field\s+that\s+varies",
    r"only\s+field\s+that\s+differs",
    r"only\s+variable\s+field",
    r"differ\s+only\s+in",
    r"sole\s+non[- ]deterministic",
)


def test_no_stale_single_variable_field_claim():
    """Guard against reintroducing 'created_utc is the only variable field'."""
    for path in PHASE_0_22_SURFACES:
        text = path.read_text(encoding="utf-8")
        for pattern in STALE_SINGLE_FIELD_CLAIMS:
            match = re.search(pattern, text, re.IGNORECASE)
            assert match is None, f"{path.name}: stale determinism claim {match.group(0)!r}"


def test_documentation_separates_dataset_identity_from_execution_metadata():
    docs = (PROJECT_ROOT / "docs" / "phase-0.22-dataset-evidence-lineage.md").read_text(
        encoding="utf-8"
    )
    assert "Deterministic corpus identity" in docs
    assert "Execution metadata" in docs
    for field in ("created_utc", "training_execution_commit", "generation_command"):
        assert field in docs
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert "execution metadata" in schema["$comment"].lower()
    assert "deterministic for the same input bytes" in schema["$comment"]
    assert "execution metadata" in schema["properties"]["created_utc"][
        "description"
    ].lower()
    assert "execution metadata" in schema["properties"]["generation_command"][
        "description"
    ].lower()
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    assert "execution metadata" in readme
    assert "hash_algorithm" in readme


def test_corpus_identity_is_unchanged_by_execution_metadata(tmp_path):
    """Execution metadata must never leak into the corpus identity."""
    source = build_dataset(tmp_path)
    first = build_manifest(
        roots=[source],
        base=tmp_path,
        output=tmp_path / "a.json",
        created_utc="2020-01-01T00:00:00+00:00",
        execution_commit=None,
        resolve_commit=False,
    )
    second = build_manifest(
        roots=[source],
        base=tmp_path,
        output=tmp_path / "b.json",
        created_utc="2031-12-31T23:59:59+00:00",
        execution_commit="1" * 40,
        generation_command="python scripts/build_dataset_manifest.py --input telemetry --output b.json",
    )
    assert first["created_utc"] != second["created_utc"]
    assert first["code_provenance"] != second["code_provenance"]
    assert first["generation_command"] != second["generation_command"]
    assert first["corpus_sha256"] == second["corpus_sha256"]
    assert first["dataset_id"] == second["dataset_id"]
    assert first["source_files"] == second["source_files"]
    assert first["aggregate"] == second["aggregate"]


# =============================================================================
# Phase 0.22 closure — strict builder metadata defaults.
#
# ``None`` means "not supplied" (the builder generates the value); an
# explicitly supplied empty string is caller-provided invalid metadata and must
# reach the validator instead of being silently replaced by a generated value.
# =============================================================================


@pytest.mark.parametrize(
    "field,value,expected_fragment",
    [
        ("created_utc", "", "created_utc"),
        ("created_utc", "invalid", "created_utc"),
        ("generation_command", "", "generation_command"),
        ("execution_commit", "", "training_execution_commit"),
    ],
)
def test_build_manifest_rejects_explicitly_empty_or_invalid_metadata(
    tmp_path, field, value, expected_fragment
):
    """An explicit empty/invalid value is rejected, never defaulted away."""
    source = build_dataset(tmp_path)
    kwargs = {
        "roots": [source],
        "base": tmp_path,
        "output": tmp_path / "m.json",
        "created_utc": PINNED_CREATED,
        "execution_commit": TEST_COMMIT,
    }
    kwargs[field] = value
    with pytest.raises(DatasetEvidenceError) as error:
        build_manifest(**kwargs)
    assert error.value.category == "malformed_manifest"
    assert expected_fragment in str(error.value)


def test_build_manifest_rejects_empty_created_utc_not_defaulted(tmp_path):
    """``created_utc=""`` must not be replaced by an auto-generated timestamp."""
    source = build_dataset(tmp_path)
    with pytest.raises(DatasetEvidenceError) as error:
        build_manifest(
            roots=[source],
            base=tmp_path,
            output=tmp_path / "m.json",
            created_utc="",
            execution_commit=TEST_COMMIT,
        )
    message = str(error.value)
    assert error.value.category == "malformed_manifest"
    assert "created_utc" in message
    # The failure is about the supplied value, not about a generated one.
    assert "non-empty" in message
    assert not (tmp_path / "m.json").exists()


def test_build_manifest_rejects_empty_generation_command_not_defaulted(tmp_path):
    """``generation_command=""`` must not silently fall back to the generated one."""
    source = build_dataset(tmp_path)
    with pytest.raises(DatasetEvidenceError) as error:
        build_manifest(
            roots=[source],
            base=tmp_path,
            output=tmp_path / "m.json",
            created_utc=PINNED_CREATED,
            execution_commit=TEST_COMMIT,
            generation_command="",
        )
    message = str(error.value)
    assert error.value.category == "malformed_manifest"
    assert "generation_command" in message
    assert "non-empty" in message
    assert not (tmp_path / "m.json").exists()


def test_build_manifest_none_metadata_still_generates_defaults(tmp_path):
    """``None`` keeps the documented generation behaviour for both fields."""
    source = build_dataset(tmp_path)
    manifest = build_manifest(
        roots=[source],
        base=tmp_path,
        output=tmp_path / "m.json",
        created_utc=None,
        execution_commit=None,
        resolve_commit=False,
        generation_command=None,
    )
    # created_utc: generated, timezone-aware, and parseable.
    generated = manifest["created_utc"]
    assert generated
    assert datetime.fromisoformat(generated).tzinfo is not None
    # generation_command: generated from the recorded roots and output label.
    assert manifest["generation_command"].startswith(
        "python scripts/build_dataset_manifest.py --input telemetry"
    )
    assert "m.json" in manifest["generation_command"]
    assert "/" not in manifest["generation_command"].split()[-1]
    write_manifest(tmp_path / "m.json", manifest)
    assert load_manifest(tmp_path / "m.json")["created_utc"] == generated


def test_build_manifest_rejects_empty_created_utc_via_cli(tmp_path, capsys):
    """CLI: ``--created-utc ""`` is a validation failure, not a silent default."""
    source = build_dataset(tmp_path)
    output = tmp_path / "fresh-dir" / "m.json"
    code = build_main(
        [
            "--input",
            str(source),
            "--output",
            str(output),
            "--base-dir",
            str(tmp_path),
            "--created-utc",
            "",
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    payload = json.loads(captured.err)
    assert payload["category"] == "malformed_manifest"
    assert payload["written"] is False
    assert "created_utc" in payload["error"]
    assert not output.exists()
    assert not output.parent.exists()


def test_build_manifest_rejects_empty_generation_command_via_cli(tmp_path, capsys):
    """CLI: ``--generation-command ""`` is rejected, not silently defaulted."""
    source = build_dataset(tmp_path)
    output = tmp_path / "m.json"
    code = build_main(
        [
            "--input",
            str(source),
            "--output",
            str(output),
            "--base-dir",
            str(tmp_path),
            "--generation-command",
            "",
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    payload = json.loads(captured.err)
    assert payload["category"] == "malformed_manifest"
    assert payload["written"] is False
    assert "generation_command" in payload["error"]
    assert not output.exists()


def test_cli_records_an_explicitly_supplied_generation_command(tmp_path, capsys):
    """A valid explicit command is recorded verbatim (CLI/API parity)."""
    source = build_dataset(tmp_path)
    output = tmp_path / "m.json"
    supplied = (
        "python scripts/build_dataset_manifest.py --input telemetry "
        "--output manifests/phase-0.22.json"
    )
    assert build_main(
        [
            "--input",
            str(source),
            "--output",
            str(output),
            "--base-dir",
            str(tmp_path),
            "--created-utc",
            PINNED_CREATED,
            "--execution-commit",
            TEST_COMMIT,
            "--generation-command",
            supplied,
        ]
    ) == 0
    capsys.readouterr()
    assert load_manifest(output)["generation_command"] == supplied


def test_empty_metadata_never_writes_or_overwrites_a_manifest(tmp_path, capsys):
    """Invalid explicit metadata cannot create or corrupt a manifest."""
    source = build_dataset(tmp_path)
    output = tmp_path / "m.json"
    base_args = [
        "--input",
        str(source),
        "--output",
        str(output),
        "--base-dir",
        str(tmp_path),
    ]
    assert build_main(
        [*base_args, "--created-utc", PINNED_CREATED, "--execution-commit", TEST_COMMIT]
    ) == 0
    capsys.readouterr()
    before = output.read_bytes()

    for extra, fragment in (
        (["--created-utc", ""], "created_utc"),
        (["--generation-command", ""], "generation_command"),
        (["--execution-commit", ""], "training_execution_commit"),
    ):
        code = build_main([*base_args, *extra])
        captured = capsys.readouterr()
        assert code == 2
        assert fragment in json.loads(captured.err)["error"]
        assert output.read_bytes() == before  # untouched, byte for byte

    # The surviving manifest is still valid and loadable.
    assert load_manifest(output)["created_utc"] == PINNED_CREATED


def test_write_manifest_rejects_empty_metadata_before_filesystem_changes(tmp_path):
    source = build_dataset(tmp_path)
    manifest = build_manifest_for(source, tmp_path / "m.json")
    manifest["generation_command"] = ""
    target = tmp_path / "new-directory" / "empty-command.json"
    with pytest.raises(DatasetEvidenceError) as error:
        write_manifest(target, manifest)
    assert "generation_command" in str(error.value)
    assert not target.exists()
    assert not target.parent.exists()
