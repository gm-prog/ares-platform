#!/usr/bin/env bash
# Phase 0b runtime evidence gate.
#
# Builds all four service images from their digest-pinned base images, verifies
# the actual Python runtime and critical dependencies inside each built image,
# runs each service's tests inside an ephemeral test layer derived from the
# exact built image (test-only dependencies are not part of the production
# image), and binds every recorded result to the built image digest.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT_DIR"

PLATFORM="linux/amd64"
EVIDENCE_JSONL="${RUNNER_TEMP:-/tmp}/phase-0b-evidence.jsonl"
: > "$EVIDENCE_JSONL"

# Official multi-arch Python base images pinned by index digest. These exact
# references are repeated in the service Dockerfiles and asserted below.
# Each service has its own expected base-image reference for independent verification.
PY315_BASE_INCIDENT="python:3.15.3-slim-trixie@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a"
PY315_BASE_ANOMALY="python:3.15.3-slim-trixie@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a"
PY315_BASE_PAYMENT="python:3.15.3-slim-trixie@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a"
PY314_BASE_BASE="python:3.14.11-slim-trixie@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0"

record() {
  # Serialize one valid JSON object per evidence line using Python for reliable JSON handling.
  # Takes key=value pairs as separate arguments to avoid shell word-splitting issues.
  # Usage: record service=foo stage=bar key="value with spaces" nested='{"json":"data"}'
  python3 - "$EVIDENCE_JSONL" "$@" <<'PYRECORD'
import json
import sys

evidence_file = sys.argv[1]
args = sys.argv[2:]

obj = {}
for arg in args:
    if '=' not in arg:
        print(f"ERROR: record() argument must be key=value, got: {arg}", file=sys.stderr)
        sys.exit(1)
    key, _, value = arg.partition('=')
    # Try to parse value as JSON if it looks like JSON (starts with { or [)
    # Otherwise keep as string
    if value and (value.startswith('{') or value.startswith('[')):
        try:
            obj[key] = json.loads(value)
        except json.JSONDecodeError:
            obj[key] = value
    else:
        obj[key] = value

json_line = json.dumps(obj, separators=(',', ':'))
print(f"ARES_EVIDENCE {json_line}")
with open(evidence_file, 'a') as f:
    f.write(json_line + '\n')
PYRECORD
}

fail() {
  echo "ARES_EVIDENCE_FAIL $*" >&2
  exit 1
}

inspect_image() {
  docker image inspect --format "$2" "$1"
}

verify_dockerfile_base() {
  local service="$1" dockerfile="$2" expected_base="$3"
  local from_line image_ref
  from_line="$(grep -m1 '^FROM ' "$dockerfile")" || fail "$service: no FROM line in $dockerfile"
  image_ref="${from_line#FROM }"
  image_ref="${image_ref%% *}"
  [ "$image_ref" = "$expected_base" ] || fail "$service: Dockerfile base '$image_ref' does not match expected '$expected_base'"
  case "$image_ref" in
    *@sha256:*) ;;
    *) fail "$service: base image is not digest-pinned: $image_ref" ;;
  esac
  local base_digest="${image_ref##*@}"
  record "service=$service" "stage=base" "base_ref=$image_ref" "base_digest=$base_digest"
}

build_service() {
  local service="$1" image_ref="$2" dockerfile="$3" context="$4" expected_base="$5"
  verify_dockerfile_base "$service" "$dockerfile" "$expected_base"
  echo "== Building $service ($image_ref) =="
  docker build --pull --platform "$PLATFORM" -f "$dockerfile" -t "$image_ref" "$context"
  local built_digest platform
  built_digest="$(inspect_image "$image_ref" '{{.Id}}')"
  platform="$(inspect_image "$image_ref" '{{.Os}}/{{.Architecture}}')"
  [ "$platform" = "$PLATFORM" ] || fail "$service: built platform '$platform' != '$PLATFORM'"
  [ -n "$built_digest" ] || fail "$service: empty built image digest"
  record "service=$service" "stage=built" "built_ref=$image_ref" "built_digest=$built_digest" "built_platform=$platform"
}

