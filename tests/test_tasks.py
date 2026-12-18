import tracemalloc
import unittest
from unittest.mock import patch

from spec_kit_github_flow import tasks
from spec_kit_github_flow.tasks import parse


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
        self.assertEqual(
            [t.key for t in tasks], ["003:A01", "003:A02", "003:A03", "003:A04"]
        )
        self.assertEqual(tasks[-1].text, "P2: Test case")
        with self.assertRaises(ValueError):
            parse("003-another-project", "- [ ] P1: Unstable ID")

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
        with patch("spec_kit_github_flow.tasks.textwrap.shorten") as shorten:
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
