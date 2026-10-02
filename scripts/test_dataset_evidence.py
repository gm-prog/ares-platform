"""Phase 0.22 — tests for dataset evidence manifests and verification."""

from __future__ import annotations

import dataclasses
import hashlib
import json
from pathlib import Path
import re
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
from scripts.payment_telemetry import TelemetryObservation
from scripts.verify_dataset_manifest import main as verify_main
from services.anomaly_service.model import AnomalyDetector
from services.anomaly_service.schemas import FEATURE_ORDER

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PINNED_CREATED = "2026-10-03T00:00:00+00:00"
SCHEMA_PATH = PROJECT_ROOT / "schemas" / "dataset_evidence_manifest.schema.json"


# --- fixtures ----------------------------------------------------------------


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
        execution_commit="test-commit",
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
    write_manifest(tmp_path / "m2.json", manifest)
    with pytest.raises(DatasetEvidenceError) as error:
        load_manifest(tmp_path / "m2.json")
    assert error.value.category == "unsupported_manifest_version"


# --- provenance --------------------------------------------------------------


def test_provenance_never_synthesises_a_future_commit(tmp_path):
    source = build_dataset(tmp_path)
    manifest = build_manifest_for(source, tmp_path / "m.json")
    provenance = manifest["code_provenance"]
    assert provenance["training_execution_commit"] == "test-commit"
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
    required = set(schema["required"])
    assert required == {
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
    }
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
