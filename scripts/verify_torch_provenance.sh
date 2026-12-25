#!/usr/bin/env bash
# Verify PyTorch CPU wheel provenance during installation.
# Captures the actual wheel URL, filename, and SHA-256, then verifies against
# the official PyTorch wheel index metadata.
set -euo pipefail

TORCH_VERSION="2.16.0+cpu"
PYTHON_VERSION="${1:-3.15}"  # Default to Python 3.15

# Map Python version to wheel tag
case "$PYTHON_VERSION" in
  3.13) PYTHON_TAG="cp313" ;;
  3.14) PYTHON_TAG="cp314" ;;
  3.15) PYTHON_TAG="cp315" ;;
  *) echo "ERROR: Unsupported Python version: $PYTHON_VERSION" >&2; exit 1 ;;
esac

WHEEL_NAME="torch-${TORCH_VERSION}-${PYTHON_TAG}-${PYTHON_TAG}-linux_x86_64.whl"
WHEEL_URL="https://download.pytorch.org/whl/cpu/${WHEEL_NAME}"

echo "Verifying PyTorch provenance..."
echo "Expected wheel: $WHEEL_NAME"
echo "Expected URL: $WHEEL_URL"

# Download the wheel
TEMP_DIR=$(mktemp -d)
trap "rm -rf $TEMP_DIR" EXIT
WHEEL_PATH="$TEMP_DIR/$WHEEL_NAME"

echo "Downloading wheel..."
if ! curl -fsSL -o "$WHEEL_PATH" "$WHEEL_URL"; then
  echo "ERROR: Failed to download wheel from $WHEEL_URL" >&2
  exit 1
fi

# Compute SHA-256
ACTUAL_SHA=$(sha256sum "$WHEEL_PATH" | cut -d' ' -f1)
echo "Downloaded wheel SHA-256: $ACTUAL_SHA"

# Fetch the official SHA-256 from PyTorch wheel index
# The index provides a simple directory listing with hashes
echo "Fetching official wheel index metadata..."
INDEX_URL="https://download.pytorch.org/whl/cpu/torch/"
INDEX_HTML=$(curl -fsSL "$INDEX_URL" 2>/dev/null || echo "")

# Try to find the SHA-256 in the index
# PyTorch index format: <a href="torch-2.16.0%2Bcpu-cp315-cp315-linux_x86_64.whl#sha256=...">torch-2.16.0+cpu-cp315-cp315-linux_x86_64.whl</a>
EXPECTED_SHA=$(echo "$INDEX_HTML" | grep -oP "${WHEEL_NAME}#sha256=\K[a-f0-9]{64}" || echo "")

if [ -z "$EXPECTED_SHA" ]; then
  echo "WARNING: Could not fetch expected SHA-256 from official index" >&2
  echo "Recording actual SHA-256 for manual verification" >&2
  EXPECTED_SHA="UNVERIFIED"
fi

echo "Expected SHA-256: $EXPECTED_SHA"

# Verify the hash
if [ "$EXPECTED_SHA" != "UNVERIFIED" ] && [ "$ACTUAL_SHA" != "$EXPECTED_SHA" ]; then
  echo "ERROR: SHA-256 mismatch!" >&2
  echo "Expected: $EXPECTED_SHA" >&2
  echo "Actual:   $ACTUAL_SHA" >&2
  exit 1
fi

# Output provenance record as JSON
cat <<JSONEOF
{
  "torch_version": "$TORCH_VERSION",
  "python_version": "$PYTHON_VERSION",
  "wheel_name": "$WHEEL_NAME",
  "wheel_url": "$WHEEL_URL",
  "wheel_sha256": "$ACTUAL_SHA",
  "expected_sha256": "$EXPECTED_SHA",
  "verified": $([ "$EXPECTED_SHA" = "UNVERIFIED" ] && echo "false" || echo "true")
}
JSONEOF

if [ "$EXPECTED_SHA" = "UNVERIFIED" ]; then
  echo "WARNING: Provenance not fully verified - manual review required" >&2
else
  echo "PyTorch provenance verified successfully"
fi
