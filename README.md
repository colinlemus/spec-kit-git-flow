# Spec Kit GitHub Flow

Turn open checkboxes in `specs/NNN-name/tasks.md` into GitHub issues, branches and private GitHub Projects cards. Everything runs from the CLI with your own GitHub CLI login. No GitHub Actions workflow, Actions secret or Actions variable is needed, so it costs nothing to run in public or private repositories. It requires a user-owned GitHub.com repository with a `main` branch, GitHub Issues, Python 3.11+ and the GitHub CLI, signed in with the `repo` and `project` scopes (`gh auth refresh -s project`).

## Install as a Spec Kit extension

From a project initialized with Spec Kit CLI 1.0.13 or later:

```sh
specify extension add github-flow --from https://github.com/colinlemus/spec-kit-github-flow/archive/420329c90f32e41d26f6ad389c840e4a672a01af.zip
specify extension list
```

This installs v0.4.0 from its reviewed commit, so the download cannot change. Review it and confirm the CLI trust prompt. This is a third-party extension, not Spec Kit's built-in `github` extension. No npm package or running service is needed. For development, use `specify extension add --dev /path/to/spec-kit-github-flow` instead.

| Agent command (Claude skills) | What it does |
| --- | --- |
| `/speckit-github-flow-setup` | Adds guidance to AGENTS.md and the constitution, removes an unmodified workflow from earlier releases, and configures the private board. Remote configuration requires approval. |
| `/speckit-github-flow-publish` | Runs automatically after task generation in hook-aware agents. Checks the active feature, shows planned branch names and guides the publication PR. |
| `/speckit-github-flow-sync` | Creates missing issues, branches, blocker links and cards from reviewed main, then sets every card's status from GitHub's current state. |

Other integrations may display dotted commands such as `/speckit.github-flow.setup`. The required `after_tasks` hook is an agent instruction, not a background watcher. It never treats local drafts as published work. Merge the spec and checklist PR, then run sync to create issues and branches. Do **not** run another task-to-issue importer in parallel.

### Upgrade from v0.3.0 or earlier

Reinstall with the archive above and `--force`, then run setup and `setup --github` again. Setup deletes `.github/workflows/speckit.yml` only if it exactly matches a workflow shipped by an earlier release (LF or uniform CRLF). It refuses a customized one, so remove its jobs by hand. It replaces the released guidance text and leaves customized guidance for you to review. `setup --github` copies the `SPECKIT_PROJECT_NUMBER` variable into `.specify/github-flow.json` once. Review and merge these changes, then delete the `SPECKIT_PROJECT_NUMBER` variable and `SPECKIT_PROJECT_TOKEN` secret, and disable Actions if nothing else uses them. Commits pinned by existing workflows stay downloadable, so nothing breaks before you upgrade.

Only issues authored by the repository owner or `github-actions[bot]` (from earlier releases) with one matching repository marker are recognized. Other authors' reports are ignored even when labeled. Commands, task IDs, branch names and the project are unchanged.

### Direct CLI

From the consumer root, if not using an agent:

```sh
flow=.specify/extensions/github-flow/github_flow.py
python3 -B "$flow" setup
python3 -B "$flow" setup --github
python3 -B "$flow" publish
python3 -B "$flow" sync
```

Local setup preserves existing instructions and refuses a conflicting workflow. Review amendments through the project's normal process. The optional `--github` step targets the GitHub origin and creates or checks the private board and issue label, and writes the project number to `.specify/github-flow.json`. Commit that file: sync reads it from main. The preview selects `SPECIFY_FEATURE_DIRECTORY` or `.specify/feature.json` and does not write to GitHub.

`sync` fetches `origin/main` and reads only the specs and board configuration committed there, never your working tree. Only the repository owner can sync; anyone else stops before any write. Without `.specify/github-flow.json` on main it warns and skips the board, while issue, branch, blocker and PR reference updates still work. Run one sync at a time.

Removing the extension with `specify extension remove github-flow` unregisters its commands and hook. Review and remove the guidance separately if retiring the flow. Existing GitHub issues, branches and board data are not deleted.

## Checklist conventions

Each numbered folder also needs a `spec.md`. Keep spec numbers unique and task IDs stable. For example, in `specs/002-search/tasks.md`:

```md
- [ ] T001 Index the catalog.
- [ ] T002 [US1] Show matches (depends on T001 and 001:T003).
```

Sync rejects missing, self-referential and circular blockers across all specs, including checked history, before writing. It finds trusted issues across all states by a hidden repository/spec/task marker. It updates only the delimited task section, preserves human notes and existing refs, and adds missing GitHub blocked-by relationships to open dependencies. Removing blockers or deleting branches is a maintainer decision. Historical checked entries are skipped; use an explicit migration to import completed history. Closing an issue does not commit edits to your task file.

## Status from GitHub's current state

Each sync ends by setting every open task's card from what is true on GitHub. The strongest matching row wins:

| Evidence | Project status |
| --- | --- |
| Issue closed | Done |
| Task PR merged, and the issue was not reopened after that merge | Ready for Testing |
| Open non-draft task PR to main | Code Review |
| Issue reopened after a merge or close, draft or unmerged task PR, or task branch ahead of main | In Progress |
| None of the above | Backlog |

A task PR is a same-repository PR from `task/NNN-TXXX` to main. Forks and other branches are ignored. Cards only move forward, except after a reopen, so a manual move to a later status is kept. Sync also adds a missing `Refs #N` comment to open task PRs. Use `Refs #123`, not closing keywords. Merging does not close the issue; close it only after verification.

The board changes only when someone runs sync, so run it after a spec PR merges and after pushing, opening, readying, merging or closing task work. Changes made in the web UI or by collaborators appear at the next sync, and a missed run never loses a status: the next sync rebuilds it. On boards with more than 100 cards, a sync with no open tasks reads only the first page, so a closed task's card on a later page turns Done at the next sync with open work. Turn on the project's built-in "Item closed" workflow if you want Done immediately.

Reads that time out or return HTTP 500, 502, 503 or 504 get up to three attempts with one- and two-second waits. Writes are never automatically retried. Check GitHub for partial results before rerunning a failed sync.

## Development

Run `python3 -B -m unittest discover -s tests`. Tests use synthetic data and no live credentials. The installation test exercises a disposable Claude project when the Specify CLI is on PATH.

There is no hosted CI. After pushing a branch, run `python3 -B tools/ci.py`. It tests the exact pushed commit in a clean worktree with the digest-verified Specify CLI 1.0.13 and no credentials in the environment, then records the result as the `ci/local` commit status. Merge only when the PR shows `ci/local` passing. Review a PR's code before running it locally; CI refuses forks and unpushed or uncommitted work.
