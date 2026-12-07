"""Deleting runs: the trash functions and their API routes."""

import os
import shutil
import time
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tracker import trash
from tracker.annotations import AnnotationStore
from tracker.api.app import create_app
from tracker.config import SourceCfg
from tracker.index import IndexStore
from tracker.indexer import build_index

TEST_HOSTS = ["testserver"]
FIXTURE_RUN = Path(__file__).parent / "fixtures" / "runs" / "g1_push" / "2026-10-09_13-32-35"
LOCAL = "fx/g1_push/2026-10-09_13-32-35"  # read in place
COPY = "cl/g1_push/2026-10-09_13-32-35"  # mirrored from an ssh source
COPY2 = "cl/g1_push/2026-10-09_14-00-00_other"
DAY = 86400.0


@pytest.fixture
def settings(settings, tmp_path):
    """The local source `fx` on a copy of the fixture runs (deleting moves its folders), plus an
    ssh source `cl` with two mirrored runs; COPY has a video."""
    local_root = tmp_path / "logs"
    shutil.copytree(FIXTURE_RUN.parent.parent, local_root)
    [fx] = settings.sources
    src = SourceCfg(name="cl", kind="ssh", adapter="rslrl", host="h", runs_path="/remote/runs",
                    skip=())
    settings = replace(settings, sources=(replace(fx, runs_path=str(local_root)), src))
    for run_id in (COPY, COPY2):
        shutil.copytree(FIXTURE_RUN, settings.mirror_runs / run_id)
    (settings.visualizations_root / COPY).mkdir(parents=True)
    (settings.visualizations_root / COPY / "a.mp4").write_bytes(b"video")
    return settings


@pytest.fixture
def client(settings):
    store = IndexStore(settings.index_dir)
    try:
        build_index(settings, store, now=2e9)
    finally:
        store.close()
    with TestClient(create_app(settings, start_scheduler=False, allowed_hosts=TEST_HOSTS)) as c:
        yield c


@pytest.fixture
def annotations(settings):
    store = AnnotationStore(settings.annotations_db, settings.backups_dir)
    yield store
    store.close()


def run_ids(client) -> set[str]:
    return {r["run_id"] for r in client.get("/api/runs").json()["runs"]}


def wait_for_jobs(client) -> None:
    assert client.app.state.sync_runner.wait(10)


def local_folder(settings) -> Path:
    return Path(settings.sources[0].runs_path) / "g1_push" / "2026-10-09_13-32-35"


def trashed_folder(settings) -> Path:
    return Path(settings.sources[0].runs_path) / trash.TRASH_DIR / "g1_push" / "2026-10-09_13-32-35"


def test_every_run_is_deletable_and_local_ones_say_so(client):
    runs = client.get("/api/runs").json()["runs"]
    assert {r["run_id"]: (r["deletable"], r["local"]) for r in runs} == {
        LOCAL: (True, True), COPY: (True, False), COPY2: (True, False)}
    for bad in ["cl/g1_push", "cl/../x", "nope/e/r", "cl/e/r/x/extra"]:
        assert client.post("/api/runs/delete", json={"ids": [COPY, bad]}).status_code == 400
    assert run_ids(client) == {LOCAL, COPY, COPY2}  # nothing was deleted


def test_a_folder_that_is_no_indexed_run_cannot_be_deleted(client, settings):
    """A well-formed ID of a source is not enough: only runs in the index can be deleted, so the
    route cannot move (and later purge) any other two-level folder under a local source."""
    other = Path(settings.sources[0].runs_path) / "g1_push" / "not_a_run"
    other.mkdir()
    (other / "keep.txt").write_text("mine")
    r = client.post("/api/runs/delete", json={"ids": ["fx/g1_push/not_a_run"]})
    assert r.status_code == 400 and "no run" in r.json()["detail"]
    assert (other / "keep.txt").read_text() == "mine"
    assert client.get("/api/runs/deleted").json() == []


