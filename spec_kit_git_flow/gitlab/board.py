"""A GitLab issue board whose label lists are statuses and Closed is done."""

from ..stages import BACKLOG, DONE, PROGRESS, RANK, READY, REVIEW, names
from ..workflow import working

TITLE = "Spec Kit Git Flow"
OPEN = "Open"
CLOSED = "Closed"
_LISTED = (BACKLOG, PROGRESS, REVIEW, READY)
_STYLES = {
    BACKLOG: ("#737278", "Not started"),
    PROGRESS: ("#ed9121", "Implementation underway"),
    REVIEW: ("#6f42c1", "Merge request ready for review"),
    READY: ("#428bca", "Ready to verify"),
}
_UNEXPECTED = "GitLab returned an unexpected board"


def _not_found(exc):
    return any(cls.__name__ == "NotFound" for cls in type(exc).__mro__)


def _mapping(statuses):
    mapping = names(statuses)
    folded = {}
    for name in dict.fromkeys(mapping.values()):
        if "," in name:
            raise RuntimeError(f"GitLab labels cannot contain commas: {name}")
        folded.setdefault(name.casefold(), []).append(name)
    clashes = [", ".join(group) for group in folded.values() if len(group) > 1]
    if clashes:
        raise RuntimeError(
            f"Configured statuses differ only in case: {'; '.join(clashes)}"
        )
    return mapping


def _board_id(board_id):
    if type(board_id) is not int or board_id <= 0:
        raise ValueError("GitLab board ID must be a positive integer")
    return board_id


def _position(row):
    return row["position"] if type(row.get("position")) is int else 1 << 31


def _board(value, board_id=None):
    if not isinstance(value, dict) or type(value.get("id")) is not int:
        raise RuntimeError(_UNEXPECTED)
    if board_id is not None and value["id"] != board_id:
        raise RuntimeError(_UNEXPECTED)
    rows = value.get("lists") or []
    if (
        not isinstance(value.get("name"), str)
        or not isinstance(rows, list)
        or not all(isinstance(row, dict) for row in rows)
    ):
        raise RuntimeError(_UNEXPECTED)
    lists = []
    for row in sorted(rows, key=_position):
        label = row.get("label")
        if label is None:
            continue
        name = label.get("name") if isinstance(label, dict) else None
        if not isinstance(name, str) or not name.strip():
            raise RuntimeError("GitLab returned a board list without a label name")
        lists.append(name)
    return {
        "id": value["id"],
        "name": value["name"],
        "lists": lists,
        "open": value.get("hide_backlog_list") is not True,
    }


def _unique(board):
    seen = {}
    for name in board["lists"]:
        seen.setdefault(name.casefold(), []).append(name)
    repeated = [", ".join(group) for group in seen.values() if len(group) > 1]
    if repeated:
        raise RuntimeError(
            f"GitLab board {board['name']} has duplicate label lists: "
            f"{'; '.join(repeated)}; rename them so each list has its own label"
        )
    return board


def _read(client, board_id):
    try:
        value = client.get(f"boards/{_board_id(board_id)}")
    except RuntimeError as exc:
        if _not_found(exc):
            raise RuntimeError(
                f"GitLab board {board_id} was not found in this project"
            ) from None
        raise
    return _unique(_board(value, board_id))


def columns(client, board_id: int) -> list[str]:
    """Return the board's label lists by position, then Open unless hidden, then Closed."""
    board = _read(client, board_id)
    shown = [OPEN] if board["lists"] and board["open"] else []
    return [*board["lists"], *shown, CLOSED]


def _choose(client):
    boards = sorted(
        (_board(row) for row in client.pages("boards")), key=lambda b: b["id"]
    )
    for board in boards:
        if working(board["lists"]):
            return board
    own = [b for b in boards if b["name"].casefold() == TITLE.casefold()]
    if len(own) > 1:
        raise RuntimeError(f"Multiple GitLab boards named {TITLE}; refusing to choose")
    return own[0] if own else None


def _labels(client, wanted, lists):
    found = {}
    for row in client.pages("labels"):
        name = row.get("name") if isinstance(row, dict) else None
        if not isinstance(name, str) or type(row.get("id")) is not int:
            raise RuntimeError("GitLab returned an unexpected label")
        found.setdefault(name, row["id"])
    conflicts = []
    for name in wanted:
        others = [*lists, *([] if name in found else found)]
        for other in others:
            if other != name and other.casefold() == name.casefold():
                conflicts.append(f"{other} and {name}")
                break
    if conflicts:
        raise RuntimeError(
            f"GitLab labels differ only in case from configured statuses: "
            f"{'; '.join(conflicts)}; rename one or configure the existing name"
        )
    return found


def _complete(client, board, wanted, found):
    added_labels, added_lists = [], []
    for name, stage in wanted.items():
        if name not in found:
            color, description = _STYLES[stage]
            row = client.post(
                "labels", {"name": name, "color": color, "description": description}
            )
            if not isinstance(row, dict) or type(row.get("id")) is not int:
                raise RuntimeError("GitLab did not return the created label")
            found[name] = row["id"]
            added_labels.append(name)
        if name not in board["lists"]:
            client.post(f"boards/{board['id']}/lists", {"label_id": found[name]})
            added_lists.append(name)
    return added_labels, added_lists


