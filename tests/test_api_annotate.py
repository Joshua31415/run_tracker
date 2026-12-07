import shutil
import threading
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tracker.api.app import create_app
from tracker.config import SourceCfg
from tracker.index import IndexStore, RunContents
from tracker.indexer import build_index
from tracker.models import RunRecord
from tracker.scheduler import SyncRunner

TEST_HOSTS = ["testserver"]  # TestClient's default Host header
# Runs written straight into the index by `add_run` (see `sweep`).
A, B, C = "fx/sweep/a", "other/sweep/b", "fx/sweep/c"

FIXTURE_RUN = Path(__file__).parent / "fixtures" / "runs" / "g1_push" / "2026-10-09_13-32-35"
RID = "fx/g1_push/2026-10-09_13-32-35"
OTHER = "fx/g1_push/2026-10-09_14-00-00_other"


def index(settings) -> None:
    store = IndexStore(settings.index_dir)
    try:
        build_index(settings, store, now=2e9)
    finally:
        store.close()


@pytest.fixture
def client(settings):
    index(settings)
    with TestClient(create_app(settings, start_scheduler=False, allowed_hosts=TEST_HOSTS)) as c:
        yield c


@pytest.fixture
def client2(settings, tmp_path):
    """Two copies of the fixture run in one experiment; the second (OTHER) has max_iterations 5000
    and its own log_dir."""
    root = tmp_path / "runs"
    first = root / "g1_push" / "2026-10-09_13-32-35"
    second = root / "g1_push" / "2026-10-09_14-00-00_other"
    shutil.copytree(FIXTURE_RUN, first)
    shutil.copytree(FIXTURE_RUN, second)
    agent = second / "params" / "agent.yaml"
    agent.write_text(agent.read_text().replace("max_iterations: 3000", "max_iterations: 5000"))
    env = second / "params" / "env.yaml"
    env.write_text(env.read_text().replace("g1_push/2026-10-09_13-32-35", "g1_push/2026-10-09_14-00-00_other"))
    src = SourceCfg(name="fx", kind="local", adapter="rslrl", host=None, runs_path=str(root), skip=())
    s = replace(settings, sources=(src,))
    index(s)
    with TestClient(create_app(s, start_scheduler=False, allowed_hosts=TEST_HOSTS)) as c:
        yield c


def add_run(client, run_id: str, config: dict, started: str | None = None, sweep: str | None = None) -> None:
    """Put a run with this config into the app's index."""
    source, experiment, dir_name = run_id.split("/")
    record = RunRecord(run_id=run_id, source=source, experiment=experiment, dir_name=dir_name, run_name="",
                       display_name=dir_name, started=started, status="finished", status_as_of=None,
                       last_iteration=None, max_iterations=None, scalar_tags=(), visualization_count=0,
                       job_id=None, error=None, sweep=sweep)
    client.app.state.index.upsert_run(record, fingerprint=None,
                                      contents=RunContents(config=config, reward_terms=[], scalars={}))


@pytest.fixture
def sweep(client):
    """Experiment `sweep` with three runs from two sources (A, B, C, started in that order); C
    differs in `agent.algorithm.x`. Two runs of experiment `elsewhere` share C's value, so counting
    them would make C's value the most common one."""
    for run_id, x, started in [(A, 1, "2026-11-01T10:00:00"), (B, 1, "2026-11-01T11:00:00"),
                               (C, 2, "2026-11-01T12:00:00")]:
        add_run(client, run_id, {"agent.algorithm.x": x, "agent.seed": 1, "env.log_dir": f"/{run_id}"}, started)
    for run_id in ["fx/elsewhere/d1", "fx/elsewhere/d2"]:
        add_run(client, run_id, {"agent.algorithm.x": 2, "agent.seed": 2, "env.log_dir": "/d"})
    return client


def run_diff(client, run_id: str, **params) -> dict:
    return client.get("/api/run/diff", params={"id": run_id, **params}).json()


def annotations_of(client, run_id: str) -> dict:
    return client.get("/api/run", params={"id": run_id}).json()["annotations"]


def test_favorite_note_hidden_show_up_in_run(client):
    r = client.put("/api/run/favorite", json={"id": RID, "value": True})
    assert r.status_code == 200 and r.json()["favorite"] is True
    assert client.put("/api/run/note", json={"id": RID, "text": "# good"}).json()["note"] == "# good"
    r = client.put("/api/runs/hidden", json={"ids": [RID], "value": True})
    assert r.status_code == 200 and r.json()[RID]["hidden"] is True
    notes = annotations_of(client, RID)
    assert notes["favorite"] is True and notes["note"] == "# good" and notes["hidden"] is True
    client.put("/api/run/favorite", json={"id": RID, "value": False})
    client.put("/api/runs/hidden", json={"ids": [RID], "value": False})
    notes = annotations_of(client, RID)
    assert notes["favorite"] is False and notes["hidden"] is False


