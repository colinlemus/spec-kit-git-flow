---
description: Configure Spec Kit GitHub Flow for this project.
---

From the consuming repository root, review AGENTS.md and the project constitution.
Run `python3 -B .specify/extensions/github-flow/github_flow.py setup` and show the
resulting guidance diff and any removed workflow from an earlier release. Do not
edit or delete a customized workflow it refuses; show it to the owner instead.
Follow the project's governance rules for accepting amendments.

Confirm the GitHub owner/repo with the user before remote setup. If authorized,
run `python3 -B .specify/extensions/github-flow/github_flow.py setup --github`.
This configures the private project and issue label and writes the project
number to `.specify/github-flow.json`, copying an existing
SPECKIT_PROJECT_NUMBER variable once. It needs a GitHub CLI login with the
`project` scope; never put tokens in chat or files. Report any missing access.
Submit only the reviewed setup changes via the repository's normal PR process.
Do not merge automatically.
