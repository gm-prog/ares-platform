"""Behavioral tests for JSONL record() serialization."""

import json
import subprocess
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PYTHON_VERSIONS = json.loads(
    (ROOT / "scripts" / "ci" / "service_python_versions.json").read_text(
        encoding="utf-8"
    )
)
INCIDENT_PYTHON = PYTHON_VERSIONS["incident_service"]


def extract_record_function():
    """Extract the record() function from verify_service_images.sh."""
    script = Path("scripts/ci/verify_service_images.sh").read_text()
    lines = script.split("\n")

    # Find the record function definition
    start_idx = None
    for i, line in enumerate(lines):
        if line.startswith("record() {"):
            start_idx = i
            break

    if start_idx is None:
        raise ValueError("record() function not found")

    # Find the line with just "}" that closes the function
    # (skip the PYRECORD heredoc end marker)
    end_idx = None
    for i in range(start_idx + 1, len(lines)):
        line = lines[i]
        # Look for a line that's just "}" (the function closing brace)
        if line.strip() == "}" and i > start_idx + 5:  # Skip early braces in heredoc
            end_idx = i + 1
            break

    if end_idx is None:
        raise ValueError("Could not find end of record() function")

    return "\n".join(lines[start_idx:end_idx])


def test_jsonl_serialization_with_spaces():
    """Test that record() correctly handles values with spaces."""
    record_func = extract_record_function()

    with tempfile.NamedTemporaryFile(mode="w", delete=False, suffix=".jsonl") as f:
        evidence_file = f.name

    test_script = f"""
#!/usr/bin/env bash
set -euo pipefail
EVIDENCE_JSONL="{evidence_file}"
{record_func}
record "service=test_service" "stage=test_stage" "message=value with spaces"
"""

    result = subprocess.run(["bash", "-c", test_script], capture_output=True, text=True)
    assert result.returncode == 0, f"record() failed: {result.stderr}"

    record = json.loads(Path(evidence_file).read_text())
    assert record["message"] == "value with spaces"
    assert record["service"] == "test_service"
    assert record["stage"] == "test_stage"

    Path(evidence_file).unlink()


def test_jsonl_serialization_with_quotes():
    """Test that record() correctly handles values with quotes."""
    record_func = extract_record_function()

    with tempfile.NamedTemporaryFile(mode="w", delete=False, suffix=".jsonl") as f:
        evidence_file = f.name

    test_script = f"""
#!/usr/bin/env bash
set -euo pipefail
EVIDENCE_JSONL="{evidence_file}"
{record_func}
record "service=test_service" "stage=test_stage" "message=value with \\"quotes\\""
"""

    result = subprocess.run(["bash", "-c", test_script], capture_output=True, text=True)
    assert result.returncode == 0, f"record() failed: {result.stderr}"

    record = json.loads(Path(evidence_file).read_text())
    assert record["message"] == 'value with "quotes"'

    Path(evidence_file).unlink()


def test_jsonl_serialization_with_backslashes():
    """Test that record() correctly handles values with backslashes."""
    record_func = extract_record_function()

    with tempfile.NamedTemporaryFile(mode="w", delete=False, suffix=".jsonl") as f:
        evidence_file = f.name

    test_script = f"""
#!/usr/bin/env bash
set -euo pipefail
EVIDENCE_JSONL="{evidence_file}"
{record_func}
record "service=test_service" "stage=test_stage" "message=path\\\\to\\\\file"
"""

    result = subprocess.run(["bash", "-c", test_script], capture_output=True, text=True)
    assert result.returncode == 0, f"record() failed: {result.stderr}"

    record = json.loads(Path(evidence_file).read_text())
    assert record["message"] == r"path\to\file"

    Path(evidence_file).unlink()


