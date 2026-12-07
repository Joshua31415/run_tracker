import hashlib
import logging
import math
import shutil
import sqlite3
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from testlab import PROFILE, jobs

from tracker.adapters.rslrl import RslRlAdapter
from tracker.api.app import create_app, find_frontend
from tracker.cli import main
from tracker.config import SourceCfg
from tracker.index import IndexStore, ScalarStats, version_dir
from tracker.indexer import build_index
from tracker.models import ScalarSeries
from tracker.render_manifest import write_manifest
from tracker.visualizations import visualization_dir

REPO = Path(__file__).resolve().parents[1]
FIXTURE_RUN = Path(__file__).parent / "fixtures" / "runs" / "g1_push" / "2026-10-09_13-32-35"
EXP = "g1_push"
RID = "fx/g1_push/2026-10-09_13-32-35"
UNKNOWN = "fx/g1_push/nope"
TEST_HOSTS = ["testserver"]  # TestClient's default Host header
NO_ANNOTATIONS = {"favorite": False, "hidden": False, "note": "", "baseline_run_id": None, "tags": [], "viewed": False}


def index(settings) -> None:
    store = IndexStore(settings.index_dir)
    try:
        build_index(settings, store, now=2e9)
    finally:
        store.close()


def indexed_run(settings, run_id):
    store = IndexStore(settings.index_dir)
    try:
        return store.get_run(run_id)
    finally:
        store.close()


@pytest.fixture
def client(settings):
    index(settings)
    with TestClient(create_app(settings, start_scheduler=False, allowed_hosts=TEST_HOSTS)) as c:
        yield c


def test_list_runs_with_columns(client):
    r = client.get("/api/runs", params={"columns": ["config:agent.max_iterations", "scalar:Train/mean_reward",
                                                    "config:nope"]}).json()["runs"][0]
    assert r["run_id"] == RID and r["columns"]["config:agent.max_iterations"] == 3000
    assert isinstance(r["columns"]["scalar:Train/mean_reward"], float) and r["columns"]["config:nope"] is None
    assert r["annotations"] == NO_ANNOTATIONS and "group_ids" not in r["annotations"]
    assert r["sweep_by_hand"] is False
    assert r["last_iteration"] == 47 and r["scalar_tags"][0] == "Episode_Reward/box_tip"


def test_list_runs_without_columns_and_with_annotations(client):
    notes = client.app.state.annotations
    notes.set_favorite(RID, True); notes.assign_tag([RID], "promising"); notes.set_note(RID, "good")
    [r] = client.get("/api/runs").json()["runs"]
    assert r["columns"] == {}
    assert r["annotations"] == {**NO_ANNOTATIONS, "favorite": True, "note": "good", "tags": ["promising"]}


def test_keys(client):
    j = client.get("/api/keys").json()
    assert "agent.max_iterations" in j["config_keys"] and len(j["scalar_tags"]) == 17
    assert "Train/mean_reward" in j["scalar_tags"]


def test_run_detail(client, settings):
    j = client.get("/api/run", params={"id": RID}).json()
    assert j["run_id"] == RID and j["annotations"] == NO_ANNOTATIONS
    assert j["reward_terms"][0]["name"] == "box_tip" and j["reward_terms"][0]["weight"] == 1.0
    assert j["visualization_groups"] == [] and j["visualization_count"] == 0 and "videos" not in j
    assert j["visualization_dir"].endswith(RID) and j["effective_baseline"] is None


def test_run_detail_lists_visualizations_live_and_baseline(client, settings):
    folder = visualization_dir(settings, RID); folder.mkdir(parents=True)
    (folder / "b.webm").write_bytes(b"x"); (folder / "a.mp4").write_bytes(b"x")  # added after indexing
    client.app.state.annotations.set_experiment_baseline("fx", "g1_push", "fx/g1_push/other")
    j = client.get("/api/run", params={"id": RID}).json()
    assert [g["visualizations"] for g in j["visualization_groups"]] == [
        [{"name": "a.mp4", "kind": "video"}, {"name": "b.webm", "kind": "video"}]]
    assert j["visualization_count"] == 2
    assert j["effective_baseline"] is None  # the experiment baseline is not in the index


