---
description: Create task branches from reviewed main and report their status.
---

From the consuming repository root, confirm that the reviewed checklist has
merged to main on the configured remote (`origin` unless
`.specify/git-flow.json` names another). If authorized, run
`python3 -B .specify/extensions/git-flow/git_flow.py sync`.
It fetches main into a private `refs/git-flow/` namespace and reads only the
reviewed specs and the `github` key of `.specify/git-flow.json` from it, never
the working tree. It pushes each missing `task/NNN-TXXX` branch with the
operator's own Git credentials, never moves or deletes one, and never changes
the working tree, index, HEAD or local branches. Never print remote URLs,
reset task branches, or upload local drafts or credentials.

Only when main's `.specify/git-flow.json` has a `github` key does sync also
update GitHub issues, blockers, `Refs #N` comments and the private board. Then
only the repository owner can sync, signed in to the GitHub CLI with the
`project` scope.

Report the synced main commit, each status line, any board warning and any
failure, including a rejected push. Run one sync at a time. Use a merge commit
to merge task branches. Merge means Ready for Testing, not Done; check the box
on main after verification.
