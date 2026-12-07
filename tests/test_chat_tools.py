"""The read-only chat tools, called through `POST /mcp` over the fixture index."""

import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

from tracker.api.app import create_app
from tracker.chat.tools import CAP_CHARS, READ_TOOL_NAMES, capped, downsample
from tracker.index import IndexStore
from tracker.indexer import build_index

RID = "fx/g1_push/2026-10-09_13-32-35"
TAG = "Train/mean_reward"


@pytest.fixture
def client(chat_settings):
    store = IndexStore(chat_settings.index_dir)
    try:
        build_index(chat_settings, store, now=2e9)
    finally:
        store.close()
    with TestClient(create_app(chat_settings, start_scheduler=False, allowed_hosts=["testserver"])) as c:
        yield c


def rpc(client, method, params=None):
    body = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        body["params"] = params
    return client.post("/mcp", json=body).json()["result"]


def call(client, name, **arguments):
    """(isError, text) of a tool call."""
    result = rpc(client, "tools/call", {"name": name, "arguments": arguments})
    return result["isError"], result["content"][0]["text"]


def ok(client, name, **arguments):
    is_error, text = call(client, name, **arguments)
    assert not is_error, text
    return json.loads(text)


def test_tools_listed(client):
    names = [t["name"] for t in rpc(client, "tools/list")["tools"]]
    assert [n for n in names if n in READ_TOOL_NAMES] == list(READ_TOOL_NAMES)
    assert set(names) - set(READ_TOOL_NAMES) <= {"approve"}  # Task 6's tool shares the registry


def test_runs_filters_by_project_and_returns_scalars(client):
    out = ok(client, "runs", project="g1_push", scalars=[TAG])
    assert out["total"] == 1
    [run] = out["runs"]
    assert run["run_id"] == RID and isinstance(run["scalars"][TAG], float)
    out = ok(client, "runs", project="nope")
    assert out["runs"] == [] and out["total"] == 0


def test_runs_hides_hidden_unless_asked(client):
    client.put("/api/runs/hidden", json={"ids": [RID], "value": True})
    assert ok(client, "runs")["runs"] == []
    assert [r["run_id"] for r in ok(client, "runs", include_hidden=True)["runs"]] == [RID]


def test_run_unknown_is_tool_error(client):
    is_error, text = call(client, "run", run_id="fx/g1_push/nope")
    assert is_error and "fx/g1_push/nope" in text


def test_scalars_downsampled_and_summarised(client):
    full = ok(client, "scalars", run_ids=[RID], tags=[TAG], max_points=1000)[RID][TAG]["points"]
    assert len(full) > 5
    out = ok(client, "scalars", run_ids=[RID], tags=[TAG], max_points=5)[RID][TAG]
    assert len(out["points"]) <= 5
    assert out["points"][0] == full[0] and out["points"][-1] == full[-1]
    values = [v for _, v in full]
    assert out["last"] == values[-1] and out["min"] == min(values) and out["max"] == max(values)


def test_downsample_keeps_ends():
    out = downsample(list(range(1000)), 10)
    assert len(out) == 10 and out[0] == 0 and out[-1] == 999
    assert downsample([1, 2, 3], 3) == [1, 2, 3] and downsample([1, 2, 3], 10) == [1, 2, 3]


def test_capped_truncates_with_hint():
    out = json.loads(capped("x" * 50_000))
    assert out["truncated"] is True and out["characters"] == 50_002 and len(out["partial"]) == CAP_CHARS
    assert out["hint"]
    assert capped({"a": 1}) == json.dumps({"a": 1})


def test_sweeps_have_group_path(client):
    client.post("/api/runs/sweep", json={"ids": [RID], "sweep": "lr/1"})
    outer = client.post("/api/groups", json={"name": "outer"}).json()
    inner = client.post("/api/groups", json={"name": "inner", "parent_id": outer["id"]}).json()
    client.patch("/api/sweeps", json={"name": "lr/1", "group_id": inner["id"], "description": "three rates"})
    client.patch("/api/sweeps", json={"name": "lr/1", "takeaway": "lower is better"})
    [sweep] = ok(client, "sweeps", project="g1_push")["sweeps"]
    assert sweep["takeaway"] == "lower is better"
    assert sweep["name"] == "lr/1" and sweep["runs"] == 1 and sweep["group_path"] == ["outer", "inner"]
    assert "three rates" in sweep["descriptions"]
    assert ok(client, "sweeps", project="nope")["sweeps"] == []


def test_compare_rejects_one_run(client):
    is_error, _ = call(client, "compare", run_ids=[RID])
    assert is_error


def test_projects_notes_and_names(client):
    client.put("/api/experiment/note", json={"experiment": "g1_push", "text": "hello"})
    client.put("/api/run/note", json={"id": RID, "text": "run note"})
    [project] = ok(client, "projects")["projects"]
    assert project["name"] == "g1_push" and project["runs"] == 1 and sum(project["status"].values()) == 1
    notes = ok(client, "notes", project="g1_push")
    assert notes["project_note"] == "hello" and notes["runs"] == [
        {"run_id": RID, "name": notes["runs"][0]["name"], "note": "run note"}]
    assert TAG in ok(client, "scalar_names", project="g1_push")["scalar_tags"]
    assert ok(client, "scalar_names", project="nope")["scalar_tags"] == []
    assert "text" in ok(client, "job_log", run_id=RID, lines=5)


def test_run_config_differs_only_by_default(client):
    out = ok(client, "run_config", run_id=RID)
    assert set(out) == {"baseline", "reference", "reference_runs", "rows", "folds", "sections"}
    assert out["rows"] == [] and out["reference"] is None  # alone in its project: nothing to differ from


def test_run_config_rows_with_a_second_run(client):
    from dataclasses import replace
    from tracker.index import RunContents

    store = client.app.state.index
    record = store.get_run(RID)
    contents = RunContents(config={**store.get_config(RID), "agent.seed": 12345}, reward_terms=[], scalars={})
    store.upsert_run(replace(record, run_id="fx/g1_push/other", dir_name="other"), fingerprint=None, contents=contents)
    out = ok(client, "run_config", run_id="fx/g1_push/other")
    assert any(r["key"] == "agent.seed" for r in out["rows"])
    assert [r["key"] for r in ok(client, "run_config", run_id="fx/g1_push/other", prefix="env.")["rows"]] == []


def test_run_config_full_is_flat_and_prefix_narrows(client):
    full = ok(client, "run_config", run_id=RID, differs_only=False)
    assert full.get("truncated") is True  # the whole fixture config is over the cap
    agent = ok(client, "run_config", run_id=RID, differs_only=False, prefix="agent.")
    assert agent and all(k.startswith("agent.") for k in agent) and list(agent) == sorted(agent)
    assert len(json.dumps(agent)) < CAP_CHARS
