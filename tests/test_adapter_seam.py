"""A second run format, supplied by a lab folder's `profile.py`, works with the core: runs are folders
with a `metrics.csv` and a `config.json`, checkpoints are `checkpoints/step_<N>.pt`, and the folder
name has no timestamp. Also the defaults of the `RunFormatAdapter` base class."""

import os
import time
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from play_helpers import install_fake_system

from tracker.adapters import RunFormatAdapter, kept_checkpoints, pick_checkpoints
from tracker.annotations import AnnotationStore
from tracker.api.app import create_app
from tracker.config import load_settings
from tracker.index import IndexStore
from tracker.indexer import build_index
from tracker.models import ScalarSeries
from tracker.play import Player
from tracker.render import plan_renders
from tracker.status import FINISHED, RUNNING, STOPPED
from tracker.sync import sync_source

TEST_HOSTS = ["testserver"]
TOY_PROFILE = '''
import csv
import json
import re
from pathlib import Path

import numpy as np

from tracker.adapters import RunFormatAdapter, flatten
from tracker.models import ScalarSeries
from tracker.profiles import Profile


class CsvRuns(RunFormatAdapter):
    name = "csv-runs"
    checkpoint_glob = "checkpoints/step_*.pt"
    default_diff_ignore_keys = ("seed",)
    default_table_columns = ("scalar:Train/reward", "sweep")
    default_pinned_curves = ("Train/reward",)

    def is_run_dir(self, path):
        return (path / "metrics.csv").is_file()

    def load_config(self, run_dir):
        path = run_dir / "config.json"
        return flatten(json.loads(path.read_text()), "") if path.is_file() else {}

    def read_scalars(self, run_dir):
        with (run_dir / "metrics.csv").open(newline="") as f:
            rows = list(csv.DictReader(f))
        steps = np.array([int(row["step"]) for row in rows], dtype=np.int64)
        times = np.array([float(row["wall_time"]) for row in rows])
        tags = [key for key in (rows[0] if rows else {}) if key not in ("step", "wall_time")]
        return {tag: ScalarSeries(steps=steps, wall_times=times, values=np.array([float(row[tag]) for row in rows]))
                for tag in tags}

    def max_iterations(self, config):
        return config.get("max_steps")

    def checkpoint_iteration(self, file_name):
        match = re.fullmatch(r"step_(\\d+)\\.pt", file_name)
        return int(match[1]) if match else None


class ToyLab(Profile):
    name = "toylab"

    def adapters(self):
        return {CsvRuns.name: CsvRuns()}


PROFILE = ToyLab(Path(__file__).parent)
'''
RUN_ID = "toy/walk/run_a"
LONG_AGO = 1.0e9  # file times of a run that is not training


def toy_run(root: Path, experiment: str, name: str, *, steps=(0, 100, 200), max_steps=201,
            checkpoints=(0, 100, 200), mtime: float = LONG_AGO) -> Path:
    """A run folder of the toy format with files last changed at `mtime`."""
    run_dir = root / experiment / name
    (run_dir / "checkpoints").mkdir(parents=True)
    rows = [f"{step},{1000.0 + step},{step / 10},{1 / (step + 1)}" for step in steps]
    (run_dir / "metrics.csv").write_text("step,wall_time,Train/reward,Train/loss\n" + "\n".join(rows) + "\n")
    (run_dir / "config.json").write_text(f'{{"max_steps": {max_steps}, "seed": 3, "env": {{"terrain": "flat"}}}}')
    for step in checkpoints:
        (run_dir / "checkpoints" / f"step_{step}.pt").write_bytes(f"weights {step}".encode())
    for path in run_dir.rglob("*"):
        os.utime(path, (mtime, mtime))
    return run_dir


def toy_settings(tmp_path: Path, extra: str = "", *, adapter: str = "csv-runs"):
    """Settings with the toy lab folder and one local source `toy` whose runs folder is `tmp_path/runs`."""
    lab = tmp_path / "lab"
    lab.mkdir(exist_ok=True)
    (lab / "profile.py").write_text(TOY_PROFILE)
    (tmp_path / "runs").mkdir(exist_ok=True)
    path = tmp_path / "config.toml"
    path.write_text(f'[paths]\ndata_root = "{tmp_path / "data"}"\nstate_dir = "{tmp_path / "state"}"\n\n'
                    f'[lab]\npath = "{lab}"\n\n'
                    f'[[sources]]\nname = "toy"\nkind = "local"\nadapter = "{adapter}"\n'
                    f'runs_path = "{tmp_path / "runs"}"\n{extra}')
    return load_settings(path)


