"""The play script's pure helpers. The simulator part is checked by rendering for real."""

import json
import subprocess
import sys
import types
from pathlib import Path

import numpy as np
import pytest
from testlab import LAB

from tracker.render_play import (
    MISMATCH_PREFIX,
    EpisodeTracker,
    camera_options,
    config_mismatches,
    draw_arrow,
    exit_code,
    load_module,
    look_at_quat,
    main,
    project_points,
    same_start_apply,
    sections_not_compared,
    start_seed,
    termination_differences,
    video_results,
)

PROFILES = Path(__file__).parents[1] / "src" / "tracker" / "profiles"


def test_import_needs_no_simulator():
    code = ("import tracker.render_play, sys; "
            "assert not {'torch', 'isaaclab', 'yaml'} & set(sys.modules), sorted(sys.modules)")
    subprocess.run([sys.executable, "-c", code], check=True)


def rotate(quat_xyzw, v):
    x, y, z, w = quat_xyzw
    u = np.array([x, y, z])
    v = np.asarray(v, dtype=float)
    return v + 2 * np.cross(u, np.cross(u, v) + w * v)


def test_look_at_quat_spike_pose():
    q = np.array(look_at_quat((3.0, 0.0, 1.5), (0.0, 0.0, 0.8)))
    expected = np.array([-0.114, 0.0, 0.9935, 0.0])
    assert np.allclose(q, expected, atol=2e-3) or np.allclose(q, -expected, atol=2e-3)


@pytest.mark.parametrize(("eye", "lookat"), [
    ((3.0, 0.0, 1.5), (0.0, 0.0, 0.8)),
    ((2.0, -2.5, 1.0), (0.5, 0.3, 0.9)),
    ((-1.0, 4.0, 0.2), (0.0, 0.0, 2.0)),
    ((5.0, 0.0, 1.0), (0.0, 0.0, 1.0)),
])
def test_look_at_quat_forward_and_up(eye, lookat):
    q = look_at_quat(eye, lookat)
    assert np.isclose(np.linalg.norm(q), 1.0)
    forward = np.subtract(lookat, eye) / np.linalg.norm(np.subtract(lookat, eye))
    assert np.allclose(rotate(q, (1, 0, 0)), forward, atol=1e-6)
    assert abs(rotate(q, (0, 1, 0))[2]) < 1e-6  # no roll: the camera's left axis stays horizontal
    assert rotate(q, (0, 0, 1))[2] > 0  # and it is not upside down


def test_look_at_quat_rejects_vertical_and_zero_views():
    for eye, lookat in (((0.0, 0.0, 3.0), (0.0, 0.0, 0.0)), ((1.0, 1.0, 1.0), (1.0, 1.0, 1.0))):
        with pytest.raises(ValueError):
            look_at_quat(eye, lookat)


INTRINSICS = np.array([[100.0, 0.0, 64.0], [0.0, 100.0, 48.0], [0.0, 0.0, 1.0]])


def test_project_points_puts_the_look_at_point_in_the_image_center():
    eye, lookat = (3.0, 0.0, 1.5), (0.0, 0.0, 0.8)
    pixels, in_front = project_points(np.array([lookat]), eye, look_at_quat(eye, lookat), INTRINSICS)
    assert in_front.tolist() == [True]
    assert np.allclose(pixels, [[64.0, 48.0]], atol=1e-6)


def test_project_points_left_up_and_behind():
    """A point to the camera's left lands left of the center, one above it higher, one behind it is flagged."""
    eye, lookat = (3.0, 0.0, 1.0), (0.0, 0.0, 1.0)  # looking along -x: the camera's left is -y
    points = np.array([[0.0, -1.0, 1.0], [0.0, 0.0, 2.0], [5.0, 0.0, 1.0]])
    pixels, in_front = project_points(points, eye, look_at_quat(eye, lookat), INTRINSICS)
    assert in_front.tolist() == [True, True, False]
    assert pixels[0, 0] < 64.0 and np.isclose(pixels[0, 1], 48.0)
    assert np.isclose(pixels[1, 0], 64.0) and pixels[1, 1] < 48.0
    assert np.isclose(pixels[0, 0], 64.0 - 100.0 / 3.0)


