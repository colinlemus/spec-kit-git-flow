# Spec Kit → GitHub

Turn open checkboxes in `specs/NNN-name/tasks.md` into GitHub issues, branches and private GitHub Projects cards. The composite action runs in the consuming repository. It does not send task data to this repository. It requires a user-owned GitHub.com repository with a `main` branch, GitHub Issues, Python 3.11+ and the GitHub CLI.

## Setup

1. Clone this integration. From its root, run `python3 -m speckit_github.setup_board OWNER/REPO` with a GitHub CLI login authorized for the repo and Projects (`gh auth refresh -s project`). It creates a private project, a Tasks board view and five Status options. It verifies a matching existing project rather than overwriting it.
2. In the consuming repo, set Actions variable `SPECKIT_PROJECT_NUMBER` to the printed number. Set Actions secret `SPECKIT_PROJECT_TOKEN` to a dedicated credential with write access to that personal project and read access to repository issues. The default Actions token alone cannot update a personal project. Do not paste credentials into YAML. The action uses the job token for repository changes.
3. Copy [example.yml](example.yml) to `.github/workflows/speckit.yml` in the consuming repository, replacing the placeholder with the **full reviewed commit SHA** of this action. Only trusted maintainers should have write access to branches and workflows. The PR handler reads event metadata, never checks out or executes the PR. Do not add PR checkout steps to that job.
4. Publish the workflow and task files on main. Run `gh workflow run speckit.yml --ref main` from the consumer to reconcile. Without the board secret, catalog sync still creates issues and branches with a warning; lifecycle events require the secret.

## Checklist conventions

Each numbered folder also needs a `spec.md`. Keep spec numbers unique and task IDs stable. For example, in `specs/002-search/tasks.md`:

```md
- [ ] T001 Index the catalog.
- [ ] T002 [US1] Show matches (depends on T001 and 001:T003).
```

Sync validates the catalog first and finds issues across all states by a hidden repository/spec/task marker. It updates only the delimited task section, preserves human notes and existing refs, and adds missing GitHub blocked-by relationships to open dependencies. Removing blockers or deleting branches is a maintainer decision. Historical checked entries are skipped; use an explicit migration to import completed history. Closing an issue does not commit edits to your task file.

| Event | Project status |
| --- | --- |
| New open checkbox on main | Backlog |
| Push to `task/002-T002`, draft PR, or unmerged close | In Progress |
| Non-draft PR to main, including later commits | Code Review |
| Merge task PR to main | Ready for Testing |
| Close issue after verification | Done |
| Reopen issue | In Progress |

Use `Refs #123`, not closing keywords. The action adds a reference to the PR and does not close issues at merge. GitHub may independently close issues linked using closing keywords. Avoid conflicting board workflows. Re-running catalog sync preserves existing board progress. After a failed event, fix access and rerun that event in Actions. For large imports, respect GitHub rate limits; catalog runs are resumable.

## Development

Run `python3 -B -m unittest discover -s tests`. Tests use synthetic data and no live credentials.
