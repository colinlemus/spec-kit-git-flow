import unittest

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
        for span in ("T999-T001", "T001-T99999999", "T001-D05"):
            with self.subTest(span=span), self.assertRaises(ValueError):
                parse("002-demo", f"- [ ] T003 Task depends on {span}")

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
