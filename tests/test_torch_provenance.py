"""Behavioral tests for PyTorch provenance verification."""
import json
import subprocess
import tempfile
from pathlib import Path


def test_provenance_accepts_valid_artifact():
    """Test that provenance verification accepts a valid official PyTorch artifact."""
    # Create a valid install report
    report = {
        "version": "1",
        "pip_version": "24.0",
        "install": [
            {
                "download_info": {
                    "url": "https://download.pytorch.org/whl/cpu/torch-2.16.0%2Bcpu-cp315-cp315-manylinux_2_28_x86_64.whl",
                    "archive_info": {
                        "hash": "sha256=" + "a" * 64
                    }
                },
                "is_direct": False,
                "requested": True,
                "metadata": {
                    "name": "torch",
                    "version": "2.16.0+cpu"
                }
            }
        ]
    }

    with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.json') as f:
        json.dump(report, f)
        report_file = f.name

    output_file = tempfile.mktemp(suffix='.json')

    try:
        result = subprocess.run(
            ['bash', 'scripts/verify_torch_provenance.sh', report_file, output_file],
            capture_output=True,
            text=True,
            timeout=10
        )

        assert result.returncode == 0, f"Verification failed: {result.stderr}"
        assert Path(output_file).exists(), "Output file not created"

        provenance = json.loads(Path(output_file).read_text())
        assert provenance['package'] == 'torch'
        assert provenance['version'] == '2.16.0+cpu'
        assert provenance['verification_status'] == 'verified'
        assert provenance['sha256'] == 'a' * 64
        assert provenance['python_tag'] == 'cp315'
        assert provenance['platform_tag'] == 'manylinux_2_28_x86_64'
        assert provenance['wheel_url'].startswith('https://download.pytorch.org/whl/cpu/')
    finally:
        Path(report_file).unlink(missing_ok=True)
        Path(output_file).unlink(missing_ok=True)


def test_provenance_rejects_incorrect_hash():
    """Test that provenance verification rejects artifacts with incorrect hash format."""
    report = {
        "version": "1",
        "install": [
            {
                "download_info": {
                    "url": "https://download.pytorch.org/whl/cpu/torch-2.16.0%2Bcpu-cp315-cp315-manylinux_2_28_x86_64.whl",
                    "archive_info": {
                        "hash": "md5=invalid_format"  # Wrong hash format
                    }
                },
                "metadata": {
                    "name": "torch",
                    "version": "2.16.0+cpu"
                }
            }
        ]
    }

    with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.json') as f:
        json.dump(report, f)
        report_file = f.name

    output_file = tempfile.mktemp(suffix='.json')

    try:
        result = subprocess.run(
            ['bash', 'scripts/verify_torch_provenance.sh', report_file, output_file],
            capture_output=True,
            text=True,
            timeout=10
        )

        assert result.returncode != 0, "Should reject incorrect hash format"
        assert "Unsupported hash format" in result.stderr
    finally:
        Path(report_file).unlink(missing_ok=True)
        Path(output_file).unlink(missing_ok=True)


def test_provenance_rejects_unexpected_origin():
    """Test that provenance verification rejects artifacts from non-official sources."""
    report = {
        "version": "1",
        "install": [
            {
                "download_info": {
                    "url": "https://example.com/torch-2.16.0%2Bcpu-cp315-cp315-manylinux_2_28_x86_64.whl",
                    "archive_info": {
                        "hash": "sha256=" + "a" * 64
                    }
                },
                "metadata": {
                    "name": "torch",
                    "version": "2.16.0+cpu"
                }
            }
        ]
    }

    with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.json') as f:
        json.dump(report, f)
        report_file = f.name

    output_file = tempfile.mktemp(suffix='.json')

    try:
        result = subprocess.run(
            ['bash', 'scripts/verify_torch_provenance.sh', report_file, output_file],
            capture_output=True,
            text=True,
            timeout=10
        )

        assert result.returncode != 0, "Should reject unexpected origin"
        assert "Unexpected wheel origin" in result.stderr
    finally:
        Path(report_file).unlink(missing_ok=True)
        Path(output_file).unlink(missing_ok=True)


