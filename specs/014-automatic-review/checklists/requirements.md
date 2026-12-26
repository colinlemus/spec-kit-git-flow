# Requirements analysis: Automatic task review

- [x] T001 covers US1 and US2 together: both use the same single-task review
  command, not a second publisher or a sync loop.
- [x] The two permissions are distinct: reviewed configuration enables the
  feature; the operator authorizes publication of the selected task.
- [x] Acceptance distinguishes safe retries after a notes failure from an
  uncertain host write and preserves draft and closed reviews.
- [x] Git-only and unconfigured projects require no migration.
