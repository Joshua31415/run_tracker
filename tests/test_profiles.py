import hashlib
from dataclasses import replace
from pathlib import Path

import pytest
from testlab import LAB, PROFILE, jobs

from tracker.config import RenderCfg
from tracker.profiles import get_profile, import_lab_module, profile_names
from tracker.profiles.base import Profile, TrainCommand, split_overrides
from tracker.render import RenderJob

F = Path(__file__).parent / "fixtures" / "jobs"
FIXTURE_OVERRIDES = (
    "env.commands.mode.num_modes=1",
    "agent.algorithm.warmup_iterations=0",
    "env.curriculum.episode_length.params.initial_length_s=10.0",
)


def test_parse_fixture_command():
    command = jobs.read_log(F / "Walk-Modes_base-k1_21283453.log").command
    assert PROFILE.parse_train_command(command) == TrainCommand(task="Walk-Modes", overrides=FIXTURE_OVERRIDES)


def test_task_with_equals_form():
    assert get_profile("isaaclab").parse_train_command("python train.py --task=Walk env.a=1") == TrainCommand("Walk", ("env.a=1",))


def test_quoted_and_equals_in_value():
    parsed = get_profile("isaaclab").parse_train_command("""python train.py --task T 'env.a.b=x y' env.c=k=v""")
    assert parsed.overrides == ("env.a.b=x y", "env.c=k=v")


def test_ignores_other_tokens():
    parsed = get_profile("isaaclab").parse_train_command(
        "python train.py --task T --run_name env-like presets=rgb physics=newton_mjwarp environment.x=2 "
        "--headless agent.seed=7 --video env.b=3 --log_root=/x env.c=4 env.noequals")
    assert parsed == TrainCommand("T", ("presets=rgb", "physics=newton_mjwarp", "agent.seed=7", "env.b=3", "env.c=4"))


def test_unknown_flag_never_swallows_an_override():
    # `--verbose` takes no value but is not in the list of known valueless flags.
    parsed = get_profile("isaaclab").parse_train_command("python train.py --task T --verbose env.a=1 agent.b=2 --max_iterations 5 env.c=3")
    assert parsed == TrainCommand("T", ("env.a=1", "agent.b=2", "env.c=3"))


@pytest.mark.parametrize("profile", [get_profile("isaaclab"), PROFILE], ids=["isaaclab", "testlab"])
def test_an_unknown_flag_never_takes_the_next_flag_as_its_value(profile):
    # `--verbose` and `--info` are boolean flags of IsaacLab's launcher that are not in `flags_without_value`.
    parse = profile.parse_train_command
    assert parse("python train.py --verbose --task T env.a=1") == TrainCommand("T", ("env.a=1",))
    assert parse("python train.py --info --task=T --max_iterations 5 env.a=1") == TrainCommand("T", ("env.a=1",))
    assert parse("python train.py --task --headless env.a=1") is None  # `--task` without a value


def test_preset_selectors_are_kept_in_order():
    parse = get_profile("isaaclab").parse_train_command
    parsed = parse("python train.py --task T presets=rgb,eval env.a=1 --verbose physics=newton_mjwarp agent.b=2 "
                   "renderer=ovrtx visualizer=kit environment.x=2 physicsx=1 --physics=physx")
    assert parsed == TrainCommand("T", ("presets=rgb,eval", "env.a=1", "physics=newton_mjwarp", "agent.b=2",
                                        "renderer=ovrtx"))
    assert get_profile("isaaclab").preset_selectors == frozenset({"presets", "physics", "renderer"})


def test_a_profile_subclass_can_add_preset_selectors():
    class MyLab(Profile):
        preset_selectors = Profile.preset_selectors | {"robot"}

    parsed = MyLab(Path("/lab")).parse_train_command("train.py --task T robot=g1 physics=physx env.a=1")
    assert parsed.overrides == ("robot=g1", "physics=physx", "env.a=1")


def test_unparseable_is_none():
    parse = get_profile("isaaclab").parse_train_command
    assert parse("python train.py env.a=1") is None  # no --task
    assert parse("python train.py --task 'T env.a=1") is None  # unbalanced quote
    assert parse("python train.py --task") is None  # flag without a value
    assert parse("") is None


