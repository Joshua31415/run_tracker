import sys
import types
from pathlib import Path

import numpy as np
import pytest
from testlab import LAB, PROFILE

from tracker.adapters import get_adapter
from tracker.profiles import get_profile
from tracker.profiles.base import Profile
from tracker.profiles.hooks import load_hooks
from tracker.render_play import load_module

COUNT_KEY = "env.commands.mode.num_modes"
FIXTURE_RUN = Path(__file__).parent / "fixtures" / "runs" / "g1_push" / "2026-10-09_13-32-35"


def profile_with_tasks_dir(tasks_dir: Path) -> Profile:
    profile = Profile(tasks_dir.parent)
    profile.task_dirs = (tasks_dir,)
    return profile


def test_profile_root_is_its_folder():
    assert get_profile("isaaclab").root == Path(__file__).parents[1] / "src" / "tracker" / "profiles" / "isaaclab"
    assert PROFILE.root == LAB


def test_a_lab_hook_s_declarations():
    hook = PROFILE.task_hook("Walk-Modes")
    assert hook.name == "modes" and len(hook.sha) == 64 and hook.path == LAB / "tasks" / "modes.py"
    assert hook.match == ("Walk-Modes*",)
    assert hook.ignored_config_keys == frozenset({"commands.mode.fixed_mode"})
    assert hook.replayed_config_keys == ("env.scene.terrain.friction",)
    assert hook.evaluation_script == "scripts/evaluate_modes.py" and hook.camera is None
    assert hook.overview_scripts == {"all_modes.mp4": "scripts/render_all_modes.py"}
    assert hook.variants({COUNT_KEY: 3}) == ["mode_00", "mode_01", "mode_02"] and hook.variants({}) == []
    report = {"distinct_gaits": 3, "modes": [{"speed": 1.0}, {"speed": 0.25}],
              "separation": {"all": {"ratio": 1.4}, "left arm": {"ratio": 1.9}}}
    assert hook.evaluation_scalars(report) == {
        "distinct_gaits": 3, "slowest_mode": 0.25, "separation_all": 1.4, "separation_left_arm": 1.9}


def test_variants_of_a_saved_run_config(tmp_path):
    hook = PROFILE.task_hook("Walk-Modes")
    adapter = get_adapter("rslrl")
    assert hook.variants(adapter.load_config(FIXTURE_RUN)) == []  # the fixture run has no mode count
    params = tmp_path / "params"
    params.mkdir()
    (params / "env.yaml").write_text("commands:\n  mode:\n    num_modes: 2\n")
    assert hook.variants(adapter.load_config(tmp_path)) == ["mode_00", "mode_01"]


def test_other_tasks_have_no_hook():
    assert PROFILE.task_hook("Walk") is None
    assert get_profile("isaaclab").task_hook("Walk-Modes") is None


def test_a_hook_without_evaluation_has_none(tmp_path):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    (tasks / "plain.py").write_text('MATCH = ["T"]\ndef variants(config):\n    return []\n'
                                    "def evaluation_scalars(report):\n    return {}\n")
    hook = profile_with_tasks_dir(tasks).task_hook("T")
    assert hook.evaluation_script is None and hook.evaluation_scalars is None and hook.replayed_config_keys == ()
    assert hook.overview_scripts == {}


@pytest.mark.parametrize("declaration", [
    'EVALUATION_SCRIPT = "cli/evaluate.py"\n',  # no evaluation_scalars
    "EVALUATION_SCRIPT = 3\ndef evaluation_scalars(report):\n    return {}\n",
    'EVALUATION_SCRIPT = ""\ndef evaluation_scalars(report):\n    return {}\n',
    'REPLAYED_CONFIG_KEYS = "env.a"\n',  # a string would be taken as one-character keys
    'OVERVIEW_SCRIPTS = "cli/overview.py"\n',  # not a mapping of file name to script
    'OVERVIEW_SCRIPTS = {"all.mp4": ""}\n',
    'OVERVIEW_SCRIPTS = {"all.mp4": ["cli/overview.py"]}\n',
    'OVERVIEW_SCRIPTS = {"all.mp4": "cli/overview.py"}\nPLAYS_ITSELF = True\n',  # such a hook writes it as a variant
])
def test_bad_evaluation_or_replay_declarations_fail(tmp_path, declaration):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    (tasks / "broken.py").write_text('MATCH = ["T"]\ndef variants(config):\n    return []\n' + declaration)
    with pytest.raises(ValueError, match="broken.py"):
        profile_with_tasks_dir(tasks).task_hooks()


def test_two_hooks_matching_one_task_fail(tmp_path):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    for name in ("a", "b"):
        (tasks / f"{name}.py").write_text('MATCH = ["T*"]\ndef variants(config):\n    return []\n')
    profile = profile_with_tasks_dir(tasks)
    with pytest.raises(ValueError, match="task T1: matched by task hooks a and b"):
        profile.task_hook("T1")


