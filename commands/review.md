---
description: Mark a pushed task tip for Code Review and optionally open or reuse a PR or MR.
---

Only proceed after the task's author or owner requests review of pushed work.
If reviewed main's `.specify/git-flow.json` sets `"auto_review": true` and
configures a host, confirm owner authorization for publication first.

From the consuming repository root, run
`python3 -B .specify/extensions/git-flow/git_flow.py review KEY` with a task
key such as `001:T001`.

By default this only appends `review` to the note on the fetched tip of
`task/001-T001` in `refs/notes/git-flow` and pushes that notes ref under a
lease. It needs a Git committer identity and push access to the remote.

With automatic review enabled on a host, review needs the same permissions
as sync. It opens or reuses a non-draft GitHub PR or GitLab MR to the
configured main branch before marking the tip. New reviews link the task
issue with `Refs #N`, not a closing keyword. The task
must be unblocked, unchecked on the task branch and have one matching open
issue. Leave drafts and closed reviews alone. Never retry an uncertain host
write automatically; inspect the host first.

The task must be open on main and its branch must have commits that are not on
main; otherwise review says to push the task branch first. A new commit on the
branch moves the task back to In Progress, so run review again after pushing
fixes. Done is final: review refuses a task checked on main, and a Done task
is reopened only by unchecking its box on main through review, not by new
commits. If the notes push is rejected, report it and rerun review to reuse
any matching open review. Never force-push notes or branches.
