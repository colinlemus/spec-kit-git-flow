---
description: Reconcile published tasks with Spec Kit GitHub Flow, not local drafts.
---

From the consuming repository root, confirm the intended GitHub origin and
that the reviewed checklist has merged to main. If authorized to reconcile
all published checklists, run
`python3 -B .specify/extensions/github-flow/github_flow.py sync`.
It dispatches only the pinned workflow on main. Never create issues manually,
reset task branches, or upload local drafts or credentials.

Inspect the resulting GitHub Actions run. Report its URL, any warning about
board credentials and any failure. Check the relevant spec-scoped issue IDs,
source links, task branches and dependency links. Use Refs, not closing
keywords, when opening a task PR. Merge means Ready for Testing, not Done.
