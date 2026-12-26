"""Production-shaped Phase 0b evidence shared by the assurance tests."""

import copy
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "ci" / "verify_service_images.sh"
PYTHON_VERSIONS = json.loads(
    (ROOT / "scripts" / "ci" / "service_python_versions.json").read_text(
        encoding="utf-8"
    )
)
BASE_IMAGE_DIGESTS = {
    "incident_service": "sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a",
    "anomaly_service": "sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a",
    "payment_service": "sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a",
    "base_service": "sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0",
}
FULL_VERSION_SUFFIXES = {
    "incident_service": "(main, Dec 19 2026, 03:00:16) [GCC 14.2.0]",
    "anomaly_service": "(main, Dec 19 2026, 03:00:16) [GCC 14.2.0]",
    "payment_service": "(main, Dec 19 2026, 03:00:16) [GCC 14.2.0]",
    "base_service": "(main, Dec 19 2026, 03:01:15) [GCC 14.2.0]",
}


def base_image(service):
    version = PYTHON_VERSIONS[service]
    return f"python:{version}-slim-trixie@{BASE_IMAGE_DIGESTS[service]}"


def full_version(service):
    version = PYTHON_VERSIONS[service]
    return f"{version} {FULL_VERSION_SUFFIXES[service]}"


SERVICES = {
    "incident_service": {
        "ref": "ares/incident-manager:ci",
        "base": base_image("incident_service"),
        "digest": "sha256:6ea1da9436d6ea5f804ca3382b3331c9d4711d90757043c196210225f861b129",
        "python": PYTHON_VERSIONS["incident_service"],
        "full": full_version("incident_service"),
        "routes": 17,
        "deps": {"fastapi": "0.168.5", "uvicorn": "0.58.0", "pydantic": "2.14.4"},
        "absent": ["pytest", "httpx"],
        "command": "python -m pytest services/incident_service -q",
        "summary": "1110 passed, 1 warning in 7.48s",
    },
    "anomaly_service": {
        "ref": "ares/anomaly-detector:ci",
        "base": base_image("anomaly_service"),
        "digest": "sha256:a1e4eab92f2404d44cff7948dfee78332299503b92057a3475245eed9abfb137",
        "python": PYTHON_VERSIONS["anomaly_service"],
        "full": full_version("anomaly_service"),
        "routes": 7,
        "deps": {
            "fastapi": "0.168.5",
            "uvicorn": "0.58.0",
            "pydantic": "2.14.4",
            "numpy": "2.5.5",
            "torch": "2.16.0+cpu",
        },
        "absent": ["pytest", "httpx", "requests"],
        "command": "python -m pytest services/anomaly_service -q",
        "summary": "127 passed, 1 warning in 2.61s",
    },
    "payment_service": {
        "ref": "ares/payment-target:ci",
        "base": base_image("payment_service"),
        "digest": "sha256:9ed55b3d1ccd8f0d6b3c2ccc9313cb64c0f563b0c40333fd5542a7b26193fbbe",
        "python": PYTHON_VERSIONS["payment_service"],
        "full": full_version("payment_service"),
        "routes": 8,
        "deps": {
            "fastapi": "0.168.5",
            "uvicorn": "0.58.0",
            "pydantic": "2.14.4",
            "requests": "2.34.2",
        },
        "absent": ["httpx", "pytest"],
        "command": "python -m pytest services/payment_service/test_payment.py -q",
        "summary": "3 passed, 1 warning in 0.40s",
    },
    "base_service": {
        "ref": "ares/base-service:ci",
        "base": base_image("base_service"),
        "digest": "sha256:2e57c48c56d346baca5a9db8a2ca28d8a512bcd77403bd36ffc3e18e38487fa9",
        "python": PYTHON_VERSIONS["base_service"],
        "full": full_version("base_service"),
        "routes": 8,
        "deps": {
            "fastapi": "0.168.5",
            "uvicorn": "0.58.0",
            "pydantic": "2.14.4",
            "prometheus-client": "0.27.0",
            "prometheus-fastapi-instrumentator": "8.1.1",
            "python-json-logger": "4.2.0",
            "httpx": "0.29.0",
        },
        "absent": ["pytest"],
        "command": "python -m pytest test_chaos.py -q",
        "summary": "94 passed, 2 warnings in 0.80s",
    },
}
WHEEL = "torch-2.16.0+cpu-cp315-cp315-manylinux_2_28_x86_64.whl"
PROVENANCE = {
    "package": "torch",
    "version": "2.16.0+cpu",
    "python_tag": "cp315",
    "platform_tag": "manylinux_2_28_x86_64",
    "wheel_name": WHEEL,
    "wheel_url": "https://download-r2.pytorch.org/whl/cpu/torch-2.16.0%2Bcpu-cp315-cp315-manylinux_2_28_x86_64.whl",
    "sha256": "c04dcb9e8ec0660a8f71424c22969d3ac023a5f0e216d085aef4d4f80f139b9c",
    "verification_status": "verified",
}


