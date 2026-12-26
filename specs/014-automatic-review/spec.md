# Automatic task review (1.5.0)

A contributor who has finished and pushed a task must currently request Code
Review and open the host review separately. Let a project opt in to doing both
for one task, without publishing unfinished work.

## US1 — Review one pushed task

- With `"auto_review": true` in `.specify/git-flow.json` on fetched, reviewed
  main and a host configured, `review KEY` opens one non-draft GitHub PR or
  GitLab MR from the project's task branch to its configured main branch.
  Its body says `Refs #N` for the task's open issue, never a closing keyword.
- Reuse a matching open non-draft review. Only after creation or reuse, mark
  the pushed tip with the usual review note. If the notes push fails, rerunning
  must reuse the review. Never retry an uncertain host write automatically.
- Leave drafts and closed reviews alone. A closed, unmerged review is not
  permission to open another. A previous merge does not block review of new
  work pushed after that merge.
- Refuse creation without unmerged pushed work, for blocked or Done tasks,
  for a box checked prematurely on the task branch, or without a unique open
  task issue. Do not repair the issue, edit the checklist or mark review.
- Missing or false `auto_review`, or Git without a host, keeps manual
  `review KEY` note-only. Reject non-booleans; local edits cannot opt in.

### Upgrading an existing board

A repository that used the retired GitHub Actions workflow may have bot-created
task issues. Keep only exact task-key to issue-number mappings reviewed on
main. Verify repository, marker, bot identity and uniqueness before any sync
write. Stop on stale, duplicate or missing mappings; never trust all bot issues
or create a second issue for a mapped key. The default remains owner-only.

## US2 — Hand off only completed work

The `after_implement` agent hook may request review only with permission, on
an opted-in host, for one completed, verified task whose work is already
pushed. If any condition is unclear, stop and explain what is missing. Never
commit, push task work or merge for the contributor. A push alone is not a
request for review. Neither `sync` nor `status` opens reviews.

## Acceptance

Offline, exercise both hosts with a non-default main, a repeated review and
a failed notes push. Expect one creation and a note on the reviewed tip.
Verify the refusal and fallback cases above, including multiple pushed tasks
during sync. No credentials, remote URLs or raw host errors appear in output.
