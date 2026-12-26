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
EXPECTED_PYTHON_VERSIONS="scripts/ci/service_python_versions.json"
expected_python() {
  python3 - "$EXPECTED_PYTHON_VERSIONS" "$1" <<'PYPYTHON'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as versions_file:
    print(json.load(versions_file)[sys.argv[2]])
PYPYTHON
}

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
banned = {"pytest", "httpx"} if service == "payment_service" else {"pytest"}
if service in ("incident_service", "anomaly_service"):
    banned.add("httpx")
if service == "anomaly_service":
    banned.add("requests")
banned = sorted(banned)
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
    if not isinstance(p, dict):
        print('provenance must be an object')
        sys.exit(1)
    required = ['package', 'version', 'python_tag', 'platform_tag', 'wheel_name', 'wheel_url', 'sha256', 'verification_status']
    missing = [k for k in required if k not in p]
    if missing:
        print(f'missing fields: {missing}')
        sys.exit(1)
    for field in required:
        if not isinstance(p[field], str) or not p[field].strip():
            print(f'{field} must be a non-empty string')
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

    if p['python_tag'] != 'cp315':
        print(f'unexpected Python tag: {p["python_tag"]}')
        sys.exit(1)
    if not re.fullmatch(r'manylinux_[0-9]+_[0-9]+_x86_64', p['platform_tag']):
        print(f'unexpected platform tag: {p["platform_tag"]} (expected manylinux_*_x86_64 for linux/amd64)')
        sys.exit(1)
    wheel = re.fullmatch(r'torch-2\.16\.0\+cpu-cp315-cp315-(manylinux_[0-9]+_[0-9]+_x86_64)\.whl', p['wheel_name'])
    if not wheel or wheel.group(1) != p['platform_tag']:
        print(f'wheel filename does not match the approved CPU platform: {p["wheel_name"]}')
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
    from urllib.parse import unquote
    if unquote(parsed.path) != f'/whl/cpu/{p["wheel_name"]}':
        print(f'URL path does not match wheel filename: {parsed.path}')
        sys.exit(1)
    if parsed.query or parsed.fragment:
        print('URL contains query string or fragment')
        sys.exit(1)

    # Validate SHA-256 is exactly 64 hexadecimal characters
    sha256 = p['sha256']
    if not re.fullmatch(r'[a-f0-9]{64}', sha256):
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

verify_service incident_service ares/incident-manager:ci services/incident_service/Dockerfile . \
  "$(expected_python incident_service)" "$PY315_BASE_INCIDENT"
verify_service anomaly_service ares/anomaly-detector:ci services/anomaly_service/Dockerfile . \
  "$(expected_python anomaly_service)" "$PY315_BASE_ANOMALY"
verify_service payment_service ares/payment-target:ci services/payment_service/Dockerfile . \
  "$(expected_python payment_service)" "$PY315_BASE_PAYMENT"
verify_service base_service ares/base-service:ci services/base_service/Dockerfile services/base_service \
  "$(expected_python base_service)" "$PY314_BASE_BASE"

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
import re
import sys
from urllib.parse import unquote, urlparse

evidence_file = os.environ["EVIDENCE_JSONL"]
required_services = {"incident_service", "anomaly_service", "payment_service", "base_service"}
with open("scripts/ci/service_python_versions.json", encoding="utf-8") as versions_file:
    expected_python_by_service = json.load(versions_file)