verify_runtime_and_deps() {
  local service="$1" image_digest="$2" expected_python="$3"
  local runtime_report
  runtime_report="$(docker run --rm -i --platform "$PLATFORM" \
    -e SERVICE="$service" -e EXPECTED_PYTHON="$expected_python" \
    --entrypoint python "$image_digest" - <<'PY'
import json
import os
import platform
import sys

expected = os.environ["EXPECTED_PYTHON"]
actual = platform.python_version()
if actual != expected:
    raise SystemExit(f"python version {actual} != expected {expected}")
if sys.version_info < (3, 13):
    raise SystemExit(f"python {actual} is below the project support floor 3.13")
if platform.python_implementation() != "CPython":
    raise SystemExit(f"unexpected Python implementation: {platform.python_implementation()}")
print(json.dumps({
    "service": os.environ["SERVICE"],
    "python_version": actual,
    "python_full_version": sys.version.replace("\n", " "),
    "sys_version_info": list(sys.version_info[:3]),
    "implementation": platform.python_implementation(),
    "executable": sys.executable,
    "platform": platform.platform(),
}, sort_keys=True, separators=(",", ":")))
PY
)"
  [ -n "$runtime_report" ] || fail "$service: empty Python runtime report"
  record "service=$service" "stage=runtime" "image_digest=$image_digest" "expected_python=$expected_python" "runtime_verification=$runtime_report"

  local pip_check
  pip_check="$(docker run --rm --platform "$PLATFORM" --entrypoint python "$image_digest" -m pip check)"
  case "$pip_check" in
    *"No broken requirements found."*) ;;
    *) fail "$service: unexpected pip check output: $pip_check" ;;
  esac
  record "service=$service" "stage=pip_check" "image_digest=$image_digest" "pip_check=$pip_check"

  local isolation_report
  isolation_report="$(docker run --rm -i --platform "$PLATFORM" \
    -e SERVICE="$service" --entrypoint python "$image_digest" - <<'PY'
import importlib.util
import json
import os

service = os.environ["SERVICE"]
banned = ["pytest"]
if service in ("incident_service", "anomaly_service"):
    banned.append("httpx")
if service == "anomaly_service":
    banned.append("requests")
present = [name for name in banned if importlib.util.find_spec(name) is not None]
print(json.dumps({
    "checked_absent": banned,
    "unexpected_present": present,
}, sort_keys=True, separators=(",", ":")))
if present:
    raise SystemExit(f"test-only modules present in production image: {present}")
PY
)"
  [ -n "$isolation_report" ] || fail "$service: empty production isolation report"
  record "service=$service" "stage=production_isolation" "image_digest=$image_digest" "isolation_report=$isolation_report"
}

critical_check() {
  local service="$1" image_digest="$2"
  local report
  case "$service" in
    incident_service)
      report="$(docker run --rm -i --platform "$PLATFORM" --entrypoint python "$image_digest" - <<'PY'
import importlib.metadata as md
import json
import platform
import sqlite3

import fastapi
import pydantic
import uvicorn

from services.incident_service.main import app

# Raw SQLite connection diagnostic: verify baseline SQLite capabilities.
# Note: PRAGMA foreign_keys=0 is the default for raw sqlite3.connect() connections
# and does NOT reflect ARES application behavior. The ARES incident service
# explicitly enables foreign_keys in its _connect() context manager before any
# transaction. This diagnostic only verifies that SQLite supports these features.
con = sqlite3.connect(":memory:")
try:
    foreign_keys = con.execute("PRAGMA foreign_keys").fetchone()
    json_valid = con.execute("SELECT json_valid('{}')").fetchone()
    user_version = con.execute("PRAGMA user_version").fetchone()
finally:
    con.close()

# Raw connection default: foreign_keys=0 (not ARES behavior)
assert foreign_keys == (0,), foreign_keys
# JSON support available
assert json_valid == (1,), json_valid
# Empty database has user_version=0
assert user_version == (0,), user_version

