#!/bin/sh
# Install ARES local governance hooks into Git's common hooks directory.
# This directory is shared by linked worktrees when core.hooksPath is unset.
# The installer never writes, removes, or changes core.hooksPath.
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

# Refuse any effective override before creating or changing hook files.
hooks_path=$(git config --get core.hooksPath 2>/dev/null) || hooks_path=""
if [ -n "$hooks_path" ]; then
    echo "error: core.hooksPath is already configured at: $hooks_path" >&2
    echo "Git would use that directory instead of its default hooks directory." >&2
    echo "Refusing to install ARES hooks. Remove the setting yourself, then retry." >&2
    exit 1
fi

hooks_dir=$(git rev-parse --git-path hooks)
case "$hooks_dir" in
    /*|[A-Za-z]:/*|[A-Za-z]:\\*) ;;
    *) hooks_dir="$(pwd -P)/$hooks_dir" ;;
esac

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

# Preflight both destinations before staging anything. Remember which files
# existed so publication can distinguish a pre-existing ARES hook from a
# new path that appears after preflight.
existing_pre_commit=0
existing_pre_push=0
for hook_name in pre-commit pre-push; do
    src="$root/.githooks/$hook_name"
    dst="$hooks_dir/$hook_name"
    if [ -e "$dst" ] || [ -L "$dst" ]; then
        if [ ! -f "$dst" ] || [ -L "$dst" ] || ! cmp -s "$src" "$dst"; then
            echo "error: existing hook differs from the tracked ARES hook: $dst" >&2
            echo "Refusing to overwrite it. No hooks were installed." >&2
            echo "Back up or remove that file yourself, then re-run this installer." >&2
            exit 1
        fi
        case "$hook_name" in
            pre-commit) existing_pre_commit=1 ;;
            pre-push) existing_pre_push=1 ;;
        esac
    fi
done

# Idempotence: already-correct, executable hooks need no work.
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
    exit 0
fi

mkdir -p "$hooks_dir"

tmp_pre_commit=""
tmp_pre_push=""
published_pre_commit=0
published_pre_push=0
fixed_pre_commit=0
fixed_pre_push=0

cleanup() {
    status=$?
    trap - EXIT HUP INT TERM

    if [ "$status" -ne 0 ]; then
        # Roll back only paths this invocation published (or permission bits
        # it changed), and only while their bytes still match the ARES source.
        if [ "$published_pre_commit" = "1" ] &&
           [ -f "$dst_pre_commit" ] &&
           cmp -s "$src_pre_commit" "$dst_pre_commit"; then
            rm -f "$dst_pre_commit" || echo "warning: could not roll back $dst_pre_commit" >&2
        elif [ "$fixed_pre_commit" = "1" ] &&
             [ -f "$dst_pre_commit" ] &&
             cmp -s "$src_pre_commit" "$dst_pre_commit"; then
            chmod a-x "$dst_pre_commit" || echo "warning: could not restore permissions on $dst_pre_commit" >&2
        fi

        if [ "$published_pre_push" = "1" ] &&
           [ -f "$dst_pre_push" ] &&
           cmp -s "$src_pre_push" "$dst_pre_push"; then
            rm -f "$dst_pre_push" || echo "warning: could not roll back $dst_pre_push" >&2
        elif [ "$fixed_pre_push" = "1" ] &&
             [ -f "$dst_pre_push" ] &&
             cmp -s "$src_pre_push" "$dst_pre_push"; then
            chmod a-x "$dst_pre_push" || echo "warning: could not restore permissions on $dst_pre_push" >&2
        fi
    fi

    [ -z "$tmp_pre_commit" ] || rm -f "$tmp_pre_commit" || true
    [ -z "$tmp_pre_push" ] || rm -f "$tmp_pre_push" || true
    exit "$status"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

# Stage both files in the destination directory (same filesystem), validate
# the staged bytes, and set executable permissions before publishing either.
tmp_pre_commit=$(mktemp "$hooks_dir/.ares-pre-commit.XXXXXX")
tmp_pre_push=$(mktemp "$hooks_dir/.ares-pre-push.XXXXXX")
cp "$src_pre_commit" "$tmp_pre_commit"
cp "$src_pre_push" "$tmp_pre_push"
cmp -s "$src_pre_commit" "$tmp_pre_commit"
cmp -s "$src_pre_push" "$tmp_pre_push"
chmod +x "$tmp_pre_commit" "$tmp_pre_push"

# Publish with link(2): creating a hard link is atomic and fails rather than
# replacing a path that appeared after preflight. Staging files are in the
# same directory, so cross-filesystem links are not involved.
if [ "$existing_pre_commit" = "1" ]; then
    if [ ! -f "$dst_pre_commit" ] || [ -L "$dst_pre_commit" ] ||
       ! cmp -s "$src_pre_commit" "$dst_pre_commit"; then
        echo "error: pre-commit destination changed after preflight: $dst_pre_commit" >&2
        exit 1
    fi
    if [ ! -x "$dst_pre_commit" ]; then
        fixed_pre_commit=1
        chmod +x "$dst_pre_commit"
    fi
else
    # link(2) fails atomically if any path appeared after preflight.
    ln "$tmp_pre_commit" "$dst_pre_commit"
    published_pre_commit=1
fi

# Deterministic fault injection used only by the test suite to prove rollback.
if [ "$(printenv ARES_INSTALL_TEST_FAIL_AFTER_FIRST_PUBLISH 2>/dev/null || true)" = "1" ] &&
   [ "$published_pre_commit" = "1" ]; then
    echo "error: injected test failure after first hook publication." >&2
    exit 1
fi
if [ "$(printenv ARES_INSTALL_TEST_CREATE_CUSTOM_AFTER_FIRST_PUBLISH 2>/dev/null || true)" = "1" ] &&
   [ "$published_pre_commit" = "1" ]; then
    printf '%s\n' '# custom hook created after preflight' > "$dst_pre_push"
    chmod +x "$dst_pre_push"
fi

if [ "$existing_pre_push" = "1" ]; then
    if [ ! -f "$dst_pre_push" ] || [ -L "$dst_pre_push" ] ||
       ! cmp -s "$src_pre_push" "$dst_pre_push"; then
        echo "error: pre-push destination changed after preflight: $dst_pre_push" >&2
        exit 1
    fi
    if [ ! -x "$dst_pre_push" ]; then
        fixed_pre_push=1
        chmod +x "$dst_pre_push"
    fi
else
    # link(2) fails atomically if any path appeared after preflight.
    ln "$tmp_pre_push" "$dst_pre_push"
    published_pre_push=1
fi

echo "Installed ARES governance hooks to Git's common hooks directory:"
echo "  $dst_pre_commit"
echo "  $dst_pre_push"
echo "Note: this directory is shared by all linked worktrees of this repository."
echo "A failed second publication triggers best-effort rollback; this is not a"
echo "filesystem-wide atomic transaction. Staged temporary files are cleaned."
echo "To uninstall: run scripts/uninstall_git_hooks.sh from the repository root."
