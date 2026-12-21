# Adopt the host's existing workflow statuses (1.1.0)

As the owner I want Spec Kit Git Flow to use the workflow my team already has.
If the repository's GitHub Projects board or GitLab issue board has its own
columns, such as `Todo → Doing → In Review → QA → Done`, tasks should show those
names, not ours. Setup reads the workflow once and records it in the reviewed
config. Every later run uses the recorded names without contacting the host
again. A repository with no board keeps today's five statuses as the default.

## US1 — Named statuses on top of fixed Git stages

- Git evidence still decides the **stage** of each task, exactly as in 1.0.0:
  `backlog`, `progress`, `review`, `ready`, `done`. Only the displayed and
  mirrored **name** of each stage becomes configurable.
- `.specify/git-flow.json` may have
  `"statuses": {"backlog": "Todo", "progress": "Doing", "review": "In Review", "ready": "QA", "done": "Done"}`.
  - Only these five keys are allowed. A key that is left out keeps its default
    name: Backlog, In Progress, Code Review, Ready for Testing, Done.
  - Values are non-empty single-line strings of at most 50 characters with no
    control characters.
  - Several stages may share one name when the host has fewer columns, e.g.
    `review` and `progress` both `Doing`.
  - Sync and status read this key from fetched main, like the `github` key.
- `status`, `sync` and the summary line print the configured names.
  `status --json` adds a stable `stage` field next to `status`.
- With the GitHub host, cards move to the option named for the task's stage.
  - "Only move forward" compares stages, not names.
  - When two stages share a name, a card already on that name stays put.
  - A missing option fails before any write with a message naming it.

## US2 — Map a host's columns to the stages

A pure function `map_statuses(columns)` turns an ordered list of a host's
column names into a stage mapping. It is used by both importers and is the
same everywhere.

- **Match by meaning first:** compare case-insensitively with punctuation,
  emoji, spacing and a `scope::` prefix ignored, against a synonym list for
  each stage. Each column serves one stage.
  - backlog: backlog, todo, to do, open, new, planned, triage, inbox, up
    next, ready for development
  - progress: in progress, doing, wip, started, active, working,
    development, in dev, building, implementation, coding
  - review: review, in review, code review, reviewing, pr, pull request
  - ready: ready for testing, testing, qa, ready for qa, uat, verify,
    verification, staging
  - done: done, closed, complete, completed, shipped, released, deployed,
    live, production, prod, finished, resolved
- **Non-workflow columns are never stages:** blocked, on hold, paused,
  parked, cancelled, won't fix, won't do, rejected, declined, duplicate,
  archive(d), icebox, priority, urgent, P0–P9, and a bare Now, Next or Later
  are left out before any rule runs. Waiting or awaiting is left out unless
  the name also names a stage ("Waiting for review" is review).
- **Negated names mean backlog:** a name with "not" ("Not started", "Not
  done") is backlog, never progress or done.
- **Whole names before containment:** each stage first takes the first
  column whose whole name is a synonym, done first. Done by containment
  ("Dev complete") counts only when it is the last workflow column; otherwise
  done takes the last column if its name is unknown. Other stages then take
  the first unused column containing a synonym ("Code review ✅").
- **Then by order:** an unmatched backlog takes a bare "Ready", else an
  unknown column, before the first working column, else shares that working
  column. An unmatched progress, review or ready takes the first unknown
  column between its mapped neighbours, else the name of the stage before it.
- **Import nothing** (return `None`, keep the defaults) when there are fewer
  than two distinct names, no progress, review or testing column, or no
  distinct done column.
- The returned mapping is printed for the owner to review before committing.

## US3 — One-time import from GitHub Projects

- `setup --github` imports the Status field options of the configured or
  adopted project. It does this only when `.specify/git-flow.json` has no
  `statuses` key, and writes the mapping once. Later setup and sync runs never
  re-import. To import again, delete the key and rerun setup.
- `setup --github --project N` adopts an existing private project owned by the
  repository owner instead of creating one. It records `github.project`. The
  board stays private as today.
- A project whose options already are the five defaults, such as boards made
  by earlier releases, records nothing and keeps the defaults.
- A newly created board uses the defaults, as today.
- Board verification accepts any project that has an option for each mapped
  name, not only the five defaults.

## US4 — One-time import from GitLab

- `setup --gitlab` reads the project's issue board workflow once through the
  operator's own `glab` login, read-only, with no token stored.
  - The GitLab project comes from the configured remote's host and path. Both
    SSH and HTTPS forms work, including self-hosted instances via
    `glab api --hostname`.
  - It uses the first issue board only when one of its label lists names a
    working stage (progress, review or ready). It reads those lists in
    position order, then the implicit `Open` column unless the board hides
    it, then `Closed`.
  - Otherwise it uses the project's scoped `workflow::` labels, prioritized
    labels first.
- It writes `statuses` through `map_statuses` only when the key is absent.
  When glab is missing or not logged in, or the project or board is missing, it
  explains and keeps the defaults without failing.
- GitLab stays a status source only. Mirroring tasks to GitLab issues is out of
  scope.

## Clarifications and implementation plan

- **Why one time:** the reviewed config, not the host, stays the source of
  truth, so sync remains Git-only and works offline. Renaming a column on the
  host later means editing `statuses`, deleting it and re-importing, or leaving
  the old name.
- **Defaults stay implicit:** when nothing is imported, nothing is written.
  The defaults stay visible in the docs, and a later import can still happen.
- **Order:** T001 (stage model) and T002 (mapping) run in parallel on separate
  files. T003 (GitHub) and T004 (GitLab) then run in parallel. T005 documents
  and releases 1.1.0.
- **Tests:** offline only. Mock gh and glab at the subprocess or client
  boundary. Assert that nothing is written when a key exists, when the host has
  no workflow, or when glab is unavailable. Cover shared names on the board,
  missing options, the JSON stage field and unchanged 1.0.0 output when no
  `statuses` key exists.