def test_provenance_rejects_missing_metadata():
    """Test that provenance verification rejects artifacts with missing metadata."""
    report = {
        "version": "1",
        "install": [
            {
                "download_info": {
                    "url": "https://download.pytorch.org/whl/cpu/torch-2.16.0%2Bcpu-cp315-cp315-manylinux_2_28_x86_64.whl",
                    "archive_info": {
                        "hash": "sha256=" + "a" * 64
                    }
                }
                # Missing metadata field
            }
        ]
    }

    with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.json') as f:
        json.dump(report, f)
        report_file = f.name

    output_file = tempfile.mktemp(suffix='.json')

    try:
        result = subprocess.run(
            ['bash', 'scripts/verify_torch_provenance.sh', report_file, output_file],
            capture_output=True,
            text=True,
            timeout=10
        )

        assert result.returncode != 0, "Should reject missing metadata"
        assert "torch not found" in result.stderr
    finally:
        Path(report_file).unlink(missing_ok=True)
        Path(output_file).unlink(missing_ok=True)


def test_provenance_rejects_unsupported_version():
    """Test that provenance verification rejects unsupported PyTorch versions."""
    report = {
        "version": "1",
        "install": [
            {
                "download_info": {
                    "url": "https://download.pytorch.org/whl/cpu/torch-2.15.0%2Bcpu-cp315-cp315-manylinux_2_28_x86_64.whl",
                    "archive_info": {
                        "hash": "sha256=" + "a" * 64
                    }
                },
                "metadata": {
                    "name": "torch",
                    "version": "2.15.0+cpu"  # Wrong version
                }
            }
        ]
    }

    with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.json') as f:
        json.dump(report, f)
        report_file = f.name

    output_file = tempfile.mktemp(suffix='.json')

    try:
        result = subprocess.run(
            ['bash', 'scripts/verify_torch_provenance.sh', report_file, output_file],
            capture_output=True,
            text=True,
            timeout=10
        )

        assert result.returncode != 0, "Should reject unsupported version"
        assert "Unexpected torch version" in result.stderr
    finally:
        Path(report_file).unlink(missing_ok=True)
        Path(output_file).unlink(missing_ok=True)


def test_provenance_rejects_missing_url():
    """Test that provenance verification rejects artifacts with missing download URL."""
    report = {
        "version": "1",
        "install": [
            {
                "download_info": {
                    "archive_info": {
                        "hash": "sha256=" + "a" * 64
                    }
                },
                "metadata": {
                    "name": "torch",
                    "version": "2.16.0+cpu"
                }
            }
        ]
    }

    with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.json') as f:
        json.dump(report, f)
        report_file = f.name

    output_file = tempfile.mktemp(suffix='.json')

    try:
        result = subprocess.run(
            ['bash', 'scripts/verify_torch_provenance.sh', report_file, output_file],
            capture_output=True,
            text=True,
            timeout=10
        )

        assert result.returncode != 0, "Should reject missing URL"
        assert "Missing download URL" in result.stderr
    finally:
        Path(report_file).unlink(missing_ok=True)
        Path(output_file).unlink(missing_ok=True)


def test_provenance_rejects_missing_hash():
    """Test that provenance verification rejects artifacts with missing hash."""
    report = {
        "version": "1",
        "install": [
            {
                "download_info": {
                    "url": "https://download.pytorch.org/whl/cpu/torch-2.16.0%2Bcpu-cp315-cp315-manylinux_2_28_x86_64.whl",
                    "archive_info": {}
                },
                "metadata": {
                    "name": "torch",
                    "version": "2.16.0+cpu"
                }
            }
        ]
    }

    with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.json') as f:
        json.dump(report, f)
        report_file = f.name

    output_file = tempfile.mktemp(suffix='.json')

    try:
        result = subprocess.run(
            ['bash', 'scripts/verify_torch_provenance.sh', report_file, output_file],
            capture_output=True,
            text=True,
            timeout=10
        )

        assert result.returncode != 0, "Should reject missing hash"
        assert "Missing hash" in result.stderr
    finally:
        Path(report_file).unlink(missing_ok=True)
        Path(output_file).unlink(missing_ok=True)


