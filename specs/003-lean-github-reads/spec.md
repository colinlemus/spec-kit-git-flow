# Lean GitHub reads

**Verified on main**: #28 and #29. Both task issues reached Done.

As a maintainer, I want to avoid parsing irrelevant GitHub data when checking
tasks and configuring a board, without weakening identity or privacy checks.

## US1 — Compact issue history

- Read all pages and all issue states in creation order. Preserve owner and
  Actions imports, including unlabeled issues. Ignore PRs. Continue detecting
  duplicates and damaged trusted markers across the entire history, including
  unrelated task keys. An invalid final page must prevent writes.
- Keep all fields used by synchronization and lifecycle events: REST and node
  IDs, number, state, title, body, labels and original author login. Preserve
  Unicode, line breaks and numeric IDs. Never interpolate issue text into a query.
- Only change task issue discovery; leave general pagination, retries and
  errors intact. Discard output from failed attempts. Never repeat a write.
- Compare against the original response on the same dataset. On the 24-row
  mixed issue and PR sample the CLI emitted 100,149 bytes. Target at least
  70% less CLI output for a similar mix, with identical trusted issue data.
  This measures local processing, not GitHub network traffic.

## US2 — Validate an existing board with bounded reads

- When setup finds the project number, check accessibility, privacy, open state
  and required statuses on the first page. A 10,000-card board should require
  one project read instead of 100. Never update configuration or labels on an
  invalid project. Do not change how a missing project is provisioned.
- Keep bulk reconciliation complete. After US1 is verified on main, adopt its
  exact Action revision in setup and in this repository. Keep earlier supported
  upgrades working and refuse changed workflows.

## Clarifications and implementation plan

Use a dedicated issue reader with a fixed GitHub CLI projection per page;
check output before writing, including when pagination fails and retries.
Keep the trust decisions in Python. Do not optimize via search indexing,
label filters, or arbitrary limits. For setup, reuse the existing first-page
validation mode rather than introducing another project query.

Prove both changes with failing offline tests first. Compare the compact and
original data through read-only GitHub calls. Verify each task on main before
closing, then check a repeat sync with no open tasks or new branches.