def index(settings, now: float = LONG_AGO + 86400) -> None:
    store = IndexStore(settings.index_dir)
    try:
        build_index(settings, store, now=now)
    finally:
        store.close()


@pytest.fixture
def client(tmp_path):
    settings = toy_settings(tmp_path)
    toy_run(tmp_path / "runs", "walk", "run_a")
    index(settings)
    with TestClient(create_app(settings, start_scheduler=False, allowed_hosts=TEST_HOSTS)) as c:
        yield c


# --- the base class ---

class Minimal(RunFormatAdapter):
    name = "minimal"

    def is_run_dir(self, path):
        return True

    def load_config(self, run_dir):
        return {}

    def read_scalars(self, run_dir):
        return {}


def series(*steps: int) -> ScalarSeries:
    return ScalarSeries(steps=np.array(steps, dtype=np.int64), wall_times=np.zeros(len(steps)),
                        values=np.zeros(len(steps)))


def test_the_base_class_defaults_say_the_format_has_none(tmp_path):
    a = Minimal()
    assert a.parse_dir_name("2026-01-01_00-00-00_x") == (None, "2026-01-01_00-00-00_x")
    assert a.reward_terms({"env.rewards.r.weight": 1.0}) == []
    assert a.max_iterations({"agent.max_iterations": 10}) is None
    assert a.saved_env_config(tmp_path) is None and a.logged_git_diffs(tmp_path) == []
    assert not a.checkpoint_glob and a.checkpoint_iteration("model_1.pt") is None
    assert a.step_name == "iteration"
    assert a.default_diff_ignore_keys == a.default_table_columns == a.default_pinned_curves == ()


def test_the_base_class_reads_progress_from_the_series():
    a = Minimal()
    assert a.last_iteration({"a": series(0, 5), "b": series(7), "c": series()}) == 7
    assert a.last_iteration({}) is None
    assert a.reached_end(None, 10) is None and a.reached_end(9, None) is None
    assert a.reached_end(9, 10) is True and a.reached_end(8, 10) is False


def test_the_base_class_fingerprint_and_events_time_come_from_the_run_folder_files(tmp_path):
    a = Minimal()
    assert a.events_mtime(tmp_path) is None
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub/log.txt").write_text("1")
    os.utime(tmp_path / "sub/log.txt", (100.0, 100.0))
    (tmp_path / "top.txt").write_text("1")
    os.utime(tmp_path / "top.txt", (50.0, 50.0))
    first = a.fingerprint(tmp_path)
    assert a.fingerprint(tmp_path) == first and a.events_mtime(tmp_path) == 100.0
    (tmp_path / "sub/log.txt").write_text("12")  # another size and time
    assert a.fingerprint(tmp_path) != first and a.events_mtime(tmp_path) > 100.0


def test_a_format_must_implement_the_required_methods():
    class NoScalars(RunFormatAdapter):
        name = "no-scalars"

        def is_run_dir(self, path):
            return True

        def load_config(self, run_dir):
            return {}

    with pytest.raises(TypeError, match="read_scalars"):
        NoScalars()


# --- the toy format through the core ---

def test_the_index_lists_a_toy_run_with_its_scalars_and_config(tmp_path):
    settings = toy_settings(tmp_path)
    toy_run(tmp_path / "runs", "walk", "run_a")
    toy_run(tmp_path / "runs", "team", "walk/run_b")  # one level deeper: <group>/<experiment>/<run>
    index(settings)
    store = IndexStore(settings.index_dir)
    try:
        runs = {r.run_id: r for r in store.list_runs()}
        assert set(runs) == {RUN_ID, "toy/team/walk/run_b"}
        run = runs[RUN_ID]
        assert run.error is None and run.display_name == "run_a" and run.started is None
        assert (run.last_iteration, run.max_iterations) == (200, 201)
        assert run.scalar_tags == ("Train/loss", "Train/reward")
        assert store.get_config(RUN_ID) == {"max_steps": 201, "seed": 3, "env.terrain": "flat"}
        reward = store.get_scalars(RUN_ID, ["Train/reward"], 100)["Train/reward"]
        assert reward.steps.tolist() == [0, 100, 200] and reward.values.tolist() == [0.0, 10.0, 20.0]
        assert store.get_reward_terms(RUN_ID) == []
    finally:
        store.close()