def production_records():
    """Model the exact stages and nested shapes emitted by the CI shell script."""
    records = []
    for service, data in SERVICES.items():

        def record(stage, **fields):
            return {"service": service, "stage": stage, **fields}

        digest = data["digest"]
        python = data["python"]
        runtime = {
            "service": service,
            "python_version": python,
            "python_full_version": data["full"],
            "sys_version_info": [int(part) for part in python.split(".")],
            "implementation": "CPython",
            "executable": "/usr/local/bin/python",
            "platform": "Linux-7.0.0-1024-azure-x86_64-with-glibc2.41",
        }
        critical = {
            "service": service,
            "python_version": python,
            "route_count": data["routes"],
            "critical_deps": copy.deepcopy(data["deps"]),
        }
        if service == "incident_service":
            critical.update(
                {
                    "sqlite3_sqlite_version": "3.46.1",
                    "sqlite3_sqlite_version_info": [3, 46, 1],
                    "pragma_foreign_keys": [0],
                    "json_valid_empty_object": 1,
                    "pragma_user_version": 0,
                }
            )
        if service == "anomaly_service":
            critical.update(
                {
                    "torch_version": "2.16.0+cpu",
                    "torch_distribution_version": "2.16.0+cpu",
                    "torch_version_cuda": None,
                    "torch_cuda_is_available": False,
                    "cuda_related_distributions": [],
                    "model_output_shape": [1, 2],
                }
            )
        records.extend(
            [
                record(
                    "base",
                    base_ref=data["base"],
                    base_digest=data["base"].split("@", 1)[1],
                ),
                record(
                    "built",
                    built_ref=data["ref"],
                    built_digest=digest,
                    built_platform="linux/amd64",
                ),
                record(
                    "runtime",
                    image_digest=digest,
                    expected_python=python,
                    runtime_verification=runtime,
                ),
                record(
                    "pip_check",
                    image_digest=digest,
                    pip_check="No broken requirements found.",
                ),
                record(
                    "production_isolation",
                    image_digest=digest,
                    isolation_report={
                        "checked_absent": data["absent"][:],
                        "unexpected_present": [],
                    },
                ),
                record("critical_checks", image_digest=digest, critical_check=critical),
            ]
        )
        if service == "anomaly_service":
            records.append(
                record(
                    "torch_provenance",
                    image_digest=digest,
                    provenance=copy.deepcopy(PROVENANCE),
                )
            )
        records.extend(
            [
                record(
                    "in_image_tests",
                    image_digest=digest,
                    test_requirements=f"services/{service}/requirements-test.txt",
                    test_command=data["command"],
                    test_summary=data["summary"],
                    production_image_digest_after_tests=digest,
                ),
                record(
                    "complete",
                    built_ref=data["ref"],
                    built_digest=digest,
                    status="verified",
                ),
            ]
        )
    return records


@pytest.fixture
def production_evidence():
    return production_records()


@pytest.fixture
def evidence_record():
    def find(records, service, stage):
        return next(
            record
            for record in records
            if record["service"] == service and record["stage"] == stage
        )

    return find


@pytest.fixture
def run_evidence_validator(tmp_path):
    def run(records):
        evidence_file = tmp_path / "evidence.jsonl"
        if isinstance(records, str):
            evidence_file.write_text(records, encoding="utf-8")
        else:
            evidence_file.write_text(
                "".join(
                    json.dumps(record, separators=(",", ":")) + "\n"
                    for record in records
                ),
                encoding="utf-8",
            )
        script = SCRIPT.read_text(encoding="utf-8")
        marker = "python3 - <<'PYVALIDATE'\n"
        assert marker in script
        validator = script.split(marker, 1)[1].split("\nPYVALIDATE", 1)[0]
        return subprocess.run(
            [sys.executable, "-c", validator],
            cwd=ROOT,
            env={**os.environ, "EVIDENCE_JSONL": str(evidence_file)},
            capture_output=True,
            text=True,
        )

    return run


@pytest.fixture
def run_ci_provenance():
    def run(provenance):
        script = SCRIPT.read_text(encoding="utf-8")
        function = script.split("torch_provenance_check() {", 1)[1].split(
            "\nverify_service()", 1
        )[0]
        code = function.split("python3 - << 'PYVALIDATE'\n", 1)[1].split(
            "\nPYVALIDATE", 1
        )[0]
        value = provenance if isinstance(provenance, str) else json.dumps(provenance)
        return subprocess.run(
            ["bash", "-c", "python3 - <<'PYVALIDATE'\n" + code + "\nPYVALIDATE"],
            cwd=ROOT,
            env={**os.environ, "PROVENANCE_JSON": value},
            capture_output=True,
            text=True,
        )

    return run
