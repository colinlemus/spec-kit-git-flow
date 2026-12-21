import unittest
from unittest.mock import patch

from spec_kit_git_flow import tracker
from spec_kit_git_flow.catalog import END, START
from spec_kit_git_flow.stages import DEFAULTS
from spec_kit_git_flow.tasks import parse

NAMES = tuple(DEFAULTS.values())


class Host:
    """An in-memory host implementing the tracker's adapter contract."""

    def __init__(self):
        self.store = []
        self.links = {}
        self.pulls = {}
        self.notes = []
        self.writes = []
        self.aliases = {"old"}

    def add(self, body, state="open", labels=()):
        number = len(self.store) + 1
        issue = {
            "id": number + 100,
            "number": number,
            "node": f"N{number}",
            "state": state,
            "title": f"Issue {number}",
            "body": body,
            "labels": list(labels),
        }
        self.store.append(issue)
        return issue

    def issues(self):
        found = {}
        for issue in self.store:
            marker = tracker.MARK.search(issue["body"] or "")
            if not marker or marker[1] not in {"fake", *self.aliases}:
                continue
            key = f"{marker[2]}:{marker[3]}"
            if key in found:
                raise ValueError(f"Duplicate issues for {key}")
            found[key] = dict(issue)
        return found

    def marker(self, key):
        return f"<!-- fake-spec-task:{key} -->"

    def link(self, path, ref=None):
        return f"https://host.test/{ref or 'main'}/{path}"

    def _stored(self, issue):
        return self.store[issue["number"] - 1]

    def create(self, title, body, labels):
        self.writes.append(("create", title))
        issue = self.add(body, labels=labels)
        issue["title"] = title
        return dict(issue)

    def edit(self, issue, body=None, labels=None):
        self.writes.append(("edit", issue["number"], body is not None, labels))
        if body is not None:
            self._stored(issue)["body"] = body
        if labels is not None:
            self._stored(issue)["labels"] = labels

    def close(self, issue, comment):
        self.writes.append(("close", issue["number"], comment))
        self._stored(issue)["state"] = "closed"

    def blockers(self, issue):
        return set(self.links.get(issue["number"], ()))

    def block(self, issue, blocker):
        self.writes.append(("block", issue["number"], blocker["number"]))
        self.links.setdefault(issue["number"], set()).add(blocker["id"])

    def reviews(self, ref):
        return self.pulls.get(ref, [])

    def refer(self, review, issue, key):
        note = (review["number"], f"Refs #{issue['number']} · Spec Kit task {key}")
        if note not in self.notes:
            self.notes.append(note)


class Board:
    """An in-memory board implementing the tracker's board contract."""

    def __init__(self, names=NAMES):
        self.names = names
        self.cards = {}
        self.calls = []

    def load(self):
        self.calls.append(("load",))

    def status(self, issue):
        return self.cards.get(issue["node"])

    def held(self, issue):
        return self.cards.get(issue["node"]) not in (None, "", *self.names)

    def ensure(self, issue, default):
        self.calls.append(("ensure", issue["node"], default))
        self.cards.setdefault(issue["node"], default)

    def move(self, issue, name):
        self.calls.append(("move", issue["node"], name))
        self.cards[issue["node"]] = name

    def writes(self):
        return [c for c in self.calls if c[0] != "load"]


def review(number=20, state="open", draft=False):
    return {"number": number, "state": state, "draft": draft}


class Base(unittest.TestCase):
    def setUp(self):
        self.host, self.board = Host(), Board()
        self.output = self.enterContext(patch("builtins.print"))
        self.tasks = parse(
            "001-search",
            "- [ ] T001 Find [doc](doc.md)\n- [ ] T002 Show (depends on T001)",
        )
        self.stages = {}

    def sync(self, tasks=None, board=True, **options):
        tracker.sync(
            self.host,
            self.board if board else None,
            self.tasks if tasks is None else tasks,
            stages=self.stages,
            **options,
        )

    def card(self, stage=None, number=1):
        if stage is not None:
            self.stages[f"001:T{number:03}"] = stage
        self.sync()
        return self.board.cards.get(f"N{number}")


