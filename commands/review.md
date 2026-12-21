---
description: Mark a task branch's pushed tip for Code Review with a Git note.
---

From the consuming repository root, after the task's commits are pushed, run
`python3 -B .specify/extensions/git-flow/git_flow.py review KEY` with a task
key such as `001:T001`, only if the task's author or owner asked for review.
It fetches the remote, then appends `review` to the note on the tip of
`task/001-T001` in `refs/notes/git-flow` and pushes that notes ref under a
lease. It needs a Git committer identity and push access to the remote.

The task must be open on main and its branch must have commits that are not on
main. A new commit on the branch moves the task back to In Progress, so run
review again after pushing fixes. If the notes push is rejected, report it and
rerun. Never force-push notes or branches.