def test_viewed_shows_up_in_run_and_runs(client):
    assert annotations_of(client, RID)["viewed"] is False
    r = client.put("/api/runs/viewed", json={"ids": [RID], "value": True})
    assert r.status_code == 200 and r.json()[RID]["viewed"] is True
    assert annotations_of(client, RID)["viewed"] is True
    listed = {run["run_id"]: run for run in client.get("/api/runs").json()["runs"]}
    assert listed[RID]["annotations"]["viewed"] is True
    client.put("/api/runs/viewed", json={"ids": [RID], "value": False})
    assert annotations_of(client, RID)["viewed"] is False


def test_note_save_with_a_base_does_not_overwrite_a_note_changed_elsewhere(client):
    put = lambda **body: client.put("/api/run/note", json={"id": RID, **body})
    assert put(text="first", base="").json()["note"] == "first"  # no note yet counts as ""
    assert put(text="second", base="first").json()["note"] == "second"
    r = put(text="from a stale tab", base="first")
    assert r.status_code == 409 and "changed" in r.json()["detail"]
    assert annotations_of(client, RID)["note"] == "second"
    assert put(text="second", base="first").status_code == 200  # a repeated save that already arrived
    assert put(text="forced").json()["note"] == "forced"  # without a base: unconditional


def test_run_baseline_and_experiment_baselines(client):
    r = client.put("/api/run/baseline", json={"id": RID, "baseline_id": OTHER})
    assert r.status_code == 200 and r.json()["baseline_run_id"] == OTHER
    assert client.put("/api/run/baseline", json={"id": RID, "baseline_id": None}).json()["baseline_run_id"] is None
    assert client.get("/api/experiment/baselines").json() == []
    r = client.put("/api/experiment/baseline", json={"source": "fx", "experiment": "g1_push", "run_id": OTHER})
    assert r.status_code == 200
    assert client.get("/api/experiment/baselines").json() == [
        {"source": "fx", "experiment": "g1_push", "run_id": OTHER}]
    # OTHER is not in the index of `client`, so it is not the run's baseline
    assert client.get("/api/run", params={"id": RID}).json()["effective_baseline"] is None
    client.put("/api/experiment/baseline", json={"source": "fx", "experiment": "g1_push", "run_id": None})
    assert client.get("/api/experiment/baselines").json() == []


def test_baseline_cannot_be_the_run_itself(client):
    r = client.put("/api/run/baseline", json={"id": RID, "baseline_id": RID})
    assert r.status_code == 400 and "own baseline" in r.json()["detail"]


def test_tag_lifecycle_over_http(client):
    assert client.post("/api/tags/assign", json={"ids": [RID], "tag": "promising"}).status_code == 200
    assert client.get("/api/tags").json() == [{"name": "promising", "count": 1}]
    assert annotations_of(client, RID)["tags"] == ["promising"]
    client.post("/api/tags/assign", json={"ids": [OTHER], "tag": "dead end"})
    r = client.patch("/api/tags", json={"old": "promising", "new": "keeper"})
    assert r.status_code == 200 and {"name": "keeper", "count": 1} in r.json()
    assert annotations_of(client, RID)["tags"] == ["keeper"]
    assert client.patch("/api/tags", json={"old": "keeper", "new": "dead end"}).status_code == 409
    assert client.patch("/api/tags", json={"old": "nope", "new": "x"}).status_code == 404
    assert client.patch("/api/tags", json={"old": "keeper", "new": " "}).status_code == 400
    client.post("/api/tags/unassign", json={"ids": [RID], "tag": "keeper"})
    assert annotations_of(client, RID)["tags"] == []
    assert {"name": "keeper", "count": 0} in client.get("/api/tags").json()
    assert client.delete("/api/tags", params={"name": "keeper"}).status_code == 204
    assert client.get("/api/tags").json() == [{"name": "dead end", "count": 1}]


def test_empty_tag_is_400(client):
    for route in ["/api/tags/assign", "/api/tags/unassign"]:
        assert client.post(route, json={"ids": [RID], "tag": "  "}).status_code == 400, route


