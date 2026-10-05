"""Build a deterministic dataset evidence manifest for telemetry JSONL inputs.

The manifest records file identities (SHA-256 over raw bytes), row/phase counts,
timestamp bounds, source/run identities, and a canonical aggregate corpus hash.
It contains portable base-relative paths only and never contains observations,
weights, secrets, or absolute local paths, so it is safe to commit while the
dataset itself stays Git-ignored.

Exit codes:

    0  manifest written
    2  dataset problem (missing/empty/malformed input, non-portable path)
    1  unexpected write failure

Usage:

    python scripts/build_dataset_manifest.py \\
        --input data/telemetry/phase-0.21-independent \\
                data/telemetry/phase-0.21-workload \\
        --output data/telemetry/manifests/phase-0.22.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.code_provenance import read_git_commit  # noqa: E402
from scripts.dataset_evidence import (  # noqa: E402
    DatasetEvidenceError,
    build_manifest,
    portable_path,
    write_manifest,
)

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_DATA_ERROR = 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input",
        nargs="+",
        required=True,
        type=Path,
        help="dataset roots: directories (searched recursively for *.jsonl) or files",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/telemetry/manifests/dataset-manifest.json"),
        help="manifest output path (default: ignored data/telemetry/manifests/)",
    )
    parser.add_argument(
        "--base-dir",
        type=Path,
        default=PROJECT_ROOT,
        help=(
            "directory that portable paths are recorded relative to "
            "(default: repository root)"
        ),
    )
    parser.add_argument(
        "--created-utc",
        default=None,
        help=(
            "pin the recorded creation timestamp (ISO-8601, timezone-aware). Note "
            "that created_utc is only one of several execution fields; a "
            "byte-identical manifest also requires a controlled execution commit, "
            "dirty state, and output label"
        ),
    )
    parser.add_argument(
        "--execution-commit",
        default=None,
        help="override the recorded training execution commit (default: current HEAD)",
    )
    parser.add_argument(
        "--generation-command",
        default=None,
        help=(
            "record this invocation instead of the generated command line "
            "(portable paths only, no absolute paths). Omit it to record the "
            "generated command; an explicitly supplied empty value is rejected"
        ),
    )
    args = parser.parse_args(argv)

    try:
        manifest = build_manifest(
            roots=args.input,
            base=args.base_dir,
            output=args.output,
            created_utc=args.created_utc,
            execution_commit=(
                args.execution_commit
                if args.execution_commit is not None
                else read_git_commit()
            ),
            generation_command=args.generation_command,
        )
        path = write_manifest(args.output, manifest)
    except DatasetEvidenceError as exc:
        print(
            json.dumps(
                {"category": exc.category, "error": str(exc), "written": False},
                indent=2,
                sort_keys=True,
            ),
            file=sys.stderr,
        )
        return EXIT_DATA_ERROR
    except OSError as exc:
        print(f"dataset manifest write failed: {exc}", file=sys.stderr)
        return EXIT_FAILURE

    try:
        output_label = portable_path(path, args.base_dir)
    except DatasetEvidenceError:
        output_label = path.name
    print(
        json.dumps(
            {
                "manifest": output_label,
                "dataset_id": manifest["dataset_id"],
                "corpus_sha256": manifest["corpus_sha256"],
                "file_count": manifest["aggregate"]["file_count"],
                "total_rows": manifest["aggregate"]["total_rows"],
                "phase_counts": {
                    "normal": manifest["aggregate"]["normal_rows"],
                    "degraded": manifest["aggregate"]["degraded_rows"],
                    "recovery": manifest["aggregate"]["recovery_rows"],
                    "unlabelled": manifest["aggregate"]["unlabelled_rows"],
                },
                "written": True,
            },
            indent=2,
            sort_keys=True,
        )
    )
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
