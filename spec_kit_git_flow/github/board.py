from ..stages import DEFAULTS, names

STATUSES = tuple(DEFAULTS.values())

_PROJECT = """query($login: String!, $number: Int!, $after: String) {
  user(login: $login) {
    projectV2(number: $number) {
      id public closed
      field(name: "Status") {
        ... on ProjectV2SingleSelectField { id options { id name } }
      }
      items(first: 100, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id isArchived
          content { ... on Issue { id } }
          fieldValueByName(name: "Status") {
            ... on ProjectV2ItemFieldSingleSelectValue { optionId }
          }
        }
      }
    }
  }
}"""

_OPTIONS = """query($login: String!, $number: Int!) {
  user(login: $login) {
    projectV2(number: $number) {
      public closed
      field(name: "Status") {
        ... on ProjectV2SingleSelectField { options { name } }
      }
    }
  }
}"""

_MEMBERSHIPS = """query($issue: ID!, $after: String) {
  node(id: $issue) {
    ... on Issue {
      id
      projectItems(first: 100, includeArchived: true, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id isArchived
          project { id }
          fieldValueByName(name: "Status") {
            ... on ProjectV2ItemFieldSingleSelectValue { optionId }
          }
        }
      }
    }
  }
}"""

_ADD = """mutation($project: ID!, $content: ID!) {
  addProjectV2ItemById(input: {projectId: $project, contentId: $content}) {
    item {
      id isArchived
      fieldValueByName(name: "Status") {
        ... on ProjectV2ItemFieldSingleSelectValue { optionId }
      }
    }
  }
}"""

_UPDATE = """mutation($project: ID!, $item: ID!, $field: ID!, $option: String!) {
  updateProjectV2ItemFieldValue(input: {
    projectId: $project, itemId: $item, fieldId: $field,
    value: {singleSelectOptionId: $option}
  }) { projectV2Item { id } }
}"""


def _node_id(node):
    value = node.get("id") if isinstance(node, dict) else None
    if not isinstance(value, str) or not value.strip():
        raise RuntimeError("GitHub did not return an accessible node ID")
    return value


def _item_status(item):
    item_id = _node_id(item)
    archived = item.get("isArchived")
    if type(archived) is not bool:
        raise RuntimeError("GitHub did not say whether the project item is archived")
    value = item.get("fieldValueByName")
    if value is None and "fieldValueByName" in item:
        return item_id, None, archived
    option = value.get("optionId") if isinstance(value, dict) else None
    if not isinstance(option, str) or not option.strip():
        raise RuntimeError("GitHub did not return a valid project item status")
    return item_id, option, archived


def unique_options(options):
    """Return option names in board order; refuse names that differ only in case."""
    seen = {}
    for option in options:
        name = option.get("name") if isinstance(option, dict) else None
        if not isinstance(name, str) or not name.strip():
            raise RuntimeError("GitHub returned a Status option without a name")
        seen.setdefault(name.casefold(), []).append(name)
    repeated = [names[0] for names in seen.values() if len(names) > 1]
    if repeated:
        raise RuntimeError(
            f"Project Status has duplicate options: {', '.join(repeated)}; "
            "rename them so each column has its own name"
        )
    return [names[0] for names in seen.values()]


def _page(connection, seen):
    if not isinstance(connection, dict):
        connection = {}
    nodes = connection.get("nodes")
    info = connection.get("pageInfo")
    if (
        not isinstance(nodes, (list, tuple))
        or not isinstance(info, dict)
        or type(info.get("hasNextPage")) is not bool
    ):
        raise RuntimeError("Invalid project item page")
    if not info["hasNextPage"]:
        return nodes, None
    cursor = info.get("endCursor")
    if not isinstance(cursor, str) or not cursor.strip() or cursor in seen:
        raise RuntimeError("Project item pagination did not advance")
    seen.add(cursor)
    return nodes, cursor


def _private(project, number):
    if (
        not project
        or project.get("public") is not False
        or project.get("closed") is not False
    ):
        raise RuntimeError(f"Expected an accessible, private, open project #{number}")
    return project


def status_options(client, number: int) -> list[str]:
    """Return the Status option names of the owner's private project in board order."""
    data = client.graphql(_OPTIONS, login=client.owner, number=number)
    project = _private((data.get("user") or {}).get("projectV2"), number)
    return unique_options((project.get("field") or {}).get("options") or [])


