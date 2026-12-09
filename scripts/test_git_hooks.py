"""Deterministic tests for the .githooks governance guardrails.

Uses temporary local repositories and real `git push` invocations so the
pre-push stdin contract, fast-forward logic, and pre-commit branch check are
exercised exactly as Git (including Git for Windows) will run them.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
ZERO_SHA = "0" * 40


def _git(cwd, *args, check=True, input_text=None, env=None):
    full_env = dict(os.environ)
    full_env.update(
        {
            "GIT_AUTHOR_NAME": "ARES Test",
            "GIT_AUTHOR_EMAIL": "test@example.invalid",
            "GIT_COMMITTER_NAME": "ARES Test",
            "GIT_COMMITTER_EMAIL": "test@example.invalid",
        }
    )
    if env:
        full_env.update(env)
    result = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        input=input_text,
        capture_output=True,
        text=True,
        env=full_env,
    )
    if check and result.returncode != 0:
        raise AssertionError(
            f"git {' '.join(args)} failed ({result.returncode}):\n"
            f"{result.stdout}\n{result.stderr}"
        )
    return result


def _find_shell():
    """Locate a POSIX shell without assuming an absolute path like /bin/sh."""
    candidates = []
    if os.name == "nt":
        git = shutil.which("git")
        if git:
            # Git for Windows ships sh.exe beside git.exe (usr/bin/sh.exe).
            candidates.append(Path(git).parent.parent / "usr" / "bin" / "sh.exe")
            candidates.append(Path(git).parent / "sh.exe")
    candidates.append(Path(shutil.which("sh") or ""))
    candidates.append(Path(shutil.which("bash") or ""))
    for candidate in candidates:
        if str(candidate) and candidate.is_file():
            return str(candidate)
    # Fall back to running the hook through git's own shell invocation.
    return None


@pytest.fixture(scope="module")
def shell():
    path = _find_shell()
    if path is None:
        pytest.skip("no POSIX shell available to run hooks")
    return path


def _init_repo(path):
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.name", "ARES Test")
    _git(path, "config", "user.email", "test@example.invalid")
    (path / "file.txt").write_text("one\n", encoding="utf-8")
    _git(path, "add", "file.txt")
    _git(path, "commit", "-q", "-m", "initial")
    return path


def _copy_hooks(repo):
    hooks_dir = repo / ".githooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    for name in ("pre-commit", "pre-push"):
        shutil.copy2(REPO_ROOT / ".githooks" / name, hooks_dir / name)
    _git(repo, "config", "--local", "core.hooksPath", ".githooks")


def _copy_installer(repo):
    scripts_dir = repo / "scripts"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(
        REPO_ROOT / "scripts" / "install_git_hooks.sh",
        scripts_dir / "install_git_hooks.sh",
    )
    return scripts_dir


def _commit(repo, text, message):
    (repo / "file.txt").write_text(text, encoding="utf-8")
    _git(repo, "add", "file.txt")
    return _git(repo, "commit", "-q", "-m", message, check=False)


@pytest.fixture()
def harness(tmp_path):
    """Seed repo + bare remote + clean clone with hooks installed."""
    seed = _init_repo(tmp_path / "seed")
    # The seed is only used to populate the bare remote; hooks are installed
    # on the clone under test, not on the seed (its initial push to main
    # would otherwise be blocked by the very hook being tested).
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    _git(seed, "push", "-q", str(remote), "main")
    clone = tmp_path / "clone"
    _git(tmp_path, "clone", "-q", str(remote), str(clone))
    _git(clone, "config", "user.name", "ARES Test")
    _git(clone, "config", "user.email", "test@example.invalid")
    _copy_hooks(clone)
    return {"seed": seed, "remote": remote, "clone": clone}


def _remote_sha(remote, ref):
    return _git(remote, "rev-parse", ref).stdout.strip()


def _push(clone, remote, refspec):
    return _git(clone, "push", str(remote), refspec, check=False)


# --- pre-push: main is unreachable --------------------------------------------


def test_push_to_main_rejected(harness):
    clone, remote = harness["clone"], harness["remote"]
    _git(clone, "switch", "-qc", "feature")
    assert _commit(clone, "two\n", "feature work").returncode == 0
    result = _push(clone, remote, "feature:refs/heads/main")
    assert result.returncode != 0
    assert "blocked by the local governance hook" in result.stderr


def test_head_push_to_main_rejected(harness):
    clone, remote = harness["clone"], harness["remote"]
    _git(clone, "switch", "-qc", "feature-b")
    assert _commit(clone, "two\n", "feature work").returncode == 0
    result = _push(clone, remote, "HEAD:refs/heads/main")
    assert result.returncode != 0


def test_deletion_of_main_rejected(harness):
    clone, remote = harness["clone"], harness["remote"]
    result = _push(clone, remote, ":refs/heads/main")
    assert result.returncode != 0
    assert _remote_sha(remote, "refs/heads/main")


# --- pre-push: feature branches flow normally ----------------------------------


def test_new_feature_branch_accepted(harness):
    clone, remote = harness["clone"], harness["remote"]
    _git(clone, "switch", "-qc", "feature-new")
    assert _commit(clone, "two\n", "feature work").returncode == 0
    result = _push(clone, remote, "feature-new")
    assert result.returncode == 0, result.stderr
    assert _remote_sha(remote, "refs/heads/feature-new")


def test_fast_forward_feature_update_accepted(harness):
    clone, remote = harness["clone"], harness["remote"]
    _git(clone, "switch", "-qc", "feature-ff")
    assert _commit(clone, "two\n", "one").returncode == 0
    assert _push(clone, remote, "feature-ff").returncode == 0
    assert _commit(clone, "three\n", "two").returncode == 0
    result = _push(clone, remote, "feature-ff")
    assert result.returncode == 0, result.stderr


def test_non_fast_forward_feature_update_rejected(harness):
    clone, remote = harness["clone"], harness["remote"]
    _git(clone, "switch", "-qc", "feature-nff")
    assert _commit(clone, "two\n", "one").returncode == 0
    assert _push(clone, remote, "feature-nff").returncode == 0
    # Diverge locally: rewrite the pushed commit, then try to push again.
    _git(clone, "reset", "-q", "--hard", "HEAD~1")
    (clone / "file.txt").write_text("rewritten\n", encoding="utf-8")
    _git(clone, "add", "file.txt")
    assert _git(clone, "commit", "-q", "-m", "rewritten", check=False).returncode == 0
    result = _push(clone, remote, "feature-nff")
    assert result.returncode != 0
    assert "non-fast-forward" in result.stderr


# --- pre-commit ---------------------------------------------------------------


def test_commit_on_main_rejected(harness):
    clone = harness["clone"]
    _git(clone, "switch", "-q", "main")
    result = _commit(clone, "main work\n", "should fail")
    assert result.returncode != 0
    assert "commits on 'main' are blocked" in result.stderr


def test_commit_on_feature_branch_accepted(harness):
    clone = harness["clone"]
    _git(clone, "switch", "-qc", "feature-ok")
    result = _commit(clone, "feature work\n", "should pass")
    assert result.returncode == 0, result.stderr


def test_detached_head_commit_not_rejected(harness):
    clone = harness["clone"]
    _git(clone, "switch", "-q", "--detach", "HEAD")
    result = _commit(clone, "detached work\n", "detached")
    assert result.returncode == 0, result.stderr


# --- installer ------------------------------------------------------------------


def test_installer_is_idempotent_and_local_only(tmp_path, shell):
    repo = _init_repo(tmp_path / "installer-repo")
    _copy_hooks(repo)
    _copy_installer(repo)
    installer = "scripts/install_git_hooks.sh"

    env_scope_before = subprocess.run(
        ["git", "config", "--global", "--get", "core.hooksPath"],
        cwd=str(repo),
        capture_output=True,
        text=True,
    )
    first = subprocess.run(
        [shell, installer], cwd=str(repo), capture_output=True, text=True
    )
    assert first.returncode == 0, first.stderr
    second = subprocess.run(
        [shell, installer], cwd=str(repo), capture_output=True, text=True
    )
    assert second.returncode == 0, second.stderr

    local = _git(repo, "config", "--local", "--get", "core.hooksPath").stdout.strip()
    assert local == ".githooks"
    origin = _git(
        repo, "config", "--local", "--show-origin", "--get", "core.hooksPath"
    ).stdout
    assert ".git/config" in origin.replace("\\", "/")

    env_scope_after = subprocess.run(
        ["git", "config", "--global", "--get", "core.hooksPath"],
        cwd=str(repo),
        capture_output=True,
        text=True,
    )
    assert env_scope_after.stdout == env_scope_before.stdout


def test_installer_rejects_non_root_directory(tmp_path, shell):
    repo = _init_repo(tmp_path / "installer-subdir")
    _copy_hooks(repo)
    _copy_installer(repo)
    subdir = repo / "scripts"
    result = subprocess.run(
        [shell, "install_git_hooks.sh"], cwd=str(subdir), capture_output=True, text=True
    )
    assert result.returncode != 0
    assert "repository root" in result.stderr
