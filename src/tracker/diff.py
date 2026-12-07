"""Config differences between runs: one run against a baseline or against the most common values
of several runs, or across several runs.

Configs are flat dicts with dotted keys. Values compare as JSON-like data: an int equals a float
of the same value, NaN equals NaN, a bool never equals a number, and lists and dicts compare
element by element with the same rules. A key a run does not have is reported as `MISSING`,
which differs from any value, including `None`.
"""

import math
from collections.abc import Collection
from typing import NamedTuple

MISSING = "__missing__"

_ABSENT = object()  # internal marker so a config value equal to MISSING is not mistaken for a missing key


def _same(a, b) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if isinstance(a, float) and isinstance(b, float) and math.isnan(a) and math.isnan(b):
            return True
        return a == b
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    return type(a) is type(b) and a == b


def _is_ignored(key: str, ignore: Collection[str]) -> bool:
    for pattern in ignore:
        if pattern.endswith(".*"):
            if key.startswith(pattern[:-1]):
                return True
        elif key == pattern:
            return True
    return False


def _shown(value):
    return MISSING if value is _ABSENT else value


def _keys(configs, ignore: Collection[str]) -> list[str]:
    keys = set().union(*configs)
    return sorted(k for k in keys if not _is_ignored(k, ignore))


def diff_against_baseline(run_cfg: dict, base_cfg: dict, ignore: Collection[str]) -> list[dict]:
    """Keys whose value in `run_cfg` differs from `base_cfg`, sorted by key."""
    result = []
    for key in _keys([run_cfg, base_cfg], ignore):
        base, value = base_cfg.get(key, _ABSENT), run_cfg.get(key, _ABSENT)
        if not _same(base, value):
            result.append({"key": key, "baseline": _shown(base), "value": _shown(value)})
    return result


def diff_many(configs: dict[str, dict], ignore: Collection[str]) -> list[dict]:
    """Keys whose values are not identical across all runs in `configs`, sorted by key."""
    result = []
    for key in _keys(configs.values(), ignore):
        values = {run_id: cfg.get(key, _ABSENT) for run_id, cfg in configs.items()}
        first, *rest = values.values()
        if not all(_same(first, v) for v in rest):
            result.append({"key": key, "values": {run_id: _shown(v) for run_id, v in values.items()}})
    return result


def _most_common(values: list):
    """The value that occurs most often by `_same`; on a tie, the one that occurs first."""
    counts: list[list] = []  # [value, count] in the order the values first occur
    for value in values:
        for entry in counts:
            if _same(entry[0], value):
                entry[1] += 1
                break
        else:
            counts.append([value, 1])
    return max(counts, key=lambda entry: entry[1])[0]  # max keeps the first of equal counts


def _common(configs: list[dict], ignore: Collection[str]) -> dict:
    return {key: _most_common([cfg.get(key, _ABSENT) for cfg in configs]) for key in _keys(configs, ignore)}


def common_values(configs: list[dict], ignore: Collection[str]) -> dict:
    """The most common value of every key in `configs`; ties go to the value of the earliest
    config. Not having the key counts as a value of its own, returned as `MISSING`."""
    return {key: _shown(value) for key, value in _common(configs, ignore).items()}


def common_present(configs: list[dict], ignore: Collection[str]) -> dict:
    """`common_values` without the keys whose most common value is not having them."""
    return {key: value for key, value in _common(configs, ignore).items() if value is not _ABSENT}


def diff_against_common(run_cfg: dict, configs: list[dict], ignore: Collection[str], *,
                        common: dict | None = None) -> list[dict]:
    """Keys whose value in `run_cfg` differs from the most common value in `configs` (see
    `common_values`), sorted by key. `common` is `common_present(configs, ignore)` when the caller
    has it already."""
    if common is None:
        common = common_present(configs, ignore)
    return diff_against_baseline(run_cfg, common, ignore)


# --- making a diff readable ---
#
# A term switched on in one config and off in another (Isaac Lab switches a term off by setting it
# to None, or the config leaves it out) differs in every one of its keys. `fold_subtrees` finds
# those keys so that the UI can show the term as one row. `same_file` finds paths that name the same
# file in another place (the cluster's copy and a local one).

PATH_TAIL = 3  # last path parts that must match for two paths to be taken as the same file


def _inner_paths(cfg: dict) -> set[str]:
    """Every dotted path that has keys under it."""
    paths = set()
    for key in cfg:
        parts = key.split(".")
        for n in range(1, len(parts)):
            paths.add(".".join(parts[:n]))
    return paths


