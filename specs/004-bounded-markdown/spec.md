# Bounded Markdown processing

**Verified on main**: #35, #36 and #37. All three task issues reached Done.

As a maintainer I want to preview and sync a long checklist even if pasted
text contains broken links or repeated blocker ranges. The same input should
produce the same task titles, dependency order and managed issue text.

## US1 — Process task descriptions without repeated work

- A complete link still contributes its label to the title. Leave an empty
  destination or unfinished tail literal. Retain prefix handling, whitespace
  normalization, the first closing parenthesis rule and existing truncation.
- Expand the same range only once per task for a given resolved target and
  exact range spelling. Preserve first-seen order, padding, overlapping ranges,
  cross-spec references and validation of malformed or oversized ranges.
  A hundred identical T001-T999 ranges currently generate 99,900 keys in
  about 27 ms locally. Generate 999 instead, with identical dependencies.

## US2 — Render issue links without repeated scans

- Continue resolving complete relative URLs against the task folder. Whitespace
  ends a body URL even when it is Unicode. Never resolve an unfinished URL.
  A later valid link after whitespace must still work. Preserve the managed
  block boundaries, human-authored notes and no-op behavior on repeated sync.
- For both titles and bodies, consume each unfinished candidate run once.
  With 4,000 repetitions of `[a](`, the baseline takes about 22 ms for a title
  and 372 ms for a body. Doubling repetitions should no longer quadruple work.

## US3 — Adopt verified behavior

Pin the workflow and installer to the reviewed main revision containing
both changes. Recognize the exact previous workflow during setup, preserve
supported upgrades and refuse customized files.

## Clarifications and implementation plan

Use separate candidate matchers for titles and bodies: title destinations
can contain spaces but body URLs cannot. Consume a nonempty destination
greedily and test whether the closing delimiter was present. Keep range
reuse local to one dependency scan. Do not replace the Markdown dialect,
impose new input limits or alter how GitHub writes are authorized.

Start with failing deterministic regression tests for scan and expansion
counts. Check outputs on valid, empty, malformed and nested inputs. Compare
10,000 generated title/body pairs with the prior version and measure scaling
outside CI. Verify both changes on main before adopting the Action revision,
then run upgrade checks and a repeat sync.
