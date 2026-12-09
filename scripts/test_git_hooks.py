"""Deterministic tests for the .githooks governance guardrails.

Uses temporary local repositories and real `git commit` / `git push`
invocations so the pre-push stdin contract, fast-forward logic, and
pre-commit branch check are exercised exactly as Git (including Git for
Windows) will run them.

Also covers installer/uninstaller behaviour: files land in Git's hooks
directory (shared by linked worktrees — verified empirically; Git does
not execute per-worktree hooks without core.hooksPath), effective
core.hooksPath detection/refusal at every scope, atomic refusal on a
differing existing hook, idempotence, safe uninstall, and — on Windows —
real execution of the PowerShell installer/uninstaller.

Every git invocation runs with an isolated HOME / GIT_CONFIG_GLOBAL /
GIT_CONFIG_SYSTEM pointing at an empty temp directory, so a developer's
global git config (e.g. a stray core.hooksPath) can never leak into —
or be mutated by — these tests. Tests that exercise global-scope
behaviour set the value inside that isolated global config file.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# Environment / process helpers
# ---------------------------------------------------------------------------


def _isolated_env(base):
    """Env with git config isolated to an empty dir under `base`."""
    cfg_dir = Path(base) / "gitconfig-home"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.update(
        {
            "GIT_AUTHOR_NAME": "ARES Test",
            "GIT_AUTHOR_EMAIL": "test@example.invalid",
            "GIT_COMMITTER_NAME": "ARES Test",
            "GIT_COMMITTER_EMAIL": "test@example.invalid",
            # Isolate global/system config from the developer machine.
            "HOME": str(cfg_dir),
            "GIT_CONFIG_GLOBAL": str(cfg_dir / ".gitconfig"),
            "GIT_CONFIG_SYSTEM": str(cfg_dir / ".gitconfig-system"),
            "XDG_CONFIG_HOME": str(cfg_dir / ".config"),
        }
    )
    return env


def _git(cwd, *args, check=True, input_text=None, env=None):
    full_env = _isolated_env(Path(cwd))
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


def _run(argv, cwd, env=None):
    full_env = _isolated_env(Path(cwd))
    if env:
        full_env.update(env)
    return subprocess.run(
        argv, cwd=str(cwd), capture_output=True, text=True, env=full_env
    )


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


def _hooks_dir(repo):
    """Absolute path of Git's hooks directory for `repo` (no hooksPath set)."""
    rel = _git(repo, "rev-parse", "--git-path", "hooks").stdout.strip()
    p = Path(rel)
    if not p.is_absolute():
        p = (Path(repo) / p).resolve()
    return p


def _install(repo, shell_exe, env=None):
    return _run([shell_exe, "scripts/install_git_hooks.sh"], cwd=repo, env=env)


def _uninstall(repo, shell_exe):
    return _run([shell_exe, "scripts/uninstall_git_hooks.sh"], cwd=repo)


def _config_get(repo, *scope_args):
    result = _git(repo, "config", *scope_args, "--get", "core.hooksPath", check=False)
    return result.stdout.strip() if result.returncode == 0 else ""


def _set_isolated_global_hooks_path(repo, value):
    subprocess.run(
        ["git", "config", "--global", "core.hooksPath", value],
        capture_output=True,
        text=True,
        env=_isolated_env(Path(repo)),
        check=True,
    )


def _set_isolated_system_hooks_path(repo, value):
    # GIT_CONFIG_SYSTEM points at a temporary file under the test HOME.
    # This exercises system scope without reading or mutating host config.
    subprocess.run(
        ["git", "config", "--system", "core.hooksPath", value],
        capture_output=True,
        text=True,
        env=_isolated_env(Path(repo)),
        check=True,
    )


# ---------------------------------------------------------------------------
# Fixtures / repo builders
# ---------------------------------------------------------------------------


@pytest.fixture
def harness(tmp_path, shell):
    """Seed repo + bare remote + clean clone WITH ARES hooks installed."""
    return _build_harness(tmp_path, shell)


