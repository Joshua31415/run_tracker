import json
import logging
import math
import shutil
import sqlite3
import threading
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from testlab import PROFILE, jobs

from tracker.adapters import get_adapter
from tracker.adapters.rslrl import RslRlAdapter
from tracker.cli import main
from tracker.config import Settings, SourceCfg
from tracker.index import (
    SCHEMA_VERSION,
    DamagedIndex,
    IndexStore,
    OutdatedIndex,
    ScalarStats,
    downsample,
    remove_other_versions,
    version_dir,
)
from tracker.indexer import build_index
from tracker.models import ScalarSeries
from tracker.sync import STATE_FILE
from tracker.visualizations import list_visualizations, visualization_dir

FIXTURE_RUN = Path(__file__).parent / "fixtures" / "runs" / "g1_push" / "2026-10-09_13-32-35"
RID = "fx/g1_push/2026-10-09_13-32-35"
EXP, DIR = "g1_push", "2026-10-09_13-32-35"
OK = {"indexed": 1, "skipped": 0, "errors": 0, "unavailable": False}


def make_settings(tmp_path: Path, *sources: SourceCfg) -> Settings:
    return Settings(
        data_root=tmp_path / "data", state_dir=tmp_path / "state", require_mount=None,
        host="127.0.0.1", port=8000,
        sync_cron="0 7 * * *", running_window_min=15, job_match_window_min=30,
        default_diff_ignore_keys=(), default_table_columns=(), default_pinned_curves=(),
        sources=sources,
    )


def local_source(path: Path, name: str = "loc", skip: tuple[str, ...] = ()) -> SourceCfg:
    return SourceCfg(name=name, kind="local", adapter="rslrl", host=None, runs_path=str(path),
                     skip=skip)


def copy_run(root: Path, experiment: str = EXP, dir_name: str = DIR) -> Path:
    dest = root / experiment / dir_name
    shutil.copytree(FIXTURE_RUN, dest)
    return dest


def local_setup(tmp_path: Path) -> tuple[Settings, IndexStore, Path]:
    root = tmp_path / "runs"
    copy_run(root)
    settings = make_settings(tmp_path, local_source(root))
    return settings, IndexStore(settings.index_dir), root


def test_build_index_lists_fixture_run(settings):
    store = IndexStore(settings.index_dir); stats = build_index(settings, store, now=2e9)
    r = store.get_run(RID)
    assert stats["indexed"] == 1 and r.experiment == "g1_push" and r.display_name == "2026-10-09_13-32-35"
    assert r.started == "2026-10-09T13:32:35" and r.last_iteration == 47 and r.max_iterations == 3000
    assert r.status == "stopped" and len(r.scalar_tags) == 17 and r.visualization_count == 0 and r.error is None
    assert store.get_config(RID)["env.rewards.box_tip.weight"] == 1.0
    assert store.get_config_values([RID], ["agent.max_iterations", "nope"]) == {RID: {"agent.max_iterations": 3000, "nope": None}}
    assert store.get_reward_terms(RID)[0].name == "box_tip"
    assert store.get_scalar_stats([RID], ["Train/mean_reward"])[RID]["Train/mean_reward"].last is not None


def test_stored_values_match_the_adapter(settings):
    store = IndexStore(settings.index_dir); build_index(settings, store, now=2e9)
    a = get_adapter("rslrl")
    assert store.get_config(RID) == a.load_config(FIXTURE_RUN)  # lists, numbers, strings, bools, null
    assert store.get_reward_terms(RID) == a.reward_terms(a.load_config(FIXTURE_RUN))
    r = store.get_run(RID)
    assert (r.run_id, r.source, r.dir_name, r.run_name, r.job_id, r.status_as_of) == (
        RID, "fx", DIR, "", None, 2e9)
    original = a.read_scalars(FIXTURE_RUN)
    stored = store.get_scalars(RID, list(original))
    assert set(stored) == set(original) == set(r.scalar_tags)
    for tag, s in original.items():
        assert np.array_equal(stored[tag].steps, s.steps)
        assert np.array_equal(stored[tag].wall_times, s.wall_times)
        assert np.array_equal(stored[tag].values, s.values)
    values = original["Train/mean_reward"].values
    stats = store.get_scalar_stats([RID], ["Train/mean_reward"])[RID]["Train/mean_reward"]
    assert stats.last == pytest.approx(float(values[-1]))
    assert (stats.max, stats.min) == (pytest.approx(float(values.max())), pytest.approx(float(values.min())))
    assert stats.mean_last == pytest.approx(float(values[-100:].mean()))


def test_unknown_ids_tags_and_keys(settings):
    store = IndexStore(settings.index_dir); build_index(settings, store, now=2e9)
    assert store.get_run("nope") is None and store.get_config("nope") == {}
    assert store.get_reward_terms("nope") == [] and store.get_scalars("nope", ["x"]) == {}
    assert list(store.get_scalars(RID, ["Train/mean_reward", "nope"])) == ["Train/mean_reward"]
    assert store.get_scalar_stats([RID, "nope"], ["nope"]) == {RID: {"nope": ScalarStats()}, "nope": {"nope": ScalarStats()}}
    assert "agent.max_iterations" in store.all_config_keys() and len(store.all_scalar_tags()) == 17
    assert store.get_configs([RID, "nope"]) == {RID: store.get_config(RID), "nope": {}}
    assert store.get_configs([]) == {}