def test_run_has_visualization_groups(client, settings):
    folder = visualization_dir(settings, RID)
    for iteration in (2500, 9999):
        sub = folder / f"iter_{iteration:06d}"
        sub.mkdir(parents=True)
        (sub / "mode_00.mp4").write_bytes(b"x")
        entry = {"checkpoint": f"model_{iteration}.pt",
                 "termination_differences": {"only_in_playback": ["fell_over"], "only_in_run": []}
                 if iteration == 9999 else None}
        write_manifest(sub, {"mode_00.mp4": entry})
    (folder / "iter_009999" / "mode_01.mp4").write_bytes(b"x")
    (folder / "iter_009999" / "map.png").write_bytes(b"x")
    (folder / "mine.mp4").write_bytes(b"x")
    j = client.get("/api/run", params={"id": RID}).json()
    # The fixture run has no checkpoint file, so no group is its newest checkpoint's (`latest`).
    assert j["visualization_groups"] == [
        {"iteration": 9999, "checkpoint": "model_9999.pt", "latest": False, "dir": str(folder / "iter_009999"),
         "visualizations": [{"name": "map.png", "kind": "image"}, {"name": "mode_00.mp4", "kind": "video"},
                            {"name": "mode_01.mp4", "kind": "video"}],
         "note": "The lab's current code differs from this run's training: "
                 "terminations only in playback: fell_over."},
        {"iteration": 2500, "checkpoint": "model_2500.pt", "latest": False, "dir": str(folder / "iter_002500"),
         "visualizations": [{"name": "mode_00.mp4", "kind": "video"}], "note": None},
        {"iteration": None, "checkpoint": None, "latest": False, "dir": str(folder),
         "visualizations": [{"name": "mine.mp4", "kind": "video"}], "note": None},
    ]
    assert j["visualization_count"] == 3 and j["visualization_dir"] == str(folder)


def test_visualization_route_takes_the_iteration(client, settings):
    folder = visualization_dir(settings, RID)
    for iteration, name in ((9999, "mode_00.mp4"), (2500, "mode_01.mp4")):
        (folder / f"iter_{iteration:06d}").mkdir(parents=True)
        (folder / f"iter_{iteration:06d}" / name).write_bytes(f"{iteration}".encode())
    (folder / "x").mkdir()
    (folder / "x" / "mode_00.mp4").write_bytes(b"not a group")
    get = lambda name, iteration: client.get("/api/visualization", params={"id": RID, "name": name,  # noqa: E731
                                                                   "iteration": iteration})
    r = get("mode_00.mp4", "9999")
    assert r.status_code == 200 and r.content == b"9999"
    assert get("mode_01.mp4", "2500").content == b"2500"
    assert get("mode_01.mp4", "9999").status_code == 404  # only in another group
    assert get("mode_00.mp4", "2500").status_code == 404
    assert get("mode_00.mp4", "5000").status_code == 404  # no such group
    for bad in ["../x", "x", "9999.0", "-9999", " 9999", ""]:
        assert get("mode_00.mp4", bad).status_code == 404, bad
    assert client.get("/api/visualization", params={"id": RID, "name": "mode_00.mp4"}).status_code == 404  # not own


def test_own_file_served_without_iteration(client, settings):
    folder = visualization_dir(settings, RID)
    (folder / "iter_009999").mkdir(parents=True)
    (folder / "iter_009999" / "mode_00.mp4").write_bytes(b"rendered")
    (folder / "mine.mp4").write_bytes(b"mine")
    r = client.get("/api/visualization", params={"id": RID, "name": "mine.mp4"})
    assert r.status_code == 200 and r.content == b"mine"
    assert client.get("/api/visualization", params={"id": RID, "name": "mine.mp4", "iteration": 9999}).status_code == 404
    assert client.get("/api/visualization", params={"id": RID, "name": "iter_009999/mode_00.mp4"}).status_code == 404


def test_run_config(client):
    config = client.get("/api/run/config", params={"id": RID}).json()["config"]
    assert config["agent.max_iterations"] == 3000 and config["env.rewards.box_tip.weight"] == 1.0