def test_provenance_accepts_download_r2_url():
    """Test that provenance verification accepts download-r2.pytorch.org URLs (seen in CI run #149)."""
    # This is the actual URL format from CI run #149
    report = {
        "version": "1",
        "install": [
            {
                "download_info": {
                    "url": "https://download-r2.pytorch.org/whl/cpu/torch-2.16.0%2Bcpu-cp315-cp315-manylinux_2_28_x86_64.whl",
                    "archive_info": {
                        "hash": "sha256=" + "a" * 64
                    }
                },
                "metadata": {
                    "name": "torch",
                    "version": "2.16.0+cpu"
                }
            }
        ]
    }

    with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.json') as f:
        json.dump(report, f)
        report_file = f.name

    output_file = tempfile.mktemp(suffix='.json')

    try:
        result = subprocess.run(
            ['bash', 'scripts/verify_torch_provenance.sh', report_file, output_file],
            capture_output=True,
            text=True,
            timeout=10
        )

        assert result.returncode == 0, f"Verification failed: {result.stderr}"
        assert Path(output_file).exists(), "Output file not created"

        provenance = json.loads(Path(output_file).read_text())
        assert provenance['verification_status'] == 'verified'
        assert 'download-r2.pytorch.org' in provenance['wheel_url']
        assert 'manylinux_2_28_x86_64' in provenance['wheel_name']
    finally:
        Path(report_file).unlink(missing_ok=True)
        Path(output_file).unlink(missing_ok=True)


def test_provenance_rejects_unrelated_host():
    """Test that provenance verification rejects URLs from unrelated hosts."""
    report = {
        "version": "1",
        "install": [
            {
                "download_info": {
                    "url": "https://example.com/whl/cpu/torch-2.16.0%2Bcpu-cp315-cp315-manylinux_2_28_x86_64.whl",
                    "archive_info": {
                        "hash": "sha256=" + "a" * 64
                    }
                },
                "metadata": {
                    "name": "torch",
                    "version": "2.16.0+cpu"
                }
            }
        ]
    }

    with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.json') as f:
        json.dump(report, f)
        report_file = f.name

    output_file = tempfile.mktemp(suffix='.json')

    try:
        result = subprocess.run(
            ['bash', 'scripts/verify_torch_provenance.sh', report_file, output_file],
            capture_output=True,
            text=True,
            timeout=10
        )

        assert result.returncode != 0, "Should reject unrelated host"
        assert "Unexpected wheel origin host" in result.stderr
    finally:
        Path(report_file).unlink(missing_ok=True)
        Path(output_file).unlink(missing_ok=True)


def test_provenance_rejects_lookalike_domain():
    """Test that provenance verification rejects lookalike/suffix-spoofed domains."""
    report = {
        "version": "1",
        "install": [
            {
                "download_info": {
                    "url": "https://download.pytorch.org.evil.com/whl/cpu/torch-2.16.0%2Bcpu-cp315-cp315-manylinux_2_28_x86_64.whl",
                    "archive_info": {
                        "hash": "sha256=" + "a" * 64
                    }
                },
                "metadata": {
                    "name": "torch",
                    "version": "2.16.0+cpu"
                }
            }
        ]
    }

    with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.json') as f:
        json.dump(report, f)
        report_file = f.name

    output_file = tempfile.mktemp(suffix='.json')

    try:
        result = subprocess.run(
            ['bash', 'scripts/verify_torch_provenance.sh', report_file, output_file],
            capture_output=True,
            text=True,
            timeout=10
        )

        assert result.returncode != 0, "Should reject lookalike domain"
        assert "Unexpected wheel origin host" in result.stderr
    finally:
        Path(report_file).unlink(missing_ok=True)
        Path(output_file).unlink(missing_ok=True)


