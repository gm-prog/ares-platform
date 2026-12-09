# GitHub Free Governance for ARES

ARES stays on **private GitHub Free** (personal account) for now. GitHub is the
only canonical source of truth: code, pull requests, CI, and audit history all
live there. This document describes the strongest practical zero-cost,
GitHub-only guardrails available under that plan — and states honestly what
they cannot do.

## What GitHub Free does and does not protect

Branch protection rulesets and protected branches for **private** repositories
require GitHub Pro, Team, or Enterprise. On this private GitHub Free
repository GitHub therefore provides **no server-enforced branch protection**:
nothing at the server stops a direct push to `main`, a force-push, or a merge
without green CI. That limitation is real today and is not fixed by anything in
this repository. Do not represent a local hook or a CI workflow as a substitute
for server-side protection.

What GitHub Free does provide (and is used here): private hosting, pull
requests with review threads, GitHub Actions CI (2,000 included CI/CD minutes
per month for private repositories, shared across the account; hosted runner
OS and type affect compute consumption), and audit history. The current ARES
workflow completes in roughly four minutes, including its Windows hook job.

Why not move hosts? GitLab Free offers private protected branches, but required
approvals are paid, its importer does not preserve GitHub reviewer/approval
state, and push mirroring does not carry future merge requests. Azure DevOps
Free has strong branch policies, but Microsoft-hosted private pipeline minutes
require a linked paid Azure subscription (or a self-hosted agent with local
maintenance), and porting the Actions pipeline is extra migration work. Moving
would also disrupt the existing GitHub-centered audit workflow. Re-evaluate a
host or plan upgrade only if collaboration, CI volume, or production assurance
requirements materially change (e.g. a second maintainer, a compliance need, or
meaningfully more CI minutes).

## Server-enforced vs local/process safeguards

| Control | Type | Limits |
|---|---|---|
| GitHub rulesets / protected branches | Server-enforced | **Unavailable** on private GitHub Free |
| GitHub Actions checks (`lint-and-test`, `build-containers`, `hook-governance-windows`) | Server-run, advisory | They report; they cannot block a merge that ignores them |
| `.githooks/pre-commit`, `.githooks/pre-push` | Local, shared by all linked worktrees | Bypassable, absent on machines that never install them; installed into Git's common hooks directory (`git rev-parse --git-path hooks`), which every linked worktree of the repository shares |
| PR template + this document | Process | Depend on the human following them |

The local hooks and process rules below exist to make the intended workflow
the path of least resistance and to catch accidents early. They are developer
guardrails, **not a security boundary**.

## Standard workflow

1. Branch from current `main` in a dedicated worktree/checkout:
   `git switch -c <type>/<short-name>`.
2. Commit on the feature branch (the `pre-commit` hook blocks commits on `main`).
3. Push the feature branch only (the `pre-push` hook blocks any push to
   `refs/heads/main`, deletions of `main`, and non-fast-forward updates).
4. Open a pull request targeting `main` using `.github/pull_request_template.md`.
5. Wait for `lint-and-test`, `build-containers`, and `hook-governance-windows`
   to complete **successfully on the exact PR head SHA**. The manual pre-merge
   rule: open each check run and compare its head SHA against the PR's current
   head SHA. A green run from an older commit never counts — if the head moved,
   wait for the new run.
6. Independent reviewer inspects the complete diff (including generated files).
7. Merge manually on GitHub. Never push to `main` directly, never force-push.

CI concurrency: `.github/workflows/ci.yml` groups runs by workflow + event + ref with
`cancel-in-progress: true`, so pushing a new head cancels the superseded run
for the same PR/ref. Push-to-`main` runs use a distinct group from PR runs, so
a PR run cannot cancel the authoritative push run for the same commit.

Note for this project: never merge PR #15 or start Phase 0.27 as part of a
governance change; those are separate, explicitly scoped efforts.

## Installing the local hooks

Hooks are never activated automatically (not by tests, builds, or setup scripts).
Activate them deliberately, once per repository checkout you intend to use:

