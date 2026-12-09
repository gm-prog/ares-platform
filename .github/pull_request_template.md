## Summary

<!-- What changes, and why. State the scope and the non-goals explicitly. -->

## Manual pre-merge checklist

This is a manual checklist, not an enforced GitHub rule (GitHub Free private
repositories have no server-side branch protection). The author and reviewer
must verify every item before merging.

- [ ] This PR targets `main`.
- [ ] The change is on a dedicated feature branch (not a direct commit to `main`).
- [ ] Scope and non-goals are stated above.
- [ ] Relevant tests and Ruff pass locally (`ruff check services/ scripts/`, targeted pytest).
- [ ] All three CI jobs — `lint-and-test`, `build-containers`, and
      `hook-governance-windows` — completed successfully on the **exact PR head
      SHA** (open the check run and confirm its head SHA equals the current PR
      head; a green run from an older commit does not count).
- [ ] The reviewer has inspected the complete diff and any generated artifacts.
- [ ] No secrets, credentials, local database files, or unrelated files are included.
- [ ] Documentation and handoff notes are updated when needed.

## Risks / residual limitations

<!-- Anything the reviewer should scrutinize. Note that local Git hooks are
     developer guardrails only; they are not server-side enforcement. -->