def test_jsonl_serialization_with_nested_json(production_evidence, evidence_record):
    """The actual runtime record serializes its nested object, not a top-level version."""
    record_func = extract_record_function()
    runtime = evidence_record(production_evidence, "incident_service", "runtime")

    with tempfile.NamedTemporaryFile(mode="w", delete=False, suffix=".jsonl") as f:
        evidence_file = f.name

    nested_json = json.dumps(runtime["runtime_verification"])
    test_script = f"""
#!/usr/bin/env bash
set -euo pipefail
EVIDENCE_JSONL="{evidence_file}"
{record_func}
NESTED='{nested_json}'
record "service=incident_service" "stage=runtime" "image_digest={runtime["image_digest"]}" "expected_python={runtime["expected_python"]}" "runtime_verification=$NESTED"
"""

    result = subprocess.run(["bash", "-c", test_script], capture_output=True, text=True)
    assert result.returncode == 0, f"record() failed: {result.stderr}"

    record = json.loads(Path(evidence_file).read_text())
    assert record == runtime
    assert "python_version" not in record
    assert isinstance(record["runtime_verification"], dict)
    assert record["runtime_verification"]["python_version"] == record["expected_python"]

    Path(evidence_file).unlink()


def test_jsonl_validation_accepts_complete_record(
    production_evidence, run_evidence_validator
):
    """All 33 production-shaped records pass without a top-level runtime version."""
    assert len(production_evidence) == 33
    assert all(
        "python_version" not in record
        for record in production_evidence
        if record["stage"] == "runtime"
    )
    result = run_evidence_validator(production_evidence)
    assert result.returncode == 0, result.stderr
    assert "33 records for 4 services" in result.stdout


def test_jsonl_validation_accepts_representative_production_runtime(
    production_evidence, evidence_record, run_evidence_validator
):
    """A representative CI runtime has expected_python and a complete nested object."""
    runtime = evidence_record(production_evidence, "incident_service", "runtime")
    assert runtime == {
        "service": "incident_service",
        "stage": "runtime",
        "image_digest": "sha256:6ea1da9436d6ea5f804ca3382b3331c9d4711d90757043c196210225f861b129",
        "expected_python": INCIDENT_PYTHON,
        "runtime_verification": {
            "service": "incident_service",
            "python_version": INCIDENT_PYTHON,
            "python_full_version": f"{INCIDENT_PYTHON} (main, Dec 19 2026, 03:00:16) [GCC 14.2.0]",
            "sys_version_info": [int(part) for part in INCIDENT_PYTHON.split(".")],
            "implementation": "CPython",
            "executable": "/usr/local/bin/python",
            "platform": "Linux-7.0.0-1024-azure-x86_64-with-glibc2.41",
        },
    }
    result = run_evidence_validator(production_evidence)
    assert result.returncode == 0, result.stderr


def test_jsonl_validation_rejects_incomplete_record(run_evidence_validator):
    """Test that the JSONL validator rejects incomplete evidence."""
    content = '{"service": "incident_service", "stage": "base"}\n{"service": "anomaly_service", "stage": "base"}\n'
    result = run_evidence_validator(content)
    assert result.returncode != 0, "Validator should reject incomplete evidence"


def test_jsonl_validation_rejects_malformed_json(run_evidence_validator):
    """Test that the JSONL validator rejects malformed JSON."""
    result = run_evidence_validator("NOT VALID JSON\n")
    assert result.returncode != 0, "Validator should reject malformed JSON"
    assert "invalid JSON" in result.stderr


def test_jsonl_validation_rejects_truncated_record(run_evidence_validator):
    """Test that the JSONL validator rejects truncated JSON records."""
    result = run_evidence_validator('{"service": "test_service", "stage": "base"\n')
    assert result.returncode != 0, "Validator should reject truncated JSON"


def test_jsonl_validation_requires_torch_provenance_for_anomaly(
    production_evidence, run_evidence_validator
):
    """A complete production-shaped file still requires anomaly provenance."""
    records = [
        record
        for record in production_evidence
        if record["stage"] != "torch_provenance"
    ]
    result = run_evidence_validator(records)
    assert result.returncode != 0
    assert "torch_provenance" in result.stderr


def test_jsonl_validation_is_order_independent(
    production_evidence, run_evidence_validator
):
    """Cross-stage references work when built follows dependent stages or services interleave."""
    orders = [
        list(reversed(production_evidence)),
        sorted(
            production_evidence, key=lambda record: (record["stage"], record["service"])
        ),
        sorted(
            production_evidence,
            key=lambda record: (record["stage"] == "built", record["service"]),
        ),
    ]
    for records in orders:
        result = run_evidence_validator(records)
        assert result.returncode == 0, result.stderr
        assert "33 records for 4 services" in result.stdout
