# Implementation Plan: Batch PRs (1.7.0)

**Branch**: `spec/016-batch-review` | **Date**: 2026-12-29 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/016-batch-review/spec.md`

## Summary

Build the batch in a throwaway repository, test it there, then publish a record,
a batch branch and, with a host, one PR or MR. The record lets stage derivation
see tasks that main's first-parent history no longer names.

## Technical Context

**Language/Version**: Python 3.11.4 or newer, Git 2.29 or newer

**Primary Dependencies**: Standard library; optional `gh` or `glab`

**Storage**: `refs/heads/batch/*` and `refs/notes/git-flow-batch` in Git;
optionally one local test checkout in the user's cache directory

**Testing**: `python3 -B -m unittest discover -s tests`, offline

**Target Platform**: macOS and Linux command line

**Project Type**: CLI and Spec Kit extension

**Performance Goals**: One test run per passing batch, whatever its size

**Constraints**: No service, no stored credentials, no force-push

**Scale/Scope**: 5 tasks per batch by default, at most 20

## Constitution Check

*GATE: checked before research and again after design. The defaults comply. One
optional setting needs an exception; see principle 3.*

1. **Review before publication**: a person reviews and merges the batch. Settings
   take effect only from reviewed main.
2. **Safe to repeat**: everything is validated first; equal inputs give an equal
   commit; pushes are create-only or leased; an uncertain host write is never
   retried.
3. **Narrow privileges**: the command comes from main, and task text never reaches
   the PR or the command. For "run tests without credentials in their environment":
   - By default this complies: no variable that carries a credential is passed.
   - With listed names it still complies when no value is a credential. Known
     credential names are refused, but an unfamiliar one cannot be detected, so
     the reviewer checks each name.
   - Listing `HOME`, or another variable that leads to credential files, meets the
     wording but not the intent: tests can then read those files. That is an
     exception. Under Governance, the review of that setting records it and the
     owner's approval. The tool never lists `HOME` by itself.
   - In every mode test code runs as the operator's user and could open files by
     absolute path. An empty home is not a sandbox.
4. **Prove each change**: every task starts with failing offline tests, including
   what must not be written. The batch head needs its own passing `ci/local` note
   in this repository, like any other head.

## Research: what a local experiment proved

A throwaway bare remote and clone ran the 1.6.0 stage code and a prototype of the
record rule below. T003 depends on T001 and its branch contains T001's commits.

| Case | 1.6.0 | With batch records |
| --- | --- | --- |
| Batch landed by a merge commit | All tasks Ready, but no branch is deletable | All Ready, all unmoved branches deletable |
| A task branch then deleted by hand | Task falls to Backlog; full sync recreates the branch | Stays Ready; not recreated |
| Batch landed by fast-forward | All Ready and deletable | Same |
| Batch landed by squash | In Progress, branches kept | Same |
| New work on a task branch before or after landing | In Progress, branch kept | Same; its batch mates stay Ready |
| Dependent branch containing its blocker | Both Ready | Both Ready and deletable |
| Batch holding an unselected task's commits | The unselected task turns Ready | Same, so `batch` must refuse it |

So sync is already safe but incomplete: it never deletes unmerged work, yet a
batch needs new evidence to finish. The experiment also showed:

- `git merge --no-ff` adds no commit for a task whose commits are already in the
  batch; `git commit-tree` with both parents does.
- With fixed commit dates, the same main, tips, order and identity rebuild the
  same commit ID. A moved main gives a different one.
- Comparing the landing merge's tree with the batch commit's tree detects a main
  that moved, including when a second batch lands after the first.
- 1.6.0 already fetches `refs/notes/git-flow*`, so the new notes ref is carried.
- A repository that borrows the operator's objects can build the batch with no
  remote and without touching the operator's HEAD or branches.

A second experiment used a fake check that reads a toolchain file in `HOME`,
compares with `origin/main` and saves its result in the Git directory:

| Test setup | Result |
| --- | --- |
| First design: empty `HOME`, no `origin/main`, new checkout | Fails: no toolchain, no `origin/main` |
| `origin/main` set, no names listed | Fails: no toolchain |
| `HOME` listed, new checkout, earlier result demanded | Fails: no earlier result |
| `HOME` listed, reused checkout | Passes; the next batch finds the earlier result and build output |

With the reused checkout it also showed:

- `git fetch origin` and `git push origin` fail, and an unlisted token is absent.
- A second run at once, a changed or untracked file, an added remote, a moved HEAD
  and a kept ignored file that the batch now tracks are each refused, and the files
  stay. `git status` misses a file marked assume-unchanged; a fresh index finds it.
- A hook and a file-monitor program planted in the Git directory did not run when
  the tool prepared the checkout with both disabled.
- A commit made there by test code does not change the batch commit already held in
  the operator's repository.
- Without a private ref holding its last commit, pruning the operator's repository
  breaks the reused checkout; with one it stays usable.

Not proven: any GitHub or GitLab behavior. See Assumptions in the spec.

## Design

**Settings**, read from fetched main in `.specify/git-flow.json`:

```json
{"batch": {"test": ["./check.sh"], "limit": 5, "timeout": 1800,
           "env": ["CARGO_HOME"], "reuse_checkout": true}}
```

`test` is required, a non-empty list of non-empty strings. `limit` is 1 to 20 and
`timeout` is 1 to 86400 seconds. `env` defaults to an empty list of unique,
plain variable names. `reuse_checkout` is a boolean, default false. Refused names,
ignoring case: `SSH_AUTH_SOCK`, `SSH_AGENT_PID`, `SSH_ASKPASS`, every `GIT_*`, and
any name holding the word AUTH, TOKEN, SECRET, PASSWORD, PASSWD, PASSPHRASE,
CREDENTIAL, CREDENTIALS or PAT, or the pair API_KEY, ACCESS_KEY or PRIVATE_KEY.

**Build**: order by dependencies, then by the order given. In a temporary
repository with borrowed objects and no remote or hooks, merge each tip without
committing, then write the merge with `commit-tree`. Take the commit date from
the newest input. Fetch the result into a private ref before any test runs, so
test code cannot change what is published. Refuse if the result's checked tasks
differ from main's.

**Test**: run the command at the result with `PATH`, `LANG`, `LC_ALL`,
`LC_CTYPE`, `TMPDIR`, the listed names, isolated Git settings and an empty `HOME`
unless `HOME` is listed, with input closed. Set `refs/remotes/<remote>/<main>` to
the batch's main commit without configuring a remote. Kill the whole process group
at the time limit. Output goes to the operator's terminal only; the tool itself
prints variable names, never values.

**Reused checkout**: one per operator clone, in
`${XDG_CACHE_HOME:-~/.cache}/spec-kit-git-flow/checkouts/<digest of the clone's
Git directory>`, readable only by the user. It has its own `.git` directory and
borrows the clone's objects; a private ref in the clone holds its last commit.

1. Take an operating-system lock on a file beside it, or refuse. The lock ends with
   the process, so a crash leaves none behind.
2. Refuse if HEAD is not the held commit, a remote is configured, a tracked file
   differs from a freshly built index, or a file is neither tracked nor ignored by
   the project's `.gitignore` files.
3. Check out the batch commit without force and without overwriting ignored files,
   repeat the checks, then update the held commit and the remote-tracking main.

The tool's own Git commands there use the test environment with hooks and file
monitors disabled, since earlier test code may have changed that Git directory. A
refusal prints the reason, the path and that the directory can be deleted when no
batch is running; the next run then creates a new one. The tool never deletes it.

**Publish**, in this order, after rechecking main and each tip on the remote:

1. The record, pushed under a lease to `refs/notes/git-flow-batch` as a note on
   the batch commit: one `task task/NNN-TXXX TIP` line per task and
   `tested DIGEST`, a digest of the command, the sorted variable names and
   `reuse_checkout`. Variable values are never part of it.
2. The branch `batch/<first 12 characters of the commit>`, create-only.
3. With a host, one PR or MR, confirmed by source, target and tip.
4. The existing `review` note on every task tip.

A rerun skips each step already done. A matching record skips the test run.

**Stage**: a task is merged when a recorded batch commit is an ancestor of main
and lists its branch. This joins the existing merge-subject evidence; the
In Progress, untouched-branch and Done rules still come first.

**Isolate**: test main, then binary-search the ordered list for the shortest
failing start of it. Every start includes the blockers of its tasks. The last
task of that start is named: one test of main plus at most three for five tasks.
Each group uses the same checkout mode; a refused checkout stops the search.

**Two batches and stale batches**: an unmerged `batch/*` branch with a record is
live. Overlap is refused. It is stale when main or a recorded tip has moved.
Discard is a leased delete after checking that each commit is on main, on a
fetched task branch or is one of the batch's own merges.

## Project Structure

### Documentation (this feature)

```text
specs/016-batch-review/
├── spec.md
├── plan.md              # Includes research and design
├── tasks.md
└── checklists/requirements.md
```

### Source Code (repository root)

```text
git_flow.py                      # batch command, several sync keys, guidance
extension.yml                    # 1.7.0, speckit.git-flow.batch
README.md
commands/{batch,sync,setup}.md
spec_kit_git_flow/
├── batch.py                     # new: order, build, checkout, test, isolate
├── config.py                    # batch settings
├── git.py                       # records, batch branches
├── state.py                     # record evidence
├── tracker.py                   # one review for several tasks
└── {github,gitlab}/issues.py    # only if the shared review calls need it
tests/test_batch*.py, tests/test_scoped_sync.py, tests/test_scoped_hosts.py
```

**Structure Decision**: keep the single package. Only `batch.py` is new; the host
adapters keep one shared contract.

## Release and acceptance

T001 raises the version to 1.7.0 in `extension.yml` and every README install
command, because CI refuses changed shipped files at a tagged version. Tag
v1.7.0 only after T009; until then the README's archive links do not resolve.

After release, on one GitHub and one GitLab test project, batch a blocker and its
dependent, merge with a merge commit and record: whether the task reviews show as
merged, whether the host deletes any branch, and that both tasks stay Ready.
Repeat Git-only. Report host behavior that differs; do not work around it
silently.