class Board:
    """Lifecycle mode loads one page; an issue not loaded is looked up before adding."""

    def __init__(self, client, number: int, *, lifecycle: bool = False, statuses=None):
        if type(number) is not int or number <= 0:
            raise ValueError("Project number must be a positive integer")
        self.client = client
        self._number = number
        self._names = tuple(dict.fromkeys(names(statuses).values()))
        self.items = {}
        self._after = self._load_page(None, set())
        if not lifecycle:
            self.load_remaining()

    def load_remaining(self) -> None:
        """Finish the project scan before bulk sync starts writing."""
        seen = {self._after}
        while self._after is not None:
            self._after = self._load_page(self._after, seen)

    def _load_page(self, after, seen):
        data = self.client.graphql(
            _PROJECT, login=self.client.owner, number=self._number, after=after
        )
        project = _private((data.get("user") or {}).get("projectV2"), self._number)
        project_id = _node_id(project)
        field = project.get("field") or {}
        found = field.get("options", [])
        unique_options(found)
        labels = {_node_id(o): o["name"] for o in found}
        options = {name: key for key, name in labels.items() if name in self._names}
        missing = [name for name in self._names if name not in options]
        if missing:
            raise RuntimeError(f"Missing project Status options: {', '.join(missing)}")
        identity = project_id, _node_id(field), options, labels
        if after is None:
            self.project, self.field, self.options, self._labels = identity
        elif (self.project, self.field, self.options, self._labels) != identity:
            raise RuntimeError("Project or Status field changed during pagination")
        nodes, cursor = _page(project.get("items"), seen)
        for item in nodes:
            content = (item or {}).get("content") or {}
            if "id" in content:
                self.items[_node_id(content)] = _item_status(item)
        return cursor

    def load_item(self, issue_node_id: str) -> None:
        if not isinstance(issue_node_id, str) or not issue_node_id.strip():
            raise ValueError("Issue node ID required; run full sync")
        if issue_node_id not in self.items:
            self._load_membership(issue_node_id)
        if issue_node_id not in self.items:
            raise ValueError(f"No card in project #{self._number}; run full sync")

    def _load_membership(self, issue):
        after = None
        seen = set()
        while True:
            data = self.client.graphql(_MEMBERSHIPS, issue=issue, after=after)
            node = data.get("node")
            if _node_id(node) != issue:
                raise RuntimeError("GitHub returned a different issue")
            nodes, after = _page(node.get("projectItems"), seen)
            for item in nodes:
                project = item.get("project") if isinstance(item, dict) else None
                if _node_id(project) == self.project:
                    self.items[issue] = _item_status(item)
                    return
            if after is None:
                return

    def status(self, issue_node_id: str) -> str | None:
        """Return a live card's Status option name, "" without one, else None.

        None means the card is not loaded or is archived.
        """
        card = self.items.get(issue_node_id)
        if card is None or card[2]:
            return None
        return self._labels.get(card[1], "")

    def held(self, issue_node_id: str) -> bool:
        """Return whether a person parked the card: archived or outside the mapping."""
        card = self.items.get(issue_node_id)
        if card is None:
            return False
        _, option, archived = card
        return archived or (
            option in self._labels and option not in self.options.values()
        )

    def ensure_item(self, issue_node_id: str, default_status: str) -> None:
        """Add the issue once; only a card without a Status gets the default."""
        self._apply(issue_node_id, default_status, preserve=True)

    def set_status(self, issue_node_id: str, status: str) -> None:
        """Move a live card to status; archived cards are never moved."""
        self._apply(issue_node_id, status, preserve=False)

    def _apply(self, issue: str, status: str, *, preserve: bool) -> None:
        if not isinstance(issue, str) or not issue.strip():
            raise ValueError("Issue node ID required")
        if status not in self._names:
            raise ValueError(f"Unknown project status: {status}")
        if issue not in self.items:
            self._load_membership(issue)
        added = issue not in self.items
        if added:
            data = self.client.graphql(_ADD, project=self.project, content=issue)
            item = (data.get("addProjectV2ItemById") or {}).get("item")
            if not item:
                raise RuntimeError("GitHub did not return the added project item")
            self.items[issue] = _item_status(item)
        item_id, current, archived = self.items[issue]
        target = self.options[status]
        if archived or current == target:
            return
        mapped = current in self.options.values()
        if preserve and current in self._labels and (mapped or not added):
            return
        data = self.client.graphql(
            _UPDATE, project=self.project, item=item_id, field=self.field, option=target
        )
        updated = (data.get("updateProjectV2ItemFieldValue") or {}).get("projectV2Item")
        if not updated or updated["id"] != item_id:
            raise RuntimeError("GitHub did not confirm the project status update")
        self.items[issue] = item_id, target, False
