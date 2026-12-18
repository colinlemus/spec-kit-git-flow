# Feature specification: Reliable task publication and recovery

**Feature branch**: `001-reliable-sync` · **Created**: 2026-12-18 · **Status**: Verified on main

A maintainer should be able to publish a checklist in a public repository
without strangers claiming tasks, inconsistent blockers or duplicate writes
after a network failure. Repository work must remain useful without a board.

## User scenarios and acceptance

### US1 — Protect the task identity (P1)

As a maintainer, I need only our own task issues to drive references and board
changes. A public report with a copied marker, a task-like title or several
markers cannot block publication, suppress creation, receive edits or move a
card. A genuine earlier import retains its issue number, labels and notes.
Duplicate trusted identities must stop sync before writes.

### US2 — Reject circular dependencies (P1)

As a spec author, I want to see the offending chain before anything is
published. A loop through two or more tasks in one or several features must
fail preview and sync with the qualified IDs. Shared blockers, forward
references and long acyclic chains must still pass.

### US3 — Recover from temporary GitHub outages (P2)

As an operator, I want a temporary read failure to recover without manually
rerunning a job. Use only complete results. Stop on permanent failures and
never repeat a write that might already have succeeded.

### US4 — Keep repository automation useful without Projects (P2)

As a contributor, I want a task PR to reference its issue even when the board
credential is absent. Warn when a board update cannot run. Do not report a
status change that did not happen. A configured but inaccessible project
must still fail visibly.

### US5 — Adopt the hardened version safely (P2)

As a consumer, I want setup to upgrade an unchanged earlier workflow but
leave my customized workflow intact. Repeating setup must not change files.

## Clarifications

- The issue author login identifies the owner or github-actions[bot], not the
  sender of a later event. This trusts other Actions running in that repository,
  not an individual workflow. A marker names the current repository, not a
  different or renamed repository. Review legacy imports before upgrading.
- An empty or missing token means repository-only operation, even if setup
  already saved a project number. A configured token must not silently degrade.
- All declared blockers count, including those in checked history, because an
  outstanding GitHub issue can still refer to an earlier checked task.

## Requirements and measurable outcomes

- FR1: Only GitHub Actions and the repository owner can originate task issues;
  require one matching repository marker on every issue path. Ignore outsiders
  before parsing. Stop on ambiguous trusted task records.
- FR2: Check all dependencies, including checked history, before remote writes.
  Report a concrete cycle. Accept a chain of at least 1,500 tasks.
- FR3: Allow at most three attempts for timeouts and HTTP 500/502/503/504 on
  reads. Wait one then two seconds. Never retry writes, forbidden responses,
  invalid data or missing tools. Do not include credentials in errors.
- FR4: When no project token is supplied, repository sync and PR references
  still work. Explicitly warn that board updates are skipped. A supplied
  token requires a valid project number. Keep PR code out of privileged jobs.
- FR5: Upgrade exact original 0.1.0 and 0.2.0 workflows to a reviewed revision.
  Reject custom versions before changing files. Keep dispatch gated on main.

Success means zero writes for invalid catalogs, zero updates to unrelated
reports, no duplicated writes after an ambiguous failure, and a repeatable
installation. With a board, exercise Backlog → In Progress → Code Review →
Ready for Testing → Done. Merge alone must never close an issue.