def test_draw_arrow_colors_its_shaft_and_nothing_far_away():
    frame = np.zeros((40, 60, 3), dtype=np.uint8)
    draw_arrow(frame, (10.0, 20.0), (50.0, 20.0), (0, 255, 0), width=3)
    assert frame[20, 30].tolist() == [0, 255, 0]
    assert frame[5, 30].tolist() == [0, 0, 0] and frame[20, 5].tolist() == [0, 0, 0]
    assert (frame[12:18, 40:50, 1] > 0).any()  # the head spreads beside the shaft near the tip


def test_draw_arrow_outside_the_image_or_without_length_draws_nothing():
    frame = np.zeros((40, 60, 3), dtype=np.uint8)
    draw_arrow(frame, (-100.0, -100.0), (-50.0, -80.0), (0, 255, 0), width=3)
    draw_arrow(frame, (30.0, 20.0), (30.0, 20.0), (0, 255, 0), width=3)
    assert not frame.any()


def test_tracker_counts_episodes_per_env():
    t = EpisodeTracker(num_envs=2, episodes=2, max_steps=100)
    assert t.recording() == [True, True] and not t.finished()
    for dones in ([False, False], [False, False], [True, False], [False, True], [True, False]):
        t.step(dones)
    assert t.recording() == [False, True] and not t.finished()
    env0, env1 = t.report()
    assert env0 == {"episodes_recorded": 2, "episode_steps": [3, 2], "frames": 5, "diverged": None}
    assert env1 == {"episodes_recorded": 1, "episode_steps": [4], "frames": 5, "diverged": None}
    t.step([True, True])  # env 0 is no longer recorded, env 1 ends its second episode
    assert t.finished() and t.recording() == [False, False]
    assert t.report()[0]["frames"] == 5 and t.report()[1] == {
        "episodes_recorded": 2, "episode_steps": [4, 2], "frames": 6, "diverged": None}


def test_tracker_stops_at_max_steps():
    t = EpisodeTracker(num_envs=1, episodes=2, max_steps=4)
    for dones in ([False], [True], [False]):
        t.step(dones)
        assert not t.finished()
    t.step([False])
    assert t.finished()
    assert t.report() == [{"episodes_recorded": 1, "episode_steps": [2], "frames": 4, "diverged": None}]


def test_tracker_diverge():
    t = EpisodeTracker(num_envs=2, episodes=3, max_steps=100)
    for step in range(7):
        t.step([False, step == 2])
    t.diverge(1)
    assert t.recording() == [True, False]
    t.step([False, True])  # not recorded for env 1 any more
    assert t.report()[1] == {"episodes_recorded": 1, "episode_steps": [3], "frames": 7,
                             "diverged": {"step": 7, "episode": 1}}
    assert t.report()[0]["frames"] == 8
    t.diverge(1)  # a second call changes nothing
    assert t.report()[1]["diverged"] == {"step": 7, "episode": 1}


def test_tracker_finished_when_all_done_or_diverged():
    t = EpisodeTracker(num_envs=2, episodes=1, max_steps=100)
    t.diverge(0)
    assert not t.finished()
    t.step([False, True])
    assert t.finished()
    assert t.report()[0] == {"episodes_recorded": 0, "episode_steps": [], "frames": 0,
                             "diverged": {"step": 0, "episode": 0}}


def env_config(**changes):
    config = {
        "decimation": 4,
        "sim": {"dt": 0.005, "device": "cuda:0"},
        "commands": {"mode": {"num_modes": 8, "fixed_mode": None, "resampling_time_range": (1e9, 1e9)}},
        "actions": {"tokens": {"quantize": True, "scale": [1.0, 2.0]}},
        "observations": {
            "policy": {"gravity": {"func": "mdp:gravity", "noise": None}, "tokens": {"func": "mdp:tokens"},
                       "history_length": None, "enable_corruption": True},
            "mode_inference": {"joint_pos": {"func": "mdp:joint_pos"}, "history_length": 0,
                               "enable_corruption": False},
        },
        "curriculum": {"episode_length": {"func": "x"}},
        "log_dir": "/a",
    }
    for path, value in changes.items():
        node = config
        *parents, leaf = path.split("__")
        for key in parents:
            node = node[key]
        node[leaf] = value
    return config


def test_config_mismatches_equal_configs():
    saved = env_config(commands__mode__resampling_time_range=[1e9, 1e9])  # list where built has a tuple
    assert config_mismatches(env_config(), saved) == []


def test_config_mismatches_ignores_play_only_differences():
    built = env_config(curriculum=None, log_dir="/b", observations__policy__enable_corruption=False,
                       sim__device="cuda:1")
    assert config_mismatches(built, env_config()) == []


