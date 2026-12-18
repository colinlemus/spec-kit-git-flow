STATUSES = ("Backlog", "In Progress", "Code Review", "Ready for Testing", "Done")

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
          id
          content { ... on Issue { id } }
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
      id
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


def _item_status(item):
    return item["id"], (item.get("fieldValueByName") or {}).get("optionId")


class Board:
    def __init__(self, client, number: int):
        if type(number) is not int or number <= 0:
            raise ValueError("Project number must be a positive integer")
        self.client = client
        self.items = {}
        after = None
        while True:
            data = client.graphql(
                _PROJECT, login=client.owner, number=number, after=after
            )
            project = (data.get("user") or {}).get("projectV2")
            if (
                not project
                or project.get("public") is not False
                or project.get("closed") is not False
            ):
                raise RuntimeError(
                    f"Expected an accessible, private, open project #{number}"
                )
            if after is None:
                self.project = project["id"]
                field = project.get("field") or {}
                self.options = {
                    o["name"]: o["id"]
                    for o in field.get("options", [])
                    if o["name"] in STATUSES
                }
                missing = [name for name in STATUSES if not self.options.get(name)]
                if missing:
                    raise RuntimeError(
                        f"Missing project Status options: {', '.join(missing)}"
                    )
                self.field = field["id"]
            items = project["items"]
            for item in items["nodes"]:
                issue = ((item or {}).get("content") or {}).get("id")
                if issue:
                    self.items[issue] = _item_status(item)
            info = items["pageInfo"]
            if not info["hasNextPage"]:
                break
            if not info["endCursor"] or info["endCursor"] == after:
                raise RuntimeError("Project item pagination did not advance")
            after = info["endCursor"]

    def ensure_item(self, issue_node_id: str, default_status: str) -> None:
        self._apply(issue_node_id, default_status, preserve=True)

    def set_status(self, issue_node_id: str, status: str) -> None:
        self._apply(issue_node_id, status, preserve=False)

    def _apply(self, issue: str, status: str, *, preserve: bool) -> None:
        if not isinstance(issue, str) or not issue.strip():
            raise ValueError("Issue node ID required")
        if status not in STATUSES:
            raise ValueError(f"Unknown project status: {status}")
        if issue not in self.items:
            data = self.client.graphql(_ADD, project=self.project, content=issue)
            item = (data.get("addProjectV2ItemById") or {}).get("item")
            if not item:
                raise RuntimeError("GitHub did not return the added project item")
            self.items[issue] = _item_status(item)
        item_id, current = self.items[issue]
        target = self.options[status]
        if current == target or (preserve and current in self.options.values()):
            return
        data = self.client.graphql(
            _UPDATE, project=self.project, item=item_id, field=self.field, option=target
        )
        updated = (data.get("updateProjectV2ItemFieldValue") or {}).get("projectV2Item")
        if not updated or updated["id"] != item_id:
            raise RuntimeError("GitHub did not confirm the project status update")
        self.items[issue] = item_id, target
