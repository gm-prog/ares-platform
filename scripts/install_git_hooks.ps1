# Install ARES local governance hooks for THIS repository checkout only.
# Sets core.hooksPath in local (.git/config) scope -- never global.
# Local config is stored in the common Git directory, so it is shared by
# linked worktrees of this repository; the relative path ".githooks" is
# resolved from each worktree root (the hook working directory), so every
# worktree uses its own .githooks/ files. Run from the repository root.
$ErrorActionPreference = "Stop"

$root = (git rev-parse --show-toplevel 2>$null)
if (-not $root) {
    Write-Error "error: not inside a Git repository."
    exit 1
}
if ((Resolve-Path $PWD.Path).Path -ne (Resolve-Path $root).Path) {
    Write-Error "error: run this installer from the repository root: $root"
    exit 1
}

foreach ($hook in @(".githooks/pre-commit", ".githooks/pre-push")) {
    if (-not (Test-Path $hook)) {
        Write-Error "error: required hook file is missing: $hook"
        exit 1
    }
}

# Git for Windows does not need the Unix executable bit, but set it when a
# POSIX shell is available (e.g. Git Bash) so the same checkout works there.
$bash = Get-Command bash -ErrorAction SilentlyContinue
if ($bash) {
    & $bash.Source -lc "chmod +x .githooks/pre-commit .githooks/pre-push" 2>$null | Out-Null
}

git config --local core.hooksPath .githooks
if ($LASTEXITCODE -ne 0) { Write-Error "error: git config failed."; exit 1 }

Write-Host "Installed local governance hooks (local scope only):"
Write-Host "  core.hooksPath = $(git config --local --get core.hooksPath)"
Write-Host "Scope: $(git config --local --show-origin --get core.hooksPath)"
Write-Host "To remove: git config --local --unset core.hooksPath"