def test_unknown_run_is_404(client):
    for route, extra in [("/api/run", {}), ("/api/run/config", {}), ("/api/run/job_log", {}),
                         ("/api/visualization", {"name": "a.mp4"})]:
        r = client.get(route, params={"id": UNKNOWN, **extra})
        assert r.status_code == 404, route
        assert r.json()["detail"] == f"unknown run {UNKNOWN!r}"


def test_scalars(client):
    j = client.get("/api/scalars", params={"ids": [RID], "tags": ["Train/mean_reward", "nope"], "max_points": 10}).json()
    assert list(j[RID]) == ["Train/mean_reward"] and j[RID]["Train/mean_reward"]["steps"][-1] == 47
    s = j[RID]["Train/mean_reward"]
    assert len(s["steps"]) == len(s["wall_times"]) == len(s["values"]) == 10 and s["steps"][0] == 0


def test_scalars_of_unknown_run_are_empty(client):
    j = client.get("/api/scalars", params={"ids": [RID, UNKNOWN], "tags": ["Train/mean_reward"]}).json()
    assert len(j[RID]["Train/mean_reward"]["steps"]) == 48 and j[UNKNOWN] == {}


def test_scalars_rejects_bad_max_points(client):
    assert client.get("/api/scalars", params={"ids": [RID], "tags": ["x"], "max_points": 0}).status_code == 422


# Review Focus 1
def test_nan_and_inf_are_returned_as_null(client, monkeypatch):
    series = ScalarSeries(np.arange(4, dtype=np.int64), np.zeros(4), np.array([1.0, math.nan, math.inf, -math.inf]))
    monkeypatch.setattr(client.app.state.index, "get_scalars",
                        lambda run_id, tags, max_points=2000: {"Train/mean_reward": series})
    r = client.get("/api/scalars", params={"ids": [RID], "tags": ["Train/mean_reward"]})
    assert r.status_code == 200 and r.json()[RID]["Train/mean_reward"]["values"] == [1.0, None, None, None]


# Review Focus 1
def test_nan_in_config_and_columns_is_returned_as_null(client, monkeypatch):
    index_store = client.app.state.index
    monkeypatch.setattr(index_store, "get_config", lambda run_id: {"a": math.nan, "b": [1.0, math.inf]})
    monkeypatch.setattr(index_store, "get_config_values",
                        lambda run_ids, keys: {rid: {"a": -math.inf} for rid in run_ids})
    nan = ScalarStats(last=math.nan, max=math.inf, min=-math.inf, mean_last=math.nan)
    monkeypatch.setattr(index_store, "get_scalar_stats", lambda run_ids, tags: {rid: {"t": nan} for rid in run_ids})
    r = client.get("/api/run/config", params={"id": RID})
    assert r.status_code == 200 and r.json()["config"] == {"a": None, "b": [1.0, None]}
    columns = ["config:a", "scalar:t", "scalar_max:t", "scalar_min:t", "scalar_mean:t"]
    r = client.get("/api/runs", params={"columns": columns})
    assert r.status_code == 200 and r.json()["runs"][0]["columns"] == dict.fromkeys(columns)


def series(values) -> ScalarSeries:
    values = np.asarray(values, dtype=np.float64)
    return ScalarSeries(np.arange(len(values), dtype=np.int64), np.arange(len(values), dtype=np.float64), values)


def test_scalar_statistics(settings, monkeypatch):
    scalars = {"T": series([1, 5, 3]), "L": series(np.arange(150)),
               "N": series([1, math.nan, math.inf, 4, -math.inf, 2]), "E": series([math.nan, math.inf, -math.inf])}
    monkeypatch.setattr(RslRlAdapter, "read_scalars", lambda self, run_dir: scalars)
    index(settings)
    columns = [f"{kind}:{tag}" for tag in scalars for kind in ("scalar", "scalar_max", "scalar_min", "scalar_mean")]
    with TestClient(create_app(settings, start_scheduler=False, allowed_hosts=TEST_HOSTS)) as c:
        values = c.get("/api/runs", params={"columns": columns}).json()["runs"][0]["columns"]
    assert [values[f"{kind}:T"] for kind in ("scalar", "scalar_max", "scalar_min", "scalar_mean")] == [3, 5, 1, 3.0]
    assert [values[f"{kind}:L"] for kind in ("scalar", "scalar_max", "scalar_min")] == [149, 149, 0]
    assert values["scalar_mean:L"] == 99.5  # the mean of the last 100 points, 50 to 149
    assert [values[f"{kind}:N"] for kind in ("scalar", "scalar_max", "scalar_min")] == [2, 4, 1]
    assert values["scalar_mean:N"] == pytest.approx(7 / 3)
    assert [values[f"{kind}:E"] for kind in ("scalar", "scalar_max", "scalar_min", "scalar_mean")] == [None] * 4