def test_get_scalars_and_downsample(settings):
    store = IndexStore(settings.index_dir); build_index(settings, store, now=2e9)
    s = store.get_scalars(RID, ["Train/mean_reward"])["Train/mean_reward"]; assert len(s.steps) == 48
    d = store.get_scalars(RID, ["Train/mean_reward"], max_points=10)["Train/mean_reward"]
    assert len(d.steps) <= 11 and d.steps[-1] == 47 and d.steps[0] == 0


def test_downsample_keeps_short_series_and_last_point():
    s = ScalarSeries(np.arange(5, dtype=np.int64), np.zeros(5), np.arange(5, dtype=np.float64))
    assert downsample(s, 5) is s
    d = downsample(s, 2)
    assert list(d.steps) == [0, 4] and list(d.values) == [0.0, 4.0] and len(d.wall_times) == 2
    with pytest.raises(ValueError):
        downsample(s, 0)


def test_downsample_keeps_evenly_spaced_points():
    n = 100
    s = ScalarSeries(np.arange(n, dtype=np.int64) * 10, np.zeros(n), np.arange(n, dtype=np.float64))
    d = downsample(s, 10)
    assert list(d.steps) == [10 * i for i in np.unique(np.round(np.linspace(0, n - 1, 10)).astype(int))]
    assert len(d.steps) == 10 and d.steps[0] == 0 and d.steps[-1] == 990
    assert len(downsample(s, 99).steps) == 99  # the old stride kept only 51 points here
    assert list(downsample(s, 1).steps) == [0, 990]  # first and last, even for max_points=1


def test_get_scalars_when_scalar_file_disappears(settings, monkeypatch):
    store = IndexStore(settings.index_dir); build_index(settings, store, now=2e9)

    def gone(*args, **kwargs):  # the file vanished between the check and the read (e.g. a rebuild)
        raise FileNotFoundError("gone")

    monkeypatch.setattr(np, "load", gone)
    assert store.get_scalars(RID, ["Train/mean_reward"]) == {}


def test_bad_max_points_is_not_taken_for_a_damaged_file(settings):
    store = IndexStore(settings.index_dir); build_index(settings, store, now=2e9)
    with pytest.raises(ValueError):
        store.get_scalars(RID, ["Train/mean_reward"], max_points=0)
    assert store.get_fingerprint(RID) is not None


def test_index_store_close(settings):
    store = IndexStore(settings.index_dir)
    store.close()
    with pytest.raises(sqlite3.ProgrammingError):
        store.list_runs()


def test_second_build_skips_unchanged_runs(settings):
    store = IndexStore(settings.index_dir)
    build_index(settings, store, now=2e9)
    assert build_index(settings, store, now=2e9) == {"indexed": 0, "skipped": 1, "errors": 0, "unavailable": False}
    assert store.get_run(RID).last_iteration == 47 and len(store.get_scalars(RID, ["Train/mean_reward"])) == 1


def test_changed_run_is_read_again(tmp_path):
    settings, store, root = local_setup(tmp_path)
    build_index(settings, store, now=2e9)
    (root / EXP / DIR / "params" / "agent.yaml").write_text("max_iterations: 10\n")
    assert build_index(settings, store, now=2e9)["indexed"] == 1
    rid = f"loc/{EXP}/{DIR}"
    assert store.get_run(rid).max_iterations == 10 and store.get_config(rid)["agent.max_iterations"] == 10
    assert store.get_run(rid).status == "finished"  # last iteration 47 >= 10 - 1


def test_status_is_recomputed_even_when_skipped(settings):
    store = IndexStore(settings.index_dir)
    build_index(settings, store, now=2e9)
    events_mtime = get_adapter("rslrl").events_mtime(FIXTURE_RUN)
    stats = build_index(settings, store, now=events_mtime + 60)
    r = store.get_run(RID)
    assert stats["skipped"] == 1 and r.status_as_of == events_mtime + 60 and r.status == "running"


def test_skip_folders_are_not_experiments(tmp_path):
    root = tmp_path / "runs"
    copy_run(root)
    copy_run(root, experiment="logs")  # looks like a run, but `logs` is skipped
    (root / EXP / "not_a_run").mkdir()
    (root / EXP / "file.txt").write_text("x")
    settings = make_settings(tmp_path, local_source(root, skip=("logs",)))
    store = IndexStore(settings.index_dir)
    build_index(settings, store, now=2e9)
    assert [r.run_id for r in store.list_runs()] == [f"loc/{EXP}/{DIR}"]