def test_split_overrides():
    kept, dropped = split_overrides(FIXTURE_OVERRIDES + ("env.curriculum_extra.x=1",), ("env.curriculum.",))
    assert kept == (FIXTURE_OVERRIDES[0], FIXTURE_OVERRIDES[1], "env.curriculum_extra.x=1")
    assert dropped == (FIXTURE_OVERRIDES[2],)
    assert split_overrides(("env.a=env.curriculum.x",), ("env.curriculum.",)) == (("env.a=env.curriculum.x",), ())


MODES_HOOK = LAB / "tasks" / "modes.py"
RENDER = RenderCfg(lab_dir=Path("/lab"), python=Path("/lab/env/bin/python"))
HEAD = ["/lab/env/bin/python", "/t/render_play.py", "--output-dir", "/out", "--episodes", "3",
        "--expect-env-yaml", "/mirror/exp/run/params/env.yaml",
        "--camera-eye", "3.0", "0.0", "1.5", "--camera-lookat", "0.0", "0.0", "0.8",
        "--width", "1280", "--height", "720"]
TAIL = ["--", "--task", "Walk-Modes", "--checkpoint", "/mirror/exp/run/model_9.pt"]
OVERRIDES = ["--seed", "42", "env.a=1", "agent.b=x y"]


def make_job(variants, task_hook=None):
    return RenderJob(run_id="cluster/exp/run", run_dir=Path("/mirror/exp/run"), checkpoint=Path("/mirror/exp/run/model_9.pt"),
                     iteration=9,
                     env_config=Path("/mirror/exp/run/params/env.yaml"), task="Walk-Modes", overrides=("env.a=1", "agent.b=x y"), dropped_overrides=("env.curriculum.c=2",),
                     variants=variants, task_hook=task_hook, visualizations=("play.mp4",), episodes=3, seed=42, reason="new")


def play_command(profile, render, job):
    return profile.play_command(render, job, Path("/out"), Path("/t/render_play.py"))


def test_play_command():
    hook = PROFILE.task_hook("Walk-Modes")
    modes = tuple(f"mode_{i:02d}" for i in range(8))
    bridge = ["--bridge", str(PROFILE.bridge)]
    assert play_command(PROFILE, RENDER, make_job(modes, hook)) == (
        HEAD + bridge + ["--task-hook", str(MODES_HOOK), "--variants", *modes, "--same-start"] + TAIL
        + ["--num_envs", "8"] + OVERRIDES)
    assert play_command(PROFILE, RENDER, make_job(())) == (
        HEAD + bridge + ["--same-start"] + TAIL + ["--num_envs", "1"] + OVERRIDES)
    varied = replace(RENDER, same_start=False)
    assert "--same-start" not in play_command(PROFILE, varied, make_job(modes, hook))


def test_play_command_passes_the_added_env_keys_to_the_setup_check():
    job = replace(make_job(()), added_keys=(("env.commands.m.mirrored", False), ("agent.algorithm.x", "a:B"),
                                            ("env.actions.t.name", None)))
    command = play_command(PROFILE, RENDER, job)
    assert command[command.index("--same-start") + 1:command.index("--")] == [
        "--added-key", "commands.m.mirrored=false", "--added-key", "actions.t.name=null"]


def test_play_command_passes_bridge_hook_and_variants():
    hook = PROFILE.task_hook("Walk-Modes")
    assert play_command(PROFILE, RENDER, make_job(("mode_00", "mode_01"), hook)) == [
        *HEAD, "--bridge", str(get_profile("isaaclab").root / "bridge.py"), "--task-hook", str(MODES_HOOK),
        "--variants", "mode_00", "mode_01", "--same-start", *TAIL, "--num_envs", "2", *OVERRIDES]


def test_play_command_uses_the_bridge_of_its_profile():
    command = play_command(get_profile("isaaclab"), RENDER, make_job(()))
    assert command[command.index("--bridge") + 1] == str(get_profile("isaaclab").root / "bridge.py")
    assert "--task-hook" not in command and "--variants" not in command


def test_registry():
    assert "isaaclab" in profile_names() and profile_names() == tuple(sorted(profile_names()))
    assert get_profile("isaaclab").name == "isaaclab"
    with pytest.raises(KeyError):
        get_profile("nope")


def test_stock_flags_exclude_lab_flags():
    stock, lab = get_profile("isaaclab"), PROFILE
    assert "--log" not in stock.flags_without_value and "--log" in lab.flags_without_value
    assert stock.flags_without_value <= lab.flags_without_value


