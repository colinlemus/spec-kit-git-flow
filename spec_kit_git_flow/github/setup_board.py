import argparse

from ..stages import names
from .client import Client

_PROJECTS = """query($login: String!, $name: String!, $after: String) {
  repository(owner: $login, name: $name) { id owner { id } }
  user(login: $login) {
    id
    projectsV2(first: 100, after: $after) {
      nodes { id title }
      pageInfo { hasNextPage endCursor }
    }
  }
}"""

_CREATE = """mutation($owner: ID!, $repo: ID!, $title: String!) {
  createProjectV2(input: {ownerId: $owner, repositoryId: $repo, title: $title}) {
    projectV2 {
      id public closed
      field(name: "Status") {
        ... on ProjectV2SingleSelectField { id options { id name } }
      }
    }
  }
}"""

_STATUS = """mutation($field: ID!, $options: [ProjectV2SingleSelectFieldOptionInput!]!) {
  updateProjectV2Field(input: {fieldId: $field, singleSelectOptions: $options}) { __typename }
}"""

_VIEW = """mutation($project: ID!) {
  createProjectV2View(input: {projectId: $project, name: "Tasks", layout: BOARD_LAYOUT}) { __typename }
}"""

_CHECK = """query($project: ID!) {
  node(id: $project) {
    ... on ProjectV2 {
      title number public closed
      field(name: "Status") {
        ... on ProjectV2SingleSelectField { options { name } }
      }
      repositories(first: 100) { nodes { id } }
      views(first: 100) { nodes { layout } }
    }
  }
}"""

_STYLES = (
    ("GRAY", "Not started"),
    ("YELLOW", "Implementation underway"),
    ("PURPLE", "Pull request ready for review"),
    ("BLUE", "Ready to verify"),
    ("GREEN", "Completed"),
)


def _private_project(project):
    if (
        not project
        or project.get("public") is not False
        or project.get("closed") is not False
    ):
        raise RuntimeError("Expected a private, open GitHub project")
    return project


def _create(client, owner, repo, title, wanted):
    data = client.graphql(_CREATE, owner=owner, repo=repo, title=title)
    project = _private_project((data.get("createProjectV2") or {}).get("projectV2"))
    field = project.get("field")
    if not field:
        raise RuntimeError("New project has no single-select Status field")
    existing = {o["name"].casefold(): o["id"] for o in field["options"]}
    styles = {}
    for name, style in zip(wanted, _STYLES, strict=True):
        styles.setdefault(name, style)
    options = []
    for name, (color, description) in styles.items():
        option = {"name": name, "color": color, "description": description}
        if name.casefold() in existing:
            option["id"] = existing[name.casefold()]
        options.append(option)
    client.graphql(_STATUS, field=field["id"], options=options)
    client.graphql(_VIEW, project=project["id"])
    return project["id"]


def setup_board(client: Client, statuses=None) -> int:
    """Create or verify the titled board with an option for each configured name."""
    wanted = tuple(names(statuses).values())
    title = f"{client.name.upper()} · Spec Kit Git Flow"
    titles = {
        name.casefold()
        for name in (
            title,
            f"{client.name.upper()} · Spec Kit GitHub Flow",
            f"{client.name} Spec Tasks",
        )
    }
    matches = []
    after = None
    while True:
        data = client.graphql(
            _PROJECTS, login=client.owner, name=client.name, after=after
        )
        user, repo = data.get("user"), data.get("repository")
        if not user or not repo or repo["owner"]["id"] != user["id"]:
            raise RuntimeError("Expected an accessible user-owned repository")
        projects = user["projectsV2"]
        matches.extend(
            p["id"] for p in projects["nodes"] if p["title"].casefold() in titles
        )
        info = projects["pageInfo"]
        if not info["hasNextPage"]:
            break
        if not info["endCursor"] or info["endCursor"] == after:
            raise RuntimeError("Project pagination did not advance")
        after = info["endCursor"]
    if len(matches) > 1:
        raise RuntimeError(f"Multiple projects named {title}; refusing to choose")
    project_id = (
        matches[0]
        if matches
        else _create(client, user["id"], repo["id"], title, wanted)
    )
    project = _private_project(client.graphql(_CHECK, project=project_id).get("node"))
    options = (project.get("field") or {}).get("options", [])
    if (
        project["title"].casefold() not in titles
        or not set(wanted).issubset(o["name"] for o in options)
        or not any(r["id"] == repo["id"] for r in project["repositories"]["nodes"])
        or not any(v["layout"] == "BOARD_LAYOUT" for v in project["views"]["nodes"])
    ):
        raise RuntimeError(
            f"Check {title} repository link, statuses and board view; refusing to overwrite"
        )
    return project["number"]


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Create or verify a private Spec Kit Git Flow board"
    )
    parser.add_argument("repository", metavar="owner/repo")
    args = parser.parse_args(argv)
    try:
        client = Client(args.repository)
        number = setup_board(client)
    except (ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    print(
        f"Project #{number}: https://github.com/users/{client.owner}/projects/{number}"
    )


if __name__ == "__main__":
    main()
