# Spec Kit GitHub Flow

Turn open checkboxes in `specs/NNN-name/tasks.md` into GitHub issues, branches and private GitHub Projects cards. The composite action runs in the consuming repository. It does not send task data to this repository. It requires a user-owned GitHub.com repository with a `main` branch, GitHub Issues, Python 3.11+ and the GitHub CLI.

## Install as a Spec Kit extension

From a project initialized with Spec Kit CLI 1.0.13 or later:

```sh
specify extension add github-flow --from https://github.com/colinlemus/spec-kit-github-flow/archive/refs/tags/v0.3.0.zip
specify extension list
```

Review the download and confirm the CLI trust prompt. This is a third-party extension, not Spec Kit's built-in `github` extension. No npm package or running service is needed. For development, use `specify extension add --dev /path/to/spec-kit-github-flow` instead.

| Agent command (Claude skills) | What it does |
| --- | --- |
| `/speckit-github-flow-setup` | Creates the pinned workflow and adds guidance to AGENTS.md and the constitution. Remote configuration requires approval. |
| `/speckit-github-flow-publish` | Runs automatically after task generation in hook-aware agents. Checks the active feature, shows planned branch names and guides the publication PR. |
| `/speckit-github-flow-sync` | Requests a manual rerun of the reviewed workflow on main. |

Other integrations may display dotted commands such as `/speckit.github-flow.setup`. The required `after_tasks` hook is an agent instruction, not a background watcher. It never treats local drafts as published work. Merge the spec and checklist PR to create issues and branches. Do **not** run another task-to-issue importer in parallel.

### Upgrade from v0.1.0 or v0.2.0

Reinstall with the archive above and `--force`, then run setup again. Review
and merge the workflow change in your repository. Setup recognizes only the
exact workflows shipped with those releases (LF or uniform CRLF). If you customized yours, compare
it to [example.yml](example.yml), including the new same-repository PR job,
and use the full commit in [github_flow.py](github_flow.py) for the Action.
Do not just update the old pin: public repositories can block
`pull_request_target`. The new workflow uses `pull_request` instead.

Before upgrading, check imported issues. Only issues authored by the repository
owner or `github-actions[bot]` with one matching repository marker are eligible.
Other authors' reports are ignored even when labeled. Reconcile other imports
and old repository names manually before syncing to avoid duplicates.
Commands, task IDs, project numbers and secret names are unchanged.

### Direct CLI

From the consumer root, if not using an agent:

```sh
flow=.specify/extensions/github-flow/github_flow.py
python3 -B "$flow" setup
python3 -B "$flow" setup --github
python3 -B "$flow" publish
```

Local setup preserves existing instructions and refuses a conflicting workflow. Review amendments through the project's normal process. The optional `--github` step targets the GitHub origin and creates or checks the private board, project number variable and issue label. It needs GitHub CLI authorization for Projects and the repository. Set the repository secret **SPECKIT_PROJECT_TOKEN** separately in Actions settings (project write and issue read); never put its value in a command or spec. The preview selects `SPECIFY_FEATURE_DIRECTORY` or `.specify/feature.json` and does not write to GitHub. Once the workflow and task documents are on main, `python3 -B "$flow" sync` requests a reconciliation if needed.

Removing the extension with `specify extension remove github-flow` unregisters its commands and hook. Review and remove the workflow and guidance separately if retiring automation. Existing GitHub issues, branches and board data are not deleted.

## Standalone Action setup (alternative)

1. Clone this integration. From its root, run `python3 -m spec_kit_github_flow.setup_board OWNER/REPO` with a GitHub CLI login authorized for the repo and Projects (`gh auth refresh -s project`). It creates a private project, a Tasks board view and five Status options. It verifies a matching existing project rather than overwriting it.
2. In the consuming repo, set Actions variable `SPECKIT_PROJECT_NUMBER` to the printed number. Set Actions secret `SPECKIT_PROJECT_TOKEN` to a dedicated credential with write access to that personal project and read access to repository issues. The default Actions token alone cannot update a personal project. Do not paste credentials into YAML. The action uses the job token for repository changes.
3. Copy [example.yml](example.yml) to `.github/workflows/speckit.yml` in the consuming repository, replacing the placeholder with the **full reviewed commit SHA** of this action. Only trusted maintainers should have write access to branches and workflows. The PR handler reads event metadata, never checks out or executes the PR. Do not add PR checkout steps to that job.
4. Publish the workflow and task files on main. Run `gh workflow run speckit.yml --ref main` from the consumer to reconcile. Without a board token, the Action warns and skips status updates. Issue, branch, blocker and PR reference automation still works. Supplying a token requires a positive project number and an accessible private project. Invalid access stops the run.

The same-repository PR job uses issue read and pull request write for comments,
without a source checkout. It ignores forks and non-task branches. GitHub uses
the PR merge revision of the workflow, so restrict write access to trusted
contributors and protect workflow edits. Resolve merge conflicts before
expecting a PR event to run.

## Checklist conventions

Each numbered folder also needs a `spec.md`. Keep spec numbers unique and task IDs stable. For example, in `specs/002-search/tasks.md`:

```md
- [ ] T001 Index the catalog.
- [ ] T002 [US1] Show matches (depends on T001 and 001:T003).
```

Sync rejects missing, self-referential and circular blockers across all specs, including checked history, before writing. It finds trusted issues across all states by a hidden repository/spec/task marker. It updates only the delimited task section, preserves human notes and existing refs, and adds missing GitHub blocked-by relationships to open dependencies. Removing blockers or deleting branches is a maintainer decision. Historical checked entries are skipped; use an explicit migration to import completed history. Closing an issue does not commit edits to your task file.

| Event | Project status |
| --- | --- |
| New open checkbox on main | Backlog |
| Push to `task/002-T002`, draft PR, or unmerged close | In Progress |
| Non-draft PR to main, including later commits | Code Review |
| Merge task PR to main | Ready for Testing |
| Close issue after verification | Done |
| Reopen issue | In Progress |

Use `Refs #123`, not closing keywords. The action adds a reference to the PR and does not close issues at merge. GitHub may independently close issues linked using closing keywords. Avoid conflicting board workflows. Re-running catalog sync preserves existing board progress. Reads that time out or return HTTP 500, 502, 503 or 504 get up to three attempts with one- and two-second waits. Writes are never automatically retried. Check GitHub for partial results before rerunning a failed job. After restoring board access, sync to add missing cards, then replay relevant lifecycle events in order. Catalog sync alone does not reconstruct missed statuses.

## Development

Run `python3 -B -m unittest discover -s tests`. Tests use synthetic data and no live credentials. The installation test exercises a disposable Claude project when the Specify CLI is on PATH.
