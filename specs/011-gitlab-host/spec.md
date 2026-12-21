# GitLab as a full host, 1:1 with GitHub (1.3.0)

As the owner I want the same fully automated flow on GitLab as on GitHub. Setup
pulls down the board's statuses once and configures the host. Every sync then
mirrors each open task to an issue on the project's issue board, moves it as
Git moves, links dependencies, references merge requests, closes finished
tasks, and CI posts its result to the commit. Whatever GitHub can do, GitLab
does too. Git stays the core and both hosts stay optional.

## US1 — One host-neutral core, two adapters

- The issue body (managed block, task text, source links, branch, blockers),
  the marker, the sync order (validate, load the board, create or update
  issues, place cards, link blockers, reconcile) and every card decision
  (Git's stage, an open non-draft PR or MR lifts to review, forward-only by
  stage rank, parked or archived cards stay, closed issues are Done) live in
  `spec_kit_git_flow/tracker.py`. GitHub and GitLab implement one adapter
  contract; neither copies the logic.
- New for both hosts: when a task is Done on main (checked), sync closes its
  open issue with the comment `Done on main · Spec Kit task KEY`, and its card
  ends on the done status.
- GitHub behavior is otherwise unchanged; its existing tests keep passing.

### Adapter contract

`tracker.sync(host, board, tasks, statuses, stages, main)` drives a host
object with these methods (issues are dicts with at least `number`, `state`
("open" or "closed"), `body`, `labels` and a board key `node`):

- `issues() -> {key: issue}`: task issues of this project only (trusted
  authors, this project's marker), raising on duplicates.
- `marker(key) -> str`, `link(path) -> str` (a source link on main).
- `create(title, body, labels) -> issue`, `edit(issue, body=None, labels=None)`,
  `close(issue, comment)`.
- `blockers(issue) -> set`, `block(issue, blocker)`: dependency links.
- `reviews(branch) -> [{"number", "state": open|merged|closed, "draft"}]` for
  PRs or MRs from the task branch into `main`; `refer(review, issue, key)`
  adds `Refs #N · Spec Kit task KEY` once.
- Board: `load()`, `status(issue) -> name | "" | None`, `held(issue)`,
  `ensure(issue, default)`, `move(issue, name)`.

## US2 — A GitLab client as careful as the GitHub one

- `spec_kit_git_flow/gitlab/` replaces `gitlab.py` (same public `project()` and
  `columns()`). Its client calls `glab api --hostname HOST` with the
  operator's own login: no shell, no tokens, stdin closed, timeouts, JSON
  checked, pagination, `HTTP 404` as not found, read rate limits (429)
  retried with bounded backoff, writes never retried, stderr and URLs never
  printed. Endpoints are project-relative (`projects/:id/...`) and validated.
- Writes need the signed-in user to be a Maintainer or Owner of the project
  (access level 40 or more), checked before any write.
- Config gains `"gitlab": {"board": ID}`, read from main like `github`. A
  config naming both hosts is refused.

## US3 — Setup creates or adopts the GitLab board and pulls its statuses

- `setup --gitlab [--board ID]` checks access, then adopts board ID, or the
  project's first board whose label lists name a working stage, or creates a
  board "Spec Kit Git Flow" with label lists Backlog, In Progress, Code Review,
  Ready for Testing (labels created if missing). It records
  `gitlab.board`, refuses to switch from another configured board, and
  imports the statuses once from that board exactly as today.
- On GitLab a status is a label list. A status named `Open` means no status
  label; Done is the closed issue (GitLab's Closed list) and also carries its
  label when one exists. The tool keeps status labels exclusive itself, so
  scoped labels work on every tier. Verification needs a list for every
  mapped name except `Open` and the done name.
- A partly created board is completed by rerunning setup; duplicate list
  names are refused.

## US4 — Sync mirrors tasks to GitLab issues and moves them

- Issues carry the label `speckit` and the marker
  `<!-- gitlab-<project id>-spec-task:KEY -->`, stable across renames and
  transfers. Only issues opened by a current Maintainer or Owner are task
  issues.
- Cards move by swapping status labels (forward-only by stage, parked labels
  from other board lists stay, closed issues are Done). Merge requests from
  the task branch into main lift to Code Review and get a `Refs #N` note.
- Dependencies use `is_blocked_by` links; on tiers without them (the API
  refuses the link type) they fall back to `relates_to` and the managed block
  lists the blockers.
- Tasks whose issue is closed get no branch, as on GitHub.

## US5 — CI reports to GitLab

- With the GitLab host configured, `tools/ci.py` posts the `ci/local` commit
  status (`pending`, then `success` or `failed`) to the commit, warning and
  still writing the note when posting fails.

## US6 — Documented as two equal hosts, released as 1.3.0

- README and command docs describe GitHub and GitLab side by side with a
  parity table; the guidance mentions MRs as well as PRs; 1.3.0 is verified
  live on a private gitlab.com project and on this repository's GitHub board.
