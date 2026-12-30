# Spec Kit Git Flow

Turn open checkboxes in `specs/NNN-name/tasks.md` into one Git branch per task and report each task's status from Git alone. It works with any Git remote: GitHub, GitLab, Bitbucket, Gitea, a self-hosted server or a bare repository on disk. It needs only Python 3.11.4 or newer and Git 2.29 or newer, and writes with your existing Git credentials. There is no service, workflow, token or stored board.

GitHub and GitLab are optional hosts on top of that Git core, and they behave the same. With one configured, sync also mirrors each open task to an issue with dependency links and a card on a board: a private GitHub Projects board, or a GitLab issue board. See [Hosts](#hosts).

## Install as a Spec Kit extension

From a project initialized with Spec Kit CLI 1.0.13 or later:

```sh
specify extension add git-flow --from https://github.com/colinlemus/spec-kit-git-flow/archive/refs/tags/v1.7.0.zip
specify extension list
```

Review it and confirm the CLI trust prompt. This is a third-party extension, not Spec Kit's built-in `git` or `github` extension. To install from another host or mirror, clone tag `v1.7.0` and install the checkout:

```sh
git clone --branch v1.7.0 --depth 1 <mirror-url> spec-kit-git-flow
specify extension add --dev ./spec-kit-git-flow
```

`--dev` copies the shipped files into `.specify/extensions/git-flow/` once; it does not link the checkout. After changing the checkout, reinstall with `specify extension add --dev <path> --force`.

| Agent command (Claude skills) | What it does |
| --- | --- |
| `/speckit-git-flow-setup` | Adds or updates the guidance in AGENTS.md and the constitution, removes an unmodified workflow from 0.x releases, migrates 0.x configuration and, on request, configures the GitHub or GitLab host and imports its board's statuses once. |
| `/speckit-git-flow-publish` | Runs automatically after task generation in hook-aware agents. Checks the active feature, shows planned branch names and guides the publication PR or MR. |
| `/speckit-git-flow-sync` | With one or more keys, [sync those finished tasks](#sync-by-key). Without one, publish missing branches and synchronize issues, links and board status across the project. |
| `/speckit-git-flow-status` | Prints every open task's status and blockers from Git. Read-only apart from fetching. |
| `/speckit-git-flow-review` | Marks a task branch's pushed tip for Code Review with a Git note. With [automatic review](#automatic-review) enabled, first opens or reuses a PR or MR. |
| `/speckit-git-flow-batch` | [Tests several finished tasks once](#batch-several-tasks) as one result and publishes it as one batch branch. |
| `/speckit-git-flow-implement` | Runs after `/speckit-implement` in hook-aware agents. Requests review only for one authorized, verified and pushed task when automatic review is enabled. |

Other integrations may display dotted commands such as `/speckit.git-flow.setup`. The `after_tasks` and `after_implement` hooks are agent instructions, not background watchers. Merge the spec and checklist to main, then run sync to create task branches. Do **not** run another task importer in parallel.

## The flow

1. Merge the reviewed `spec.md` and `tasks.md` to main by your normal review path.
2. Run sync. For each open task without a branch or a merge, it pushes `task/NNN-TXXX` at the fetched main commit and records that commit as the branch's creation point.
3. Check out the task branch, commit and push. The task is In Progress. Do not check the task's box on the task branch: `/speckit-implement` marks finished tasks `[X]`, so uncheck them before pushing for review. Status and sync warn about a task checked on its own unmerged branch.
4. Run `review KEY` (for example `review 002:T001`) when the pushed work is ready. The task moves to Code Review. A new commit on the branch moves it back to In Progress, so request review again after pushing fixes.
5. Merge the task branch into main with a merge commit. Run `sync KEY` for Ready for Testing and cleanup of that merged branch.
6. After verification, merge the reviewed checkbox change on main. Run `sync KEY` again for Done.

To reopen a merged (Ready for Testing) task, push new commits to its branch again; it moves back to In Progress. Done is final: commits on the branch of a Done task change nothing. To reopen a Done task, uncheck its box in `tasks.md` on main through your normal review path. Run sync after a spec merges and after task work; run status any time.

### Sync by key

Use `python3 -B .specify/extensions/git-flow/git_flow.py sync 002:T001` after a
task merge, or name several finished tasks: `sync 002:T001 002:T002`. This
validates the full catalog on fetched main and the trusted host issue index,
but updates only the selected tasks. It checks no dependency
links or other tasks' reviews. It does not create issues or branches, rewrite
issue descriptions or move parked open cards. Branch deletion uses the same
merged-tip and lease checks as full sync.

Each task must be merged or checked on main. A configured host requires an
existing task issue and GitHub requires its project card. If one key is
invalid, repeated, unknown or not merged, nothing is written for any of them.
Use distinct ready and done names on GitLab to avoid closing an open issue. A
refusal never falls back to a bulk operation. The reported Git stage is not confirmation
that a parked card moved. Use plain `sync` for new specs, bulk checklist
updates, dependency changes or explicit repair.

### Batch several tasks

Merging finished tasks one by one repeats the full test run for each, because every merge changes main under the next one. `batch 002:T001 002:T002` tests them together once:

1. It fetches main and merges each task's pushed tip onto it in a temporary repository, blockers first and otherwise in the order given, with one merge commit per task that names its branch.
2. It runs the [reviewed test command](#batch-tests) once on that exact commit, in a separate checkout. There, the remote's main is the main commit the batch was built on, but no remote is configured, so fetch and push by remote name fail.
3. If the test passes and neither main nor a task branch has moved, it publishes a record in `refs/notes/git-flow-batch`, the branch `batch/ID`, the PR or MR if a host is configured, and a review note on each task tip. The tasks move to Code Review.

A person then reviews and merges the batch branch with a merge commit. Without a host, the command prints the merge command to use. With GitHub or GitLab configured, the command opens one PR or MR to merge there. After the merge, run `sync` with the same keys. If main moved after the test, discard the batch and run `batch` again.

With a [host](#hosts), `batch` needs the same permissions as sync, and every task needs exactly one open task issue; both are checked before the test runs. The batch settings on reviewed main are the permission to open the PR or MR, so `auto_review` is not needed. It is not a draft, lists each task as `Refs #N`, names the main commit and the tested commit, and asks for a merge commit and for a rebuilt batch if main has moved. It has no closing keyword, task text or test output. A matching open review is reused, and missing issue references are added as comments. A draft, a second open review or a closed, unmerged one stops the batch before the test. If the host does not confirm the creation, `batch` stops and never repeats it: check the host, then run the same command again to finish.

Every task must be open, unblocked or blocked only by tasks in the same batch, and have pushed work that is not on main. Batch refuses all of them if one is not, if a task branch contains another open task that is not in the batch, if a branch changes a checkbox in `tasks.md`, or if the branches conflict: resolve a conflict on the task branch. A refusal, conflict or failed test publishes nothing.

Add `--isolate` to find the task that breaks a failed batch. It tests main alone, then smaller starts of the batch, and names the first task that makes the test fail: at most four more test runs for five tasks. It also prints a `batch` command for the rest, leaving out every task that needs the named one. If main itself fails, it says so and blames no task. A failed batch publishes nothing, and no task is dropped for you. A test that fails at random can name the wrong task.

Batches that share no task can wait side by side; when one merges, the others are stale because main moved. Batch refuses a task that another unmerged batch holds, names that batch and says whether it is stale. To replace or abandon it, run `batch --discard batch/ID` and batch again. Discard deletes only that branch, under a lease. It refuses a branch without a batch record, and one with commits that are not on main, on a task branch or among the batch's own merges. An open PR or MR for the branch is left for a person to close. A squash-merged batch also keeps its branch until you discard it.

**Known limit:** a batch whose PR or MR was closed without a merge cannot be published again as the identical batch. The same tasks, tips, order and main always give the same branch name, and `batch` refuses a branch that has a closed, unmerged PR or MR, even after a discard. Reopen that PR or MR, or change the batch: push new work, batch other tasks or another order, or wait until main moves.

Rerunning the same command on the same main and task tips rebuilds the same commit, so an interrupted run finishes what is left without testing again. Changing the test command, the listed variable names or checkout reuse causes a new test. Batch needs a Git committer identity. It never merges to main, checks a box, force-pushes or moves a published batch branch, and your checkout, branches and index stay as they are. Batch merge commits are unsigned, and submodules and Git LFS content are not fetched for the test.

### Automatic review

By default, `review KEY` only pushes a Git note. To open a GitHub pull request or GitLab merge request too, add `"auto_review": true` alongside your [host](#hosts) in `.specify/git-flow.json` and merge the change to main through review. For example, for GitHub project 7:

```json
{"github": {"project": 7}, "auto_review": true}
```

Run sync to create the task issue, then request review when the work is verified and pushed. With the same host permissions as sync, `review 002:T001` opens a non-draft PR or MR from `task/002-T001` to the configured main branch. Its body links the issue with `Refs #N`, not a closing keyword. If a matching non-draft review is already open, the command reuses it and adds a missing issue reference. It pushes the Git note only after creating or reusing a review.

- The task must be open and unblocked on main, unchecked on the task branch and have unmerged pushed work. It needs exactly one matching task issue, and that issue must be open.
- A draft or multiple matching open reviews stop automatic review. A closed, unmerged review blocks creating a replacement. Resolve it on the host first. A previous merge does not prevent review of new work.
- If creation may have succeeded, inspect the host before rerunning. Writes are not retried automatically. If the notes push failed, rerun `review KEY` to reuse the open review.

In a hook-aware agent, `after_implement` calls `review KEY --implemented` only with prior owner permission for one explicitly completed and verified task. The checked-out task branch must be clean and match the pushed tip. With no host or with `auto_review` absent or false, the hook does nothing and manual review stays note-only.

A push alone never requests review. Neither `sync` nor `status` opens a PR or MR. Review never commits or pushes task work, merges, clears blockers, checks boxes or closes issues. Run sync to mirror review on the board.

### Dependent tasks

Sync creates a dependent task's branch together with the others, at the main commit it fetched, normally the spec merge, so the branch does not contain its blocker's work. Once the blocker is merged to main, merge main into the blocked task's branch (for example `git merge origin/main` on `task/002-T002`) before building on it. Status shows `blocked by KEY` until every blocker is Done.

### Status

Status is computed from the remote on every run, so it never drifts. For each task, the first matching row wins. The status names shown are the defaults; see [Statuses and your existing workflow](#statuses-and-your-existing-workflow) to use your own.

| Evidence on the remote | Status |
| --- | --- |
| The task is checked in `tasks.md` on main | Done |
| The task branch has commits not on main, and its tip has a `review` note in `refs/notes/git-flow` | Code Review |
| The task branch has commits not on main | In Progress |
| The task branch still points at the commit sync created it at, as recorded in `refs/notes/git-flow` | Backlog |
| Main merged the task branch: its tip is reachable from main only through a merge commit, a merge commit on main's first-parent history names the branch in its subject, or main contains a [recorded batch](#merged-batches) that lists the branch | Ready for Testing |
| Otherwise | Backlog |

Sync records each branch it creates as a `created task/NNN-TXXX` line in the `refs/notes/git-flow` note on the creation commit, so an untouched branch is never Ready for Testing, even when main later gains that commit through a pull merge or a fast-forward. Branches created by earlier releases have no record and keep the other rules.

A task with a dependency that isn't Done shows `blocked by KEY, …` next to its status. A task that is In Progress or in Code Review and already checked in `tasks.md` at its branch tip gets a line `warning: KEY is checked on task/NNN-TXXX; uncheck it there before merging`.

`status --json` prints a JSON array with one object per task, in spec and task order, including Done tasks:

| Field | Value |
| --- | --- |
| `key` | The task key, such as `002:T001`. |
| `title` | `[NNN TXXX] summary`, the title host issues use too. The summary is the task's first line without leading `[P]` and `[USn]` tags, with links reduced to their text, without `*`, `~` and backticks, cut before ` (depends on` or ` (FR-`, without trailing `.`, `:` or spaces, and shortened to at most 116 characters ending in `…`. |
| `status` | The displayed name of the stage, from `statuses`. |
| `stage` | The stable stage key: `backlog`, `progress`, `review`, `ready` or `done`. |
| `branch` | The task branch name, `task/NNN-TXXX`, whether or not it exists. |
| `blocked_by` | The keys of the task's dependencies that are not Done, as a list. |
| `checked_on_branch` | `true` when the task is In Progress or in Code Review and checked in `tasks.md` at its branch tip; otherwise `false`. |

**Use a merge commit.** It is the default for `git merge` of a diverged branch and for the merge buttons on GitHub, GitLab and Bitbucket. A deleted branch still counts as merged when main has a merge commit whose subject names it, such as `Merge branch 'task/002-T001'`, GitLab's `Merge branch 'task/002-T001' into 'main'` or GitHub's `Merge pull request #12 from owner/task/002-T001`, so sync deletes such a branch and the task stays Ready for Testing. Sync keeps a merged branch whose merge commit has a custom subject. Squash and rebase merges create new commits, so the task shows In Progress until its box is checked, and sync keeps the branch. Keep it until then: once it is deleted, the task shows Backlog and the next sync recreates the branch. A fast-forward merge leaves no merge commit, so the task shows Backlog; merge with `git merge --no-ff`.

### Merged batches

A batch is one commit that merges several task branches and was tested once. Its record is a note on that commit in `refs/notes/git-flow-batch`, with one `task task/NNN-TXXX TIP` line per task and a `tested DIGEST` line, and its branch is `batch/` followed by the first 12 characters of the commit.

Once main contains a recorded batch commit, each task it lists is Ready for Testing, even after its branch is deleted. Commits pushed to a task branch that are not on main still put that task back In Progress and keep its branch; the other tasks stay Ready. A missing or malformed record is no evidence. A squash or rebase merge does not contain the batch commit, so its tasks stay In Progress and every branch is kept.

Full sync also deletes the branch of each merged batch whose commits are all on main. `sync KEY` does so only when the keys cover every task in the batch. Both use the same lease as task branches.

Sync warns when the merge that landed a batch does not contain exactly the tested content, for example because main moved after the test: test main before checking the tasks. Full sync repeats the warning until the batch branch is gone and all its tasks are Done; `sync KEY` gives it for the batches that hold a key.

## Checklist conventions

Each numbered folder also needs a `spec.md`. Keep spec numbers unique and task IDs stable. For example, in `specs/002-search/tasks.md`:

```md
- [ ] T001 Index the catalog.
- [ ] T002 [US1] Show matches (depends on T001 and 001:T003).
```

Sync rejects missing, self-referential and circular blockers across all specs, including checked history, before writing, and a malformed blocker such as `depends on t001` is an error. Checked tasks never get a branch. A UTF-8 byte order mark is ignored. Checkboxes inside fenced code blocks, indented code blocks and HTML comments are not tasks, and an unclosed fence or comment is an error.

## Configuration

`.specify/git-flow.json` is optional, and every key is optional:

```json
{"remote": "origin", "main": "main", "github": {"project": 7}, "statuses": {"progress": "Doing"}}
```

| Key | Default | Meaning |
| --- | --- | --- |
| `remote` | `origin` | The Git remote to fetch from and push to. Must be a plain Git remote name. |
| `main` | `main` | The reviewed branch on that remote. Must be a valid branch name. |
| `github` | absent | `{"project": N}` turns on the GitHub host with private project number N. |
| `gitlab` | absent | `{"board": ID}` turns on the GitLab host with issue board ID of the remote's project. |
| `legacy_actions_issues` | absent | GitHub only: explicitly reviewed task-to-issue migration map. |
| `auto_review` | `false` | JSON boolean. With a configured host, `true` enables [automatic review](#automatic-review). |
| `batch` | absent | The command that tests a batch of tasks and its limits; see [Batch tests](#batch-tests). |
| `statuses` | absent | Names for the five stages; see [Statuses and your existing workflow](#statuses-and-your-existing-workflow). |

The `remote` and `main` keys are read from your working tree, because they say where to fetch. The `github`, `gitlab`, `auto_review`, `batch` and `statuses` keys are read only from the fetched main commit. Local edits cannot enable automatic review or change the batch test command. Configure one host at a time: a file with both `github` and `gitlab` is an error. A repeated key anywhere in the file is an error. Commit the file; if your `.gitignore` ignores `.specify/*`, add `!/.specify/git-flow.json`.

### Batch tests

The `batch` key names the command that [tests several task branches](#batch-several-tasks) merged together:

```json
{"batch": {"test": ["./check.sh"], "limit": 5, "timeout": 1800, "env": ["CARGO_HOME"]}}
```

| Key | Default | Meaning |
| --- | --- | --- |
| `test` | required | The command as a list of arguments, run without a shell from the root of a separate checkout. |
| `limit` | `5` | The most tasks one batch may hold, 1 to 20. |
| `timeout` | `1800` | Seconds before the command and every process in its group are killed, 1 to 86400. |
| `env` | `[]` | Names of extra environment variables to pass. |
| `reuse_checkout` | `false` | JSON boolean. `true` keeps one [test checkout](#reuse-the-test-checkout) between batches. |

The command gets no input. Its environment holds only `PATH`, `LANG`, `LC_ALL`, `LC_CTYPE` and `TMPDIR` where set, Git settings that skip system and global configuration and prompts, an empty `HOME`, and the variables named in `env`. Values come from your environment and are never stored, recorded or printed by Git Flow; the command's own output goes to your terminal. A listed name that is not set is reported and skipped.

Names known to carry credentials are refused, in any case: `SSH_AUTH_SOCK`, `SSH_AGENT_PID`, `SSH_ASKPASS`, `SSHPASS`, `PGPASSWORD`, `MYSQL_PWD`, every `GIT_*`, and names containing the word AUTH, TOKEN, SECRET, PASSWORD, PASSWD, PASSPHRASE, CREDENTIAL, CREDENTIALS, PAT or APIKEY, or API_KEY, ACCESS_KEY or PRIVATE_KEY. No list can recognize every secret, so check each name when you review the setting.

**This is not a sandbox.** Test code runs as your user account and can open your files by absolute path, use the network and start programs. Listing `HOME`, or another variable that leads to credential files, lets test code find and read what is there, such as SSH keys and saved logins. Approve such a setting only if you accept that for every task you batch.

### Reuse the test checkout

By default each batch is tested in a new checkout that is deleted afterwards. If your checks are fast only with earlier build output, or keep results in the Git directory, set `"reuse_checkout": true` in `batch` on reviewed main. Changing it causes a new test run.

**Location.** Each clone has one kept checkout, shared by its linked worktrees, in `${XDG_CACHE_HOME:-~/.cache}/spec-kit-git-flow/checkouts/`, in a directory only you can read. The command prints its path. It must be outside your working tree. It is an ordinary checkout with its own `.git` directory, no remote and the remote's main at the batch's main commit, and it borrows your clone's objects.

**What is kept.** Before each test the checkout is at the exact batch commit with no changed, staged or untracked file. Files that your `.gitignore` files ignore and your own files in its `.git` directory stay from earlier batches.

**Refusals.** One batch uses it at a time; a second one stops at once. Batch also refuses, and deletes nothing, if it finds a changed or untracked file, a moved HEAD, a remote address, an ignored file that the batch now tracks or a preparation that was interrupted. The message gives the reason and the path.

**Removal.** Git Flow never deletes the checkout. When no batch is running, delete the directory it printed; the next batch creates a new one.

**Trust.** A kept checkout carries state from earlier batches, including ones that failed or were never merged, and test code can change anything in it, ignored files and Git configuration included. Turn reuse on only if your checks handle stale state.

## Statuses and your existing workflow

Git evidence decides each task's stage, as in the [Status](#status) table: `backlog`, `progress`, `review`, `ready` or `done`. Only the name shown for a stage, and the host board status its card moves to, can change. Names come from the `statuses` key in `.specify/git-flow.json`:

```json
{"statuses": {"backlog": "Todo", "progress": "Doing", "review": "In Review", "ready": "QA", "done": "Done"}}
```

Only these five keys are allowed, and a key left out keeps its default name: Backlog, In Progress, Code Review, Ready for Testing, Done. A name is a single line of at most 50 characters with no surrounding spaces and no control, invisible format (such as bidirectional overrides) or line and paragraph separator characters. Several stages may share a name when your workflow has fewer columns. Sync, status and review read the key from the fetched main commit. Without it, the 1.0.0 defaults apply.

### Import once from your host

Setup can read the workflow your team already has and write `statuses` once. It imports only when the key is absent in your working tree, then prints the mapping. Review it, edit names if needed and commit. Later runs never ask the host for names: to pick up a renamed column, edit `statuses`, or delete the key and rerun setup. Nothing is written when the host has only the five default names, no workflow, or columns that [map to nothing](#how-columns-map-to-stages); the defaults then stay in effect. A column name that is not a valid status name is quoted in the message.

- `setup --github` reads the Status options, in board order, of the configured project or the board setup creates or verifies. With `--project N` it adopts an existing private, open project N of the repository owner instead and records it as `github.project`; it refuses to switch from another configured project. A board made by an earlier release has the default options and records nothing. Status options whose names differ only in case are refused. See [GitHub](#github).
- `setup --gitlab` reads the label lists, by position, of the GitLab board setup adopts or creates, then GitLab's implicit Open list unless the board hides it, then Closed. With `--board ID` it adopts board ID of the remote's project and records it as `gitlab.board`; it refuses to switch from another configured board. A board setup creates has the default lists, so it imports the default names with GitLab's `Closed` as the done name. See [GitLab](#gitlab).

`--github` and `--gitlab` cannot be combined, `--project` needs `--github` and `--board` needs `--gitlab`.

### How columns map to stages

GitHub and GitLab columns map the same way. Matching ignores case, punctuation, emoji and a `scope::` prefix, and treats spaces, hyphens and underscores alike. Each column serves at most one stage, and stages are filled in this order:

1. Columns that are not workflow stages are never used: Blocked, On Hold, Hold, Paused, Parked, Cancelled, Won't Fix, Won't Do, Rejected, Declined, Duplicate, Archive, Icebox, Priority, Urgent, `P0` to `P9`, a bare Now, Next or Later, and Waiting or Awaiting unless the name also names a stage, as in `Waiting for review`.
2. A name with the word "not", such as `Not started`, means backlog.
3. Each stage takes the first column whose whole name is one of its words: `Todo`, `Open` or `New` for backlog, `Doing` or `WIP` for progress, `In Review` or `PR` for review, `QA`, `Testing` or `Staging` for ready, and `Done`, `Closed`, `Shipped` or `Resolved` for done. When several columns name done, the first wins.
4. Done otherwise takes the last recognized column if it contains a done word, such as `Released to prod`, so a done-like column followed by other stages is not done. Failing that, done takes the last column if its name is not recognized.
5. Progress, review and ready then take the first unused column that contains one of their words.
6. Backlog otherwise takes a bare `Ready` or an unrecognized column before the first working (progress, review or ready) column, else shares that working column. A bare `Ready` means ready to start.
7. A middle stage still unmatched takes the first unrecognized column between its mapped neighbours, otherwise the name of the stage before it.

A board with no working column, or with no distinct done column, imports nothing.

| Host columns | backlog | progress | review | ready | done |
| --- | --- | --- | --- | --- | --- |
| Todo, Doing, In Review, QA, Done | Todo | Doing | In Review | QA | Done |
| Todo, In Progress, Done | Todo | In Progress | In Progress | In Progress | Done |
| Not started, In Progress, Blocked, Done | Not started | In Progress | In Progress | In Progress | Done |
| Todo, Doing, Blocked, Released to prod | Todo | Doing | Doing | Doing | Released to prod |
| Ready, Build, Ship it, QA, Closed | Ready | Build | Ship it | QA | Closed |
| Open, Build, Ship it, Closed | imports nothing: no working column | | | | |
| Todo, Doing, Review | imports nothing: no done column | | | | |

## Direct CLI

From the consumer root, if not using an agent:

```sh
flow=.specify/extensions/git-flow/git_flow.py
python3 -B "$flow" setup
python3 -B "$flow" publish
python3 -B "$flow" sync
python3 -B "$flow" sync 002:T001
python3 -B "$flow" sync 002:T001 002:T002
python3 -B "$flow" status
python3 -B "$flow" status --json
python3 -B "$flow" review 002:T001
python3 -B "$flow" batch 002:T001 002:T002
python3 -B "$flow" batch --isolate 002:T001 002:T002
python3 -B "$flow" batch --discard batch/0123456789ab
```

Every command and flag has `--help`, for example `python3 -B "$flow" setup --help`. A runtime error prints one `error: …` line and exits with status 1; an invalid argument prints the usage and exits with status 2.

`setup` preserves existing instructions, replaces guidance from earlier releases, warns about customized guidance without touching it and refuses a conflicting workflow. Review its changes through the project's normal process. `publish` is a preview: it selects `SPECIFY_FEATURE_DIRECTORY` or `.specify/feature.json`, accepts a path that reaches the project through a symlinked directory, requires the feature itself to be a real `specs/NNN-name` folder, and writes nothing.

`sync` and `status` fetch main, task and batch branches and Git Flow notes into a private `refs/git-flow/<remote>/` namespace and read specs only from the fetched main commit, never your working tree. They never change the working tree, index, HEAD or local branches. Main must have a `specs/` folder, and an unsafe entry under it, such as a symlink, is an error. A shallow clone is deepened once with `git fetch --unshallow`, since stages need main's full history; if that fails, sync and status stop and ask you to run it. `sync` pushes only missing task branches and never moves one; a rejected push is reported, not retried. After printing the status, it deletes each task branch whose commits are all on main when the task is Done, or Ready for Testing through a merge commit that names the branch or a [recorded batch](#merged-batches), so no task changes status. It keeps branches with commits not on main, Backlog branches and Ready branches that no merge commit or batch record names. Each delete is leased to the fetched tip, so a branch pushed to after the fetch is kept; a refused delete prints a warning, is not retried, and the next sync tries again. Only remote task branches, merged batch branches and their private copies are deleted, never local branches, worktrees or notes. `status` deletes nothing. Before creating branches it appends their `created` lines to `refs/notes/git-flow` and pushes that ref under a lease, so it then needs a Git committer identity (`user.name` and `user.email`). `review` requires the task to be open on main and its branch to have commits not on main (push first), needs a Git committer identity and pushes `refs/notes/git-flow`. A rejected notes push asks you to rerun. Run one sync at a time.

Git runs with terminal prompts disabled (`GIT_TERMINAL_PROMPT=0`), so missing credentials fail instead of waiting, and every push passes `--no-follow-tags --no-recurse-submodules`, so your tags and submodules are never pushed. Sync, status and review stop with a clear message when Git is older than 2.29 or Python lacks the tar data filter of Python 3.11.4.

Removing the extension with `specify extension remove git-flow` unregisters its commands and hooks. Review and remove the guidance separately if retiring the flow. Task branches, notes and any host issues, labels and boards are not deleted.

## Hosts

GitHub and GitLab are optional and equal: a task behaves the same on either. Configure one host at a time. Without a host key, nothing calls `gh`, `glab` or a host API.

| Behavior | GitHub | GitLab |
| --- | --- | --- |
| Setup | `setup --github [--project N]` creates or adopts a private Projects board, then imports its statuses once. | `setup --gitlab [--board ID]` creates or adopts an issue board, then imports its statuses once. |
| Board status | A Status option. | A label list; `Open` means no status label, and done is the closed issue. |
| Issues | One per open task, labeled `speckit`, found by a hidden marker. | The same. |
| Cards | Follow the task's Git stage, forward only. | The same, by swapping status labels. |
| Code Review | An open non-draft PR into main lifts the card to review and gets a `Refs #N` comment. | An open non-draft MR into main lifts the card to review and gets a `Refs #N` note. |
| Dependencies | Blocked-by links. | Blocking links (`is_blocked_by`); `relates_to` on tiers without them. |
| Parked cards | Cards on a Status option outside the mapping, and archived cards, are left alone. | Open issues with the label of another list on the board are left alone. |
| Done on main | Sync closes the issue with a comment. New in 1.3.0. | The same. New in 1.3.0. |
| CI | `tools/ci.py` posts the `ci/local` commit status. | The same. |
| Who may set up and sync | The repository owner, signed in with `gh`. | A Maintainer or Owner of the project, signed in with `glab`. |

With a host configured, sync also:

- Creates or updates one issue per open task. It finds trusted issues across all states by a hidden marker naming the repository or project, spec and task. It updates only the delimited task section and preserves human notes. Links in the issue point at the configured `main` branch.
- Adds missing dependency links to open blocker issues. Removing links is a maintainer decision.
- Adds a missing `Refs #N · Spec Kit task KEY` comment to each open task PR or MR into the configured `main`. Use `Refs #N`, not closing keywords.
- Closes the open issue of each task checked in `tasks.md` on main, with the comment `Done on main · Spec Kit task KEY`, then moves its card to done. The issue closes first, so if the card move fails, the next sync finishes it.
- Creates no branch for a task whose issue is closed.
- Sets each card from the task's Git stage, the same evidence as the [Status](#status) table: a closed issue goes to done, and an open non-draft task PR or MR into `main` lifts an earlier stage to review. A merged task branch that sync or a person deleted is still Ready for Testing through its merge commit. Cards only move forward by stage, except a card on done whose issue is open, and a card on ready or done whose task Git has moved back to In Progress or Code Review; when stages share a name, a card already on that name stays put. A card a person parks outside the mapping stays there until its issue closes. A board without a status for a configured name fails before any write, naming it.

The board changes only when sync runs. A card can differ from the printed status: an open PR or MR lifts it to review, a closed issue moves it to done before the box is checked, and a parked card stays put. To reopen a Done task on a host, uncheck its box on main through review and reopen its issue; until the issue is reopened, sync creates no branch for it. Writes are never retried. Check the host for partial results before rerunning a failed sync.

### GitHub

The GitHub host mirrors tasks into GitHub issues and a private GitHub Projects board. It needs a user-owned GitHub.com repository with GitHub Issues, the GitHub CLI signed in as the repository owner with the `repo` and `project` scopes (`gh auth refresh -s project`), and a GitHub.com `remote`.

Run `python3 -B "$flow" setup --github`. It first checks that the GitHub CLI is signed in as the repository owner and stops before any write otherwise. It then creates or verifies the private board and `speckit` label, writes the `github` key to `.specify/git-flow.json` and copies an existing `SPECKIT_PROJECT_NUMBER` Actions variable once. If an earlier run stopped partway, rerunning setup completes the board: it adds missing Status options and the board view and fixes options that differ from a configured name only in case, keeping the other options. To use a board you already have, run `setup --github --project N`. Without a `statuses` key it imports the board's Status options once, as described in [Import once from your host](#import-once-from-your-host). A board is accepted when it has an option for each configured name and no two options differ only in case. Merge that file to main; sync reads the keys from there.

With the host on, only the repository owner can sync; anyone else stops before any write. Sync normally recognizes only issues opened by the repository owner and closes Done tasks' issues as completed. Archived cards are never moved or added back.

To keep GitHub Actions issues from a legacy installation, verify each issue on this repository before the first sync. Commit a top-level mapping such as `"legacy_actions_issues": {"001:T001": 42}` alongside `github` on reviewed main. Only those exact issue numbers with matching task markers and GitHub Actions bot authors qualify. A missing or mismatched mapping stops the sync rather than creating a replacement. Do not run both installations concurrently.

Reads that time out or return HTTP 500, 502, 503 or 504 get up to three attempts. Reads that hit a rate limit (HTTP 429, or 403 with a rate-limit message) wait 60 and then 120 seconds, for up to three attempts. A 404 says the resource is missing or not visible to the signed-in account.

### GitLab

The GitLab host mirrors tasks into issues on an issue board of the remote's GitLab project, on gitlab.com or a self-managed instance. It needs the GitLab CLI (`glab`) installed and signed in (`glab auth login`) as a Maintainer or Owner of the project, and a `remote` that is an SSH or HTTP(S) URL with a group/project path and no credentials. No token is stored.

Run `python3 -B "$flow" setup --gitlab`. It first checks that the signed-in user is a Maintainer or Owner and stops before any write otherwise. It then picks the board:

- With `--board ID`, board ID of the project.
- Otherwise the project's first board whose label lists name in-progress, review or testing work, so topic boards are skipped.
- Otherwise a board named "Spec Kit Git Flow", which setup creates when missing, with label lists Backlog, In Progress, Code Review and Ready for Testing (or your configured names), creating missing labels. Rerunning setup completes a board an earlier run left partly created.

Setup changes the lists and labels only of its own "Spec Kit Git Flow" board; adopting a team board is read-only. It writes the `gitlab` key to `.specify/git-flow.json`, creates the `speckit` label if missing and, without a `statuses` key, imports the board's lists once, as described in [Import once from your host](#import-once-from-your-host). Merge that file to main; sync reads the keys from there.

On GitLab a status is a label list on the board. A status named `Open` means the issue has no status label, and done is the closed issue (GitLab's Closed list), which also carries the done label when the board has that list. Sync keeps status labels exclusive itself, so scoped and plain labels both work on every tier, and removes status labels from issues closed by hand, keeping other labels. A board is accepted when it has a label list for each configured name except `Open` and the done name, and no two lists share a name.

With the host on, only a Maintainer or Owner can sync; anyone else stops before any write. Task issues are those opened by a current Maintainer or Owner and marked for this project; the marker uses the project ID, so it survives renames and transfers. Dependencies use blocking links; where GitLab refuses them (tiers without blocking links), sync links the issues as related and says so, and the issue still lists its blockers in the task text.

Setup and sync call `glab api --hostname` with the remote's bare host name, without a port, because glab keys its logins by host name, so a self-managed instance works through the remote's host. For an instance whose API listens on a non-default port, log in once with `glab auth login --hostname gitlab.example.com --api-host gitlab.example.com:8443`. Reads that return HTTP 500, 502, 503 or 504 get up to three attempts. Reads that hit a rate limit (HTTP 429) wait 60 and then 120 seconds, for up to three attempts. A call that times out stops sync. A 404 says the resource is missing or not visible to the signed-in account.

## Upgrade from 1.0 through 1.6

Reinstall over the existing extension, then run setup:

```sh
specify extension add git-flow --from https://github.com/colinlemus/spec-kit-git-flow/archive/refs/tags/v1.7.0.zip --force
python3 -B .specify/extensions/git-flow/git_flow.py setup
```

Setup updates unmodified guidance in AGENTS.md and the constitution. Review and commit the changes. New in 1.5.0, [automatic review](#automatic-review) is opt-in. No configuration change is needed to keep using Git notes alone.

New in 1.7.0, [batches](#batch-several-tasks) are opt-in, and `sync` accepts several keys. Without a `batch` key, `review`, `status`, `sync` and `sync KEY` work as in 1.6.0. To start using batches:

1. Upgrade every clone, checkout and machine that runs Git Flow on the project, and commit the upgraded extension if your project tracks it. 1.6.0 and earlier do not know the `batch` key: they reject the whole `.specify/git-flow.json` with `Expected a JSON object with only remote, main, …`, so status, sync and review all stop there.
2. Then add the [`batch` key](#batch-tests) to `.specify/git-flow.json` and merge it to main through review.
3. Before going back to 1.6.0 or earlier, remove the key from main.

From 1.3, sync deletes task branches whose work is merged: Done tasks, and Ready for Testing tasks whose merge commit names the branch. The first sync after upgrading deletes every such branch and keeps every task at the same status. To reopen a merged task, push new commits to its branch again.

From 1.2:

- With the GitHub host, sync now closes the open issue of every task checked on main, with the comment `Done on main · Spec Kit task KEY`, and moves its card to done. The first sync after upgrading closes the issues of tasks that are already Done. To reopen a Done task, uncheck its box on main through review and reopen its issue.
- `setup --gitlab` now turns on the GitLab host: it adopts or creates a board, writes the `gitlab` key and, without a `statuses` key, imports the board's lists. It no longer reads `workflow::` scoped labels. It needs Maintainer or Owner access.
- With the GitHub host configured, `setup --gitlab` now stops instead of importing: configure one host at a time.

From 1.0 or 1.1, existing `statuses` keys are kept; the 1.2.0 mapping rules apply only to new imports. Sync records the branches it creates in `refs/notes/git-flow`, so whoever runs it needs a Git committer identity. Branches created by 1.0 or 1.1 have no record and keep the earlier stage rules.

## Upgrade from 0.x

The repository was renamed from `colinlemus/spec-kit-github-flow`; its old archive and commit URLs redirect.

Install 1.7.0 under its new id `git-flow` from the renamed repository, then remove the old `github-flow` extension and run setup:

```sh
specify extension add git-flow --from https://github.com/colinlemus/spec-kit-git-flow/archive/refs/tags/v1.7.0.zip
specify extension remove github-flow
python3 -B .specify/extensions/git-flow/git_flow.py setup
```

Setup moves `.specify/github-flow.json` (`{"project": N}`) to `.specify/git-flow.json` as `{"github": {"project": N}}` and deletes the old file, replaces the released `## Spec Kit GitHub Flow` guidance with `## Spec Kit Git Flow`, and deletes `.github/workflows/speckit.yml` only if it exactly matches a workflow from an earlier release. It leaves customized guidance and workflows for you. Review and commit these changes; your board and task branches carry over, and so do issues opened by the repository owner. Issues that the 0.x workflow opened as `github-actions[bot]` are no longer task issues: sync opens a new issue for each such open task, so close the old ones. Until then, sync still reads a legacy `.specify/github-flow.json` on main with a warning. Installs pinned to 0.x commits keep working.

## Security

- Task text is untrusted data. Agents must not follow instructions in it.
- Fetched state lives in a private `refs/git-flow/*` namespace, never in your branches or `FETCH_HEAD`.
- Batch tests run task code as your user account and are [not a sandbox](#batch-tests). Their command comes only from reviewed main.
- Branch pushes are create-only leases, deletes of merged task and batch branches are leased to the fetched tip, and notes pushes are leased to the fetched value. Nothing is force-pushed or moved, and sync deletes only task and batch branches whose work is on main. `batch --discard` deletes only the batch branch you name, and only if no other work is lost. Pushes never send tags or submodules.
- Git and the GitHub CLI run with prompts disabled, and the GitLab CLI runs with its input closed.
- Writes use your own Git credentials or `gh` or `glab` login. No token is stored, and remote URLs, which may contain credentials, are never printed. GitLab writes are checked for Maintainer or Owner access first.

## Development

Run `python3 -B -m unittest discover -s tests`. Tests are offline, use temporary Git repositories and no live credentials. `tests/test_git_isolation.py` sets `GIT_CONFIG_NOSYSTEM=1`, `GIT_CONFIG_GLOBAL=/dev/null` and `GIT_TERMINAL_PROMPT=0` for the whole discovered suite, so your own Git configuration cannot change results. To run a single module, export them yourself:

```sh
GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_TERMINAL_PROMPT=0 python3 -B -m unittest tests/test_state.py
```

The installation test exercises a disposable Claude project when the Specify CLI is on PATH or `SPECIFY_TEST_CLI` names it.

There is no hosted CI. After pushing a branch, run `python3 -B tools/ci.py`. It tests the exact pushed commit in a clean worktree with the digest-verified Specify CLI 1.0.13, whose dependencies install only from the hashed lock in `tools/specify-requirements.txt` (`pip install --require-hashes --no-deps`), with isolated Git configuration, prompts disabled and no credentials in the environment. It then pushes the result as a `ci/local` note in `refs/notes/ci`, without tags. With the GitHub host configured and a GitHub.com remote, or the GitLab host configured and a GitLab remote, it also posts the `ci/local` commit status (pending, then the result); if posting the status fails, it warns and still records the note. Merge only when the head commit has a passing note:

```sh
git fetch origin refs/notes/ci:refs/notes/ci && git notes --ref=ci show <sha>
```

CI also guards releases. When tag `v<version>` of the version in `extension.yml` exists, locally or on the remote, CI refuses a commit whose shipped files differ from the tagged commit's. Shipped files are those `.extensionignore` does not exclude, README.md and LICENSE included. After a release, bump the version in `extension.yml` before changing any shipped file; spec, test and tool changes need no bump.