python_support_floor = (3, 13, 0)
base_stages = {"base", "built", "runtime", "pip_check", "production_isolation", "critical_checks", "in_image_tests", "complete"}
required_stages_by_service = {
    "incident_service": base_stages,
    "anomaly_service": base_stages | {"torch_provenance"},
    "payment_service": base_stages,
    "base_service": base_stages,
}
stage_required_fields = {
    "base": ["service", "stage", "base_ref", "base_digest"],
    "built": ["service", "stage", "built_ref", "built_digest", "built_platform"],
    "runtime": ["service", "stage", "image_digest", "expected_python", "runtime_verification"],
    "pip_check": ["service", "stage", "image_digest", "pip_check"],
    "production_isolation": ["service", "stage", "image_digest", "isolation_report"],
    "critical_checks": ["service", "stage", "image_digest", "critical_check"],
    "in_image_tests": ["service", "stage", "image_digest", "test_requirements", "test_command", "test_summary", "production_image_digest_after_tests"],
    "torch_provenance": ["service", "stage", "image_digest", "provenance"],
    "complete": ["service", "stage", "built_ref", "built_digest", "status"],
}
object_fields = {"runtime_verification", "isolation_report", "critical_check", "provenance"}
digest_fields = {"base_digest", "built_digest", "image_digest", "production_image_digest_after_tests"}
image_stages = ("runtime", "pip_check", "production_isolation", "critical_checks", "in_image_tests", "torch_provenance")
sha256_pattern = re.compile(r"sha256:[a-f0-9]{64}")
version_pattern = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
platform_pattern = re.compile(r"manylinux_[0-9]+_[0-9]+_x86_64")
wheel_pattern = re.compile(r"torch-2\.16\.0\+cpu-cp315-cp315-(manylinux_[0-9]+_[0-9]+_x86_64)\.whl")
critical_dependencies = {
    "incident_service": {"fastapi", "uvicorn", "pydantic"},
    "anomaly_service": {"fastapi", "uvicorn", "pydantic", "numpy", "torch"},
    "payment_service": {"fastapi", "uvicorn", "pydantic", "requests"},
    "base_service": {"fastapi", "uvicorn", "pydantic", "prometheus-client", "prometheus-fastapi-instrumentator", "python-json-logger", "httpx"},
}
absent_dependencies = {
    "incident_service": {"pytest", "httpx"},
    "anomaly_service": {"pytest", "httpx", "requests"},
    "payment_service": {"pytest", "httpx"},
    "base_service": {"pytest"},
}
found_services = {}
found_records = {}  # (service, stage) -> (line number, record); cross-stage checks run after parsing
errors = []
line_count = 0


def error(line, message):
    errors.append(f"Line {line}: {message}")


def text(value, field, line):
    if not isinstance(value, str):
        error(line, f"'{field}' must be a string")
        return False
    if not value.strip():
        error(line, f"empty value for required field '{field}'")
        return False
    return True


def object_value(value, field, line):
    if not isinstance(value, dict):
        error(line, f"'{field}' must be an object")
        return False
    if not value:
        error(line, f"empty value for required field '{field}' (expected a non-empty object)")
        return False
    return True


def nested(obj, field, parent, line):
    if field not in obj:
        error(line, f"missing field '{parent}.{field}' (required nested field)")
        return None
    return obj[field]


def nested_text(obj, field, parent, line):
    if field not in obj:
        nested(obj, field, parent, line)
        return None
    value = obj[field]
    if text(value, f"{parent}.{field}", line):
        return value
    return None


def string_list(value, field, line, nonempty=False):
    if not isinstance(value, list):
        error(line, f"'{field}' must be an array of strings")
        return False
    if nonempty and not value:
        error(line, f"'{field}' must be a non-empty array of strings")
        return False
    if any(not isinstance(item, str) or not item.strip() for item in value):
        error(line, f"'{field}' must contain only non-empty strings")
        return False
    return True


def integer(value, field, line, minimum=0):
    if type(value) is not int or value < minimum:
        error(line, f"'{field}' must be an integer >= {minimum}")
        return False
    return True


def version(value, field, line):
    if text(value, field, line):
        if not version_pattern.fullmatch(value):
            error(line, f"'{field}' must be a dotted numeric Python version: {value}")
            return False
        return True
    return False


