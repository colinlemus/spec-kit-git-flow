# Feature Specification: Batch PRs (1.7.0)

**Feature Branch**: `spec/016-batch-review`

**Created**: 2026-12-29

**Status**: Draft

**Input**: Merging finished tasks one at a time repeats the full test run for
every task, because each merge changes main under the next one. Let the operator
name several finished tasks, test their combined result once and publish it as
one PR or MR that a person merges.

## Clarifications

### Session 2026-12-29

- Q: How should several finished tasks reach main with one test run? → A: One
  batch PR, not stacked PRs or a host merge queue.
- Q: How many tasks may a batch hold? → A: A configurable limit, default 5.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Test and publish several tasks together (Priority: P1)

The operator runs `batch 040:T003 040:T004`. The tool combines those task
branches on the latest main, runs the project's test command once on that exact
result and, if it passes, publishes one batch branch and one PR or MR.

**Why this priority**: It replaces one test run per task with one per batch.

**Independent Test**: In a Git-only repository, batch two pushed tasks and find
one tested batch branch with a named merge commit per task.

**Acceptance Scenarios**:

1. **Given** two finished, pushed tasks, **When** they are batched, **Then** each
   is merged by a merge commit naming its branch, blockers first, the test
   command runs once, and both tasks show Code Review.
2. **Given** GitHub or GitLab is configured, **When** the tests pass, **Then**
   one open, non-draft PR or MR lists every task with `Refs #N`, the main commit
   and the tested commit.
3. **Given** a Git-only repository, **When** the tests pass, **Then** the batch
   branch is pushed and the tool prints the merge command to use after review.
4. **Given** a task whose only open blocker is in the same batch, **When** both
   are batched, **Then** they are accepted in dependency order.
5. **Given** a merge conflict or a failing test, **When** the batch runs,
   **Then** it names the task or the failure and pushes nothing.
6. **Given** a test command that needs a listed environment variable and compares
   its checkout with the remote's main, **When** the batch runs, **Then** it finds
   the variable and the exact main commit the batch was built on.

### User Story 2 - One merge finishes every task in the batch (Priority: P1)

A person merges the batch PR with a merge commit. Every task in it becomes Ready
for Testing, and sync deletes each task branch whose work is all on main.

**Why this priority**: Without it, a merged batch leaves branches behind, and
deleting one by hand sends the task back to Backlog.

**Independent Test**: Merge a recorded batch into a local bare remote, delete a
task branch by hand and run sync.

**Acceptance Scenarios**:

1. **Given** a merged batch, **When** its tasks are synced, **Then** each is
   Ready for Testing, its branch is deleted, and it stays Ready afterwards even
   if a host or a person deleted the branch first.
2. **Given** a commit pushed to a task branch after the batch was tested,
   **When** the batch merges, **Then** that task is not Ready and its branch is
   kept; the others are Ready.
3. **Given** main moved before the merge, **When** the tasks are synced,
   **Then** the tool warns that main did not receive the tested content.

### User Story 3 - Hand off several tasks at once (Priority: P2)

The operator runs `sync 040:T003 040:T004` after the merge, and again after one
reviewed PR ticks both verified boxes.

**Why this priority**: It completes the batch handoff without a full sync.

**Independent Test**: Sync two merged tasks by key, tick both boxes in one merge
and sync them again.

**Acceptance Scenarios**:

1. **Given** two merged tasks, **When** both keys are synced, **Then** only those
   tasks change.
2. **Given** one unmerged or unknown key, **When** several are synced, **Then**
   nothing is written for any of them.
3. **Given** one merge to main that ticks both boxes, **When** both keys are
   synced, **Then** both are Done.

### User Story 4 - Find the task that breaks a batch (Priority: P3)

With `--isolate`, a failed batch is retested in smaller groups to name the first
task that makes it fail.

**Why this priority**: It saves manual narrowing, but only after a failure.

**Independent Test**: Batch five tasks where the third breaks the tests.

**Acceptance Scenarios**:

1. **Given** the third of five tasks breaks the tests, **When** the batch runs
   with `--isolate`, **Then** that task is named with a command for the rest,
   leaving out tasks that need it, after at most four more test runs.
