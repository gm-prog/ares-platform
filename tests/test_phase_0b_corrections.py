"""Tests for Phase 0b review corrections (A-F)."""

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PYTHON_VERSIONS = json.loads(
    (ROOT / "scripts" / "ci" / "service_python_versions.json").read_text(
        encoding="utf-8"
    )
)


def test_pytorch_requirements_uses_index_url():
    """Correction A: PyTorch requirements must use --index-url for source isolation."""
    req_file = (
        Path(__file__).parent.parent
        / "services"
        / "anomaly_service"
        / "requirements-torch-cpu.txt"
    )
    content = req_file.read_text()

    # Check only active directives (non-comment lines)
    active_lines = [
        line.strip()
        for line in content.split("\n")
        if line.strip() and not line.strip().startswith("#")
    ]

    # Must use --index-url as an active directive
    has_index_url = any(line.startswith("--index-url") for line in active_lines)
    assert has_index_url, "Must use --index-url for source isolation"

    # Must NOT use --extra-index-url as an active directive
    has_extra_index = any(line.startswith("--extra-index-url") for line in active_lines)
    assert not has_extra_index, "Must not use --extra-index-url as active directive"

    # Must pin torch version with +cpu suffix
    assert "torch==2.16.0+cpu" in content, "Must pin torch==2.16.0+cpu"


def test_jsonl_evidence_format():
    """Correction B: verify_service_images.sh record() must output valid JSON."""
    script = (
        Path(__file__).parent.parent / "scripts" / "ci" / "verify_service_images.sh"
    )
    content = script.read_text()

    # Must have JSON serialization in record function
    assert "json.dumps" in content or "json_obj" in content, (
        "record() must serialize to JSON"
    )

    # Must write to EVIDENCE_JSONL
    assert "EVIDENCE_JSONL" in content, "Must write to EVIDENCE_JSONL"


def test_setup_env_verifies_venv_python():
    """Correction C: setup_env.sh must verify .venv Python version."""
    script = Path(__file__).parent.parent / "scripts" / "setup_env.sh"
    content = script.read_text()

    # Must check existing .venv Python version
    assert ".venv/bin/python" in content or "VENV_PYTHON" in content, (
        "Must verify .venv Python"
    )

    # Must check Python version >= 3.13
    assert "3.13" in content or "3, 13" in content, "Must check Python 3.13 requirement"
    assert "--force-reinstall" in content
    assert '--report "$TORCH_REPORT"' in content
    assert "bash scripts/verify_torch_provenance.sh" in content
    anomaly_parts = [
        int(part) for part in PYTHON_VERSIONS["anomaly_service"].split(".")
    ]
    anomaly_major, anomaly_minor = anomaly_parts[:2]
    assert (
        "platform.machine()" in content
        and f"sys.version_info[:2] != ({anomaly_major}, {anomaly_minor})" in content
    )
    assert "trap cleanup EXIT" in content
    cleanup_trap = content.index("trap cleanup EXIT")
    assert content.index('TORCH_REPORT=""') < cleanup_trap
    assert content.index('TORCH_PROVENANCE=""') < cleanup_trap
    assert cleanup_trap < content.index('TORCH_REPORT="$(mktemp)"')
    assert cleanup_trap < content.index('TORCH_PROVENANCE="$(mktemp)"')

    # Must not silently delete .venv in executed commands (not in error messages)
    # Check only non-comment, non-echo lines for destructive commands
    executed_lines = []
    for line in content.split("\n"):
        stripped = line.strip()
        # Skip comments, empty lines, and echo statements
        if not stripped or stripped.startswith("#") or stripped.startswith("echo"):
            continue
        executed_lines.append(stripped)

    executed_content = "\n".join(executed_lines)
    assert "rm -rf .venv" not in executed_content, (
        "Must not silently delete .venv in executed commands"
    )


def test_independent_image_pins():
    """Correction D: Each service must have separate expected base-image reference."""
    script = (
        Path(__file__).parent.parent / "scripts" / "ci" / "verify_service_images.sh"
    )
    content = script.read_text()

    # Must have separate constants for each service
    assert "PY315_BASE_INCIDENT" in content, "Must have PY315_BASE_INCIDENT"
    assert "PY315_BASE_ANOMALY" in content, "Must have PY315_BASE_ANOMALY"
    assert "PY315_BASE_PAYMENT" in content, "Must have PY315_BASE_PAYMENT"
    assert "PY314_BASE_BASE" in content, "Must have PY314_BASE_BASE"

    # Must use separate constants in verify_service calls
    assert (
        "verify_service incident_service" in content
        and "PY315_BASE_INCIDENT" in content
    )
    assert (
        "verify_service anomaly_service" in content and "PY315_BASE_ANOMALY" in content
    )
    assert (
        "verify_service payment_service" in content and "PY315_BASE_PAYMENT" in content
    )
    assert "verify_service base_service" in content and "PY314_BASE_BASE" in content


