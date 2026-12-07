"""Write routes for annotations (favorites, run and project notes, hidden and viewed runs, baselines, tags, the sweep group tree, hand-set sweeps) and UI
settings, and the config diff routes that depend on them.

Like the read routes, run IDs travel in the body or the query, never in the path. Annotations
are accepted for any run ID, also one not in the index (annotations outlive their runs). Store
errors map to HTTP as: unknown tag, group or sweep 404, empty name or a group moved into itself 400, name taken
409.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from tracker.annotations import DuplicateNameError, NoteChangedError
from tracker.api import deps
from tracker.api.deps import RunId
from tracker.api.runs import finite_or_none
from tracker.diff import diff_many, readable
from tracker.project_groups import SETTING as PROJECT_GROUPS_SETTING, parse_project_groups
from tracker.key_changes import (
    DEFAULTS_SETTING,
    RENAMES_SETTING,
    config_view,
    lab_key_changes,
    parse_defaults,
    parse_renames,
)
from tracker.reference import ignore_keys, run_reference

router = APIRouter(prefix="/api")


# --- bodies ---

class Favorite(BaseModel):
    id: str
    value: bool


class Note(BaseModel):
    id: str
    text: str
    base: str | None = None  # the note the writer started from; None saves unconditionally


class ExperimentNoteBody(BaseModel):
    experiment: str
    text: str
    base: str | None = None  # the note the writer started from; None saves unconditionally


class RunBaseline(BaseModel):
    id: str
    baseline_id: str | None


class Hidden(BaseModel):
    ids: list[str]
    value: bool


class Viewed(BaseModel):
    ids: list[str]
    value: bool


class ExperimentBaseline(BaseModel):
    source: str
    experiment: str
    run_id: str | None


class TagRuns(BaseModel):
    ids: list[str]
    tag: str


class TagRename(BaseModel):
    old: str
    new: str


class NewGroup(BaseModel):
    name: str
    description: str = ""
    parent_id: int | None = None


class GroupChange(BaseModel):
    name: str | None = None
    description: str | None = None
    parent_id: int | None = None  # present (even null, the top level) means move


class SweepChange(BaseModel):
    name: str
    group_id: int | None = None  # present (even null, out of any group) means file it
    description: str | None = None
    takeaway: str | None = None


class SweepRename(BaseModel):
    old: str
    new: str


class TreeMove(BaseModel):
    parent_id: int | None  # required; null is the top level
    groups: list[int] = []
    sweeps: list[str] = []


class RunSweep(BaseModel):
    ids: list[str]
    sweep: str | None  # None clears the hand-set sweep


class SettingValue(BaseModel):
    value: Any


# --- helpers ---

@contextmanager
def _store_errors() -> Iterator[None]:
    """Turn the annotation store's errors into HTTP errors."""
    try:
        yield
    except KeyError as e:
        raise HTTPException(status_code=404, detail=e.args[0] if e.args else "not found") from None
    except DuplicateNameError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


def _run_json(request: Request, run_id: str) -> dict:
    return asdict(deps.annotations(request).get(run_id))


def _tags_json(request: Request) -> list[dict]:
    return [{"name": name, "count": count} for name, count in deps.annotations(request).list_tags()]


def _experiment_baselines_json(request: Request) -> list[dict]:
    baselines = deps.annotations(request).experiment_baselines()
    return [{"source": source, "experiment": experiment, "run_id": run_id}
            for (source, experiment), run_id in sorted(baselines.items())]


def _require_tag(tag: str) -> None:
    if not tag.strip():
        raise HTTPException(status_code=400, detail="tag name must not be empty")


# --- runs ---

@router.put("/run/favorite")
def set_favorite(request: Request, body: Favorite) -> dict:
    """Returns the run's annotations, as all single-run routes here do."""
    deps.annotations(request).set_favorite(body.id, body.value)
    return _run_json(request, body.id)


@router.put("/run/note")
def set_note(request: Request, body: Note) -> dict:
    """With `base`, 409 when the stored note is neither `base` nor `text`: it was changed elsewhere
    (another browser tab) since the writer read it, and nothing is written."""
    try:
        deps.annotations(request).set_note(body.id, body.text, expected=body.base)
    except NoteChangedError:
        raise HTTPException(status_code=409, detail="The note was changed somewhere else.") from None
    return _run_json(request, body.id)


@router.put("/run/baseline")
def set_run_baseline(request: Request, body: RunBaseline) -> dict:
    """`baseline_id` None clears the run's own baseline (the experiment's default applies again)."""
    with _store_errors():
        deps.annotations(request).set_baseline(body.id, body.baseline_id)
    return _run_json(request, body.id)


