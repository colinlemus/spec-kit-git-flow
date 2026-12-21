# Tasks: GitLab as a full host, 1:1 with GitHub (1.3.0)

Start each task with failing offline tests and follow the constitution for
review and closure. T001 to T004 own separate files and may run in parallel;
T005 and T006 follow them.

- [X] T001 [US1] Extract the host-neutral core into spec_kit_git_flow/tracker.py with the adapter contract, make spec_kit_git_flow/github/issues.py a GitHub adapter with unchanged behavior, close Done tasks' issues on both hosts, and route git_flow.py sync through it. Cover the core with a fake host in tests/test_tracker.py and keep tests/test_flow.py passing.
- [X] T002 [US2] Replace spec_kit_git_flow/gitlab.py with the spec_kit_git_flow/gitlab/ package: a glab api client with pagination, errors, read retries, project and access-level checks; parse the gitlab config key and refuse both hosts in spec_kit_git_flow/config.py. Cover them in tests/test_gitlab_client.py, tests/test_config.py and tests/test_gitlab.py.
- [X] T003 [US3] Add the GitLab board in spec_kit_git_flow/gitlab/board.py: adopt, choose or create the board and labels, verify and complete lists, read and set statuses by exclusive labels with Open and Closed, held and duplicate checks. Cover it with a fake client in tests/test_gitlab_board.py.
- [X] T004 [US5] Post the ci/local commit status to GitLab in tools/ci.py when the GitLab host is configured. Cover it in tests/test_ci.py.
- [X] T005 [US4] Add the GitLab adapter in spec_kit_git_flow/gitlab/issues.py: task issues by project-id marker and trusted authors, create, edit, close, blocker links with fallback, MR reviews and references; select the host in git_flow.py sync. Cover it in tests/test_gitlab_issues.py (depends on T001, T002, T003).
- [X] T006 [US3] Configure the GitLab host in setup --gitlab [--board ID] in git_flow.py: access check, adopt or create the board, record gitlab.board, import statuses once, refuse switching. Cover it in tests/test_gitlab.py and tests/test_extension.py (depends on T002, T003).
- [X] T007 [US6] Document GitHub and GitLab as equal hosts in README.md, commands/*.md and the guidance, release 1.3.0, and verify live on a private gitlab.com project and this repository's GitHub board (depends on T004, T005, T006).