def test_lab_flag_does_not_swallow_an_override_in_the_lab_profile():
    cmd = "python train.py --task T --log env.a=1"
    assert PROFILE.parse_train_command(cmd).overrides == ("env.a=1",)


def test_isaaclab_bridge_enables_cameras_before_the_simulation_starts(monkeypatch):
    """The stock parser turns cameras on only for `capture_env_sensors`; the recorder needs its camera."""
    import importlib.util
    import sys
    import types
    from contextlib import contextmanager
    from types import SimpleNamespace

    seen = {}

    def module(name, **attrs):
        mod = types.ModuleType(name)
        mod.__dict__.update(attrs)
        monkeypatch.setitem(sys.modules, name, mod)
        return mod

    @contextmanager
    def launch_simulation(env_cfg, args_cli):
        seen["enable_cameras"] = args_cli.enable_cameras
        yield

    class CameraCfg:
        OffsetCfg = staticmethod(lambda **kw: kw)

        def __init__(self, **kw):
            pass

    env_cfg = SimpleNamespace(scene=SimpleNamespace(), seed=3, log_dir=None)
    for name in ("isaaclab_rl", "isaaclab_rl.entrypoints", "isaaclab_tasks", "isaaclab"):
        module(name)
    module("isaaclab_rl.entrypoints.backends",
           cli_args_rsl_rl=SimpleNamespace(update_rsl_rl_cfg=lambda agent_cfg, args: agent_cfg))
    module("isaaclab_rl.entrypoints.backends.play_rsl_rl",
           _parse_args=lambda argv: SimpleNamespace(task="T", agent=None, checkpoint="c.pt", enable_cameras=False))
    module("isaaclab_rl.entrypoints.common", apply_env_overrides=lambda args, cfg: None)
    module("isaaclab_tasks.utils",
           resolve_task_config=lambda task, agent, play_mode: (env_cfg, SimpleNamespace(seed=3)))
    module("isaaclab.sim", PinholeCameraCfg=lambda **kw: None)
    module("isaaclab.app", launch_simulation=launch_simulation)
    module("isaaclab.sensors", CameraCfg=CameraCfg)
    module("isaaclab.utils")
    module("isaaclab.utils.assets", retrieve_file_path=lambda path: path)

    path = get_profile("isaaclab").root / "bridge.py"
    spec = importlib.util.spec_from_file_location("isaaclab_bridge_under_test", path)
    bridge = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bridge)
    camera = {"pos": (0, 0, 1), "rot": (0, 0, 0, 1), "width": 64, "height": 48}
    with bridge.configure(["--task", "T"], camera, Path("/tmp/out")) as configured:
        assert configured.args_cli.enable_cameras is True
    assert seen == {"enable_cameras": True}


# Lab folders: `[lab] path` (see docs/lab-folder.md)
HOOK = 'MATCH = ["{match}"]\ndef variants(config):\n    return []\n'
LAB_PROFILE = '''
from pathlib import Path

from tracker.adapters.rslrl import RslRlAdapter
from tracker.profiles import Profile


class LabFormat(RslRlAdapter):
    name = "lab-format"


class LabLauncher:
    name = "lab-launcher"

    def sync_steps(self, settings, src):
        return ()

    def read_jobs(self, settings, src):
        raise NotImplementedError

    def running_check(self):
        raise NotImplementedError


class Acme(Profile):
    name = "acme"
    flags_without_value = Profile.flags_without_value | {"--fast"}

    def launchers(self):
        return {LabLauncher.name: LabLauncher()}

    def adapters(self):
        return {LabFormat.name: LabFormat()}


PROFILE = Acme(Path(__file__).parent)
'''


def lab_folder(path: Path, files: dict[str, str]) -> Path:
    """A lab folder at `path` with `files` (relative path -> text)."""
    for rel, text in files.items():
        (path / rel).parent.mkdir(parents=True, exist_ok=True)
        (path / rel).write_text(text)
    path.mkdir(parents=True, exist_ok=True)
    return path


def lab_settings(tmp_path: Path, lab: str, extra: str = ""):
    """Settings of a config whose [lab] section is `lab`, with `extra` after it."""
    from tracker.config import load_settings

    path = tmp_path / "config.toml"
    path.write_text(f'[paths]\ndata_root = "{tmp_path / "data"}"\nstate_dir = "{tmp_path / "state"}"\n\n'
                    f"[lab]\n{lab}\n{extra}")
    return load_settings(path)