class Mirror(Base):
    """Issues mirror open tasks with the managed block, marker and label."""

    def test_creates_labelled_marked_issues_with_links_and_cards(self):
        self.sync()
        first, second = self.host.store
        self.assertEqual(first["labels"], ["speckit"])
        self.assertTrue(first["body"].endswith("\n\n<!-- fake-spec-task:001:T001 -->"))
        self.assertTrue(first["body"].startswith(START))
        self.assertIn(
            "[001-search](https://host.test/main/specs/001-search/spec.md)",
            first["body"],
        )
        self.assertIn(
            "[T001](https://host.test/main/specs/001-search/tasks.md#L1)", first["body"]
        )
        self.assertIn(
            "[Branch: task/001-T001](https://host.test/task/001-T001/)", first["body"]
        )
        self.assertIn(
            "Find [doc](https://host.test/main/specs/001-search/doc.md)", first["body"]
        )
        self.assertEqual(second["title"], self.tasks[1].title)
        self.assertEqual(self.board.calls[0], ("load",))
        self.assertEqual(self.board.cards, {"N1": "Backlog", "N2": "Backlog"})
        self.assertEqual(self.host.links, {2: {101}})

    def test_rerun_writes_nothing(self):
        self.sync()
        self.host.writes.clear()
        self.board.calls.clear()
        self.sync()
        self.assertFalse(self.host.writes)
        self.assertEqual(
            self.board.writes(),
            [("ensure", "N1", "Backlog"), ("ensure", "N2", "Backlog")],
        )

    def test_update_keeps_human_notes_and_wraps_an_import(self):
        self.sync()
        issue = self.host.store[0]
        issue["body"] += "\nHuman note."
        imported = self.host.add("Snapshot\n\n<!-- fake-spec-task:002:T001 -->")
        tasks = self.tasks + parse("002-index", "- [ ] T001 Index")
        tasks[0] = parse("001-search", "- [ ] T001 Revised")[0]
        self.sync(tasks)
        self.assertIn("Revised", issue["body"])
        self.assertTrue(issue["body"].endswith("\nHuman note."))
        self.assertTrue(imported["body"].startswith(START))
        self.assertIn(
            f"{END}\n\n<details><summary>Original import</summary>\n\nSnapshot\n\n"
            "<!-- fake-spec-task:002:T001 -->\n\n</details>",
            imported["body"],
        )
        self.assertEqual(imported["labels"], ["speckit"])

    def test_existing_label_in_other_case_is_kept(self):
        self.host.add("<!-- fake-spec-task:001:T001 -->", labels=["SpecKit"])
        self.sync(self.tasks[:1])
        self.host.writes.clear()
        self.sync(self.tasks[:1])
        self.assertFalse(self.host.writes)
        self.assertEqual(self.host.store[0]["labels"], ["SpecKit"])

    def test_former_marker_is_rewritten_to_the_current_one(self):
        self.host.add("Old\n\n<!-- old-spec-task:001:T001 -->")
        self.sync(self.tasks[:1])
        body = self.host.store[0]["body"]
        self.assertIn("<!-- fake-spec-task:001:T001 -->", body)
        self.assertNotIn("old-spec-task", body)

    def test_damaged_managed_block_stops_sync(self):
        self.host.add(f"{END} {START} <!-- fake-spec-task:001:T001 -->")
        with self.assertRaisesRegex(ValueError, "Damaged managed block for 001:T001"):
            self.sync(self.tasks[:1])
        self.assertFalse(self.host.writes)

    def test_rerun_repairs_missing_blockers_and_skips_closed_ones(self):
        self.sync()
        self.host.links.clear()
        self.host.writes.clear()
        self.sync()
        self.assertEqual(self.host.writes, [("block", 2, 1)])
        self.host.links.clear()
        self.host.store[0]["state"] = "closed"
        self.host.writes.clear()
        self.sync()
        self.assertFalse(self.host.writes)

    def test_invalid_catalog_and_duplicates_stop_before_writes(self):
        self.host.issues = lambda: self.fail("issues read before validation")
        with self.assertRaisesRegex(ValueError, "Invalid dependencies"):
            self.sync(self.tasks[1:])
        del self.host.issues
        for _ in range(2):
            self.host.add("<!-- fake-spec-task:001:T001 -->", state="closed")
        with self.assertRaisesRegex(ValueError, "Duplicate issues for 001:T001"):
            self.sync()
        self.assertFalse(self.host.writes)
        self.assertFalse(self.board.calls)

    def test_inactive_catalog_skips_board_load_and_writes(self):
        self.host.add("<!-- fake-spec-task:001:T001 -->", state="closed")
        tasks = parse("001-search", "- [ ] T001 Closed\n- [x] T002 Done")
        self.sync(tasks)
        self.assertFalse(self.host.writes)
        self.assertFalse(self.board.calls)

    def test_board_failure_stops_before_issue_writes(self):
        def fail():
            raise RuntimeError("board unavailable")

        self.board.load = fail
        with self.assertRaisesRegex(RuntimeError, "board unavailable"):
            self.sync()
        self.assertFalse(self.host.writes)

    def test_without_a_board_issues_still_sync(self):
        self.sync(board=False)
        self.assertEqual(len(self.host.store), 2)
        self.assertFalse(self.board.calls)


