#!/usr/bin/env bash
set -euo pipefail

REQUIRED_PYTHON="3.13"

find_python() {
  for candidate in python3 python; do
    if command -v "$candidate" >/dev/null 2>&1; then
      if "$candidate" - <<'PY' >/dev/null 2>&1
import sys
raise SystemExit(0 if sys.version_info >= (3, 13) else 1)
PY
      then
        printf '%s\n' "$candidate"
        return 0
      fi
    fi
  done

  return 1
}

PYTHON_BIN="$(find_python || true)"

if [[ -z "${PYTHON_BIN}" ]]; then
  echo "Python ${REQUIRED_PYTHON} or newer is required." >&2
  exit 1
fi

# Check if .venv already exists and verify its Python version
if [[ -d ".venv" ]]; then
  echo "Existing .venv detected. Verifying Python version..."
  
  # Get the Python interpreter actually used by .venv
  VENV_PYTHON=".venv/bin/python"
  if [[ ! -x "$VENV_PYTHON" ]]; then
    echo "ERROR: .venv/bin/python not found or not executable." >&2
    echo "Please remove .venv and re-run this script:" >&2
    echo "  rm -rf .venv && ./scripts/setup_env.sh" >&2
    exit 1
  fi
  
  # Verify the venv Python version
  VENV_VERSION="$("$VENV_PYTHON" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
  VENV_MAJOR="$("$VENV_PYTHON" -c 'import sys; print(sys.version_info.major)')"
  VENV_MINOR="$("$VENV_PYTHON" -c 'import sys; print(sys.version_info.minor)')"
  
  if [[ "$VENV_MAJOR" -lt 3 ]] || [[ "$VENV_MAJOR" -eq 3 && "$VENV_MINOR" -lt 13 ]]; then
    echo "ERROR: .venv uses Python $VENV_VERSION, which is below the required 3.13." >&2
    echo "Please recreate the virtual environment:" >&2
    echo "  rm -rf .venv && ./scripts/setup_env.sh" >&2
    exit 1
  fi
  
  echo "Verified .venv uses Python $VENV_VERSION (>= 3.13)"
else
  # Create new venv
  "${PYTHON_BIN}" -m venv .venv
fi

# shellcheck disable=SC1091
source .venv/bin/activate

# Verify the active interpreter before installing dependencies
ACTIVE_PYTHON_VERSION="$(python -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
ACTIVE_MAJOR="$(python -c 'import sys; print(sys.version_info.major)')"
ACTIVE_MINOR="$(python -c 'import sys; print(sys.version_info.minor)')"

if [[ "$ACTIVE_MAJOR" -lt 3 ]] || [[ "$ACTIVE_MAJOR" -eq 3 && "$ACTIVE_MINOR" -lt 13 ]]; then
  echo "ERROR: Active Python interpreter is $ACTIVE_PYTHON_VERSION, which is below 3.13." >&2
  echo "This should not happen after venv creation. Please report this issue." >&2
  exit 1
fi

echo "Active interpreter verified: Python $ACTIVE_PYTHON_VERSION"

python - <<'PY'
import platform
import sys

if sys.platform != "linux" or platform.machine() not in ("x86_64", "amd64"):
    raise SystemExit("ERROR: The pinned CPU PyTorch wheel supports Linux x86_64 only.")
if sys.version_info[:2] != (3, 15):
    raise SystemExit("ERROR: The pinned CPU PyTorch wheel requires CPython 3.15.")
if platform.python_implementation() != "CPython":
    raise SystemExit("ERROR: The pinned CPU PyTorch wheel requires CPython.")
PY

python -m pip install --upgrade pip setuptools wheel
python -m pip install -r services/anomaly_service/requirements.txt
TORCH_REPORT=""
TORCH_PROVENANCE=""
cleanup() {
  if [[ -n "$TORCH_REPORT" ]]; then
    rm -f -- "$TORCH_REPORT"
  fi
  if [[ -n "$TORCH_PROVENANCE" ]]; then
    rm -f -- "$TORCH_PROVENANCE"
  fi
}
trap cleanup EXIT
TORCH_REPORT="$(mktemp)"
TORCH_PROVENANCE="$(mktemp)"
python -m pip install --force-reinstall --no-deps \
  --report "$TORCH_REPORT" \
  -r services/anomaly_service/requirements-torch-cpu.txt
bash scripts/verify_torch_provenance.sh "$TORCH_REPORT" "$TORCH_PROVENANCE"
test -s "$TORCH_PROVENANCE"
python -m pip install -r services/base_service/requirements.txt
python -m pip install -r services/payment_service/requirements.txt
python -m pip install -r services/incident_service/requirements.txt
python -m pip install -r services/anomaly_service/requirements-test.txt
python -m pip install -r services/base_service/requirements-test.txt
python -m pip install -r services/payment_service/requirements-test.txt
python -m pip install -r services/incident_service/requirements-test.txt
python -m pip install ruff

echo "ARES environment ready. Activate it with: source .venv/bin/activate"
