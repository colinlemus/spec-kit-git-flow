# Contributor workflow

Read .specify/memory/constitution.md first. Specify, clarify, plan, generate
tasks, analyze, then run the required publish preflight. Work in the source
package, not the generated extension copy. Run the offline suite with
`python3 -B -m unittest discover -s tests`.

## Spec Kit GitHub Flow

Publish the reviewed spec.md and tasks.md together by PR to main. Keep task IDs
stable within a spec. Name explicit blockers as "depends on T001" or "depends on
002:T001". The main workflow owns issue and branch creation; do not run a
second task importer. Use one task branch per open issue (task/001-T001).
Push work for In Progress. Reference the issue with Refs #number in a non-draft
PR for Code Review. Merge means Ready for Testing. Close the issue for Done
only after verification; reopen it if verification fails.