def _build_harness(tmp_path, shell_exe):
    seed = _init_repo(tmp_path / "seed")
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    _git(seed, "push", "-q", str(remote), "main")
    clone = tmp_path / "clone"
    _git(tmp_path, "clone", "-q", str(remote), str(clone))
    _git(clone, "config", "user.name", "ARES Test")
    _git(clone, "config", "user.email", "test@example.invalid")
    _copy_hooks(clone)
    _copy_installer(clone)
    _copy_uninstaller(clone)
    result = _install(clone, shell_exe)
    assert result.returncode == 0, result.stderr
    return {"seed": seed, "remote": remote, "clone": clone}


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
    """Copy ARES hook scripts into a repo's .githooks directory (the
    tracked source the installer copies from)."""
    hooks_dir = repo / ".githooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    for name in ("pre-commit", "pre-push"):
        shutil.copy2(REPO_ROOT / ".githooks" / name, hooks_dir / name)


def _copy_installer(repo):
    scripts_dir = repo / "scripts"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(
        REPO_ROOT / "scripts" / "install_git_hooks.sh",
        scripts_dir / "install_git_hooks.sh",
    )
    return scripts_dir


def _copy_uninstaller(repo):
    scripts_dir = repo / "scripts"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(
        REPO_ROOT / "scripts" / "uninstall_git_hooks.sh",
        scripts_dir / "uninstall_git_hooks.sh",
    )
    return scripts_dir


def _copy_installer_ps(repo):
    scripts_dir = repo / "scripts"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(
        REPO_ROOT / "scripts" / "install_git_hooks.ps1",
        scripts_dir / "install_git_hooks.ps1",
    )
    shutil.copy2(
        REPO_ROOT / "scripts" / "uninstall_git_hooks.ps1",
        scripts_dir / "uninstall_git_hooks.ps1",
    )
    return scripts_dir


def _commit(repo, text, message):
    (repo / "file.txt").write_text(text, encoding="utf-8")
    _git(repo, "add", "file.txt")
    return _git(repo, "commit", "-q", "-m", message, check=False)


def _remote_sha(remote, ref):
    return _git(remote, "rev-parse", ref).stdout.strip()


def _push(clone, remote, refspec):
    return _git(clone, "push", str(remote), refspec, check=False)


# ============================================================================
# pre-push: main is unreachable
# ============================================================================


def test_push_to_main_rejected(tmp_path, shell):
    harness = _build_harness(tmp_path, shell)
    clone, remote = harness["clone"], harness["remote"]
    _git(clone, "switch", "-qc", "feature")
    assert _commit(clone, "two\n", "feature work").returncode == 0
    result = _push(clone, remote, "feature:refs/heads/main")
    assert result.returncode != 0
    assert "blocked by the local governance hook" in result.stderr


def test_head_push_to_main_rejected(tmp_path, shell):
    harness = _build_harness(tmp_path, shell)
    clone, remote = harness["clone"], harness["remote"]
    _git(clone, "switch", "-qc", "feature-b")
    assert _commit(clone, "two\n", "feature work").returncode == 0
    result = _push(clone, remote, "HEAD:refs/heads/main")
    assert result.returncode != 0


def test_deletion_of_main_rejected(tmp_path, shell):
    harness = _build_harness(tmp_path, shell)
    clone, remote = harness["clone"], harness["remote"]
    result = _push(clone, remote, ":refs/heads/main")
    assert result.returncode != 0
    assert _remote_sha(remote, "refs/heads/main")


# ============================================================================
# pre-push: feature branches flow normally
# ============================================================================


def test_new_feature_branch_accepted(tmp_path, shell):
    harness = _build_harness(tmp_path, shell)
    clone, remote = harness["clone"], harness["remote"]
    _git(clone, "switch", "-qc", "feature-new")
    assert _commit(clone, "two\n", "feature work").returncode == 0
    result = _push(clone, remote, "feature-new")
    assert result.returncode == 0, result.stderr
    assert _remote_sha(remote, "refs/heads/feature-new")