def digest(value, field, line):
    if value == "":
        error(line, f"empty value for required field '{field}'")
        return False
    if not isinstance(value, str) or not sha256_pattern.fullmatch(value):
        error(line, f"invalid SHA256 format for '{field}': {value}")
        return False
    return True


def runtime_evidence(record, line):
    runtime = record.get("runtime_verification")
    if not isinstance(runtime, dict):
        return
    parent = "runtime_verification"
    service = nested_text(runtime, "service", parent, line)
    if service is not None and service != record["service"]:
        error(line, f"'{parent}.service' does not match record service: {service} != {record['service']}")
    python = nested_text(runtime, "python_version", parent, line)
    if python is not None:
        if version(python, f"{parent}.python_version", line):
            observed_version = tuple(int(part) for part in python.split("."))
            if observed_version < python_support_floor:
                error(line, f"'{parent}.python_version' is below project support floor 3.13: {python}")
    expected = record.get("expected_python")
    if python is not None and isinstance(expected, str) and expected and python != expected:
        error(line, f"runtime version mismatch: runtime_verification.python_version {python} does not match expected_python {expected}")
    if isinstance(expected, str) and expected:
        if version(expected, "expected_python", line):
            if tuple(int(part) for part in expected.split(".")) < python_support_floor:
                error(line, f"'expected_python' is below project support floor 3.13: {expected}")
            required_python = expected_python_by_service[record["service"]]
            if expected != required_python:
                error(line, f"'expected_python' for service '{record['service']}' must be {required_python}: {expected}")
    full = nested_text(runtime, "python_full_version", parent, line)
    if python is not None and full is not None and (full != python and not full.startswith(python + " ")):
        error(line, f"'{parent}.python_full_version' does not start with runtime_verification.python_version {python}")
    if "sys_version_info" in runtime:
        info = runtime["sys_version_info"]
        if not isinstance(info, list) or len(info) != 3 or any(type(item) is not int or item < 0 for item in info):
            error(line, f"'{parent}.sys_version_info' must be an array of three non-negative integers")
        elif python is not None and version_pattern.fullmatch(python) and info != [int(item) for item in python.split(".")]:
            error(line, f"'{parent}.sys_version_info' does not match runtime_verification.python_version {python}")
    else:
        nested(runtime, "sys_version_info", parent, line)
    implementation = nested_text(runtime, "implementation", parent, line)
    if implementation is not None and implementation != "CPython":
        error(line, f"'{parent}.implementation' must be CPython: {implementation}")
    nested_text(runtime, "executable", parent, line)
    nested_text(runtime, "platform", parent, line)


def isolation_evidence(record, line):
    report = record.get("isolation_report")
    if not isinstance(report, dict):
        return
    parent = "isolation_report"
    checked = nested(report, "checked_absent", parent, line)
    if "checked_absent" in report and string_list(checked, f"{parent}.checked_absent", line, nonempty=True):
        missing = absent_dependencies[record["service"]] - set(checked)
        if missing:
            error(line, f"'{parent}.checked_absent' missing required checks: {sorted(missing)}")
    unexpected = nested(report, "unexpected_present", parent, line)
    if "unexpected_present" in report and string_list(unexpected, f"{parent}.unexpected_present", line) and unexpected:
        error(line, f"'{parent}.unexpected_present' must be empty: {unexpected}")


