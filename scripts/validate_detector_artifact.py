"""Validate a detector artifact (manifest + weights) against the runtime contract.

Phase 0.20: this CLI is the pre-promotion gate. It applies exactly the checks the
runtime loader applies and exits non-zero on any of them, so an artifact can be
rejected before it is ever configured into the service:

    malformed manifest · wrong feature order · wrong architecture ·
    invalid normalization · wrong threshold rule · hash mismatch ·
    incompatible state dict · unapproved artifact · missing files

Exit codes:

    0  artifact is valid (and approved, unless --allow-unapproved is given)
    1  artifact failed validation (see "category" in the JSON output)
    2  the manifest could not be read at all (for example, missing/unreadable manifest)

Usage:

    python scripts/validate_detector_artifact.py --manifest path/to/manifest.json
    python scripts/validate_detector_artifact.py --manifest manifest.json \
        --weights weights.pt --allow-unapproved

This CLI never loads an artifact into a running service and never promotes
anything; it only reports.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from services.anomaly_service.artifact import (  # noqa: E402
    ARTIFACT_FORMAT_VERSION,
    RUNTIME_ARCHITECTURE,
    RUNTIME_FEATURE_ORDER,
    ArtifactError,
    load_detector_artifact,
)

EXIT_VALID = 0
EXIT_INVALID = 1
EXIT_UNREADABLE = 2


def validate_paths(
    *,
    manifest_path: str | Path,
    weights_path: str | Path | None = None,
    require_approved: bool = True,
) -> dict[str, Any]:
    """Run the runtime validation and return a machine-readable report.

    Never raises for an invalid artifact: the failure is summarized with its
    category so callers and the CLI can report it deterministically.
    """
    manifest = Path(manifest_path)
    report: dict[str, Any] = {
        "manifest": str(manifest),
        "weights": None if weights_path is None else str(weights_path),
        "require_approved": require_approved,
    }
    if not manifest.is_file():
        report.update(
            {
                "valid": False,
                "category": "missing_file",
                "error": f"manifest file not found: {manifest}",
            }
        )
        return report
    try:
        loaded = load_detector_artifact(
            manifest_path=manifest,
            weights_path=weights_path,
            require_approved=require_approved,
        )
    except ArtifactError as exc:
        report.update(
            {
                "valid": False,
                "category": exc.category,
                "error": str(exc),
            }
        )
        return report
    report.update(
        {
            "valid": True,
            "category": "valid",
            "error": None,
            "artifact": loaded.manifest.safe_metadata(),
            "weights_path": loaded.weights_path,
        }
    )
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Validate a detector artifact against the runtime contract "
            f"(format version {ARTIFACT_FORMAT_VERSION}, architecture "
            f"{list(RUNTIME_ARCHITECTURE)}, feature order "
            f"{list(RUNTIME_FEATURE_ORDER)})."
        )
    )
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument(
        "--weights",
        type=Path,
        default=None,
        help="weights file; defaults to the manifest's weights_file next to it",
    )
    parser.add_argument(
        "--allow-unapproved",
        action="store_true",
        help=(
            "inspect a draft/candidate artifact's compatibility; it still cannot "
            "be loaded by the runtime"
        ),
    )
    args = parser.parse_args(argv)

    report = validate_paths(
        manifest_path=args.manifest,
        weights_path=args.weights,
        require_approved=not args.allow_unapproved,
    )
    if report["valid"]:
        print(json.dumps(report, indent=2, sort_keys=True))
        return EXIT_VALID
    print(json.dumps(report, indent=2, sort_keys=True), file=sys.stderr)
    if report["category"] == "missing_file":
        return EXIT_UNREADABLE
    return EXIT_INVALID


if __name__ == "__main__":
    sys.exit(main())