def test_fast_forward_feature_update_accepted(tmp_path, shell):
    harness = _build_harness(tmp_path, shell)
    clone, remote = harness["clone"], harness["remote"]
    _git(clone, "switch", "-qc", "feature-ff")
    assert _commit(clone, "two\n", "one").returncode == 0
    assert _push(clone, remote, "feature-ff").returncode == 0
    assert _commit(clone, "three\n", "two").returncode == 0
    result = _push(clone, remote, "feature-ff")
    assert result.returncode == 0, result.stderr


def test_non_fast_forward_feature_update_rejected(tmp_path, shell):
    harness = _build_harness(tmp_path, shell)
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


# ============================================================================
# pre-commit
# ============================================================================


def test_commit_on_main_rejected(tmp_path, shell):
    harness = _build_harness(tmp_path, shell)
    clone = harness["clone"]
    _git(clone, "switch", "-q", "main")
    result = _commit(clone, "main work\n", "should fail")
    assert result.returncode != 0
    assert "commits on 'main' are blocked" in result.stderr


def test_commit_on_feature_branch_accepted(tmp_path, shell):
    harness = _build_harness(tmp_path, shell)
    clone = harness["clone"]
    _git(clone, "switch", "-qc", "feature-ok")
    result = _commit(clone, "feature work\n", "should pass")
    assert result.returncode == 0, result.stderr


def test_detached_head_commit_not_rejected(tmp_path, shell):
    harness = _build_harness(tmp_path, shell)
    clone = harness["clone"]
    _git(clone, "switch", "-q", "--detach", "HEAD")
    result = _commit(clone, "detached work\n", "detached")
    assert result.returncode == 0, result.stderr


# ============================================================================
# Installer behaviour
# ============================================================================


def test_installer_copies_to_git_hooks_directory(tmp_path, shell):
    """Installer copies hooks to `git rev-parse --git-path hooks` and
    never sets core.hooksPath at any scope."""
    repo = _init_repo(tmp_path / "dest-repo")
    _copy_hooks(repo)
    _copy_installer(repo)

    first = _install(repo, shell)
    assert first.returncode == 0, first.stderr

    hooks_dir = _hooks_dir(repo)
    assert (hooks_dir / "pre-commit").exists()
    assert (hooks_dir / "pre-push").exists()
    assert (hooks_dir / "pre-commit").read_bytes() == (
        repo / ".githooks" / "pre-commit"
    ).read_bytes()
    assert os.access(hooks_dir / "pre-commit", os.X_OK)

    assert _config_get(repo, "--local") == ""
    assert _config_get(repo, "--global") == ""


def test_installer_idempotent_second_run(tmp_path, shell):
    """Second run succeeds and changes nothing."""
    repo = _init_repo(tmp_path / "idempotent-repo")
    _copy_hooks(repo)
    _copy_installer(repo)

    first = _install(repo, shell)
    assert first.returncode == 0, first.stderr
    hooks_dir = _hooks_dir(repo)
    before = (hooks_dir / "pre-commit").read_bytes()

    second = _install(repo, shell)
    assert second.returncode == 0, second.stderr
    assert "already installed" in second.stdout
    assert (hooks_dir / "pre-commit").read_bytes() == before
    assert _config_get(repo, "--local") == ""


def test_installer_rejects_non_root_directory(tmp_path, shell):
    repo = _init_repo(tmp_path / "subdir-repo")
    _copy_hooks(repo)
    _copy_installer(repo)
    result = _run([shell, "install_git_hooks.sh"], cwd=repo / "scripts")
    assert result.returncode != 0
    assert "repository root" in result.stderr