def test_group_tree_routes(client):
    a = client.post("/api/groups", json={"name": "a"}).json()
    b = client.post("/api/groups", json={"name": "b", "parent_id": a["id"]}).json()
    assert client.get("/api/groups").json() == [
        {"id": a["id"], "name": "a", "description": "", "parent_id": None},
        {"id": b["id"], "name": "b", "description": "", "parent_id": a["id"]}]
    assert client.patch(f"/api/groups/{a['id']}", json={"parent_id": b["id"]}).status_code == 400
    assert client.patch(f"/api/groups/{b['id']}", json={"parent_id": None}).json()["parent_id"] is None
    assert client.patch(f"/api/groups/{b['id']}", json={"name": "c"}).json()["parent_id"] is None  # absent: no move
    assert client.post("/api/groups", json={"name": "x", "parent_id": 999}).status_code == 404


def test_group_name_errors(client):
    g = client.post("/api/groups", json={"name": "sweep", "description": "d"}).json()
    assert client.post("/api/groups", json={"name": "sweep"}).status_code == 409
    assert client.post("/api/groups", json={"name": " "}).status_code == 400
    other = client.post("/api/groups", json={"name": "other"}).json()
    r = client.patch(f"/api/groups/{other['id']}", json={"name": "lr sweep", "description": "three rates"})
    assert r.json() == {"id": other["id"], "name": "lr sweep", "description": "three rates", "parent_id": None}
    assert client.patch(f"/api/groups/{other['id']}", json={"name": "sweep"}).status_code == 409
    assert client.delete(f"/api/groups/{g['id']}").status_code == 204


def test_delete_group_name_clash_is_409(client):
    a = client.post("/api/groups", json={"name": "a"}).json()
    client.post("/api/groups", json={"name": "lambda", "parent_id": a["id"]})
    client.post("/api/groups", json={"name": "lambda"})
    assert client.delete(f"/api/groups/{a['id']}").status_code == 409
    assert len(client.get("/api/groups").json()) == 3  # nothing changed


def test_unknown_group_is_404(client):
    assert client.patch("/api/groups/999", json={"name": "x"}).status_code == 404
    assert client.patch("/api/groups/999", json={"parent_id": None}).status_code == 404
    assert client.delete("/api/groups/999").status_code == 204  # deleting is a no-op


def test_file_sweep_and_describe(client):
    g = client.post("/api/groups", json={"name": "g"}).json()
    r = client.patch("/api/sweeps", json={"name": "lr/sweep 1", "group_id": g["id"]})
    assert r.json() == {"name": "lr/sweep 1", "group_id": g["id"], "description": "", "takeaway": ""}
    client.patch("/api/sweeps", json={"name": "lr/sweep 1", "description": "three rates"})
    assert client.get("/api/sweeps").json() == [
        {"name": "lr/sweep 1", "group_id": g["id"], "description": "three rates", "takeaway": ""}]
    assert client.patch("/api/sweeps", json={"name": "lr/sweep 1", "group_id": None}).json()["group_id"] is None
    assert client.patch("/api/sweeps", json={"name": "s", "group_id": 999}).status_code == 404
    assert client.patch("/api/sweeps", json={"name": " ", "description": "x"}).status_code == 400


def test_sweep_takeaway(client):
    r = client.patch("/api/sweeps", json={"name": "grid", "takeaway": "- a\n- b"})
    assert r.status_code == 200 and r.json()["takeaway"] == "- a\n- b"
    assert client.get("/api/sweeps").json() == [{"name": "grid", "group_id": None, "description": "", "takeaway": "- a\n- b"}]
    assert client.patch("/api/sweeps", json={"name": "grid"}).status_code == 400


def test_set_hand_sweep_on_runs(client):
    add_run(client, A, {}); add_run(client, B, {}, sweep="job-sweep")
    assert client.post("/api/runs/sweep", json={"ids": [A], "sweep": "job-sweep"}).status_code == 204  # joining a job sweep is fine
    run = client.get("/api/run", params={"id": A}).json()
    assert run["sweep"] == "job-sweep" and run["sweep_by_hand"] is True
    job = client.get("/api/run", params={"id": B}).json()
    assert job["sweep"] == "job-sweep" and job["sweep_by_hand"] is False
    assert client.post("/api/runs/sweep", json={"ids": [A, B], "sweep": "x"}).status_code == 409
    assert client.get("/api/run", params={"id": A}).json()["sweep"] == "job-sweep"  # nothing changed
    client.post("/api/runs/sweep", json={"ids": [A], "sweep": None})
    assert client.get("/api/run", params={"id": A}).json()["sweep"] is None
    assert client.post("/api/runs/sweep", json={"ids": [A], "sweep": " "}).status_code == 400