def test_unknown_column_kind_is_null(client):
    columns = ["scalar_median:Train/mean_reward", "nope", "scalar_max:nope"]
    [r] = client.get("/api/runs", params={"columns": columns}).json()["runs"]
    assert r["columns"] == dict.fromkeys(columns)


def test_damaged_scalar_file_gives_empty_and_reindexes(settings, tmp_path, caplog):
    root = tmp_path / "runs"
    for name in ("2026-10-09_13-32-35_a", "2026-10-09_13-32-35_b"):
        shutil.copytree(FIXTURE_RUN, root / EXP / name)
    s = replace(settings, sources=(SourceCfg(name="loc", kind="local", adapter="rslrl", host=None,
                                             runs_path=str(root), skip=()),))
    bad, good = f"loc/{EXP}/2026-10-09_13-32-35_a", f"loc/{EXP}/2026-10-09_13-32-35_b"
    index(s)
    path = version_dir(s.index_dir) / "scalars" / f"{hashlib.sha1(bad.encode()).hexdigest()[:16]}.npz"
    path.write_bytes(path.read_bytes()[:200])
    tags = ["Train/mean_reward"]
    with TestClient(create_app(s, start_scheduler=False, allowed_hosts=TEST_HOSTS)) as c:
        store = c.app.state.index
        assert store.get_scalars(bad, tags) == {}
        assert "could not read" in caplog.text
        r = c.get("/api/scalars", params={"ids": [bad, good], "tags": tags})
        assert r.status_code == 200 and r.json()[bad] == {} and len(r.json()[good]["Train/mean_reward"]["steps"]) == 48
        assert build_index(s, store, now=2e9) == {"indexed": 1, "skipped": 1, "errors": 0, "unavailable": False}
        assert len(store.get_scalars(bad, tags)["Train/mean_reward"].steps) == 48


# Review Focus 5
def test_video_range_request(client, settings):
    data = bytes(range(256)) * 4
    folder = visualization_dir(settings, RID); folder.mkdir(parents=True)
    (folder / "a b #1%.mp4").write_bytes(data[:1000])
    r = client.get("/api/visualization", params={"id": RID, "name": "a b #1%.mp4"}, headers={"Range": "bytes=100-199"})
    assert r.status_code == 206 and len(r.content) == 100 and r.headers["content-type"] == "video/mp4"
    assert r.content == data[100:200] and r.headers["content-range"] == "bytes 100-199/1000"
    full = client.get("/api/visualization", params={"id": RID, "name": "a b #1%.mp4"})
    assert full.status_code == 200 and full.content == data[:1000] and full.headers["accept-ranges"] == "bytes"


def test_webm_content_type(client, settings):
    folder = visualization_dir(settings, RID); folder.mkdir(parents=True)
    (folder / "clip.webm").write_bytes(b"webm")
    r = client.get("/api/visualization", params={"id": RID, "name": "clip.webm"})
    assert r.status_code == 200 and r.headers["content-type"] == "video/webm" and r.content == b"webm"


@pytest.mark.parametrize(("name", "content_type"), [
    ("map_pca.png", "image/png"), ("photo.JPG", "image/jpeg"), ("photo.jpeg", "image/jpeg"), ("map.webp", "image/webp")])
def test_an_image_is_served_with_its_content_type(client, settings, name, content_type):
    """An image of a checkpoint is served like a video of it, under the content type of its suffix."""
    folder = visualization_dir(settings, RID) / "iter_009999"; folder.mkdir(parents=True)
    (folder / name).write_bytes(b"image bytes")
    r = client.get("/api/visualization", params={"id": RID, "name": name, "iteration": "9999"})
    assert r.status_code == 200 and r.headers["content-type"] == content_type and r.content == b"image bytes"
    assert "content-encoding" not in r.headers  # an image is compressed already
    assert client.get("/api/visualization", params={"id": RID, "name": name}).status_code == 404  # not an own file