def _collision_test(tmp_path, shell, hook_name):
    repo = _init_repo(tmp_path / f"collision-{hook_name}")
    _copy_hooks(repo)
    _copy_installer(repo)
    # Plant a differing custom hook at the DESTINATION (Git hooks dir),
    # which is where a real user's hook would collide.
    hooks_dir = _hooks_dir(repo)
    hooks_dir.mkdir(parents=True, exist_ok=True)
    custom = hooks_dir / hook_name
    custom.write_text("# custom user hook\n", encoding="utf-8")
    custom.chmod(0o755)

    result = _install(repo, shell)
    assert result.returncode != 0, f"installer must refuse {hook_name} collision"
    # Atomic: neither hook installed/overwritten.
    assert custom.read_text(encoding="utf-8") == "# custom user hook\n"
    other = "pre-push" if hook_name == "pre-commit" else "pre-commit"
    assert not (hooks_dir / other).exists()


def test_installer_rejects_custom_pre_commit_collision(tmp_path, shell):
    _collision_test(tmp_path, shell, "pre-commit")


def test_installer_rejects_custom_pre_push_collision(tmp_path, shell):
    _collision_test(tmp_path, shell, "pre-push")


def test_installer_detects_global_hooks_path_override(tmp_path, shell):
    """Refuse (installing nothing) when global core.hooksPath is set,
    and leave that global setting untouched. Uses the isolated global
    config only — the developer's real ~/.gitconfig is never touched."""
    repo = _init_repo(tmp_path / "global-override-repo")
    _copy_hooks(repo)
    _copy_installer(repo)
    default_hooks = _hooks_dir(repo)
    _set_isolated_global_hooks_path(repo, ".githooks")

    result = _install(repo, shell)
    assert result.returncode != 0
    assert not (default_hooks / "pre-commit").exists()
    assert not (default_hooks / "pre-push").exists()
    assert _config_get(repo, "--global") == ".githooks"
    assert _config_get(repo, "--local") == ""


def test_installer_detects_system_hooks_path_override(tmp_path, shell):
    repo = _init_repo(tmp_path / "system-override-repo")
    _copy_hooks(repo)
    _copy_installer(repo)
    default_hooks = _hooks_dir(repo)
    _set_isolated_system_hooks_path(repo, ".githooks")

    result = _install(repo, shell)
    assert result.returncode != 0
    assert not (default_hooks / "pre-commit").exists()
    assert not (default_hooks / "pre-push").exists()
    assert _config_get(repo, "--system") == ".githooks"
    assert _config_get(repo, "--global") == ""
    assert _config_get(repo, "--local") == ""


def test_installer_detects_worktree_hooks_path_override(tmp_path, shell):
    repo = _init_repo(tmp_path / "worktree-override-repo")
    _copy_hooks(repo)
    _copy_installer(repo)
    default_hooks = _hooks_dir(repo)
    _git(repo, "config", "extensions.worktreeConfig", "true")
    _git(repo, "config", "--worktree", "core.hooksPath", ".githooks")

    result = _install(repo, shell)
    assert result.returncode != 0
    assert not (default_hooks / "pre-commit").exists()
    assert not (default_hooks / "pre-push").exists()
    assert _config_get(repo, "--worktree") == ".githooks"
    assert _config_get(repo, "--local") == ""


def test_installer_rolls_back_partial_publication(tmp_path, shell):
    repo = _init_repo(tmp_path / "rollback-repo")
    _copy_hooks(repo)
    _copy_installer(repo)
    hooks_dir = _hooks_dir(repo)

    result = _install(
        repo,
        shell,
        env={"ARES_INSTALL_TEST_FAIL_AFTER_FIRST_PUBLISH": "1"},
    )
    assert result.returncode != 0
    assert not (hooks_dir / "pre-commit").exists()
    assert not (hooks_dir / "pre-push").exists()
    assert not list(hooks_dir.glob(".ares-*"))


