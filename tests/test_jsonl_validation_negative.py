"""Negative tests for JSONL evidence validation."""
import json
import subprocess
import tempfile
from pathlib import Path


def run_validator(jsonl_content):
    """Run the JSONL validator and return (returncode, stdout, stderr)."""
    with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.jsonl') as f:
        f.write(jsonl_content)
        evidence_file = f.name
    
    try:
        script = Path('scripts/ci/verify_service_images.sh').read_text()
        validator_start = script.find('# Validate JSONL evidence:')
        validator_code = script[validator_start:]
        
        test_script = f"""
#!/usr/bin/env bash
set -euo pipefail
export EVIDENCE_JSONL="{evidence_file}"
{validator_code}
"""
        result = subprocess.run(['bash', '-c', test_script], capture_output=True, text=True)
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
        '{"service": "incident_service", "stage": "base", "base_ref": "test", "base_digest": "sha256:' + 'a'*64 + '"}\n'
        '{"service": "incident_service", "stage": "base", "base_ref": "test2", "base_digest": "sha256:' + 'b'*64 + '"}\n'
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
    jsonl = '{"service": "incident_service", "stage": "base", "base_ref": "", "base_digest": "sha256:' + 'a'*64 + '"}\n'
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
    jsonl = '{"service": "incident_service", "stage": "base", "base_ref": "test", "base_digest": "md5:' + 'a'*32 + '"}\n'
    returncode, stdout, stderr = run_validator(jsonl)
    assert returncode != 0
    assert "invalid SHA256 format" in stderr
    
    # Non-hex characters
    jsonl = '{"service": "incident_service", "stage": "base", "base_ref": "test", "base_digest": "sha256:' + 'g'*64 + '"}\n'
    returncode, stdout, stderr = run_validator(jsonl)
    assert returncode != 0
    assert "invalid SHA256 format" in stderr


def test_validator_rejects_image_digest_inconsistency():
    """Test that validator rejects inconsistent image digests across stages."""
    built_digest = 'sha256:' + 'a'*64
    different_digest = 'sha256:' + 'b'*64
    
    jsonl = (
        f'{{"service": "incident_service", "stage": "built", "built_ref": "test", "built_digest": "{built_digest}", "built_platform": "linux/amd64"}}\n'
        f'{{"service": "incident_service", "stage": "runtime", "image_digest": "{different_digest}", "python_version": "3.15.3", "runtime_verification": "{{}}"}}\n'
    )
    returncode, stdout, stderr = run_validator(jsonl)
    assert returncode != 0
    assert "image_digest mismatch" in stderr


def test_validator_rejects_post_test_digest_mismatch():
    """Test that validator rejects post-test digest that differs from built digest."""
    built_digest = 'sha256:' + 'a'*64
    different_digest = 'sha256:' + 'b'*64
    
    jsonl = (
        f'{{"service": "incident_service", "stage": "built", "built_ref": "test", "built_digest": "{built_digest}", "built_platform": "linux/amd64"}}\n'
        f'{{"service": "incident_service", "stage": "in_image_tests", "image_digest": "{built_digest}", "test_requirements": "test.txt", "test_command": "pytest", "test_summary": "1 passed", "production_image_digest_after_tests": "{different_digest}"}}\n'
    )
    returncode, stdout, stderr = run_validator(jsonl)
    assert returncode != 0
    assert "post-test digest differs" in stderr


def test_validator_rejects_unverified_completion():
    """Test that validator rejects completion records with status != 'verified'."""
    jsonl = '{"service": "incident_service", "stage": "complete", "built_ref": "test", "built_digest": "sha256:' + 'a'*64 + '", "status": "failed"}\n'
    returncode, stdout, stderr = run_validator(jsonl)
    assert returncode != 0
    assert "completion status is not 'verified'" in stderr


def test_validator_rejects_missing_services():
    """Test that validator rejects when required services are missing."""
    # Only provide incident_service, missing the other three
    jsonl = '{"service": "incident_service", "stage": "base", "base_ref": "test", "base_digest": "sha256:' + 'a'*64 + '"}\n'
    returncode, stdout, stderr = run_validator(jsonl)
    assert returncode != 0
    assert "Missing evidence for services" in stderr


def test_validator_rejects_missing_stages():
    """Test that validator rejects when required stages are missing for a service."""
    # Provide all 4 services but only base stage for incident_service
    # Need to provide minimal required fields for each stage
    jsonl = (
        '{"service": "incident_service", "stage": "base", "base_ref": "test", "base_digest": "sha256:' + 'a'*64 + '"}\n'
        '{"service": "anomaly_service", "stage": "base", "base_ref": "test", "base_digest": "sha256:' + 'a'*64 + '"}\n'
        '{"service": "payment_service", "stage": "base", "base_ref": "test", "base_digest": "sha256:' + 'a'*64 + '"}\n'
        '{"service": "base_service", "stage": "base", "base_ref": "test", "base_digest": "sha256:' + 'a'*64 + '"}\n'
    )
    returncode, stdout, stderr = run_validator(jsonl)
    assert returncode != 0
    assert "missing stages" in stderr


def test_validator_rejects_anomaly_missing_torch_provenance():
    """Test that validator requires torch_provenance stage for anomaly_service."""
    # Provide all 4 services with all required stages, but omit torch_provenance for anomaly_service
    built_digest = 'sha256:' + 'a'*64
    
    # Create a helper function to generate records for a service
    def make_service_records(service, include_torch_provenance=False):
        records = [
            f'{{"service": "{service}", "stage": "base", "base_ref": "test", "base_digest": "{built_digest}"}}\n',
            f'{{"service": "{service}", "stage": "built", "built_ref": "test", "built_digest": "{built_digest}", "built_platform": "linux/amd64"}}\n',
            f'{{"service": "{service}", "stage": "runtime", "image_digest": "{built_digest}", "python_version": "3.15.3", "runtime_verification": "{{}}"}}\n',
            f'{{"service": "{service}", "stage": "pip_check", "image_digest": "{built_digest}", "pip_check": "ok"}}\n',
            f'{{"service": "{service}", "stage": "production_isolation", "image_digest": "{built_digest}", "isolation_report": "{{}}"}}\n',
            f'{{"service": "{service}", "stage": "critical_checks", "image_digest": "{built_digest}", "critical_check": "{{}}"}}\n',
            f'{{"service": "{service}", "stage": "in_image_tests", "image_digest": "{built_digest}", "test_requirements": "test.txt", "test_command": "pytest", "test_summary": "1 passed", "production_image_digest_after_tests": "{built_digest}"}}\n',
            f'{{"service": "{service}", "stage": "complete", "built_ref": "test", "built_digest": "{built_digest}", "status": "verified"}}\n',
        ]
        if include_torch_provenance:
            records.append(f'{{"service": "{service}", "stage": "torch_provenance", "image_digest": "{built_digest}", "provenance": "{{}}"}}\n')
        return ''.join(records)
    
    jsonl = (
        make_service_records('incident_service', include_torch_provenance=False) +
        make_service_records('anomaly_service', include_torch_provenance=False) +  # Missing torch_provenance
        make_service_records('payment_service', include_torch_provenance=False) +
        make_service_records('base_service', include_torch_provenance=False)
    )
    
    returncode, stdout, stderr = run_validator(jsonl)
    assert returncode != 0
    assert "torch_provenance" in stderr