@router.put("/runs/hidden")
def set_hidden(request: Request, body: Hidden) -> dict:
    """{run_id: annotations} for the given runs."""
    store = deps.annotations(request)
    store.set_hidden(body.ids, body.value)
    return {run_id: asdict(notes) for run_id, notes in store.get_many(body.ids).items()}


@router.put("/runs/viewed")
def set_viewed(request: Request, body: Viewed) -> dict:
    """{run_id: annotations} for the given runs. The run page marks its run as viewed when it opens."""
    store = deps.annotations(request)
    store.set_viewed(body.ids, body.value)
    return {run_id: asdict(notes) for run_id, notes in store.get_many(body.ids).items()}


@router.put("/experiment/baseline")
def set_experiment_baseline(request: Request, body: ExperimentBaseline) -> list[dict]:
    """`run_id` None clears it. Returns every experiment baseline."""
    deps.annotations(request).set_experiment_baseline(body.source, body.experiment, body.run_id)
    return _experiment_baselines_json(request)


@router.get("/experiment/note")
def get_experiment_note(request: Request, experiment: str) -> dict:
    """The experiment's note (a project note in the UI); text "" and updated_at null when it has
    none. Any name is accepted: the note outlives the experiment's runs."""
    return asdict(deps.annotations(request).experiment_note(experiment))


@router.put("/experiment/note")
def set_experiment_note(request: Request, body: ExperimentNoteBody) -> dict:
    """An empty text removes the note. With `base`, 409 when the stored note is neither `base` nor
    `text` (changed elsewhere since the writer read it); nothing is written then."""
    if not body.experiment.strip():
        raise HTTPException(status_code=400, detail="project name must not be empty")
    try:
        deps.annotations(request).set_experiment_note(body.experiment, body.text, at=time.time(), expected=body.base)
    except NoteChangedError:
        raise HTTPException(status_code=409, detail="The note was changed somewhere else.") from None
    return asdict(deps.annotations(request).experiment_note(body.experiment))


@router.get("/experiment/notes")
def list_experiment_notes(request: Request) -> list[dict]:
    """The experiments that have a note, by name, without the text: [{experiment, updated_at}]."""
    return [{"experiment": n.experiment, "updated_at": n.updated_at}
            for n in deps.annotations(request).experiment_notes()]


@router.get("/experiment/baselines")
def list_experiment_baselines(request: Request) -> list[dict]:
    return _experiment_baselines_json(request)


# --- tags ---

@router.get("/tags")
def list_tags(request: Request) -> list[dict]:
    """Every tag with its number of runs, sorted by name. The tag routes below return the same."""
    return _tags_json(request)


@router.post("/tags/assign")
def assign_tag(request: Request, body: TagRuns) -> list[dict]:
    _require_tag(body.tag)
    deps.annotations(request).assign_tag(body.ids, body.tag)
    return _tags_json(request)


@router.post("/tags/unassign")
def unassign_tag(request: Request, body: TagRuns) -> list[dict]:
    _require_tag(body.tag)
    deps.annotations(request).unassign_tag(body.ids, body.tag)
    return _tags_json(request)


@router.patch("/tags")
def rename_tag(request: Request, body: TagRename) -> list[dict]:
    with _store_errors():
        deps.annotations(request).rename_tag(body.old, body.new)
    return _tags_json(request)


@router.delete("/tags", status_code=204)
def delete_tag(request: Request, name: str) -> None:
    """Removes the tag from every run. An unknown tag is not an error."""
    deps.annotations(request).delete_tag(name)


# --- groups and sweeps ---

@router.get("/groups")
def list_groups(request: Request) -> list[dict]:
    """Sorted by name. The group routes below return the changed group."""
    return [asdict(g) for g in deps.annotations(request).list_groups()]


@router.post("/groups", status_code=201)
def create_group(request: Request, body: NewGroup) -> dict:
    with _store_errors():
        return asdict(deps.annotations(request).create_group(body.name, body.description, body.parent_id))


@router.patch("/groups/{group_id}")
def update_group(request: Request, group_id: int, body: GroupChange) -> dict:
    """Fields left out (or null, except `parent_id`) stay as they are. `parent_id` moves the group;
    400 into itself or its subgroups. A move and a change together are not atomic: when the change
    fails (name taken, 409), the move stays."""
    store = deps.annotations(request)
    with _store_errors():
        if "parent_id" in body.model_fields_set:
            store.move_group(group_id, body.parent_id)
        return asdict(store.update_group(group_id, name=body.name, description=body.description))


@router.delete("/groups/{group_id}", status_code=204)
def delete_group(request: Request, group_id: int) -> None:
    """Its subgroups and sweeps move up to its parent; 409, nothing changed, if a subgroup's name is
    taken there. An unknown group is not an error."""
    with _store_errors():
        deps.annotations(request).delete_group(group_id)