def test_config_mismatches_skips_ignored_paths():
    built = env_config(commands={"mode": {"fixed_mode": 1, "k": 2}})
    saved = env_config(commands={"mode": {"fixed_mode": None, "k": 2}})
    assert config_mismatches(built, saved) == [
        "commands.mode.fixed_mode: playback has 1, the run was trained with None"]
    assert config_mismatches(built, saved, frozenset({"commands.mode.fixed_mode"})) == []
    # only that path: the same key name elsewhere is still compared
    other = env_config(commands={"other": {"fixed_mode": 1}})
    [line] = config_mismatches(other, env_config(commands={"other": {"fixed_mode": 2}}),
                               frozenset({"commands.mode.fixed_mode"}))
    assert line.startswith("commands.other.fixed_mode")


def test_config_mismatches_accepts_added_keys_only_at_their_value():
    saved = env_config()
    built = env_config(actions={"tokens": {"quantize": True, "scale": [1.0, 2.0], "mirror_command": None}})
    assert config_mismatches(built, saved) == ["actions.tokens.mirror_command: only in the config built for playback"]
    assert config_mismatches(built, saved, added={"actions.tokens.mirror_command": None}) == []
    other = env_config(actions={"tokens": {"quantize": True, "scale": [1.0, 2.0], "mirror_command": "mode"}})
    assert config_mismatches(other, saved, added={"actions.tokens.mirror_command": None}) == [
        "actions.tokens.mirror_command: only in the config built for playback"]
    # a key the run has is compared as always, and an added key the playback lacks is still a difference
    assert len(config_mismatches(saved, built, added={"actions.tokens.mirror_command": None})) == 1
    nested = env_config(actions={"tokens": {"quantize": True, "scale": [1.0, 2.0], "range": (0, 1)}})
    assert config_mismatches(nested, saved, added={"actions.tokens.range": [0, 1]}) == []


@pytest.mark.parametrize(("change", "ignored"), [
    ({"actions__tokens__quantize": False}, "actions.tokens.quantize"),
    ({"actions__tokens__quantize": False}, "actions.tokens"),  # a path ignores everything below it
    ({"observations__mode_inference__history_length": 25}, "observations.mode_inference.history_length"),
    ({"observations__mode_inference__history_length": 25}, "observations.mode_inference"),
    ({"decimation": 20}, "decimation"),
    ({"sim__dt": 0.01}, "sim.dt"),
])
def test_config_mismatches_skips_ignored_paths_in_every_section(change, ignored):
    assert len(config_mismatches(env_config(), env_config(**change))) == 1
    assert config_mismatches(env_config(), env_config(**change), frozenset({ignored})) == []


def test_config_mismatches_skips_an_ignored_observation_term():
    extra = env_config(observations__policy__extra={"func": "mdp:extra"})
    assert len(config_mismatches(extra, env_config())) == 1
    assert config_mismatches(extra, env_config(), frozenset({"observations.policy.extra"})) == []


@pytest.mark.parametrize(("change", "names"), [
    ({"commands__mode__num_modes": 4}, "commands.mode.num_modes"),
    ({"observations__mode_inference__history_length": 25}, "observations.mode_inference.history_length"),
    ({"decimation": 20}, "decimation"),
    ({"sim__dt": 0.01}, "sim.dt"),
    ({"actions__tokens__quantize": False}, "actions.tokens.quantize"),
])
def test_config_mismatches_names_the_key(change, names):
    [line] = config_mismatches(env_config(), env_config(**change))
    assert names in line


def test_config_mismatches_observation_terms():
    reordered = env_config()
    reordered["observations"]["policy"] = dict(reversed(reordered["observations"]["policy"].items()))
    [line] = config_mismatches(env_config(), reordered)
    assert "observations.policy" in line and "gravity" in line

    missing_group = env_config()
    del missing_group["observations"]["mode_inference"]
    [line] = config_mismatches(env_config(), missing_group)
    assert "observations.mode_inference" in line


def test_config_mismatches_missing_sections():
    assert len(config_mismatches(env_config(), {})) >= 4  # nothing to compare against is a mismatch, not a pass


def direct_env_config(**changes):
    """A direct-workflow env's config: no `commands`, `actions` or `observations` sections."""
    return {"decimation": 2, "sim": {"dt": 0.0083}, "observation_space": 4, "action_space": 1, "log_dir": "/a",
            **changes}


