---
description: Sync finished tasks by key or publish and reconcile the full catalog.
---

For completed merges, confirm the exact task keys and permission.
From the consuming repository root run
`python3 -B .specify/extensions/git-flow/git_flow.py sync 001:T001`
with the requested key, or with several: `sync 001:T001 001:T002`. Never drop
an invalid, unmerged or missing key to retry the others or in bulk: one bad key
stops the run before any write.
This path requires a merge or checked box on reviewed main for each task and,
when hosted, an existing issue. It only reconciles those tasks and may delete
only their eligible merged branches and the branch of a merged batch whose
tasks are all named. Report each Git stage separately from any
card change. Repeat with the same keys after reviewed checklist acceptance for
Done.

Use the following full sync only for a new spec, bulk changes or explicit repair.
From the consuming repository root, confirm that the reviewed checklist has
merged to main on the configured remote (`origin` unless
`.specify/git-flow.json` names another). If authorized, run
`python3 -B .specify/extensions/git-flow/git_flow.py sync`.
It fetches main into a private `refs/git-flow/` namespace, deepening a shallow
clone first, and reads only the reviewed specs and the `github`, `gitlab` and
`statuses` keys of `.specify/git-flow.json` from it, never the working tree. It
pushes each missing `task/NNN-TXXX` branch at the fetched main commit with the
operator's own Git credentials, never moves one, and never changes the working
tree, index, HEAD or local branches. Before creating branches it records them
as `created task/NNN-TXXX` lines in `refs/notes/git-flow`, pushed under a
lease, so it needs a Git committer identity (`user.name` and `user.email`).
After the status, it deletes each task branch whose commits are all on main
when the task is Done, or Ready for Testing through a merge commit that names
the branch or a batch record in `refs/notes/git-flow-batch` that lists it. It
keeps branches with commits not on main, Backlog branches and Ready branches
that neither names. It also deletes the `batch/*` branch of each recorded batch
whose commits are all on main. Each delete is leased to
the fetched tip; a refused delete is a warning, is not retried, and the next
sync tries again. `status` deletes nothing. Pushes never send tags or
submodules. Never print remote URLs, reset task branches, or upload local
drafts or credentials.

Only when main's `.specify/git-flow.json` has a `github` or `gitlab` key does
sync also update the host: one issue per open task, dependency links, a
`Refs #N` comment on each open task PR (GitHub) or MR (GitLab) and the board
cards, and it closes the open issue of each task checked on main. With `github`, only the
repository owner can sync, signed in to the GitHub CLI with the `project`
scope. With `gitlab`, only a Maintainer or Owner can sync, signed in with
`glab auth login`. Sync creates no branch for a task whose issue is closed.

Report the synced main commit, each status line, each deleted branch, any
`checked on` or delete warning, any warning that main did not receive exactly
the tested content of a batch (test main before checking its tasks), any host or board warning and any failure,
including a rejected push. Run one sync at a time. Use a merge commit to merge
task branches. Merge means Ready for Testing, not Done; check the box on main
after verification. To reopen a merged task, push new commits to its branch
again. Do not check boxes on task branches; uncheck any `[X]` that
/speckit-implement added before merging. A dependent task's branch starts at
the spec merge: once its blocker is merged, merge main into it. Done is final;
a Done task is reopened only by unchecking its box on main through review and
reopening its issue on a host.