def test_visualizations_are_counted(settings):
    folder = visualization_dir(settings, RID)
    assert folder == settings.visualizations_root / "fx" / EXP / DIR
    folder.mkdir(parents=True)
    for name in ["b.webm", "a.mp4", "c.txt"]:
        (folder / name).write_bytes(b"")
    (folder / "d.mp4").mkdir()  # a folder is not a video
    store = IndexStore(settings.index_dir); build_index(settings, store, now=2e9)
    assert store.get_run(RID).visualization_count == 2 and list_visualizations(settings, RID) == ["a.mp4", "b.webm"]
    (folder / "e.mp4").write_bytes(b"")
    (folder / "f.png").write_bytes(b"")  # an image counts like a video
    build_index(settings, store, now=2e9)  # skipped run, count recomputed
    assert store.get_run(RID).visualization_count == 4


def test_visualization_count_is_the_latest_groups(settings):
    folder = visualization_dir(settings, RID)
    for iteration, names in ((100, ["a.mp4"]), (200, ["a.mp4", "b.mp4", "map.png"])):
        (folder / f"iter_{iteration:06d}").mkdir(parents=True)
        for name in names:
            (folder / f"iter_{iteration:06d}" / name).write_bytes(b"")
    (folder / "mine.mp4").write_bytes(b"")
    store = IndexStore(settings.index_dir); build_index(settings, store, now=2e9)
    assert store.get_run(RID).visualization_count == 3


def test_list_visualizations_without_folder(settings):
    assert list_visualizations(settings, RID) == []


def test_run_removed_from_disk_leaves_index(tmp_path):
    settings, store, root = local_setup(tmp_path)
    copy_run(root, dir_name="2026-10-10_00-00-00_keep")
    build_index(settings, store, now=2e9)
    rid = f"loc/{EXP}/{DIR}"
    assert store.get_run(rid) is not None
    shutil.rmtree(root / EXP / DIR)
    build_index(settings, store, now=2e9)
    assert store.get_run(rid) is None and store.get_config(rid) == {} and store.get_scalars(rid, ["Train/mean_reward"]) == {}
    assert [r.run_id for r in store.list_runs()] == [f"loc/{EXP}/2026-10-10_00-00-00_keep"]
    assert len(list((version_dir(settings.index_dir) / "scalars").glob("*.npz"))) == 1


def test_missing_local_runs_path_keeps_its_runs(tmp_path):
    settings, store, root = local_setup(tmp_path)
    build_index(settings, store, now=2e9)
    root.rename(tmp_path / "moved")
    assert build_index(settings, store, now=2e9) == {"indexed": 0, "skipped": 0, "errors": 0, "unavailable": False}
    assert store.get_run(f"loc/{EXP}/{DIR}") is not None


def test_unmounted_data_root_leaves_index_untouched(settings, tmp_path):
    store = IndexStore(settings.index_dir); build_index(settings, store, now=2e9)
    plain = tmp_path / "not_a_mount"; plain.mkdir()
    unmounted = replace(settings, require_mount=plain)
    assert build_index(unmounted, store, now=3e9) == {"indexed": 0, "skipped": 0, "errors": 0, "unavailable": True}
    r = store.get_run(RID)
    assert r is not None and r.status_as_of == 2e9


def test_status_uses_last_sync_time_for_ssh_sources(tmp_path):
    src = SourceCfg(name="cl", kind="ssh", adapter="rslrl", host="h", runs_path="/remote/runs",
                    skip=("logs",))
    settings = make_settings(tmp_path, src)
    run_dir = copy_run(settings.runs_root(src))
    rid = f"cl/{EXP}/{DIR}"
    store = IndexStore(settings.index_dir)
    build_index(settings, store, now=3e9)  # never synced: no reference time
    assert store.get_run(rid).status == "unknown" and store.get_run(rid).status_as_of is None
    last_success = get_adapter("rslrl").events_mtime(run_dir) + 60
    (settings.index_dir / STATE_FILE).write_text(json.dumps({"cl": {
        "source": "cl", "kind": "ssh", "last_attempt": last_success,
        "last_success": last_success, "last_error": None}}))
    build_index(settings, store, now=3e9)
    assert store.get_run(rid).status == "running" and store.get_run(rid).status_as_of == last_success


def jobs_source(**options: str) -> SourceCfg:
    """An ssh source `cl` whose jobs the test lab's launcher `jobs` reads."""
    return SourceCfg(name="cl", kind="ssh", adapter="rslrl", host="h", runs_path="/remote/runs",
                     skip=("logs",), scheduler="jobs", launcher=PROFILE.launchers()["jobs"],
                     launcher_options=options)