# Review Focus 5
def test_video_name_cannot_leave_the_folder(client, settings):
    folder = visualization_dir(settings, RID); folder.mkdir(parents=True)
    (folder / "notes.txt").write_text("not a video")
    (folder.parent / "secret.mp4").write_bytes(b"secret")  # exists one level up
    (folder.parent / "x.mp4").write_bytes(b"secret")
    for name in ["../secret.mp4", "/etc/passwd", "sub/../../x.mp4", "notes.txt", "missing.mp4"]:
        assert client.get("/api/visualization", params={"id": RID, "name": name}).status_code == 404, name


def test_video_deleted_after_listing_is_404(client, settings, monkeypatch):
    monkeypatch.setattr("tracker.api.runs.list_visualizations", lambda s, run_id, iteration=None: ["gone.mp4"])
    assert client.get("/api/visualization", params={"id": RID, "name": "gone.mp4"}).status_code == 404


def test_job_log_without_log_is_empty(client):
    r = client.get("/api/run/job_log", params={"id": RID})
    assert r.status_code == 200 and r.json() == {"job_id": None, "text": ""}


@pytest.fixture
def ssh_settings(settings):
    """An ssh source `cl` with one mirrored run `myrun` and its job log (job 123), read by the test
    lab's launcher `jobs`."""
    src = SourceCfg(name="cl", kind="ssh", adapter="rslrl", host="h", runs_path="/remote/runs",
                    skip=("logs",), scheduler="jobs", launcher=PROFILE.launchers()["jobs"],
                    launcher_options={"logs_path": "/remote/runs/logs"})
    s = replace(settings, sources=(src,), profile=PROFILE)
    shutil.copytree(FIXTURE_RUN, s.runs_root(src) / EXP / "2026-10-09_13-32-35_myrun")
    logs = jobs.logs_root(s, src); logs.mkdir(parents=True)
    (logs / "T_myrun_123.log").write_text("started: 2026-10-09T13:30:00\n"
                                          + "".join(f"line {i}\n" for i in range(300)))
    (logs / "T_myrun_99.log").write_text("started: 2026-10-09T12:00:00\nold job\n")  # outside the window
    index(s)
    return s


def test_job_log(ssh_settings):
    rid = f"cl/{EXP}/2026-10-09_13-32-35_myrun"
    with TestClient(create_app(ssh_settings, start_scheduler=False, allowed_hosts=TEST_HOSTS)) as c:
        j = c.get("/api/run/job_log", params={"id": rid}).json()
        assert j["job_id"] == "123" and j["text"].splitlines() == [f"line {i}" for i in range(100, 300)]
        j = c.get("/api/run/job_log", params={"id": rid, "lines": 2}).json()
        assert j == {"job_id": "123", "text": "line 298\nline 299\n"}
        # the log file is gone since the last index build
        (jobs.logs_root(ssh_settings, ssh_settings.sources[0]) / "T_myrun_123.log").unlink()
        r = c.get("/api/run/job_log", params={"id": rid})
        assert r.status_code == 200 and r.json() == {"job_id": None, "text": ""}


def test_job_log_uses_the_indexed_job_id(ssh_settings):
    # A log that would now match better (a closer start) does not replace the job found at indexing.
    logs = jobs.logs_root(ssh_settings, ssh_settings.sources[0])
    (logs / "T_myrun_456.log").write_text("started: 2026-10-09T13:31:00\nother job\n")
    rid = f"cl/{EXP}/2026-10-09_13-32-35_myrun"
    assert indexed_run(ssh_settings, rid).job_id == "123"
    with TestClient(create_app(ssh_settings, start_scheduler=False, allowed_hosts=TEST_HOSTS)) as c:
        j = c.get("/api/run/job_log", params={"id": rid, "lines": 1}).json()
        assert j == {"job_id": "123", "text": "line 299\n"}
        [run] = [r for r in c.get("/api/runs").json()["runs"] if r["run_id"] == rid]
        assert run["job_id"] == "123" and "slurm_job_id" not in run
        assert c.get("/api/run/slurm_log", params={"id": rid}).status_code == 404


