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

The GitHub host is optional. Only if the owner wants GitHub issues and a
private Projects board, confirm the GitHub owner/repo, then run
`python3 -B .specify/extensions/git-flow/git_flow.py setup --github`. It first
checks that the GitHub CLI is signed in as the repository owner and stops
before any write otherwise. It then creates or verifies the private project
and issue label, completing a board an earlier run left partly created, and
writes the `github` key to `.specify/git-flow.json`, copying an existing
SPECKIT_PROJECT_NUMBER variable once. It needs the repository owner's GitHub
CLI login with the `project` scope; never put tokens in chat or files. To
adopt an existing private project of the repository owner instead, add
`--project N`.

Setup can import the team's existing workflow names once into the `statuses`
key of `.specify/git-flow.json`, only when that key is absent. With
`--github` it reads the project's Status options. If the repository is on
GitLab and the owner wants its board names, run
`python3 -B .specify/extensions/git-flow/git_flow.py setup --gitlab`. When
`statuses` is already set it does not contact GitLab. Otherwise it reads the
issue board or `workflow::` labels once through the operator's own `glab`
login, read-only, calling glab with the remote's bare host name; for an API on
a non-default port the operator logs in with
`glab auth login --hostname HOST --api-host HOST:PORT`. It keeps the defaults
with an explanation when glab or the board is unavailable, and imports nothing
when the columns have no working or distinct done column. When the GitHub
host is also configured, it checks the mapping against that board first and
stops if an imported name is missing there. Show the owner the printed stage →
name mapping and have them review or edit it before committing. To import
again, delete the key and rerun setup.

Report any missing access. Submit only the reviewed setup changes via the
repository's normal PR process. Do not merge automatically.
