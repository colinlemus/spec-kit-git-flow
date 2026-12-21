# Close issues before their cards move (1.3.1)

Live testing of 1.3.0 on gitlab.com found two gaps in how finished tasks end.

## US1 — The Done note is never lost

- When a task is checked on main and its issue is open, sync first closes the
  issue with the note `Done on main · Spec Kit task KEY`, then moves its card to
  the done status. Today it moves the card first; on GitLab that move already
  closes the issue, so a failed note is never retried.
- If the card move fails after the close, the next sync moves it, because cards
  of closed issues always end on the done status. Same on GitHub.

## US2 — Issues closed by hand drop their GitLab status label

- A GitLab issue a person closes keeps its status label (for example Backlog)
  today, unlike issues sync closes. Sync now treats a closed issue that still
  carries a status label as not yet settled and removes those labels, keeping
  parked and team labels, so both end the same way.