def test_job_log_is_matched(tmp_path):
    src = jobs_source(logs_path="/remote/runs/logs")
    settings = make_settings(tmp_path, src)
    copy_run(settings.runs_root(src), dir_name="2026-10-09_13-32-35_myrun")
    logs = jobs.logs_root(settings, src); logs.mkdir(parents=True)
    (logs / "T_myrun_123.log").write_text(
        "started: 2026-10-09T13:30:00\n...\nfinished: 2026-10-09T15:00:00 (exit 1)\n")
    store = IndexStore(settings.index_dir); build_index(settings, store, now=3e9)
    r = store.get_run(f"cl/{EXP}/2026-10-09_13-32-35_myrun")
    assert (r.run_name, r.display_name, r.job_id, r.status) == ("myrun", "myrun", "123", "unknown")
    # never synced, so no reference time; once synced, the finish line decides
    (settings.index_dir / STATE_FILE).write_text(json.dumps({"cl": {"last_success": 3e9}}))
    build_index(settings, store, now=3e9)
    assert store.get_run(f"cl/{EXP}/2026-10-09_13-32-35_myrun").status == "failed"


def test_index_gives_a_job_to_the_longest_run_name_it_ends_with(tmp_path):
    src = jobs_source()
    settings = make_settings(tmp_path, src)
    for name in ("k8", "base_k8"):
        copy_run(settings.runs_root(src), dir_name=f"2026-10-09_13-32-35_{name}")
    jobs.save_states(jobs.states_file(settings, src),
                     jobs.parse_states("5|Walk_base_k8|COMPLETED|2026-10-09T13:31:35|2026-10-09T15:00:00\n"))
    store = IndexStore(settings.index_dir); build_index(settings, store, now=3e9)
    assert {r.run_name: r.job_id for r in store.list_runs()} == {"base_k8": "5", "k8": None}


def test_a_deleted_run_keeps_its_jobs(tmp_path):
    src = jobs_source()
    settings = make_settings(tmp_path, src)
    for name in ("k8", "base_k8"):
        copy_run(settings.runs_root(src), dir_name=f"2026-10-09_13-32-35_{name}")
    # k8 has its own job; base_k8's job started later, so it would win if it counted as k8's
    jobs.save_states(jobs.states_file(settings, src), jobs.parse_states(
        "6|Walk_k8|COMPLETED|2026-10-09T13:30:00|2026-10-09T15:00:00\n"
        "5|Walk_base_k8|COMPLETED|2026-10-09T13:31:35|2026-10-09T15:00:00\n"))
    deleted = frozenset({f"cl/{EXP}/2026-10-09_13-32-35_base_k8"})
    store = IndexStore(settings.index_dir)
    build_index(settings, store, now=3e9, deleted=deleted)
    assert {r.run_name: r.job_id for r in store.list_runs()} == {"k8": "6"}
    shutil.rmtree(settings.runs_root(src) / EXP / "2026-10-09_13-32-35_base_k8")  # its files were removed too
    build_index(settings, store, now=3e9, deleted=deleted)
    assert {r.run_name: r.job_id for r in store.list_runs()} == {"k8": "6"}



def test_index_stores_the_sweep_of_the_job_script_and_picks_up_a_script_that_comes_later(tmp_path):
    src = jobs_source(scripts_path="/remote/jobs")
    settings = make_settings(tmp_path, src)
    copy_run(settings.runs_root(src), dir_name="2026-10-09_13-32-35_k8")
    rid = f"cl/{EXP}/2026-10-09_13-32-35_k8"
    store = IndexStore(settings.index_dir); build_index(settings, store, now=3e9)
    assert store.get_run(rid).sweep is None  # no job script (yet)
    assert store.get_run(rid).sweep_description is None
    scripts = jobs.scripts_root(settings, src); scripts.mkdir(parents=True)
    (scripts / "Task_k8_20261009_133000.job").write_text(
        "command: python train.py --run_name k8\nsweep: kxl-grid\nsweep-description: k x lambda grid\n")
    build_index(settings, store, now=3e9)  # the run's files did not change
    assert store.get_run(rid).sweep == "kxl-grid"
    assert store.get_run(rid).sweep_description == "k x lambda grid"