class Cards(Base):
    """Cards follow Git's stage forward; reviews lift to review."""

    def setUp(self):
        super().setUp()
        self.tasks = self.tasks[:1]
        self.ref = "task/001-T001"

    def test_open_ready_review_lifts_and_is_referred_once(self):
        self.assertEqual(self.card(), "Backlog")
        self.host.pulls[self.ref] = [review(draft=True)]
        self.assertEqual(self.card("progress"), "In Progress")
        self.host.pulls[self.ref] = [review(), review(21, "merged")]
        self.assertEqual(self.card(), "Code Review")
        self.card()
        self.assertEqual(self.host.notes, [(20, "Refs #1 · Spec Kit task 001:T001")])

    def test_draft_review_is_still_referred(self):
        self.host.pulls[self.ref] = [review(draft=True), review(21, "closed")]
        self.assertEqual(self.card(), "Backlog")
        self.assertEqual(self.host.notes, [(20, "Refs #1 · Spec Kit task 001:T001")])

    def test_merged_review_waits_for_git(self):
        self.host.pulls[self.ref] = [review(state="merged")]
        self.assertEqual(self.card("progress"), "In Progress")
        self.assertEqual(self.card("ready"), "Ready for Testing")

    def test_cards_move_forward_only(self):
        self.card()
        self.board.cards["N1"] = "Code Review"
        self.assertEqual(self.card("progress"), "Code Review")
        self.board.cards["N1"] = "Ready for Testing"
        self.host.pulls[self.ref] = [review()]
        self.assertEqual(self.card("backlog"), "Ready for Testing")
        self.assertFalse([c for c in self.board.calls if c[0] == "move"])

    def test_empty_status_takes_the_git_stage(self):
        self.card()
        self.board.cards["N1"] = ""
        self.assertEqual(self.card("backlog"), "Backlog")

    def test_git_reopen_after_merge_moves_back(self):
        self.assertEqual(self.card("ready"), "Ready for Testing")
        self.assertEqual(self.card("progress"), "In Progress")
        self.assertEqual(self.card("ready"), "Ready for Testing")
        self.assertEqual(self.card("review"), "Code Review")

    def test_done_card_on_an_open_issue_moves_back(self):
        self.card()
        self.board.cards["N1"] = "Done"
        self.assertEqual(self.card("progress"), "In Progress")

    def test_held_cards_stay_until_closed(self):
        self.card()
        self.board.cards["N1"] = "Blocked"
        self.host.pulls[self.ref] = [review()]
        self.assertEqual(self.card("ready"), "Blocked")
        self.host.store[0]["state"] = "closed"
        self.assertEqual(self.card(), "Done")

    def test_closed_issues_go_to_the_done_name_only_when_loaded(self):
        statuses = {"done": "Shipped"}
        self.board = Board((*NAMES[:-1], "Shipped"))
        self.sync(statuses=statuses)
        self.host.store[0]["state"] = "closed"
        self.host.pulls[self.ref] = [review()]
        self.sync(statuses=statuses)
        self.assertEqual(self.board.cards, {"N1": "Shipped"})
        self.assertFalse(self.host.notes)
        del self.board.cards["N1"]
        self.board.calls.clear()
        self.sync(statuses=statuses)
        self.assertFalse(self.board.calls)

    def test_configured_names_share_ranks(self):
        statuses = {"progress": "Doing", "review": "Doing"}
        self.board = Board(("Backlog", "Doing", "Ready for Testing", "Done"))
        self.sync(statuses=statuses)
        self.stages["001:T001"] = "progress"
        self.sync(statuses=statuses)
        self.host.pulls[self.ref] = [review()]
        self.sync(statuses=statuses)
        self.assertEqual(self.board.cards, {"N1": "Doing"})
        self.assertEqual(
            [c for c in self.board.calls if c[0] == "move"], [("move", "N1", "Doing")]
        )


