"""Negative tests for PyTorch provenance validation."""

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest


def run_provenance_check(report_data):
    """Run the provenance verification script and return (returncode, stdout, stderr)."""
    with tempfile.NamedTemporaryFile(mode="w", delete=False, suffix=".json") as f:
        json.dump(report_data, f)
        report_file = f.name

    output_file = tempfile.mktemp(suffix=".json")
    bash = shutil.which("bash") or "bash"

    try:
        result = subprocess.run(
            [
                bash,
                "scripts/verify_torch_provenance.sh",
                Path(report_file).as_posix(),
                Path(output_file).as_posix(),
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        return result.returncode, result.stdout, result.stderr
    finally:
        Path(report_file).unlink(missing_ok=True)
        Path(output_file).unlink(missing_ok=True)


def test_provenance_rejects_url_with_query_string():
    """Test that provenance verification rejects URLs with query strings."""
    report = {
        "install": [
            {
                "metadata": {"name": "torch", "version": "2.16.0+cpu"},
                "download_info": {
                    "url": "https://download.pytorch.org/whl/cpu/torch-2.16.0+cpu-cp315-cp315-manylinux_2_28_x86_64.whl?signature=abc",
                    "archive_info": {"hash": "sha256=" + "a" * 64},
                },
            }
        ]
    }
    returncode, stdout, stderr = run_provenance_check(report)
    assert returncode != 0
    assert "query string or fragment" in stderr


def test_provenance_rejects_url_with_fragment():
    """Test that provenance verification rejects URLs with fragments."""
    report = {
        "install": [
            {
                "metadata": {"name": "torch", "version": "2.16.0+cpu"},
                "download_info": {
                    "url": "https://download.pytorch.org/whl/cpu/torch-2.16.0+cpu-cp315-cp315-manylinux_2_28_x86_64.whl#sha256=abc",
                    "archive_info": {"hash": "sha256=" + "a" * 64},
                },
            }
        ]
    }
    returncode, stdout, stderr = run_provenance_check(report)
    assert returncode != 0
    assert "query string or fragment" in stderr


def test_provenance_rejects_malformed_wheel_filename():
    """Test that provenance verification rejects malformed wheel filenames."""
    report = {
        "install": [
            {
                "metadata": {"name": "torch", "version": "2.16.0+cpu"},
                "download_info": {
                    "url": "https://download.pytorch.org/whl/cpu/not-a-wheel.txt",
                    "archive_info": {"hash": "sha256=" + "a" * 64},
                },
            }
        ]
    }
    returncode, stdout, stderr = run_provenance_check(report)
    assert returncode != 0
    assert "does not match expected format" in stderr


def test_provenance_rejects_wrong_version_in_filename():
    """Test that provenance verification rejects version mismatch in filename."""
    report = {
        "install": [
            {
                "metadata": {"name": "torch", "version": "2.16.0+cpu"},
                "download_info": {
                    "url": "https://download.pytorch.org/whl/cpu/torch-2.15.0+cpu-cp315-cp315-manylinux_2_28_x86_64.whl",
                    "archive_info": {"hash": "sha256=" + "a" * 64},
                },
            }
        ]
    }
    returncode, stdout, stderr = run_provenance_check(report)
    assert returncode != 0
    assert "does not match metadata version" in stderr


def test_provenance_rejects_wrong_python_tag():
    """Test that provenance verification rejects wrong Python tag."""
    report = {
        "install": [
            {
                "metadata": {"name": "torch", "version": "2.16.0+cpu"},
                "download_info": {
                    "url": "https://download.pytorch.org/whl/cpu/torch-2.16.0+cpu-cp314-cp314-manylinux_2_28_x86_64.whl",
                    "archive_info": {"hash": "sha256=" + "a" * 64},
                },
            }
        ]
    }
    returncode, stdout, stderr = run_provenance_check(report)
    assert returncode != 0
    assert "Unexpected Python tag" in stderr


def test_provenance_rejects_abi_python_mismatch():
    """Test that provenance verification rejects ABI/Python tag mismatch."""
    report = {
        "install": [
            {
                "metadata": {"name": "torch", "version": "2.16.0+cpu"},
                "download_info": {
                    "url": "https://download.pytorch.org/whl/cpu/torch-2.16.0+cpu-cp315-cp314-manylinux_2_28_x86_64.whl",
                    "archive_info": {"hash": "sha256=" + "a" * 64},
                },
            }
        ]
    }
    returncode, stdout, stderr = run_provenance_check(report)
    assert returncode != 0
    assert "ABI tag" in stderr and "does not match Python tag" in stderr


def test_provenance_rejects_non_manylinux_platform():
    """Test that provenance verification rejects non-manylinux platform tags."""
    report = {
        "install": [
            {
                "metadata": {"name": "torch", "version": "2.16.0+cpu"},
                "download_info": {
                    "url": "https://download.pytorch.org/whl/cpu/torch-2.16.0+cpu-cp315-cp315-win_amd64.whl",
                    "archive_info": {"hash": "sha256=" + "a" * 64},
                },
            }
        ]
    }
    returncode, stdout, stderr = run_provenance_check(report)
    assert returncode != 0
    assert "Unexpected platform tag" in stderr


def test_provenance_rejects_aarch64_wheel_for_amd64_target():
    """A manylinux ARM wheel must not be accepted for the linux/amd64 image."""
    report = {
        "install": [
            {
                "metadata": {"name": "torch", "version": "2.16.0+cpu"},
                "download_info": {
                    "url": "https://download.pytorch.org/whl/cpu/torch-2.16.0+cpu-cp315-cp315-manylinux_2_28_aarch64.whl",
                    "archive_info": {"hash": "sha256=" + "a" * 64},
                },
            }
        ]
    }
    returncode, stdout, stderr = run_provenance_check(report)
    assert returncode != 0
    assert "Unexpected platform tag" in stderr
    assert "linux/amd64" in stderr


def test_provenance_rejects_url_path_mismatch():
    """Test that provenance verification rejects URL path that doesn't match filename."""
    report = {
        "install": [
            {
                "metadata": {"name": "torch", "version": "2.16.0+cpu"},
                "download_info": {
                    "url": "https://download.pytorch.org/whl/cpu/wrong-name.whl",
                    "archive_info": {"hash": "sha256=" + "a" * 64},
                },
            }
        ]
    }
    returncode, stdout, stderr = run_provenance_check(report)
    assert returncode != 0
    # This will fail on wheel format validation first
    assert (
        "does not match expected format" in stderr
        or "does not match wheel filename" in stderr
    )


@pytest.mark.parametrize(
    ("url", "expected_error"),
    [
        (
            "https://download.pytorch.org/whl/cpu/invalid.whl?signature=CANARY_QUERY_SECRET",
            "URL contains query string or fragment",
        ),
        (
            "https://alice:CANARY_PASSWORD@download.pytorch.org/whl/cpu/invalid.whl",
            "URL contains credentials",
        ),
        (
            "http://download.pytorch.org/whl/cpu/invalid.whl#CANARY_FRAGMENT_SECRET",
            "URL contains query string or fragment",
        ),
        (
            "https://download.pytorch.org:8443/whl/cpu/invalid.whl",
            "URL contains non-standard port",
        ),
        (
            "https://download.pytorch.org/whl/private/CANARY_PATH_SECRET.whl",
            "URL path outside /whl/cpu/",
        ),
        (
            "https://download.pytorch.org:CANARY_PORT/whl/cpu/invalid.whl",
            "Failed to parse URL",
        ),
    ],
)
def test_provenance_rejection_never_leaks_url_secrets(url, expected_error):
    report = {
        "install": [
            {
                "metadata": {"name": "torch", "version": "2.16.0+cpu"},
                "download_info": {
                    "url": url,
                    "archive_info": {"hash": "sha256=" + "a" * 64},
                },
            }
        ],
    }
    returncode, stdout, stderr = run_provenance_check(report)
    assert returncode != 0
    assert expected_error in stderr
    secret_tokens = (
        "CANARY_QUERY_SECRET",
        "CANARY_PASSWORD",
        "alice",
        "CANARY_FRAGMENT_SECRET",
        "CANARY_PATH_SECRET",
        "CANARY_PORT",
        "signature=",
    )
    for stream in (stdout, stderr):
        assert url not in stream
        assert "https://" not in stream
        assert "http://" not in stream
        for secret in secret_tokens:
            assert secret not in stream


def test_provenance_rejects_cuda_wheel():
    """Test that provenance verification rejects CUDA wheels (non-CPU)."""
    report = {
        "install": [
            {
                "metadata": {"name": "torch", "version": "2.16.0"},  # No +cpu
                "download_info": {
                    "url": "https://download.pytorch.org/whl/cu121/torch-2.16.0-cp315-cp315-linux_x86_64.whl",
                    "archive_info": {"hash": "sha256=" + "a" * 64},
                },
            }
        ]
    }
    returncode, stdout, stderr = run_provenance_check(report)
    assert returncode != 0
    # Should fail on version check or path check
    assert (
        "Unexpected torch version" in stderr or "URL path outside /whl/cpu/" in stderr
    )


def test_provenance_rejects_invalid_wheel_name_structure():
    """Test that provenance verification rejects wheels with invalid structure."""
    report = {
        "install": [
            {
                "metadata": {"name": "torch", "version": "2.16.0+cpu"},
                "download_info": {
                    "url": "https://download.pytorch.org/whl/cpu/torch-2.16.0+cpu.whl",  # Missing tags
                    "archive_info": {"hash": "sha256=" + "a" * 64},
                },
            }
        ]
    }
    returncode, stdout, stderr = run_provenance_check(report)
    assert returncode != 0
    assert "does not match expected format" in stderr