def test_provenance_rejects_non_https():
    """Test that provenance verification rejects non-HTTPS URLs."""
    report = {
        "version": "1",
        "install": [
            {
                "download_info": {
                    "url": "http://download.pytorch.org/whl/cpu/torch-2.16.0%2Bcpu-cp315-cp315-manylinux_2_28_x86_64.whl",
                    "archive_info": {
                        "hash": "sha256=" + "a" * 64
                    }
                },
                "metadata": {
                    "name": "torch",
                    "version": "2.16.0+cpu"
                }
            }
        ]
    }

    with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.json') as f:
        json.dump(report, f)
        report_file = f.name

    output_file = tempfile.mktemp(suffix='.json')

    try:
        result = subprocess.run(
            ['bash', 'scripts/verify_torch_provenance.sh', report_file, output_file],
            capture_output=True,
            text=True,
            timeout=10
        )

        assert result.returncode != 0, "Should reject non-HTTPS URL"
        assert "Non-HTTPS URL" in result.stderr
    finally:
        Path(report_file).unlink(missing_ok=True)
        Path(output_file).unlink(missing_ok=True)


def test_provenance_rejects_path_outside_whl_cpu():
    """Test that provenance verification rejects paths outside /whl/cpu/."""
    report = {
        "version": "1",
        "install": [
            {
                "download_info": {
                    "url": "https://download.pytorch.org/whl/gpu/torch-2.16.0%2Bcpu-cp315-cp315-manylinux_2_28_x86_64.whl",
                    "archive_info": {
                        "hash": "sha256=" + "a" * 64
                    }
                },
                "metadata": {
                    "name": "torch",
                    "version": "2.16.0+cpu"
                }
            }
        ]
    }

    with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.json') as f:
        json.dump(report, f)
        report_file = f.name

    output_file = tempfile.mktemp(suffix='.json')

    try:
        result = subprocess.run(
            ['bash', 'scripts/verify_torch_provenance.sh', report_file, output_file],
            capture_output=True,
            text=True,
            timeout=10
        )

        assert result.returncode != 0, "Should reject path outside /whl/cpu/"
        assert "URL path outside /whl/cpu/" in result.stderr
    finally:
        Path(report_file).unlink(missing_ok=True)
        Path(output_file).unlink(missing_ok=True)


def test_provenance_rejects_malformed_sha256():
    """Test that provenance verification rejects malformed SHA-256 hashes."""
    # Test short hash
    report = {
        "version": "1",
        "install": [
            {
                "download_info": {
                    "url": "https://download.pytorch.org/whl/cpu/torch-2.16.0%2Bcpu-cp315-cp315-manylinux_2_28_x86_64.whl",
                    "archive_info": {
                        "hash": "sha256=abc123"  # Too short
                    }
                },
                "metadata": {
                    "name": "torch",
                    "version": "2.16.0+cpu"
                }
            }
        ]
    }

    with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.json') as f:
        json.dump(report, f)
        report_file = f.name

    output_file = tempfile.mktemp(suffix='.json')

    try:
        result = subprocess.run(
            ['bash', 'scripts/verify_torch_provenance.sh', report_file, output_file],
            capture_output=True,
            text=True,
            timeout=10
        )

        assert result.returncode != 0, "Should reject short SHA-256"
        assert "Invalid SHA-256 hash" in result.stderr
    finally:
        Path(report_file).unlink(missing_ok=True)
        Path(output_file).unlink(missing_ok=True)


def test_provenance_rejects_non_hex_sha256():
    """Test that provenance verification rejects non-hexadecimal SHA-256 hashes."""
    report = {
        "version": "1",
        "install": [
            {
                "download_info": {
                    "url": "https://download.pytorch.org/whl/cpu/torch-2.16.0%2Bcpu-cp315-cp315-manylinux_2_28_x86_64.whl",
                    "archive_info": {
                        "hash": "sha256=" + "g" * 64  # 'g' is not hex
                    }
                },
                "metadata": {
                    "name": "torch",
                    "version": "2.16.0+cpu"
                }
            }
        ]
    }

    with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.json') as f:
        json.dump(report, f)
        report_file = f.name

    output_file = tempfile.mktemp(suffix='.json')

    try:
        result = subprocess.run(
            ['bash', 'scripts/verify_torch_provenance.sh', report_file, output_file],
            capture_output=True,
            text=True,
            timeout=10
        )

        assert result.returncode != 0, "Should reject non-hex SHA-256"
        assert "Invalid SHA-256 hash" in result.stderr
    finally:
        Path(report_file).unlink(missing_ok=True)
        Path(output_file).unlink(missing_ok=True)


