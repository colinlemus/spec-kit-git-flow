# Fix the 1.1 review findings (1.2.0)

Three independent reviews of 1.1.0 (Git core and CI, GitHub and GitLab hosts,
docs with a fresh-user walkthrough) found defects that give wrong statuses,
push things the user did not ask for, stop GitHub sync, or mislead users. This
release fixes all of them. Behavior that changes visibly (status mapping,
unmapped board columns, the Done rule) makes it 1.2.0.

## US1 — Git core never misreads or overreaches

- Shallow repositories: fetch detects a shallow clone and deepens the fetched
  refs it needs, or refuses with a clear message, instead of reporting wrong
  stages or recreating merged branches.
- Every `git push` passes `--no-follow-tags --no-recurse-submodules`, so user
  tags and submodules are never pushed.
- Git runs with `GIT_TERMINAL_PROMPT=0`; unsupported Git (< 2.29) and Python
  without the tar data filter fail with a clear message.
- An unsafe entry under `specs/` on main (for example a symlink) is a clear
  error, not a traceback; a main without `specs/` says so.

## US2 — Stages match what really happened

- A task branch that still points at the commit sync created it at is never
  Ready for Testing, even when main's first-parent history skips that commit
  (a pull merge, a fast-forward of a branch that merged main). Sync records
  each branch's creation commit in `refs/notes/git-flow`; branches without a
  record keep today's rules.
- A task checked on its own task branch before merge is reported with a
  warning that says to uncheck it, so `/speckit-implement`'s `[X]` cannot skip
  Ready for Testing unnoticed.
- Done is final: guidance and messages say a Done task is reopened by
  unchecking its box on main through review; new commits reopen only a
  merged (Ready for Testing) task.

## US3 — Task files parse as written

- A UTF-8 BOM is ignored. Checkboxes inside indented code blocks, HTML
  comments and fenced blocks are not tasks; an unclosed fence is an error.
- Automatic IDs never collide with explicit ones or shift when rows move;
  a malformed dependency (`depends on t001`) is an error, not ignored.

## US4 — Config is unambiguous

- Duplicate JSON keys and invisible format characters (Unicode Cf, such as
  bidi overrides) in names are rejected.

## US5 — Imported statuses make sense

- Columns that are not workflow stages (Blocked, On Hold, Waiting, Cancelled,
  Won't Fix, Archive, Duplicate, Icebox, priorities) are never used by the
  fallback rules. Negated phrases such as "Not started" mean backlog.
- Done by containment is accepted only when no mapped column follows it;
  backlog falls back only to columns before the first working column.
- A board with no working column, or no distinct done column, imports
  nothing, for GitHub as for GitLab. Spec 009 is aligned with the rules.

## US6 — The GitHub host follows Git and the board

- Sync never fails because a merged task branch was deleted; Git's stage is
  the evidence. The configured `main` is used for links, PRs and comparisons.
- Only issues opened by the owner are task issues (no `github-actions[bot]`).
- Rate limits are retried with backoff for reads; 404 and rate-limit errors
  say what happened. An existing label differing only in case is not
  re-patched on every sync.
- Cards a person moved to a column outside the mapping stay there (closed
  issues still go to Done). Archived cards are not re-added. Duplicate option
  names are refused. A partly created board can be completed by rerunning
  setup.

## US7 — Setup and the CLI explain themselves

- Setup checks the signed-in owner before any GitHub write; `--gitlab` does
  not contact GitLab when statuses are already set, checks the mapping
  against a configured GitHub board, and passes glab a host it knows.
- An invalid imported name is named in the message.
- Every subcommand and flag has `--help` text; runtime errors print one line
  without the usage banner; `review` before pushing says to push first;
  `publish` accepts a symlinked feature path.

## US8 — Trustworthy CI and release

- `tools/ci.py` installs the Specify CLI and its dependencies from a hashed
  lock with `--require-hashes`, isolates Git config and prompts, never pushes
  tags, cleans up a half-created worktree, still writes the note when posting
  the GitHub status fails, and refuses when the tag `v<version>` of the
  manifest version, locally or on the remote, holds shipped files (per
  `.extensionignore`) that differ from the tested commit's; spec, test and
  tool changes after a release still pass. Tests isolate Git config too.
- The project ships a LICENSE; docs cover upgrading from 1.0, shallow clones,
  minimum Git and Python, dependent branches, Done, and the JSON fields.
- 1.2.0 is released from main after every task is verified.
