"""Behavioral tests for JSONL record() serialization."""
import json
import subprocess
import tempfile
from pathlib import Path


def extract_record_function():
    """Extract the record() function from verify_service_images.sh."""
    script = Path('scripts/ci/verify_service_images.sh').read_text()
    lines = script.split('\n')

    # Find the record function definition
    start_idx = None
    for i, line in enumerate(lines):
        if line.startswith('record() {'):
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
        if line.strip() == '}' and i > start_idx + 5:  # Skip early braces in heredoc
            end_idx = i + 1
            break

    if end_idx is None:
        raise ValueError("Could not find end of record() function")

    return '\n'.join(lines[start_idx:end_idx])


def test_jsonl_serialization_with_spaces():
    """Test that record() correctly handles values with spaces."""
    record_func = extract_record_function()

    with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.jsonl') as f:
        evidence_file = f.name

    test_script = f"""
#!/usr/bin/env bash
set -euo pipefail
EVIDENCE_JSONL="{evidence_file}"
{record_func}
record "service=test_service" "stage=test_stage" "message=value with spaces"
"""

    result = subprocess.run(['bash', '-c', test_script], capture_output=True, text=True)
    assert result.returncode == 0, f"record() failed: {result.stderr}"

    record = json.loads(Path(evidence_file).read_text())
    assert record['message'] == 'value with spaces'
    assert record['service'] == 'test_service'
    assert record['stage'] == 'test_stage'

    Path(evidence_file).unlink()


def test_jsonl_serialization_with_quotes():
    """Test that record() correctly handles values with quotes."""
    record_func = extract_record_function()

    with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.jsonl') as f:
        evidence_file = f.name

    test_script = f"""
#!/usr/bin/env bash
set -euo pipefail
EVIDENCE_JSONL="{evidence_file}"
{record_func}
record "service=test_service" "stage=test_stage" "message=value with \\"quotes\\""
"""

    result = subprocess.run(['bash', '-c', test_script], capture_output=True, text=True)
    assert result.returncode == 0, f"record() failed: {result.stderr}"

    record = json.loads(Path(evidence_file).read_text())
    assert 'quotes' in record['message']

    Path(evidence_file).unlink()


def test_jsonl_serialization_with_backslashes():
    """Test that record() correctly handles values with backslashes."""
    record_func = extract_record_function()

    with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.jsonl') as f:
        evidence_file = f.name

    test_script = f"""
#!/usr/bin/env bash
set -euo pipefail
EVIDENCE_JSONL="{evidence_file}"
{record_func}
record "service=test_service" "stage=test_stage" "message=path\\\\to\\\\file"
"""

    result = subprocess.run(['bash', '-c', test_script], capture_output=True, text=True)
    assert result.returncode == 0, f"record() failed: {result.stderr}"

    record = json.loads(Path(evidence_file).read_text())
    assert 'path' in record['message']

    Path(evidence_file).unlink()


def test_jsonl_serialization_with_nested_json():
    """Test that record() correctly handles nested JSON values."""
    record_func = extract_record_function()

    with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.jsonl') as f:
        evidence_file = f.name

    nested_json = '{"python_version": "3.15.3", "implementation": "CPython"}'
    test_script = f"""
#!/usr/bin/env bash
set -euo pipefail
EVIDENCE_JSONL="{evidence_file}"
{record_func}
NESTED='{nested_json}'
record "service=test_service" "stage=runtime" "runtime_verification=$NESTED"
"""

    result = subprocess.run(['bash', '-c', test_script], capture_output=True, text=True)
    assert result.returncode == 0, f"record() failed: {result.stderr}"

    record = json.loads(Path(evidence_file).read_text())
    # The nested JSON should be parsed into an object
    assert isinstance(record['runtime_verification'], dict)
    assert record['runtime_verification']['python_version'] == '3.15.3'

    Path(evidence_file).unlink()


def test_jsonl_validation_accepts_complete_record():
    """Test that the JSONL validator accepts a complete valid record."""
    script = Path('scripts/ci/verify_service_images.sh').read_text()
    validator_start = script.find('# Validate JSONL evidence:')
    validator_code = script[validator_start:]

    with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.jsonl') as f:
        evidence_file = f.name
        # Write minimal complete evidence for all services with all required fields
        built_digest = 'sha256:' + 'a'*64
        base_stages = ["base", "built", "runtime", "pip_check", "production_isolation",
                      "critical_checks", "in_image_tests", "complete"]
        services = ["incident_service", "anomaly_service", "payment_service", "base_service"]

        for service in services:
            f.write(f'{{"service": "{service}", "stage": "base", "base_ref": "test", "base_digest": "{built_digest}"}}\n')
            f.write(f'{{"service": "{service}", "stage": "built", "built_ref": "test", "built_digest": "{built_digest}", "built_platform": "linux/amd64"}}\n')
            f.write(f'{{"service": "{service}", "stage": "runtime", "image_digest": "{built_digest}", "python_version": "3.15.3", "runtime_verification": "{{}}"}}\n')
            f.write(f'{{"service": "{service}", "stage": "pip_check", "image_digest": "{built_digest}", "pip_check": "ok"}}\n')
            f.write(f'{{"service": "{service}", "stage": "production_isolation", "image_digest": "{built_digest}", "isolation_report": "{{}}"}}\n')
            f.write(f'{{"service": "{service}", "stage": "critical_checks", "image_digest": "{built_digest}", "critical_check": "{{}}"}}\n')
            f.write(f'{{"service": "{service}", "stage": "in_image_tests", "image_digest": "{built_digest}", "test_requirements": "test.txt", "test_command": "pytest", "test_summary": "1 passed", "production_image_digest_after_tests": "{built_digest}"}}\n')
            f.write(f'{{"service": "{service}", "stage": "complete", "built_ref": "test", "built_digest": "{built_digest}", "status": "verified"}}\n')
            # Add torch_provenance for anomaly_service
            if service == "anomaly_service":
                f.write(f'{{"service": "{service}", "stage": "torch_provenance", "image_digest": "{built_digest}", "provenance": "{{}}"}}\n')

    test_script = f"""
#!/usr/bin/env bash
set -euo pipefail
export EVIDENCE_JSONL="{evidence_file}"
{validator_code}
"""

    result = subprocess.run(['bash', '-c', test_script], capture_output=True, text=True)
    assert result.returncode == 0, f"Validator failed: {result.stderr}"

    Path(evidence_file).unlink()