def test_rename_sweep_conflicts(client):
    add_run(client, A, {}); add_run(client, B, {}, sweep="job"); add_run(client, C, {})
    client.post("/api/runs/sweep", json={"ids": [A], "sweep": "hand"})
    assert client.post("/api/sweeps/rename", json={"old": "hand", "new": "job"}).status_code == 409   # onto a job sweep
    client.post("/api/runs/sweep", json={"ids": [C], "sweep": "job"})
    assert client.post("/api/sweeps/rename", json={"old": "job", "new": "free"}).status_code == 409   # mixed sweep
    client.patch("/api/sweeps", json={"name": "hand", "description": "d"})
    r = client.post("/api/sweeps/rename", json={"old": "hand", "new": "renamed"})
    assert r.status_code == 200 and r.json() == [{"name": "renamed", "group_id": None, "description": "d", "takeaway": ""}]
    assert client.get("/api/run", params={"id": A}).json()["sweep"] == "renamed"
    assert client.post("/api/sweeps/rename", json={"old": "renamed", "new": "renamed"}).status_code == 200
    assert client.post("/api/sweeps/rename", json={"old": "nope", "new": "x"}).status_code == 404


def test_rename_sweep_onto_a_name_left_without_runs(client):
    add_run(client, A, {}); add_run(client, B, {})
    client.post("/api/runs/sweep", json={"ids": [A], "sweep": "old"})
    client.patch("/api/sweeps", json={"name": "old", "description": "d"})
    client.post("/api/runs/sweep", json={"ids": [A], "sweep": None})  # "Clear sweep": only the row is left
    client.post("/api/runs/sweep", json={"ids": [B], "sweep": "new"})
    r = client.post("/api/sweeps/rename", json={"old": "new", "new": "old"})
    assert r.status_code == 200 and r.json() == [{"name": "old", "group_id": None, "description": "d", "takeaway": ""}]
    assert client.get("/api/run", params={"id": B}).json()["sweep"] == "old"


def test_settings_defaults_and_update(client):
    assert client.get("/api/settings").json() == {
        "table_columns": ["scalar:Train/mean_reward"],
        "pinned_curves": ["Train/mean_reward", "Train/mean_episode_length"],
        "pinned_config_keys": [],
        "diff_ignore_keys": ["env.log_dir", "agent.run_name"],
        "config_key_renames": [],
        "config_key_defaults": [],
        "project_groups": [],
    }
    r = client.put("/api/settings/pinned_config_keys", json={"value": ["agent.algorithm.learning_rate"]})
    assert r.status_code == 200 and r.json()["pinned_config_keys"] == ["agent.algorithm.learning_rate"]
    assert client.get("/api/settings").json()["pinned_config_keys"] == ["agent.algorithm.learning_rate"]
    assert client.put("/api/settings/nope", json={"value": 1}).status_code == 404
    assert client.put("/api/settings/table_columns", json={"value": "scalar:x"}).status_code == 422
    assert client.put("/api/settings/table_columns", json={"value": [1]}).status_code == 422


def test_run_diff_uses_effective_baseline(client2):
    client2.put("/api/experiment/baseline", json={"source": "fx", "experiment": "g1_push", "run_id": RID})
    j = run_diff(client2, OTHER)
    assert j["baseline"] == RID and j["reference"] == "run" and j["reference_runs"] == 1
    assert {"key": "agent.max_iterations", "baseline": 3000, "value": 5000} in j["rows"]
    assert all(row["key"] != "env.log_dir" for row in j["rows"])
    # an explicit baseline wins; the ignore list comes from the settings
    client2.put("/api/settings/diff_ignore_keys", json={"value": []})
    j = run_diff(client2, RID, baseline=OTHER)
    assert j["baseline"] == OTHER and j["reference"] == "run"
    assert {"key": "agent.max_iterations", "baseline": 5000, "value": 3000} in j["rows"]
    assert any(row["key"] == "env.log_dir" for row in j["rows"])


def test_run_diff_alone_in_experiment(client):
    assert run_diff(client, RID) == {"baseline": None, "reference": None, "reference_runs": 0, "rows": [], "folds": [], "sections": []}


def test_run_diff_with_baseline_not_in_index(client):
    client.app.state.annotations.set_baseline(RID, OTHER)  # OTHER is not indexed in `client`
    assert run_diff(client, RID) == {"baseline": None, "reference": None, "reference_runs": 0, "rows": [], "folds": [], "sections": []}
    assert client.get("/api/run/diff", params={"id": RID, "baseline": OTHER}).status_code == 404
    assert client.get("/api/run/diff", params={"id": OTHER}).status_code == 404


def test_run_diff_without_baseline_uses_common_values(sweep):
    j = run_diff(sweep, C)
    assert j == {"baseline": None, "reference": "common", "reference_runs": 3,
                 "rows": [{"key": "agent.algorithm.x", "baseline": 1, "value": 2}], "folds": [], "sections": []}
    for run_id in [A, B]:
        assert run_diff(sweep, run_id) == {"baseline": None, "reference": "common", "reference_runs": 3, "rows": [], "folds": [], "sections": []}