2. **Given** main itself fails, **When** isolating, **Then** the tool says so and
   blames no task.

### User Story 5 - Replace or abandon a batch (Priority: P3)

When main or a task moves, or a task must be dropped, the operator discards the
batch branch and runs `batch` again.

**Why this priority**: Batches go stale, and leftovers need a safe way out.

**Independent Test**: Discard an unmerged batch and rebuild it without one task.

**Acceptance Scenarios**:

1. **Given** an unmerged batch holding a named task, **When** another batch names
   that task, **Then** the tool refuses, names the first batch and says whether
   it is stale.
2. **Given** an unmerged batch, **When** `batch --discard batch/ID` runs,
   **Then** only that branch is deleted, and only if no other work is lost.

### User Story 6 - Keep slow checks fast (Priority: P2)

A project whose checks are fast only with earlier build output, or with results
stored in the Git directory, reuses one test checkout between batches.

**Why this priority**: Without it, such a project rebuilds everything per batch.

**Independent Test**: Run two batches whose check saves a file in its Git
directory; the second run finds it.

**Acceptance Scenarios**:

1. **Given** reuse is on, **When** a second batch runs, **Then** its checkout is at
   the exact batch commit with no changed or untracked file, and ignored files and
   the project's own files in the Git directory are still there.
2. **Given** a changed or untracked file in that checkout, **When** a batch runs,
   **Then** the tool refuses, deletes nothing and says how to remove the checkout.
3. **Given** a batch is using the checkout, **When** another starts, **Then** the
   second refuses at once.

### Edge Cases

- **Interrupted run**: rerunning the same command on the same main and task tips
  rebuilds the same commit, reuses its passing result and finishes what is left.
- **Uncertain PR creation**: stop and tell the operator to check the host. Never
  retry it automatically.
- **Two batches at once**: allowed when they share no task. When one merges, the
  other is stale. Two operators racing on the same task can both publish; both
  batches hold the same commits, so merging both loses nothing.
- **Squash or rebase merge**: the tasks do not become Ready, and their branches
  are kept, as today for a single task. Tick the boxes after verification and
  discard the batch branch.
- **A task branch holding another open task**: refuse if the other task is not in
  the batch, because its unrequested work would land too.
- **A task box ticked by a branch in the batch**: refuse, naming the task.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: `batch KEY [KEY …]` MUST accept unique task keys up to a configured
  limit, default 5, and validate all of them before building.
- **FR-002**: Each task MUST be open on main, have pushed work that is not on
  main, and have every blocker Done or in the same batch. With a host, each MUST
  also have exactly one open task issue.
- **FR-003**: The batch MUST start at freshly fetched main and hold one merge
  commit per task naming its branch, blockers first. Conflicts MUST stop it; the
  tool never resolves them. The operator's checkout and branches stay untouched.
- **FR-004**: The test command MUST come only from the reviewed configuration on
  fetched main, never from a working tree, task branch, issue or argument. It is
  a list of arguments run without a shell. Without one, `batch` refuses.
- **FR-005**: Tests MUST run in a separate checkout with no input and a time
  limit. By default they get only basic path, locale and temporary-directory
  variables and an empty home. The documentation MUST say this is not a sandbox.
- **FR-006**: The batch commit MUST be fixed before tests run, and only that commit
  may be published. A passing result MUST be recorded against it, its task tips
  and the settings that shape the test: the command, the variable names and
  checkout reuse. Changing any of them MUST cause a new test run. Immediately
  before publishing, the tool MUST confirm main and every task tip are unchanged,
  or publish nothing.
- **FR-007**: The PR or MR MUST state the main commit it was tested on, ask for a
  merge commit, and ask for a rebuilt batch if main has moved. It MUST use no
  closing keyword, task text or test output. Matching open reviews are reused.
- **FR-008**: The tool MUST NOT merge to main, tick a box, force-push or move a
  published batch branch.
- **FR-009**: A task MUST be Ready for Testing when main contains a recorded
  batch that holds it and its branch has no newer work. Branch deletion keeps the
  existing merged-tip and lease rules.