# Review Focus 2
def test_truncated_event_file_does_not_stop_indexing(tmp_path):
    settings, store, root = local_setup(tmp_path)
    bad_dir = copy_run(root, dir_name="2026-10-10_00-00-00_bad")
    events = next(bad_dir.glob("events.out.tfevents.*"))
    data = events.read_bytes()
    events.write_bytes(data[: len(data) // 2] + b"JUNKJUN")
    stats = build_index(settings, store, now=2e9)
    assert len(store.list_runs()) == 2 and stats["indexed"] == 2
    bad = store.get_run(f"loc/{EXP}/2026-10-10_00-00-00_bad")
    assert bad.last_iteration is not None and bad.last_iteration < 47  # the readable part is kept
    assert store.get_run(f"loc/{EXP}/{DIR}").last_iteration == 47


def test_unreadable_run_is_listed_with_error(tmp_path, monkeypatch):
    settings, store, root = local_setup(tmp_path)
    copy_run(root, dir_name="2026-10-10_00-00-00_bad")
    real = RslRlAdapter.read_scalars

    def read_scalars(self, run_dir):
        if run_dir.name.endswith("_bad"):
            raise OSError("disk hiccup")
        return real(self, run_dir)

    monkeypatch.setattr(RslRlAdapter, "read_scalars", read_scalars)
    stats = build_index(settings, store, now=2e9)
    bad = store.get_run(f"loc/{EXP}/2026-10-10_00-00-00_bad")
    assert stats["errors"] == 1 and stats["indexed"] == 2
    assert bad.error == "OSError: disk hiccup" and bad.scalar_tags == () and bad.last_iteration is None
    assert store.get_config(bad.run_id)["agent.max_iterations"] == 3000  # the readable part is kept
    good = store.get_run(f"loc/{EXP}/{DIR}")
    assert good.error is None and len(good.scalar_tags) == 17
    # a run with an error is read again on the next build, even though its files did not change
    monkeypatch.setattr(RslRlAdapter, "read_scalars", real)
    assert build_index(settings, store, now=2e9) == {"indexed": 1, "skipped": 1, "errors": 0, "unavailable": False}
    assert store.get_run(bad.run_id).error is None


def test_broken_yaml_is_listed_with_error(tmp_path):
    settings, store, root = local_setup(tmp_path)
    (root / EXP / DIR / "params" / "env.yaml").write_text("a: [unclosed\n")
    stats = build_index(settings, store, now=2e9)
    r = store.get_run(f"loc/{EXP}/{DIR}")
    assert stats["errors"] == 1 and r.error.startswith("ParserError: ") and r.last_iteration == 47
    assert store.get_config(r.run_id) == {} and r.max_iterations is None


# Review Focus 1
def test_nan_and_inf_survive_storage(tmp_path, monkeypatch):
    settings, store, _ = local_setup(tmp_path)
    values = np.array([1.0, math.nan, math.inf])

    def read_scalars(self, run_dir):
        return {"a": ScalarSeries(np.arange(3, dtype=np.int64), np.arange(3.0), values),
                "b": ScalarSeries(np.arange(2, dtype=np.int64), np.arange(2.0), np.array([math.inf, math.nan])),
                "c": ScalarSeries(np.arange(2, dtype=np.int64), np.arange(2.0), np.array([math.nan, -2.5]))}

    monkeypatch.setattr(RslRlAdapter, "read_scalars", read_scalars)
    build_index(settings, store, now=2e9)
    rid = f"loc/{EXP}/{DIR}"
    s = store.get_scalars(rid, ["a"])["a"]
    assert s.values[0] == 1.0 and math.isnan(s.values[1]) and s.values[2] == math.inf
    stats = store.get_scalar_stats([rid], ["a", "b", "c"])[rid]
    assert stats == {"a": ScalarStats(last=None, max=1.0, min=1.0, mean_last=1.0), "b": ScalarStats(),
                     "c": ScalarStats(last=-2.5, max=-2.5, min=-2.5, mean_last=-2.5)}
    assert store.get_run(rid).last_iteration == 2


def test_nan_in_config_survives_storage(tmp_path):
    settings, store, root = local_setup(tmp_path)
    (root / EXP / DIR / "params" / "agent.yaml").write_text(
        "x: .nan\ny: .inf\nz: [1, 'two', null, true]\nd: 2026-01-01\n")
    build_index(settings, store, now=2e9)
    c = store.get_config(f"loc/{EXP}/{DIR}")
    assert math.isnan(c["agent.x"]) and c["agent.y"] == math.inf and c["agent.z"] == [1, "two", None, True]
    assert c["agent.d"] == "2026-01-01"  # YAML dates are stored as text


# Review Focus 3
def test_run_without_params_is_listed(tmp_path):
    settings, store, root = local_setup(tmp_path)
    shutil.rmtree(root / EXP / DIR / "params")
    build_index(settings, store, now=2e9)
    r = store.get_run(f"loc/{EXP}/{DIR}")
    assert store.get_config(r.run_id) == {} and r.max_iterations is None and r.error is None
    assert store.get_reward_terms(r.run_id) == [] and r.last_iteration == 47


def test_store_is_usable_from_other_threads(settings):
    store = IndexStore(settings.index_dir)
    results = []
    worker = threading.Thread(target=lambda: results.append(build_index(settings, store, now=2e9)))
    worker.start(); worker.join()
    assert results == [OK] and store.get_run(RID) is not None


def test_store_reopens_existing_index(settings):
    build_index(settings, IndexStore(settings.index_dir), now=2e9)
    reopened = IndexStore(settings.index_dir)
    assert reopened.get_run(RID).last_iteration == 47 and len(reopened.get_scalars(RID, ["Train/mean_reward"])) == 1


# The schema of `index.db` before it had a version (user_version 0), as the old code wrote it.
OLD_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    experiment TEXT NOT NULL,
    dir_name TEXT NOT NULL,
    run_name TEXT NOT NULL,
    display_name TEXT NOT NULL,
    started TEXT,
    status TEXT NOT NULL,
    status_as_of REAL,
    last_iteration INTEGER,
    max_iterations INTEGER,
    scalar_tags TEXT NOT NULL,  -- JSON list
    video_count INTEGER NOT NULL,
    slurm_job_id TEXT,
    error TEXT,
    fingerprint TEXT            -- NULL makes the next build read the run again
);
CREATE TABLE IF NOT EXISTS config (
    run_id TEXT NOT NULL,
    key TEXT NOT NULL,
    value_json TEXT NOT NULL,
    PRIMARY KEY (run_id, key)
);
CREATE TABLE IF NOT EXISTS reward_terms (
    run_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    name TEXT NOT NULL,
    weight REAL,
    func TEXT,
    params_json TEXT NOT NULL,
    PRIMARY KEY (run_id, position)
);
CREATE TABLE IF NOT EXISTS latest_scalars (
    run_id TEXT NOT NULL,
    tag TEXT NOT NULL,
    value REAL,                 -- NULL when the latest value is nan or infinite
    PRIMARY KEY (run_id, tag)
);
"""


def user_version(index_dir: Path) -> int:
    """The schema version of the index of this code's version in `index_dir`."""
    conn = sqlite3.connect(version_dir(index_dir) / "index.db")
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


def write_old_index(index_dir: Path) -> None:
    """An index as code before versioned folders left it, directly in `index_dir`: the fixture run
    with its current fingerprint (so a build that trusted it would skip the run), a scalar file and
    the sync state."""
    (index_dir / "scalars").mkdir(parents=True)
    conn = sqlite3.connect(index_dir / "index.db")
    with conn:
        conn.executescript(OLD_SCHEMA)
        conn.execute("INSERT INTO runs VALUES (?, 'fx', ?, ?, '', ?, NULL, 'stopped', 2e9, 47, 3000, '[]', 0,"
                     " NULL, NULL, ?)", (RID, EXP, DIR, DIR, get_adapter("rslrl").fingerprint(FIXTURE_RUN)))
        conn.execute("INSERT INTO latest_scalars VALUES (?, 'Train/mean_reward', 1.0)", (RID,))
    conn.close()
    (index_dir / "scalars" / "0123456789abcdef.npz").write_bytes(b"old")
    (index_dir / STATE_FILE).write_text('{"kept": true}')


def write_other_versions(index_dir: Path) -> None:
    """What other versions of the code leave next to this one's: the old layout (`write_old_index`)
    and the folders of an older and a newer version."""
    write_old_index(index_dir)
    (index_dir / "index.db-journal").write_bytes(b"journal")
    for version in (SCHEMA_VERSION - 1, SCHEMA_VERSION + 1):
        (index_dir / f"v{version}" / "scalars").mkdir(parents=True)
        (index_dir / f"v{version}" / "index.db").write_bytes(b"db")
        (index_dir / f"v{version}" / "scalars" / "0123456789abcdef.npz").write_bytes(b"old")


def index_files(index_dir: Path) -> dict[str, bytes]:
    """The content of every file under `index_dir`, by relative path."""
    return {str(p.relative_to(index_dir)): p.read_bytes() for p in sorted(index_dir.rglob("*")) if p.is_file()}


def test_the_index_lives_in_a_folder_of_its_version(settings):
    store = IndexStore(settings.index_dir)
    build_index(settings, store, now=2e9)
    folder = settings.index_dir / f"v{SCHEMA_VERSION}"
    assert version_dir(settings.index_dir) == folder
    assert (folder / "index.db").is_file() and len(list((folder / "scalars").glob("*.npz"))) == 1
    assert sorted(p.name for p in settings.index_dir.iterdir()) == [folder.name]


def test_opening_the_index_leaves_other_versions_alone(settings, caplog):
    index_dir = settings.index_dir
    write_other_versions(index_dir)
    before = index_files(index_dir)
    store = IndexStore(index_dir)
    assert store.list_runs() == [] and user_version(index_dir) == SCHEMA_VERSION
    after = index_files(index_dir)
    assert {path: after[path] for path in before} == before
    assert "deleting" not in caplog.text
    # The build reads the run again instead of trusting the old index's fingerprint.
    assert build_index(settings, store, now=2e9) == OK
    assert len(store.get_scalars(RID, ["Train/mean_reward"])) == 1


def test_fresh_index_gets_current_version(settings):
    store = IndexStore(settings.index_dir)
    assert store.list_runs() == [] and user_version(settings.index_dir) == SCHEMA_VERSION
    build_index(settings, store, now=2e9)
    store.close()
    assert IndexStore(settings.index_dir).get_run(RID) is not None  # the same version is kept


def test_a_read_only_open_refuses_a_missing_version_folder(settings):
    index_dir = settings.index_dir
    write_other_versions(index_dir)
    before = index_files(index_dir)
    with pytest.raises(OutdatedIndex, match="index is of another version"):
        IndexStore(index_dir, create=False)
    assert index_files(index_dir) == before and not version_dir(index_dir).exists()


@pytest.mark.parametrize("damage", ["not_sqlite", "newer_version"])
@pytest.mark.parametrize("create", [True, False])
def test_a_damaged_index_of_this_version_is_refused_and_left_alone(settings, caplog, damage, create):
    index_dir = settings.index_dir
    build_index(settings, IndexStore(index_dir), now=2e9)
    db = version_dir(index_dir) / "index.db"
    if damage == "not_sqlite":
        db.write_bytes(b"not sqlite")
    else:
        conn = sqlite3.connect(db)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
        conn.close()
    before = index_files(index_dir)
    with pytest.raises(DamagedIndex, match=str(db)):
        IndexStore(index_dir, create=create)
    assert index_files(index_dir) == before
    assert "deleting" not in caplog.text


def test_current_index_opens_read_only(settings):
    build_index(settings, IndexStore(settings.index_dir), now=2e9)
    store = IndexStore(settings.index_dir, create=False)
    assert store.get_run(RID) is not None
    store.close()


def test_schema_and_version_are_written_in_one_transaction(settings, monkeypatch):
    # A schema step that fails after the first table: nothing of it may be left, so that another
    # process never sees tables at version 0 (which it would take for a damaged index).
    import tracker.index
    monkeypatch.setattr(tracker.index, "_SCHEMA", tracker.index._SCHEMA + "NOT SQL;")
    with pytest.raises(sqlite3.OperationalError):
        IndexStore(settings.index_dir)
    conn = sqlite3.connect(version_dir(settings.index_dir) / "index.db")
    try:
        assert conn.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] == 0
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 0
    finally:
        conn.close()


