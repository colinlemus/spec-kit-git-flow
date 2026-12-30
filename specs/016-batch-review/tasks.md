# Tasks: Batch PRs (1.7.0)

**Input**: Design documents from `/specs/016-batch-review/`

**Prerequisites**: [plan.md](plan.md), [spec.md](spec.md)

**Tests**: Required. Each task is one branch and one PR. It writes its failing
offline tests first, keeps the full suite passing and updates the README text for
what it changes.

## Phase 1: User Story 3 - Hand off several tasks at once (Priority: P2)

First because it is small, useful alone and carries the version change that every
later task needs.

**Independent Test**: Sync two merged tasks by key, then again after one merge
ticks both boxes.

- [x] T001 [US3] Accept several keys in sync and raise the version to 1.7.0.
  Test in tests/test_scoped_sync.py and tests/test_scoped_hosts.py: two keys on
  Git, GitHub and GitLab; one bad key means no write at all; repeated keys are
  refused; one merge that ticks two boxes gives two Done tasks; one key behaves as
  before. Change git_flow.py and commands/sync.md, and set 1.7.0 in extension.yml
  and every README.md install command. (FR-012, FR-016)

## Phase 2: User Story 2 - One merge finishes every task (Priority: P1)

**Independent Test**: Merge a recorded batch into a local bare remote, delete a
task branch by hand and run sync.

- [x] T002 [US2] Derive Ready for Testing from batch records and clean up merged batches (depends on T001).
  Test in tests/test_batch_state.py every row of the plan's experiment table with
  a real bare remote, plus a missing or malformed record, a refused delete, and
  the moved-main warning. Add record read and write, `batch/*` fetch and leased
  delete to spec_kit_git_flow/git.py, the evidence to spec_kit_git_flow/state.py
  and the cleanup and warning to git_flow.py. (FR-009, FR-010, FR-011, FR-016)

## Phase 3: User Story 1 - Test and publish several tasks (Priority: P1) 🎯 MVP

**Independent Test**: In a Git-only repository, batch two pushed tasks and find
one tested batch branch with a named merge commit per task.

- [x] T003 [US1] Read reviewed batch settings and run the test command without credentials (depends on T001).
  Test in tests/test_config.py and tests/test_batch_run.py: every invalid
  setting; every refused variable name; local edits ignored; exact environment,
  with planted token, agent and Git variables absent; listed, unset and `HOME`
  names; no value in any output; closed input; the time limit ends child processes.
  Change spec_kit_git_flow/config.py and add the runner to
  spec_kit_git_flow/batch.py. Document in README.md that this is not a sandbox and
  what listing `HOME` exposes. (FR-004, FR-005, FR-017)
- [x] T004 [US1] Add the batch command for any Git remote (depends on T002 and T003).
  Test in tests/test_batch.py: order, a blocker in the same batch, a contained
  branch, every refusal in the spec, conflict, failing test, a move of main or a
  tip during the test, an interruption after each publish step, a new test run
  after the command or variable names change, the remote's main in the test
  checkout with fetch and push failing, test code that commits or moves refs, and
  that the operator's checkout is untouched. Build, record, push and mark review in
  spec_kit_git_flow/batch.py and git_flow.py; add commands/batch.md and register
  it in extension.yml. With a host configured, publish the branch and say the PR
  must be opened by hand. (FR-001, FR-002, FR-003, FR-006, FR-008, FR-015,
  FR-018)
- [x] T005 [US1] Open or reuse one batch PR or MR on GitHub and GitLab (depends on T004).
  Test in tests/test_batch_review.py on both simulated hosts: body, `Refs #N` per
  task, missing or closed issues refused before any test run, reuse, draft, closed
  and duplicate reviews, uncertain creation, and no closing keyword, task text or
  host error in any output. Change spec_kit_git_flow/tracker.py, git_flow.py and,
  if needed, the issues.py adapters. (FR-002, FR-007, FR-015)

## Phase 4: User Story 4 - Find the task that breaks a batch (Priority: P3)

**Independent Test**: Batch five tasks where the third breaks the tests.

- [x] T006 [US4] Add --isolate to name the first task that breaks a failed batch (depends on T004).
  Test in tests/test_batch_isolate.py: each position in a batch of five within
  four extra runs, a failing main, a suggested command without tasks that need
  the named one, and no remote write. Change spec_kit_git_flow/batch.py,
  git_flow.py and commands/batch.md. (FR-013)

## Phase 5: User Story 5 - Replace or abandon a batch (Priority: P3)

**Independent Test**: Discard an unmerged batch and rebuild it without one task.

- [x] T007 [US5] Refuse overlapping batches and add --discard (depends on T004).
  Test in tests/test_batch_discard.py: overlap, stale main, stale tip, two
  separate batches, a squash-merged batch, a branch with extra commits, a branch
  without a record, a branch moved during the delete, and the notice about an open
  PR or MR. Change spec_kit_git_flow/git.py, git_flow.py and commands/batch.md.
  (FR-014)

## Phase 6: User Story 6 - Keep slow checks fast (Priority: P2)

**Independent Test**: Run two batches whose check saves a file in its Git
directory; the second run finds it.

- [x] T008 [US6] Reuse one test checkout between batches when reviewed settings allow it (depends on T004).
  Test in tests/test_batch_checkout.py every reused-checkout case of the plan's
  second experiment, plus a changed ignore rule, a crash during preparation, a
  deleted checkout, two clones with separate checkouts, and a new test run after
  the setting changes. Assert that a refusal deletes nothing. Add `reuse_checkout`
  to spec_kit_git_flow/config.py and the checkout to spec_kit_git_flow/batch.py;
  document location, trust and removal in README.md and commands/batch.md.
  (FR-006, FR-019)

## Phase 7: Polish

- [x] T009 Update setup guidance and upgrade notes for batches (depends on T005, T006, T007 and T008).
  Test in tests/test_state.py and tests/test_install.py: setup replaces the 1.6
  guidance and installs the batch command. Add tests/test_batch_journey.py, which
  runs batch, one merge, sync by keys, one two-box merge and sync by keys again,
  Git-only and on both simulated hosts. Change git_flow.py and commands/setup.md;
  in README.md, add the upgrade steps, including that 1.6.0 rejects the new
  setting. (FR-015, FR-016)

## Dependencies & Execution Order

T001 comes first. T002 and T003 can then run in parallel. T004 needs both.
T005 to T008 follow T004 in any order, and T009 is last. T006, T007 and T008 change
some of the same files, so expect to merge main between them. Do T008 first if the
project's checks depend on earlier build output.

## Implementation Strategy

T001 to T004 are the MVP: a Git-only batch from test to Ready for Testing. T005
adds the PR or MR, T006 and T007 improve recovery and T008 speeds up slow checks.
Tag 1.7.0 after T009.
