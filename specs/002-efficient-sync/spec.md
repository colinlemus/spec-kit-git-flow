# Efficient catalog and board synchronization

**Verified on main**: #21, #20, #22 and #23. All four task issues reached Done.

As a maintainer with years of tasks, I want to publish and update work without
paying for a full branch or project scan every time. A faster run must have the
same task identities, blocker order, status decisions and safe retry behavior.

## Acceptance scenarios

### US1 — Avoid unnecessary branch reads
A validated catalog with only checked tasks or already closed trusted issues
must not read branches or render issue bodies. Keep the full issue identity
check. With active work, list branches once and reuse the main commit when
creating missing branches. Fetch main separately at most once if needed, before
any mutation. Never reset an existing branch or skip dependency reconciliation.

### US2 — Find one card without loading every card
For a lifecycle event on a 10,000-card board, finding a card in the first
page costs one project read. A later card belonging to at most 100 projects
requires at most two reads. Check the exact private project, not just a matching
status name. Follow membership pagination; fail on an unreadable issue, unsafe
project or broken cursor rather than adding a duplicate. Preserve current
status on a no-op. Bulk catalog sync must still see existing progress on all pages.

### US3 — Bound preview overhead
Keep whitespace normalization, title limits, long-word fallbacks and the first
occurrence of each qualified blocker. Ordinary short titles must not invoke
word wrapping. For 100 repetitions of the same 999-key range, peak allocations
in the parser must fall by at least 75% from the measured 5,604 KiB baseline.
Invalid ranges must still fail. Compare 1,500 short-title rows with the original
18.23 ms median locally; elapsed time is diagnostic, not a CI gate.

### US4 — Activate the reviewed implementation
After US1–3 merge and pass verification, the installer and the repository's
workflow must use the same full reviewed Action revision. Upgrade an unchanged
v0.3.0 workflow without disrupting earlier migrations or altering custom files.

## Clarifications and plan

- Read counts exclude mutations and unrelated repository lookups. Keep the
  trusted marker scan, token isolation and missing-token behavior unchanged.
- Check branch data before writing; use the first board page plus issue-specific
  project memberships for events, not a write as a lookup. Keep full board sync.
- Deduplicate during expansion and bypass wrapping only if the normalized title
  already fits. Measure with synthetic data; do not publish benchmark fixtures.
- Work independently on the first three stories with regression tests first.
  Review each task PR, run the offline suite on main, then close the issue.
  Verify the pinned workflow with a second sync and compare branch heads.