print(json.dumps({
    "service": "incident_service",
    "python_version": platform.python_version(),
    "sqlite3_sqlite_version": sqlite3.sqlite_version,
    "sqlite3_sqlite_version_info": list(sqlite3.sqlite_version_info),
    "pragma_foreign_keys": list(foreign_keys),
    "json_valid_empty_object": json_valid[0],
    "pragma_user_version": user_version[0],
    "route_count": len(app.routes),
    "critical_deps": {
        "fastapi": md.version("fastapi"),
        "uvicorn": md.version("uvicorn"),
        "pydantic": md.version("pydantic"),
    },
}, sort_keys=True, separators=(",", ":")))
PY
)"
      ;;
    anomaly_service)
      report="$(docker run --rm -i --platform "$PLATFORM" --entrypoint python "$image_digest" - <<'PY'
import importlib.metadata as md
import json
import platform

import fastapi
import numpy
import pydantic
import torch
import uvicorn

from services.anomaly_service.main import app
from services.anomaly_service.model import MetricAutoencoder

cuda_related = sorted({
    (dist.metadata["Name"] or "").lower()
    for dist in md.distributions()
    if any(token in (dist.metadata["Name"] or "").lower() for token in ("nvidia", "cuda", "triton"))
})
assert torch.__version__.endswith("+cpu"), torch.__version__
assert md.version("torch").endswith("+cpu"), md.version("torch")
assert torch.version.cuda is None, torch.version.cuda
assert torch.cuda.is_available() is False
assert not cuda_related, cuda_related

model = MetricAutoencoder()
model.eval()
with torch.no_grad():
    output = model(torch.ones((1, 2), dtype=torch.float32))
assert tuple(output.shape) == (1, 2), tuple(output.shape)

print(json.dumps({
    "service": "anomaly_service",
    "python_version": platform.python_version(),
    "torch_version": torch.__version__,
    "torch_distribution_version": md.version("torch"),
    "torch_version_cuda": torch.version.cuda,
    "torch_cuda_is_available": torch.cuda.is_available(),
    "cuda_related_distributions": cuda_related,
    "model_output_shape": list(output.shape),
    "route_count": len(app.routes),
    "critical_deps": {
        "fastapi": md.version("fastapi"),
        "uvicorn": md.version("uvicorn"),
        "pydantic": md.version("pydantic"),
        "numpy": md.version("numpy"),
        "torch": md.version("torch"),
    },
}, sort_keys=True, separators=(",", ":")))
PY
)"
      ;;
    payment_service)
      report="$(docker run --rm -i --platform "$PLATFORM" --entrypoint python "$image_digest" - <<'PY'
import importlib.metadata as md
import json
import platform

import fastapi
import pydantic
import requests
import uvicorn

from services.payment_service.main import app

print(json.dumps({
    "service": "payment_service",
    "python_version": platform.python_version(),
    "route_count": len(app.routes),
    "critical_deps": {
        "fastapi": md.version("fastapi"),
        "uvicorn": md.version("uvicorn"),
        "pydantic": md.version("pydantic"),
        "requests": md.version("requests"),
    },
}, sort_keys=True, separators=(",", ":")))
PY
)"
      ;;
    base_service)
      report="$(docker run --rm -i --platform "$PLATFORM" --entrypoint python "$image_digest" - <<'PY'
import importlib.metadata as md
import json
import platform

import fastapi
import httpx
import prometheus_client
import prometheus_fastapi_instrumentator
import pydantic
import pythonjsonlogger
import uvicorn

import chaos
import main
import models
import telemetry

print(json.dumps({
    "service": "base_service",
    "python_version": platform.python_version(),
    "route_count": len(main.app.routes),
    "critical_deps": {
        "fastapi": md.version("fastapi"),
        "uvicorn": md.version("uvicorn"),
        "pydantic": md.version("pydantic"),
        "prometheus-client": md.version("prometheus-client"),
        "prometheus-fastapi-instrumentator": md.version("prometheus-fastapi-instrumentator"),
        "python-json-logger": md.version("python-json-logger"),
        "httpx": md.version("httpx"),
    },
}, sort_keys=True, separators=(",", ":")))
PY
)"
      ;;
    *)
      fail "unknown service: $service"
      ;;
  esac
  [ -n "$report" ] || fail "$service: empty critical check report"
  record "service=$service" "stage=critical_checks" "image_digest=$image_digest" "critical_check=$report"
}