def test_deleting_a_local_run_moves_its_folder_to_the_trash_and_restore_moves_it_back(client, settings):
    client.put("/api/run/note", json={"id": LOCAL, "text": "keep me"})
    r = client.post("/api/runs/delete", json={"ids": [LOCAL]})
    assert r.status_code == 200
    [deleted] = r.json()
    assert deleted["run_id"] == LOCAL and deleted["local"] is True and deleted["purged_at"] is None
    assert not local_folder(settings).exists()
    assert (trashed_folder(settings) / "params").is_dir()
    assert run_ids(client) == {COPY, COPY2}

    # an index build neither brings it back nor takes the trash for an experiment
    assert client.app.state.sync_runner.trigger_index()
    wait_for_jobs(client)
    assert run_ids(client) == {COPY, COPY2}

    assert client.post("/api/runs/restore", json={"ids": [LOCAL]}).json() == []
    wait_for_jobs(client)
    assert (local_folder(settings) / "params").is_dir()
    assert not (Path(settings.sources[0].runs_path) / trash.TRASH_DIR).exists()  # the empty trash goes
    assert run_ids(client) == {LOCAL, COPY, COPY2}
    assert client.get("/api/run", params={"id": LOCAL}).json()["annotations"]["note"] == "keep me"


def test_a_local_run_still_training_cannot_be_deleted(settings):
    events = next(local_folder(settings).glob("events.out.tfevents.*"))
    now = time.time()
    os.utime(events, (now, now))
    store = IndexStore(settings.index_dir)
    try:
        build_index(settings, store, now=now)
    finally:
        store.close()
    with TestClient(create_app(settings, start_scheduler=False, allowed_hosts=TEST_HOSTS)) as client:
        [local] = [r for r in client.get("/api/runs").json()["runs"] if r["run_id"] == LOCAL]
        if local["status"] != "running":
            pytest.skip(f"the fixture run counts as {local['status']}, not running")
        assert local["deletable"] is False
        r = client.post("/api/runs/delete", json={"ids": [COPY, LOCAL]})
        assert r.status_code == 400 and "still training" in r.json()["detail"]
        assert run_ids(client) == {LOCAL, COPY, COPY2}
    assert local_folder(settings).is_dir()


def test_a_folder_in_the_way_stops_the_delete_and_the_restore(client, settings):
    trashed_folder(settings).mkdir(parents=True)  # left over in the trash
    r = client.post("/api/runs/delete", json={"ids": [LOCAL]})
    assert r.status_code == 409 and "in the way" in r.json()["detail"]
    assert local_folder(settings).is_dir() and run_ids(client) == {LOCAL, COPY, COPY2}
    trashed_folder(settings).rmdir()

    assert client.post("/api/runs/delete", json={"ids": [LOCAL]}).status_code == 200
    local_folder(settings).mkdir()  # a new folder of the same name in the training folder
    r = client.post("/api/runs/restore", json={"ids": [LOCAL]})
    assert r.status_code == 409 and "in the way" in r.json()["detail"]
    assert (trashed_folder(settings) / "params").is_dir()
    assert [d["run_id"] for d in client.get("/api/runs/deleted").json()] == [LOCAL]


def test_move_to_trash_is_all_or_none(settings):
    other = Path(settings.sources[0].runs_path) / "g1_push" / "2026-10-09_14-00-00_other"
    shutil.copytree(local_folder(settings), other)
    (Path(settings.sources[0].runs_path) / trash.TRASH_DIR / "g1_push" / other.name).mkdir(parents=True)
    with pytest.raises(trash.TrashConflict):
        trash.move_to_trash(settings, [LOCAL, COPY, "fx/g1_push/" + other.name])
    assert local_folder(settings).is_dir() and other.is_dir()  # the first one was moved back
    assert not trashed_folder(settings).exists()


def test_purging_a_local_run_removes_its_trash_folder_and_it_cannot_be_restored(client, settings):
    (settings.visualizations_root / LOCAL).mkdir(parents=True)
    (settings.visualizations_root / LOCAL / "a.mp4").write_bytes(b"video")
    client.post("/api/runs/delete", json={"ids": [LOCAL]})
    assert client.post("/api/runs/purge", json={"ids": [LOCAL]}).status_code == 200
    assert not (Path(settings.sources[0].runs_path) / trash.TRASH_DIR).exists()
    assert not (settings.visualizations_root / LOCAL).exists()
    assert not local_folder(settings).exists()
    assert (Path(settings.sources[0].runs_path) / "g1_push").is_dir()  # the experiment folder stays
    r = client.post("/api/runs/restore", json={"ids": [LOCAL]})
    assert r.status_code == 400 and "no other copy" in r.json()["detail"]
    assert [d["run_id"] for d in client.get("/api/runs/deleted").json()] == [LOCAL]
    assert FIXTURE_RUN.is_dir()