@pytest.mark.parametrize("max_steps, mtime, status", [
    (201, LONG_AGO, FINISHED),  # the last step is max_steps - 1
    (1000, LONG_AGO, STOPPED),
    (1000, None, RUNNING),  # a file changed a minute ago
])
def test_status_is_derived_from_the_toy_files(tmp_path, max_steps, mtime, status):
    settings = toy_settings(tmp_path)
    now = time.time()
    toy_run(tmp_path / "runs", "walk", "run_a", max_steps=max_steps, mtime=now - 60 if mtime is None else mtime)
    index(settings, now=now if mtime is None else LONG_AGO + 86400)
    store = IndexStore(settings.index_dir)
    try:
        assert store.get_run(RUN_ID).status == status
    finally:
        store.close()


def test_kept_checkpoints_in_a_subfolder(tmp_path):
    settings = toy_settings(tmp_path)
    run_dir = toy_run(tmp_path / "runs", "walk", "run_a", checkpoints=(0, 100, 150, 200))
    (run_dir / "step_300.pt").write_bytes(b"not in the checkpoint folder")
    adapter = settings.source("toy").run_format
    assert [p.relative_to(run_dir).as_posix() for p in kept_checkpoints(run_dir, adapter, 100)] == [
        "checkpoints/step_100.pt", "checkpoints/step_200.pt"]
    assert kept_checkpoints(run_dir, adapter, 0) == [run_dir / "checkpoints/step_200.pt"]


def test_pick_checkpoints_with_a_subfolder_pattern(tmp_path):
    adapter = toy_settings(tmp_path).source("toy").run_format
    listed = ["e/r/checkpoints/step_0.pt", "e/r/checkpoints/step_100.pt", "g/e/r/checkpoints/step_5.pt",
              "e/r/step_900.pt", "e/r/other/step_800.pt", "e/r/checkpoints/notes.txt"]
    assert pick_checkpoints(listed, adapter, 0) == ["e/r/checkpoints/step_100.pt", "g/e/r/checkpoints/step_5.pt"]


def ssh_toy_source(settings, remote: Path):
    """The toy source as an ssh source without a host: rsync and find run on plain local paths."""
    return replace(settings.source("toy"), kind="ssh", runs_path=str(remote))


def mirrored_checkpoints(run_dir: Path) -> list[str]:
    return sorted(p.relative_to(run_dir).as_posix() for p in run_dir.rglob("*.pt"))


def test_sync_copies_the_kept_checkpoints_of_a_subfolder(tmp_path):
    settings = toy_settings(tmp_path)
    remote = tmp_path / "remote"
    toy_run(remote, "walk", "run_a")
    toy_run(remote, "team", "walk/run_b", checkpoints=(0, 50))
    # matches the pattern but has no iteration: never copied, so the first rsync left out the pattern
    (remote / "walk/run_a/checkpoints/step_best.pt").write_bytes(b"best")
    src = ssh_toy_source(settings, remote)
    settings = replace(settings, sources=(src,), sync_checkpoint_every=100)
    state = sync_source(settings, src)
    assert state.last_error is None
    mirror = settings.runs_root(src)
    assert (mirror / "walk/run_a/metrics.csv").is_file() and (mirror / "walk/run_a/config.json").is_file()
    assert mirrored_checkpoints(mirror / "walk/run_a") == ["checkpoints/step_100.pt", "checkpoints/step_200.pt"]
    assert mirrored_checkpoints(mirror / "team/walk/run_b") == ["checkpoints/step_50.pt"]

    # a newer checkpoint replaces the latest; the one at a multiple of 100 stays
    (remote / "walk/run_a/checkpoints/step_250.pt").write_bytes(b"250")
    assert sync_source(settings, src).last_error is None
    assert mirrored_checkpoints(mirror / "walk/run_a") == [
        "checkpoints/step_100.pt", "checkpoints/step_200.pt", "checkpoints/step_250.pt"]
    (remote / "walk/run_a/checkpoints/step_270.pt").write_bytes(b"270")
    assert sync_source(settings, src).last_error is None
    assert mirrored_checkpoints(mirror / "walk/run_a") == [
        "checkpoints/step_100.pt", "checkpoints/step_200.pt", "checkpoints/step_270.pt"]
    assert (remote / "walk/run_a/checkpoints/step_0.pt").is_file()  # the source is never changed