run_image_tests() {
  local service="$1" prod_digest="$2" test_requirements="$3" test_command="$4"
  local host_test_file="$5" container_test_path="$6"

  local -a run_args=(
    --rm --platform "$PLATFORM"
    -w /app
    -v "$ROOT_DIR/$test_requirements:/tmp/ares-requirements-test.txt:ro"
  )
  local setup_command=""
  if [ -n "$host_test_file" ]; then
    run_args+=(-v "$ROOT_DIR/$host_test_file:/tmp/ares-test-file.py:ro")
    setup_command="cp /tmp/ares-test-file.py $container_test_path && "
  fi

  local output status
  set +e
  output="$(docker run "${run_args[@]}" "$prod_digest" sh -c \
    "${setup_command}python -m pip install --no-cache-dir --quiet --disable-pip-version-check --root-user-action=ignore -r /tmp/ares-requirements-test.txt && python -m pip check && $test_command" 2>&1)"
  status=$?
  set -e

  printf '%s\n' "$output"
  [ "$status" -eq 0 ] || fail "$service: in-image tests failed with exit code $status"

  local after_digest
  after_digest="$(inspect_image "$prod_digest" '{{.Id}}')"
  [ "$after_digest" = "$prod_digest" ] || fail "$service: built image digest changed during test run"

  local summary
  summary="$(printf '%s\n' "$output" | grep -E '[0-9]+ (passed|failed|error)' | tail -n 1 || true)"
  [ -n "$summary" ] || fail "$service: no pytest summary found in in-image test output"
  record "service=$service" "stage=in_image_tests" "image_digest=$prod_digest" "test_requirements=$test_requirements" "test_command=$test_command" "test_summary=$summary" "production_image_digest_after_tests=$after_digest"
}

torch_provenance_check() {
  local service="$1" image_digest="$2"
  local provenance
  provenance="$(docker run --rm -i --platform "$PLATFORM" --entrypoint cat "$image_digest" /app/torch_provenance.json 2>&1)"
  [ -n "$provenance" ] || fail "$service: torch provenance record not found in image"

  # Validate provenance record structure using environment variable to pass JSON
  local validation
  validation="$(PROVENANCE_JSON="$provenance" python3 - << 'PYVALIDATE'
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
        print(f'missing fields: {missing}')
        sys.exit(1)

    if p['package'] != 'torch':
        print(f'unexpected package: {p["package"]}')
        sys.exit(1)

    if p['version'] != '2.16.0+cpu':
        print(f'unexpected version: {p["version"]}')
        sys.exit(1)

    if p['verification_status'] != 'verified':
        print(f'unverified status: {p["verification_status"]}')
        sys.exit(1)

    # Validate URL origin (accept only download.pytorch.org or download-r2.pytorch.org with /whl/cpu/ path)
    wheel_url = p['wheel_url']
    parsed = urlparse(wheel_url)
    if parsed.scheme != 'https':
        print(f'non-HTTPS URL: {wheel_url}')
        sys.exit(1)
    if parsed.hostname not in ('download.pytorch.org', 'download-r2.pytorch.org'):
        print(f'unexpected origin host: {parsed.hostname}')
        sys.exit(1)
    if parsed.username or parsed.password:
        print(f'URL contains credentials')
        sys.exit(1)
    if parsed.port:
        print(f'URL contains non-standard port')
        sys.exit(1)
    if not parsed.path.startswith('/whl/cpu/'):
        print(f'URL path outside /whl/cpu/: {parsed.path}')
        sys.exit(1)

    # Validate SHA-256 is exactly 64 hexadecimal characters
    sha256 = p['sha256']
    if not re.match(r'^[a-f0-9]{64}$', sha256):
        print(f'invalid SHA-256: not 64 hex characters')
        sys.exit(1)

    print('valid')
except Exception as e:
    print(f'validation error: {e}')
    sys.exit(1)
PYVALIDATE
)"
  [ "$validation" = "valid" ] || fail "$service: torch provenance validation failed: $validation"

  record "service=$service" "stage=torch_provenance" "image_digest=$image_digest" "provenance=$provenance"
}



