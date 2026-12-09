# Install ARES local governance hooks for THIS repository checkout only.
# Copies hook scripts to Git's hooks directory, discovered via
# `git rev-parse --git-path hooks`. Does NOT set core.hooksPath, so no
# shared configuration is created or modified.
#
# Important (verified empirically, Git 2.49 for Windows): WITHOUT
# core.hooksPath, Git executes hooks from the COMMON hooks directory
# (<common-dir>/hooks). Linked worktrees share that directory; a hooks
# directory under .git/worktrees/<name>/hooks is never executed.
# Installation from any worktree therefore takes effect in all of them.
# Run from the repository root.
$ErrorActionPreference = "Stop"

# Compare two files byte-for-byte. Get-FileHash is not available in
# every Windows PowerShell environment (observed on CI), so rely only
# on .NET APIs that exist in Windows PowerShell 5.1 and PowerShell 7.
function Test-SameFile {
    param([string]$Left, [string]$Right)
    $leftBytes = [System.IO.File]::ReadAllBytes($Left)
    $rightBytes = [System.IO.File]::ReadAllBytes($Right)
    if ($leftBytes.Length -ne $rightBytes.Length) { return $false }
    for ($i = 0; $i -lt $leftBytes.Length; $i++) {
        if ($leftBytes[$i] -ne $rightBytes[$i]) { return $false }
    }
    return $true
}

$root = (git rev-parse --show-toplevel 2>$null)
if (-not $root) {
    Write-Error "error: not inside a Git repository."
    exit 1
}
if ((Resolve-Path $PWD.Path).Path -ne (Resolve-Path $root).Path) {
    Write-Error "error: run this installer from the repository root: $root"
    exit 1
}

# Check for effective core.hooksPath configuration BEFORE installation.
$hooks_path = git config --get core.hooksPath 2>$null
if ($hooks_path) {
    Write-Error "core.hooksPath is already configured at: $hooks_path"
    Write-Error "Git would use that directory instead of its default hooks directory."
    Write-Error "Refusing to install ARES hooks. To proceed, remove the core.hooksPath setting."
    exit 1
}

# Determine Git's hooks directory (common hooks directory, shared by
# linked worktrees); resolve to an absolute path.
$hooks_dir = git rev-parse --git-path hooks
if (-not (Test-Path $hooks_dir)) {
    mkdir $hooks_dir | Out-Null
}
$hooks_dir = (Resolve-Path $hooks_dir).Path

# Source hook files must exist before anything is touched.
$src_pre_commit = Join-Path $root ".githooks/pre-commit"
$src_pre_push = Join-Path $root ".githooks/pre-push"
foreach ($src in @($src_pre_commit, $src_pre_push)) {
    if (-not (Test-Path $src)) {
        Write-Error "error: required hook file is missing: $src"
        exit 1
    }
}

$dst_pre_commit = Join-Path $hooks_dir "pre-commit"
$dst_pre_push = Join-Path $hooks_dir "pre-push"

# Collision preflight for BOTH hooks before copying either: refuse
# atomically (install neither) if an existing hook differs.
foreach ($pair in @(@($src_pre_commit, $dst_pre_commit), @($src_pre_push, $dst_pre_push))) {
    $src, $dst = $pair
    if (Test-Path $dst) {
        if (-not (Test-SameFile $src $dst)) {
            Write-Error "error: existing hook differs from the tracked ARES hook: $dst"
            Write-Error "Refusing to overwrite it. No hooks were installed."
            exit 1
        }
    }
}

# Idempotence: both destinations already present with identical content.
if ((Test-Path $dst_pre_commit) -and (Test-Path $dst_pre_push)) {
    $same = (Test-SameFile $src_pre_commit $dst_pre_commit) -and
            (Test-SameFile $src_pre_push $dst_pre_push)
    if ($same) {
        Write-Host "ARES governance hooks are already installed (idempotent)."
        Write-Host "  $dst_pre_commit"
        Write-Host "  $dst_pre_push"
        exit 0
    }
}

# Copy hook scripts to Git's hooks directory.
cp $src_pre_commit $dst_pre_commit
cp $src_pre_push $dst_pre_push

Write-Host "Installed ARES governance hooks to Git's hooks directory:"
Write-Host "  $dst_pre_commit"
Write-Host "  $dst_pre_push"
Write-Host "Note: this directory is shared by all linked worktrees of this repository."
Write-Host "To uninstall: run scripts\uninstall_git_hooks.ps1 from the repository root."