def fold_subtrees(keys: list[str], configs: list[dict], ignore: Collection[str]) -> tuple[dict[str, str], list[dict]]:
    """The keys among `keys` that lie in a subtree some of `configs` have and the others do not.

    A config has the subtree `p` ("on") when it has keys under `p`; it does not ("off") when it has
    none and `p` itself is missing or None. A key is folded into the shortest such `p` on its path
    that every config is either on or off at, at least one of each, and where the configs that are
    on agree on the key's value (else the key is a difference between them and stays a row of its
    own). The key `p` itself (None in a config that is off) is folded into `p` too.

    Returns ({key: p}, folds): one fold per parent of the subtrees, sorted by parent, as
    {"parent": the parent path ("" at the top), "on": for each config, in order, the sorted last
    parts of the subtrees it has}."""
    configs = [{k: v for k, v in cfg.items() if not _is_ignored(k, ignore)} for cfg in configs]
    inner = [_inner_paths(cfg) for cfg in configs]

    def state(i: int, path: str) -> str | None:
        if path in inner[i]:
            return "on"
        if configs[i].get(path) is None:  # missing or None
            return "off"
        return None

    subtree: dict[str, str] = {}
    for key in keys:
        parts = key.split(".")
        for n in range(1, len(parts) + 1):
            path = ".".join(parts[:n])
            states = [state(i, path) for i in range(len(configs))]
            if None in states or "on" not in states or "off" not in states:
                continue
            values = [configs[i].get(key, _ABSENT) for i, s in enumerate(states) if s == "on"]
            if key == path or all(_same(values[0], v) for v in values[1:]):
                subtree[key] = path
                break

    parents: dict[str, set[str]] = {}
    for path in set(subtree.values()):
        parent, _, _ = path.rpartition(".")
        parents.setdefault(parent, set()).add(path)
    folds = [{"parent": parent, "on": [sorted(p.rpartition(".")[2] for p in paths if p in inner[i])
                                       for i in range(len(configs))]}
             for parent, paths in sorted(parents.items())]
    return subtree, folds


def _path_parts(value) -> list[str] | None:
    if not isinstance(value, str) or not value.startswith(("/", "~/")):
        return None
    parts = [part for part in value.split("/") if part not in ("", "~")]
    return parts if len(parts) >= PATH_TAIL else None


def same_file(values: list) -> bool:
    """Whether the values are absolute paths, not all the same, whose last `PATH_TAIL` parts are
    the same: likely one file in two places, such as `/cluster/…/models/motion_v1_1/last.pt` and
    `~/.local/…/models/motion_v1_1/last.pt`."""
    parts = [_path_parts(v) for v in values]
    if any(p is None for p in parts) or len(set(values)) < 2:
        return False
    return len({tuple(p[-PATH_TAIL:]) for p in parts}) == 1


def _used_paths(cfg: dict) -> set[str]:
    """Every dotted path with a key under it whose value is not None."""
    paths = set()
    for key, value in cfg.items():
        if value is None:
            continue
        parts = key.split(".")
        for n in range(1, len(parts)):
            paths.add(".".join(parts[:n]))
    return paths


def section_usage(keys: list[str], configs: list[dict], ignore: Collection[str]) -> list[dict]:
    """The sections some of `configs` use and others do not. A config does not use a section when
    every key under it is None or missing (a feature switched off, such as an optimality
    constraint whose `optimality_ratio` is None and whose other keys older runs lack).

    For each key among `keys`, the shortest proper prefix where the configs differ in that is
    taken; returns them sorted, as {"key": the section, "used": for each config, in order, whether
    it uses it}."""
    configs = [{k: v for k, v in cfg.items() if not _is_ignored(k, ignore)} for cfg in configs]
    used = [_used_paths(cfg) for cfg in configs]
    sections: dict[str, list[bool]] = {}
    for key in keys:
        parts = key.split(".")
        for n in range(1, len(parts)):
            path = ".".join(parts[:n])
            flags = [path in u for u in used]
            if any(flags) and not all(flags):
                sections[path] = flags
                break
    return [{"key": key, "used": flags} for key, flags in sorted(sections.items())]


class Readable(NamedTuple):
    rows: list[dict]
    folds: list[dict]  # see `fold_subtrees`
    sections: list[dict]  # see `section_usage`


def readable(rows: list[dict], configs: list[dict], ignore: Collection[str], values) -> Readable:
    """`rows`, a row folded into a subtree with "subtree" (see `fold_subtrees`), a row whose values
    are one file in two places with "moved": True (see `same_file`); the folds; and the sections
    the rows left as they are lie in that some configs use and others do not (see
    `section_usage`). `configs` are the compared configs; `values(row)` gives a row's values in
    their order."""
    subtree, folds = fold_subtrees([row["key"] for row in rows], configs, ignore)
    out = []
    for row in rows:
        if row["key"] in subtree:
            row = {**row, "subtree": subtree[row["key"]]}
        elif same_file(values(row)):
            row = {**row, "moved": True}
        out.append(row)
    plain = [row["key"] for row in out if "subtree" not in row and "moved" not in row]
    return Readable(out, folds, section_usage(plain, configs, ignore))
