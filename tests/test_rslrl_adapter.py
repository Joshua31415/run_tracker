import shutil
from datetime import datetime
from pathlib import Path

import pytest

from tensorboard.compat.proto.event_pb2 import Event
from tensorboard.compat.proto.summary_pb2 import Summary
from tensorboard.summary.writer.event_file_writer import EventFileWriter

from tracker.adapters import RunFormatAdapter, get_adapter, kept_checkpoints
from tracker.models import RewardTerm

RUN = Path(__file__).parent / "fixtures" / "runs" / "g1_push" / "2026-10-09_13-32-35"
a = get_adapter("rslrl")


def test_is_run_dir():
    assert a.is_run_dir(RUN) and not a.is_run_dir(RUN.parent)


def test_parse_dir_name():
    assert a.parse_dir_name("2026-11-18_05-44-18_gait-k8-nowarmup") == (datetime(2026, 11, 18, 5, 44, 18), "gait-k8-nowarmup")
    assert a.parse_dir_name("2026-10-09_13-32-35") == (datetime(2026, 10, 9, 13, 32, 35), "")
    assert a.parse_dir_name("2026-11-18_05-23-16_gait-k8-l0.02")[1] == "gait-k8-l0.02"
    assert a.parse_dir_name("not-a-timestamp") == (None, "not-a-timestamp")


def test_load_config_flattens_with_file_prefix():
    c = a.load_config(RUN)
    assert c["agent.max_iterations"] == 3000
    assert c["agent.experiment_name"] == "g1_push"
    assert c["env.rewards.box_tip.weight"] == 1.0
    assert c["env.sim.gravity"] == [0.0, 0.0, -9.81]  # !!python/tuple loads as a list
    assert a.max_iterations(c) == 3000


def test_reward_terms():
    assert a.reward_terms(a.load_config(RUN)) == [RewardTerm(
        "box_tip", 1.0, "mylab.tasks.push.mdp.rewards:box_tipped", {"success_threshold": 0.2})]


def test_read_scalars():
    s = a.read_scalars(RUN)
    assert len(s) == 17
    r = s["Train/mean_reward"]
    assert len(r.steps) == 48 and r.steps[0] == 0 and r.steps[-1] == 47
    assert r.steps.dtype == "int64" and r.wall_times.dtype == "float64" and r.values.dtype == "float64"
    assert "Episode_Reward/box_tip" in s and "Train/mean_reward/time" in s


def test_last_iteration_ignores_time_axis_twins():
    # `Train/mean_reward/time` has seconds since start as its step (up to 62 in the fixture)
    s = a.read_scalars(RUN)
    assert int(s["Train/mean_reward/time"].steps.max()) > 47
    assert a.last_iteration(s) == 47
    assert a.last_iteration({}) is None
    assert a.last_iteration({"Train/mean_reward/time": s["Train/mean_reward/time"]}) is None


def test_read_scalars_merges_several_event_files(tmp_path):
    run = tmp_path / RUN.name
    shutil.copytree(RUN, run)
    last_wall_time = a.read_scalars(run)["Train/mean_reward"].wall_times[-1]
    writer = EventFileWriter(str(run))  # named after the current time, so it sorts after the fixture's
    for step in (48, 49):
        writer.add_event(Event(wall_time=last_wall_time + step, step=step, summary=Summary(
            value=[Summary.Value(tag="Train/mean_reward", simple_value=float(step))])))
    writer.close()
    assert len(list(run.glob("events.out.tfevents.*"))) == 2
    r = a.read_scalars(run)["Train/mean_reward"]
    assert len(r.steps) == 50 and r.steps[-1] == 49 and r.values[-1] == 49.0


def test_is_a_run_format_with_the_defaults_of_rsl_rl():
    assert isinstance(a, RunFormatAdapter) and a.step_name == "iteration"
    assert a.default_diff_ignore_keys == ("env.log_dir", "agent.run_name")
    assert a.default_table_columns == ("scalar:Train/mean_reward", "sweep")
    assert a.default_pinned_curves == ("Train/mean_reward", "Train/mean_episode_length")