def test_run_diff_common_orders_runs_by_start(client):
    # every value once: the run that started first gives the most common value; a run without a
    # start time comes last, and the run IDs are in the opposite order
    add_run(client, "fx/tie/c_first", {"y": 1}, "2026-11-01T09:00:00")
    add_run(client, "fx/tie/b_second", {"y": 2}, "2026-11-01T10:00:00")
    add_run(client, "fx/tie/a_unknown", {"y": 3})
    for run_id in ["fx/tie/b_second", "fx/tie/a_unknown"]:
        [row] = run_diff(client, run_id)["rows"]
        assert row["key"] == "y" and row["baseline"] == 1
    assert run_diff(client, "fx/tie/c_first")["rows"] == []


def test_run_diff_ignores_ignored_keys(sweep):
    # env.log_dir differs in every run and is on the default ignore list
    assert [row["key"] for row in run_diff(sweep, C)["rows"]] == ["agent.algorithm.x"]
    sweep.put("/api/settings/diff_ignore_keys", json={"value": []})
    assert run_diff(sweep, C)["rows"] == [
        {"key": "agent.algorithm.x", "baseline": 1, "value": 2},
        {"key": "env.log_dir", "baseline": f"/{A}", "value": f"/{C}"}]


def test_run_diff_with_baseline_unchanged(sweep):
    sweep.app.state.annotations.set_baseline(C, B)
    expected = {"baseline": B, "reference": "run", "reference_runs": 1,
                "rows": [{"key": "agent.algorithm.x", "baseline": 1, "value": 2}], "folds": [], "sections": []}
    assert run_diff(sweep, C) == expected
    assert run_diff(sweep, C, baseline=B) == expected
    assert run_diff(sweep, A, baseline=C)["rows"] == [{"key": "agent.algorithm.x", "baseline": 2, "value": 1}]


def test_own_baseline_not_in_index_falls_back_to_experiment_baseline(sweep):
    notes = sweep.app.state.annotations
    effective = lambda: sweep.get("/api/run", params={"id": C}).json()["effective_baseline"]
    notes.set_baseline(C, "fx/sweep/gone")
    notes.set_experiment_baseline("fx", "sweep", A)
    assert effective() == A
    assert run_diff(sweep, C)["baseline"] == A and run_diff(sweep, C)["reference"] == "run"
    notes.set_baseline(C, B)  # an own baseline in the index wins
    assert effective() == B and run_diff(sweep, C)["baseline"] == B
    notes.set_baseline(C, "fx/sweep/gone")
    notes.set_experiment_baseline("fx", "sweep", "fx/sweep/also_gone")  # neither is in the index
    assert effective() is None
    assert run_diff(sweep, C)["reference"] == "common"
    notes.set_experiment_baseline("fx", "sweep", C)  # the experiment baseline itself has none
    assert sweep.get("/api/run", params={"id": C}).json()["effective_baseline"] is None


def test_varying_keys(sweep):
    varying = lambda **params: sweep.get("/api/keys/varying", params=params).json()["config_keys"]
    # env.log_dir differs too, but is on the ignore list
    assert varying(experiment="sweep") == ["agent.algorithm.x"]
    assert varying(experiment="elsewhere") == []
    assert varying(experiment="nope") == []
    every = varying()
    assert every == sorted(every)
    assert {"agent.algorithm.x", "agent.seed", "agent.max_iterations"} <= set(every)  # the fixture run lacks the first two
    assert "env.log_dir" not in every
    add_run(sweep, "fx/sweep/partial", {"agent.algorithm.x": 1, "agent.seed": 1, "extra": 0})
    assert varying(experiment="sweep") == ["agent.algorithm.x", "extra"]  # a key some runs lack varies
    sweep.put("/api/settings/diff_ignore_keys", json={"value": []})
    assert varying(experiment="sweep") == ["agent.algorithm.x", "env.log_dir", "extra"]


def test_compare_diff(client2):
    rows = client2.get("/api/compare/diff", params={"ids": [RID, OTHER]}).json()["rows"]
    assert {"key": "agent.max_iterations", "values": {RID: 3000, OTHER: 5000}} in rows
    assert all(row["key"] != "env.log_dir" for row in rows)
    assert client2.get("/api/compare/diff", params={"ids": [RID, "fx/g1_push/nope"]}).status_code == 404


