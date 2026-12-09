# Install ARES local governance hooks into Git's common hooks directory.
# The directory is shared by linked worktrees when core.hooksPath is unset.
# This installer never writes, removes, or changes core.hooksPath.
$ErrorActionPreference = "Stop"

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

# Refuse any effective system/global/local/worktree override before touching
# hook files. Do not alter the config value.
$hooksPath = git config --get core.hooksPath 2>$null
if ($hooksPath) {
    Write-Error "core.hooksPath is already configured at: $hooksPath"
    Write-Error "Git would use that directory instead of its default hooks directory."
    Write-Error "Refusing to install ARES hooks. Remove the setting yourself, then retry."
    exit 1
}

$srcPreCommit = Join-Path $root ".githooks/pre-commit"
$srcPrePush = Join-Path $root ".githooks/pre-push"
foreach ($source in @($srcPreCommit, $srcPrePush)) {
    if (-not [System.IO.File]::Exists($source)) {
        Write-Error "error: required hook file is missing: $source"
        exit 1
    }
}

$hooksDir = git rev-parse --git-path hooks
if (-not [System.IO.Path]::IsPathRooted($hooksDir)) {
    $hooksDir = Join-Path $root $hooksDir
}
[System.IO.Directory]::CreateDirectory($hooksDir) | Out-Null
$hooksDir = (Resolve-Path $hooksDir).Path

$dstPreCommit = Join-Path $hooksDir "pre-commit"
$dstPrePush = Join-Path $hooksDir "pre-push"

# Preflight both destinations. Reject directories, reparse points, symlinks,
# and differing files rather than following or replacing a user's hook. Record
# existing ARES hooks so a path created after preflight is never mistaken for
# an already-installed hook at publication time.
$existingPreCommit = $false
$existingPrePush = $false
foreach ($pair in @(@($srcPreCommit, $dstPreCommit), @($srcPrePush, $dstPrePush))) {
    $source = $pair[0]
    $destination = $pair[1]
    if (Test-Path -LiteralPath $destination) {
        if (-not [System.IO.File]::Exists($destination)) {
            Write-Error "error: existing hook destination is not a regular file: $destination"
            exit 1
        }
        $attributes = [System.IO.File]::GetAttributes($destination)
        if (($attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0 -or
            -not (Test-SameFile $source $destination)) {
            Write-Error "error: existing hook differs from the tracked ARES hook: $destination"
            Write-Error "Refusing to overwrite it. No hooks were installed."
            exit 1
        }
        if ($destination -eq $dstPreCommit) {
            $existingPreCommit = $true
        } else {
            $existingPrePush = $true
        }
    }
}

# Idempotence: matching destination files are already installed on Windows.
if ([System.IO.File]::Exists($dstPreCommit) -and [System.IO.File]::Exists($dstPrePush) -and
    (Test-SameFile $srcPreCommit $dstPreCommit) -and
    (Test-SameFile $srcPrePush $dstPrePush)) {
    Write-Host "ARES governance hooks are already installed (idempotent)."
    Write-Host "  $dstPreCommit"
    Write-Host "  $dstPrePush"
    exit 0
}

$tempPreCommit = Join-Path $hooksDir (".ares-pre-commit." + [guid]::NewGuid().ToString("N") + ".tmp")
$tempPrePush = Join-Path $hooksDir (".ares-pre-push." + [guid]::NewGuid().ToString("N") + ".tmp")
$published = New-Object System.Collections.ArrayList

try {
    # Stage and verify both files before publishing either. Staging in the
    # destination directory keeps File.Move on the same volume.
    [System.IO.File]::Copy($srcPreCommit, $tempPreCommit, $false)
    [System.IO.File]::Copy($srcPrePush, $tempPrePush, $false)
    if (-not (Test-SameFile $srcPreCommit $tempPreCommit) -or
        -not (Test-SameFile $srcPrePush $tempPrePush)) {
        throw "staged ARES hook validation failed"
    }

    # File.Move without overwrite is an atomic same-volume publication and
    # fails if a destination appeared after preflight. Pre-existing hooks are
    # revalidated so a replaced file is never treated as ARES-owned.
    if ($existingPreCommit) {
        if (-not [System.IO.File]::Exists($dstPreCommit) -or
            (([System.IO.File]::GetAttributes($dstPreCommit) -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) -or
            -not (Test-SameFile $srcPreCommit $dstPreCommit)) {
            throw "pre-commit destination changed after preflight: $dstPreCommit"
        }
    } else {
        [System.IO.File]::Move($tempPreCommit, $dstPreCommit)
        [void]$published.Add([pscustomobject]@{ Source = $srcPreCommit; Destination = $dstPreCommit })
    }

    # Deterministic fault injection used only by the test suite to prove rollback.
    if ($env:ARES_INSTALL_TEST_FAIL_AFTER_FIRST_PUBLISH -eq "1" -and $published.Count -eq 1) {
        throw "injected test failure after first hook publication"
    }
    if ($env:ARES_INSTALL_TEST_CREATE_CUSTOM_AFTER_FIRST_PUBLISH -eq "1" -and $published.Count -eq 1) {
        [System.IO.File]::WriteAllText($dstPrePush, "# custom hook created after preflight")
    }

    if ($existingPrePush) {
        if (-not [System.IO.File]::Exists($dstPrePush) -or
            (([System.IO.File]::GetAttributes($dstPrePush) -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) -or
            -not (Test-SameFile $srcPrePush $dstPrePush)) {
            throw "pre-push destination changed after preflight: $dstPrePush"
        }
    } else {
        [System.IO.File]::Move($tempPrePush, $dstPrePush)
        [void]$published.Add([pscustomobject]@{ Source = $srcPrePush; Destination = $dstPrePush })
    }
}
catch {
    # Best-effort rollback: remove only files this run published and that
    # still contain the tracked ARES bytes. Never delete a differing hook.
    foreach ($entry in $published) {
        try {
            if ([System.IO.File]::Exists($entry.Destination) -and
                (Test-SameFile $entry.Source $entry.Destination)) {
                [System.IO.File]::Delete($entry.Destination)
            }
        }
        catch {
            Write-Warning "Could not roll back $($entry.Destination): $($_.Exception.Message)"
        }
    }
    throw
}
finally {
    foreach ($temporary in @($tempPreCommit, $tempPrePush)) {
        if ([System.IO.File]::Exists($temporary)) {
            Remove-Item -LiteralPath $temporary -Force -ErrorAction SilentlyContinue
        }
    }
}

Write-Host "Installed ARES governance hooks to Git's common hooks directory:"
Write-Host "  $dstPreCommit"
Write-Host "  $dstPrePush"
Write-Host "Note: this directory is shared by all linked worktrees of this repository."
Write-Host "A failed later publication triggers best-effort rollback; this is not a"
Write-Host "filesystem-wide atomic transaction. Staged temporary files are cleaned."
Write-Host "To uninstall: run scripts\uninstall_git_hooks.ps1 from the repository root."
