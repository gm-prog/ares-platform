"""Shared commit-provenance helpers for ARES evidence tooling.

Phase 0.21 established the provenance discipline: record the commit that was
checked out when an experiment ran, never invent a future commit, and express
"unknown" as ``None`` rather than guessing. Phase 0.22 reuses the same helpers
for dataset evidence manifests, so they live here instead of inside a training
module that imports PyTorch: the manifest build/verify commands must stay
lightweight and must not require the ML stack.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

#: Honest commit semantics for generated artifacts and evidence.
PROVENANCE_NOTE = (
    "training_execution_commit is the commit checked out when this pipeline "
    "ran; it is not asserted to be the final commit of the training "
    "implementation. artifact_source_commit stays null unless a later commit is "
    "explicitly recorded, and no future commit SHA is ever inferred. "
    "working_tree_dirty reports whether `git status --porcelain` was non-empty "
    "at execution time, or null when Git could not be queried."
)


def working_tree_dirty() -> bool | None:
    """Whether the working tree had changes when the tool ran.

    Best effort: returns None when Git cannot be queried instead of guessing.
    """
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return bool(result.stdout.strip())


def code_provenance(execution_commit: str | None) -> dict[str, Any]:
    """Distinguish the execution commit from the artifact source commit.

    ``training_execution_commit`` is what HEAD pointed at when the tool ran
    (``None`` when it could not be read). ``artifact_source_commit`` is never
    inferred: a later commit must not be claimed retroactively. Missing values
    stay ``None`` rather than being fabricated.
    """
    return {
        "training_execution_commit": execution_commit,
        "working_tree_dirty": working_tree_dirty(),
        "artifact_source_commit": None,
        "note": PROVENANCE_NOTE,
    }


def read_git_commit() -> str | None:
    """Best-effort HEAD SHA without shelling out; None when unavailable."""
    try:
        head = (PROJECT_ROOT / ".git" / "HEAD").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if head.startswith("ref: "):
        ref = head[5:].strip()
        try:
            return (PROJECT_ROOT / ".git" / ref).read_text(encoding="utf-8").strip()
        except OSError:
            packed = PROJECT_ROOT / ".git" / "packed-refs"
            try:
                for line in packed.read_text(encoding="utf-8").splitlines():
                    if line.endswith(ref) and not line.startswith("#"):
                        return line.split(" ", 1)[0]
            except OSError:
                return None
            return None
    return head or None
