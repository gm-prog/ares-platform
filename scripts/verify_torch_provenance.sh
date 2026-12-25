#!/usr/bin/env bash
# Verify PyTorch provenance from pip install report during Docker build.
# This script runs during image build to extract and verify provenance from the actual installation.
# It outputs a small provenance record that is retained in the image for CI extraction.
set -euo pipefail

REPORT_FILE="${1:-/tmp/torch_install_report.json}"
OUTPUT_FILE="${2:-/app/torch_provenance.json}"

if [ ! -f "$REPORT_FILE" ]; then
  echo "ERROR: Install report not found: $REPORT_FILE" >&2
  exit 1
fi

# Parse the install report and extract torch provenance
python3 - "$REPORT_FILE" "$OUTPUT_FILE" << 'PYEXTRACT'
import json
import sys
import re

report_file = sys.argv[1]
output_file = sys.argv[2]

try:
    with open(report_file) as f:
        report = json.load(f)
except (json.JSONDecodeError, IOError) as e:
    print(f"ERROR: Failed to parse install report: {e}", file=sys.stderr)
    sys.exit(1)

# Find torch in the install list
torch_entry = None
for entry in report.get('install', []):
    metadata = entry.get('metadata', {})
    if metadata.get('name') == 'torch':
        torch_entry = entry
        break

if not torch_entry:
    print("ERROR: torch not found in install report", file=sys.stderr)
    sys.exit(1)

# Extract provenance information
download_info = torch_entry.get('download_info', {})
url = download_info.get('url', '')
archive_info = download_info.get('archive_info', {})
hash_info = archive_info.get('hash', '')

metadata = torch_entry.get('metadata', {})
version = metadata.get('version', '')

# Validate we have required fields
if not url:
    print("ERROR: Missing download URL in install report", file=sys.stderr)
    sys.exit(1)

if not hash_info:
    print("ERROR: Missing hash in install report", file=sys.stderr)
    sys.exit(1)

# Parse hash (format: "sha256=abcdef...")
if not hash_info.startswith('sha256='):
    print(f"ERROR: Unsupported hash format: {hash_info}", file=sys.stderr)
    sys.exit(1)

actual_sha = hash_info[7:]  # Remove "sha256=" prefix

# Validate SHA-256 is exactly 64 hexadecimal characters
if not re.match(r'^[a-f0-9]{64}$', actual_sha):
    print(f"ERROR: Invalid SHA-256 hash: {actual_sha}", file=sys.stderr)
    sys.exit(1)

# Extract wheel filename from URL
wheel_name = url.split('/')[-1].split('?')[0]

# Verify origin: must be from official PyTorch CPU index
# Accept only these exact HTTPS hosts with /whl/cpu/ path:
# - download.pytorch.org
# - download-r2.pytorch.org
from urllib.parse import urlparse
try:
    parsed = urlparse(url)
    if parsed.scheme != 'https':
        print(f"ERROR: Non-HTTPS URL: {url}", file=sys.stderr)
        sys.exit(1)
    if parsed.hostname not in ('download.pytorch.org', 'download-r2.pytorch.org'):
        print(f"ERROR: Unexpected wheel origin host: {parsed.hostname}", file=sys.stderr)
        sys.exit(1)
    if parsed.username or parsed.password:
        print(f"ERROR: URL contains credentials: {url}", file=sys.stderr)
        sys.exit(1)
    if parsed.port:
        print(f"ERROR: URL contains non-standard port: {url}", file=sys.stderr)
        sys.exit(1)
    if not parsed.path.startswith('/whl/cpu/'):
        print(f"ERROR: URL path outside /whl/cpu/: {parsed.path}", file=sys.stderr)
        sys.exit(1)
except Exception as e:
    print(f"ERROR: Failed to parse URL: {e}", file=sys.stderr)
    sys.exit(1)

# Extract Python and platform tags from wheel filename
# Format: torch-2.16.0+cpu-cp315-cp315-linux_x86_64.whl
match = re.match(r'torch-.+-(cp\d+)-(cp\d+)-(.+)\.whl', wheel_name)
if not match:
    print(f"ERROR: Unexpected wheel filename format: {wheel_name}", file=sys.stderr)
    sys.exit(1)

python_tag = match.group(1)
platform_tag = match.group(3)

# Verify version matches expected
if version != '2.16.0+cpu':
    print(f"ERROR: Unexpected torch version: {version}", file=sys.stderr)
    sys.exit(1)

# Output provenance record
provenance = {
    'package': 'torch',
    'version': version,
    'python_tag': python_tag,
    'platform_tag': platform_tag,
    'wheel_name': wheel_name,
    'wheel_url': url,
    'sha256': actual_sha,
    'verification_status': 'verified'
}

with open(output_file, 'w') as f:
    json.dump(provenance, f, indent=2)

print(f"DEBUG: Successfully parsed report for {wheel_name}", file=sys.stderr)
print(f"DEBUG: URL: {url}", file=sys.stderr)
print(f"DEBUG: SHA256: {actual_sha}", file=sys.stderr)
print(f"PyTorch provenance verified and saved to {output_file}")
print(f"  Wheel: {wheel_name}")
print(f"  SHA-256: {actual_sha}")
print(f"  Origin: official PyTorch CPU index")
PYEXTRACT

# Clean up the large report file
rm -f "$REPORT_FILE"
