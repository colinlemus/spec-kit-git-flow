# Implementation plan: Single-task sync

1. Start with failing CLI and state tests for both [stories](spec.md).
2. Add one optional positional task key to sync. Reuse reviewed-main
   validation and trusted host discovery. Limit Git stage computation and
   eligible deletion to that key without losing its checked dependencies.
3. Resolve only the selected card before applying the existing host lifecycle
   rules. Do not invoke bulk publication, link creation or other tasks'
   review lookups. Retain global identity checks where needed for safety.
4. Document both paths. Run offline regressions, verify a pushed commit
   through local CI, then exercise the selected key on reviewed main.

## Constitution check

Use the operator's existing identity, no new service or privileges. Never
skip catalog validation, overwrite unmerged work, blindly retry a mutation,
or assume a merge proves completion. Merge reviewed changes only with a
passing ci/local note. Accept the checklist separately after verification.