def setup_board(client, statuses=None, board_id=None) -> int:
    """Adopt, choose or create the board, completing only the Spec Kit Git Flow board."""
    mapping = _mapping(statuses)
    wanted = {}
    for stage in _LISTED:
        if mapping[stage] != OPEN:
            wanted.setdefault(mapping[stage], stage)
    if board_id is not None:
        board = _read(client, board_id)
    else:
        board = _choose(client)
        if board is not None:
            _unique(board)
    if board is not None and board["name"].casefold() != TITLE.casefold():
        print(f"Using GitLab board {board['name']} (#{board['id']})")
        return board["id"]
    found = _labels(client, wanted, board["lists"] if board else [])
    created = board is None
    if created:
        board = _board(client.post("boards", {"name": TITLE}))
    added_labels, added_lists = _complete(client, board, wanted, found)
    if added_lists:
        lists = _read(client, board["id"])["lists"]
        if any(name not in lists for name in wanted):
            raise RuntimeError(
                f"Check GitLab board {board['name']} (#{board['id']}) label lists; "
                "refusing to continue"
            )
    parts = [f"added label lists {', '.join(added_lists)}"] if added_lists else []
    if added_labels:
        parts.append(f"created labels {', '.join(added_labels)}")
    where = f"GitLab board {board['name']} (#{board['id']})"
    if created:
        print(f"Created {where}: {'; '.join(parts) or 'no label lists'}")
    elif parts:
        print(f"Completed {where}: {'; '.join(parts)}")
    else:
        print(f"Using {where}")
    return board["id"]


def _issue(issue):
    number = issue.get("number") if isinstance(issue, dict) else None
    labels = issue.get("labels") if isinstance(issue, dict) else None
    if (
        type(number) is not int
        or number <= 0
        or issue.get("state") not in ("open", "closed")
        or not isinstance(labels, list)
        or not all(isinstance(name, str) for name in labels)
    ):
        raise ValueError("Expected a GitLab issue with number, state and labels")
    return number, issue["state"], labels


class Board:
    """Statuses are exclusive label lists; Open is no status label; done is closed."""

    def __init__(self, client, board_id: int, statuses=None):
        self.client = client
        self.id = _board_id(board_id)
        self._mapping = _mapping(statuses)
        self._done = self._mapping[DONE]
        self._names = tuple(dict.fromkeys(self._mapping.values()))
        self.lists = None

    def load(self) -> list[str]:
        """Read the label lists and require one for each mapped name but Open and done."""
        lists = _read(self.client, self.id)["lists"]
        missing = [
            name
            for name in self._names
            if name not in (OPEN, self._done) and name not in lists
        ]
        if missing:
            raise RuntimeError(
                f"GitLab board {self.id} has no label list for: {', '.join(missing)}"
            )
        self.lists = lists
        return lists

    def _loaded(self):
        if self.lists is None:
            raise RuntimeError("Load the GitLab board first")

    def _known(self, name):
        if name not in self._names:
            raise ValueError(f"Unknown status: {name}")

    def _rank(self, name):
        return max(
            (
                RANK[stage]
                for stage, value in self._mapping.items()
                if value == name and stage != DONE
            ),
            default=-1,
        )

    def _labels(self):
        return [name for name in self._names if name != OPEN and name in self.lists]

    def status(self, issue) -> str:
        """Return the highest status label, else done for closed issues, Open or ""."""
        self._loaded()
        _, state, labels = _issue(issue)
        carried = [
            name for name in self._labels() if name != self._done and name in labels
        ]
        if carried:
            return max(carried, key=self._rank)
        if state == "closed":
            return self._done
        return OPEN if self._rank(OPEN) >= 0 else ""

    def held(self, issue) -> bool:
        """Return whether an open issue carries a board list label outside the mapping."""
        self._loaded()
        _, state, labels = _issue(issue)
        return state == "open" and any(
            name in self.lists and name not in self._names for name in labels
        )

    def ensure(self, issue, default: str) -> bool:
        """Add the default label to an open issue that has no board list label."""
        self._loaded()
        self._known(default)
        if default == self._done:
            raise ValueError("The done status closes the issue; use move")
        number, state, labels = _issue(issue)
        if (
            state == "closed"
            or default == OPEN
            or any(name in self.lists for name in labels)
        ):
            return False
        return self._write(issue, number, {"add_labels": default}, [default], [])

    def move(self, issue, name: str, *, reopen: bool = False) -> bool:
        """Make name the only status label; done closes, a closed issue reopens only if asked."""
        self._loaded()
        self._known(name)
        number, state, labels = _issue(issue)
        data = {}
        if name == self._done:
            if state == "open":
                data["state_event"] = "close"
            real = name in self.lists
        else:
            if state == "closed":
                if not reopen:
                    return False
                data["state_event"] = "reopen"
            real = name != OPEN
        add = [name] if real and name not in labels else []
        remove = [
            label for label in self._labels() if label != name and label in labels
        ]
        if add:
            data["add_labels"] = name
        if remove:
            data["remove_labels"] = ",".join(remove)
        if not data:
            return False
        return self._write(issue, number, data, add, remove)

    def _write(self, issue, number, data, add, remove):
        reply = self.client.put(f"issues/{number}", data)
        if not isinstance(reply, dict) or reply.get("iid") != number:
            raise RuntimeError("GitLab did not confirm the issue update")
        issue["labels"] = [n for n in issue["labels"] if n not in remove] + add
        event = data.get("state_event")
        if event:
            issue["state"] = "closed" if event == "close" else "open"
        return True