def test_a_direct_env_is_compared_on_the_sections_it_has():
    assert config_mismatches(direct_env_config(), direct_env_config(log_dir="/b")) == []
    assert sections_not_compared(direct_env_config(), direct_env_config()) == ["commands", "actions", "observations"]
    [line] = config_mismatches(direct_env_config(decimation=4), direct_env_config())
    assert line.startswith("decimation: playback has 4")


def test_a_section_missing_on_one_side_only_is_a_mismatch():
    with_commands = direct_env_config(commands={"base_velocity": {"ranges": [0, 1]}})
    [line] = config_mismatches(with_commands, direct_env_config())
    assert line == "commands: missing in the saved config"
    assert sections_not_compared(with_commands, direct_env_config()) == ["actions", "observations"]
    no_observations = env_config()
    del no_observations["observations"]
    [line] = config_mismatches(env_config(), no_observations)
    assert line.startswith("observations: missing")


def test_a_manager_based_env_has_every_section_compared():
    assert sections_not_compared(env_config(), env_config()) == []


def test_config_mismatches_ignores_machine_specific_paths():
    built = env_config(actions__tokens__checkpoint_path="/home/me/models/last.pt")
    saved = env_config(actions__tokens__checkpoint_path="/cluster/shared/models/last.pt")
    assert config_mismatches(built, saved) == []
    relative = env_config(actions__tokens__checkpoint_path="models/other.pt")
    [line] = config_mismatches(built, relative)  # only two absolute paths are taken as "same file elsewhere"
    assert "actions.tokens.checkpoint_path" in line


def test_video_results_drops_videos_whose_encoder_failed(tmp_path):
    for name in ("mode_00.mp4", "mode_01.mp4", "mode_02.mp4"):
        (tmp_path / name).write_bytes(b"data")
    reports = [{"episodes_recorded": 3, "episode_steps": [5, 5, 5], "frames": 15, "diverged": None},
               {"episodes_recorded": 3, "episode_steps": [5, 5, 5], "frames": 15, "diverged": None},
               {"episodes_recorded": 0, "episode_steps": [], "frames": 0, "diverged": {"step": 0, "episode": 0}}]
    results = video_results(tmp_path, ["mode_00.mp4", "mode_01.mp4", "mode_02.mp4"], reports,
                            encoder_failed={1}, has_variants=True)
    assert [r["file"] for r in results] == ["mode_00.mp4", "mode_01.mp4", "mode_02.mp4"]
    assert [r["mode"] for r in results] == [0, 1, 2]
    assert results[0]["frames"] == 15 and "encoder_failed" not in results[0]
    # A video that ffmpeg could not finish is reported without frames and removed, like one never recorded.
    assert results[1]["frames"] == 0 and results[1]["encoder_failed"] is True
    assert sorted(p.name for p in tmp_path.iterdir()) == ["mode_00.mp4"]
    [play] = video_results(tmp_path, ["play.mp4"], reports[:1], encoder_failed=set(), has_variants=False)
    assert play["mode"] is None



def test_video_without_frames_needs_no_encoder(tmp_path):
    # ffmpeg may fail on an input without frames; nothing was lost, so a video that diverged at once stays valid
    report = {"episodes_recorded": 0, "episode_steps": [], "frames": 0, "diverged": {"step": 0, "episode": 0}}
    [entry] = video_results(tmp_path, ["mode_00.mp4"], [report], encoder_failed={0}, has_variants=True)
    assert entry["frames"] == 0 and "encoder_failed" not in entry


def video(frames, diverged=None, **extra):
    return {"file": "mode_00.mp4", "frames": frames, "diverged": diverged, **extra}


def test_exit_code():
    at_once = {"step": 0, "episode": 0}
    assert exit_code([video(30), video(0, at_once)]) == 0  # a mode that diverged at once is a result, not a failure
    assert exit_code([video(30), video(12, {"step": 12, "episode": 0})]) == 0
    assert exit_code([video(30), video(0)]) == 1
    assert exit_code([video(0, at_once, encoder_failed=True)]) == 1


TERMINATIONS = ("time_out", "base_height", "bad_tilt", "fell_over", "box_contact")


def with_terminations(names, **extra):
    return {"decimation": 4, "terminations": {**{name: {"func": f"mdp:{name}"} for name in names}, **extra}}


