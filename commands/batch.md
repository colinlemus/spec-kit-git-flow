---
description: Test several finished tasks once as one result and publish it as a batch branch, or discard one.
---

Only proceed when the owner names the tasks and confirms that their code was
reviewed and may run on this machine: the test command runs the batch's code as
the operator's user account, and this is not a sandbox.

From the consuming repository root, run
`python3 -B .specify/extensions/git-flow/git_flow.py batch KEY` with one or more
task keys, such as `batch 001:T001 001:T002`. Never drop a refused key to retry
the others without asking.

The test command comes only from the `batch` key of `.specify/git-flow.json` on
reviewed main; without it, batch refuses. Each task must be open, unchecked on
its branch and have pushed work that is not on main, and every blocker must be
Done or in the same batch. A task branch must not contain another open task that
is not in the batch.

Batch merges the task branches, blockers first, onto freshly fetched main in a
temporary repository, runs the test command once on that exact commit and, if it
passes, publishes in this order: a record in `refs/notes/git-flow-batch`, the
branch `batch/ID` and a `review` note on each task tip. It needs a Git committer
identity and push access to the remote. It never merges to main, checks a box,
force-pushes, moves a published batch branch or changes the operator's checkout.

A conflict, a failed or slow test, or a main or task branch that moved during
the run publishes nothing. Fix a conflict or failure on the task branch. If the
run was interrupted or a push was rejected, report it and rerun the same command:
it finishes what is left and does not repeat a test that is already recorded for
the same commit and settings.

If the test fails and the owner wants to know which task breaks it, run the same
command with `--isolate`. It tests main and then smaller groups, at most four
more runs for five tasks, names the first task that breaks the batch and prints
a command for the rest. It publishes nothing after a failure and never drops a
task: ask the owner before running the printed command. If main itself fails, no
task is blamed.

Batch refuses a task that another unmerged batch holds. It names that batch and
says whether it is stale: main or one of its task branches moved. If the owner
wants to replace or abandon it, run
`python3 -B .specify/extensions/git-flow/git_flow.py batch --discard batch/ID`.
This deletes only that branch, and refuses if it holds commits that exist
nowhere else or has no batch record. Never delete the branch another way to get
past a refusal. An open PR or MR for it is left for a person to close.

With `"reuse_checkout": true`, tests run in one kept checkout per clone, whose
path the command prints. It carries ignored files and Git directory files from
earlier batches. If batch refuses that checkout, report the reason and the path.
Delete that directory only when the owner agrees and no batch is running, and
never clean, reset or repair it to get past a refusal.

With `github` or `gitlab` configured on reviewed main, batch needs the same host
permissions as sync, and each task needs one open task issue. It opens or reuses
one non-draft PR or MR from the batch branch to main, after pushing the branch
and before the `review` notes; `auto_review` is not needed. Confirm owner
authorization for publication first. Leave a draft, closed or duplicate review
alone and report it. If batch says that the PR or MR may have been opened, stop
and have a person check the host before running the same command again.

A person reviews and merges the batch with a merge commit: on the host, or with
the printed command in a Git-only repository. If main moved since the test,
discard the batch and run batch again instead. After the merge, run sync with
the same keys.

If the batch PR or MR was closed without a merge, batch refuses to publish the
identical batch again, even after a discard. Report it: a person can reopen that
PR or MR, or the batch must change through new work, another set or order of
tasks, or a newer main.

Report the tasks, the main commit and batch commit, the test result and the
printed next step. Do not copy test output into a PR, MR or issue.
