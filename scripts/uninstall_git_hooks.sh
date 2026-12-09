#!/bin/sh
# Uninstall ARES governance hooks from Git's hooks directory.
# Without core.hooksPath this is the COMMON hooks directory, shared by
# linked worktrees: removing hooks here affects the whole repository.
# Do NOT set, unset, or modify core.hooksPath at any scope.
# Removes only ARES-owned hooks whose bytes match the tracked source.
# Preserves modified/replaced user hooks.

set -eu

root=$(git rev-parse --show-toplevel 2>/dev/null) || {
    echo "error: not inside a Git repository." >&2
    exit 1
}

here=$(pwd -P)
root_resolved=$(cd "$root" && pwd -P)
if [ "$here" != "$root_resolved" ]; then
    echo "error: run this uninstaller from the repository root: $root" >&2
    exit 1
fi

# Determine Git's hooks directory (common hooks directory, shared by
# linked worktrees); resolve to an absolute path. Treat POSIX and
# Windows drive paths (e.g. C:/...) as already absolute.
hooks_dir=$(git rev-parse --git-path hooks)
case "$hooks_dir" in
    /*|[A-Za-z]:/*|[A-Za-z]:\\*) ;;
    *) hooks_dir="$(pwd -P)/$hooks_dir" ;;
esac

# Source hook files for comparison.
src_pre_commit="$root/.githooks/pre-commit"
src_pre_push="$root/.githooks/pre-push"

dst_pre_commit="$hooks_dir/pre-commit"
dst_pre_push="$hooks_dir/pre-push"

# Track whether we removed anything.
removed=0

# Uninstall pre-commit if it exists and matches the tracked source.
if [ -L "$dst_pre_commit" ]; then
    echo "Preserved symlink hook: $dst_pre_commit"
elif [ -f "$dst_pre_commit" ]; then
    if cmp -s "$src_pre_commit" "$dst_pre_commit"; then
        rm -f "$dst_pre_commit"
        removed=1
        echo "Removed ARES pre-commit hook: $dst_pre_commit"
    else
        echo "Preserved custom pre-commit hook: $dst_pre_commit (content differs from tracked ARES source)"
    fi
else
    echo "ARES pre-commit hook not found at $dst_pre_commit (already removed or never installed)"
fi

# Uninstall pre-push if it exists and matches the tracked source.
if [ -L "$dst_pre_push" ]; then
    echo "Preserved symlink hook: $dst_pre_push"
elif [ -f "$dst_pre_push" ]; then
    if cmp -s "$src_pre_push" "$dst_pre_push"; then
        rm -f "$dst_pre_push"
        removed=1
        echo "Removed ARES pre-push hook: $dst_pre_push"
    else
        echo "Preserved custom pre-push hook: $dst_pre_push (content differs from tracked ARES source)"
    fi
else
    echo "ARES pre-push hook not found at $dst_pre_push (already removed or never installed)"
fi

if [ "$removed" = "0" ]; then
    echo "ARES governance hooks were not installed (already removed or absent)."
    exit 0
fi

echo "Uninstallation complete. ARES-owned hooks removed; custom hooks preserved."
echo "To re-install: run scripts/install_git_hooks.sh from the repository root."