def test_job_log_is_matched_when_the_index_has_no_job_id(ssh_settings):
    logs = jobs.logs_root(ssh_settings, ssh_settings.sources[0])
    for log in logs.iterdir():
        log.unlink()
    index(ssh_settings)  # the run now has no job ID
    rid = f"cl/{EXP}/2026-10-09_13-32-35_myrun"
    assert indexed_run(ssh_settings, rid).job_id is None
    (logs / "T_myrun_77.log").write_text("started: 2026-10-09T13:30:00\nlate log\n")
    with TestClient(create_app(ssh_settings, start_scheduler=False, allowed_hosts=TEST_HOSTS)) as c:
        j = c.get("/api/run/job_log", params={"id": rid}).json()
        assert j == {"job_id": "77", "text": "started: 2026-10-09T13:30:00\nlate log\n"}


def test_job_log_of_a_deleted_longer_named_run_is_not_matched(ssh_settings):
    logs = jobs.logs_root(ssh_settings, ssh_settings.sources[0])
    for log in logs.iterdir():
        log.unlink()
    index(ssh_settings)  # the run now has no job ID
    rid = f"cl/{EXP}/2026-10-09_13-32-35_myrun"
    (logs / "T_x_myrun_77.log").write_text("started: 2026-10-09T13:30:00\nx_myrun's log\n")
    with TestClient(create_app(ssh_settings, start_scheduler=False, allowed_hosts=TEST_HOSTS)) as c:
        c.app.state.annotations.mark_deleted([f"cl/{EXP}/2026-10-09_13-32-30_x_myrun"], 0.0)  # files gone
        j = c.get("/api/run/job_log", params={"id": rid}).json()
        assert j == {"job_id": None, "text": ""}


def test_job_log_when_tail_finds_no_file(ssh_settings, monkeypatch):
    # the log is listed, but its file is gone when its tail is read
    read_log = jobs.read_log
    monkeypatch.setattr(jobs, "read_log", lambda path: replace(read_log(path), path=path.with_name("gone.log")))
    with TestClient(create_app(ssh_settings, start_scheduler=False, allowed_hosts=TEST_HOSTS)) as c:
        r = c.get("/api/run/job_log", params={"id": f"cl/{EXP}/2026-10-09_13-32-35_myrun"})
        assert r.status_code == 200 and r.json() == {"job_id": None, "text": ""}


def test_job_log_of_source_no_longer_configured(ssh_settings):
    app = create_app(replace(ssh_settings, sources=()), start_scheduler=False, allowed_hosts=TEST_HOSTS)
    with TestClient(app) as c:
        r = c.get("/api/run/job_log", params={"id": f"cl/{EXP}/2026-10-09_13-32-35_myrun"})
        assert r.status_code == 200 and r.json() == {"job_id": None, "text": ""}


def test_spa_fallback_and_api_404(settings, tmp_path):
    index(settings)
    dist = tmp_path / "frontend" / "dist"; (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>app</html>")
    (dist / "assets" / "app.js").write_text("console.log(1)")
    app = create_app(settings, frontend_dir=dist, start_scheduler=False, allowed_hosts=TEST_HOSTS)
    with TestClient(app) as c:
        assert (dist / "assets" / ".." / ".." / ".." / "config.toml").is_file()  # written by `settings`
        for path in ["/", "/runs/whatever", "/index.html", "/assets/missing.js", "/assets/..%2F..%2F..%2Fconfig.toml"]:
            r = c.get(path)
            assert r.status_code == 200 and r.text == "<html>app</html>", path
            assert r.headers["cache-control"] == "no-cache", path
        r = c.get("/assets/app.js")
        assert r.text == "console.log(1)" and "cache-control" not in r.headers


def test_unknown_api_path_is_404_for_every_method(settings, tmp_path):
    dist = tmp_path / "frontend" / "dist"; dist.mkdir(parents=True)
    (dist / "index.html").write_text("<html>app</html>")
    app = create_app(settings, frontend_dir=dist, start_scheduler=False, allowed_hosts=TEST_HOSTS)
    with TestClient(app) as c:
        for method in ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]:
            for path in ["/api", "/api/", "/api/nope", "/api/run/nope"]:
                r = c.request(method, path)
                assert r.status_code == 404, (method, path)
                if method != "HEAD":
                    assert r.json() == {"detail": "Not Found"}, (method, path)