def test_jsonl_validation_rejects_incomplete_record():
    """Test that the JSONL validator rejects incomplete evidence."""
    script = Path('scripts/ci/verify_service_images.sh').read_text()
    validator_start = script.find('# Validate JSONL evidence:')
    validator_code = script[validator_start:]

    with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.jsonl') as f:
        evidence_file = f.name
        # Write incomplete evidence (missing stages)
        f.write('{"service": "incident_service", "stage": "base"}\n')
        f.write('{"service": "anomaly_service", "stage": "base"}\n')

    test_script = f"""
#!/usr/bin/env bash
set -euo pipefail
export EVIDENCE_JSONL="{evidence_file}"
{validator_code}
"""

    result = subprocess.run(['bash', '-c', test_script], capture_output=True, text=True)
    assert result.returncode != 0, "Validator should reject incomplete evidence"

    Path(evidence_file).unlink()


def test_jsonl_validation_rejects_malformed_json():
    """Test that the JSONL validator rejects malformed JSON."""
    script = Path('scripts/ci/verify_service_images.sh').read_text()
    validator_start = script.find('# Validate JSONL evidence:')
    validator_code = script[validator_start:]

    with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.jsonl') as f:
        evidence_file = f.name
        f.write('NOT VALID JSON\n')

    test_script = f"""
#!/usr/bin/env bash
set -euo pipefail
export EVIDENCE_JSONL="{evidence_file}"
{validator_code}
"""

    result = subprocess.run(['bash', '-c', test_script], capture_output=True, text=True)
    assert result.returncode != 0, "Validator should reject malformed JSON"
    assert "invalid JSON" in result.stderr

    Path(evidence_file).unlink()


def test_jsonl_validation_rejects_truncated_record():
    """Test that the JSONL validator rejects truncated JSON records."""
    script = Path('scripts/ci/verify_service_images.sh').read_text()
    validator_start = script.find('# Validate JSONL evidence:')
    validator_code = script[validator_start:]

    with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.jsonl') as f:
        evidence_file = f.name
        f.write('{"service": "test_service", "stage": "base"\n')  # Missing closing brace

    test_script = f"""
#!/usr/bin/env bash
set -euo pipefail
export EVIDENCE_JSONL="{evidence_file}"
{validator_code}
"""

    result = subprocess.run(['bash', '-c', test_script], capture_output=True, text=True)
    assert result.returncode != 0, "Validator should reject truncated JSON"

    Path(evidence_file).unlink()


def test_jsonl_validation_requires_torch_provenance_for_anomaly():
    """Test that the validator requires torch_provenance stage for anomaly_service."""
    script = Path('scripts/ci/verify_service_images.sh').read_text()
    validator_start = script.find('# Validate JSONL evidence:')
    validator_code = script[validator_start:]

    with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.jsonl') as f:
        evidence_file = f.name
        # Write complete evidence for all services EXCEPT torch_provenance for anomaly
        built_digest = 'sha256:' + 'a'*64
        services = ["incident_service", "anomaly_service", "payment_service", "base_service"]

        for service in services:
            f.write(f'{{"service": "{service}", "stage": "base", "base_ref": "test", "base_digest": "{built_digest}"}}\n')
            f.write(f'{{"service": "{service}", "stage": "built", "built_ref": "test", "built_digest": "{built_digest}", "built_platform": "linux/amd64"}}\n')
            f.write(f'{{"service": "{service}", "stage": "runtime", "image_digest": "{built_digest}", "python_version": "3.15.3", "runtime_verification": "{{}}"}}\n')
            f.write(f'{{"service": "{service}", "stage": "pip_check", "image_digest": "{built_digest}", "pip_check": "ok"}}\n')
            f.write(f'{{"service": "{service}", "stage": "production_isolation", "image_digest": "{built_digest}", "isolation_report": "{{}}"}}\n')
            f.write(f'{{"service": "{service}", "stage": "critical_checks", "image_digest": "{built_digest}", "critical_check": "{{}}"}}\n')
            f.write(f'{{"service": "{service}", "stage": "in_image_tests", "image_digest": "{built_digest}", "test_requirements": "test.txt", "test_command": "pytest", "test_summary": "1 passed", "production_image_digest_after_tests": "{built_digest}"}}\n')
            f.write(f'{{"service": "{service}", "stage": "complete", "built_ref": "test", "built_digest": "{built_digest}", "status": "verified"}}\n')
        # Deliberately omit torch_provenance for anomaly_service

    test_script = f"""
#!/usr/bin/env bash
set -euo pipefail
export EVIDENCE_JSONL="{evidence_file}"
{validator_code}
"""

    result = subprocess.run(['bash', '-c', test_script], capture_output=True, text=True)
    assert result.returncode != 0, "Validator should require torch_provenance for anomaly_service"
    assert "torch_provenance" in result.stderr

    Path(evidence_file).unlink()