def critical_evidence(record, line):
    report = record.get("critical_check")
    if not isinstance(report, dict):
        return
    parent = "critical_check"
    service = nested_text(report, "service", parent, line)
    if service is not None and service != record["service"]:
        error(line, f"'{parent}.service' does not match record service: {service} != {record['service']}")
    python = nested_text(report, "python_version", parent, line)
    if python is not None:
        version(python, f"{parent}.python_version", line)
    routes = nested(report, "route_count", parent, line)
    if "route_count" in report:
        integer(routes, f"{parent}.route_count", line, minimum=1)
    deps = nested(report, "critical_deps", parent, line)
    if "critical_deps" in report and object_value(deps, f"{parent}.critical_deps", line):
        for name in sorted(critical_dependencies[record["service"]]):
            nested_text(deps, name, f"{parent}.critical_deps", line)
        for name, value in deps.items():
            text(value, f"{parent}.critical_deps.{name}", line)
        if record["service"] == "anomaly_service" and isinstance(deps.get("torch"), str) and deps["torch"] != "2.16.0+cpu":
            error(line, f"'{parent}.critical_deps.torch' must be 2.16.0+cpu: {deps['torch']}")
    if record["service"] == "incident_service":
        sqlite = nested_text(report, "sqlite3_sqlite_version", parent, line)
        if sqlite is not None and not version_pattern.fullmatch(sqlite):
            error(line, f"'{parent}.sqlite3_sqlite_version' must be a dotted numeric version: {sqlite}")
        info = nested(report, "sqlite3_sqlite_version_info", parent, line)
        if "sqlite3_sqlite_version_info" in report:
            if not isinstance(info, list) or len(info) != 3 or any(type(item) is not int or item < 0 for item in info):
                error(line, f"'{parent}.sqlite3_sqlite_version_info' must be an array of three non-negative integers")
            elif sqlite is not None and version_pattern.fullmatch(sqlite) and info != [int(item) for item in sqlite.split(".")]:
                error(line, f"'{parent}.sqlite3_sqlite_version_info' does not match sqlite3_sqlite_version {sqlite}")
        for field, expected in (("pragma_foreign_keys", [0]), ("json_valid_empty_object", 1), ("pragma_user_version", 0)):
            value = nested(report, field, parent, line)
            if field in report and (type(value) is not type(expected) or value != expected or (isinstance(value, list) and any(type(item) is not int for item in value))):
                error(line, f"'{parent}.{field}' must be {expected}: {value}")
    if record["service"] == "anomaly_service":
        for field in ("torch_version", "torch_distribution_version"):
            value = nested_text(report, field, parent, line)
            if value is not None and value != "2.16.0+cpu":
                error(line, f"'{parent}.{field}' must be 2.16.0+cpu: {value}")
        for field, expected in (("torch_version_cuda", None), ("torch_cuda_is_available", False), ("cuda_related_distributions", []), ("model_output_shape", [1, 2])):
            value = nested(report, field, parent, line)
            if field in report and (type(value) is not type(expected) or value != expected or (field == "model_output_shape" and isinstance(value, list) and any(type(item) is not int for item in value))):
                error(line, f"'{parent}.{field}' must be {expected}: {value}")


def provenance_evidence(record, line):
    provenance = record.get("provenance")
    if not isinstance(provenance, dict):
        return
    parent = "provenance"
    for field, expected in (("package", "torch"), ("version", "2.16.0+cpu"), ("python_tag", "cp315"), ("verification_status", "verified")):
        value = nested_text(provenance, field, parent, line)
        if value is not None and value != expected:
            error(line, f"'{parent}.{field}' must be {expected}: {value}")
    platform = nested_text(provenance, "platform_tag", parent, line)
    if platform is not None and not platform_pattern.fullmatch(platform):
        error(line, f"'{parent}.platform_tag' must target linux/amd64 (manylinux_*_x86_64): {platform}")
    wheel = nested_text(provenance, "wheel_name", parent, line)
    if wheel is not None:
        match = wheel_pattern.fullmatch(wheel)
        if not match:
            error(line, f"'{parent}.wheel_name' is not the approved CPU wheel for linux/amd64: {wheel}")
        elif platform is not None and match.group(1) != platform:
            error(line, f"'{parent}.wheel_name' platform does not match platform_tag {platform}: {wheel}")
    wheel_url = nested_text(provenance, "wheel_url", parent, line)
    if wheel_url is not None:
        try:
            parsed = urlparse(wheel_url)
            if parsed.scheme != "https" or parsed.hostname not in ("download.pytorch.org", "download-r2.pytorch.org"):
                error(line, f"'{parent}.wheel_url' must come from the official HTTPS PyTorch CPU index: {wheel_url}")
            if parsed.username or parsed.password or parsed.port or parsed.query or parsed.fragment:
                error(line, f"'{parent}.wheel_url' contains credentials, a port, query, or fragment")
            if wheel is not None and unquote(parsed.path) != f"/whl/cpu/{wheel}":
                error(line, f"'{parent}.wheel_url' path does not match wheel_name: {wheel_url}")
        except ValueError as exc:
            error(line, f"'{parent}.wheel_url' is invalid: {exc}")
    sha256 = nested_text(provenance, "sha256", parent, line)
    if sha256 is not None and not re.fullmatch(r"[a-f0-9]{64}", sha256):
        error(line, f"'{parent}.sha256' must be exactly 64 lowercase hexadecimal characters")


