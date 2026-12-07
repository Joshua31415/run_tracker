"""Project groups: the sidebar's Projects section as a tree of groups the user makes by hand.

Kept as the UI setting `project_groups` (see `tracker.api.annotate`): a list of groups, each
{"id": int, "name": str, "parent": int | None, "projects": [project, ...]}. A project (an
experiment in the index) is in at most one group; one in none is at the top level. The frontend
edits the list (`frontend/src/lib/projectTree.ts`); this module only checks a new value.
"""

from typing import Any

SETTING = "project_groups"
_KEYS = {"id", "name", "parent", "projects"}


def parse_project_groups(value: Any) -> list[dict]:
    """Check the setting's value and return it. Raises ValueError for anything but a list of
    groups with distinct positive integer IDs, non-empty names that differ among siblings,
    parents that exist without a cycle, and projects (non-empty strings) in one group each."""
    if not isinstance(value, list):
        raise ValueError("project groups must be a list")
    parents: dict[int, int | None] = {}
    for group in value:
        if not isinstance(group, dict) or set(group) != _KEYS:
            raise ValueError(f"a project group must have the keys {sorted(_KEYS)}, got {group!r}")
        group_id, name, parent, projects = group["id"], group["name"], group["parent"], group["projects"]
        if type(group_id) is not int or group_id < 1:
            raise ValueError(f"a group ID must be a positive integer, got {group_id!r}")
        if group_id in parents:
            raise ValueError(f"group ID {group_id} is used twice")
        if not isinstance(name, str) or name.strip() == "" or name != name.strip():
            raise ValueError(f"group {group_id}: the name must be non-empty, without spaces around it")
        if parent is not None and type(parent) is not int:
            raise ValueError(f"group {group_id}: the parent must be a group ID or null")
        if not isinstance(projects, list) or not all(isinstance(p, str) and p != "" for p in projects):
            raise ValueError(f"group {group_id}: projects must be a list of names")
        parents[group_id] = parent
    seen_projects: set[str] = set()
    sibling_names: set[tuple[int | None, str]] = set()
    for group in value:
        if group["parent"] is not None and group["parent"] not in parents:
            raise ValueError(f"group {group['id']}: no group {group['parent']} to be in")
        if (group["parent"], group["name"]) in sibling_names:
            raise ValueError(f"two groups named {group['name']!r} in the same place")
        sibling_names.add((group["parent"], group["name"]))
        for project in group["projects"]:
            if project in seen_projects:
                raise ValueError(f"project {project!r} is in two groups")
            seen_projects.add(project)
    for group_id in parents:
        chain: set[int] = set()
        up: int | None = group_id
        while up is not None:
            if up in chain:
                raise ValueError(f"group {group_id} is inside itself")
            chain.add(up)
            up = parents[up]
    return value
