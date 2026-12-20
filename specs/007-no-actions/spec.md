# Run without GitHub Actions

**Verified on main**: #56, #57, #58, #59, #60 and #61. All six task issues reached Done.

As the owner I want Spec Kit GitHub Flow to cost nothing to run in any
repository, public or private. All tests and GitHub writes run from the CLI on
a maintainer's machine. GitHub only stores issues, branches, pull requests,
commit statuses and the private project. No workflow, Actions secret or Actions
variable remains, and Actions can be disabled in repository settings.

Today every push, pull request event, labeled issue event and manual sync starts
a job. On a private repository each job is billed as at least one minute, even
though the jobs here take 5 to 16 seconds. In the last 100 runs of this
repository, 86 jobs ran. Public repositories are free today, but consumers copy
`example.yml` into private ones.

## US1 — Verify changes with a local CI command

- Replace `.github/workflows/test.yml` with a development-only command in
  `tools/ci.py`. Do not ship it in the extension.
- Test only a pushed, committed revision. Refuse a dirty tree or a HEAD that
  is not on origin. Run in a temporary detached worktree of that exact commit,
  never in the working copy, and remove the worktree afterwards.
- Keep the 005 guarantees. Install Specify CLI 1.0.13 from the binary wheel,
  verified by the same SHA-256, into a fresh virtual environment for each run.
  A cached download is allowed only if its digest is checked again. A bad
  digest must fail before anything runs. Pass the CLI through
  `SPECIFY_TEST_CLI`, and run the full suite, including the native install
  test. Never skip silently.
- Run tests with a scrubbed environment: no `GH_TOKEN`, `GITHUB_TOKEN` or
  other credential variables. Run only branches of this repository. Refuse
  fork pull requests. The constitution must say to review code before running
  it locally, because local runs can still read files the user can read.
- Record the result as the commit status `ci/local` on that commit (success
  or failure) with a short description. Never include paths, hostnames or
  output. Commit statuses are free on every plan.
- Merge only when the pull request head has a successful `ci/local` status.
  Where branch protection is free (public repositories), require that check
  on main. Elsewhere the documented agent flow checks it with
  `gh pr checks` before merging.

## US2 — Sync from the CLI with the operator's own login

- `github_flow.py sync` runs the catalog sync locally instead of dispatching
  a workflow. Read the catalog from a fresh fetch of `origin/main`, never the
  working tree, so only reviewed tasks are published. Keep the existing
  validation, idempotence, retry and pre-write checks.
- Use the operator's `gh` login, with `repo` and `project` scopes, for issue,
  branch and board access. No token is stored in the repository or in Actions
  secrets, and none is printed.
- Only the repository owner may write. If the authenticated user is someone
  else, stop before any write and explain why. This keeps the current trust
  rule (issues by the owner, or by `github-actions[bot]` from earlier releases)
  and avoids duplicates from untrusted authors.
- Store the project number in a committed, reviewed `.specify/github-flow.json`
  instead of the `SPECKIT_PROJECT_NUMBER` Actions variable. Setup migrates an
  existing variable value once, verifies the project as today, and leaves
  deleting the variable to the owner.
- Without a configured project, warn and keep the issue, branch, blocker and
  pull request reference behavior, as today.

## US3 — Set status from GitHub's current state, not events

Replace the push, pull request and issue event handlers with a reconcile step
that runs at the end of every `sync`. For each trusted task issue, the
strongest applicable status wins:

| Evidence | Status |
| --- | --- |
| Issue closed | Done |
| Issue open, task PR merged, and the issue was not reopened after that merge | Ready for Testing |
| Open non-draft task PR to main | Code Review |
| Issue reopened after a merge, open draft task PR, or task branch ahead of main | In Progress |
| None of the above | Backlog |

- A task PR is a same-repository PR from `task/NNN-TXXX` to main. Forks and
  other branches are ignored, as today.
- Add the missing `Refs #N · Spec Kit task KEY` comment to open task PRs, with
  the current deduplication.
- Keep board progress. Never move a card backwards except for a reopen after
  a merge or close. Closed issues always show Done. Keep a manual move to a
  later status.
- Keep reads bounded. A catalog with no open tasks makes no per-task reads,
  as in 006. For each open task, make at most one PR lookup. Compare the
  branch with main only if there is no PR, and read issue events only for an
  open issue with a merged PR. Measure API calls in tests, not time.
- Missed events no longer matter. Rerunning `sync` rebuilds every status, so
  the README note that missed statuses cannot be reconstructed is removed.

## US4 — Retire the Action everywhere

- Consumers: setup no longer installs a workflow or asks for a secret. It
  deletes an unmodified released `speckit.yml` (any digest in
  `RELEASED_WORKFLOWS` or the current pinned workflow) as a reviewable local
  change. It refuses a customized one and explains how to remove it. It tells
  the owner they can delete `SPECKIT_PROJECT_TOKEN` and `SPECKIT_PROJECT_NUMBER`
  and disable Actions. It never does this itself.
- Remove `action.yml`, `example.yml`, the Action entrypoint
  `spec_kit_github_flow/__main__.py`, the event handler `react()` and
  their tests. Commits pinned by existing consumers stay downloadable and keep
  working, so nobody breaks until they upgrade.
- Update the guidance text, commands, README event table and extension
  version (0.4.0). The guidance changes "The main workflow owns issue and
  branch creation" to "`sync` on reviewed main owns issue and branch creation".
  Agents run `sync` after a spec PR merges and after they push, open, mark
  ready, merge or close task work.
- This repository: delete `.github/workflows/`, verify with `ci/local`, and
  publish this spec's own final state with the CLI `sync`. After the owner
  approves, delete the secret and variable and disable Actions.

## Clarifications and implementation plan

- **Cost target:** zero workflow files, secrets and Actions variables in this
  repository and in newly set-up consumers. After the switch-off, no Actions
  runs appear for this repository. Issues, Projects, commit statuses and
  branch protection on public repositories are all free.
- **Trade-off accepted:** the board updates only when someone runs `sync`.
  Changes made in the web UI or by collaborators show up at the next owner
  `sync`. Two simultaneous runs have no shared lock. Today's duplicate-identity
  check makes a race fail loudly on the next run instead of silently creating
  a second issue. Document running one sync at a time.
- **Constitution:** principle 3 currently requires pinned Actions, no PR code
  in privileged jobs, and separate repository and board credentials. Amend it
  first (proposed 2.0.0, because a rule is removed) to: pin the CLI artifact by
  digest, review code before running it locally, scrub credentials from test
  runs, and use only the operator's own login with nothing stored.
- **Order:** Actions stay on until the last task, so each step can be checked
  against the old behavior. Start each task with failing offline tests. Mock
  only `gh` and git calls, and assert which writes must not happen. Check owner
  and non-owner, configured and unconfigured board, inactive and active
  catalogs, reopen-after-merge, forks, and dirty or unpushed CI runs.
- **Open questions for review:** the config file path, the status context
  name `ci/local`, and whether a collaborator should be allowed a read-only
  `sync --check` report.