def test_removing_other_versions_removes_only_what_they_left(settings, caplog):
    index_dir = settings.index_dir
    write_other_versions(index_dir)
    build_index(settings, IndexStore(index_dir), now=2e9)
    # Not left by any version of this code: kept.
    (index_dir / "notes.txt").write_text("mine")
    (index_dir / "v4.bak").mkdir()
    (index_dir / "v04").mkdir()
    (index_dir / "vfoo").mkdir()
    (index_dir / "v3").write_text("a file, not a folder")
    (index_dir / "scalars.npz").write_text("x")
    elsewhere = settings.state_dir / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "keep.txt").write_text("keep")
    (index_dir / "v2").symlink_to(elsewhere)
    current = index_files(version_dir(index_dir))
    with caplog.at_level(logging.INFO, logger="tracker.index"):
        remove_other_versions(index_dir)
    assert sorted(p.name for p in index_dir.iterdir()) == sorted(
        [STATE_FILE, f"v{SCHEMA_VERSION}", "notes.txt", "v4.bak", "v04", "vfoo", "v3", "scalars.npz", "v2"])
    assert (index_dir / STATE_FILE).read_text() == '{"kept": true}'
    assert index_files(version_dir(index_dir)) == current
    assert (elsewhere / "keep.txt").read_text() == "keep"
    assert f"v{SCHEMA_VERSION - 1}" in caplog.text and "index.db" in caplog.text