def test_installer_refuses_destination_created_after_preflight(tmp_path, shell):
    repo = _init_repo(tmp_path / "late-collision-repo")
    _copy_hooks(repo)
    _copy_installer(repo)
    hooks_dir = _hooks_dir(repo)

    result = _install(
        repo,
        shell,
        env={"ARES_INSTALL_TEST_CREATE_CUSTOM_AFTER_FIRST_PUBLISH": "1"},
    )
    custom = hooks_dir / "pre-push"
    assert result.returncode != 0
    assert not (hooks_dir / "pre-commit").exists()
    assert custom.read_text(encoding="utf-8") == "# custom hook created after preflight\n"
    assert not list(hooks_dir.glob(".ares-*"))


def test_installer_detects_local_hooks_path_override(tmp_path, shell):
    repo = _init_repo(tmp_path / "local-override-repo")
    _copy_hooks(repo)
    _copy_installer(repo)
    _git(repo, "config", "core.hooksPath", ".githooks")

    result = _install(repo, shell)
    assert result.returncode != 0
    # Destination is .git/hooks (default), where nothing may be installed.
    default_hooks = repo / ".git" / "hooks"
    assert not (default_hooks / "pre-commit").exists()
    assert not (default_hooks / "pre-push").exists()
    assert _config_get(repo, "--local") == ".githooks"


def test_installer_no_config_mutation_any_scope(tmp_path, shell):
    repo = _init_repo(tmp_path / "no-mutation-repo")
    _copy_hooks(repo)
    _copy_installer(repo)

    before_global = _config_get(repo, "--global")
    before_local = _config_get(repo, "--local")

    result = _install(repo, shell)
    assert result.returncode == 0, result.stderr

    assert _config_get(repo, "--global") == before_global
    assert _config_get(repo, "--local") == before_local


# ============================================================================
# Linked worktrees (real `git worktree add`)
#
# Verified empirically (Git 2.49 for Windows; same upstream semantics):
# without core.hooksPath, `git rev-parse --git-path hooks` in a linked
# worktree resolves to the COMMON hooks directory
# (<main>/.git/hooks), and Git executes hooks from there. A marker hook
# placed only under .git/worktrees/<name>/hooks never runs. Per-worktree
# hook isolation is therefore impossible without core.hooksPath, which
# the design forbids. These tests assert the real shared behaviour
# end-to-end with real commits, not rev-parse strings.
# ============================================================================


def _linked_setup(tmp_path):
    main_repo = _init_repo(tmp_path / "main-wt")
    _copy_hooks(main_repo)
    _copy_installer(main_repo)
    _copy_uninstaller(main_repo)
    linked = tmp_path / "linked-wt"
    _git(main_repo, "worktree", "add", "-q", "-b", "linked-feature", str(linked))
    # Copy hook sources and install scripts into the linked worktree too:
    # the same-repo hooks source is a sibling directory (untracked), so the
    # linked tree cannot reach it unless copied. In a real clone, the tracked
    # sources live in the branch/ tree and are present in both worktrees.
    _copy_hooks(linked)
    _copy_installer(linked)
    _copy_uninstaller(linked)
    return main_repo, linked


def test_linked_worktree_shares_hooks_directory(tmp_path, shell):
    """Both worktrees resolve --git-path hooks to the same common dir,
    and a hook installed from main blocks a commit on 'main' made from
    the linked worktree (real git commit), documenting the shared
    limitation: Git executes hooks from the common hooks directory."""
    main_repo, linked = _linked_setup(tmp_path)

    assert _hooks_dir(main_repo) == _hooks_dir(linked)

    assert _install(main_repo, shell).returncode == 0
    # 'main' cannot be checked out in two worktrees at once. Free it in
    # the main worktree, then check it out in the linked worktree: a
    # commit on 'main' there must be blocked by the hook installed
    # from main -- proving execution comes from the shared directory.
    _git(main_repo, "switch", "-q", "--detach", "HEAD")
    _git(linked, "switch", "-q", "main")
    result = _commit(linked, "linked main work\n", "should fail")
    assert result.returncode != 0
    assert "commits on 'main' are blocked" in result.stderr
    # And a feature-branch commit in the linked worktree passes through
    # the same shared hooks directory.
    _git(linked, "switch", "-q", "linked-feature")
    assert _commit(linked, "linked feature work\n", "ok").returncode == 0


