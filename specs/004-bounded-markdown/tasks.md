# Tasks: Bounded Markdown processing

- [x] T001 [US1] Avoid repeated title scans and duplicate blocker expansion in spec_kit_github_flow/tasks.py. Cover malformed links, truncation, range identity and validation in tests/test_tasks.py.
- [x] T002 [US2] Render unfinished link runs once in spec_kit_github_flow/flow.py. Verify complete links, untouched notes and repeat sync in tests/test_flow.py.
- [x] T003 [US3] Adopt the verified Action in github_flow.py and .github/workflows/speckit.yml. Verify upgrades and custom workflow preservation in tests/test_extension.py (depends on T001 and T002).