def test_termination_differences():
    built = with_terminations(TERMINATIONS)
    saved = with_terminations([name for name in TERMINATIONS if name != "fell_over"])
    assert termination_differences(built, saved) == {"only_in_playback": ["fell_over"], "only_in_run": []}
    assert termination_differences(saved, built) == {"only_in_playback": [], "only_in_run": ["fell_over"]}
    assert termination_differences(built, built) == {"only_in_playback": [], "only_in_run": []}


def test_termination_differences_null_terms_and_missing_sections():
    built = with_terminations(["time_out", "base_height"], bad_tilt=None)  # a term switched off
    saved = with_terminations(["time_out", "bad_tilt", "base_height"])
    assert termination_differences(built, saved) == {"only_in_playback": [], "only_in_run": ["bad_tilt"]}
    assert termination_differences(with_terminations(["b", "a"]), {}) == {"only_in_playback": ["a", "b"],
                                                                          "only_in_run": []}


def recording_apply():
    """A stand-in for the event manager's `apply`, with the seed in effect at each call."""
    calls, seed = [], {"now": None}

    def apply(mode, env_ids=None, **kwargs):
        calls.append((mode, env_ids, seed["now"], kwargs))

    return apply, calls, lambda n: seed.update(now=n)


def test_same_start_resets_each_env_with_the_seed_of_its_episode():
    apply, calls, set_seed = recording_apply()
    wrapped = same_start_apply(apply, 3, 42, set_seed=set_seed, env_index=lambda i: [i])
    wrapped("reset", None, global_env_step_count=0)  # the reset of every env: episode 0
    wrapped(mode="reset", env_ids=np.array([2]), global_env_step_count=5)  # env 2 starts episode 1
    wrapped("reset", np.array([0, 2]))  # env 0 episode 1, env 2 episode 2
    first, second = start_seed(42, 0), start_seed(42, 1)
    assert [(ids, seed) for _, ids, seed, _ in calls] == [
        ([0], first), ([1], first), ([2], first), ([2], second), ([0], second), ([2], start_seed(42, 2))]
    assert calls[0][3] == {"global_env_step_count": 0} and calls[3][3] == {"global_env_step_count": 5}
    assert len({first, second, start_seed(42, 2), start_seed(43, 0)}) == 4


def test_same_start_takes_a_slice_and_leaves_other_modes_alone():
    apply, calls, set_seed = recording_apply()
    wrapped = same_start_apply(apply, 3, 1, set_seed=set_seed, env_index=lambda i: [i])
    wrapped("interval", None, dt=0.1)
    assert calls == [("interval", None, None, {"dt": 0.1})]
    wrapped("reset", slice(None))
    assert [ids for _, ids, _, _ in calls[1:]] == [[0], [1], [2]]


def test_same_start_restores_the_random_state():
    apply, _, set_seed = recording_apply()
    restored = []
    wrapped = same_start_apply(apply, 2, 1, set_seed=set_seed, env_index=lambda i: [i],
                               rng_state=(lambda: "state before", restored.append))
    wrapped("reset", None)
    assert restored == ["state before"]


def test_loads_a_saved_config_like_the_adapter(tmp_path):
    # render_play cannot import tracker, so it repeats the adapter's YAML loader.
    from tracker.adapters import flatten, get_adapter
    from tracker.render_play import _load_yaml
    adapter = get_adapter("rslrl")
    run = tmp_path / "run"
    path = adapter.saved_env_config(run)
    path.parent.mkdir(parents=True)
    path.write_text("x: !!python/object/apply:slice [1, 2]\ny: !!python/name:foo.Bar ''\n"
                    "t: !!python/tuple [1, 2]\nnested:\n  a: !!python/object:foo.Cfg {b: 1}\n  c: [1, 2]\n")
    assert flatten(_load_yaml(path), "env") == adapter.load_config(run)


def test_reads_every_option_of_the_play_command():
    from tracker.render_play import _parse_args
    args, play = _parse_args(["--output-dir", "o", "--episodes", "3", "--expect-env-yaml", "e.yaml",
                              "--bridge", "b.py", "--task-hook", "h.py", "--variants", "mode_00", "mode_01",
                              "--same-start", "--", "--task", "T"])
    assert args.bridge == Path("b.py") and args.task_hook == Path("h.py") and args.variants == ["mode_00", "mode_01"]
    assert play == ["--task", "T"]