def test_delete_hides_the_run_and_keeps_its_files_then_restore_brings_it_back(client, settings):
    client.put("/api/run/note", json={"id": COPY, "text": "keep me"})
    r = client.post("/api/runs/delete", json={"ids": [COPY]})
    assert r.status_code == 200
    [deleted] = r.json()
    assert deleted["run_id"] == COPY and deleted["purged_at"] is None
    assert deleted["purge_after"] == pytest.approx(deleted["deleted_at"] + 30 * DAY)
    assert run_ids(client) == {LOCAL, COPY2}
    assert client.get("/api/run", params={"id": COPY}).status_code == 404
    assert (settings.mirror_runs / COPY / "params").is_dir() and (settings.visualizations_root / COPY / "a.mp4").is_file()

    # an index build does not bring it back
    assert client.app.state.sync_runner.trigger_index()
    wait_for_jobs(client)
    assert run_ids(client) == {LOCAL, COPY2}
    assert client.get("/api/runs/deleted").json() == [deleted]

    assert client.post("/api/runs/restore", json={"ids": [COPY]}).json() == []
    wait_for_jobs(client)
    assert run_ids(client) == {LOCAL, COPY, COPY2}
    assert client.get("/api/run", params={"id": COPY}).json()["annotations"]["note"] == "keep me"


def test_purge_removes_the_files_and_keeps_the_run_deleted(client, settings):
    assert client.post("/api/runs/purge", json={"ids": [COPY]}).status_code == 404  # not deleted
    assert (settings.mirror_runs / COPY).is_dir()
    client.post("/api/runs/delete", json={"ids": [COPY]})
    r = client.post("/api/runs/purge", json={"ids": [COPY]})
    assert r.status_code == 200
    [record] = r.json()
    assert record["purged_at"] is not None and record["purge_after"] is None
    assert not (settings.mirror_runs / COPY).exists() and not (settings.visualizations_root / COPY).exists()
    assert (settings.mirror_runs / COPY2 / "params").is_dir()  # other runs are untouched
    assert FIXTURE_RUN.is_dir()
    assert client.app.state.annotations.deleted_run_ids() == {COPY}  # still kept out of the sync


def test_deleting_a_run_removes_its_video_folder_with_subfolders(settings, annotations):
    folder = settings.visualizations_root / COPY
    (folder / "iter_009999").mkdir()
    (folder / "iter_009999" / "mode_00.mp4").write_bytes(b"video")
    (folder / "iter_009999" / "render.json").write_text("{}")
    annotations.mark_deleted([COPY], 1000.0)
    assert trash.purge_expired(settings, annotations, now=1000.0 + 31 * DAY) == [COPY]
    assert not folder.exists() and (settings.visualizations_root / "cl" / "g1_push").is_dir()


def test_purge_expired_removes_only_runs_deleted_long_enough_ago(settings, annotations):
    annotations.mark_deleted([COPY], 1000.0)
    annotations.mark_deleted([COPY2], 1000.0 + 10 * DAY)
    assert trash.purge_expired(settings, annotations, now=1000.0 + 29 * DAY) == []
    assert (settings.mirror_runs / COPY).is_dir()
    assert trash.purge_expired(settings, annotations, now=1000.0 + 31 * DAY) == [COPY]
    assert not (settings.mirror_runs / COPY).exists() and not (settings.visualizations_root / COPY).exists()
    assert (settings.mirror_runs / COPY2).is_dir()
    assert trash.purge_expired(settings, annotations, now=1000.0 + 32 * DAY) == []  # not purged twice
    assert {d.run_id: d.purged_at for d in annotations.deleted_runs()} == {COPY: 1000.0 + 31 * DAY, COPY2: None}