def test_catch_all_routes_do_not_hide_api_routes(settings, tmp_path):
    dist = tmp_path / "frontend" / "dist"; dist.mkdir(parents=True)
    (dist / "index.html").write_text("<html>app</html>")
    app = create_app(settings, frontend_dir=dist, start_scheduler=False, allowed_hosts=TEST_HOSTS)
    with TestClient(app) as c:
        for path in ["/api/runs", "/api/tags", "/api/sync/status"]:  # one route of each router
            r = c.get(path)
            assert r.status_code == 200 and r.headers["content-type"] == "application/json", path
        assert c.put("/api/settings/pinned_curves", json={"value": []}).status_code == 200


def test_frontend_not_built(client):
    for path in ["/", "/runs/whatever"]:
        r = client.get(path)
        assert r.status_code == 200 and "frontend is not built" in r.text and r.headers["content-type"].startswith("text/plain")
        assert r.headers["cache-control"] == "no-cache"
    assert client.get("/api/nope").status_code == 404


def test_frontend_not_built_names_the_folder_it_looked_in(settings, tmp_path):
    missing = tmp_path / "somewhere" / "dist"
    app = create_app(settings, frontend_dir=missing, start_scheduler=False, allowed_hosts=TEST_HOSTS)
    with TestClient(app) as c:
        r = c.get("/")
        assert "frontend is not built" in r.text and str(missing) in r.text


def test_find_frontend_prefers_the_copy_bundled_in_the_package(tmp_path):
    package = tmp_path / "site-packages" / "tracker"
    (package / "web").mkdir(parents=True)
    (package / "web" / "index.html").write_text("<html>app</html>")
    assert find_frontend(package) == package / "web"


def test_find_frontend_falls_back_to_the_checkout_build(tmp_path):
    package = tmp_path / "repo" / "src" / "tracker"
    package.mkdir(parents=True)  # no web/: a source checkout, not an installed wheel
    assert find_frontend(package) == tmp_path / "repo" / "frontend" / "dist"


def test_stores_are_closed_on_shutdown(settings):
    index(settings)
    app = create_app(settings, start_scheduler=False, allowed_hosts=TEST_HOSTS)
    with TestClient(app) as c:
        assert c.get("/api/runs").status_code == 200
    with pytest.raises(sqlite3.ProgrammingError):
        app.state.index.list_runs()
    with pytest.raises(sqlite3.ProgrammingError):
        app.state.annotations.get(RID)


def test_annotations_are_closed_when_closing_the_index_fails(settings, monkeypatch):
    app = create_app(settings, start_scheduler=False, allowed_hosts=TEST_HOSTS)

    def broken():
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(app.state.index, "close", broken)
    with pytest.raises(sqlite3.OperationalError):
        with TestClient(app):
            pass
    with pytest.raises(sqlite3.ProgrammingError):
        app.state.annotations.get(RID)


def test_cli_serve_runs_uvicorn_on_configured_host_and_port(settings, tmp_path, monkeypatch):
    config = tmp_path / "config.toml"  # written by the settings fixture
    monkeypatch.setenv("TRACKER_CONFIG", str(config))
    calls = []
    monkeypatch.setattr("uvicorn.run", lambda app, **kwargs: calls.append((app, kwargs)))
    logging_calls = []
    monkeypatch.setattr("logging.basicConfig", lambda **kwargs: logging_calls.append(kwargs))
    tensorboard = logging.getLogger("tensorboard")
    previous = tensorboard.level
    try:
        assert main(["serve"]) == 0
        # The root level is INFO, for the tracker's lines; tensorboard's INFO lines (one "No path
        # found after ..." per run and index build) are left out.
        assert tensorboard.level == logging.WARNING
    finally:
        tensorboard.setLevel(previous)
    assert logging_calls == [{"level": logging.INFO, "format": "%(levelname)s %(name)s: %(message)s"}]
    [(app, kwargs)] = calls
    try:
        # A pending chat approval (an open request) must not hold up a stop or restart.
        assert kwargs == {"host": "127.0.0.1", "port": 8000, "timeout_graceful_shutdown": 5}
        # found from the code, not next to the config file (which may be anywhere)
        assert app.state.frontend_dir == REPO / "frontend" / "dist"
        assert app.state.settings.state_dir == settings.state_dir
    finally:  # uvicorn did not run the app, so its lifespan did not close the stores
        app.state.index.close()
        app.state.annotations.close()