Windows (PowerShell, from the repo root):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install_git_hooks.ps1
```

POSIX shell (Git Bash on Windows, Linux, macOS):

```bash
sh scripts/install_git_hooks.sh
```

Both installers verify they run from the repository root, confirm the hook
sources exist, and check both destination paths before publication. A differing
existing hook (or a non-file/symlink destination) causes refusal before either
hook is published. The installers stage and validate both files in Git's hooks
directory, discovered via `git rev-parse --git-path hooks`, then publish each
without replacing a path that appeared after preflight. Installation is
idempotent — running it again changes nothing when the hooks already match the
tracked versions (the POSIX installer also ensures they are executable).

Linked worktrees — verified empirically (Git 2.49 for Windows; same upstream
behaviour): without `core.hooksPath`, Git executes hooks from the **common**
hooks directory (`<main-worktree>/.git/hooks` in a default layout). A hook
placed only under `.git/worktrees/<name>/hooks` is **never executed**, and a
marker-hook experiment proved the common-directory hook blocks real commits from
both the main and the linked worktree. Per-worktree hook isolation is therefore
impossible without `core.hooksPath`, which this project's installers
**deliberately refuse to set, unset, or rely on at any config scope**. Installing
from any worktree of the repository installs the hooks for all of them, and
uninstalling from any worktree removes them for all of them. That shared
behaviour is the closest safe fallback without touching `core.hooksPath`:
the hooks stop work on `main`, but they cannot be scoped to one worktree.

Configuration: The installers do NOT set, unset, or modify `core.hooksPath`
at any scope. They refuse to install anything if an effective setting exists at
system, global, local, or worktree scope, because Git would then read hooks from
the other directory and the copied hooks would be silently inert. The test
suite exercises all four scopes with isolated configuration files.

Publication and rollback: both installers stage and validate both hook files
before publishing either. Publication is no-clobber: a destination that appears
after preflight causes the install to fail rather than overwrite it. If a later
publication fails after an earlier hook was published, the installer attempts
to remove only the ARES-identical hook files published by that invocation, and
cleans its staged temporary files. A deterministic test fault injected after
the first publication proves this rollback path on POSIX shell and PowerShell.
This is **best-effort rollback, not a filesystem-wide atomic two-file
transaction**: a process crash, power loss, rollback I/O failure, or concurrent
external modification can still leave partial state. The installer never
removes a differing/custom hook. To proceed in a refusal case, remove the
setting or conflicting file yourself, then re-run the installer.

To verify hooks are installed:
- Run `git rev-parse --git-path hooks` in the checkout; with no `core.hooksPath`
  set it returns the repository's common hooks directory (the main worktree's
  `.git/hooks`, or an absolute Windows path when run from a linked worktree).
- The installed hook files will be at that path as `pre-commit` and `pre-push`.
- No `core.hooksPath` setting is added to any config.

To safely disable/remove while diagnosing a problem, use the uninstallers
(safe and idempotent; they remove only unchanged ARES-owned copies and
preserve any modified custom hook):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\uninstall_git_hooks.ps1
```

```bash
sh scripts/uninstall_git_hooks.sh
```

There is deliberately **no environment-variable bypass** in the hooks; the only
documented override is running an uninstaller (or removing the installed hook
files from the common hooks directory), which restores Git's default hook
lookup.

## Hook semantics

- `pre-commit`: rejects creating a commit while the current symbolic branch is
  `main`. Detached HEAD (review/inspection checkouts) is allowed — no branch
  is advanced there.
- `pre-push`: parses the standard pre-push stdin lines
  (`<local ref> <local sha> <remote ref> <remote sha>`) and rejects:
  every push whose destination is `refs/heads/main` — including
  `HEAD:refs/heads/main` and deletion `:refs/heads/main` — and non-fast-forward
  updates to existing remote branches. Creating a new feature branch and normal
  fast-forward updates are accepted.
- Line endings: `.gitattributes` pins LF for `.githooks/*` and both POSIX hook
  scripts so Git for Windows' `sh` never sees CRLF.

Behavior is covered by `scripts/test_git_hooks.py`, which runs real pushes and
commits in temporary repositories (push to `main`, `HEAD:` push to `main`, deletion of `main`, new/fast-forward/non-fast-forward feature pushes, commit on
`main`, commit on a feature branch, detached HEAD, installer idempotence,
system/global/local/worktree `core.hooksPath` refusal, preflight destination-collision refusal, staged-publication rollback after an injected mid-install failure,
real linked-worktree behaviour with real commits from both worktrees, safe
uninstall preserving modified hooks, and — on Windows — real execution of the
PowerShell installer and uninstaller). Git configuration is fully isolated in
every test (temporary `HOME` and `GIT_CONFIG_GLOBAL`/`GIT_CONFIG_SYSTEM`), so a
developer-global `core.hooksPath` can never leak into — or be mutated by — the
suite. A dedicated Windows CI job runs the PowerShell installer/uninstaller
tests so they actually execute rather than merely being discovered.
