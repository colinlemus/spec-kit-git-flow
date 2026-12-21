import copy
import io
import unittest
from contextlib import redirect_stdout

from spec_kit_git_flow.gitlab.board import (
    TITLE,
    Board,
    columns,
    setup_board,
)

WANTED = ["Backlog", "In Progress", "Code Review", "Ready for Testing"]


class NotFound(RuntimeError):
    pass


def label(name, id):
    return {"id": id, "name": name, "color": "#000000"}


def board(id, name, *lists, hide=False):
    rows = [
        {"id": 500 + i, "position": i, "label": label(n, 1000 + i)}
        for i, n in enumerate(lists)
    ]
    return {"id": id, "name": name, "hide_backlog_list": hide, "lists": rows}


class Fake:
    project_id = 42

    def __init__(self, boards=(), labels=(), keep_lists=True):
        self.boards = {b["id"]: copy.deepcopy(b) for b in boards}
        self.labels = [label(n, 900 + i) for i, n in enumerate(labels)]
        self.keep_lists = keep_lists
        self.calls = []
        self.next = 70

    def writes(self):
        return [c for c in self.calls if c[0] in ("POST", "PUT", "DELETE")]

    def get(self, endpoint, params=None):
        self.calls.append(("GET", endpoint))
        _, id = endpoint.split("/")
        if int(id) not in self.boards:
            raise NotFound("HTTP 404")
        return copy.deepcopy(self.boards[int(id)])

    def pages(self, endpoint, params=None):
        self.calls.append(("PAGES", endpoint))
        if endpoint == "boards":
            return copy.deepcopy(list(self.boards.values()))
        if endpoint == "labels":
            return copy.deepcopy(self.labels)
        raise AssertionError(endpoint)

    def post(self, endpoint, data):
        self.calls.append(("POST", endpoint, data))
        self.next += 1
        if endpoint == "boards":
            self.boards[self.next] = {
                "id": self.next,
                "name": data["name"],
                "hide_backlog_list": False,
                "lists": [],
            }
            return copy.deepcopy(self.boards[self.next])
        if endpoint == "labels":
            row = label(data["name"], self.next)
            self.labels.append(row)
            return copy.deepcopy(row)
        _, id, _ = endpoint.split("/")
        found = next(r for r in self.labels if r["id"] == data["label_id"])
        rows = self.boards[int(id)]["lists"]
        row = {"id": self.next, "position": len(rows), "label": dict(found)}
        if self.keep_lists:
            rows.append(row)
        return row

    def put(self, endpoint, data):
        self.calls.append(("PUT", endpoint, data))
        return {"iid": int(endpoint.split("/")[1])}

    def delete(self, endpoint):
        self.calls.append(("DELETE", endpoint))


def run(client, **kwargs):
    out = io.StringIO()
    with redirect_stdout(out):
        result = setup_board(client, **kwargs)
    return result, out.getvalue()