def test_only_loopback_host_names_are_accepted(settings):
    # Against DNS rebinding: a page on another site that resolves its name to 127.0.0.1 sends
    # its own name in the Host header. The port is not part of the check.
    app = create_app(settings, start_scheduler=False)  # the production host list
    with TestClient(app, base_url="http://localhost:8000") as c:
        for host in ["localhost:8000", "127.0.0.1:8000", "localhost", "127.0.0.1:8765", "LOCALHOST:8000"]:
            assert c.get("/api/runs", headers={"Host": host}).status_code == 200, host
        for host in ["evil.example", "evil.example:8000", "testserver", "0.0.0.0:8000", "localhost.evil.example"]:
            r = c.get("/api/runs", headers={"Host": host})
            assert r.status_code == 400 and r.text == "Invalid host header", host
        assert c.get("/", headers={"Host": "evil.example"}).status_code == 400


WRITES = [("/api/sync/run", None), ("/api/runs/delete", {"ids": []}), ("/api/runs/purge", {"ids": []}),
          ("/api/server/restart", {"confirm": True})]


@pytest.fixture
def write_client(client, monkeypatch):
    """`client` with the sync and the restart replaced by recorders; yields (client, started)."""
    from tracker.api import serverapi
    started = []
    monkeypatch.setattr(client.app.state.sync_runner, "trigger", lambda: started.append("sync") or True)
    monkeypatch.setattr(serverapi, "service_unit", lambda: "experiment-tracker.service")
    monkeypatch.setattr(serverapi.subprocess, "Popen", lambda cmd, **kwargs: started.append("restart"))
    return client, started


@pytest.mark.parametrize("path, body", WRITES)
def test_cross_site_post_rejected(write_client, path, body):
    client, started = write_client
    for headers in [{"Origin": "https://evil.example"}, {"Origin": "null"}, {"Origin": "http://localhost.evil.example"},
                    {"Origin": "https://localhost:8000"}, {"Sec-Fetch-Site": "cross-site"},
                    {"Origin": "http://localhost:8000", "Sec-Fetch-Site": "cross-site"},
                    # another page on this machine (another port) is refused as well
                    {"Origin": "http://127.0.0.1:5173"}, {"Origin": "http://localhost:9000"},
                    {"Sec-Fetch-Site": "same-site"}]:
        r = client.post(path, json=body, headers=headers)
        assert r.status_code == 403 and r.json() == {"detail": "cross-site request refused"}, headers
    assert started == []
    for headers in [{"Origin": "http://localhost:8000"}, {"Origin": "http://127.0.0.1:8000"}, {},
                    {"Sec-Fetch-Site": "same-origin"}, {"Sec-Fetch-Site": "none"}]:
        r = client.post(path, json=body, headers=headers)
        assert r.status_code < 300, (headers, r.text)


def test_cross_site_reads_pass(client):
    r = client.get("/api/runs", headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 200


def test_scalars_are_compressed(client):
    r = client.get("/api/scalars", params={"ids": [RID], "tags": ["Train/mean_reward"]},
                   headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200 and r.headers["content-encoding"] == "gzip"
    assert len(r.json()[RID]["Train/mean_reward"]["steps"]) == 48


def test_video_not_compressed_and_range_works(client, settings):
    folder = visualization_dir(settings, RID); folder.mkdir(parents=True)
    (folder / "a.mp4").write_bytes(b"\0" * 5000)
    r = client.get("/api/visualization", params={"id": RID, "name": "a.mp4"},
                   headers={"Accept-Encoding": "gzip", "Range": "bytes=0-9"})
    assert r.status_code == 206 and r.content == b"\0" * 10 and "content-encoding" not in r.headers