- **FR-010**: Full sync MUST delete merged batch branches. Sync by key MUST do so
  only when the keys cover every task in the batch.
- **FR-011**: Sync MUST warn when the merge that landed a batch does not contain
  exactly the tested content.
- **FR-012**: `sync` MUST accept several keys and refuse all of them, before any
  write, if one is invalid, unknown or not merged.
- **FR-013**: `--isolate` MUST be optional, publish nothing after a failure and
  never drop a task by itself.
- **FR-014**: A batch MUST refuse a task held by another unmerged batch.
  `--discard` MUST refuse a branch with commits that exist nowhere else, other
  than the batch's own merges, and MUST say that an open PR or MR for it is left
  for a person to close.
- **FR-015**: GitHub and GitLab MUST behave the same, and Git-only repositories
  MUST make no host call.
- **FR-016**: Without the new configuration, `review`, `status`, `sync` and
  `sync KEY` MUST behave as in 1.6.0.
- **FR-017**: The reviewed settings MAY list environment variable names to pass to
  the tests; the default is none. Values come from the operator's environment and
  MUST NOT be stored, recorded or printed, not even as a digest. An unset name is
  reported and skipped. Names known to carry credentials MUST be refused.
- **FR-018**: The test checkout MUST have the remote's main at the exact main
  commit the batch was built on, and MUST have no remote address, so fetch and push
  by remote name fail.
- **FR-019**: A reviewed setting, off by default, MUST let one test checkout be
  reused. It MUST be an ordinary checkout outside the operator's working tree, for
  one batch run at a time. Before testing it MUST be at the exact batch commit with
  no changed or untracked file. Ignored files and the project's own files in the
  Git directory stay. Anything unexpected MUST cause a refusal, never a deletion.
  The tool prints its location; the operator removes it by deleting that directory.

### Key Entities

- **Batch**: an ordered set of tasks, the main commit and task tips it was built
  from, and the resulting commit.
- **Batch record**: the reviewed evidence that a batch commit passed, naming its
  tasks, tips and test settings. It outlives the batch branch.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Five finished tasks need one test run and one merge, not five.
- **SC-002**: After a merge-commit merge, every unchanged task in the batch is
  Ready and no task branch or batch branch is left behind.
- **SC-003**: A conflict, failed test, moved branch or refused key leaves zero
  changes on the remote.
- **SC-004**: One failing task in a batch of five is found in at most four more
  test runs.
- **SC-005**: Every existing test of single-task behavior passes unchanged.

## Assumptions

- **To check in acceptance, not proven here**: GitHub and GitLab document that a
  review can be marked merged when its commits reach the target through another
  merge. The tool does not set, wait for or rely on this. Such a mark can appear
  even if that task's own review was not approved, so the batch PR or MR is the
  one to approve.
- The tool cannot stop a merge onto a moved main. Projects that need that use
  their host's "branch must be up to date" rule.
- Naming a task in `batch` is the operator's statement that its code was reviewed
  and may run locally. Test code runs as the operator's user account.
- Listing `HOME` lets test code read the files there, credentials included. The
  operator accepts that by reviewing and merging the setting. A list of refused
  names cannot recognize every secret, so the reviewer must check each name.
- A changed variable value does not cause a new test run, because values are never
  recorded.
- A reused checkout can carry state from earlier batches, including ones that
  failed. A project that turns reuse on trusts its own checks to handle that.
- Batch merge commits are unsigned. Submodules and Git LFS content are not
  fetched for tests.
- Release 1.6.0 rejects unknown configuration keys, so every operator upgrades
  before the batch settings merge to main.

### Defaults the owner may change

1. **Opening the PR or MR**: having batch settings on reviewed main is the
   permission; `auto_review` is not needed. The alternative is to require both.
2. **Merged but unverified blockers**: a blocker outside the batch must be Done,
   as for `review` today. The alternative is to accept Ready for Testing.
3. **Credential names**: names such as tokens and `SSH_AUTH_SOCK` are refused even
   when listed, so a project whose tests need one cannot use `batch`. The
   alternative is to allow them once reviewed.
