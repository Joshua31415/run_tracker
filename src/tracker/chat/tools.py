"""The read-only tools of the chat: what the web page shows, as text for Claude.

Each handler calls the `/api` route functions in-process (they are sync and touch SQLite, so in the
thread pool), so the answers are the page's answers. Long answers are cut by `capped`.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from tracker.api import annotate, runs
from tracker.chat.mcp import McpTool, ToolError, register

CAP_CHARS = 40_000
NOTE_CHARS = 200
SCALAR_POINTS = 20_000  # points read per series before summarising it (min and max come from these)
HINT = "Ask for fewer runs, fewer scalars or fewer points."

READ_TOOL_NAMES = ("projects", "runs", "run", "run_config", "compare",
                   "scalar_names", "scalars", "sweeps", "notes", "job_log")


def api_request(app: FastAPI) -> Request:
    """A request to hand to the route functions, which only read `request.app`."""
    return Request({"type": "http", "app": app, "method": "GET", "path": "/", "headers": [], "query_string": b""})


def capped(value: Any, limit: int = CAP_CHARS) -> str:
    """`value` as JSON; when that is longer than `limit` characters, a JSON object with the first
    `limit` characters of it and a hint."""
    text = json.dumps(value)
    if len(text) <= limit:
        return text
    return json.dumps({"truncated": True, "characters": len(text), "hint": HINT, "partial": text[:limit]})


def downsample(points: list, n: int) -> list:
    """At most `n` points, evenly spaced by position, the first and the last kept."""
    if n >= len(points):
        return points
    if n <= 1:
        return points[-1:] if points else []
    last = len(points) - 1
    return [points[round(i * last / (n - 1))] for i in range(n)]


async def _in_api(request: Request, fn: Callable[[Request], Any]) -> Any:
    """Run `fn(api_request)` in a worker thread; an HTTP error becomes a tool error."""
    api = api_request(request.app)
    try:
        return await run_in_threadpool(fn, api)
    except HTTPException as e:
        raise ToolError(str(e.detail)) from None


# --- argument checks ---

def _str(args: dict, key: str, *, required: bool = False) -> str | None:
    value = args.get(key)
    if value is None:
        if required:
            raise ToolError(f"{key} is required")
        return None
    if not isinstance(value, str):
        raise ToolError(f"{key} must be a string")
    return value


def _str_list(args: dict, key: str, low: int, high: int) -> list[str]:
    value = args.get(key)
    if value is None:
        value = []
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ToolError(f"{key} must be a list of strings")
    if not low <= len(value) <= high:
        raise ToolError(f"{key} needs {low} to {high} items, got {len(value)}")
    return list(dict.fromkeys(value))


def _int(args: dict, key: str, default: int, high: int) -> int:
    value = args.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= high:
        raise ToolError(f"{key} must be an integer from 1 to {high}")
    return value


def _bool(args: dict, key: str, default: bool) -> bool:
    value = args.get(key, default)
    if not isinstance(value, bool):
        raise ToolError(f"{key} must be true or false")
    return value


# --- helpers over the route answers ---

def _all_runs(api: Request, scalars: list[str] = []) -> list[dict]:
    return runs.list_runs(api, columns=[f"scalar:{t}" for t in scalars])["runs"]


def _in_project(run: dict, project: str | None) -> bool:
    return project is None or run["experiment"] == project


def _scalar_values(run: dict, scalars: list[str]) -> dict:
    return {t: run["columns"].get(f"scalar:{t}") for t in scalars}


def _matches_text(run: dict, text: str) -> bool:
    q = text.strip().lower()
    parts = [run["display_name"], run["sweep"], run["sweep_description"], run["annotations"]["note"]]
    return not q or any(p and q in p.lower() for p in parts)


def _newest_first(rows: list[dict]) -> list[dict]:
    return sorted(rows, key=lambda r: (r["started"] is not None, r["started"] or ""), reverse=True)


def _run_summary(run: dict, scalars: list[str]) -> dict:
    a = run["annotations"]
    return {"run_id": run["run_id"], "name": run["display_name"], "project": run["experiment"],
            "sweep": run["sweep"], "sweep_description": run["sweep_description"], "status": run["status"],
            "started": run["started"], "last_iteration": run["last_iteration"], "tags": a["tags"],
            "favorite": a["favorite"], "hidden": a["hidden"], "baseline": a["baseline_run_id"],
            "note": a["note"][:NOTE_CHARS], "scalars": _scalar_values(run, scalars)}


# --- the tools ---

async def _projects(request: Request, args: dict) -> str:
    def read(api: Request) -> dict:
        by_project: dict[str, dict] = {}
        for run in _all_runs(api):
            p = by_project.setdefault(run["experiment"], {"name": run["experiment"], "runs": 0, "newest_start": None,
                                                          "status": {}})
            p["runs"] += 1
            if run["started"] is not None and (p["newest_start"] is None or run["started"] > p["newest_start"]):
                p["newest_start"] = run["started"]
            p["status"][run["status"]] = p["status"].get(run["status"], 0) + 1
        return {"projects": sorted(by_project.values(), key=lambda p: p["name"]),
                "project_groups": annotate.get_settings(api)["project_groups"]}
    return capped(await _in_api(request, read))


async def _runs(request: Request, args: dict) -> str:
    project, status, tag, text = (_str(args, k) for k in ("project", "status", "tag", "text"))
    sweeps = _str_list(args, "sweeps", 0, 1000)
    no_sweep = _bool(args, "no_sweep", False)
    scalars = _str_list(args, "scalars", 0, 50)
    include_hidden = _bool(args, "include_hidden", False)
    limit = _int(args, "limit", 100, 1000)

    def read(api: Request) -> dict:
        rows = [r for r in _all_runs(api, scalars)
                if _in_project(r, project)
                and (include_hidden or not r["annotations"]["hidden"])
                and (not sweeps or r["sweep"] in sweeps)
                and (not no_sweep or r["sweep"] is None)
                and (status is None or r["status"] == status)
                and (tag is None or tag in r["annotations"]["tags"])
                and (text is None or _matches_text(r, text))]
        rows = _newest_first(rows)
        return {"total": len(rows), "runs": [_run_summary(r, scalars) for r in rows[:limit]]}
    return capped(await _in_api(request, read))


async def _run(request: Request, args: dict) -> str:
    run_id = _str(args, "run_id", required=True)
    return capped(await _in_api(request, lambda api: runs.get_run(api, run_id)))


async def _run_config(request: Request, args: dict) -> str:
    run_id = _str(args, "run_id", required=True)
    differs_only = _bool(args, "differs_only", True)
    prefix = _str(args, "prefix") or ""

    def read(api: Request) -> dict:
        if differs_only:
            out = annotate.run_diff(api, run_id)
            if prefix:
                out["rows"] = [r for r in out["rows"] if str(r["key"]).startswith(prefix)]
            return out
        config = runs.get_run_config(api, run_id, changed=True)["config"]
        return {k: v for k, v in sorted(config.items()) if k.startswith(prefix)}
    return capped(await _in_api(request, read))


async def _compare(request: Request, args: dict) -> str:
    run_ids = _str_list(args, "run_ids", 2, 20)
    scalars = _str_list(args, "scalars", 0, 50)

    def read(api: Request) -> dict:
        out = annotate.compare_diff(api, ids=run_ids)
        if scalars:
            by_id = {r["run_id"]: r for r in _all_runs(api, scalars)}
            out["scalars"] = {rid: _scalar_values(by_id[rid], scalars) for rid in run_ids}
        return out
    return capped(await _in_api(request, read))


async def _scalar_names(request: Request, args: dict) -> str:
    project = _str(args, "project")

    def read(api: Request) -> dict:
        tags = runs.list_keys(api)["scalar_tags"]
        if project is not None:
            wanted = {t for r in _all_runs(api) if r["experiment"] == project for t in r["scalar_tags"]}
            tags = [t for t in tags if t in wanted]
        return {"scalar_tags": tags}
    return capped(await _in_api(request, read))


def _summary(steps: list, values: list, max_points: int) -> dict:
    finite = [v for v in values if v is not None]
    return {"points": downsample([[s, v] for s, v in zip(steps, values)], max_points),
            "last": values[-1] if values else None,
            "min": min(finite, default=None), "max": max(finite, default=None)}


async def _scalars(request: Request, args: dict) -> str:
    run_ids = _str_list(args, "run_ids", 1, 20)
    tags = _str_list(args, "tags", 1, 10)
    max_points = _int(args, "max_points", 100, 1000)

    def read(api: Request) -> dict:
        data = json.loads(runs.get_scalars(api, ids=run_ids, tags=tags, max_points=SCALAR_POINTS).body)
        return {rid: {tag: _summary(s["steps"], s["values"], max_points) for tag, s in data.get(rid, {}).items()}
                for rid in run_ids}
    return capped(await _in_api(request, read))


async def _sweeps(request: Request, args: dict) -> str:
    project = _str(args, "project")

    def read(api: Request) -> dict:
        groups = {g["id"]: g for g in annotate.list_groups(api)}

        def path(group_id: int | None) -> list[str]:
            names: list[str] = []
            while group_id is not None:
                names.append(groups[group_id]["name"])
                group_id = groups[group_id]["parent_id"]
            return names[::-1]

        found: dict[str, dict] = {}
        # Runs not started yet first, as the newest: a sweep's newest run's text replaces the earlier
        # ones, as in the dashboard's `sweepDescription`.
        runs = sorted(_all_runs(api), key=lambda r: (r["started"] is None, r["started"] or ""), reverse=True)
        for run in runs:
            if run["sweep"] is None or not _in_project(run, project):
                continue
            s = found.setdefault(run["sweep"], {"name": run["sweep"], "descriptions": [], "runs": 0})
            s["runs"] += 1
            if run["sweep_description"] and not s["descriptions"]:
                s["descriptions"].append(run["sweep_description"])
        for row in annotate.list_sweeps(api):
            if row["name"] in found or project is None:
                s = found.setdefault(row["name"], {"name": row["name"], "descriptions": [], "runs": 0})
                if row["description"]:
                    s["descriptions"].insert(0, row["description"])
                s["group_path"] = path(row["group_id"])
                s["takeaway"] = row["takeaway"]
        for s in found.values():
            s.setdefault("group_path", [])
            s.setdefault("takeaway", "")
        return {"sweeps": sorted(found.values(), key=lambda s: s["name"])}
    return capped(await _in_api(request, read))


async def _notes(request: Request, args: dict) -> str:
    project = _str(args, "project", required=True)

    def read(api: Request) -> dict:
        return {"project_note": annotate.get_experiment_note(api, project)["text"],
                "runs": [{"run_id": r["run_id"], "name": r["display_name"], "note": r["annotations"]["note"]}
                         for r in _all_runs(api) if r["experiment"] == project and r["annotations"]["note"]]}
    return capped(await _in_api(request, read))


async def _job_log(request: Request, args: dict) -> str:
    run_id = _str(args, "run_id", required=True)
    lines = _int(args, "lines", 100, 1000)
    return capped(await _in_api(request, lambda api: runs.get_job_log(api, run_id, lines=lines)))


def _schema(properties: dict, required: list[str] = []) -> dict:
    schema: dict = {"type": "object", "properties": properties, "additionalProperties": False}
    if required:
        schema["required"] = required
    return schema


_STR = {"type": "string"}
_STRS = {"type": "array", "items": _STR}
_RUN_ID = {"type": "string", "description": "A run ID such as fx/g1_push/2026-10-09_13-32-35."}
_PROJECT = {"type": "string", "description": "A project name (a run's experiment)."}


def _tool(name: str, description: str, schema: dict, handler) -> McpTool:
    return McpTool(name, description, schema, handler)


def register_read_tools() -> None:
    """Add the read tools. Safe to call again: a tool of the same name is replaced."""
    for tool in (
        _tool("projects", "List the projects with their run counts, newest start and runs per status, and the "
              "project groups the page shows in its sidebar.", _schema({}), _projects),
        _tool("runs", "List runs, newest first, filtered like the run table. `scalars` adds the last value of "
              "each named scalar per run; `total` counts the runs before `limit`.", _schema({
                  "project": _PROJECT, "sweeps": {**_STRS, "description": "Only runs in one of these sweeps."},
                  "no_sweep": {"type": "boolean", "description": "Only runs without a sweep."},
                  "status": _STR, "tag": _STR,
                  "text": {"type": "string", "description": "Matches the run name, sweep, sweep description and "
                           "note, ignoring case, like the table's search box."},
                  "scalars": _STRS, "include_hidden": {"type": "boolean", "default": False},
                  "limit": {"type": "integer", "default": 100, "minimum": 1, "maximum": 1000}}), _runs),
        _tool("run", "Everything the run page shows about one run: status, annotations, reward terms, "
              "visualizations and baseline.", _schema({"run_id": _RUN_ID}, ["run_id"]), _run),
        _tool("run_config", "By default, the config keys where the run differs from its reference (what the run "
              "page shows as what the run tests). With `differs_only` false, the full config as flat dotted keys, "
              "ignored keys included; `prefix` (such as \"agent.\") keeps only keys that start with it.",
              _schema({"run_id": _RUN_ID, "differs_only": {"type": "boolean", "default": True},
                       "prefix": {"type": "string"}}, ["run_id"]), _run_config),
        _tool("compare", "The config keys whose values differ between the runs, and with `scalars` the last "
              "value of each scalar per run.", _schema({
                  "run_ids": {**_STRS, "minItems": 2, "maxItems": 20}, "scalars": _STRS}, ["run_ids"]), _compare),
        _tool("scalar_names", "List the scalar tags (training curves) that runs have, of one project when given.",
              _schema({"project": _PROJECT}), _scalar_names),
        _tool("scalars", "Read training curves: per run and tag, evenly spaced [step, value] points plus the "
              "last, min and max value of the whole series.", _schema({
                  "run_ids": {**_STRS, "minItems": 1, "maxItems": 20},
                  "tags": {**_STRS, "minItems": 1, "maxItems": 10},
                  "max_points": {"type": "integer", "default": 100, "minimum": 1, "maximum": 1000}},
                  ["run_ids", "tags"]), _scalars),
        _tool("sweeps", "List the sweeps with their descriptions, takeaways (what each found), run counts and `group_path` (group names from "
              "the top of the sidebar's sweep tree). Pass a sweep's name to `runs` to list its runs.",
              _schema({"project": _PROJECT}), _sweeps),
        _tool("notes", "The project's note and the notes of its runs that have one.",
              _schema({"project": _PROJECT}, ["project"]), _notes),
        _tool("job_log", "The last lines of the run's job log.", _schema({
            "run_id": _RUN_ID, "lines": {"type": "integer", "default": 100, "minimum": 1, "maximum": 1000}},
            ["run_id"]), _job_log),
    ):
        register(tool)
