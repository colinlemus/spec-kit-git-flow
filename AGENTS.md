# Contributor workflow

Read .specify/memory/constitution.md first. Specify, clarify, plan, generate
tasks, analyze, then run the required publish preflight. Work in the source
package, not the generated extension copy. Run the offline suite with
`python3 -B -m unittest discover -s tests`. There is no hosted CI: after
pushing, run `python3 -B tools/ci.py`. It records the result as a `ci/local`
note in `refs/notes/ci` (and a `ci/local` GitHub status while this repository
keeps the GitHub host). Merge only with a passing `ci/local` note; check it
with `git fetch origin refs/notes/ci:refs/notes/ci && git notes --ref=ci show
<sha>`.

## Spec first

Every new feature starts as a spec. A new feature is a new command, flag,
config key, host behavior or other user-visible behavior. Bug fixes that
restore documented behavior, tests, docs and tooling need no spec.

1. Create the spec with Spec Kit's own flow: `/speckit-specify`,
   `/speckit-clarify`, `/speckit-plan`, `/speckit-tasks`, `/speckit-analyze`.
2. Publish it with this repository's Git Flow: run the publish preflight, then
   merge a reviewed spec PR to main.
3. Run sync on the merged main to create the task branches and issues.
4. Build each task on its own task branch.

Write no feature code before the spec is merged. If you are asked for a feature
that has no merged spec, write the spec first.

## Spec Kit Git Flow

Publish the reviewed spec.md and tasks.md together by PR, MR or merge to main.
Keep task IDs stable within a spec. Name explicit blockers as "depends on T001"
or "depends on 002:T001". Sync on reviewed main owns task branch creation; do
not run a second task importer. Use one task branch per open task
(task/001-T001). Push work for In Progress. Do not check task boxes on task
branches; uncheck any [X] that /speckit-implement adds before merging. For Code
Review, run `/speckit.git-flow.review KEY` or
`python3 -B .specify/extensions/git-flow/git_flow.py review KEY`, or open a
non-draft GitHub PR or GitLab MR with Refs #number when that host is
configured. Merge with a merge commit for Ready for Testing; sync then deletes
the merged task branch, and pushing new commits to it again reopens the task.
Check the task's box on main after verification for Done; sync then closes the
task's issue on a configured host. Done is final: to reopen a Done task,
uncheck its box on main through review and reopen its issue on a host. Run
sync after a spec merges and after task work; run status any time.

This repository keeps the GitHub host, so task PRs use `Refs #number`.
