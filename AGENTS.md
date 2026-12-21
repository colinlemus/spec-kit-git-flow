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

## Spec Kit Git Flow

Publish the reviewed spec.md and tasks.md together by PR or merge to main. Keep
task IDs stable within a spec. Name explicit blockers as "depends on T001" or
"depends on 002:T001". Sync on reviewed main owns task branch creation; do not
run a second task importer. Use one task branch per open task (task/001-T001).
Push work for In Progress. Run `git_flow.py review KEY`, or open a non-draft PR
with Refs #number when the GitHub host is configured, for Code Review. Merge
with a merge commit for Ready for Testing. Check the task's box on main after
verification for Done. To reopen, push new commits to the task branch. Run sync
after a spec merges and after task work; run status any time.

This repository keeps the GitHub host, so task PRs use `Refs #number`.
