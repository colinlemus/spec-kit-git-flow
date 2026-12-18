# Tasks: Avoid unused board pages on inactive syncs

- [ ] T001 [US1] Defer unused board pages in spec_kit_github_flow/board.py, flow.py and __main__.py. Cover real startup, status preservation and pre-write failures in tests/test_action.py, test_board.py and test_flow.py.
- [ ] T002 [US2] Pin the verified runtime in github_flow.py and .github/workflows/speckit.yml. Test exact upgrades and custom workflow preservation in tests/test_extension.py (depends on T001).