def test_removing_other_versions_without_an_index_folder(settings):
    remove_other_versions(settings.index_dir)  # no error
    assert not settings.index_dir.exists()


# CLI
@pytest.fixture
def config_env(settings, tmp_path, monkeypatch):
    monkeypatch.setenv("TRACKER_CONFIG", str(tmp_path / "config.toml"))
    return settings


def test_cli_index(config_env, capsys):
    assert main(["index"]) == 0
    assert IndexStore(config_env.index_dir).get_run(RID) is not None
    assert "1 indexed, 0 skipped, 0 errors" in capsys.readouterr().out


def test_cli_index_rebuild_keeps_sync_state(config_env):
    settings = config_env
    main(["index"])
    state = settings.index_dir / STATE_FILE
    state.write_text("{}")
    marker = version_dir(settings.index_dir) / "scalars" / "stale.npz"
    marker.write_bytes(b"")
    assert main(["index", "--rebuild"]) == 0
    assert state.read_text() == "{}" and not marker.exists()
    assert IndexStore(settings.index_dir).get_run(RID) is not None


@pytest.mark.parametrize("command", ["index", "sync"])
def test_cli_index_and_sync_leave_other_versions_alone(config_env, command):
    # A running server of other code may still use them; only `serve` removes them.
    index_dir = config_env.index_dir
    write_other_versions(index_dir)
    before = index_files(index_dir)
    del before[STATE_FILE]  # a sync writes its state there
    assert main([command]) == 0
    after = index_files(index_dir)
    assert {path: after[path] for path in before} == before
    assert IndexStore(index_dir).get_run(RID) is not None


@pytest.mark.parametrize("command", ["index", "sync"])
def test_cli_index_and_sync_refuse_a_damaged_index(config_env, capsys, command):
    index_dir = config_env.index_dir
    IndexStore(index_dir).close()
    (version_dir(index_dir) / "index.db").write_bytes(b"not sqlite")
    before = index_files(index_dir)
    assert main([command]) == 1
    err = capsys.readouterr().err
    assert err.startswith(f"tracker: index {version_dir(index_dir) / 'index.db'} cannot be read")
    assert 'restart the service, or stop it and run "tracker index --rebuild"' in err and err.count("\n") == 1
    assert index_files(index_dir) == before