def test_linked_worktree_install_from_linked_covers_main(tmp_path, shell):
    """Installing from the linked worktree installs into the same
    common directory, so main is then blocked too (no isolation)."""
    main_repo, linked = _linked_setup(tmp_path)

    assert _install(linked, shell).returncode == 0
    assert (_hooks_dir(main_repo) / "pre-commit").exists()

    result = _commit(main_repo, "main work\n", "should fail")
    assert result.returncode != 0


def test_linked_worktree_uninstall_from_anywhere_removes_shared_hooks(
    tmp_path, shell
):
    """Uninstalling from the linked worktree removes the shared hooks
    for the whole repository (there is no per-worktree copy to preserve
    separately) — documented shared behaviour."""
    main_repo, linked = _linked_setup(tmp_path)

    assert _install(main_repo, shell).returncode == 0
    assert _uninstall(linked, shell).returncode == 0
    assert not (_hooks_dir(main_repo) / "pre-commit").exists()
    assert not (_hooks_dir(main_repo) / "pre-push").exists()


# ============================================================================
# Uninstaller behaviour
# ============================================================================


def test_uninstaller_removes_unchanged_ares_hooks(tmp_path, shell):
    repo = _init_repo(tmp_path / "uninstall-clean-repo")
    _copy_hooks(repo)
    _copy_installer(repo)
    _copy_uninstaller(repo)

    assert _install(repo, shell).returncode == 0
    result = _uninstall(repo, shell)
    assert result.returncode == 0, result.stderr

    hooks_dir = _hooks_dir(repo)
    assert not (hooks_dir / "pre-commit").exists()
    assert not (hooks_dir / "pre-push").exists()


def test_uninstaller_preserves_modified_hook(tmp_path, shell):
    repo = _init_repo(tmp_path / "uninstall-modified-repo")
    _copy_hooks(repo)
    _copy_installer(repo)
    _copy_uninstaller(repo)

    assert _install(repo, shell).returncode == 0
    hooks_dir = _hooks_dir(repo)
    pre_commit = hooks_dir / "pre-commit"
    modified = pre_commit.read_text(encoding="utf-8") + "# modified\n"
    pre_commit.write_text(modified, encoding="utf-8")

    result = _uninstall(repo, shell)
    assert result.returncode == 0, result.stderr
    assert pre_commit.exists()
    assert pre_commit.read_text(encoding="utf-8") == modified
    # The unmodified pre-push hook is still removed.
    assert not (hooks_dir / "pre-push").exists()


def test_uninstaller_preserves_unrelated_custom_hooks(tmp_path, shell):
    repo = _init_repo(tmp_path / "uninstall-unrelated-repo")
    _copy_hooks(repo)
    _copy_installer(repo)
    _copy_uninstaller(repo)

    assert _install(repo, shell).returncode == 0
    hooks_dir = _hooks_dir(repo)
    unrelated = hooks_dir / "unrelated-hook.sh"
    unrelated.write_text("# unrelated custom hook\n", encoding="utf-8")
    unrelated.chmod(0o755)

    result = _uninstall(repo, shell)
    assert result.returncode == 0, result.stderr
    assert unrelated.exists()
    assert not (hooks_dir / "pre-commit").exists()


def test_uninstaller_preserves_symlinked_hook(tmp_path, shell):
    repo = _init_repo(tmp_path / "uninstall-symlink-repo")
    _copy_hooks(repo)
    _copy_uninstaller(repo)
    hooks_dir = _hooks_dir(repo)
    hooks_dir.mkdir(parents=True, exist_ok=True)

    target = tmp_path / "custom-pre-commit-target"
    shutil.copy2(REPO_ROOT / ".githooks" / "pre-commit", target)
    target.chmod(0o755)
    link = hooks_dir / "pre-commit"
    link.symlink_to(target)

    result = _uninstall(repo, shell)
    assert result.returncode == 0, result.stderr
    assert link.is_symlink()
    assert target.exists()
    assert target.read_bytes() == (REPO_ROOT / ".githooks" / "pre-commit").read_bytes()


