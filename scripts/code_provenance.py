"""Shared commit-provenance helpers for ARES evidence tooling.

Phase 0.21 established the provenance discipline: record the commit that was
checked out when an experiment ran, never invent a future commit, and express
"unknown" as ``None`` rather than guessing. Phase 0.22 reuses the same helpers
for dataset evidence manifests, so they live here instead of inside a training
module that imports PyTorch: the manifest build/verify commands must stay
lightweight and must not require the ML stack.
"""

from __future__ import annotations

import re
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


def _git_dir(root: Path) -> Path | None:
    """The Git directory for ``root``, supporting linked worktrees.

    A normal checkout has ``.git/``; a linked worktree has a ``.git`` *file*
    containing ``gitdir: <path>``.
    """
    dot_git = root / ".git"
    if dot_git.is_dir():
        return dot_git
    if dot_git.is_file():
        try:
            text = dot_git.read_text(encoding="utf-8").strip()
        except OSError:
            return None
        if text.startswith("gitdir:"):
            target = Path(text[len("gitdir:") :].strip())
            if not target.is_absolute():
                target = root / target
            if target.is_dir():
                return target
    return None


def _ref_store_dirs(git_dir: Path) -> list[Path]:
    """Directories that may hold refs: the git dir, then its ``commondir``."""
    directories = [git_dir]
    try:
        common = (git_dir / "commondir").read_text(encoding="utf-8").strip()
    except OSError:
        return directories
    if common:
        candidate = Path(common)
        if not candidate.is_absolute():
            candidate = git_dir / candidate
        if candidate not in directories:
            directories.append(candidate)
    return directories


def _ref_commit(git_dir: Path, ref: str) -> str | None:
    """Resolve a ref to a commit id from loose refs, then ``packed-refs``."""
    for base in _ref_store_dirs(git_dir):
        try:
            loose = (base / ref).read_text(encoding="utf-8").strip()
        except OSError:
            loose = ""
        if loose:
            return loose
        try:
            packed = (base / "packed-refs").read_text(encoding="utf-8")
        except OSError:
            continue
        for line in packed.splitlines():
            if not line or line.startswith("#") or line.startswith("^"):
                continue
            sha, _, name = line.partition(" ")
            if name.strip() == ref:
                return sha
    return None


def read_git_commit(root: str | Path | None = None) -> str | None:
    """Best-effort HEAD SHA without shelling out; None when unavailable.

    Supports a normal checkout and a linked worktree (where ``.git`` is a file
    pointing at ``<common>/.git/worktrees/<name>`` with a ``commondir``).  A
    value that is not a hexadecimal object name is treated as unknown rather
    than recorded as a commit, so a malformed ``.git`` can never fabricate a
    provenance value.
    """
    base = Path(root) if root is not None else PROJECT_ROOT
    git_dir = _git_dir(base)
    if git_dir is None:
        return None
    try:
        head = (git_dir / "HEAD").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if head.startswith("ref: "):
        resolved = _ref_commit(git_dir, head[len("ref: ") :].strip())
    else:
        resolved = head
    if resolved and re.fullmatch(r"[0-9a-f]{40}", resolved.strip()):
        return resolved.strip()
    return None