def test_reads_the_command_a_profile_writes():
    # render_play cannot import tracker, so its option names repeat those of `play_command`.
    from testlab import PROFILE as profile

    from tracker.config import RenderCfg
    from tracker.render import RenderJob
    from tracker.render_play import _parse_args
    render = RenderCfg(lab_dir=Path("/lab"), python=Path("/py"))
    hook = profile.task_hook("Walk-Modes")
    job = RenderJob(run_id="eu/exp/run", run_dir=Path("/m/run"), checkpoint=Path("/m/run/model_9.pt"), iteration=9,
                    env_config=Path("/m/run/saved.yaml"), task="DR-T", overrides=("env.a=1",),
                    dropped_overrides=(), variants=("mode_00", "mode_01", "mode_02", "mode_03"), task_hook=hook,
                    visualizations=("mode_00.mp4",), episodes=3, seed=42, reason="new")
    args, play = _parse_args(profile.play_command(render, job, Path("/out"), Path("/t/render_play.py"))[2:])
    assert (args.output_dir, args.episodes, args.expect_env_yaml) == (Path("/out"), 3, Path("/m/run/saved.yaml"))
    assert (args.bridge, args.task_hook) == (profile.bridge, hook.path) and args.bridge.is_file()
    assert (args.variants, args.same_start) == (["mode_00", "mode_01", "mode_02", "mode_03"], True)
    assert (args.camera_eye, args.camera_lookat, args.width, args.height) == ([3.0, 0.0, 1.5], [0.0, 0.0, 0.8],
                                                                             1280, 720)
    assert play[:2] == ["--task", "DR-T"] and play[-1] == "env.a=1"


def test_variants_need_a_task_hook():
    from tracker.render_play import _parse_args
    own = ["--output-dir", "/o", "--episodes", "3", "--expect-env-yaml", "/e.yaml", "--bridge", "/b.py"]
    with pytest.raises(SystemExit):
        _parse_args([*own, "--variants", "mode_00"])
    args, _ = _parse_args(own)
    assert (args.bridge, args.task_hook, args.variants) == (Path("/b.py"), None, None)


def test_loads_a_module_by_path(tmp_path):
    path = tmp_path / "my_hook.py"
    path.write_text("VALUE = 3\n")
    module = load_module(path)
    assert module.VALUE == 3 and "tracker." not in module.__name__ and "my_hook" in module.__name__


def test_bridges_and_hooks_import_no_simulator_at_module_level():
    files = [PROFILES / "isaaclab" / "bridge.py", LAB / "tasks" / "modes.py", LAB / "tasks" / "prior.py"]
    code = ("import importlib.util, sys\n"
            "for i, path in enumerate(sys.argv[1:]):\n"
            "    spec = importlib.util.spec_from_file_location(f'loaded_{i}', path)\n"
            "    module = importlib.util.module_from_spec(spec)\n"
            "    spec.loader.exec_module(module)\n"
            "    assert '/tasks/' in path or callable(module.configure) and callable(module.create)\n"
            "banned = {'isaaclab', 'isaaclab_rl', 'isaaclab_tasks', 'isaaclab_newton', 'rsl_rl', 'torch',\n"
            "          'tracker', 'yaml'}\n"
            "assert not banned & set(sys.modules), sorted(banned & set(sys.modules))\n")
    subprocess.run([sys.executable, "-c", code, *map(str, files)], check=True)


def test_camera_options():
    camera = camera_options((3.0, 0.0, 1.5), (0.0, 0.0, 0.8), 1280, 720)
    assert camera["pos"] == (3.0, 0.0, 1.5) and (camera["width"], camera["height"]) == (1280, 720)
    assert camera["rot"] == look_at_quat((3.0, 0.0, 1.5), (0.0, 0.0, 0.8))
    # a task hook's CAMERA overrides only the keys it gives
    camera = camera_options((3.0, 0.0, 1.5), (0.0, 0.0, 0.8), 1280, 720, {"eye": [0.0, 4.0, 1.0], "height": 480})
    assert camera["pos"] == (0.0, 4.0, 1.0) and (camera["width"], camera["height"]) == (1280, 480)
    assert camera["rot"] == look_at_quat((0.0, 4.0, 1.0), (0.0, 0.0, 0.8))
    with pytest.raises(ValueError, match="fov"):
        camera_options((3.0, 0.0, 1.5), (0.0, 0.0, 0.8), 1280, 720, {"fov": 60})


