import tracemalloc
import unittest
from unittest.mock import patch

from spec_kit_git_flow import tasks
from spec_kit_git_flow.tasks import parse


class TaskTests(unittest.TestCase):
    def test_checkbox_details_and_line_numbers(self):
        first, second = parse(
            "001-project",
            """# Plan
- [X] T011 [P] [US1] Implement `run`:
  - Verify the [command](cli.md).

  Depends on T010.
- [ ] T1000 Write documentation.
Not part of the task.
""",
        )
        self.assertEqual(
            (first.folder, first.code, first.key), ("001-project", "T011", "001:T011")
        )
        self.assertEqual(first.line, 2)
        self.assertTrue(first.done)
        self.assertEqual(first.title, "[001 T011] Implement run")
        self.assertEqual(
            first.text,
            "[P] [US1] Implement `run`:\n- Verify the [command](cli.md).\n\nDepends on T010.",
        )
        self.assertEqual(first.dependencies, ("001:T010",))
        self.assertEqual(second.line, 6)
        self.assertFalse(second.done)
        self.assertEqual(second.key, "001:T1000")
        self.assertEqual(second.text, "Write documentation.")

    def test_only_explicit_dependencies(self):
        (task,) = parse(
            "1001-new-plan",
            """- [ ] T011 See T008 and 002:T004. Depends on T001, T002,
  and 002:T003. Test T009 after T005 (depends on T002 and on 001 T007).
""",
        )
        self.assertEqual(task.key, "1001:T011")
        self.assertEqual(
            task.dependencies, ("1001:T001", "1001:T002", "002:T003", "001:T007")
        )

    def test_explicit_ranges(self):
        (task,) = parse(
            "002-demo", "- [x] T047 Wire commands (depends on T039 and T041–T044)"
        )
        self.assertEqual(
            task.dependencies,
            ("002:T039", "002:T041", "002:T042", "002:T043", "002:T044"),
        )
        self.assertEqual(task.title, "[002 T047] Wire commands")

    def test_expand_each_resolved_range_once_per_task(self):
        repeated = ", ".join(["T001-T002"] * 100)
        with patch.object(tasks, "range", wraps=range, create=True) as expand:
            first, second = parse(
                "002-demo",
                f"- [ ] T011 Work (depends on {repeated})\n"
                "  Depends on 002:T001–T002, 003:T001-T002, T0001-T0002, "
                "T001-T0002, T001-T002 and on T009.\n"
                "- [ ] T012 More work (depends on T001-T002)",
            )
        self.assertEqual(expand.call_count, 5)
        self.assertEqual(
            first.dependencies,
            (
                "002:T001",
                "002:T002",
                "003:T001",
                "003:T002",
                "002:T0001",
                "002:T0002",
                "002:T009",
            ),
        )
        self.assertEqual(second.dependencies, ("002:T001", "002:T002"))

    def test_invalid_ranges_after_repeated_ranges_still_fail(self):
        for span in ("T999-T001", "T001-T99999999", "T001-D05", "T001-T1001"):
            with (
                self.subTest(span=span),
                self.assertRaisesRegex(
                    ValueError, "Invalid or excessive dependency range"
                ),
            ):
                parse("002-demo", f"- [ ] T004 Depends on T001-T002, T001-T002, {span}")

    def test_overlapping_ranges_keep_first_qualified_occurrence(self):
        (task,) = parse(
            "002-demo",
            "- [ ] T012 Work (depends on T003, 001:T002-T003, T001-T003)"
            "\n  Depends on 002:T002, 001:T003-T004.",
        )
        self.assertEqual(
            task.dependencies,
            ("002:T003", "001:T002", "001:T003", "002:T001", "002:T002", "001:T004"),
        )

    @unittest.skipIf(tracemalloc.is_tracing(), "requires isolated allocation tracking")
    def test_repeated_ranges_bound_peak_allocations(self):
        ranges = ", ".join(["T001-T999"] * 100)
        content = f"- [ ] T9999 Work (depends on {ranges})"
        tracemalloc.start()
        try:
            (task,) = parse("001-demo", content)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertEqual(
            task.dependencies, tuple(f"001:T{n:03d}" for n in range(1, 1000))
        )
        self.assertLessEqual(peak, 5604 * 1024 // 4)

    def test_non_task_lists_and_code_samples(self):
        (task,) = parse(
            "001-example",
            """- Implement T001.
- [Spec](spec.md)
````md
- [ ] T001 Example
```
- [x] Not a task
````
  ~~~
- [ ] T002 Example
  ~~~
* [x] T003 Real
""",
        )
        self.assertEqual((task.code, task.line), ("T003", 11))

    def test_byte_order_mark_before_the_first_task(self):
        first, second = parse("001-demo", "\ufeff- [ ] T001 First\n- [ ] T002 Second")
        self.assertEqual((first.code, first.line, first.text), ("T001", 1, "First"))
        self.assertEqual(second.code, "T002")

    def test_indented_code_blocks_are_not_tasks(self):
        found = parse(
            "001-demo",
            """# Example

    - [ ] T001 Code after a heading
Intro paragraph.

    - [ ] T002 Code after a blank line

\t- [ ] T003 Tab-indented code
- [ ] T004 Real task:

      - [ ] T005 Code inside the task
- [ ] T006 Real
""",
        )
        self.assertEqual([t.code for t in found], ["T004", "T006"])
        self.assertEqual(
            found[0].text, "Real task:\n\n    - [ ] T005 Code inside the task"
        )

    def test_nested_list_items_stay_tasks(self):
        found = parse(
            "001-demo",
            """- Phase 1
    - [ ] T001 Nested
    - [ ] T002 Nested

    - [ ] T003 Nested after a blank line
1. Ordered
   - [ ] T004 Under an ordered item

   - [ ] T005 After a blank line
- [ ] T006 Parent
  - [ ] T007 Child
        lazy text
""",
        )
        self.assertEqual([t.code for t in found], [f"T00{n}" for n in range(1, 8)])

    def test_html_comments_are_not_tasks(self):
        found = parse(
            "001-demo",
            """<!-- - [ ] T001 Single line -->
<!--
- [ ] T002 Multi-line
-->
- [ ] T003 Real
  <!-- note
  - [ ] T004 Hidden in the task
  -->
<!-->
- [ ] T005 After an empty comment
""",
        )
        self.assertEqual([t.code for t in found], ["T003", "T005"])
        self.assertEqual(
            found[0].text,
            "Real\n<!-- note\n- [ ] T004 Hidden in the task\n-->",
        )

    def test_unclosed_blocks_name_the_opening_line(self):
        for content, error in (
            (
                "- [ ] T001 Ok\n```md\n- [ ] T002 Hidden",
                "tasks.md:2: unclosed code fence",
            ),
            ("- [ ] T001 Ok\n  ~~~~\n~~~\n", "tasks.md:2: unclosed code fence"),
            ("- [ ] T001 Ok\n\n<!--\n- [ ] T002", "tasks.md:3: unclosed HTML comment"),
        ):
            with (
                self.subTest(content=content),
                self.assertRaisesRegex(ValueError, error),
            ):
                parse("001-demo", content)

    def test_fences_follow_commonmark(self):
        found = parse(
            "001-demo",
            """```py`x
- [ ] T001 Not a fence above
~~~ py`x
- [ ] T002 Tilde info may hold backticks
~~~
```
- [ ] T003 Hidden
````
- [ ] T004 Longer closing fence
````
```
- [ ] T005 Hidden by the shorter fence
````
~~~
```
- [ ] T006 Hidden by the other fence character
~~~
- [ ] T007 Real
""",
        )
        self.assertEqual([t.code for t in found], ["T001", "T004", "T007"])

    def test_malformed_dependencies(self):
        for text in (
            "depends on t001",
            "depends on 1:T001",
            "depends on 02:T001",
            "Depends on T01",
            "depends on T001, t002",
            "depends on T001 and 1 T002",
            "depends on T001-t003",
            "Depends on: T001",
            "depends on T001 or T002",
        ):
            with (
                self.subTest(text=text),
                self.assertRaisesRegex(ValueError, "tasks.md:1: Malformed dependency"),
            ):
                parse("002-demo", f"- [ ] T009 Work ({text})")

    def test_ordered_or_quoted_checkboxes_are_errors(self):
        for row in (
            "1. [ ] T002 Ordered",
            "  2) [x] T002 Nested",
            "> - [ ] T002 Quoted",
        ):
            with (
                self.subTest(row=row),
                self.assertRaisesRegex(ValueError, "tasks.md:2: write tasks as"),
            ):
                parse("001-demo", "- [x] T001 First\n" + row)

    def test_prose_after_depends_on_is_not_a_dependency(self):
        (task,) = parse(
            "002-demo",
            "- [ ] T009 Work depends on the Phase 2 setup, US1 and step 3; "
            "depends on T001: setup. Depends on T002-related checks.",
        )
        self.assertEqual(task.dependencies, ("002:T001", "002:T002"))

    def test_notes_and_links_are_not_checkboxes(self):
        (task,) = parse(
            "009-example",
            """- [Note] This bullet is not a task.
- [ ] T023 Follow these links:
  - [Guide](guide.md)
  - [Spec](spec.md)
- [Source][link]
""",
        )
        self.assertEqual(
            task.text, "Follow these links:\n- [Guide](guide.md)\n- [Spec](spec.md)"
        )

    def test_other_ids_and_markdown_links(self):
        tasks = parse(
            "023-example",
            """- [x] D154 [Fit predictor](model.md)
- [X] E01 Exercise baseline
- [ ] R06 Verify
""",
        )
        self.assertEqual([t.code for t in tasks], ["D154", "E01", "R06"])
        self.assertEqual(tasks[0].title, "[023 D154] Fit predictor")
        self.assertEqual(tasks[0].text, "[Fit predictor](model.md)")

    def test_legacy_acceptance_ids_are_scoped(self):
        content = "\n".join(f"- [x] P{p}: Test case" for p in (1, 1, 2, 2))
        tasks = parse("003-legacy", content)
        self.assertEqual(len({t.key for t in tasks}), 4)
        for task in tasks:
            self.assertRegex(task.key, r"^003:L[0-9]{9}$")
            self.assertEqual(task.title, f"[003 {task.code}] {task.text}")
        self.assertEqual(tasks[-1].text, "P2: Test case")
        with self.assertRaises(ValueError):
            parse("003-another-project", "- [ ] P1: Unstable ID")

    def test_legacy_ids_never_collide_or_shift(self):
        rows = ["- [x] P1: Specify tests.", "- [x] P2: Ship it.", "- [x] P2: Ship it."]
        before = parse("003-legacy", "\n".join(rows))
        moved = parse(
            "003-legacy",
            "\n".join(
                [
                    "- [x] A01 Explicit acceptance",
                    rows[2],
                    "- [ ] A02 Another explicit row",
                    "- [x] P1: Added later.",
                    rows[1],
                    "- [X] P1:  Specify\ttests.",
                ]
            ),
        )
        self.assertEqual([t.code for t in moved[:3:2]], ["A01", "A02"])
        self.assertEqual(
            [t.code for t in before], [moved[5].code, moved[1].code, moved[4].code]
        )
        self.assertEqual(len({t.key for t in moved}), 6)

    def test_unfinished_title_link_consumes_the_tail_once(self):
        tail = "[a](" * 4000
        self.assertEqual(
            [m.span() for m in tasks._TITLE_LINK.finditer(tail)], [(0, len(tail))]
        )
        (task,) = parse("001-demo", "- [ ] T001 " + tail)
        self.assertEqual(task.title, "[001 T001] " + tail[:115] + "…")
        self.assertEqual(task.text, tail)

    def test_title_link_boundaries(self):
        for description, expected in (
            ("[P] [US1] [empty]()  [a b](url with spaces).", "[empty]() a b"),
            ("[outer]([inner](url)) [next](x)", "outer) next"),
            ("[ok](url) [broken](  [tail](", "ok [broken]( [tail]("),
        ):
            with self.subTest(description=description):
                (task,) = parse("001-demo", "- [ ] T001 " + description)
                self.assertEqual(task.title, "[001 T001] " + expected)
                self.assertEqual(task.text, description)

    def test_titles_that_fit_after_normalization_skip_wrapping(self):
        with patch("spec_kit_git_flow.tasks.textwrap.shorten") as shorten:
            first, second = parse(
                "001-demo",
                "- [ ] T001 [P] **Check**\t  [link](url)\u2003now.\n"
                + "- [ ] T002 A\t  "
                + "b" * 114,
            )
            shorten.assert_not_called()
        self.assertEqual(first.title, "[001 T001] Check link now")
        self.assertEqual(second.title, "[001 T002] A " + "b" * 114)

    def test_title_truncation_preserves_word_boundary_and_ellipsis_fallback(self):
        for description, expected in (
            ("Begin " + "x" * 111, "Begin…"),
            ("x" * 117, "x" * 115 + "…"),
            ("…", "……"),
        ):
            with self.subTest(description=description):
                (task,) = parse("001-demo", "- [ ] T001 " + description)
                self.assertEqual(task.title, "[001 T001] " + expected)
        with self.assertRaisesRegex(ValueError, "Missing task description"):
            parse("001-demo", "- [ ] T001 [US1] **")

    def test_long_descriptions(self):
        description = "Start " + "a long description " * 50 + "end"
        (task,) = parse("001-demo", "- [ ] T001 " + description)
        self.assertLess(len(task.title), 150)
        self.assertEqual(task.text, description)

    def test_malformed_or_duplicate_tasks(self):
        for row in (
            "- [ ]",
            "- [ ] No ID",
            "- [ ] T01 Short",
            "- [x] T002",
            "- [y] T001 Wrong",
            "- [] T001 Empty",
            "- [ ]T001 No space",
            "- [ ] T001 Duplicate",
        ):
            with (
                self.subTest(row=row),
                self.assertRaisesRegex(ValueError, "tasks.md:2"),
            ):
                parse("001-demo", "- [x] T001 First\n" + row)

    def test_invalid_spec_folders(self):
        for folder in (
            "",
            "01-demo",
            "001-",
            "001-a/b",
            "001-..",
            "../001-demo",
            "001-a\n",
            "001-a b",
        ):
            with self.subTest(folder=folder), self.assertRaises(ValueError):
                parse(folder, "")