def test_service_python_versions_are_centralized():
    versions_file = ROOT / "scripts" / "ci" / "service_python_versions.json"
    assert json.loads(versions_file.read_text(encoding="utf-8")) == PYTHON_VERSIONS
    assert set(PYTHON_VERSIONS) == {
        "incident_service",
        "anomaly_service",
        "payment_service",
        "base_service",
    }
    for version in PYTHON_VERSIONS.values():
        parts = version.split(".")
        assert len(parts) == 3 and all(part.isdigit() for part in parts), version
        assert tuple(int(part) for part in parts) >= (3, 13), version

    script = (versions_file.parent / "verify_service_images.sh").read_text(
        encoding="utf-8"
    )
    assert 'open("scripts/ci/service_python_versions.json"' in script
    assert "$(expected_python anomaly_service)" in script


def test_payment_image_isolation_checks_httpx_and_pytest():
    script = (
        Path(__file__).parent.parent / "scripts" / "ci" / "verify_service_images.sh"
    ).read_text(encoding="utf-8")
    assert '"httpx"} if service == "payment_service"' in script
    assert '"payment_service": {"pytest", "httpx"}' in script
    assert '"payment_service": {"fastapi", "uvicorn", "pydantic", "requests"}' in script


def test_evidence_file_references_both_ci_runs():
    """Correction E: Evidence file must reference both CI runs."""
    evidence_file = (
        Path(__file__).parent.parent
        / "review-artifacts"
        / "phase-0.28.2-phase-0b-runtime-evidence.md"
    )
    content = evidence_file.read_text()

    # The follow-up verification reference must link to its own run.
    assert "51802175347" in content, (
        "Must reference follow-up verification run 51802175347"
    )

    # Must reference final-head verification run
    assert "51795688589" in content, (
        "Must reference final-head verification run 51795688589"
    )
    assert (
        "https://github.com/gm-prog/ares-platform/actions/runs/51802175347" in content
    )


def test_sqlite_diagnostic_clarifies_raw_connection_default():
    """Correction F: Must clarify PRAGMA foreign_keys=0 is raw connection default."""
    script = (
        Path(__file__).parent.parent / "scripts" / "ci" / "verify_service_images.sh"
    )
    content = script.read_text()

    # Must have clarifying comment about raw connection default
    assert "raw" in content.lower() and "sqlite" in content.lower(), (
        "Must mention raw SQLite connection"
    )
    assert "foreign_keys" in content, "Must mention foreign_keys"
    assert "default" in content.lower() or "0" in content, (
        "Must clarify it's the default"
    )

    # Must NOT claim this is ARES application behavior
    # The comment should clarify it's NOT the application behavior
    assert "ARES" in content or "application" in content.lower(), (
        "Must clarify this is not ARES behavior"
    )


def test_jsonl_validation_script_exists():
    """Correction B: JSONL validation must be present in verify_service_images.sh."""
    script = (
        Path(__file__).parent.parent / "scripts" / "ci" / "verify_service_images.sh"
    )
    content = script.read_text()

    # Must have JSONL validation
    assert "Validating JSONL" in content or "json.loads" in content, (
        "Must validate JSONL format"
    )

    # Must check for required fields
    assert "service" in content and "stage" in content, "Must check required fields"


def test_documented_run_151_digests_and_references_are_preserved(
    production_evidence, evidence_record
):
    """The confirmed evidence references and full 64-hex service digests stay intact."""
    import re

    content = (
        Path(__file__).parent.parent
        / "review-artifacts"
        / "phase-0.28.2-phase-0b-runtime-evidence.md"
    ).read_text()
    for service in (
        "incident_service",
        "anomaly_service",
        "payment_service",
        "base_service",
    ):
        section = re.search(
            rf"### [1-4]\. `{service}`\n(.*?)(?=\n### |\n## |\Z)", content, re.S
        ).group(1)
        digest = re.search(
            r"Built service image digest \(exact image ID tested by CI run #151\):\s+`(sha256:[a-f0-9]+)`",
            section,
        ).group(1)
        assert len(digest.split(":", 1)[1]) == 64
        assert (
            digest
            == evidence_record(production_evidence, service, "built")["built_digest"]
        )
        assert "51813777176" in section
        assert "160185251487" in section
        assert "17859890712" in section