RENDER_SECTION = '\n[render]\nlab_dir = "/lab"\npython = "/lab/python"\n'


def test_a_lab_folder_with_only_tasks_adds_its_hooks_before_the_built_in_ones(tmp_path):
    lab = lab_folder(tmp_path / "lab", {"tasks/walk.py": HOOK.format(match="Walk")})
    s = lab_settings(tmp_path, f'profile = "isaaclab"\npath = "{lab}"')
    built_in = get_profile("isaaclab")
    built_in_hooks = [hook.path for hook in built_in.task_hooks()]
    assert s.profile.name == "isaaclab" and s.profile.bridge == built_in.root / "bridge.py"
    assert s.profile.task_dirs == (lab / "tasks", *built_in.task_dirs)  # the lab folder's hooks come first
    assert [hook.path for hook in s.profile.task_hooks()] == [lab / "tasks" / "walk.py", *built_in_hooks]
    walk = s.profile.task_hook("Walk")
    assert walk.path == lab / "tasks" / "walk.py"
    assert walk.sha == hashlib.sha256((lab / "tasks" / "walk.py").read_bytes()).hexdigest()
    # the built-in profile itself is left as it is
    assert [hook.path for hook in built_in.task_hooks()] == built_in_hooks and built_in.task_hook("Walk") is None


def test_a_lab_folder_with_only_a_bridge_replaces_the_built_in_bridge(tmp_path):
    lab = lab_folder(tmp_path / "lab", {"bridge.py": "def configure(): pass\ndef create(): pass\n"})
    s = lab_settings(tmp_path, f'path = "{lab}"', RENDER_SECTION)
    assert s.profile.name == "isaaclab" and s.profile.task_hooks() == ()
    command = s.profile.play_command(RENDER, make_job(()), Path("/out"), Path("/t/render_play.py"))
    assert command[command.index("--bridge") + 1] == str(lab / "bridge.py")


def test_a_lab_profile_provides_a_launcher_and_an_adapter_its_sources_use(tmp_path):
    from tracker.index import IndexStore
    from tracker.indexer import build_index
    from tracker.launchers import source_launcher

    lab = lab_folder(tmp_path / "lab", {"profile.py": LAB_PROFILE, "bridge.py": "", "tasks/walk.py": HOOK.format(
        match="W")})
    fixture_runs = Path(__file__).parent / "fixtures" / "runs"
    s = lab_settings(tmp_path, f'path = "{lab}"', f'''
[[sources]]
name = "cl"
kind = "ssh"
host = "h"
runs_path = "/remote/runs"
scheduler = "lab-launcher"

[[sources]]
name = "loc"
kind = "local"
adapter = "lab-format"
runs_path = "{fixture_runs}"
''')
    assert type(s.profile).__name__ == "Acme" and s.profile.name == "acme" and s.profile.root == lab
    assert s.profile.parse_train_command("train.py --task T --fast env.a=1").overrides == ("env.a=1",)
    assert [hook.path for hook in s.profile.task_hooks()] == [lab / "tasks" / "walk.py"]  # no built-in hooks
    cl, loc = s.sources
    assert source_launcher(cl).name == "lab-launcher" and source_launcher(loc) is None
    assert loc.run_format.name == "lab-format" and cl.run_format.name == "rslrl"
    store = IndexStore(s.index_dir)
    assert build_index(s, store, now=2e9)["indexed"] > 0


def test_lab_launchers_and_adapters_are_listed_with_the_built_in_ones(tmp_path):
    import re

    from tracker.config import ConfigError
    from tracker.launchers import known_launchers

    lab = lab_folder(tmp_path / "lab", {"profile.py": LAB_PROFILE})
    source = '[[sources]]\nname = "cl"\nkind = "ssh"\nhost = "h"\nruns_path = "/r"\n'
    built_in = list(known_launchers(get_profile("isaaclab")))
    known = re.escape(", ".join([*built_in, "lab-launcher"]))
    with pytest.raises(ConfigError, match=rf"unknown scheduler 'pbs' \(known: {known}\)"):
        lab_settings(tmp_path, f'path = "{lab}"', source + 'scheduler = "pbs"\n')
    with pytest.raises(ConfigError, match=r"unknown adapter 'x' \(known: rslrl, lab-format\)"):
        lab_settings(tmp_path, f'path = "{lab}"', source + 'adapter = "x"\n')
    # without the lab folder, its names are unknown
    known = re.escape(", ".join(built_in))
    with pytest.raises(ConfigError, match=rf"unknown scheduler 'lab-launcher' \(known: {known}\)"):
        lab_settings(tmp_path, "", source + 'scheduler = "lab-launcher"\n')