def test_cli_index_rebuild_rebuilds_a_damaged_index(config_env):
    index_dir = config_env.index_dir
    IndexStore(index_dir).close()
    (version_dir(index_dir) / "index.db").write_bytes(b"not sqlite")
    assert main(["index", "--rebuild"]) == 0
    assert IndexStore(index_dir).get_run(RID) is not None


def test_cli_sync_prints_one_line_per_source(config_env, capsys):
    assert main(["sync"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "fx: ok" and "1 indexed" in out[1]
    assert IndexStore(config_env.index_dir).get_run(RID) is not None


def test_cli_sync_exit_code_on_source_error(settings, tmp_path, monkeypatch, capsys):
    import tracker.cli
    from tracker.sync import SyncState

    monkeypatch.setattr("tracker.pipeline.sync_all", lambda s, **kw: [
        SyncState("fx", "local", 1.0, 1.0, None), SyncState("cl", "ssh", 1.0, None, "Connection refused")])
    monkeypatch.setattr(tracker.cli, "load_settings", lambda path: settings)
    assert main(["sync"]) == 1
    out = capsys.readouterr().out.splitlines()
    assert out[:2] == ["fx: ok", "cl: error: Connection refused"]


def test_cli_index_when_data_disk_is_missing(settings, tmp_path, monkeypatch, capsys):
    import tracker.cli

    plain = tmp_path / "not_a_mount"; plain.mkdir()
    main_settings = replace(settings, require_mount=plain)
    monkeypatch.setattr(tracker.cli, "load_settings", lambda path: main_settings)
    build_index(settings, IndexStore(settings.index_dir), now=2e9)
    assert main(["index", "--rebuild"]) == 1
    assert "not mounted" in capsys.readouterr().out
    assert IndexStore(settings.index_dir).get_run(RID) is not None  # nothing was deleted


def test_job_state_gives_the_status(tmp_path):
    src = jobs_source()
    settings = make_settings(tmp_path, src)
    copy_run(settings.runs_root(src), dir_name="2026-10-09_13-32-35_myrun")
    jobs.save_states(jobs.states_file(settings, src), jobs.parse_states(
        "555|T_myrun|TIMEOUT|2026-10-09T13:20:00|2026-10-09T17:20:00\n"
        "444|T_myrun|COMPLETED|2026-10-08T13:20:00|2026-10-08T17:20:00\n"))
    (settings.index_dir).mkdir(parents=True, exist_ok=True)
    (settings.index_dir / STATE_FILE).write_text(json.dumps({"cl": {
        "last_attempt": 2e9, "last_success": 2e9, "last_error": None}}))
    store = IndexStore(settings.index_dir); build_index(settings, store, now=3e9)
    r = store.get_run(f"cl/{EXP}/2026-10-09_13-32-35_myrun")
    assert (r.status, r.job_id) == ("timeout", "555")
    store.close()


def test_runs_in_a_nested_folder_are_found(tmp_path):
    # A launcher may put a run in `<runs_path>/<group>/<experiment>/<run>`: its experiment is
    # `<group>/<experiment>` and its run ID has four parts.
    root = tmp_path / "runs"
    copy_run(root)
    copy_run(root, experiment="variant/g1_push_variant")
    copy_run(root, experiment="variant/logs")  # looks like a run, but `logs` is skipped there too
    (root / "variant" / ".hidden").mkdir()
    settings = make_settings(tmp_path, local_source(root, skip=("logs",)))
    store = IndexStore(settings.index_dir)
    assert build_index(settings, store, now=2e9)["indexed"] == 2
    runs = {r.run_id: r.experiment for r in store.list_runs()}
    assert runs == {f"loc/{EXP}/{DIR}": EXP, f"loc/variant/g1_push_variant/{DIR}": "variant/g1_push_variant"}
    assert store.get_run(f"loc/variant/g1_push_variant/{DIR}").last_iteration == 47


def test_runs_of_an_unreadable_nested_folder_stay_in_the_index(tmp_path):
    root = tmp_path / "runs"
    copy_run(root, experiment="variant/g1_push_variant")
    settings = make_settings(tmp_path, local_source(root))
    store = IndexStore(settings.index_dir)
    build_index(settings, store, now=2e9)
    rid = f"loc/variant/g1_push_variant/{DIR}"
    for locked in (root / "variant", root / "variant" / "g1_push_variant"):
        locked.chmod(0)
        try:
            build_index(settings, store, now=2e9)
        finally:
            locked.chmod(0o755)
        assert store.get_run(rid) is not None, locked


def test_the_runs_table_names_the_job_neutrally(settings):
    IndexStore(settings.index_dir)
    conn = sqlite3.connect(version_dir(settings.index_dir) / "index.db")
    try:
        columns = [row[1] for row in conn.execute("PRAGMA table_info(runs)")]
    finally:
        conn.close()
    assert "job_id" in columns and "slurm_job_id" not in columns
