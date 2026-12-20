---
description: Reconcile published tasks with Spec Kit GitHub Flow, not local drafts.
---

From the consuming repository root, confirm the intended GitHub origin and
that the reviewed checklist has merged to main. Only the repository owner can
sync, signed in to the GitHub CLI with the `project` scope. If authorized, run
`python3 -B .specify/extensions/github-flow/github_flow.py sync`.
It fetches origin/main and reads only the reviewed specs and
`.specify/github-flow.json` from it, never the working tree. Never create
issues manually, reset task branches, or upload local drafts or credentials.

Report the synced main commit, each task line, any board warning and any
failure. Check the relevant spec-scoped issue IDs, source links, task branches
and dependency links. Run one sync at a time. Use Refs, not closing keywords,
when opening a task PR. Merge means Ready for Testing, not Done.