def test_purge_expired_removes_files_that_came_back(settings, annotations):
    # "Remove files now" during a sync or a render: the folders come back after the purge.
    annotations.mark_deleted([COPY], 1000.0)
    trash.purge(settings, annotations, [COPY], now=2000.0)
    shutil.copytree(FIXTURE_RUN, settings.mirror_runs / COPY)
    (settings.visualizations_root / COPY).mkdir(parents=True)
    (settings.visualizations_root / COPY / "a.mp4").write_bytes(b"video")
    assert trash.purge_expired(settings, annotations, now=3000.0) == [COPY]
    assert not (settings.mirror_runs / COPY).exists() and not (settings.visualizations_root / COPY).exists()
    assert {d.run_id: d.purged_at for d in annotations.deleted_runs()} == {COPY: 2000.0}
    (settings.visualizations_root / COPY).mkdir(parents=True)  # only the video folder came back
    assert trash.purge_expired(settings, annotations, now=4000.0) == [COPY]
    assert not (settings.visualizations_root / COPY).exists()
    assert trash.purge_expired(settings, annotations, now=5000.0) == []  # nothing left to remove
    assert {d.run_id: d.purged_at for d in annotations.deleted_runs()} == {COPY: 2000.0}


def test_purged_runs_of_a_removed_source_are_left_alone(settings, annotations):
    annotations.mark_deleted(["gone/e/r"], 0.0)
    annotations.mark_purged(["gone/e/r"], 1.0)
    assert trash.purge_expired(settings, annotations, now=100 * DAY) == []


def test_purge_does_nothing_without_the_data_disk(settings, annotations, tmp_path):
    unmounted = replace(settings, require_mount=tmp_path / "not-a-mount")
    annotations.mark_deleted([COPY], 0.0)
    assert trash.purge_expired(unmounted, annotations, now=100 * DAY) == []
    with pytest.raises(OSError):
        trash.purge(unmounted, annotations, [COPY])
    assert (settings.mirror_runs / COPY).is_dir() and annotations.deleted_runs()[0].purged_at is None


def test_purge_expired_removes_a_local_run_from_the_trash_only(settings, annotations):
    trash.move_to_trash(settings, [LOCAL])
    annotations.mark_deleted([LOCAL], 0.0)
    assert trash.purge_expired(settings, annotations, now=1 * DAY) == []
    assert trashed_folder(settings).is_dir()
    assert trash.purge_expired(settings, annotations, now=100 * DAY) == [LOCAL]
    assert not trashed_folder(settings).exists()
    shutil.copytree(FIXTURE_RUN, local_folder(settings))  # put back by hand: never touched
    assert trash.purge_expired(settings, annotations, now=101 * DAY) == []
    assert local_folder(settings).is_dir()


def test_the_sync_job_purges_and_passes_the_deleted_runs_to_the_sync(client, settings, monkeypatch):
    excluded = []
    monkeypatch.setattr("tracker.pipeline.sync_all", lambda s, *, exclude: excluded.append(exclude) or [])
    client.app.state.annotations.mark_deleted([COPY], 0.0)  # long ago
    client.post("/api/runs/delete", json={"ids": [COPY2]})
    client.app.state.sync_runner.run_blocking()
    assert excluded == [frozenset({COPY, COPY2})]
    assert not (settings.mirror_runs / COPY).exists() and (settings.mirror_runs / COPY2).is_dir()
    assert run_ids(client) == {LOCAL}


def test_a_local_run_in_a_worktree_folder_goes_to_the_trash_and_back(settings):
    root = Path(settings.sources[0].runs_path)
    folder = root / "skills" / "g1_push_skills" / "2026-10-09_13-32-35"
    shutil.copytree(FIXTURE_RUN, folder)
    run_id = "fx/skills/g1_push_skills/2026-10-09_13-32-35"
    store = IndexStore(settings.index_dir)
    try:
        build_index(settings, store, now=2e9)
    finally:
        store.close()
    with TestClient(create_app(settings, start_scheduler=False, allowed_hosts=TEST_HOSTS)) as client:
        assert run_id in run_ids(client)
        assert client.post("/api/runs/delete", json={"ids": [run_id]}).status_code == 200
        assert not folder.exists()
        assert (root / trash.TRASH_DIR / "skills" / "g1_push_skills" / folder.name / "params").is_dir()
        assert client.post("/api/runs/restore", json={"ids": [run_id]}).json() == []
        wait_for_jobs(client)
        assert (folder / "params").is_dir()
        assert not (root / trash.TRASH_DIR).exists()  # the empty worktree and experiment folders go too
        assert run_id in run_ids(client)

