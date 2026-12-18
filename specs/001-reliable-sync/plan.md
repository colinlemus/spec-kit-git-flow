# Implementation plan: Reliable task publication and recovery

[Specification](spec.md) · 001-reliable-sync · 2026-12-18

Keep the Python 3.11+ standard-library package, gh CLI and composite Action.
No new credential, service, datastore or importer. The reviewed main workflow
remains the only writer of task issues and branches.

## Sequence

1. Centralize issue provenance and repository matching in flow.py. Check
   author before parsing a marker or considering a task-like title. Resolve
   close/reopen against the same unique identity used by sync and PRs.
2. Use a standard-library topological check in validate(), shared by publish
   and sync. Report qualified keys in a loop before loading repository data.
3. Bound retries in client.py at the existing read/write boundary. Discard
   partial stdout and repeat only safe reads. Preserve redaction and pacing.
4. Separate PR references from status writes in react(). In __main__, warn
   on absent tokens; reject bad configured inputs. Do not fetch PR contents.
5. After reviewing the combined action commit, pin it in github_flow.py and
   the self-hosted workflow. Migrate only exact past templates. Keep the
   installation allowlist and trigger conditions unchanged.

## Constitution check

Before design: scoped to five independently testable failures, no new
permissions. After design: regression tests precede each fix; one task branch
and PR per change. Use synthetic data for offline tests. Confirm workflow
pins, read/write separation, attribution and branch state at review. Verify
on main before marking Done. See [verification](quickstart.md).
