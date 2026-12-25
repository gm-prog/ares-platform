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

"${PYTHON_BIN}" -m venv .venv

# shellcheck disable=SC1091
source .venv/bin/activate

python -m pip install --upgrade pip setuptools wheel
python -m pip install -r services/anomaly_service/requirements.txt
python -m pip install -r services/anomaly_service/requirements-torch-cpu.txt
python -m pip install -r services/base_service/requirements.txt
python -m pip install -r services/payment_service/requirements.txt
python -m pip install -r services/incident_service/requirements.txt
python -m pip install -r services/anomaly_service/requirements-test.txt
python -m pip install -r services/base_service/requirements-test.txt
python -m pip install -r services/payment_service/requirements-test.txt
python -m pip install -r services/incident_service/requirements-test.txt
python -m pip install ruff

echo "ARES environment ready. Activate it with: source .venv/bin/activate"