def test_diffs_fold_a_swapped_term_and_mark_a_moved_file(client):
    # Most runs observe `keys`; the new run observes `joints` instead and reads the same checkpoint
    # from a local copy.
    old = {"obs.keys.scale": 1.0, "obs.joints": None, "ckpt": "/cluster/data/models/v1/last.pt", "lr": 1}
    add_run(client, "fx/swap/old1", old, "2026-11-01T10:00:00")
    add_run(client, "fx/swap/old2", old, "2026-11-01T11:00:00")
    add_run(client, "fx/swap/new", {"obs.joints.scale": 1.0, "obs.joints.func": "f",
                                    "ckpt": "/home/me/data/models/v1/last.pt", "lr": 2}, "2026-11-01T12:00:00")
    j = run_diff(client, "fx/swap/new")
    assert j["folds"] == [{"key": "obs", "baseline": ["keys"], "value": ["joints"]}]
    rows = {row["key"]: row for row in j["rows"]}
    assert rows["obs.joints.func"]["subtree"] == rows["obs.joints"]["subtree"] == "obs.joints"
    assert rows["obs.keys.scale"]["subtree"] == "obs.keys"
    assert rows["ckpt"]["moved"] is True
    assert "subtree" not in rows["lr"] and "moved" not in rows["lr"]

    j = client.get("/api/compare/diff", params={"ids": ["fx/swap/old1", "fx/swap/new"]}).json()
    assert j["folds"] == [{"key": "obs", "values": {"fx/swap/old1": ["keys"], "fx/swap/new": ["joints"]}}]
    assert j["sections"] == []
    assert {row["key"]: row.get("subtree") for row in j["rows"]}["obs.keys.scale"] == "obs.keys"


def test_diffs_say_which_side_uses_a_section(client):
    old = {"agent.oc.ratio": None, "agent.lr": 1}
    add_run(client, "fx/oc/old1", old, "2026-11-01T10:00:00")
    add_run(client, "fx/oc/old2", old, "2026-11-01T11:00:00")
    add_run(client, "fx/oc/new", {"agent.oc.ratio": 0.9, "agent.oc.decay": 0.9, "agent.lr": 1}, "2026-11-01T12:00:00")
    assert run_diff(client, "fx/oc/new")["sections"] == [{"key": "agent.oc", "baseline": False, "value": True}]
    j = client.get("/api/compare/diff", params={"ids": ["fx/oc/old1", "fx/oc/new"]}).json()
    assert j["sections"] == [{"key": "agent.oc", "values": {"fx/oc/old1": False, "fx/oc/new": True}}]


@pytest.fixture
def renamed(client):
    """Experiment `push`: two runs from before `agent.cls` was renamed to `agent.reward_model` (and
    `agent.cls_lr` to `agent.reward_model_lr`) and one from after, which also has the added key
    `agent.reward_model.mask`. Experiment `walk` has none of these keys."""
    old = {"agent.cls.dims": [8], "agent.cls_lr": 1e-3, "seed": 1}
    add_run(client, "fx/push/old1", old, "2026-11-01T10:00:00")
    add_run(client, "fx/push/old2", old, "2026-11-01T11:00:00")
    add_run(client, "fx/push/new", {"agent.reward_model.dims": [8], "agent.reward_model_lr": 1e-3,
                                      "agent.reward_model.mask": 0.0, "seed": 1}, "2026-11-01T12:00:00")
    add_run(client, "fx/walk/w", {"seed": 1}, "2026-11-01T12:00:00")
    return client


RENAMES = [{"old": "agent.cls.*", "new": "agent.reward_model.*"}, {"old": "agent.cls_lr", "new": "agent.reward_model_lr"}]
DEFAULTS = [{"key": "agent.reward_model.mask", "value": 0.0}]


def test_renamed_and_added_keys_are_compared_under_the_new_names(renamed):
    keys = lambda rows: [row["key"] for row in rows]
    assert keys(run_diff(renamed, "fx/push/new")["rows"]) == [
        "agent.cls.dims", "agent.cls_lr", "agent.reward_model.dims", "agent.reward_model.mask", "agent.reward_model_lr"]
    assert renamed.put("/api/settings/config_key_renames", json={"value": RENAMES}).json()["config_key_renames"] == RENAMES
    assert run_diff(renamed, "fx/push/new")["rows"] == [
        {"key": "agent.reward_model.mask", "baseline": "__missing__", "value": 0.0}]
    assert renamed.put("/api/settings/config_key_defaults", json={"value": DEFAULTS}).status_code == 200
    assert run_diff(renamed, "fx/push/new")["rows"] == []
    assert run_diff(renamed, "fx/push/new", baseline="fx/push/old1")["rows"] == []
    compare = renamed.get("/api/compare/diff", params={"ids": ["fx/push/old1", "fx/push/new", "fx/walk/w"]})
    assert keys(compare.json()["rows"]) == ["agent.reward_model.dims", "agent.reward_model.mask", "agent.reward_model_lr"]
    assert renamed.get("/api/keys/varying", params={"experiment": "push"}).json()["config_keys"] == []


