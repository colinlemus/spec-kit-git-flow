# Tasks: Reliable task publication and recovery

Work in order. On each branch reproduce the failure in the indicated tests
first, implement the fix, then rerun the suite. Follow the constitution for
review, verification and closure.

## Public catalog safety

- [x] T001 [US1] Restrict task identity to trusted repository issues in spec_kit_github_flow/flow.py. Test copied markers, imports, duplicate identities and lifecycle events in tests/test_flow.py.
- [x] T002 [US2] Reject dependency cycles before publication in spec_kit_github_flow/flow.py. Cover preview, sync and long valid chains in tests/test_flow.py and tests/test_extension.py (depends on T001).

## Recovery

- [x] T003 [US3] Retry only transient reads in spec_kit_github_flow/client.py. Test attempt budgets, write safety and redaction in tests/test_client.py (depends on T002).
- [x] T004 [US4] Keep PR references working without Projects in action.yml and spec_kit_github_flow/{__main__,flow}.py. Cover credential states and deduplication in tests/test_action.py and tests/test_flow.py (depends on T003).

## Adoption

- [x] T005 [US5] Pin the reviewed Action in github_flow.py and .github/workflows/speckit.yml. Test safe upgrades in tests/test_extension.py and document recovery and migration in README.md (depends on T004).