FAKE_BRIDGE = """
import contextlib
import json
from pathlib import Path
from types import SimpleNamespace

LOG = Path({log!r})
CONFIG = {config!r}


def _log(*entry):
    with LOG.open("a") as f:
        f.write(json.dumps(entry) + "\\n")


@contextlib.contextmanager
def configure(play_argv, camera, output_dir):
    _log("configure", play_argv, camera, str(output_dir))
    try:
        yield SimpleNamespace(dump_env_config=lambda path: Path(path).write_text(json.dumps(CONFIG)), seed=7)
    finally:
        _log("closed")


def _stop(name):
    def stop(*args, **kwargs):
        _log(name)
        raise RuntimeError("stop here")
    return stop


def create(configured):
    _log("create")
    base = SimpleNamespace(num_envs={num_envs}, device="cpu")
    if {event_manager}:
        base.event_manager = SimpleNamespace(apply=_stop("apply"))
    return SimpleNamespace(env=SimpleNamespace(reset=_stop("reset"), get_observations=_stop("get_observations")),
                           base=base, policy=None)
"""

FAKE_HOOK = """
import json
from pathlib import Path

IGNORED_CONFIG_KEYS = {{"commands.mode.fixed_mode"}}
CAMERA = {{"width": 640}}


def pin_envs(base_env, variants):
    with Path({log!r}).open("a") as f:
        f.write(json.dumps(["pin_envs", variants]) + "\\n")
    raise RuntimeError("stop here")
"""


def run_main(tmp_path, monkeypatch, *, built, saved, num_envs=1, hook=False, variants=(), hook_source=None,
             same_start=False, event_manager=True, added_keys=()):
    """`main` with a fake bridge (and hook); returns (exit code or the exception, the bridge's calls).
    `hook_source` is the hook file's text, instead of FAKE_HOOK. The fake env stops the script with
    a RuntimeError when it is first reset or asked for observations."""
    torch = types.ModuleType("torch")
    torch.manual_seed = lambda seed: None
    monkeypatch.setitem(sys.modules, "torch", torch)
    log = tmp_path / "calls.jsonl"
    log.unlink(missing_ok=True)
    bridge = tmp_path / "bridge.py"
    bridge.write_text(FAKE_BRIDGE.format(log=str(log), config=built, num_envs=num_envs, event_manager=event_manager))
    (tmp_path / "saved.yaml").write_text(json.dumps(saved))
    argv = ["--output-dir", str(tmp_path / "out"), "--episodes", "1", "--expect-env-yaml",
            str(tmp_path / "saved.yaml"), "--bridge", str(bridge)]
    if hook:
        (tmp_path / "hook.py").write_text(hook_source or FAKE_HOOK.format(log=str(log)))
        argv += ["--task-hook", str(tmp_path / "hook.py")]
    if variants:
        argv += ["--variants", *variants]
    if same_start:
        argv.append("--same-start")
    for item in added_keys:
        argv += ["--added-key", item]
    try:
        outcome = main([*argv, "--", "--task", "T"])
    except (SystemExit, RuntimeError) as e:
        outcome = e
    calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    return outcome, calls


def test_main_stops_on_a_config_mismatch_before_the_env_is_created(tmp_path, monkeypatch, capsys):
    built = env_config(commands__mode__num_modes=4)
    outcome, calls = run_main(tmp_path, monkeypatch, built=built, saved=env_config())
    assert outcome == 2
    assert [call[0] for call in calls] == ["configure", "closed"]
    assert calls[0][1] == ["--task", "T"]
    assert calls[0][2] == {"pos": [3.0, 0.0, 1.5], "rot": list(look_at_quat((3.0, 0.0, 1.5), (0.0, 0.0, 0.8))),
                           "width": 1280, "height": 720}
    assert MISMATCH_PREFIX + "commands.mode.num_modes: playback has 4" in capsys.readouterr().out


def test_main_accepts_a_key_added_since_the_run_at_the_value_runs_from_before_had(tmp_path, monkeypatch, capsys):
    built = env_config(commands={"mode": {"num_modes": 8, "mirrored": False}})
    saved = env_config(commands={"mode": {"num_modes": 8}})
    outcome, _ = run_main(tmp_path, monkeypatch, built=built, saved=saved)
    assert outcome == 2 and "commands.mode.mirrored: only in the config built for playback" in capsys.readouterr().out
    outcome, calls = run_main(tmp_path, monkeypatch, built=built, saved=saved,
                              added_keys=["commands.mode.mirrored=false"])
    assert isinstance(outcome, RuntimeError) and [call[0] for call in calls][:2] == ["configure", "create"]