def test_ci_validation_with_valid_json():
    """Test that the CI validation logic correctly processes valid JSON."""
    import os

    # Valid provenance JSON
    valid_provenance = json.dumps({
        'package': 'torch',
        'version': '2.16.0+cpu',
        'python_tag': 'cp315',
        'platform_tag': 'manylinux_2_28_x86_64',
        'wheel_name': 'torch-2.16.0+cpu-cp315-cp315-manylinux_2_28_x86_64.whl',
        'wheel_url': 'https://download-r2.pytorch.org/whl/cpu/torch-2.16.0%2Bcpu-cp315-cp315-manylinux_2_28_x86_64.whl',
        'sha256': 'a' * 64,
        'verification_status': 'verified'
    })

    # Test the validation logic
    test_script = f"""
#!/usr/bin/env bash
set -euo pipefail
PROVENANCE_JSON='{valid_provenance}' python3 - << 'PYVALIDATE'
import json, sys, os, re
from urllib.parse import urlparse

try:
    provenance_json = os.environ.get('PROVENANCE_JSON', '')
    if not provenance_json:
        print('missing PROVENANCE_JSON environment variable')
        sys.exit(1)

    p = json.loads(provenance_json)
    required = ['package', 'version', 'python_tag', 'platform_tag', 'wheel_name', 'wheel_url', 'sha256', 'verification_status']
    missing = [k for k in required if k not in p]
    if missing:
        print(f'missing fields: {{missing}}')
        sys.exit(1)

    if p['package'] != 'torch':
        print(f'unexpected package: {{p["package"]}}')
        sys.exit(1)

    if p['version'] != '2.16.0+cpu':
        print(f'unexpected version: {{p["version"]}}')
        sys.exit(1)

    if p['verification_status'] != 'verified':
        print(f'unverified status: {{p["verification_status"]}}')
        sys.exit(1)

    wheel_url = p['wheel_url']
    parsed = urlparse(wheel_url)
    if parsed.scheme != 'https':
        print(f'non-HTTPS URL: {{wheel_url}}')
        sys.exit(1)
    if parsed.hostname not in ('download.pytorch.org', 'download-r2.pytorch.org'):
        print(f'unexpected origin host: {{parsed.hostname}}')
        sys.exit(1)
    if parsed.username or parsed.password:
        print(f'URL contains credentials')
        sys.exit(1)
    if parsed.port:
        print(f'URL contains non-standard port')
        sys.exit(1)
    if not parsed.path.startswith('/whl/cpu/'):
        print(f'URL path outside /whl/cpu/: {{parsed.path}}')
        sys.exit(1)

    sha256 = p['sha256']
    if not re.match(r'^[a-f0-9]{{64}}$', sha256):
        print(f'invalid SHA-256: not 64 hex characters')
        sys.exit(1)

    print('valid')
except Exception as e:
    print(f'validation error: {{e}}')
    sys.exit(1)
PYVALIDATE
"""

    result = subprocess.run(['bash', '-c', test_script], capture_output=True, text=True)
    assert result.returncode == 0, f"Validation failed: {result.stderr}"
    assert result.stdout.strip() == 'valid'


def test_ci_validation_rejects_malformed_json():
    """Test that the CI validation logic rejects malformed JSON."""
    malformed_json = '{"package": "torch", "version": "2.16.0+cpu"'  # Missing closing brace

    test_script = f"""
#!/usr/bin/env bash
set -euo pipefail
PROVENANCE_JSON='{malformed_json}' python3 - << 'PYVALIDATE'
import json, sys, os
try:
    provenance_json = os.environ.get('PROVENANCE_JSON', '')
    if not provenance_json:
        print('missing PROVENANCE_JSON environment variable')
        sys.exit(1)
    p = json.loads(provenance_json)
    print('valid')
except Exception as e:
    print(f'validation error: {{e}}')
    sys.exit(1)
PYVALIDATE
"""

    result = subprocess.run(['bash', '-c', test_script], capture_output=True, text=True)
    assert result.returncode != 0, "Should reject malformed JSON"
    assert "validation error" in result.stdout or "validation error" in result.stderr