def test_renamed_and_added_keys_in_table_columns_keys_and_run_config(renamed):
    renamed.put("/api/settings/config_key_renames", json={"value": RENAMES})
    renamed.put("/api/settings/config_key_defaults", json={"value": DEFAULTS})
    runs = renamed.get("/api/runs", params={"columns": ["config:agent.reward_model_lr", "config:agent.reward_model.mask"]})
    columns = {run["run_id"]: run["columns"] for run in runs.json()["runs"]}
    assert columns["fx/push/old1"] == {"config:agent.reward_model_lr": 1e-3, "config:agent.reward_model.mask": 0.0}
    assert columns["fx/walk/w"] == {"config:agent.reward_model_lr": None, "config:agent.reward_model.mask": None}
    config_keys = renamed.get("/api/keys").json()["config_keys"]
    assert "agent.reward_model_lr" in config_keys and "agent.cls_lr" not in config_keys
    as_read = renamed.get("/api/run/config", params={"id": "fx/push/old1"}).json()["config"]
    assert as_read == {"agent.cls.dims": [8], "agent.cls_lr": 1e-3, "seed": 1}
    changed = renamed.get("/api/run/config", params={"id": "fx/push/old1", "changed": True}).json()["config"]
    assert changed == {"agent.reward_model.dims": [8], "agent.reward_model_lr": 1e-3, "agent.reward_model.mask": 0.0, "seed": 1}


def test_bad_renames_and_defaults_are_refused(client):
    put = lambda key, value: client.put(f"/api/settings/{key}", json={"value": value})
    r = put("config_key_renames", [{"old": "a.*", "new": "b"}])
    assert r.status_code == 422 and "must end in .*" in r.json()["detail"]
    assert put("config_key_renames", ["a"]).status_code == 422
    assert put("config_key_defaults", [{"key": "a.*", "value": 1}]).status_code == 422
    assert put("config_key_defaults", [{"key": "a", "value": 1}, {"key": "a", "value": 2}]).status_code == 422
    assert client.get("/api/settings").json()["config_key_defaults"] == []


