# Verification

From the repository root, run `python3 -B -m unittest discover -s tests -v`.
Include Spec Kit CLI 1.0.13 on PATH to exercise the disposable installation.
With a development install, preview from the repository root:

```sh
SPECIFY_FEATURE_DIRECTORY=specs/001-reliable-sync python3 -B .specify/extensions/github-flow/github_flow.py publish
```

Never publish test fixtures to a live repository.

1. Assert unrelated reports are untouched in sync and lifecycle tests.
2. Reject loops across features before writes and accept a long valid chain.
3. Inject consecutive timeouts and server errors. Count calls, not elapsed time.
4. Test missing and invalid credentials separately, then test a configured board.
5. Compare clean, migrated and customized workflow bytes; run setup twice.
6. After approved publication confirm one issue and branch per open task,
   dependency links, and unchanged branch tips on sync. Verify references
   and card transitions when a board is configured. Record missing credentials
   as a limitation, never as successful board verification.