def test_checkpoint_iteration():
    assert a.checkpoint_glob == "model_*.pt"
    assert a.checkpoint_iteration("model_5700.pt") == 5700
    assert a.checkpoint_iteration("events.out.tfevents.1") is None


def test_kept_checkpoints_of_a_local_run(tmp_path):
    for iteration in [*range(0, 9900, 100), 9999]:  # 100 checkpoints
        (tmp_path / f"model_{iteration}.pt").write_bytes(b"")
    (tmp_path / "model_12500.pt").mkdir()  # a folder, not a checkpoint
    (tmp_path / "events.out.tfevents.1").write_bytes(b"")
    assert kept_checkpoints(tmp_path, a, 2500) == [
        tmp_path / "model_2500.pt", tmp_path / "model_5000.pt", tmp_path / "model_7500.pt", tmp_path / "model_9999.pt"]
    assert kept_checkpoints(tmp_path, a, 0) == [tmp_path / "model_9999.pt"]
    assert kept_checkpoints(tmp_path / "missing", a, 2500) == []


# Review Focus 3
def test_missing_params_gives_empty_config(tmp_path):
    run_without_params = tmp_path / "2026-10-09_13-32-35"
    run_without_params.mkdir()
    for f in RUN.glob("events.out.tfevents.*"):
        shutil.copy2(f, run_without_params)
    assert a.is_run_dir(run_without_params)
    assert a.load_config(run_without_params) == {}
    assert a.reward_terms({}) == [] and a.max_iterations({}) is None


def test_unknown_yaml_tags_do_not_fail(tmp_path):
    d = tmp_path / "run"
    (d / "params").mkdir(parents=True)
    (d / "params" / "env.yaml").write_text(
        "x: !!python/object/apply:slice [1, 2]\ny: !!python/name:foo.Bar ''\nz: 3\n")
    c = a.load_config(d)  # no exception; tagged nodes load as plain data or a string
    assert c["env.z"] == 3
    assert c["env.x"] == [1, 2] and c["env.y"] == ""


def test_fingerprint_changes_when_events_grow(tmp_path):
    run = tmp_path / RUN.name
    shutil.copytree(RUN, run)
    before = a.fingerprint(run)
    assert a.fingerprint(run) == before
    events = next(run.glob("events.out.tfevents.*"))
    with events.open("ab") as f:
        f.write(b"\0" * 16)
    assert a.fingerprint(run) != before


def test_fingerprint_changes_when_params_change(tmp_path):
    run = tmp_path / RUN.name
    shutil.copytree(RUN, run)
    before = a.fingerprint(run)
    with (run / "params" / "agent.yaml").open("a") as f:
        f.write("extra: 1\n")
    assert a.fingerprint(run) != before


def test_events_mtime(tmp_path):
    events = next(RUN.glob("events.out.tfevents.*"))
    assert a.events_mtime(RUN) == events.stat().st_mtime
    assert a.events_mtime(tmp_path) is None


def test_get_adapter_unknown_name():
    with pytest.raises(KeyError):
        get_adapter("nope")


def test_reward_terms_edge_cases():
    config = {
        "env.rewards.alive.weight": 2,           # int weight becomes float
        "env.rewards.alive.func": "m:alive",
        "env.rewards.alive.params": {},          # empty params stay one value
        "env.rewards.off": None,                 # a term disabled with null is not a term
        "env.rewards.feet.weight": -0.5,
        "env.rewards.feet.params.asset_cfg.name": "robot",
    }
    assert a.reward_terms(config) == [
        RewardTerm("alive", 2.0, "m:alive", {}),
        RewardTerm("feet", -0.5, None, {"asset_cfg.name": "robot"}),
    ]


def test_reached_end():
    # rsl_rl counts iterations from 0, so a run of 3000 iterations ends at iteration 2999
    assert a.reached_end(2999, 3000) is True and a.reached_end(3000, 3000) is True
    assert a.reached_end(2998, 3000) is False and a.reached_end(500, 3000) is False
    assert a.reached_end(None, 3000) is None and a.reached_end(500, None) is None


def test_saved_env_config():
    assert a.saved_env_config(RUN) == RUN / "params" / "env.yaml"
    assert a.saved_env_config(RUN).is_file()
