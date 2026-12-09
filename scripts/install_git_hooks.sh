#!/bin/sh
# Install ARES local governance hooks for THIS repository checkout only.
# Copies hook scripts to Git's hooks directory, discovered via
# `git rev-parse --git-path hooks`. Does NOT set core.hooksPath, so no
# shared configuration is created or modified.
#
# Important (verified empirically, Git 2.49 for Windows and upstream Git
# behaviour): WITHOUT core.hooksPath, Git executes hooks from the COMMON
# hooks directory (<common-dir>/hooks). Linked worktrees share that
# directory; a hooks directory under .git/worktrees/<name>/hooks is never
# executed. Installation from any worktree of the same repository therefore
# takes effect in all of them. There is no supported per-worktree hook
# isolation without setting core.hooksPath, which this installer refuses
# to do. Run from the repository root.
set -eu

root=$(git rev-parse --show-toplevel 2>/dev/null) || {
    echo "error: not inside a Git repository." >&2
    exit 1
}
here=$(pwd -P)
root_resolved=$(cd "$root" && pwd -P)
if [ "$here" != "$root_resolved" ]; then
    echo "error: run this installer from the repository root: $root" >&2
    exit 1
fi

# Check for effective core.hooksPath configuration BEFORE installation.
# `git config --get` exits 1 when unset; `set -e` must not abort on that.
hooks_path=$(git config --get core.hooksPath 2>/dev/null) || hooks_path=""
if [ -n "$hooks_path" ]; then
    echo "error: core.hooksPath is already configured at: $hooks_path" >&2
    echo "Git would use that directory instead of its default hooks directory." >&2
    echo "Refusing to install ARES hooks. To proceed, remove the core.hooksPath setting." >&2
    exit 1
fi

# Determine Git's hooks directory (the common hooks directory shared by
# linked worktrees). With core.hooksPath unset this is
# `git rev-parse --git-common-dir`/hooks. Resolve to an absolute path
# (the installer runs from the repository root).
hooks_dir=$(git rev-parse --git-path hooks)
# Treat absolute POSIX and Windows drive paths (e.g. C:/...) as already
# absolute; otherwise resolve relative to the repository root.
case "$hooks_dir" in
    /*|[A-Za-z]:/*|[A-Za-z]:\*) ;;
    *) hooks_dir="$(pwd -P)/$hooks_dir" ;;
esac

# Source hook files must exist before anything is touched.
src_pre_commit="$root/.githooks/pre-commit"
src_pre_push="$root/.githooks/pre-push"
for src in "$src_pre_commit" "$src_pre_push"; do
    if [ ! -f "$src" ]; then
        echo "error: required hook file is missing: $src" >&2
        exit 1
    fi
done

dst_pre_commit="$hooks_dir/pre-commit"
dst_pre_push="$hooks_dir/pre-push"

# Collision preflight for BOTH hooks before copying either: if a hook
# already exists at a destination with different content, refuse and
# install neither (atomic refusal; existing hooks are preserved).
# Iterate over hook names directly: each src is computed from the repo
# root, avoiding a colon-separated pair list whose ${pair%%:*} split
# breaks on a drive-letter colon (e.g. C:/...) in Windows paths.
for hook_name in pre-commit pre-push; do
    src="$root/.githooks/$hook_name"
    dst="$hooks_dir/$hook_name"
    if [ -e "$dst" ] && ! cmp -s "$src" "$dst"; then
        echo "error: existing hook differs from the tracked ARES hook: $dst" >&2
        echo "Refusing to overwrite it. No hooks were installed." >&2
        echo "Back up or remove that file yourself, then re-run this installer." >&2
        exit 1
    fi
done

# Idempotence: both destinations already present with identical content
# and executable -> nothing to do.
already_installed=1
for dst in "$dst_pre_commit" "$dst_pre_push"; do
    if [ ! -f "$dst" ] || [ ! -x "$dst" ]; then
        already_installed=0
    fi
done
if [ "$already_installed" = "1" ]; then
    echo "ARES governance hooks are already installed (idempotent)."
    echo "  $dst_pre_commit"
    echo "  $dst_pre_push"
    echo "To reinstall or change: remove the existing hooks and run this installer again."
    exit 0
fi

# Ensure the directory exists, then copy hook scripts into it.
mkdir -p "$hooks_dir"
cp -p "$src_pre_commit" "$dst_pre_commit"
cp -p "$src_pre_push" "$dst_pre_push"
chmod +x "$dst_pre_commit" "$dst_pre_push"

echo "Installed ARES governance hooks to Git's hooks directory:"
echo "  $dst_pre_commit"
echo "  $dst_pre_push"
echo "Note: this directory is shared by all linked worktrees of this repository."
echo "To uninstall: run scripts/uninstall_git_hooks.sh from the repository root."