def test_uninstaller_idempotent_when_absent(tmp_path, shell):
    repo = _init_repo(tmp_path / "uninstall-absent-repo")
    _copy_hooks(repo)
    _copy_uninstaller(repo)

    first = _uninstall(repo, shell)
    assert first.returncode == 0, first.stderr
    second = _uninstall(repo, shell)
    assert second.returncode == 0, second.stderr


def test_uninstaller_no_config_mutation(tmp_path, shell):
    repo = _init_repo(tmp_path / "uninstall-no-config-repo")
    _copy_hooks(repo)
    _copy_installer(repo)
    _copy_uninstaller(repo)

    assert _install(repo, shell).returncode == 0
    assert _uninstall(repo, shell).returncode == 0

    assert _config_get(repo, "--global") == ""
    assert _config_get(repo, "--local") == ""


# ============================================================================
# PowerShell installer/uninstaller (Windows only, real execution)
# ============================================================================


@pytest.fixture
def powershell():
    if os.name != "nt":
        pytest.skip("Windows PowerShell not available")
    exe = shutil.which("powershell") or shutil.which("pwsh")
    if exe is None:
        pytest.skip("Windows PowerShell not available")
    return exe


def _ps(powershell_exe, script, repo, env=None):
    return _run(
        [powershell_exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script],
        cwd=repo,
        env=env,
    )


def test_powershell_installer_installs_and_is_idempotent(tmp_path, powershell):
    repo = _init_repo(tmp_path / "ps-install-repo")
    _copy_hooks(repo)
    _copy_installer_ps(repo)

    first = _ps(powershell, "scripts/install_git_hooks.ps1", repo)
    assert first.returncode == 0, first.stderr + first.stdout
    hooks_dir = _hooks_dir(repo)
    assert (hooks_dir / "pre-commit").exists()
    assert (hooks_dir / "pre-push").exists()
    assert _config_get(repo, "--local") == ""

    second = _ps(powershell, "scripts/install_git_hooks.ps1", repo)
    assert second.returncode == 0, second.stderr + second.stdout


def test_powershell_installer_rolls_back_partial_publication(tmp_path, powershell):
    repo = _init_repo(tmp_path / "ps-rollback-repo")
    _copy_hooks(repo)
    _copy_installer_ps(repo)
    hooks_dir = _hooks_dir(repo)

    result = _ps(
        powershell,
        "scripts/install_git_hooks.ps1",
        repo,
        env={"ARES_INSTALL_TEST_FAIL_AFTER_FIRST_PUBLISH": "1"},
    )
    assert result.returncode != 0
    assert not (hooks_dir / "pre-commit").exists()
    assert not (hooks_dir / "pre-push").exists()
    assert not list(hooks_dir.glob(".ares-*"))


def test_powershell_installer_refuses_destination_created_after_preflight(
    tmp_path, powershell
):
    repo = _init_repo(tmp_path / "ps-late-collision")
    _copy_hooks(repo)
    _copy_installer_ps(repo)
    hooks_dir = _hooks_dir(repo)

    result = _ps(
        powershell,
        "scripts/install_git_hooks.ps1",
        repo,
        env={"ARES_INSTALL_TEST_CREATE_CUSTOM_AFTER_FIRST_PUBLISH": "1"},
    )
    custom = hooks_dir / "pre-push"
    assert result.returncode != 0
    assert not (hooks_dir / "pre-commit").exists()
    assert custom.read_text(encoding="utf-8") == "# custom hook created after preflight"
    assert not list(hooks_dir.glob(".ares-*"))


