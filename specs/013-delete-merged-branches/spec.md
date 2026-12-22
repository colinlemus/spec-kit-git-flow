# Delete merged task branches (1.4.0)

Sync creates one branch per task and never deletes one, so merged branches pile
up. This repository had 54 task branches whose every commit was already on
main. Once a task's code is merged, sync should delete its branch.

## US1 — Sync deletes a task branch once its work is on main

- Sync deletes the remote branch `task/NNN-TXXX` when every commit on it is on
  the fetched main and the task's status does not change without the branch:
  - the task is checked on main (Done), or
  - the task is Ready for Testing and a merge commit on main's first-parent
    history names the branch in its subject. GitHub's, GitLab's and
    `git merge`'s default subjects all do, so the task stays Ready.
- It never deletes:
  - a branch with commits not on main: In Progress, Code Review, work pushed
    after a merge, or a squash- or rebase-merged branch;
  - a Backlog branch, which still points at the main commit it was created at;
  - a Ready branch whose merge commit does not name it.
- The delete is a push leased to the fetched tip, so a branch someone pushed to
  after the fetch is kept. A rejected delete is printed as a warning naming the
  branch, is not retried, and sync goes on; the next sync tries again. Each
  delete prints `KEY → task/NNN-TXXX deleted (merged)`, then a count.
- Sync deletes after it creates missing branches and before it updates a host.
  It never recreates a deleted branch: Done and Ready tasks get no new branch.
- Only remote task branches and their private `refs/git-flow/` copies are
  deleted. Local branches, worktrees, notes and other branches are untouched.
  `status` deletes nothing.
- To reopen a merged task, push new commits to its branch again; it shows In
  Progress.

## US2 — Rules and docs say so

- Constitution 3.2.0: reruns preserve unmerged work branches, and sync deletes
  a task branch once its work is merged.
- The guidance setup writes says that sync deletes merged task branches and how
  to reopen. Setup replaces the 1.3 guidance as a released version.
- README and `commands/sync.md` drop "never moves or deletes" and describe the
  delete, its lease and what is kept.

## Acceptance

- Offline tests with a real bare remote: each deleted and kept case above, a
  lease rejected by a concurrent push (branch kept, warning, sync finishes), no
  recreation on the next sync, private ref removed, `status` writes nothing, and
  no remote URL or git stderr printed.
- Live: sync on this repository deletes its merged task branches and keeps
  every task at the same status; on the GitLab test project a merged MR's branch
  is deleted with the task still Ready, and pushing to it again reopens it.