def stage_evidence(record, line):
    stage = record["stage"]
    if stage == "base":
        reference = record.get("base_ref")
        if isinstance(reference, str) and reference:
            name, separator, ref_digest = reference.rpartition("@")
            if not separator or not name or not sha256_pattern.fullmatch(ref_digest):
                error(line, f"base_ref must be digest-pinned with @sha256:<64 hex>: {reference}")
            elif isinstance(record.get("base_digest"), str) and sha256_pattern.fullmatch(record["base_digest"]) and ref_digest != record["base_digest"]:
                error(line, f"base reference digest mismatch: base_ref digest does not match base_digest ({ref_digest} != {record['base_digest']})")
    elif stage == "built":
        if "built_platform" in record and record["built_platform"] != "linux/amd64":
            error(line, f"built_platform must be linux/amd64: {record['built_platform']}")
    elif stage == "runtime":
        runtime_evidence(record, line)
    elif stage == "pip_check":
        if isinstance(record.get("pip_check"), str) and record["pip_check"] and "No broken requirements found." not in record["pip_check"]:
            error(line, f"pip_check does not report 'No broken requirements found.': {record['pip_check']}")
    elif stage == "production_isolation":
        isolation_evidence(record, line)
    elif stage == "critical_checks":
        critical_evidence(record, line)
    elif stage == "in_image_tests":
        if isinstance(record.get("test_summary"), str) and record["test_summary"]:
            summary = record["test_summary"]
            match = re.search(r"\b([0-9]+) passed\b", summary)
            if not match or int(match.group(1)) < 1 or re.search(r"\b[1-9][0-9]* (?:failed|errors?)\b", summary):
                error(line, f"test_summary must report at least one passed test and no failures: {summary}")
    elif stage == "torch_provenance":
        provenance_evidence(record, line)
    elif stage == "complete":
        if "status" in record and record["status"] != "verified":
            error(line, f"completion status is not 'verified': {record['status']}")


if not os.path.exists(evidence_file):
    print(f"ERROR: Evidence file not found: {evidence_file}", file=sys.stderr)
    sys.exit(1)

with open(evidence_file, encoding="utf-8") as f:
    for line_num, line in enumerate(f, 1):
        line = line.strip()
        if not line:
            continue
        line_count += 1
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            error(line_num, f"invalid JSON: {exc}")
            continue
        if not isinstance(record, dict):
            error(line_num, "not a JSON object")
            continue
        if "service" not in record:
            error(line_num, "missing 'service' field")
            continue
        service = record["service"]
        if not text(service, "service", line_num):
            continue
        if service not in required_services:
            error(line_num, f"unknown service '{service}'")
            continue
        if "stage" not in record:
            error(line_num, "missing 'stage' field")
            continue
        stage = record["stage"]
        if not text(stage, "stage", line_num):
            continue
        if stage not in stage_required_fields:
            error(line_num, f"unknown stage '{stage}'")
            continue
        if stage not in required_stages_by_service[service]:
            error(line_num, f"stage '{stage}' is not expected for service '{service}'")
        found_services.setdefault(service, set()).add(stage)
        key = (service, stage)
        if key in found_records:
            error(line_num, f"duplicate record for service={service}, stage={stage}")
            continue
        found_records[key] = (line_num, record)
        for field in stage_required_fields[stage]:
            if field not in record:
                error(line_num, f"missing required field '{field}' for stage '{stage}'")
                continue
            value = record[field]
            if field in object_fields:
                object_value(value, field, line_num)
            elif field in digest_fields:
                digest(value, field, line_num)
            else:
                text(value, field, line_num)
        stage_evidence(record, line_num)