def test_lab_profile_name_must_match_the_lab_folder_profile(tmp_path):
    from tracker.config import ConfigError

    lab = lab_folder(tmp_path / "lab", {"profile.py": LAB_PROFILE})
    assert lab_settings(tmp_path, f'profile = "acme"\npath = "{lab}"').profile.name == "acme"
    with pytest.raises(ConfigError, match=f"^lab.profile: 'isaaclab'.*{lab / 'profile.py'}.*'acme'"):
        lab_settings(tmp_path, f'profile = "isaaclab"\npath = "{lab}"')


def test_two_task_hooks_with_one_name_fail_naming_both_files(tmp_path):
    """The hooks of all of the profile's task folders are checked when the config loads. (No built-in
    profile has hooks, so a lab profile with two task folders stands in for a lab hook named like a
    built-in one.)"""
    from tracker.config import ConfigError

    profile = LAB_PROFILE.replace('    flags_without_value = Profile.flags_without_value | {"--fast"}\n',
                                  '    flags_without_value = Profile.flags_without_value | {"--fast"}\n\n'
                                  '    def __init__(self, root):\n        super().__init__(root)\n'
                                  '        self.task_dirs = (root / "tasks", root / "shared")\n')
    lab = lab_folder(tmp_path / "lab", {"profile.py": profile, "tasks/walk.py": HOOK.format(match="X"),
                                        "shared/walk.py": HOOK.format(match="Y")})
    with pytest.raises(ConfigError, match=f"^lab.path: task hooks {lab / 'tasks' / 'walk.py'} and"
                                          f" {lab / 'shared' / 'walk.py'} have the same name"):
        lab_settings(tmp_path, f'path = "{lab}"')


@pytest.mark.parametrize(("files", "message"), [
    ({"profile.py": "PROFILE = (\n"}, "profile.py cannot be loaded: SyntaxError"),
    ({"profile.py": "import no_such_module\n"}, "profile.py cannot be loaded: ModuleNotFoundError"),
    ({"profile.py": "X = 1\n"}, "profile.py defines no PROFILE"),
    ({"profile.py": "PROFILE = 'acme'\n"}, "profile.py: PROFILE must be an instance of a tracker.profiles.Profile"),
])
def test_a_lab_profile_that_cannot_be_used_names_its_file(tmp_path, files, message):
    from tracker.config import ConfigError

    lab = lab_folder(tmp_path / "lab", files)
    with pytest.raises(ConfigError, match=f"^lab.path: {lab}/{message}"):
        lab_settings(tmp_path, f'path = "{lab}"')


NAMELESS_ADAPTER = """
from tracker.adapters import RunFormatAdapter


class Nameless(RunFormatAdapter):
    def is_run_dir(self, path):
        return False

    def load_config(self, run_dir):
        return {}

    def read_scalars(self, run_dir):
        return {}
"""


NO_RUNNING_CHECK = """
class NoCheck(LabLauncher):
    running_check = None
"""
GLOB_WITHOUT_ITERATION = NAMELESS_ADAPTER.replace("class Nameless(RunFormatAdapter):", """
class Globbing(RunFormatAdapter):
    name = "globbing"
    checkpoint_glob = "model_*.pt"
""")


