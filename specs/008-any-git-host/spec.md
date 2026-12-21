# Work with any Git host (1.0.0)

**Verified on main**: #73, #74, #75, #76, #77, #78, #79 and #80. End to end on a bare local remote without `gh`: sync, In Progress, review, merge, check → Done.

As the owner I want Spec Kit task tracking to depend on Git only, so it works
with any remote: GitHub, GitLab, Bitbucket, Gitea, a self-hosted server or a
bare repository on disk. Today every step needs the GitHub CLI and the GitHub
API: issues, branches, Projects cards, pull request lookups and commit
statuses. Release this as **Spec Kit Git Flow 1.0.0**.

Git already holds everything the flow needs. `tasks.md` on main is the list of
tasks, one branch per task is the work, and the main history shows what
merged. Git notes, which every Git host stores, record review and CI results.
GitHub becomes an optional host adapter that mirrors the same state into
issues and a Projects board. Users who don't enable it never need `gh`, a
GitHub account or network access beyond their Git remote.

## US1 — Publish task branches to any Git remote

- `git_flow.py sync` fetches main, task branches and notes from the
  configured remote into the private `refs/git-flow/<remote>/` namespace,
  reads `specs/` from the fetched main commit, never the working tree, and
  validates the whole catalog before any write, as today.
- For each open (unchecked) task without a branch or merge evidence (US2), it
  creates `task/NNN-TXXX` at the fetched main commit with
  `git push <remote> <sha>:refs/heads/task/NNN-TXXX`. It never force-pushes,
  moves, resets or deletes an existing branch. A rejected push is reported,
  not retried.
- It uses the operator's existing Git credentials (SSH key or credential
  helper). It stores no token and never prints the remote URL, which may
  contain credentials.
- It never changes the working tree, index, HEAD or local branches.
- Configuration lives in a committed, reviewed `.specify/git-flow.json`.
  Every key is optional: `{"remote": "origin", "main": "main"}` are the
  defaults. Both values must be valid Git names (no option-like values).
  The `remote` and `main` keys come from the working tree, since they say
  where to fetch; the `github` key comes from fetched main. Setup writes it.

## US2 — Status from Git alone

`git_flow.py status` prints every open task's status, with blockers. It is
read-only apart from fetching. `--json` gives the same data for tools. Sync
prints the same status lines after its writes. For each task, the first
matching row wins:

| Evidence on the remote | Status |
| --- | --- |
| The task is checked in `tasks.md` on main | Done |
| The task branch has commits not on main, and its tip has a review note | Code Review |
| The task branch has commits not on main | In Progress |
| Main merged the task branch: a merge commit on main's first-parent history whose second parent is the branch tip, or whose subject names the branch | Ready for Testing |
| Otherwise | Backlog |

- **Blocked:** a task with a dependency that isn't Done shows
  `blocked by KEY, …` next to its status.
- **Review:** `git_flow.py review KEY` records `review` for the current task
  branch tip in `refs/notes/git-flow` and pushes that notes ref. A new commit
  moves the task back to In Progress, because the note stays on the old tip.
  Before writing, it fetches the notes ref. A rejected notes push reports the
  error and asks for a rerun.
- **Merging:** use a merge commit. This is the default for `git merge` of a
  diverged branch and for the merge buttons on GitHub, GitLab and Bitbucket.
  A deleted branch still counts as merged when main has its merge commit.
  Squash and rebase merges show In Progress until the box is checked. Document
  this.
- **Done:** check the box on main by reviewed merge after verifying the
  change. To reopen, push new commits to the task branch.
- **No stored board:** status is computed on every run, so it never drifts
  and needs no reconcile writes.

## US3 — GitHub as an optional host

- `.specify/git-flow.json` may add `{"github": {"project": N}}`. Only then
  does sync also run the existing GitHub issue, blocker, Projects card and
  `Refs #N` behavior from 0.4.0, unchanged, with the same owner-only rule and
  the operator's `gh` login. Task branches are created by Git (US1) in both
  modes.
- `setup --github` configures that host as today. It creates or verifies the
  private board and label and writes the `github` key. Without it, nothing
  calls `gh` or the GitHub API.
- **Migration:** setup moves an existing `.specify/github-flow.json`
  (`{"project": N}`) to `.specify/git-flow.json` as `{"github": {"project": N}}`
  and deletes the old file, as reviewable local changes. A consumer such as rsi
  keeps its issues and board after upgrading.
- `extension.yml` no longer requires `gh`. Only Python 3.11+ and Git are
  required.

## US4 — Local CI on any host

- `tools/ci.py` (development only) accepts any Git remote. It tests a pushed
  commit exactly as today, with the clean detached worktree, verified Specify
  wheel and scrubbed environment.
- It records the result as a note in `refs/notes/ci` on the tested commit:
  `ci/local: success · N tests passed with specify 1.0.13`, or failure. It
  pushes that notes ref.
- When the `github` host is configured, it also posts the `ci/local` commit
  status, so existing branch protection keeps working.
- The merge rule becomes "merge only when the head commit has a passing
  `ci/local` note". It can be checked with
  `git notes --ref=ci show <sha>`.

## US5 — Rename and release 1.0.0

- Extension id `git-flow`, name **Spec Kit Git Flow**, commands
  `speckit.git-flow.setup`, `.publish`, `.sync`, `.status` and `.review`.
  Script `git_flow.py`, package `spec_kit_git_flow`. GitHub-specific code
  moves to `spec_kit_git_flow/github/`. Version 1.0.0.
- The guidance heading becomes `## Spec Kit Git Flow` and describes the Git
  flow, plus the GitHub host where configured. Setup replaces every released
  `## Spec Kit GitHub Flow` guidance block and warns on customized ones, as
  today. It still removes unmodified released workflows.
- The README leads with the Git flow on any host. It gives the GitHub host its
  own section and an upgrade path from 0.x: reinstall under the new id, remove
  `github-flow`, run setup.
- Release by pushing the annotated Git tag `v1.0.0`, which works on every
  host. With owner approval, rename the GitHub repository to
  `spec-kit-git-flow`. GitHub redirects the old URLs, so pinned installs keep
  working.

## Clarifications and implementation plan

- **Why notes:** notes are plain Git refs. Every host stores and transfers
  them, and they never change commits or branches. One note per commit keeps
  review and CI tied to the exact code reviewed or tested.
- **Order:** T001 amends the constitution to 3.0.0. Git replaces GitHub as
  the required platform, and the CI and merge rules change. T002 is a pure
  rename and move with no behavior change, so later diffs stay small. T003
  adds the Git layer. T004, T005 and T006 then run in parallel on separate
  files. T007 documents and versions. T008 switches this repository.
- **Tests:** offline only. Core behavior uses real temporary Git repositories:
  a bare remote plus clones, with no network and no `gh`. Assert what must not
  happen as well, such as force pushes, local branch changes, GitHub calls
  without the host, and printed remote URLs. Cover a deleted merged branch,
  squash merges, review then new commit, blockers, invalid config names and a
  rejected push.
- **This repository** keeps the GitHub host. Its issues, board and branch
  protection continue, and the core Git status works alongside them.
- **Out of scope:** upgrading consumers such as rsi, which the owner upgrades
  separately with the documented path; host pull or merge request APIs other
  than GitHub; and storing a board anywhere.
