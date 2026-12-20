# Tasks: Run without GitHub Actions

Work in order. Start each task with failing tests, keep the Actions workflows
running until T006, and follow the constitution for review and closure.

- [x] T001 Amend .specify/memory/constitution.md to 2.0.0 for local CI and CLI-only writes: pin the CLI artifact, review code before running it locally, scrub test credentials, use the operator's own login and store no tokens. Record rationale and migration impact in the PR.
- [x] T002 [US1] Add the local CI runner in tools/ci.py: test the pushed HEAD in a clean detached worktree with the digest-verified Specify CLI wheel and scrubbed credentials, then post the ci/local commit status. Cover a bad digest, dirty or unpushed trees, forks, failing suites and credential scrubbing in tests/test_ci.py (depends on T001).
- [x] T003 [US2] Run sync locally from origin/main in github_flow.py and spec_kit_github_flow/client.py, with owner-only writes and the project number in .specify/github-flow.json, migrated once from the Actions variable. Remove workflow dispatch and cover owner and non-owner runs, configured and unconfigured boards, and the migration in tests/test_extension.py, tests/test_client.py and tests/test_flow.py (depends on T002).
- [x] T004 [US3] Reconcile board status and PR references from GitHub state at the end of sync in spec_kit_github_flow/flow.py and board.py. Cover every evidence row, reopen after merge, keeping board progress, forks and bounded API calls in tests/test_flow.py and tests/test_board.py (depends on T003).
- [x] T005 [US4] Retire the Action for consumers: setup removes unmodified released workflows and refuses customized ones. Delete action.yml, example.yml, spec_kit_github_flow/__main__.py, react() and tests/test_action.py. Update the guidance, commands/*.md, README.md and extension.yml (0.4.0), covered in tests/test_extension.py (depends on T004).
- [x] T006 [US4] Switch this repository off Actions: delete .github/workflows/, update AGENTS.md and .gitignore for .specify/github-flow.json, verify with ci/local and a CLI sync on main, then with owner approval delete SPECKIT_PROJECT_TOKEN and SPECKIT_PROJECT_NUMBER and disable Actions (depends on T005).