@pytest.mark.parametrize(("method", "returns", "extra", "message"), [
    ("adapters", '{"duck": Duck()}', "class Duck:\n    name = 'duck'\n",
     r"adapter 'duck' must be a subclass of tracker\.adapters\.RunFormatAdapter, got Duck$"),
    ("adapters", '{"nameless": Nameless()}', NAMELESS_ADAPTER, r"adapter 'nameless' has no name;"),
    ("adapters", '{"other": LabFormat()}', "", r"adapter 'other' is named 'lab-format'; adapters\(\) must list"),
    ("launchers", '{"other": LabLauncher()}', "", r"launcher 'other' is named 'lab-launcher'; launchers\(\) must"),
    ("adapters", '[LabFormat()]', "", r"adapters\(\) must return a dict \{name: adapter\}, got list$"),
    ("launchers", '{"lab-launcher": NoCheck()}', NO_RUNNING_CHECK,
     r"launcher 'lab-launcher' has no running_check\(\); a launcher needs sync_steps\(\), read_jobs\(\) and"
     r" running_check\(\) \(see docs/development\.md\)$"),
    ("adapters", '{"globbing": Globbing()}', GLOB_WITHOUT_ITERATION,
     r"adapter 'globbing' sets checkpoint_glob but does not override checkpoint_iteration\(\);"),
])
def test_what_a_lab_profile_supplies_is_checked_when_the_config_loads(tmp_path, method, returns, extra, message):
    from tracker.config import ConfigError

    original = {"adapters": "{LabFormat.name: LabFormat()}", "launchers": "{LabLauncher.name: LabLauncher()}"}[method]
    profile = LAB_PROFILE.replace(f"return {original}", f"return {returns}")
    profile = profile.replace("\nclass Acme", f"{extra}\n\nclass Acme")
    lab = lab_folder(tmp_path / "lab", {"profile.py": profile})
    with pytest.raises(ConfigError, match=f"^lab.path: {lab / 'profile.py'}: {message}"):
        lab_settings(tmp_path, f'path = "{lab}"')  # no source names it


@pytest.mark.parametrize("method", ["adapters", "launchers"])
def test_a_lab_profile_whose_adapters_or_launchers_fail_names_its_file(tmp_path, method):
    from tracker.config import ConfigError

    definition = f"    def {method}(self):\n"
    profile = LAB_PROFILE.replace(definition, f"{definition}        raise RuntimeError('boom')\n")
    lab = lab_folder(tmp_path / "lab", {"profile.py": profile})
    message = f"^lab.path: {lab / 'profile.py'}: {method}\\(\\) failed: RuntimeError: boom$"
    with pytest.raises(ConfigError, match=message):
        lab_settings(tmp_path, f'path = "{lab}"')


def test_a_lab_path_that_is_not_a_folder_fails(tmp_path):
    from tracker.config import ConfigError

    with pytest.raises(ConfigError, match=f"^lab.path: {tmp_path / 'nope'} is not a folder"):
        lab_settings(tmp_path, f'path = "{tmp_path / "nope"}"')
    (tmp_path / "file").write_text("")
    with pytest.raises(ConfigError, match=f"^lab.path: {tmp_path / 'file'} is not a folder"):
        lab_settings(tmp_path, f'path = "{tmp_path / "file"}"')


def test_a_bridge_that_cannot_be_loaded_names_its_file(tmp_path):
    from tracker.config import ConfigError

    lab = lab_folder(tmp_path / "lab", {"bridge.py": "def configure(:\n"})
    with pytest.raises(ConfigError, match=f"^lab.path: simulator bridge {lab / 'bridge.py'} cannot be loaded"):
        lab_settings(tmp_path, f'path = "{lab}"', RENDER_SECTION)
    assert lab_settings(tmp_path, f'path = "{lab}"').render is None  # only rendering uses the bridge


def test_a_lab_profile_without_a_bridge_renders_with_the_isaaclab_bridge(tmp_path):
    lab = lab_folder(tmp_path / "lab", {"profile.py": LAB_PROFILE})
    s = lab_settings(tmp_path, f'path = "{lab}"', RENDER_SECTION)
    assert s.profile.name == "acme" and s.profile.bridge == get_profile("isaaclab").bridge
    (lab / "bridge.py").write_text("")  # the folder's own bridge wins
    assert lab_settings(tmp_path, f'path = "{lab}"', RENDER_SECTION).profile.bridge == lab / "bridge.py"


def test_a_relative_lab_path_gives_absolute_bridge_and_hook_paths(tmp_path, monkeypatch):
    lab = lab_folder(tmp_path / "lab", {"bridge.py": "", "tasks/walk.py": HOOK.format(match="Walk")})
    monkeypatch.chdir(tmp_path)
    s = lab_settings(tmp_path, 'path = "lab"', RENDER_SECTION)
    assert s.profile.bridge == lab / "bridge.py" and s.profile.bridge.is_absolute()
    assert s.profile.task_hook("Walk").path == lab / "tasks" / "walk.py"
    assert s.profile.task_dirs[0].is_absolute()


