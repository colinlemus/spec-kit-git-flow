import argparse

from ..stages import names
from .board import unique_options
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
        ... on ProjectV2SingleSelectField {
          id options { id name color description }
        }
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


def _check(client, project_id):
    return _private_project(client.graphql(_CHECK, project=project_id).get("node"))


def _styles(wanted):
    styles = {}
    for name, style in zip(wanted, _STYLES, strict=True):
        styles.setdefault(name, style)
    return styles


def _create(client, owner, repo, title, wanted):
    data = client.graphql(_CREATE, owner=owner, repo=repo, title=title)
    project = _private_project((data.get("createProjectV2") or {}).get("projectV2"))
    field = project.get("field")
    if not field:
        raise RuntimeError("New project has no single-select Status field")
    existing = {o["name"].casefold(): o["id"] for o in field["options"]}
    options = []
    for name, (color, description) in _styles(wanted).items():
        option = {"name": name, "color": color, "description": description}
        if name.casefold() in existing:
            option["id"] = existing[name.casefold()]
        options.append(option)
    client.graphql(_STATUS, field=field["id"], options=options)
    client.graphql(_VIEW, project=project["id"])
    return project["id"]


def _kept(option, name):
    key = option.get("id")
    if not isinstance(key, str) or not key.strip():
        raise RuntimeError("GitHub did not return a Status option ID")
    color, description = option.get("color"), option.get("description")
    return {
        "id": key,
        "name": name,
        "color": color if isinstance(color, str) and color else "GRAY",
        "description": description if isinstance(description, str) else "",
    }


def _complete(client, project_id, project, title, repo, wanted):
    """Add the Status options and board view a partly created board lacks."""
    if not any(r["id"] == repo for r in project["repositories"]["nodes"]):
        raise RuntimeError(
            f"{title} is not linked to {client.repo}; refusing to overwrite"
        )
    field = project.get("field") or {}
    if not field.get("id"):
        raise RuntimeError(
            f"{title} has no single-select Status field; refusing to overwrite"
        )
    unique_options(field.get("options") or [])
    left = {o["name"].casefold(): o for o in field.get("options") or []}
    options, added, renamed = [], [], []
    for name, (color, description) in _styles(wanted).items():
        old = left.pop(name.casefold(), None)
        if old is None:
            added.append(name)
            options.append({"name": name, "color": color, "description": description})
            continue
        if old["name"] != name:
            renamed.append(f"{old['name']} to {name}")
        options.append(_kept(old, name))
    options.extend(_kept(o, o["name"]) for o in left.values())
    done = []
    if added or renamed:
        client.graphql(_STATUS, field=field["id"], options=options)
        if added:
            done.append(f"added Status options {', '.join(added)}")
        if renamed:
            done.append(f"renamed {', '.join(renamed)}")
    if not any(v["layout"] == "BOARD_LAYOUT" for v in project["views"]["nodes"]):
        client.graphql(_VIEW, project=project_id)
        done.append("added the Tasks board view")
    if done:
        print(f"Completed {project['title']}: {'; '.join(done)}")
    return bool(done)


def setup_board(client: Client, statuses=None) -> int:
    """Create, complete or verify the titled board with each configured name."""
    wanted = tuple(names(statuses).values())
    folded = {}
    for name in dict.fromkeys(wanted):
        folded.setdefault(name.casefold(), []).append(name)
    clashes = [", ".join(group) for group in folded.values() if len(group) > 1]
    if clashes:
        raise RuntimeError(
            f"Configured statuses differ only in case: {'; '.join(clashes)}"
        )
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
    if matches:
        project_id = matches[0]
        project = _check(client, project_id)
        if _complete(client, project_id, project, title, repo["id"], wanted):
            project = _check(client, project_id)
    else:
        project_id = _create(client, user["id"], repo["id"], title, wanted)
        project = _check(client, project_id)
    options = (project.get("field") or {}).get("options", [])
    unique_options(options)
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
