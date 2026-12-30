---
description: Configure Spec Kit Git Flow for this project.
---

From the consuming repository root, review AGENTS.md and the project constitution.
Run `python3 -B .specify/extensions/git-flow/git_flow.py setup` and show the
resulting diff: the added or replaced guidance, any removed workflow from an
earlier release and any `.specify/github-flow.json` moved into
`.specify/git-flow.json`. Do not edit or delete a customized workflow or
guidance block it refuses or warns about; show it to the owner instead. Follow
the project's governance rules for accepting amendments.

The Git flow needs only Git and the operator's own credentials for the
configured remote (`origin` unless `.specify/git-flow.json` names another).
Never print or paste remote URLs; they may contain credentials.

GitHub and GitLab are optional, equal hosts; configure at most one. With a
host, sync also mirrors each open task to an issue and a board card, links
dependencies, references task PRs or MRs and closes the issues of Done tasks.
Never put tokens in chat or files.

Only if the owner wants GitHub issues and a private Projects board, confirm
the GitHub owner/repo, then run
`python3 -B .specify/extensions/git-flow/git_flow.py setup --github`. It first
checks that the GitHub CLI is signed in as the repository owner and stops
before any write otherwise. It then creates or verifies the private project
and issue label, completing a board an earlier run left partly created, and
writes the `github` key to `.specify/git-flow.json`, copying an existing
SPECKIT_PROJECT_NUMBER variable once. It needs the repository owner's GitHub
CLI login with the `project` scope. To adopt an existing private project of
the repository owner instead, add `--project N`.

Only if the repository is on GitLab and the owner wants GitLab issues and an
issue board, run
`python3 -B .specify/extensions/git-flow/git_flow.py setup --gitlab`. It needs
the operator's own `glab` login (`glab auth login`) as a Maintainer or Owner of
the project, checks that access and stops before any write otherwise. It
adopts the project's first board whose label lists name in-progress, review or
testing work, or creates or completes a board named "Spec Kit Git Flow" with
label lists Backlog, In Progress, Code Review and Ready for Testing. Adopting a
team board changes none of its lists or labels. To adopt a specific board, add
`--board ID`. It writes the `gitlab` key to `.specify/git-flow.json` and
creates the `speckit` label if missing. On GitLab a status is a label list; a
status named Open means no status label, and Done is the closed issue. Setup
calls glab with the remote's bare host name, so self-managed GitLab works; for
an API on a non-default port the operator logs in with
`glab auth login --hostname HOST --api-host HOST:PORT`.

Setup refuses to configure a second host or switch to another project or
board; the owner edits `.specify/git-flow.json` by hand for that. With either
host, when the `statuses` key is absent, setup imports the board's statuses
once into it: GitHub Status options, or GitLab label lists followed by Open
(unless the board hides it) and Closed. It imports nothing when the columns have no working or distinct done
column. Show the owner the printed stage → name mapping and have them review
or edit it before committing. To import again, delete the key and rerun setup.

Batch tests are optional and work with or without a host. Setup never adds them.
Only if the owner wants to test several finished tasks once, show them the
`batch` key of `.specify/git-flow.json`, such as
`{"batch": {"test": ["./check.sh"]}}`, and let them choose the command, limits and
variable names. The command runs task code as the operator's user account and is
not a sandbox. Merge the key through review, and only after every clone and
checkout that runs Git Flow has 1.7.0 or later: 1.6.0 and earlier reject the
whole file and stop.

Report any missing access. Submit only the reviewed setup changes via the
repository's normal PR or MR process. Do not merge automatically.
