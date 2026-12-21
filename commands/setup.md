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
`python3 -B .specify/extensions/git-flow/git_flow.py setup --github`. It
creates or verifies the private project and issue label and writes the
`github` key to `.specify/git-flow.json`, copying an existing
SPECKIT_PROJECT_NUMBER variable once. It needs the repository owner's GitHub
CLI login with the `project` scope; never put tokens in chat or files. Report
any missing access. Submit only the reviewed setup changes via the repository's
normal PR process. Do not merge automatically.