def test_a_lab_profile_may_define_dataclasses_with_postponed_annotations(tmp_path):
    # the pattern of the test lab's launchers (tests/lab/launchers.py)
    source = "from __future__ import annotations\n\nfrom dataclasses import dataclass\n" + LAB_PROFILE.replace(
        'class LabLauncher:\n    name = "lab-launcher"\n',
        '@dataclass(frozen=True)\nclass LabLauncher:\n    name: str = "lab-launcher"\n    timeout: int = 5\n')
    assert "timeout" in source
    lab = lab_folder(tmp_path / "lab", {"profile.py": source})
    s = lab_settings(tmp_path, f'path = "{lab}"', '[[sources]]\nname = "cl"\nkind = "ssh"\nhost = "h"\n'
                                                  'runs_path = "/r"\nscheduler = "lab-launcher"\n')
    assert s.sources[0].launcher.name == "lab-launcher" and s.sources[0].launcher.timeout == 5


def test_a_lab_profile_that_fails_to_load_is_not_left_in_sys_modules(tmp_path):
    import sys

    from tracker.config import ConfigError

    lab = lab_folder(tmp_path / "lab", {"profile.py": "raise RuntimeError('boom')\n"})
    before = set(sys.modules)
    with pytest.raises(ConfigError, match="boom"):
        lab_settings(tmp_path, f'path = "{lab}"')
    assert not {name for name in set(sys.modules) - before if name.startswith("tracker_lab_profile_")}


def test_a_lab_hook_that_cannot_be_loaded_names_its_file(tmp_path):
    lab = lab_folder(tmp_path / "lab", {"tasks/broken.py": "MATCH = [\n"})
    s = lab_settings(tmp_path, f'path = "{lab}"')
    with pytest.raises(ValueError, match=f"task hook {lab / 'tasks' / 'broken.py'} cannot be loaded"):
        s.profile.task_hooks()


def test_render_modes_message_names_the_folders_of_the_lab_folder_profile(tmp_path):
    lab = lab_folder(tmp_path / "lab", {})
    with pytest.raises(ValueError, match=f"moved to task hooks: {lab / 'tasks'}/, "
                                         f"{get_profile('isaaclab').root / 'tasks'}/"):
        lab_settings(tmp_path, f'path = "{lab}"', RENDER_SECTION + '[render.modes]\ncount_key = "k"\n')


def test_two_lab_folders_loaded_one_after_the_other_do_not_interfere(tmp_path):
    first = lab_folder(tmp_path / "a" / "lab", {"profile.py": LAB_PROFILE, "tasks/walk.py": HOOK.format(match="A")})
    second = lab_folder(tmp_path / "b" / "lab", {"profile.py": LAB_PROFILE.replace('"acme"', '"other"').replace(
        '"lab-launcher"', '"other-launcher"'), "tasks/walk.py": HOOK.format(match="B")})
    source = '[[sources]]\nname = "cl"\nkind = "ssh"\nhost = "h"\nruns_path = "/r"\nscheduler = "{}"\n'
    a = lab_settings(tmp_path / "a", f'path = "{first}"', source.format("lab-launcher"))
    b = lab_settings(tmp_path / "b", f'path = "{second}"', source.format("other-launcher"))
    assert (a.profile.name, b.profile.name) == ("acme", "other")
    assert (a.sources[0].launcher.name, b.sources[0].launcher.name) == ("lab-launcher", "other-launcher")
    walk_b, walk_a = b.profile.task_hook("B"), a.profile.task_hook("A")  # B's hooks loaded first
    assert walk_a.path == first / "tasks" / "walk.py" and walk_b.path == second / "tasks" / "walk.py"
    assert a.profile.task_hook("B") is None and b.profile.task_hook("A") is None
    assert walk_a.variants.__module__ != walk_b.variants.__module__


# A lab launcher with its own `[[sources]]` key: the core hands it the key and keeps what it returns.
QUEUE_LAUNCHER = '''
class QueueLauncher(LabLauncher):
    name = "queue-launcher"
    option_keys = ("queue",)

    def check_options(self, source_name, kind, options):
        if options.get("queue") == "none":
            raise ValueError(f"source {source_name!r}: queue 'none' is not a queue")
        return {key: value.upper() for key, value in options.items()}
'''
QUEUE_SOURCE = '[[sources]]\nname = "cl"\nkind = "ssh"\nhost = "h"\nruns_path = "/r"\n'


