# Faster, isolated CI verification

**Verified on main**: #41. Issue #40 reached Done.

As a maintainer I want fast feedback from the real Spec Kit installation test
on every push and PR, even when GitHub archive downloads are unreliable.

## US1 — Use the verified CLI artifact

- Keep both push and pull request checks, the exact checkout pin, read-only
  permissions and a fresh virtual environment per job. No shared cache,
  privileged jobs, new actions or changes to consumer workflows.
- Install the binary distribution of Specify CLI 1.0.13, verified by SHA-256,
  without building the CLI from source or bootstrapping pip in the new
  environment. A bad digest must fail before the executable runs.
- Require the selected executable to exist and report the expected version.
  Run the full suite with the native extension install, setup, preview and
  uninstall test. CI must not silently pick a different CLI or skip this test.
  Keep the extension under test separate from CLI dependencies. Preserve local
  test discovery without Spec Kit, where the native test may still skip.
- Measure setup and testing separately from checkout. Across ten successful
  runs the median install was nine seconds vs one second for the tests.
  Remove the build steps and target a lower median install time without
  adding a flaky timing threshold to CI.

## Clarifications and implementation plan

The published wheel is byte-identical to a build from the previous GitHub
source pin `f1a548a39dba4e5e8600de1d2e0d3ff0c468d2a9` (v1.0.13)
using Hatchling 1.32.4. The verified SHA-256 is
`7a7f7bfed39cfa36ce7d33a059af53381d9a84f98f0263a5c3a93b06383c0adb`.
For future upgrades, compare a fresh wheel built from the reviewed upstream
commit with the proposed artifact before changing the digest. The digest
pins the CLI artifact, not its transitive dependencies.

Use the Ubuntu runner's pip to install into a pip-free virtual environment.
Pass the CLI executable explicitly to the native smoke test, not the entire
environment on PATH. Start with a failing case for a missing explicit CLI
despite a working PATH alternative. Check a corrupted hash, the good wheel,
normal local discovery and the full push and PR test logs. Verify the merged
revision before closing the issue.