def test_hook_without_variants_fails(tmp_path):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    (tasks / "broken.py").write_text("MATCH = ['T']\n")
    with pytest.raises(ValueError, match="broken.py"):
        profile_with_tasks_dir(tasks).task_hooks()


def test_hook_with_a_string_match_fails(tmp_path):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    (tasks / "stringy.py").write_text('MATCH = "Walk"\ndef variants(config):\n    return []\n')
    with pytest.raises(ValueError, match="stringy.py"):
        profile_with_tasks_dir(tasks).task_hook("D")  # a string would match by its characters


@pytest.mark.parametrize("source", ["MATCH = [\n", "import no_such_module\n", "raise RuntimeError('boom')\n"])
def test_hook_that_fails_to_load_names_its_file(tmp_path, source):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    (tasks / "broken.py").write_text(source)
    with pytest.raises(ValueError, match="broken.py") as raised:
        profile_with_tasks_dir(tasks).task_hooks()
    assert raised.value.__cause__ is not None


def test_hook_with_a_string_ignored_config_keys_fails(tmp_path):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    (tasks / "stringy.py").write_text(
        'MATCH = ["T"]\nIGNORED_CONFIG_KEYS = "commands.x"\ndef variants(config):\n    return []\n')
    with pytest.raises(ValueError, match="stringy.py.*IGNORED_CONFIG_KEYS"):
        profile_with_tasks_dir(tasks).task_hooks()


def test_files_starting_with_an_underscore_are_not_hooks(tmp_path):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    (tasks / "_helpers.py").write_text("raise RuntimeError('not a hook')\n")
    (tasks / "real.py").write_text('MATCH = ["T"]\ndef variants(config):\n    return []\n')
    assert [hook.name for hook in profile_with_tasks_dir(tasks).task_hooks()] == ["real"]


def test_a_hook_named_bridge_does_not_replace_the_bridge_module(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "a" / "bridge.py").write_text("WHO = 'bridge'\n")
    (tmp_path / "b" / "bridge.py").write_text("WHO = 'hook'\n")
    bridge = load_module(tmp_path / "a" / "bridge.py", role="bridge")
    hook = load_module(tmp_path / "b" / "bridge.py")
    assert sys.modules[bridge.__name__] is bridge and sys.modules[hook.__name__] is hook
    assert bridge.__name__ != hook.__name__ and (bridge.WHO, hook.WHO) == ("bridge", "hook")


def test_hooks_of_two_folders_are_loaded_folder_by_folder(tmp_path):
    for folder, name in [("lab", "z"), ("built_in", "a")]:
        (tmp_path / folder).mkdir()
        (tmp_path / folder / f"{name}.py").write_text('MATCH = ["T"]\ndef variants(config):\n    return []\n')
    hooks = load_hooks((tmp_path / "lab", tmp_path / "missing", tmp_path / "built_in"))
    assert [hook.name for hook in hooks] == ["z", "a"]


def test_two_hooks_with_one_file_name_fail_naming_both_files(tmp_path):
    for folder in ("lab", "built_in"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "walk.py").write_text("raise RuntimeError('not loaded')\n")
    with pytest.raises(ValueError, match=f"task hooks {tmp_path / 'lab' / 'walk.py'} and "
                                         f"{tmp_path / 'built_in' / 'walk.py'} have the same name"):
        load_hooks((tmp_path / "lab", tmp_path / "built_in"))


def test_hooks_of_folders_with_one_name_get_their_own_module_names(tmp_path):
    hooks = []
    for parent in ("a", "b"):
        tasks = tmp_path / parent / "tasks"
        tasks.mkdir(parents=True)
        (tasks / "walk.py").write_text(f'MATCH = ["{parent}"]\ndef variants(config):\n    return []\n')
        [hook] = load_hooks((tasks,))
        hooks.append(hook)
    assert hooks[0].variants.__module__ != hooks[1].variants.__module__
    assert [hook.match for hook in hooks] == [("a",), ("b",)]


def test_a_hook_pins_env_i_to_mode_i():
    """`pin_envs` without a simulator: the hook loaded as the render script loads it, on a fake env."""
    hook = load_module(PROFILE.task_hook("Walk-Modes").path)
    term = types.SimpleNamespace(mode_ids=np.zeros(3, int), _resample_command=None)
    base = types.SimpleNamespace(num_envs=3, command_manager=types.SimpleNamespace(get_term={"mode": term}.__getitem__))
    hook.pin_envs(base, ["mode_00", "mode_01", "mode_02"])
    assert term.mode_ids.tolist() == [0, 1, 2]
    term.mode_ids[:] = 0
    term._resample_command(np.array([2]))  # a resample keeps the env's own mode
    assert term.mode_ids.tolist() == [0, 0, 2]
    with pytest.raises(SystemExit, match="2 variants need as many envs"):
        hook.pin_envs(base, ["mode_00", "mode_01"])