def test_pruning_removes_only_superseded_checkpoints(tmp_path):
    settings = toy_settings(tmp_path)
    remote = tmp_path / "remote"
    toy_run(remote, "walk", "run_a")
    (remote / "walk/run_a/step_300.pt").write_bytes(b"not a checkpoint: outside the checkpoint folder")
    toy_run(remote, "team", "walk/run_b", checkpoints=(0, 100, 120))  # <group>/<experiment>/<run>
    src = ssh_toy_source(settings, remote)
    settings = replace(settings, sources=(src,), sync_checkpoint_every=100)
    mirror = settings.runs_root(src)
    assert sync_source(settings, src).last_error is None
    assert mirrored_checkpoints(mirror / "team/walk/run_b") == ["checkpoints/step_100.pt", "checkpoints/step_120.pt"]

    (remote / "walk/run_a/checkpoints/step_250.pt").write_bytes(b"250")
    (remote / "team/walk/run_b/checkpoints/step_130.pt").write_bytes(b"130")
    assert sync_source(settings, src).last_error is None
    assert mirrored_checkpoints(mirror / "walk/run_a") == [
        "checkpoints/step_100.pt", "checkpoints/step_200.pt", "checkpoints/step_250.pt", "step_300.pt"]
    assert mirrored_checkpoints(mirror / "team/walk/run_b") == ["checkpoints/step_100.pt", "checkpoints/step_130.pt"]
    (remote / "walk/run_a/checkpoints/step_270.pt").write_bytes(b"270")
    assert sync_source(settings, src).last_error is None
    assert mirrored_checkpoints(mirror / "walk/run_a") == [
        "checkpoints/step_100.pt", "checkpoints/step_200.pt", "checkpoints/step_270.pt", "step_300.pt"]


@pytest.mark.parametrize("glob", ["", None])
def test_a_format_without_checkpoints_copies_every_file_and_has_none(tmp_path, glob):
    settings = toy_settings(tmp_path)
    remote = tmp_path / "remote"
    toy_run(remote, "walk", "run_a")
    adapter = settings.source("toy").run_format
    no_checkpoints = type("NoCheckpoints", (type(adapter),), {"checkpoint_glob": glob})()
    src = replace(ssh_toy_source(settings, remote), run_format=no_checkpoints)
    settings = replace(settings, sources=(src,))
    assert sync_source(settings, src).last_error is None
    run_dir = settings.runs_root(src) / "walk/run_a"
    assert mirrored_checkpoints(run_dir) == ["checkpoints/step_0.pt", "checkpoints/step_100.pt",
                                             "checkpoints/step_200.pt"]
    assert kept_checkpoints(run_dir, no_checkpoints, 0) == []
    assert pick_checkpoints(["walk/run_a/checkpoints/step_0.pt"], no_checkpoints, 0) == []


def test_a_local_toy_run_is_deleted_and_restored(client, tmp_path):
    run_dir = tmp_path / "runs/walk/run_a"
    assert client.post("/api/runs/delete", json={"ids": [RUN_ID]}).status_code == 200
    assert not run_dir.exists() and (tmp_path / "runs/.tracker-trash/walk/run_a/metrics.csv").is_file()
    assert client.get("/api/runs").json()["runs"] == []
    assert client.post("/api/runs/restore", json={"ids": [RUN_ID]}).json() == []
    assert client.app.state.sync_runner.wait(10)
    assert (run_dir / "checkpoints/step_200.pt").is_file()
    assert [r["run_id"] for r in client.get("/api/runs").json()["runs"]] == [RUN_ID]


