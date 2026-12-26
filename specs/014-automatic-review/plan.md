# Implementation plan: Automatic task review

1. Write failing offline tests for the [acceptance scenarios](spec.md), using
   a bare Git remote and simulated host responses. Assert writes and omissions.
2. Parse the opt-in in `spec_kit_git_flow/config.py`. In `git_flow.py`, use
   the fetched main configuration and validated catalog. Check the selected
   task, dependencies, pushed tip and checklist before host writes.
3. Reuse each host's authentication and issue identity checks. Match the
   project, source and target before deciding to create. Keep creation out of
   sync. Write the existing leased note last so a failed creation cannot
   advertise Code Review.
4. Register the agent hook in `extension.yml`; document permission, opt-in,
   manual review and recovery in command guidance, setup and README.

## Constitution check

No new service or credentials. Use the authorized operator's existing host
login and Git identity. Treat task and host text as data. Validate before
writing, preserve human decisions and inspect uncertain outcomes before
rerunning. Require review and passing `ci/local` evidence before merge; verify
on main before checking the task.
