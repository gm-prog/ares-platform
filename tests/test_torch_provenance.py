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
                    "url": "https://download.pytorch.org/whl/cpu/torch-2.16.0%2Bcpu-cp315-cp315-linux_x86_64.whl",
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
        assert provenance['platform_tag'] == 'linux_x86_64'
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
                    "url": "https://download.pytorch.org/whl/cpu/torch-2.16.0%2Bcpu-cp315-cp315-linux_x86_64.whl",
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
                    "url": "https://example.com/torch-2.16.0%2Bcpu-cp315-cp315-linux_x86_64.whl",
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
                    "url": "https://download.pytorch.org/whl/cpu/torch-2.16.0%2Bcpu-cp315-cp315-linux_x86_64.whl",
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
                    "url": "https://download.pytorch.org/whl/cpu/torch-2.15.0-cp315-cp315-linux_x86_64.whl",
                    "archive_info": {
                        "hash": "sha256=" + "a" * 64
                    }
                },
                "metadata": {
                    "name": "torch",
                    "version": "2.15.0"  # Wrong version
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
                    "url": "https://download.pytorch.org/whl/cpu/torch-2.16.0%2Bcpu-cp315-cp315-linux_x86_64.whl",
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