class SetupTests(unittest.TestCase):
    def created(self, client, id):
        posts = [c for c in client.writes() if c[1] == f"boards/{id}/lists"]
        ids = [c[2]["label_id"] for c in posts]
        by_id = {r["id"]: r["name"] for r in client.labels}
        return [by_id[i] for i in ids]

    def test_creates_board_labels_and_lists_in_order(self):
        client = Fake()
        id, out = run(client)
        writes = client.writes()
        self.assertEqual(writes[0], ("POST", "boards", {"name": TITLE}))
        made = [c[2] for c in writes if c[1] == "labels"]
        self.assertEqual([m["name"] for m in made], WANTED)
        self.assertTrue(all(m["color"].startswith("#") for m in made))
        self.assertEqual(self.created(client, id), WANTED)
        self.assertEqual(len(writes), 9)
        self.assertIn(f"Created GitLab board {TITLE} (#{id})", out)
        self.assertEqual(out.count("\n"), 1)
        self.assertNotIn("http", out)

    def test_creates_only_missing_labels(self):
        client = Fake(labels=["In Progress", "Ready for Testing", "bug"])
        id, _ = run(client)
        made = [c[2]["name"] for c in client.writes() if c[1] == "labels"]
        self.assertEqual(made, ["Backlog", "Code Review"])
        self.assertEqual(self.created(client, id), WANTED)
        self.assertEqual(
            [r["name"] for r in client.labels][:3],
            ["In Progress", "Ready for Testing", "bug"],
        )

    def test_shared_names_once_and_open_skipped(self):
        client = Fake()
        statuses = {"backlog": "Open", "review": "Review", "ready": "Review"}
        id, _ = run(client, statuses=statuses)
        made = [c[2]["name"] for c in client.writes() if c[1] == "labels"]
        self.assertEqual(made, ["In Progress", "Review"])
        self.assertEqual(self.created(client, id), ["In Progress", "Review"])

    def test_done_and_closed_get_no_list(self):
        client = Fake()
        id, _ = run(client, statuses={"done": "Shipped"})
        self.assertNotIn("Shipped", self.created(client, id))

    def test_case_clash_in_configured_names_refused_before_any_call(self):
        client = Fake()
        with self.assertRaisesRegex(RuntimeError, "differ only in case"):
            run(client, statuses={"progress": "Doing", "review": "doing"})
        self.assertEqual(client.calls, [])

    def test_comma_names_refused(self):
        client = Fake()
        with self.assertRaisesRegex(RuntimeError, "commas"):
            run(client, statuses={"progress": "Doing, now"})
        self.assertEqual(client.calls, [])

    def test_label_case_conflict_refused_before_writes(self):
        client = Fake(labels=["in progress"])
        with self.assertRaisesRegex(RuntimeError, "in progress and In Progress"):
            run(client)
        self.assertEqual(client.writes(), [])

    def test_case_variant_beside_exact_label_is_fine_but_not_beside_a_list(self):
        client = Fake(labels=["in progress", "In Progress"])
        id, _ = run(client)
        self.assertEqual(self.created(client, id), WANTED)
        client = Fake(
            boards=[board(6, TITLE, "backlog")], labels=["backlog", "Backlog"]
        )
        with self.assertRaisesRegex(RuntimeError, "backlog and Backlog"):
            run(client)
        self.assertEqual(client.writes(), [])

    def test_chooses_lowest_working_board_without_writes(self):
        client = Fake(
            boards=[
                board(9, "Team", "To Do", "Doing"),
                board(4, "Topics", "UX", "Backend"),
                board(7, "Flow", "Backlog", "In Review"),
            ]
        )
        id, out = run(client)
        self.assertEqual(id, 7)
        self.assertEqual(client.writes(), [])
        self.assertIn("Using GitLab board Flow (#7)", out)

    def test_adopts_board_by_id_without_writes(self):
        client = Fake(boards=[board(3, "Team", "Doing"), board(5, "Other")])
        id, out = run(client, board_id=5)
        self.assertEqual(id, 5)
        self.assertEqual(client.writes(), [])
        self.assertEqual(client.calls, [("GET", "boards/5")])
        self.assertIn("#5", out)

    def test_adopt_missing_board_refused(self):
        client = Fake(boards=[board(3, "Team", "Doing")])
        with self.assertRaisesRegex(RuntimeError, "board 8 was not found"):
            run(client, board_id=8)
        self.assertEqual(client.writes(), [])

    def test_board_id_must_be_positive_int(self):
        for bad in (0, -1, True, "3", 2.0):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                run(Fake(), board_id=bad)

    def test_duplicate_list_labels_refused(self):
        for kwargs in ({}, {"board_id": 3}):
            client = Fake(boards=[board(3, "Team", "Doing", "doing", "Review")])
            with self.subTest(kwargs=kwargs):
                with self.assertRaisesRegex(RuntimeError, "duplicate label lists"):
                    run(client, **kwargs)
                self.assertEqual(client.writes(), [])

    def test_completes_partial_own_board_in_order(self):
        client = Fake(
            boards=[board(6, TITLE, "Backlog")], labels=["Backlog", "Code Review"]
        )
        client.labels[0]["id"] = 1000
        id, out = run(client)
        self.assertEqual(id, 6)
        made = [c[2]["name"] for c in client.writes() if c[1] == "labels"]
        self.assertEqual(made, ["In Progress", "Ready for Testing"])
        self.assertEqual(self.created(client, 6), WANTED[1:])
        self.assertNotIn(("POST", "boards", {"name": TITLE}), client.writes())
        self.assertIn(f"Completed GitLab board {TITLE} (#6)", out)
        self.assertEqual(out.count("\n"), 1)

    def test_completes_working_own_board_and_adopted_own_board(self):
        for kwargs in ({}, {"board_id": 6}):
            client = Fake(
                boards=[board(6, TITLE, "Backlog", "In Progress")],
                labels=["Backlog", "In Progress"],
            )
            with self.subTest(kwargs=kwargs):
                run(client, **kwargs)
                self.assertEqual(self.created(client, 6), WANTED[2:])

    def test_complete_board_rerun_writes_nothing(self):
        client = Fake(boards=[board(6, TITLE, *WANTED)], labels=WANTED)
        id, out = run(client)
        self.assertEqual((id, client.writes()), (6, []))
        self.assertIn("Using GitLab board", out)

    def test_two_own_boards_refused(self):
        client = Fake(boards=[board(6, TITLE, "Backlog"), board(8, TITLE.lower())])
        with self.assertRaisesRegex(RuntimeError, "Multiple GitLab boards"):
            run(client)
        self.assertEqual(client.writes(), [])

    def test_unconfirmed_lists_refused(self):
        client = Fake(keep_lists=False)
        with self.assertRaisesRegex(RuntimeError, "label lists"):
            run(client)

    def test_unexpected_board_rows_refused(self):
        for boards in ([{"id": "x"}], [{"id": 1, "name": "A", "lists": "no"}]):
            client = Fake()
            client.pages = lambda endpoint, params=None, rows=boards: rows
            with self.subTest(boards=boards), self.assertRaises(RuntimeError):
                run(client)


