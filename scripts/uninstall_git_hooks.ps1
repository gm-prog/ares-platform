# Uninstall ARES governance hooks from Git's hooks directory.
# Removes only ARES-owned hooks whose content matches the tracked source.
# Does NOT set, unset, or modify core.hooksPath at any scope.
# Preserves modified/replaced user hooks. Idempotent when absent.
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
    Write-Error "error: run this uninstaller from the repository root: $root"
    exit 1
}

# Determine Git's hooks directory (common hooks directory, shared by
# linked worktrees); resolve to an absolute path.
$hooks_dir = git rev-parse --git-path hooks
if (Test-Path $hooks_dir) {
    $hooks_dir = (Resolve-Path $hooks_dir).Path
}

# Source hook files for comparison.
$src_pre_commit = Join-Path $root ".githooks/pre-commit"
$src_pre_push = Join-Path $root ".githooks/pre-push"

$dst_pre_commit = Join-Path $hooks_dir "pre-commit"
$dst_pre_push = Join-Path $hooks_dir "pre-push"

# Track whether we removed anything.
$removed = $false

# Uninstall pre-commit if it exists and matches the tracked source.
if ((Test-Path $src_pre_commit) -and (Test-Path $dst_pre_commit)) {
    $preCommitAttributes = [System.IO.File]::GetAttributes($dst_pre_commit)
    if (($preCommitAttributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
        Write-Host "Preserved symlink/reparse-point pre-commit hook: $dst_pre_commit"
    } elseif (Test-SameFile $src_pre_commit $dst_pre_commit) {
        Remove-Item $dst_pre_commit -Force
        $removed = $true
        Write-Host "Removed ARES pre-commit hook: $dst_pre_commit"
    } else {
        Write-Host "Preserved custom pre-commit hook: $dst_pre_commit (content differs from tracked ARES source)"
    }
} elseif (Test-Path $dst_pre_commit) {
    Write-Host "Preserved pre-commit hook: $dst_pre_commit (tracked source missing; cannot verify ownership)"
} else {
    Write-Host "ARES pre-commit hook not found at $dst_pre_commit (already removed or never installed)"
}

# Uninstall pre-push if it exists and matches the tracked source.
if ((Test-Path $src_pre_push) -and (Test-Path $dst_pre_push)) {
    $prePushAttributes = [System.IO.File]::GetAttributes($dst_pre_push)
    if (($prePushAttributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) {
        Write-Host "Preserved symlink/reparse-point pre-push hook: $dst_pre_push"
    } elseif (Test-SameFile $src_pre_push $dst_pre_push) {
        Remove-Item $dst_pre_push -Force
        $removed = $true
        Write-Host "Removed ARES pre-push hook: $dst_pre_push"
    } else {
        Write-Host "Preserved custom pre-push hook: $dst_pre_push (content differs from tracked ARES source)"
    }
} elseif (Test-Path $dst_pre_push) {
    Write-Host "Preserved pre-push hook: $dst_pre_push (tracked source missing; cannot verify ownership)"
} else {
    Write-Host "ARES pre-push hook not found at $dst_pre_push (already removed or never installed)"
}

if (-not $removed) {
    Write-Host "ARES governance hooks were not installed (already removed or absent)."
    exit 0
}

Write-Host "Uninstallation complete. ARES-owned hooks removed; custom hooks preserved."
Write-Host "To re-install: run scripts\install_git_hooks.ps1 from the repository root."