def test_sync_status_and_trigger(client, monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(SyncRunner, "run_blocking", lambda self: release.wait(10))
    try:
        r = client.post("/api/sync/run")
        assert r.status_code == 202 and r.json() == {"started": True}
        assert client.post("/api/sync/run").status_code == 409
        j = client.get("/api/sync/status").json()
        assert j["running"] is True
    finally:
        release.set()
        assert client.app.state.sync_runner.wait(10)
    j = client.get("/api/sync/status").json()
    assert j["running"] is False
    assert j["sources"] == [{"source": "fx", "kind": "local", "last_attempt": None, "last_success": None,
                             "last_error": None, "last_warning": None}]
    next_run = datetime.fromisoformat(j["next_run"])
    assert next_run.tzinfo is not None and (next_run.hour, next_run.minute) == (7, 0)
    assert next_run > datetime.now().astimezone()


def test_experiment_note_routes(client):
    assert client.get("/api/experiment/note", params={"experiment": "g1_push"}).json() == {
        "experiment": "g1_push", "text": "", "updated_at": None}
    put = lambda **body: client.put("/api/experiment/note", json={"experiment": "g1_push", **body})
    saved = put(text="# findings", base="").json()
    assert saved["text"] == "# findings" and saved["updated_at"] is not None
    assert client.get("/api/experiment/note", params={"experiment": "g1_push"}).json() == saved
    assert put(text="mine", base="other").status_code == 409
    assert client.get("/api/experiment/notes").json() == [{"experiment": "g1_push", "updated_at": saved["updated_at"]}]
    assert put(text="", base="# findings").json() == {"experiment": "g1_push", "text": "", "updated_at": None}
    assert client.get("/api/experiment/notes").json() == []
    assert client.put("/api/experiment/note", json={"experiment": " ", "text": "x"}).status_code == 400


def test_tree_move_204(client):
    t = client.post("/api/groups", json={"name": "t"}).json()
    a = client.post("/api/groups", json={"name": "a"}).json()
    r = client.post("/api/tree/move", json={"groups": [a["id"]], "sweeps": ["s"], "parent_id": t["id"]})
    assert r.status_code == 204
    assert {g["name"]: g["parent_id"] for g in client.get("/api/groups").json()} == {"t": None, "a": t["id"]}
    assert client.get("/api/sweeps").json() == [{"name": "s", "group_id": t["id"], "description": "", "takeaway": ""}]
    assert client.post("/api/tree/move", json={"parent_id": None}).status_code == 204


def test_tree_move_errors(client):
    t = client.post("/api/groups", json={"name": "t"}).json()
    client.post("/api/groups", json={"name": "x", "parent_id": t["id"]})
    x = client.post("/api/groups", json={"name": "x"}).json()
    assert client.post("/api/tree/move", json={"sweeps": ["s"], "parent_id": 999}).status_code == 404
    assert client.post("/api/tree/move", json={"groups": [999], "parent_id": None}).status_code == 404
    assert client.post("/api/tree/move", json={"groups": [t["id"]], "parent_id": t["id"]}).status_code == 400
    assert client.post("/api/tree/move", json={"sweeps": [" "], "parent_id": None}).status_code == 400
    assert client.post("/api/tree/move", json={"groups": [x["id"]], "parent_id": t["id"]}).status_code == 409
    assert client.post("/api/tree/move", json={"groups": [x["id"]]}).status_code == 422
    assert client.get("/api/sweeps").json() == []


def test_lab_record_applies_under_the_ui_settings(settings, tmp_path):
    record = tmp_path / "changes.yaml"
    record.write_text("renames:\n  - {old: agent.cls.*, new: agent.reward_model.*}\n"
                      "  - {old: agent.cls_lr, new: agent.reward_model_lr}\n"
                      "added:\n  - {key: agent.reward_model.mask, value: 0.0}\nremoved: []\n")
    index(settings)
    s = replace(settings, lab_key_changes=record)
    with TestClient(create_app(s, start_scheduler=False, allowed_hosts=TEST_HOSTS)) as c:
        old = {"agent.cls.dims": [8], "agent.cls_lr": 1e-3}
        add_run(c, "fx/push/old1", old, "2026-11-01T10:00:00")
        add_run(c, "fx/push/old2", old, "2026-11-01T11:00:00")
        add_run(c, "fx/push/new", {"agent.reward_model.dims": [8], "agent.reward_model_lr": 1e-3,
                                     "agent.reward_model.mask": 0.0}, "2026-11-01T12:00:00")
        assert run_diff(c, "fx/push/new")["rows"] == []
        lab = c.get("/api/key-changes/lab").json()
        assert lab["file"] == str(record) and lab["files"] == [str(record)] and lab["problems"] == []
        assert lab["renames"][0] == {"old": "agent.cls.*", "new": "agent.reward_model.*"}
        assert lab["defaults"] == [{"key": "agent.reward_model.mask", "value": 0.0}]
        c.put("/api/settings/config_key_defaults", json={"value": [{"key": "agent.reward_model.mask", "value": 1.0}]})
        assert run_diff(c, "fx/push/new")["rows"] == [{"key": "agent.reward_model.mask", "baseline": 1.0, "value": 0.0}]


def test_project_groups_setting(client):
    groups = [
        {"id": 1, "name": "SKILLS", "parent": None, "projects": ["skills/g1_push_skills"]},
        {"id": 2, "name": "LSD", "parent": 1, "projects": ["skills/g1_push_lsd"]},
    ]
    r = client.put("/api/settings/project_groups", json={"value": groups})
    assert r.status_code == 200 and r.json()["project_groups"] == groups
    bad = [
        "x",
        [{"id": 1, "name": "a", "parent": None}],  # no projects
        [{"id": 0, "name": "a", "parent": None, "projects": []}],
        [{"id": True, "name": "a", "parent": None, "projects": []}],
        [{"id": 1, "name": " a", "parent": None, "projects": []}],
        [{"id": 1, "name": "a", "parent": 2, "projects": []}],  # no group 2
        [{"id": 1, "name": "a", "parent": None, "projects": []}, {"id": 1, "name": "b", "parent": None, "projects": []}],
        [{"id": 1, "name": "a", "parent": None, "projects": []}, {"id": 2, "name": "a", "parent": None, "projects": []}],
        [{"id": 1, "name": "a", "parent": 2, "projects": []}, {"id": 2, "name": "b", "parent": 1, "projects": []}],
        [{"id": 1, "name": "a", "parent": None, "projects": ["p"]}, {"id": 2, "name": "b", "parent": None, "projects": ["p"]}],
        [{"id": 1, "name": "a", "parent": None, "projects": [""]}],
    ]
    for value in bad:
        assert client.put("/api/settings/project_groups", json={"value": value}).status_code == 422, value
    assert client.get("/api/settings").json()["project_groups"] == groups
