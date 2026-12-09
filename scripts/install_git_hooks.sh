#!/bin/sh
# Install ARES local governance hooks for THIS repository checkout only.
# Sets core.hooksPath in local (.git/config) scope -- never global.
# Local config is stored in the common Git directory, so it is shared by
# linked worktrees of this repository; the relative path ".githooks" is
# resolved from each worktree root (the hook working directory), so every
# worktree uses its own .githooks/ files. Run from the repository root.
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

for hook in .githooks/pre-commit .githooks/pre-push; do
    if [ ! -f "$hook" ]; then
        echo "error: required hook file is missing: $hook" >&2
        exit 1
    fi
done

chmod +x .githooks/pre-commit .githooks/pre-push 2>/dev/null || true

git config --local core.hooksPath .githooks

echo "Installed local governance hooks (local scope only):"
echo "  core.hooksPath = $(git config --local --get core.hooksPath)"
echo "Scope: $(git config --local --show-origin --get core.hooksPath)"
echo "To remove: git config --local --unset core.hooksPath"