@router.post("/tree/move", status_code=204)
def move_tree_items(request: Request, body: TreeMove) -> None:
    """Move the groups and sweeps into the group `parent_id` (null: the top level), all or nothing.
    404 for an unknown target or group; 400 for moving a group into itself or its subgroups, or an
    empty sweep name; 409 for a name clash among the target's groups. Nothing changes on an error."""
    with _store_errors():
        deps.annotations(request).move_items(body.groups, body.sweeps, body.parent_id)


@router.get("/sweeps")
def list_sweeps(request: Request) -> list[dict]:
    """The sweeps that have a group, a description or a takeaway, by name:
    [{name, group_id, description, takeaway}]."""
    return [asdict(s) for s in deps.annotations(request).list_sweeps()]


@router.patch("/sweeps")
def change_sweep(request: Request, body: SweepChange) -> dict:
    """`group_id` (null: out of any group) files the sweep, 404 for an unknown group; `description`
    sets its text, `takeaway` what it found. Returns the sweep's row. The name is in the body because it
    can contain `/`."""
    if "group_id" not in body.model_fields_set and body.description is None and body.takeaway is None:
        raise HTTPException(status_code=400, detail="give a group_id, a description or a takeaway")
    store = deps.annotations(request)
    with _store_errors():
        if "group_id" in body.model_fields_set:
            row = store.file_sweep(body.name, body.group_id)
        if body.description is not None:
            row = store.set_sweep_description(body.name, body.description)
        if body.takeaway is not None:
            row = store.set_sweep_takeaway(body.name, body.takeaway)
        return asdict(row)


@router.post("/sweeps/rename")
def rename_sweep(request: Request, body: SweepRename) -> list[dict]:
    """Moves the sweep's hand-set runs and its row. 409 if a run of the index has `old` as its job
    sweep (those names are fixed), or `new` is a job sweep or a hand-set sweep; a row of `new`
    without runs is merged into `old`'s. 404 for an unknown sweep. Returns every sweep row, as
    `GET /api/sweeps`."""
    old, new = body.old.strip(), body.new.strip()
    job_sweeps = {r.sweep for r in deps.index(request).list_runs() if r.sweep}
    if old in job_sweeps:
        raise HTTPException(status_code=409, detail=f"sweep {old!r} comes from a job and cannot be renamed")
    if new in job_sweeps:
        raise HTTPException(status_code=409, detail=f"sweep {new!r} already exists")
    with _store_errors():
        deps.annotations(request).rename_hand_sweep(old, new)
    return list_sweeps(request)


@router.post("/runs/sweep", status_code=204)
def set_run_sweep(request: Request, body: RunSweep) -> None:
    """Sets (or with `sweep` null clears) the hand-set sweep of the runs; joining a job sweep's name is
    fine. 409, nothing changed, if any run has a job sweep. Unknown run IDs are stored."""
    index = deps.index(request)
    for run_id in body.ids:
        record = index.get_run(run_id)
        if record is not None and record.sweep:
            raise HTTPException(status_code=409, detail=f"run {run_id} has a sweep from its job")
    with _store_errors():
        deps.annotations(request).set_hand_sweep(body.ids, body.sweep)


# --- UI settings ---

def _setting_defaults(request: Request) -> dict[str, list]:
    """The UI settings and their values until changed, from `config.toml`. Pinned config keys,
    renamed keys and key defaults have no default there: none until set."""
    settings = deps.settings(request)
    return {
        "table_columns": list(settings.default_table_columns),
        "pinned_curves": list(settings.default_pinned_curves),
        "pinned_config_keys": [],
        "diff_ignore_keys": list(settings.default_diff_ignore_keys),
        RENAMES_SETTING: [],
        DEFAULTS_SETTING: [],
        PROJECT_GROUPS_SETTING: [],
    }


# Settings that are not lists of strings: their parser raises ValueError for a bad value.
_SETTING_PARSERS = {
    RENAMES_SETTING: parse_renames,
    DEFAULTS_SETTING: parse_defaults,
    PROJECT_GROUPS_SETTING: parse_project_groups,
}


def _ui_settings(request: Request) -> dict[str, list]:
    store = deps.annotations(request)
    return {key: store.get_setting(key, default) for key, default in _setting_defaults(request).items()}


@router.get("/settings")
def get_settings(request: Request) -> dict:
    return _ui_settings(request)