verify_service() {
  local service="$1" image_ref="$2" dockerfile="$3" context="$4" expected_python="$5" expected_base="$6"
  build_service "$service" "$image_ref" "$dockerfile" "$context" "$expected_base"
  local built_digest
  built_digest="$(inspect_image "$image_ref" '{{.Id}}')"

  verify_runtime_and_deps "$service" "$built_digest" "$expected_python"
  critical_check "$service" "$built_digest"

  # Extract torch provenance for anomaly_service
  if [ "$service" = "anomaly_service" ]; then
    torch_provenance_check "$service" "$built_digest"
  fi

  case "$service" in
    incident_service)
      run_image_tests incident_service "$built_digest" \
        services/incident_service/requirements-test.txt \
        "python -m pytest services/incident_service -q" \
        "" ""
      ;;
    anomaly_service)
      run_image_tests anomaly_service "$built_digest" \
        services/anomaly_service/requirements-test.txt \
        "python -m pytest services/anomaly_service -q" \
        "" ""
      ;;
    payment_service)
      run_image_tests payment_service "$built_digest" \
        services/payment_service/requirements-test.txt \
        "python -m pytest services/payment_service/test_payment.py -q" \
        services/payment_service/test_payment.py \
        /app/services/payment_service/test_payment.py
      ;;
    base_service)
      run_image_tests base_service "$built_digest" \
        services/base_service/requirements-test.txt \
        "python -m pytest test_chaos.py -q" \
        services/base_service/test_chaos.py \
        /app/test_chaos.py
      ;;
    *)
      fail "unknown service: $service"
      ;;
  esac

  record "service=$service" "stage=complete" "built_ref=$image_ref" "built_digest=$built_digest" "status=verified"
}

verify_service incident_service ares/incident-manager:ci services/incident_service/Dockerfile . 3.15.3 "$PY315_BASE_INCIDENT"
verify_service anomaly_service ares/anomaly-detector:ci services/anomaly_service/Dockerfile . 3.15.3 "$PY315_BASE_ANOMALY"
verify_service payment_service ares/payment-target:ci services/payment_service/Dockerfile . 3.15.3 "$PY315_BASE_PAYMENT"
verify_service base_service ares/base-service:ci services/base_service/Dockerfile services/base_service 3.14.11 "$PY314_BASE_BASE"

if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
  {
    echo "## Phase 0b runtime evidence"
    echo '```text'
    cat "$EVIDENCE_JSONL"
    echo '```'
  } >> "$GITHUB_STEP_SUMMARY"
fi

# Validate JSONL evidence: parse every record and check required fields
echo "Validating JSONL evidence format..."
export EVIDENCE_JSONL
python3 - <<'PYVALIDATE'
import json
import os
import sys
import re

evidence_file = os.environ["EVIDENCE_JSONL"]
required_services = {"incident_service", "anomaly_service", "payment_service", "base_service"}

# Service-specific required stages
base_stages = {"base", "built", "runtime", "pip_check", "production_isolation", "critical_checks", "in_image_tests", "complete"}
required_stages_by_service = {
    "incident_service": base_stages,
    "anomaly_service": base_stages | {"torch_provenance"},
    "payment_service": base_stages,
    "base_service": base_stages,
}

# Stage-specific required fields
stage_required_fields = {
    "base": ["service", "stage", "base_ref", "base_digest"],
    "built": ["service", "stage", "built_ref", "built_digest", "built_platform"],
    "runtime": ["service", "stage", "image_digest", "python_version", "runtime_verification"],
    "pip_check": ["service", "stage", "image_digest", "pip_check"],
    "production_isolation": ["service", "stage", "image_digest", "isolation_report"],
    "critical_checks": ["service", "stage", "image_digest", "critical_check"],
    "in_image_tests": ["service", "stage", "image_digest", "test_requirements", "test_command", "test_summary", "production_image_digest_after_tests"],
    "torch_provenance": ["service", "stage", "image_digest", "provenance"],
    "complete": ["service", "stage", "built_ref", "built_digest", "status"],
}

# SHA256 digest pattern
sha256_pattern = re.compile(r'^sha256:[a-f0-9]{64}$')

