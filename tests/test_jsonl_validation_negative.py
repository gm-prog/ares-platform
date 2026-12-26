"""Negative tests for JSONL evidence validation."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
PYTHON_VERSIONS = json.loads(
    (ROOT / "scripts" / "ci" / "service_python_versions.json").read_text(
        encoding="utf-8"
    )
)
INCIDENT_PYTHON = PYTHON_VERSIONS["incident_service"]
ANOMALY_PYTHON = PYTHON_VERSIONS["anomaly_service"]
BASE_PYTHON = PYTHON_VERSIONS["base_service"]


def previous_patch(version):
    major, minor, patch = (int(part) for part in version.split("."))
    return f"{major}.{minor}.{patch - 1}"


def run_validator(jsonl_content):
    """Run the JSONL validator and return (returncode, stdout, stderr)."""
    with tempfile.NamedTemporaryFile(mode="w", delete=False, suffix=".jsonl") as f:
        f.write(jsonl_content)
        evidence_file = f.name

    try:
        script = Path("scripts/ci/verify_service_images.sh").read_text()
        marker = "python3 - <<'PYVALIDATE'\n"
        assert marker in script
        validator_code = script.split(marker, 1)[1].split("\nPYVALIDATE", 1)[0]
        result = subprocess.run(
            [sys.executable, "-c", validator_code],
            env={**os.environ, "EVIDENCE_JSONL": evidence_file},
            capture_output=True,
            text=True,
        )
        return result.returncode, result.stdout, result.stderr
    finally:
        Path(evidence_file).unlink()


def test_validator_rejects_missing_service_field():
    """Test that validator rejects records missing the service field."""
    jsonl = '{"stage": "base"}\n'
    returncode, stdout, stderr = run_validator(jsonl)
    assert returncode != 0
    assert "missing 'service' field" in stderr


def test_validator_rejects_unknown_service():
    """Test that validator rejects unknown service names."""
    jsonl = '{"service": "unknown_service", "stage": "base"}\n'
    returncode, stdout, stderr = run_validator(jsonl)
    assert returncode != 0
    assert "unknown service" in stderr


def test_validator_rejects_missing_stage_field():
    """Test that validator rejects records missing the stage field."""
    jsonl = '{"service": "incident_service"}\n'
    returncode, stdout, stderr = run_validator(jsonl)
    assert returncode != 0
    assert "missing 'stage' field" in stderr


def test_validator_rejects_unknown_stage():
    """Test that validator rejects unknown stage names."""
    jsonl = '{"service": "incident_service", "stage": "unknown_stage"}\n'
    returncode, stdout, stderr = run_validator(jsonl)
    assert returncode != 0
    assert "unknown stage" in stderr


def test_validator_rejects_duplicate_records():
    """Test that validator rejects duplicate service/stage combinations."""
    jsonl = (
        '{"service": "incident_service", "stage": "base", "base_ref": "test", "base_digest": "sha256:'
        + "a" * 64
        + '"}\n'
        '{"service": "incident_service", "stage": "base", "base_ref": "test2", "base_digest": "sha256:'
        + "b" * 64
        + '"}\n'
    )
    returncode, stdout, stderr = run_validator(jsonl)
    assert returncode != 0
    assert "duplicate record" in stderr


def test_validator_rejects_missing_required_fields():
    """Test that validator rejects records missing required fields for a stage."""
    # base stage requires base_ref and base_digest
    jsonl = '{"service": "incident_service", "stage": "base"}\n'
    returncode, stdout, stderr = run_validator(jsonl)
    assert returncode != 0
    assert "missing required field" in stderr


def test_validator_rejects_empty_required_fields():
    """Test that validator rejects records with empty required field values."""
    jsonl = (
        '{"service": "incident_service", "stage": "base", "base_ref": "", "base_digest": "sha256:'
        + "a" * 64
        + '"}\n'
    )
    returncode, stdout, stderr = run_validator(jsonl)
    assert returncode != 0
    assert "empty value" in stderr


def test_validator_rejects_invalid_sha256_format():
    """Test that validator rejects invalid SHA256 digest formats."""
    # Too short
    jsonl = '{"service": "incident_service", "stage": "base", "base_ref": "test", "base_digest": "sha256:abc123"}\n'
    returncode, stdout, stderr = run_validator(jsonl)
    assert returncode != 0
    assert "invalid SHA256 format" in stderr

    # Wrong prefix
    jsonl = (
        '{"service": "incident_service", "stage": "base", "base_ref": "test", "base_digest": "md5:'
        + "a" * 32
        + '"}\n'
    )
    returncode, stdout, stderr = run_validator(jsonl)
    assert returncode != 0
    assert "invalid SHA256 format" in stderr

    # Non-hex characters
    jsonl = (
        '{"service": "incident_service", "stage": "base", "base_ref": "test", "base_digest": "sha256:'
        + "g" * 64
        + '"}\n'
    )
    returncode, stdout, stderr = run_validator(jsonl)
    assert returncode != 0
    assert "invalid SHA256 format" in stderr


def assert_rejected(result, message):
    assert result.returncode != 0
    assert message in result.stderr, result.stderr


@pytest.mark.parametrize(
    "stage",
    [
        "runtime",
        "pip_check",
        "production_isolation",
        "critical_checks",
        "in_image_tests",
        "torch_provenance",
    ],
)
@pytest.mark.parametrize("reverse", [False, True])
def test_validator_rejects_image_digest_inconsistency(
    production_evidence, evidence_record, run_evidence_validator, stage, reverse
):
    record = evidence_record(production_evidence, "anomaly_service", stage)
    record["image_digest"] = "sha256:" + "b" * 64
    if reverse:
        production_evidence.reverse()
    assert_rejected(
        run_evidence_validator(production_evidence),
        f"image_digest mismatch in stage '{stage}'",
    )


@pytest.mark.parametrize("reverse", [False, True])
def test_validator_rejects_post_test_digest_mismatch(
    production_evidence, evidence_record, run_evidence_validator, reverse
):
    record = evidence_record(production_evidence, "incident_service", "in_image_tests")
    record["production_image_digest_after_tests"] = "sha256:" + "b" * 64
    if reverse:
        production_evidence.reverse()
    assert_rejected(
        run_evidence_validator(production_evidence), "post-test digest differs"
    )


@pytest.mark.parametrize("reverse", [False, True])
def test_validator_rejects_completion_digest_mismatch(
    production_evidence, evidence_record, run_evidence_validator, reverse
):
    record = evidence_record(production_evidence, "payment_service", "complete")
    record["built_digest"] = "sha256:" + "b" * 64
    if reverse:
        production_evidence.reverse()
    assert_rejected(
        run_evidence_validator(production_evidence),
        "built_digest mismatch in stage 'complete'",
    )


def test_validator_rejects_unverified_completion(
    production_evidence, evidence_record, run_evidence_validator
):
    evidence_record(production_evidence, "incident_service", "complete")["status"] = (
        "failed"
    )
    assert_rejected(
        run_evidence_validator(production_evidence),
        "completion status is not 'verified'",
    )


def test_validator_rejects_missing_services(
    production_evidence, run_evidence_validator
):
    records = [
        record
        for record in production_evidence
        if record["service"] == "incident_service"
    ]
    assert_rejected(run_evidence_validator(records), "Missing evidence for services")


def test_validator_rejects_missing_stages(production_evidence, run_evidence_validator):
    records = [
        record
        for record in production_evidence
        if not (
            record["service"] == "incident_service" and record["stage"] == "runtime"
        )
    ]
    assert_rejected(run_evidence_validator(records), "missing stages")


def test_validator_rejects_anomaly_missing_torch_provenance(
    production_evidence, run_evidence_validator
):
    records = [
        record
        for record in production_evidence
        if record["stage"] != "torch_provenance"
    ]
    assert_rejected(run_evidence_validator(records), "torch_provenance")


@pytest.mark.parametrize(
    "field",
    [
        "service",
        "python_version",
        "python_full_version",
        "sys_version_info",
        "implementation",
        "executable",
        "platform",
    ],
)
def test_validator_rejects_missing_runtime_nested_fields(
    production_evidence, evidence_record, run_evidence_validator, field
):
    runtime = evidence_record(production_evidence, "incident_service", "runtime")
    del runtime["runtime_verification"][field]
    assert_rejected(
        run_evidence_validator(production_evidence), f"runtime_verification.{field}"
    )


@pytest.mark.parametrize("value", [None, "", "not an object", "[]", [], True, 42, {}])
def test_validator_rejects_wrong_runtime_object_types(
    production_evidence, evidence_record, run_evidence_validator, value
):
    runtime = evidence_record(production_evidence, "incident_service", "runtime")
    runtime["runtime_verification"] = value
    result = run_evidence_validator(production_evidence)
    assert_rejected(result, "runtime_verification")
    if value != {}:
        assert "must be an object" in result.stderr


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("service", []),
        ("python_version", 3153),
        ("python_full_version", []),
        ("sys_version_info", INCIDENT_PYTHON),
        ("sys_version_info", [3, 15, True]),
        ("implementation", {}),
        ("executable", 1),
        ("platform", []),
    ],
)
def test_validator_rejects_wrong_runtime_nested_field_types(
    production_evidence, evidence_record, run_evidence_validator, field, value
):
    runtime = evidence_record(production_evidence, "incident_service", "runtime")
    runtime["runtime_verification"][field] = value
    assert_rejected(
        run_evidence_validator(production_evidence), f"runtime_verification.{field}"
    )


@pytest.mark.parametrize(
    "expected", [None, 3153, previous_patch(INCIDENT_PYTHON), BASE_PYTHON]
)
def test_validator_rejects_missing_or_mismatched_expected_python(
    production_evidence, evidence_record, run_evidence_validator, expected
):
    runtime = evidence_record(production_evidence, "incident_service", "runtime")
    if expected is None:
        del runtime["expected_python"]
    else:
        runtime["expected_python"] = expected
    result = run_evidence_validator(production_evidence)
    assert_rejected(result, "expected_python")
    if isinstance(expected, str):
        assert "runtime version mismatch" in result.stderr


def test_validator_compares_nested_python_version_not_top_level(
    production_evidence, evidence_record, run_evidence_validator
):
    runtime = evidence_record(production_evidence, "incident_service", "runtime")
    mismatch = previous_patch(INCIDENT_PYTHON)
    runtime["runtime_verification"]["python_version"] = mismatch
    runtime["python_version"] = INCIDENT_PYTHON
    result = run_evidence_validator(production_evidence)
    assert_rejected(
        result,
        "runtime_verification.python_version "
        f"{mismatch} does not match expected_python {INCIDENT_PYTHON}",
    )


def test_validator_rejects_inconsistent_runtime_version_info(
    production_evidence, evidence_record, run_evidence_validator
):
    runtime = evidence_record(production_evidence, "incident_service", "runtime")
    mismatch = previous_patch(INCIDENT_PYTHON)
    runtime["runtime_verification"]["sys_version_info"] = [
        int(part) for part in mismatch.split(".")
    ]
    assert_rejected(run_evidence_validator(production_evidence), "sys_version_info")


@pytest.mark.parametrize(
    ("stage", "field"),
    [
        ("production_isolation", "isolation_report"),
        ("critical_checks", "critical_check"),
        ("torch_provenance", "provenance"),
    ],
)
@pytest.mark.parametrize("value", [None, "object", [], True, {}])
def test_validator_rejects_wrong_nested_object_types(
    production_evidence, evidence_record, run_evidence_validator, stage, field, value
):
    evidence_record(production_evidence, "anomaly_service", stage)[field] = value
    result = run_evidence_validator(production_evidence)
    assert_rejected(result, field)
    if value != {}:
        assert "must be an object" in result.stderr


@pytest.mark.parametrize(
    ("stage", "field", "nested", "value"),
    [
        ("production_isolation", "isolation_report", "checked_absent", []),
        ("production_isolation", "isolation_report", "unexpected_present", ["pytest"]),
        ("critical_checks", "critical_check", "critical_deps", {}),
        ("critical_checks", "critical_check", "route_count", True),
        ("critical_checks", "critical_check", "model_output_shape", [True, 2]),
        ("critical_checks", "critical_check", "torch_cuda_is_available", True),
        ("torch_provenance", "provenance", "platform_tag", "manylinux_2_28_aarch64"),
        ("torch_provenance", "provenance", "sha256", "a" * 63),
    ],
)
def test_validator_rejects_meaningless_nested_evidence(
    production_evidence,
    evidence_record,
    run_evidence_validator,
    stage,
    field,
    nested,
    value,
):
    evidence_record(production_evidence, "anomaly_service", stage)[field][nested] = (
        value
    )
    assert_rejected(run_evidence_validator(production_evidence), f"{field}.{nested}")


@pytest.mark.parametrize("dependency", ["pytest", "httpx"])
def test_payment_production_requires_both_test_modules_absent(
    production_evidence, evidence_record, run_evidence_validator, dependency
):
    isolation = evidence_record(
        production_evidence, "payment_service", "production_isolation"
    )["isolation_report"]
    isolation["checked_absent"].remove(dependency)
    assert_rejected(
        run_evidence_validator(production_evidence),
        f"missing required checks: ['{dependency}']",
    )


@pytest.mark.parametrize(
    "field",
    [
        "package",
        "version",
        "python_tag",
        "platform_tag",
        "wheel_name",
        "wheel_url",
        "sha256",
        "verification_status",
    ],
)
def test_validator_rejects_missing_provenance_fields(
    production_evidence, evidence_record, run_evidence_validator, field
):
    del evidence_record(production_evidence, "anomaly_service", "torch_provenance")[
        "provenance"
    ][field]
    assert_rejected(run_evidence_validator(production_evidence), f"provenance.{field}")


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("field", ["base_ref", "base_digest"])
def test_validator_rejects_base_reference_digest_mismatch(
    production_evidence, evidence_record, run_evidence_validator, reverse, field
):
    record = evidence_record(production_evidence, "incident_service", "base")
    different = "sha256:" + "b" * 64
    if field == "base_ref":
        record[field] = record[field].split("@", 1)[0] + "@" + different
    else:
        record[field] = different
    if reverse:
        production_evidence.reverse()
    assert_rejected(
        run_evidence_validator(production_evidence),
        "base_ref digest does not match base_digest",
    )


@pytest.mark.parametrize(
    ("stage", "field", "value"),
    [
        ("base", "base_ref", []),
        ("base", "base_digest", 1),
        ("built", "built_platform", []),
        ("pip_check", "pip_check", {}),
        ("in_image_tests", "test_command", []),
        ("in_image_tests", "test_summary", 1),
        ("complete", "status", True),
    ],
)
def test_validator_rejects_wrong_top_level_field_types(
    production_evidence, evidence_record, run_evidence_validator, stage, field, value
):
    evidence_record(production_evidence, "incident_service", stage)[field] = value
    assert_rejected(run_evidence_validator(production_evidence), field)


def test_validator_rejects_wrong_built_platform(
    production_evidence, evidence_record, run_evidence_validator
):
    evidence_record(production_evidence, "incident_service", "built")[
        "built_platform"
    ] = "linux/arm64"
    assert_rejected(
        run_evidence_validator(production_evidence),
        "built_platform must be linux/amd64",
    )


def test_validator_rejects_unhashable_service_and_stage(run_evidence_validator):
    result = run_evidence_validator(
        [{"service": [], "stage": "base"}, {"service": "incident_service", "stage": {}}]
    )
    assert_rejected(result, "'service' must be a string")
    assert "'stage' must be a string" in result.stderr


def test_validator_rejects_duplicate_records_in_complete_evidence(
    production_evidence, run_evidence_validator
):
    production_evidence.append(production_evidence[0].copy())
    assert_rejected(run_evidence_validator(production_evidence), "duplicate record")


def test_validator_rejects_top_level_python_version_as_nested_substitute(
    production_evidence, evidence_record, run_evidence_validator
):
    runtime = evidence_record(production_evidence, "incident_service", "runtime")
    runtime["python_version"] = runtime["runtime_verification"].pop("python_version")
    assert_rejected(
        run_evidence_validator(production_evidence),
        "runtime_verification.python_version",
    )


@pytest.mark.parametrize("reverse", [False, True])
def test_validator_rejects_critical_runtime_version_mismatch(
    production_evidence, evidence_record, run_evidence_validator, reverse
):
    evidence_record(production_evidence, "base_service", "critical_checks")[
        "critical_check"
    ]["python_version"] = previous_patch(BASE_PYTHON)
    if reverse:
        production_evidence.reverse()
    assert_rejected(
        run_evidence_validator(production_evidence),
        "critical_checks.python_version mismatch",
    )


def test_validator_rejects_consistently_rewritten_runtime_below_support_floor(
    production_evidence, evidence_record, run_evidence_validator
):
    runtime = evidence_record(production_evidence, "incident_service", "runtime")
    runtime["expected_python"] = "3.12.9"
    runtime["runtime_verification"]["python_version"] = "3.12.9"
    runtime["runtime_verification"]["python_full_version"] = "3.12.9 (test fixture)"
    runtime["runtime_verification"]["sys_version_info"] = [3, 12, 9]
    evidence_record(production_evidence, "incident_service", "critical_checks")[
        "critical_check"
    ]["python_version"] = "3.12.9"
    assert_rejected(
        run_evidence_validator(production_evidence), "below project support floor 3.13"
    )


def test_validator_rejects_consistently_rewritten_wrong_service_runtime(
    production_evidence, evidence_record, run_evidence_validator
):
    runtime = evidence_record(production_evidence, "anomaly_service", "runtime")
    runtime["expected_python"] = BASE_PYTHON
    runtime["runtime_verification"]["python_version"] = BASE_PYTHON
    runtime["runtime_verification"]["python_full_version"] = (
        f"{BASE_PYTHON} (test fixture)"
    )
    runtime["runtime_verification"]["sys_version_info"] = [
        int(part) for part in BASE_PYTHON.split(".")
    ]
    evidence_record(production_evidence, "anomaly_service", "critical_checks")[
        "critical_check"
    ]["python_version"] = BASE_PYTHON
    assert_rejected(
        run_evidence_validator(production_evidence),
        f"'expected_python' for service 'anomaly_service' must be {ANOMALY_PYTHON}",
    )


def test_validator_rejects_service_stage_mismatch_for_torch_provenance(
    production_evidence, evidence_record, run_evidence_validator
):
    evidence_record(production_evidence, "anomaly_service", "torch_provenance")[
        "service"
    ] = "payment_service"
    assert_rejected(
        run_evidence_validator(production_evidence),
        "stage 'torch_provenance' is not expected for service 'payment_service'",
    )


@pytest.mark.parametrize(
    ("field", "value"), [("package", []), ("wheel_url", True), ("sha256", 123)]
)
def test_validator_rejects_wrong_provenance_field_types(
    production_evidence, evidence_record, run_evidence_validator, field, value
):
    evidence_record(production_evidence, "anomaly_service", "torch_provenance")[
        "provenance"
    ][field] = value
    assert_rejected(run_evidence_validator(production_evidence), f"provenance.{field}")


def test_validator_rejects_non_object_json_record(run_evidence_validator):
    assert_rejected(run_evidence_validator([[]]), "not a JSON object")