def test_main_rejects_an_added_key_that_is_not_json(tmp_path, monkeypatch):
    outcome, _ = run_main(tmp_path, monkeypatch, built=env_config(), saved=env_config(), added_keys=["a.b=nope"])
    assert isinstance(outcome, SystemExit) and outcome.code == 2


def test_main_skips_the_hooks_ignored_keys_and_pins_the_variants(tmp_path, monkeypatch):
    built = env_config(commands__mode__fixed_mode=0, commands__mode__num_modes=2)
    saved = env_config(commands__mode__num_modes=2)
    outcome, _ = run_main(tmp_path, monkeypatch, built=built, saved=saved, num_envs=2)
    assert outcome == 2  # without the hook the pinned mode is a mismatch
    outcome, calls = run_main(tmp_path, monkeypatch, built=built, saved=saved, num_envs=2, hook=True,
                              variants=["mode_00", "mode_01"])
    assert isinstance(outcome, RuntimeError)  # the fake hook stops after pinning
    assert [call[0] for call in calls] == ["configure", "create", "pin_envs", "closed"]
    assert calls[0][2]["width"] == 640 and calls[2][1] == ["mode_00", "mode_01"]


@pytest.mark.parametrize(("num_envs", "variants", "message"), [
    (2, (), "a run without variants is played with one env, got num_envs=2"),
    (3, ("mode_00", "mode_01"), "2 variants need as many envs; got num_envs=3"),
])
def test_main_refuses_a_wrong_env_count(tmp_path, monkeypatch, num_envs, variants, message):
    outcome, calls = run_main(tmp_path, monkeypatch, built=env_config(), saved=env_config(), num_envs=num_envs,
                              hook=bool(variants), variants=variants)
    assert isinstance(outcome, SystemExit) and str(outcome.code) == message
    assert "pin_envs" not in [call[0] for call in calls]


@pytest.mark.parametrize("hook_source", ["MATCH = ['T']\n", "MATCH = ['T']\npin_envs = None\n"])
def test_main_needs_pin_envs_in_the_hook_before_the_simulation_starts(tmp_path, monkeypatch, hook_source):
    outcome, calls = run_main(tmp_path, monkeypatch, built=env_config(), saved=env_config(), num_envs=2, hook=True,
                              variants=("a", "b"), hook_source=hook_source)
    assert isinstance(outcome, SystemExit)
    assert "--variants" in str(outcome.code) and "pin_envs" in str(outcome.code) and "hook.py" in str(outcome.code)
    assert calls == []  # the bridge was not configured


def test_main_rejects_a_string_ignored_config_keys_before_the_bridge_is_configured(tmp_path, monkeypatch):
    outcome, calls = run_main(tmp_path, monkeypatch, built=env_config(), saved=env_config(), hook=True,
                              hook_source="IGNORED_CONFIG_KEYS = 'commands'\n")
    assert isinstance(outcome, SystemExit)
    assert "IGNORED_CONFIG_KEYS" in str(outcome.code) and "hook.py" in str(outcome.code)
    assert calls == []


def test_main_renders_a_direct_env(tmp_path, monkeypatch):
    outcome, calls = run_main(tmp_path, monkeypatch, built=direct_env_config(), saved=direct_env_config())
    assert isinstance(outcome, RuntimeError)  # the fake env stops once the config check has passed
    assert [call[0] for call in calls] == ["configure", "create", "get_observations", "closed"]


def test_same_start_needs_an_event_manager(tmp_path, monkeypatch):
    outcome, calls = run_main(tmp_path, monkeypatch, built=direct_env_config(), saved=direct_env_config(),
                              same_start=True, event_manager=False)
    assert isinstance(outcome, SystemExit)
    assert "no event manager" in str(outcome.code) and "[render] same_start = false" in str(outcome.code)
    assert [call[0] for call in calls] == ["configure", "create", "closed"]
    outcome, calls = run_main(tmp_path, monkeypatch, built=env_config(), saved=env_config(), same_start=True)
    assert isinstance(outcome, RuntimeError)  # with an event manager: the envs are reset alike
    assert [call[0] for call in calls] == ["configure", "create", "reset", "closed"]