found_services = {}
found_records = {}  # (service, stage) -> record
built_digests = {}  # service -> built_digest
line_count = 0
errors = []

if not os.path.exists(evidence_file):
    print(f"ERROR: Evidence file not found: {evidence_file}", file=sys.stderr)
    sys.exit(1)

with open(evidence_file, 'r') as f:
    for line_num, line in enumerate(f, 1):
        line = line.strip()
        if not line:
            continue
        line_count += 1
        try:
            record = json.loads(line)
        except json.JSONDecodeError as e:
            errors.append(f"Line {line_num}: invalid JSON: {e}")
            continue
        
        if not isinstance(record, dict):
            errors.append(f"Line {line_num}: not a JSON object")
            continue
        
        # Check service field
        if "service" not in record:
            errors.append(f"Line {line_num}: missing 'service' field")
            continue
        service = record["service"]
        if service not in required_services:
            errors.append(f"Line {line_num}: unknown service '{service}'")
            continue
        
        # Check stage field
        if "stage" not in record:
            errors.append(f"Line {line_num}: missing 'stage' field")
            continue
        stage = record["stage"]
        if stage not in stage_required_fields:
            errors.append(f"Line {line_num}: unknown stage '{stage}'")
            continue
        
        # Check for duplicates
        key = (service, stage)
        if key in found_records:
            errors.append(f"Line {line_num}: duplicate record for service={service}, stage={stage}")
            continue
        found_records[key] = record
        
        if service not in found_services:
            found_services[service] = set()
        found_services[service].add(stage)
        
        # Check required fields for this stage
        required_fields = stage_required_fields[stage]
        for field in required_fields:
            if field not in record:
                errors.append(f"Line {line_num}: missing required field '{field}' for stage '{stage}'")
            elif not record[field] and record[field] != 0:  # Allow 0 but not empty/None
                errors.append(f"Line {line_num}: empty value for required field '{field}' in stage '{stage}'")
        
        # Validate SHA256 digests
        for field in ["base_digest", "built_digest", "image_digest", "production_image_digest_after_tests"]:
            if field in record and record[field]:
                if not sha256_pattern.match(str(record[field])):
                    errors.append(f"Line {line_num}: invalid SHA256 format for '{field}': {record[field]}")
        
        # Track built digest for consistency checking
        if stage == "built" and "built_digest" in record:
            built_digests[service] = record["built_digest"]
        
        # Check image digest consistency
        if stage in ["runtime", "pip_check", "production_isolation", "critical_checks", "in_image_tests"]:
            if "image_digest" in record and service in built_digests:
                if record["image_digest"] != built_digests[service]:
                    errors.append(f"Line {line_num}: image_digest mismatch in stage '{stage}': expected {built_digests[service]}, got {record['image_digest']}")
        
        # Check post-test digest equals built digest
        if stage == "in_image_tests" and "production_image_digest_after_tests" in record:
            if service in built_digests:
                if record["production_image_digest_after_tests"] != built_digests[service]:
                    errors.append(f"Line {line_num}: post-test digest differs from built digest for service '{service}'")
        
        # Check completion status
        if stage == "complete":
            if "status" in record and record["status"] != "verified":
                errors.append(f"Line {line_num}: completion status is not 'verified': {record['status']}")

if errors:
    print("JSONL validation errors:", file=sys.stderr)
    for error in errors:
        print(f"  {error}", file=sys.stderr)
    sys.exit(1)

# Check all required services are present
missing_services = required_services - set(found_services.keys())
if missing_services:
    print(f"ERROR: Missing evidence for services: {missing_services}", file=sys.stderr)
    sys.exit(1)

# Check all required stages are present for each service
for service in required_services:
    required = required_stages_by_service[service]
    missing_stages = required - found_services.get(service, set())
    if missing_stages:
        print(f"ERROR: Service {service} missing stages: {missing_stages}", file=sys.stderr)
        sys.exit(1)

print(f"JSONL validation passed: {line_count} records for {len(found_services)} services, all required stages present, all fields validated")
PYVALIDATE

echo "Phase 0b runtime evidence checks passed for all four service images."