def test_the_run_page_answers_for_a_format_that_has_nothing_of_rsl_rl(client):
    run = client.get("/api/run", params={"id": RUN_ID})
    assert run.status_code == 200 and run.json()["reward_terms"] == [] and run.json()["visualization_groups"] == []
    assert client.get("/api/run/config", params={"id": RUN_ID}).json()["config"]["env.terrain"] == "flat"
    assert client.get("/api/run/code", params={"id": RUN_ID}).json() == {"code": None}  # no logged diff
    assert client.get("/api/run/job_log", params={"id": RUN_ID}).json() == {"job_id": None, "text": ""}
    assert client.get("/api/run/diff", params={"id": RUN_ID}).status_code == 200
    scalars = client.get("/api/scalars", params={"ids": [RUN_ID], "tags": ["Train/reward"]}).json()
    assert scalars[RUN_ID]["Train/reward"]["steps"] == [0, 100, 200]
    assert client.get("/api/play/check", params={"id": RUN_ID}).status_code == 200


PLAYABLE = '''
[render]
lab_dir = "{lab_dir}"
python = "{lab_dir}/python"

[render.experiments.walk]
task = "Toy-Walk"

[play]
script = "play.py"
'''


def test_a_render_skips_a_run_without_a_saved_env_config(tmp_path):
    settings = toy_settings(tmp_path, PLAYABLE.format(lab_dir=tmp_path / "lab_checkout"))
    toy_run(tmp_path / "runs", "walk", "run_a")
    index(settings)
    store = IndexStore(settings.index_dir)
    try:
        jobs, skipped = plan_renders(settings, store)
    finally:
        store.close()
    assert jobs == [] and [(s.run_id, s.reason) for s in skipped] == [(RUN_ID, "no saved config")]


def test_a_checkpoint_in_a_subfolder_is_played_from_a_copy(tmp_path, monkeypatch):
    system = install_fake_system(monkeypatch)
    settings = toy_settings(tmp_path, PLAYABLE.format(lab_dir=tmp_path / "lab_checkout"))
    run_dir = toy_run(tmp_path / "runs", "walk", "run_a")
    index(settings)
    index_store = IndexStore(settings.index_dir)
    annotations = AnnotationStore(settings.annotations_db, settings.backups_dir)
    try:
        player = Player(settings, index_store, annotations)
        assert player.check(RUN_ID, None)["checkpoint"] == "step_200.pt"
        assert player.check(RUN_ID, "step_100.pt")["checkpoint"] == "step_100.pt"
        assert player.check(RUN_ID, "checkpoints/step_100.pt")["checkpoint"] is None  # a name, not a path
        player.start(RUN_ID, "step_100.pt")
        [proc] = system.processes
        checkpoint = Path(proc.args[proc.args.index("--checkpoint") + 1])
        assert checkpoint.parts[-2:] == ("checkpoints", "step_100.pt")
        assert not checkpoint.is_symlink()
        assert checkpoint.read_bytes() == (run_dir / "checkpoints/step_100.pt").read_bytes()
        assert (checkpoint.parent / "step_200.pt").is_symlink()
    finally:
        system.end_all()
        index_store.close()
        annotations.close()


# --- defaults per format ---

def test_defaults_come_from_the_formats_of_the_sources_in_source_order(tmp_path):
    rslrl_source = f'\n[[sources]]\nname = "cl"\nkind = "local"\nadapter = "rslrl"\nruns_path = "{tmp_path}"\n'
    s = toy_settings(tmp_path, rslrl_source)
    assert s.default_diff_ignore_keys == ("seed", "env.log_dir", "agent.run_name")
    assert s.default_table_columns == ("scalar:Train/reward", "sweep", "scalar:Train/mean_reward")
    assert s.default_pinned_curves == ("Train/reward", "Train/mean_reward", "Train/mean_episode_length")


def test_a_default_the_file_sets_wins_over_the_formats(tmp_path):
    s = toy_settings(tmp_path, '\n[defaults]\npinned_curves = ["Train/loss"]\n')
    assert s.default_pinned_curves == ("Train/loss",)
    assert s.default_table_columns == ("scalar:Train/reward", "sweep")