@router.put("/settings/{key}")
def put_setting(request: Request, key: str, body: SettingValue) -> dict:
    """Every setting is a list: of strings, or for `config_key_renames` of {"old", "new"} and for
    `config_key_defaults` of {"key", "value"} (see `tracker.key_changes`), for `project_groups` of
    groups (see `tracker.project_groups`). Returns all settings."""
    if key not in _setting_defaults(request):
        raise HTTPException(status_code=404, detail=f"unknown setting {key!r}")
    if key in _SETTING_PARSERS:
        try:
            _SETTING_PARSERS[key](body.value)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from None
    elif not isinstance(body.value, list) or not all(isinstance(v, str) for v in body.value):
        raise HTTPException(status_code=422, detail=f"setting {key!r} must be a list of strings")
    deps.annotations(request).set_setting(key, body.value)
    return _ui_settings(request)


@router.get("/key-changes/lab")
def get_lab_key_changes(request: Request) -> dict:
    """The renamed and added config keys the lab code records (`[lab] key_changes`, see
    `tracker.key_changes.read_lab_key_changes`); the UI settings add to them. `file` is None when
    config.toml names no record."""
    settings = deps.settings(request)
    lab = lab_key_changes(settings)
    return {"file": str(settings.lab_key_changes) if settings.lab_key_changes is not None else None,
            "renames": [{"old": r.old, "new": r.new} for r in lab.renames],
            "defaults": finite_or_none([{"key": k, "value": v} for k, v in lab.defaults.items()]),
            "files": list(lab.files), "problems": list(lab.problems)}


# --- config diffs ---

def _ignore_keys(request: Request) -> list[str]:
    return ignore_keys(deps.settings(request), deps.annotations(request))


@router.get("/run/diff")
def run_diff(request: Request, run_id: RunId, baseline: str | None = None) -> dict:
    """The config keys where the run differs from its reference. `reference` says what that is:
    "run" for the run `baseline` (the one given, else the run's effective baseline, see
    `tracker.reference.effective_baseline`); without one, "common" for the most common value of each key among the
    `reference_runs` runs of the same experiment name (of every source, this run included; on a tie,
    the value of the run that started first); None when the run is alone in its experiment.

    Each row has "subtree" and "moved" (see `tracker.diff.readable`); `folds` lists, for each parent
    of folded subtrees, the subtrees the reference has ("baseline") and the run has ("value");
    `sections`, the sections one side uses and the other does not, with whether each uses it."""
    record = deps.require_run(request, run_id)
    if baseline is not None:
        deps.require_run(request, baseline)
    view = config_view(deps.index(request), deps.annotations(request), deps.settings(request))
    ref = run_reference(deps.index(request), deps.annotations(request), record, _ignore_keys(request),
                        baseline=baseline, view=view)
    rows, folds, sections = ref.rows, [], []
    if ref.compared is not None:
        rows, folds, sections = readable(rows, list(ref.compared), _ignore_keys(request),
                                         lambda row: [row["baseline"], row["value"]])
    return {"baseline": ref.baseline, "reference": ref.kind, "reference_runs": ref.runs,
            "rows": finite_or_none(rows),
            "folds": [{"key": f["parent"], "baseline": f["on"][0], "value": f["on"][1]} for f in folds],
            "sections": [{"key": x["key"], "baseline": x["used"][0], "value": x["used"][1]} for x in sections]}


@router.get("/compare/diff")
def compare_diff(request: Request, ids: Annotated[list[str], Query()] = []) -> dict:
    """The config keys whose values are not the same in all the runs. Each row has "subtree" and
    "moved" (see `tracker.diff.readable`); `folds` lists, for each parent of folded subtrees, the
    subtrees each run has ("values", by run ID); `sections`, the sections some runs use and others
    do not, with whether each run uses it."""
    ids = list(dict.fromkeys(ids))
    for run_id in ids:
        deps.require_run(request, run_id)
    configs = config_view(deps.index(request), deps.annotations(request), deps.settings(request)).get_many(ids)
    ignore = _ignore_keys(request)
    order = list(configs)
    rows, folds, sections = readable(diff_many(configs, ignore), [configs[i] for i in order], ignore,
                                     lambda row: [row["values"][i] for i in order])
    return {"rows": finite_or_none(rows),
            "folds": [{"key": f["parent"], "values": dict(zip(order, f["on"]))} for f in folds],
            "sections": [{"key": x["key"], "values": dict(zip(order, x["used"]))} for x in sections]}


@router.get("/keys/varying")
def varying_keys(request: Request, experiment: str | None = None) -> dict:
    """The config keys (ignore list applied, sorted) whose values are not the same in all runs of
    `experiment`, or of all runs without it. A key some of the runs lack counts as varying."""
    run_ids = [r.run_id for r in deps.index(request).list_runs() if experiment is None or r.experiment == experiment]
    view = config_view(deps.index(request), deps.annotations(request), deps.settings(request))
    rows = diff_many(view.get_many(run_ids), _ignore_keys(request))
    return {"config_keys": [row["key"] for row in rows]}