def queue_lab(tmp_path: Path) -> Path:
    profile = LAB_PROFILE.replace("{LabLauncher.name: LabLauncher()}",
                                  "{LabLauncher.name: LabLauncher(), QueueLauncher.name: QueueLauncher()}")
    profile = profile.replace("\nclass Acme", f"{QUEUE_LAUNCHER}\n\nclass Acme")
    return lab_folder(tmp_path / "lab", {"profile.py": profile})


def test_a_lab_launcher_checks_its_own_source_keys(tmp_path):
    from tracker.config import ConfigError

    lab = f'path = "{queue_lab(tmp_path)}"'
    [src] = lab_settings(tmp_path, lab, QUEUE_SOURCE + 'scheduler = "queue-launcher"\nqueue = "gpu"\n').sources
    assert dict(src.launcher_options) == {"queue": "GPU"}
    with pytest.raises(ConfigError, match=r"^source 'cl': queue 'none' is not a queue$"):
        lab_settings(tmp_path, lab, QUEUE_SOURCE + 'scheduler = "queue-launcher"\nqueue = "none"\n')
    with pytest.raises(ConfigError, match=r"^source 'cl': queue needs a scheduler.*\(known: queue-launcher\)$"):
        lab_settings(tmp_path, lab, QUEUE_SOURCE + 'queue = "gpu"\n')
    with pytest.raises(ConfigError, match=r"^source 'cl': queue is not a setting of scheduler 'lab-launcher'.*"
                                          r"queue-launcher"):
        lab_settings(tmp_path, lab, QUEUE_SOURCE + 'scheduler = "lab-launcher"\nqueue = "gpu"\n')
    with pytest.raises(ConfigError, match=r"^sources\[1\]\.queu: unknown key; did you mean queue\?$"):
        lab_settings(tmp_path, lab, QUEUE_SOURCE + 'scheduler = "queue-launcher"\nqueu = "gpu"\n')


def test_a_lab_launcher_without_an_options_check_takes_no_source_keys(tmp_path):
    from tracker.config import ConfigError

    lab = f'path = "{queue_lab(tmp_path)}"'
    [src] = lab_settings(tmp_path, lab, QUEUE_SOURCE + 'scheduler = "lab-launcher"\n').sources
    assert src.launcher_options == {}
    with pytest.raises(ConfigError, match=r"^source 'cl': queue is not a setting of scheduler 'lab-launcher'"):
        lab_settings(tmp_path, lab, QUEUE_SOURCE + 'scheduler = "lab-launcher"\nqueue = "/l"\n')


SPLIT_PROFILE = '''
from pathlib import Path

from tracker.profiles import Profile

from .flags import FLAGS


class Split(Profile):
    name = "split"
    flags_without_value = Profile.flags_without_value | FLAGS


PROFILE = Split(Path(__file__).parent)
'''


def test_a_lab_profile_imports_the_folder_s_other_modules(tmp_path):
    lab = lab_folder(tmp_path / "lab", {"profile.py": SPLIT_PROFILE, "flags.py": 'FLAGS = frozenset({"--fast"})\n'})
    s = lab_settings(tmp_path, f'path = "{lab}"')
    assert s.profile.name == "split" and "--fast" in s.profile.flags_without_value
    assert import_lab_module(lab, "flags").FLAGS == frozenset({"--fast"})
    # a later load reads the folder's files again
    (lab / "flags.py").write_text('FLAGS = frozenset({"--slower"})\n')
    assert "--slower" in lab_settings(tmp_path, f'path = "{lab}"').profile.flags_without_value


def test_an_error_in_another_module_of_the_lab_folder_names_the_profile(tmp_path):
    from tracker.config import ConfigError

    lab = lab_folder(tmp_path / "lab", {"profile.py": SPLIT_PROFILE, "flags.py": "raise RuntimeError('boom')\n"})
    with pytest.raises(ConfigError, match=f"^lab.path: {lab}/profile.py cannot be loaded: RuntimeError: boom"):
        lab_settings(tmp_path, f'path = "{lab}"')
    (lab / "flags.py").write_text('FLAGS = frozenset()\n')  # fixed: loads at the next try
    assert lab_settings(tmp_path, f'path = "{lab}"').profile.name == "split"
