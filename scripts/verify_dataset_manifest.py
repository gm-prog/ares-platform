"""Verify a dataset against a Phase 0.22 dataset evidence manifest.

Read-only: verification never rewrites or regenerates a manifest. It fails if a
recorded input is missing, changed, or unreadable, if an unrecorded input file
appeared under the recorded roots, or if parsed row counts, phase counts,
timestamp bounds, source/run identities, the feature contract, or the canonical
aggregate corpus hash no longer match.

Exit codes:

    0  dataset matches the manifest
    1  dataset does not match (machine-readable mismatch list on stdout)
    2  manifest missing, unreadable, or malformed

Usage:

    python scripts/verify_dataset_manifest.py \\
        --manifest data/telemetry/manifests/phase-0.22.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.dataset_evidence import (  # noqa: E402
    DatasetEvidenceError,
    load_manifest,
    verify_manifest,
)
from services.anomaly_service.artifact import sha256_file  # noqa: E402

EXIT_VERIFIED = 0
EXIT_MISMATCH = 1
EXIT_MANIFEST_ERROR = 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument(
        "--base-dir",
        type=Path,
        default=PROJECT_ROOT,
        help="directory that the manifest's portable paths are resolved against",
    )
    parser.add_argument(
        "--input",
        nargs="+",
        type=Path,
        default=None,
        help="override the recorded input roots (must resolve to the same dataset)",
    )
    parser.add_argument(
        "--skip-content-inspection",
        action="store_true",
        help=(
            "verify file identity and the aggregate hash only, without re-parsing "
            "row/phase/timestamp metadata"
        ),
    )
    args = parser.parse_args(argv)

    try:
        manifest = load_manifest(args.manifest)
    except DatasetEvidenceError as exc:
        print(
            json.dumps(
                {
                    "category": exc.category,
                    "error": str(exc),
                    "manifest": args.manifest.as_posix(),
                    "verified": False,
                },
                indent=2,
                sort_keys=True,
            ),
            file=sys.stderr,
        )
        return EXIT_MANIFEST_ERROR

    try:
        manifest_sha256 = sha256_file(args.manifest)
        outcome = verify_manifest(
            manifest,
            base=args.base_dir,
            roots=args.input,
            manifest_sha256=manifest_sha256,
            inspect_files=not args.skip_content_inspection,
        )
    except DatasetEvidenceError as exc:
        print(
            json.dumps(
                {
                    "category": exc.category,
                    "error": str(exc),
                    "manifest": args.manifest.as_posix(),
                    "verified": False,
                },
                indent=2,
                sort_keys=True,
            ),
            file=sys.stderr,
        )
        return EXIT_MANIFEST_ERROR

    outcome["manifest_path"] = args.manifest.as_posix()
    print(json.dumps(outcome, indent=2, sort_keys=True))
    return EXIT_VERIFIED if outcome["verified"] else EXIT_MISMATCH


if __name__ == "__main__":
    sys.exit(main())
