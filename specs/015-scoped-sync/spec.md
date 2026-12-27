# Single-task sync after a merge

A merge changes one task. Bulk sync checks every task's dependency links and
reviews before the next task can start. The operator needs to hand off a
finished task without touching the rest of the project.

## US1 — Verify and synchronize a single task

After merging a task, run `sync 015:T001` with its exact key. Validate the
entire catalog and host configuration from fetched main, not local drafts.
Keep trusted issue identity and duplicate checks. Derive only this task's
stage. Require Ready for Testing or Done on main. On a configured host,
require its existing issue and respect human board holds. Report the main
commit, selected key and status. A merge alone must not close an open issue.
After verification and a reviewed checkbox update, sync the key again for
Done. Support Git alone, GitHub and GitLab.

## US2 — Keep bulk repair explicit

No key means the existing full sync for new specs, bulk changes or repair.
A missing task, invalid key, unmerged work, invalid catalog or missing issue
must not trigger bulk sync or writes. A scoped run never publishes branches,
creates issues or reconciles blocker links. Only the selected branch may be
deleted and only under the existing merged-tip and lease rules. Rerunning
must not disturb unrelated work or duplicate successful changes.

## Acceptance

Test a real local Git remote with two eligible branches and cross-task
dependencies. Simulate both hosts, including an existing card outside the
initial page, closed issues and parked cards. Assert absence of unrelated
writes and per-task lookups, not just the final status. Check the full
command still performs bulk synchronization.
