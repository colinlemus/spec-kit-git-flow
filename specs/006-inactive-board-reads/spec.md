# Avoid unused board pages on inactive syncs

**Verified on main**: #46 and #47. Both task issues reached Done.

As a maintainer I want a completed project to stay cheap to reconcile while
still reporting broken board configuration and duplicate issue identities.

## US1 — Validate once and load the remaining cards only for active work

- On main push or manual sync with a configured project, validate the positive
  number, dedicated project credential, project identity, privacy, open state,
  status choices and first item page as today. Reject a non-main dispatch
  before remote reads. Continue validating the entire task catalog and trusted
  issue history before writes.
- If every task is checked or the corresponding trusted issue is closed,
  read only that first project page and do not read branches or write anything.
  Unused later pages are not validated for inactive syncs. A simulated 10,000-card
  board currently takes 100 project queries on both inactive paths. Target one.
- For any active task, finish reading the board before the first issue, branch,
  blocker or card mutation. Reuse page one; do not issue per-card membership
  queries in this path. Reject unreadable, changed, public or closed projects,
  invalid pages and repeated cursors before writes. Keep existing progress
  even on the last page. Target exactly 100 reads in the same active fixture.
- Preserve bounded lifecycle lookups, existing-board setup, repository-only
  operation, token separation and behavior on small boards.

## US2 — Adopt the verified runtime

After US1 passes review and main verification, pin the workflow and installer
to its immutable revision. Recognize the previous unmodified workflow while
refusing customized ones. Keep earlier supported migrations.

## Clarifications and implementation plan

Retain a validated first page and continuation cursor. Let bulk sync request
the remaining pages once after identifying active work. Reuse project and
cursor validation, not a second scan or a second source of truth for activity.
Keep explicit issue and project checks; do not trust task counts alone.

Use failing synthetic Action tests first, mocking only external reads and
writes where possible. Check inactive, active, invalid and partial cases through
the real entry point. Measure calls, not wall-clock time. After both tasks,
verify the upgrade path and repeat a zero-open-task sync without branch drift.