class ColumnsTests(unittest.TestCase):
    def test_lists_then_open_then_closed(self):
        client = Fake(boards=[board(3, "Team", "Doing", "Review")])
        self.assertEqual(columns(client, 3), ["Doing", "Review", "Open", "Closed"])

    def test_hidden_open_and_position_order(self):
        row = board(3, "Team", "Doing", "Review", hide=True)
        row["lists"].reverse()
        row["lists"].append({"id": 9, "position": 5, "label": None})
        client = Fake(boards=[row])
        self.assertEqual(columns(client, 3), ["Doing", "Review", "Closed"])


def issue(*labels, state="open", number=7):
    return {"number": number, "state": state, "labels": list(labels)}


class BoardTests(unittest.TestCase):
    def loaded(self, *lists, statuses=None):
        self.client = Fake(boards=[board(3, TITLE, *lists)])
        result = Board(self.client, 3, statuses=statuses)
        result.load()
        return result

    def default(self):
        return self.loaded(*WANTED, "Blocked")

    def test_load_reads_lists_in_position_order(self):
        row = board(3, TITLE, *WANTED)
        row["lists"].reverse()
        result = Board(Fake(boards=[row]), 3)
        self.assertEqual(result.load(), WANTED)

    def test_load_names_missing_lists_without_writes(self):
        client = Fake(boards=[board(3, TITLE, "Backlog", "Code Review")])
        with self.assertRaisesRegex(RuntimeError, "In Progress, Ready for Testing"):
            Board(client, 3).load()
        self.assertEqual(client.writes(), [])

    def test_open_and_done_need_no_list(self):
        statuses = {"backlog": "Open", "done": "Closed"}
        self.loaded(
            "In Progress", "Code Review", "Ready for Testing", statuses=statuses
        )

    def test_load_refuses_duplicates_and_missing_board(self):
        with self.assertRaisesRegex(RuntimeError, "duplicate"):
            self.loaded(*WANTED, "backlog")
        with self.assertRaisesRegex(RuntimeError, "not found"):
            Board(Fake(), 3).load()

    def test_use_before_load_refused(self):
        with self.assertRaises(RuntimeError):
            Board(Fake(), 3).status(issue())

    def test_status(self):
        b = self.default()
        self.assertEqual(b.status(issue(state="closed")), "Done")
        self.assertEqual(b.status(issue("Blocked", state="closed")), "Done")
        self.assertEqual(b.status(issue("Code Review", state="closed")), "Code Review")
        self.assertEqual(b.status(issue("In Progress", "bug")), "In Progress")
        self.assertEqual(b.status(issue("Code Review", "Backlog")), "Code Review")
        self.assertEqual(b.status(issue("bug")), "")
        self.assertEqual(b.status(issue("Blocked")), "")

    def test_status_never_done_for_open_issue(self):
        b = self.loaded(*WANTED, "Done")
        self.assertEqual(b.status(issue("Done")), "")
        self.assertEqual(b.status(issue("Done", "Backlog")), "Backlog")

    def test_status_open_mapping(self):
        b = self.loaded(
            "In Progress",
            "Code Review",
            "Ready for Testing",
            statuses={"backlog": "Open"},
        )
        self.assertEqual(b.status(issue()), "Open")
        self.assertEqual(b.status(issue("Code Review")), "Code Review")

    def test_status_shared_name_takes_highest_stage(self):
        b = self.loaded(
            "Backlog",
            "Doing",
            statuses={"progress": "Doing", "review": "Doing", "ready": "Doing"},
        )
        self.assertEqual(b.status(issue("Backlog", "Doing")), "Doing")

    def test_held(self):
        b = self.default()
        self.assertTrue(b.held(issue("Blocked")))
        self.assertTrue(b.held(issue("Blocked", "In Progress")))
        self.assertFalse(b.held(issue("Blocked", state="closed")))
        self.assertFalse(b.held(issue("bug", "In Progress")))
        self.assertFalse(b.held(issue()))

    def test_ensure_adds_default_only_without_list_label(self):
        b = self.default()
        fresh = issue("speckit")
        b.ensure(fresh, "Backlog")
        self.assertEqual(
            self.client.writes(), [("PUT", "issues/7", {"add_labels": "Backlog"})]
        )
        self.assertEqual(fresh["labels"], ["speckit", "Backlog"])
        for kept in (issue("Blocked"), issue("Code Review"), issue(state="closed")):
            b.ensure(kept, "Backlog")
        self.assertEqual(len(self.client.writes()), 1)

    def test_ensure_open_default_adds_nothing(self):
        b = self.loaded(
            "In Progress",
            "Code Review",
            "Ready for Testing",
            statuses={"backlog": "Open"},
        )
        b.ensure(issue(), "Open")
        self.assertEqual(self.client.writes(), [])

    def test_move_swaps_labels_in_one_put(self):
        b = self.default()
        row = issue("speckit", "Backlog", "Code Review", "Blocked")
        self.assertTrue(b.move(row, "In Progress"))
        self.assertEqual(
            self.client.writes(),
            [
                (
                    "PUT",
                    "issues/7",
                    {
                        "add_labels": "In Progress",
                        "remove_labels": "Backlog,Code Review",
                    },
                )
            ],
        )
        self.assertEqual(row["labels"], ["speckit", "Blocked", "In Progress"])

    def test_move_already_correct_is_noop(self):
        b = self.default()
        self.assertFalse(b.move(issue("In Progress", "bug"), "In Progress"))
        self.assertFalse(b.move(issue(state="closed"), "Done"))
        self.assertEqual(self.client.writes(), [])

    def test_move_to_open_removes_status_labels(self):
        b = self.loaded(
            "In Progress",
            "Code Review",
            "Ready for Testing",
            statuses={"backlog": "Open"},
        )
        row = issue("Code Review", "Open")
        b.move(row, "Open")
        self.assertEqual(
            self.client.writes(),
            [("PUT", "issues/7", {"remove_labels": "Code Review"})],
        )
        self.assertEqual(row["labels"], ["Open"])

    def test_move_to_done_closes(self):
        b = self.default()
        row = issue("Ready for Testing", "Blocked")
        b.move(row, "Done")
        self.assertEqual(
            self.client.writes(),
            [
                (
                    "PUT",
                    "issues/7",
                    {"state_event": "close", "remove_labels": "Ready for Testing"},
                )
            ],
        )
        self.assertEqual((row["state"], row["labels"]), ("closed", ["Blocked"]))

    def test_move_to_real_done_list_adds_label(self):
        b = self.loaded(*WANTED, "Done")
        row = issue("Code Review")
        b.move(row, "Done")
        self.assertEqual(
            self.client.writes(),
            [
                (
                    "PUT",
                    "issues/7",
                    {
                        "state_event": "close",
                        "add_labels": "Done",
                        "remove_labels": "Code Review",
                    },
                )
            ],
        )
        closed = issue(state="closed")
        b.move(closed, "Done")
        self.assertEqual(
            self.client.writes()[-1], ("PUT", "issues/7", {"add_labels": "Done"})
        )

    def test_closed_issue_moves_only_when_reopened(self):
        b = self.default()
        row = issue("Code Review", state="closed")
        self.assertFalse(b.move(row, "In Progress"))
        self.assertEqual(self.client.writes(), [])
        b.move(row, "In Progress", reopen=True)
        self.assertEqual(
            self.client.writes(),
            [
                (
                    "PUT",
                    "issues/7",
                    {
                        "state_event": "reopen",
                        "add_labels": "In Progress",
                        "remove_labels": "Code Review",
                    },
                )
            ],
        )
        self.assertEqual((row["state"], row["labels"]), ("open", ["In Progress"]))

    def test_rejects_unknown_names_and_bad_issues(self):
        b = self.default()
        with self.assertRaises(ValueError):
            b.move(issue(), "Blocked")
        with self.assertRaises(ValueError):
            b.ensure(issue(), "Done")
        for bad in (
            {"number": 0, "state": "open", "labels": []},
            {"number": 1, "state": "opened", "labels": []},
            {"number": 1, "state": "open", "labels": "x"},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                b.status(bad)
        self.assertEqual(self.client.writes(), [])

    def test_unconfirmed_update_refused(self):
        b = self.default()
        self.client.put = lambda endpoint, data: {}
        with self.assertRaisesRegex(RuntimeError, "confirm"):
            b.move(issue(), "In Progress")


if __name__ == "__main__":
    unittest.main()