def test_powershell_installer_detects_system_hooks_path_override(tmp_path, powershell):
    repo = _init_repo(tmp_path / "ps-system-override")
    _copy_hooks(repo)
    _copy_installer_ps(repo)
    default_hooks = _hooks_dir(repo)
    _set_isolated_system_hooks_path(repo, ".githooks")

    result = _ps(powershell, "scripts/install_git_hooks.ps1", repo)
    assert result.returncode != 0
    assert not (default_hooks / "pre-commit").exists()
    assert not (default_hooks / "pre-push").exists()
    assert _config_get(repo, "--system") == ".githooks"


def test_powershell_installer_detects_worktree_hooks_path_override(tmp_path, powershell):
    repo = _init_repo(tmp_path / "ps-worktree-override")
    _copy_hooks(repo)
    _copy_installer_ps(repo)
    default_hooks = _hooks_dir(repo)
    _git(repo, "config", "extensions.worktreeConfig", "true")
    _git(repo, "config", "--worktree", "core.hooksPath", ".githooks")

    result = _ps(powershell, "scripts/install_git_hooks.ps1", repo)
    assert result.returncode != 0
    assert not (default_hooks / "pre-commit").exists()
    assert not (default_hooks / "pre-push").exists()
    assert _config_get(repo, "--worktree") == ".githooks"


def test_powershell_installer_detects_local_hooks_path_override(tmp_path, powershell):
    repo = _init_repo(tmp_path / "ps-local-override")
    _copy_hooks(repo)
    _copy_installer_ps(repo)
    _git(repo, "config", "core.hooksPath", ".githooks")

    result = _ps(powershell, "scripts/install_git_hooks.ps1", repo)
    assert result.returncode != 0
    assert _config_get(repo, "--local") == ".githooks"
    assert not (repo / ".git" / "hooks" / "pre-commit").exists()


def test_powershell_installer_detects_global_hooks_path_override(tmp_path, powershell):
    repo = _init_repo(tmp_path / "ps-global-override")
    _copy_hooks(repo)
    _copy_installer_ps(repo)
    default_hooks = _hooks_dir(repo)
    _set_isolated_global_hooks_path(repo, ".githooks")

    result = _ps(powershell, "scripts/install_git_hooks.ps1", repo)
    assert result.returncode != 0
    assert not (default_hooks / "pre-commit").exists()
    assert _config_get(repo, "--global") == ".githooks"


def test_powershell_installer_rejects_collision(tmp_path, powershell):
    repo = _init_repo(tmp_path / "ps-collision-repo")
    _copy_hooks(repo)
    _copy_installer_ps(repo)
    hooks_dir = _hooks_dir(repo)
    hooks_dir.mkdir(parents=True, exist_ok=True)
    (hooks_dir / "pre-commit").write_text("# custom\n", encoding="utf-8")

    result = _ps(powershell, "scripts/install_git_hooks.ps1", repo)
    assert result.returncode != 0
    assert (hooks_dir / "pre-commit").read_text(encoding="utf-8") == "# custom\n"
    assert not (hooks_dir / "pre-push").exists()


def test_powershell_uninstaller_removes_and_preserves(tmp_path, powershell):
    repo = _init_repo(tmp_path / "ps-uninstall-repo")
    _copy_hooks(repo)
    _copy_installer_ps(repo)

    assert _ps(powershell, "scripts/install_git_hooks.ps1", repo).returncode == 0
    hooks_dir = _hooks_dir(repo)

    # Modify one hook: uninstall must preserve it, remove the other.
    pre_commit = hooks_dir / "pre-commit"
    modified = pre_commit.read_text(encoding="utf-8") + "# modified\n"
    pre_commit.write_text(modified, encoding="utf-8")

    result = _ps(powershell, "scripts/uninstall_git_hooks.ps1", repo)
    assert result.returncode == 0, result.stderr + result.stdout
    assert pre_commit.exists()
    assert pre_commit.read_text(encoding="utf-8") == modified
    assert not (hooks_dir / "pre-push").exists()
    assert _config_get(repo, "--local") == ""


if __name__ == "__main__":
    pytest.main([__file__, "-v"])