# Cross-stage checks must not depend on record order.
for service in sorted(required_services):
    built_entry = found_records.get((service, "built"))
    if built_entry:
        _, built = built_entry
        built_digest = built.get("built_digest")
        if isinstance(built_digest, str) and sha256_pattern.fullmatch(built_digest):
            for stage in image_stages:
                entry = found_records.get((service, stage))
                if not entry:
                    continue
                line, record = entry
                image_digest = record.get("image_digest")
                if isinstance(image_digest, str) and sha256_pattern.fullmatch(image_digest) and image_digest != built_digest:
                    error(line, f"image_digest mismatch in stage '{stage}': expected {built_digest}, got {image_digest}")
            entry = found_records.get((service, "complete"))
            if entry:
                line, record = entry
                complete_digest = record.get("built_digest")
                if isinstance(complete_digest, str) and sha256_pattern.fullmatch(complete_digest) and complete_digest != built_digest:
                    error(line, f"built_digest mismatch in stage 'complete': expected {built_digest}, got {complete_digest}")
            entry = found_records.get((service, "in_image_tests"))
            if entry:
                line, record = entry
                after = record.get("production_image_digest_after_tests")
                if isinstance(after, str) and sha256_pattern.fullmatch(after) and after != built_digest:
                    error(line, f"post-test digest differs from built digest for service '{service}': expected {built_digest}, got {after}")
        entry = found_records.get((service, "complete"))
        if entry and isinstance(built.get("built_ref"), str) and built["built_ref"] and isinstance(entry[1].get("built_ref"), str) and entry[1]["built_ref"] and built["built_ref"] != entry[1]["built_ref"]:
            error(entry[0], f"built_ref mismatch in stage 'complete': expected {built['built_ref']}, got {entry[1]['built_ref']}")
    runtime_entry = found_records.get((service, "runtime"))
    critical_entry = found_records.get((service, "critical_checks"))
    if runtime_entry and critical_entry:
        runtime = runtime_entry[1].get("runtime_verification")
        critical = critical_entry[1].get("critical_check")
        if isinstance(runtime, dict) and isinstance(critical, dict):
            runtime_python = runtime.get("python_version")
            critical_python = critical.get("python_version")
            if isinstance(runtime_python, str) and isinstance(critical_python, str) and runtime_python and critical_python and runtime_python != critical_python:
                error(critical_entry[0], f"critical_checks.python_version mismatch: expected {runtime_python} from runtime_verification.python_version, got {critical_python}")

missing_services = required_services - set(found_services)
if missing_services:
    errors.append(f"ERROR: Missing evidence for services: {sorted(missing_services)}")
for service in sorted(required_services):
    missing_stages = required_stages_by_service[service] - found_services.get(service, set())
    if missing_stages:
        errors.append(f"ERROR: Service {service} missing stages: {sorted(missing_stages)}")
if errors:
    print("JSONL validation errors:", file=sys.stderr)
    for message in errors:
        print(f"  {message}", file=sys.stderr)
    sys.exit(1)

print(f"JSONL validation passed: {line_count} records for {len(found_services)} services, all required stages present, all fields validated")
PYVALIDATE

echo "Phase 0b runtime evidence checks passed for all four service images."
