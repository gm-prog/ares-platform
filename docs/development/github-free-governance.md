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
requests with review threads, GitHub Actions CI (2,000 included Linux-hosted
minutes/month for private repositories, shared across the account), and audit
history. ARES's CI (`lint-and-test` + `build-containers`) takes roughly four
minutes respectively well under the account allowance at current volume.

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
| GitHub Actions checks (`lint-and-test`, `build-containers`) | Server-run, advisory | They report; they cannot block a merge that ignores them |
| `.githooks/pre-commit`, `.githooks/pre-push` | Local, per-clone | Bypassable, absent on machines that never install them |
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
5. Wait for `lint-and-test` and `build-containers` to complete **successfully on
   the exact PR head SHA**. The manual pre-merge rule: open the check run and
   compare its head SHA against the PR's current head SHA. A green run from an
   older commit never counts — if the head moved, wait for the new run.
6. Independent reviewer inspects the complete diff (including generated files).
7. Merge manually on GitHub. Never push to `main` directly, never force-push.

CI concurrency: `.github/workflows/ci.yml` groups runs by workflow + ref with
`cancel-in-progress: true`, so pushing a new head cancels the superseded run
for the same PR/ref. Push-to-`main` runs use a distinct group from PR runs, so
a PR run cannot cancel the authoritative push run for the same commit.

Note for this project: never merge PR #15 or start Phase 0.27 as part of a
governance change; those are separate, explicitly scoped efforts.

## Installing the local hooks

Hooks are never activated automatically (not by tests, builds, or setup
scripts). Activate them deliberately, once per repository, from the repository
root of the checkout you intend to use going forward:

Windows (PowerShell, from the repo root):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install_git_hooks.ps1
```

POSIX shell (Git Bash on Windows, Linux, macOS):

```bash
sh scripts/install_git_hooks.sh
```

Both installers verify they run from the repository root and that the hook
files exist, then set `core.hooksPath` to `.githooks` in **local** scope only
(never `--global`) and print the resulting configuration. Installation is
idempotent — running it again changes nothing.

Configuration scope: `core.hooksPath` is stored in the repository's common
Git config, so it is shared across linked worktrees of the same repository.
The relative path `.githooks` resolves from each worktree's root (the hook
working directory), so changing worktrees does not lose the guardrails, and
each worktree runs its own tracked `.githooks/` files.

To verify: `git config --local --get core.hooksPath` should print `.githooks`,
and `git config --local --show-origin --get core.hooksPath` should point at
that checkout's `.git/config` (or the common dir for linked worktrees).

To safely disable/remove while diagnosing a problem:

```bash
git config --local --unset core.hooksPath
```

Removing the setting restores Git's default hook lookup. Treat removal as a
diagnostic step: re-install (command above) when done; do not normalize running
with hooks disabled. There is deliberately **no environment-variable bypass**
in the hooks; the only documented override is unsetting the local config,
which changes nothing on GitHub's server.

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
- Line endings: `.gitattributes` pins LF for `.githooks/*` and the POSIX
  installer so Git for Windows' `sh` never sees CRLF.

Behavior is covered by `scripts/test_git_hooks.py`, which runs real pushes in
temporary repositories (push to `main`, `HEAD:` push to `main`, deletion of
`main`, new/fast-forward/non-fast-forward feature pushes, commit on `main`,
commit on a feature branch, detached HEAD, installer idempotence/local scope).
