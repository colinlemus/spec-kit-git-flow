# Tasks: Efficient catalog and board synchronization

- [ ] T001 [P] [US1] Avoid redundant branch reads in spec_kit_github_flow/flow.py. Test inactive catalogs, missing refs, SHA fallback and repeat runs in tests/test_flow.py.
- [ ] T002 [P] [US2] Target a single issue on large board events in spec_kit_github_flow/board.py and __main__.py. Verify read counts, pagination and safe failure in tests/test_board.py and tests/test_action.py.
- [ ] T003 [P] [US3] Bound repeated dependency memory and skip short-title wrapping in spec_kit_github_flow/tasks.py. Test exact output and measure large fixtures in tests/test_tasks.py.
- [ ] T004 [US4] Pin the verified runtime in github_flow.py and .github/workflows/speckit.yml. Test migration and template parity in tests/test_extension.py (depends on T001, T002 and T003).