class Finish(Base):
    """A task checked on main closes its open issue and ends its card on Done."""

    def setUp(self):
        super().setUp()
        self.sync()
        self.host.writes.clear()
        self.board.calls.clear()
        self.done = parse(
            "001-search",
            "- [x] T001 Find [doc](doc.md)\n- [ ] T002 Show (depends on T001)",
        )

    def test_checked_task_closes_its_issue_once(self):
        self.board.cards["N1"] = "Ready for Testing"
        self.sync(self.done)
        self.assertEqual(
            [w for w in self.host.writes if w[0] == "close"],
            [("close", 1, "Done on main · Spec Kit task 001:T001")],
        )
        self.assertEqual(self.host.store[0]["state"], "closed")
        self.assertEqual(self.board.cards["N1"], "Done")
        self.host.writes.clear()
        self.board.calls.clear()
        self.sync(self.done)
        self.assertFalse(self.host.writes)
        self.assertNotIn(("move", "N1", "Done"), self.board.calls)

    def test_issue_closes_before_the_card_moves(self):
        order = []
        move, close = self.board.move, self.host.close
        self.board.move = lambda issue, name: (order.append("move"), move(issue, name))
        self.host.close = lambda issue, note: (
            order.append("close"),
            close(issue, note),
        )
        self.sync(self.done)
        self.assertEqual(order, ["close", "move"])

    def test_failed_close_leaves_the_card_for_the_next_sync(self):
        self.board.cards["N1"] = "Ready for Testing"

        def refuse(issue, note):
            raise RuntimeError("GitLab refused the note")

        self.host.close = refuse
        with self.assertRaisesRegex(RuntimeError, "refused the note"):
            self.sync(self.done)
        self.assertEqual(self.board.cards["N1"], "Ready for Testing")
        self.assertEqual(self.host.store[0]["state"], "open")

    def test_all_checked_catalog_loads_the_board_before_closing(self):
        tasks = parse(
            "001-search", "- [x] T001 Find\n- [x] T002 Show (depends on T001)"
        )
        self.sync(tasks)
        self.assertEqual(self.board.calls[0], ("load",))
        self.assertEqual(
            [w[:2] for w in self.host.writes], [("close", 1), ("close", 2)]
        )
        self.assertEqual(self.board.cards, {"N1": "Done", "N2": "Done"})

    def test_already_closed_issues_are_never_touched(self):
        self.host.store[0]["state"] = "closed"
        self.board.cards.update(N1="Done", N2="Done")
        tasks = parse(
            "001-search", "- [x] T001 Find\n- [x] T002 Show (depends on T001)"
        )
        self.host.store[1]["state"] = "closed"
        self.sync(tasks)
        self.assertFalse(self.host.writes)
        self.assertFalse(self.board.calls)

    def test_checked_task_without_an_issue_gets_none(self):
        tasks = self.done + parse("002-index", "- [x] T001 Index")
        self.sync(tasks)
        self.assertEqual(len(self.host.store), 2)
        self.assertNotIn("create", [w[0] for w in self.host.writes])

    def test_unloaded_or_parked_cards_still_close(self):
        del self.board.cards["N1"]
        self.sync(self.done)
        self.assertEqual(self.host.store[0]["state"], "closed")
        self.assertNotIn("N1", self.board.cards)
        self.board.cards["N2"] = "Blocked"
        tasks = parse(
            "001-search", "- [x] T001 Find\n- [x] T002 Show (depends on T001)"
        )
        self.sync(tasks)
        self.assertEqual(self.board.cards["N2"], "Done")

    def test_without_a_board_the_issue_still_closes(self):
        self.sync(self.done, board=False)
        self.assertEqual(self.host.store[0]["state"], "closed")
        self.assertFalse(self.board.calls)

    def test_checked_task_reopened_on_main_keeps_its_closed_issue(self):
        self.sync(self.done)
        self.host.writes.clear()
        self.sync()
        self.assertFalse(self.host.writes)
        self.assertEqual(self.host.store[0]["state"], "closed")


if __name__ == "__main__":
    unittest.main()
