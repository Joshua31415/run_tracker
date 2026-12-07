from pathlib import Path

import pytest
from testlab import LAB

from tracker.config import ConfigError, DescribeCfg, config_path, load_settings
from tracker.profiles import get_profile

EXAMPLE_CONFIG = Path(__file__).parent.parent / "config.example.toml"  # config.toml is the user's own, git-ignored
LAB_SECTION = f'[lab]\npath = "{LAB}"\n'  # the test lab, whose launcher `jobs` reads logs_path and scripts_path


def write_config(tmp_path: Path, *, cron: str = "0 7 * * *", host: str = "127.0.0.1", sources: str,
                 sync: str = "") -> Path:
    path = tmp_path / "config.toml"
    path.write_text(f"""
[paths]
data_root = "{tmp_path / 'data'}"
state_dir = "{tmp_path / 'state'}"

[server]
host = "{host}"
port = 8000

[sync]
cron = "{cron}"
{sync}

[status]
running_window_minutes = 15
slurm_match_window_minutes = 30

[defaults]
diff_ignore_keys = []
table_columns = []
pinned_curves = []

{sources}
""")
    return path


def local_source(name: str, runs_path: Path, kind: str = "local") -> str:
    return f"""
[[sources]]
name = "{name}"
kind = "{kind}"
adapter = "rslrl"
runs_path = "{runs_path}"
"""


SSH_BLOCK_START = "# [[sources]]\n"


def example_with_ssh_source(tmp_path: Path) -> Path:
    """The example config with its commented-out ssh source uncommented, as a user would do it: the
    block's lines lose their leading `# ` (its own comments, `# # ...`, stay comments)."""
    text = EXAMPLE_CONFIG.read_text()
    start = text.index(SSH_BLOCK_START)
    end = text.index("\n\n", start)
    block = "\n".join(line.removeprefix("# ") for line in text[start:end].splitlines())
    path = tmp_path / "config.toml"
    path.write_text(text[:start] + block + text[end:])
    return path


def test_loads_example_config():
    s = load_settings(EXAMPLE_CONFIG)
    assert s.profile.name == "isaaclab"
    assert s.sync_cron == "0 7 * * *"
    assert s.port == 8000 and s.host == "127.0.0.1"
    assert s.annotations_db == Path.home() / ".local/share/experiment-tracker/annotations.db"
    assert s.require_mount is None
    assert s.job_match_window_min == 60
    assert s.sync_running_interval_min == 10
    assert s.sync_checkpoint_every == 2500


def test_example_config_as_written_has_only_the_local_source():
    """`tracker init` and two edits (data_root, the local runs_path) give a working config: no ssh
    source to delete first."""
    assert [src.name for src in load_settings(EXAMPLE_CONFIG).sources] == ["local"]


def test_example_config_ssh_source_loads_when_uncommented(tmp_path):
    s = load_settings(example_with_ssh_source(tmp_path))
    local, ssh = s.sources
    assert local.name == "local" and ssh.name != "local"
    assert ssh.kind == "ssh" and ssh.host and ssh.skip and ssh.scheduler is None
    assert ssh.runs_path.startswith("/") and ssh.runs_path.endswith("/runs")
    assert s.runs_root(ssh) == Path.home() / "experiment-tracker-data/runs" / ssh.name
    assert ssh.launcher_options == {}


def test_example_config_has_local_source():
    s = load_settings(EXAMPLE_CONFIG)
    local = s.source("local")
    assert local.kind == "local"
    assert s.runs_root(local) == Path.home() / "path/to/lab/logs" and local.launcher_options == {}


def test_a_run_folder_is_under_the_runs_root_of_its_source(tmp_path):
    s = load_settings(example_with_ssh_source(tmp_path))
    for src in s.sources:
        assert s.run_dir(src, "exp", "run") == s.runs_root(src) / "exp/run"
        assert s.run_dir(src, "group/exp", "run") == s.runs_root(src) / "group/exp/run"


def test_local_source_is_read_in_place(tmp_path):
    s = load_settings(write_config(tmp_path, sources=local_source("local", tmp_path)))
    assert s.runs_root(s.source("local")) == tmp_path
    assert s.source("local").launcher_options == {}
    assert s.require_mount is None and s.data_root_available()  # the key is optional
    assert s.job_match_window_min == 30


def test_job_match_window_defaults_to_60_minutes(tmp_path):
    path = write_config(tmp_path, sources=local_source("local", tmp_path))
    path.write_text(path.read_text().replace("slurm_match_window_minutes = 30\n", ""))
    assert load_settings(path).job_match_window_min == 60


def test_job_match_window_has_a_neutral_name_and_the_old_one(tmp_path):
    path = write_config(tmp_path, sources=local_source("local", tmp_path))
    path.write_text(path.read_text().replace("slurm_match_window_minutes = 30", "job_match_window_minutes = 20"))
    assert load_settings(path).job_match_window_min == 20
    path.write_text(path.read_text().replace("job_match_window_minutes = 20",
                                             "job_match_window_minutes = 20\nslurm_match_window_minutes = 30"))
    with pytest.raises(ConfigError, match=r"^status\.job_match_window_minutes: .*slurm_match_window_minutes.*not both"):
        load_settings(path)


def test_rejects_unknown_kind_and_duplicate_source_names(tmp_path):
    bad_kind = write_config(tmp_path, sources=local_source("weird", tmp_path, kind="ftp"))
    with pytest.raises(ValueError, match="weird"):
        load_settings(bad_kind)

    duplicate = write_config(
        tmp_path, sources=local_source("twice", tmp_path) + local_source("twice", tmp_path)
    )
    with pytest.raises(ValueError, match="twice"):
        load_settings(duplicate)


def test_rejects_invalid_cron(tmp_path):
    with pytest.raises(ValueError, match="soon"):
        load_settings(write_config(tmp_path, cron="soon", sources=local_source("local", tmp_path)))


@pytest.mark.parametrize("sync, minutes", [("", 0), ("running_interval_minutes = 0", 0),
                                           ("running_interval_minutes = 2", 2), ("running_interval_minutes = 10", 10)])
def test_running_interval(tmp_path, sync, minutes):
    path = write_config(tmp_path, sources=local_source("a", tmp_path), sync=sync)
    assert load_settings(path).sync_running_interval_min == minutes


@pytest.mark.parametrize("value", ["1", "-1", "1.5", '"10"', "true"])
def test_interval_below_two_minutes_is_rejected(tmp_path, value):
    path = write_config(tmp_path, sources=local_source("a", tmp_path), sync=f"running_interval_minutes = {value}")
    with pytest.raises(ValueError, match="sync.running_interval_minutes"):
        load_settings(path)


@pytest.mark.parametrize("sync, every", [("", 0), ("checkpoint_every = 0", 0), ("checkpoint_every = 2500", 2500)])
def test_checkpoint_every(tmp_path, sync, every):
    path = write_config(tmp_path, sources=local_source("a", tmp_path), sync=sync)
    assert load_settings(path).sync_checkpoint_every == every


@pytest.mark.parametrize("value", ["-1", "-2500", "2500.0", '"2500"', "true"])
def test_negative_checkpoint_every_is_rejected(tmp_path, value):
    path = write_config(tmp_path, sources=local_source("a", tmp_path), sync=f"checkpoint_every = {value}")
    with pytest.raises(ValueError, match="sync.checkpoint_every"):
        load_settings(path)


def test_server_listens_on_loopback_only(tmp_path):
    source = local_source("local", tmp_path)
    assert load_settings(write_config(tmp_path, host="localhost", sources=source)).host == "localhost"
    for host in ["0.0.0.0", "192.168.1.5", "::", ""]:
        with pytest.raises(ValueError, match="server.host"):
            load_settings(write_config(tmp_path, host=host, sources=source))


def source_block(name: str = "s", kind: str = "local", adapter: str = "rslrl", host: str | None = None,
                 runs_path: str = "/runs") -> str:
    host_line = f'host = "{host}"\n' if host is not None else ""
    return f"""
[[sources]]
name = "{name}"
kind = "{kind}"
adapter = "{adapter}"
{host_line}runs_path = "{runs_path}"
"""


def test_rejects_unknown_adapter_naming_the_known_ones(tmp_path):
    with pytest.raises(ValueError, match=r"'s'.*'rslr'.*rslrl"):
        load_settings(write_config(tmp_path, sources=source_block(adapter="rslr")))


def test_ssh_source_needs_a_host(tmp_path):
    with pytest.raises(ValueError, match="'cl'.*host"):
        load_settings(write_config(tmp_path, sources=source_block(name="cl", kind="ssh")))
    s = load_settings(write_config(tmp_path, sources=source_block(name="cl", kind="ssh", host="login")))
    assert s.source("cl").host == "login"


@pytest.mark.parametrize("name", ["", ".", "..", "a/b", "/abs"])
def test_rejects_source_names_that_are_not_one_folder_name(tmp_path, name):
    with pytest.raises(ValueError, match="source name"):
        load_settings(write_config(tmp_path, sources=source_block(name=name)))


def write_paths_config(tmp_path: Path, data_root: str, state_dir: str, require_mount: str | None) -> Path:
    path = write_config(tmp_path, sources=source_block())
    mount_line = f'require_mount = "{require_mount}"\n' if require_mount is not None else ""
    text = path.read_text().replace(f'data_root = "{tmp_path / "data"}"', f'data_root = "{data_root}"')
    text = text.replace(f'state_dir = "{tmp_path / "state"}"', f'state_dir = "{state_dir}"\n{mount_line}')
    path.write_text(text)
    return path


def test_data_root_must_be_on_the_required_mount(tmp_path):
    ok = load_settings(write_paths_config(tmp_path, "/mnt/disk/exp", "/home/u/state", "/mnt/disk"))
    assert ok.data_root == Path("/mnt/disk/exp") and ok.require_mount == Path("/mnt/disk")
    with pytest.raises(ValueError, match="data_root"):
        load_settings(write_paths_config(tmp_path, "/mnt/other/exp", "/home/u/state", "/mnt/disk"))


@pytest.mark.parametrize("state_dir, require_mount", [
    ("/mnt/disk/exp/state", "/mnt/disk"),  # inside data_root
    ("/mnt/disk/exp", "/mnt/disk"),  # data_root itself
    ("/mnt/disk/state", "/mnt/disk"),  # on the data disk, beside data_root
])
def test_state_dir_must_not_be_on_the_data_disk(tmp_path, state_dir, require_mount):
    with pytest.raises(ValueError, match="state_dir"):
        load_settings(write_paths_config(tmp_path, "/mnt/disk/exp", state_dir, require_mount))


RENDER_MINIMAL = """
[render]
lab_dir = "~/lab"
python = "env/bin/python"
"""

RENDER_FULL = """
[render]
episodes = 3
after_sync = true
skip_running = true
drop_overrides = ["env.curriculum."]
lab_dir = "~/lab"
python = "env_isaaclab/bin/python"
seed = 42
timeout_minutes = 15
parallel_runs = 1
max_attempts = 3

[render.camera]
eye = [3.0, 0.0, 1.5]
lookat = [0.0, 0.0, 0.8]
width = 1280
height = 720

[render.env]
MODEL_CHECKPOINT_PATH = "~/baselines/model/v1/last.pt"

[render.experiments.g1_push]
task = "Walk"
overrides = []
"""


def render_settings(tmp_path: Path, render: str):
    return load_settings(write_config(tmp_path, sources=local_source("local", tmp_path) + render))


def test_no_render_section_means_none(tmp_path):
    assert render_settings(tmp_path, "").render is None


def test_render_defaults(tmp_path):
    r = render_settings(tmp_path, RENDER_MINIMAL).render
    assert r.episodes == 3 and r.after_sync is True and r.skip_running is True
    assert r.drop_overrides == ()
    assert r.seed == 42 and r.timeout_minutes == 15 and r.parallel_runs == 1 and r.max_attempts == 2
    assert r.lab_dir == Path.home() / "lab"
    assert r.python == Path.home() / "lab/env/bin/python"
    assert r.camera.eye == (3.0, 0.0, 1.5) and r.camera.lookat == (0.0, 0.0, 0.8)
    assert (r.camera.width, r.camera.height) == (1280, 720)
    assert dict(r.env) == {} and dict(r.experiments) == {}


def test_render_absolute_python_is_kept(tmp_path):
    r = render_settings(tmp_path, '[render]\nlab_dir = "~/lab"\npython = "/usr/bin/python3"\n').render
    assert r.python == Path("/usr/bin/python3")


def test_render_full_section(tmp_path):
    s = render_settings(tmp_path, RENDER_FULL)
    r = s.render
    assert r.env["MODEL_CHECKPOINT_PATH"].startswith(str(Path.home()))
    assert r.max_attempts == 3
    assert r.experiments["g1_push"].task == "Walk"
    assert r.experiments["g1_push"].overrides == ()
    assert s.render_logs_dir == s.state_dir / "render_logs"
    assert s.render_tmp_dir == s.state_dir / "render_tmp"


@pytest.mark.parametrize(("extra", "key"), [
    ("episodes = 0", "episodes"),
    ("parallel_runs = 0", "parallel_runs"),
    ("timeout_minutes = 0", "timeout_minutes"),
    ("max_attempts = 0", "max_attempts"),
    ("[render.camera]\neye = [1.0, 2.0]", "eye"),
])
def test_render_rejects_bad_values(tmp_path, extra, key):
    with pytest.raises(ValueError, match=key):
        render_settings(tmp_path, RENDER_MINIMAL + extra + "\n")


def test_example_config_has_render_section():
    r = load_settings(EXAMPLE_CONFIG).render
    assert r is not None and r.episodes == 3 and r.max_attempts == 2
    assert r.lab_dir == Path.home() / "path/to/lab"
    assert r.python == Path.home() / "path/to/lab/env/bin/python"
    assert r.drop_overrides == ()
    assert dict(r.experiments) == {} and dict(r.env) == {}


def test_render_modes_section_is_rejected(tmp_path):
    tasks = get_profile("isaaclab").root / "tasks"
    with pytest.raises(ValueError, match=f"^render.modes: behavior modes moved to task hooks: {tasks}/$"):
        render_settings(tmp_path, RENDER_MINIMAL + '[render.modes]\ncount_key = "k"\ncommand = "c"\n')


def test_render_modes_message_names_the_configured_profile(tmp_path):
    with pytest.raises(ValueError, match=f"moved to task hooks: {LAB / 'tasks'}/$"):
        render_settings(tmp_path, RENDER_MINIMAL + '[render.modes]\ncount_key = "k"\n' + LAB_SECTION)


@pytest.mark.parametrize(("extra", "key"), [
    ('drop_overrides = "env.curriculum."', "drop_overrides"),  # a string would drop every override
    ('drop_overrides = [""]', "drop_overrides"),
    ('after_sync = "no"', "after_sync"),
    ('skip_running = 0', "skip_running"),
])
def test_render_rejects_wrong_types(tmp_path, extra, key):
    with pytest.raises(ValueError, match=key):
        render_settings(tmp_path, RENDER_MINIMAL + extra + "\n")


def test_render_needs_lab_dir_and_python(tmp_path):
    with pytest.raises(ValueError, match="lab_dir"):
        render_settings(tmp_path, '[render]\npython = "p"\n')
    with pytest.raises(ValueError, match="python"):
        render_settings(tmp_path, '[render]\nlab_dir = "~/lab"\n')


@pytest.mark.parametrize("trash, days", [("", 30), ("[trash]\nkeep_days = 7", 7), ("[trash]\nkeep_days = 0", 0)])
def test_trash_keep_days(tmp_path, trash, days):
    path = write_config(tmp_path, sources=local_source("a", tmp_path) + trash)
    assert load_settings(path).trash_keep_days == days


@pytest.mark.parametrize("value", ["-1", "1.5", '"30"', "true"])
def test_rejects_bad_trash_keep_days(tmp_path, value):
    path = write_config(tmp_path, sources=local_source("a", tmp_path) + f"[trash]\nkeep_days = {value}")
    with pytest.raises(ValueError, match="trash.keep_days"):
        load_settings(path)


def test_scheduler_is_for_ssh_sources_and_must_be_known(tmp_path):
    ssh = LAB_SECTION + source_block(kind="ssh", host="h")
    assert load_settings(write_config(tmp_path, sources=ssh)).sources[0].scheduler is None
    assert load_settings(write_config(tmp_path, sources=ssh + 'scheduler = "jobs"\n')).sources[0].scheduler == "jobs"
    for bad in (ssh + 'scheduler = "pbs"\n', LAB_SECTION + source_block(kind="local") + 'scheduler = "jobs"\n'):
        with pytest.raises(ValueError, match="scheduler"):
            load_settings(write_config(tmp_path, sources=bad))


@pytest.mark.parametrize("key", ["logs_path", "scripts_path"])
def test_launcher_options_need_a_scheduler(tmp_path, key):
    # Without a scheduler a source has no job launcher, which reads these keys.
    source = LAB_SECTION + source_block(kind="ssh", host="h") + f'{key} = "/jobs"\n'
    with pytest.raises(ConfigError, match=rf"^source 's': {key} needs a scheduler.*\(known: jobs\)"):
        load_settings(write_config(tmp_path, sources=source))
    with pytest.raises(ConfigError, match=f"^source 's': only an ssh source can have a {key}$"):
        load_settings(write_config(tmp_path, sources=LAB_SECTION + source_block(kind="local") + f'{key} = "/jobs"\n'))
    [src] = load_settings(write_config(tmp_path, sources=source + 'scheduler = "jobs"\n')).sources
    assert (src.scheduler, dict(src.launcher_options)) == ("jobs", {key: "/jobs"})


def test_launcher_options_are_the_keys_the_core_does_not_own_and_read_only(tmp_path):
    source = LAB_SECTION + source_block(kind="ssh", host="h") + ('scheduler = "jobs"\nlogs_path = "/l"\n'
                                                                  'scripts_path = "/j"\nskip = ["x"]\n')
    [src] = load_settings(write_config(tmp_path, sources=source)).sources
    assert dict(src.launcher_options) == {"logs_path": "/l", "scripts_path": "/j"}
    assert src.skip == ("x",) and not hasattr(src, "logs_path")
    with pytest.raises(TypeError):
        src.launcher_options["logs_path"] = "/other"  # type: ignore[index]


def test_a_launcher_option_with_a_typo_is_unknown_with_a_hint(tmp_path):
    for scheduler in ("", 'scheduler = "jobs"\n'):
        source = LAB_SECTION + source_block(kind="ssh", host="h") + scheduler + 'logs_pth = "/l"\n'
        with pytest.raises(ConfigError, match=r"^sources\[1\]\.logs_pth: unknown key; did you mean logs_path\?$"):
            load_settings(write_config(tmp_path, sources=source))


def test_a_launcher_option_of_the_wrong_type_is_refused(tmp_path):
    source = LAB_SECTION + source_block(kind="ssh", host="h") + 'scheduler = "jobs"\nlogs_path = 3\n'
    with pytest.raises(ConfigError, match=r"^source 's': logs_path: expected an absolute path, got 3$"):
        load_settings(write_config(tmp_path, sources=source))


def test_no_play_section_means_none(tmp_path):
    assert render_settings(tmp_path, RENDER_MINIMAL).play is None


def test_play_section(tmp_path):
    s = render_settings(tmp_path, RENDER_MINIMAL + '[play]\nscript = "cli/play.py"\n')
    assert s.play.script == Path("cli/play.py") and s.play.num_envs == 8
    assert s.play.args == ()
    assert s.play_logs_dir == s.state_dir / "play_logs" and s.play_runs_dir == s.state_dir / "play_runs"
    s = render_settings(tmp_path, RENDER_MINIMAL + '[play]\nscript = "p.py"\nnum_envs = 4\nargs = []\n')
    assert s.play.num_envs == 4 and s.play.args == ()


@pytest.mark.parametrize(("play", "key"), [
    ("num_envs = 4", "play.script"),
    ('script = ""', "play.script"),
    ('script = "p.py"\nnum_envs = 0', "play.num_envs"),
    ('script = "p.py"\nargs = "--real-time"', "play.args"),
])
def test_play_rejects_bad_values(tmp_path, play, key):
    with pytest.raises(ValueError, match=key):
        render_settings(tmp_path, RENDER_MINIMAL + "[play]\n" + play + "\n")


def test_example_config_has_play_section():
    p = load_settings(EXAMPLE_CONFIG).play
    assert p is not None and p.script == Path("path/to/play.py")
    assert p.num_envs == 8 and p.args == ()


def test_lab_profile_defaults_to_isaaclab(tmp_path):
    assert load_settings(write_config(tmp_path, sources="")).profile.name == "isaaclab"


def test_lab_profile_is_read_and_checked(tmp_path):
    ok = write_config(tmp_path, sources="")
    ok.write_text(ok.read_text() + '\n[lab]\nprofile = "isaaclab"\n')
    assert load_settings(ok).profile.name == "isaaclab"
    ok.write_text(ok.read_text().replace('"isaaclab"', '"acme"'))
    with pytest.raises(ValueError, match=r"lab.profile.*acme.*\(known: .*isaaclab"):
        load_settings(ok)


def test_describe_is_off_without_section(settings):
    assert settings.describe is None


def test_describe_section_defaults(tmp_path, settings_text):
    path = tmp_path / "c.toml"
    path.write_text(settings_text + "\n[describe]\n")
    cfg = load_settings(path).describe
    assert cfg == DescribeCfg(claude=Path("~/.local/bin/claude").expanduser(), model="opus", timeout_minutes=5)


def test_describe_section_values(tmp_path, settings_text):
    path = tmp_path / "c.toml"
    path.write_text(settings_text + '\n[describe]\nclaude = "~/bin/claude"\nmodel = "sonnet"\ntimeout_minutes = 2\n')
    cfg = load_settings(path).describe
    assert cfg == DescribeCfg(claude=Path("~/bin/claude").expanduser(), model="sonnet", timeout_minutes=2)


@pytest.mark.parametrize(("body", "key"), [
    ("timeout_minutes = 0", "describe.timeout_minutes"),
    ("timeout_minutes = -1", "describe.timeout_minutes"),
    ('model = ""', "describe.model"),
    ('claude = ""', "describe.claude"),
])
def test_describe_rejects_bad_values(tmp_path, settings_text, body, key):
    path = tmp_path / "c.toml"
    path.write_text(settings_text + f"\n[describe]\n{body}\n")
    with pytest.raises(ValueError, match=key):
        load_settings(path)


# Defaults, errors, unknown keys, types, lookup (see the module docstring of tracker.config)
MINIMAL = """
[paths]
data_root = "{data}"

[[sources]]
name = "cl"
kind = "ssh"
host = "cl"
runs_path = "/remote/runs"
"""


def minimal_config(tmp_path: Path, extra: str = "", sources: bool = True, top: str = "") -> Path:
    """The minimal config, with `extra` at the end (in the source block) and `top` before any table."""
    path = tmp_path / "config.toml"
    text = MINIMAL.format(data=tmp_path / "data")
    path.write_text(top + (text if sources else text.split("[[sources]]")[0]) + extra)
    return path


def test_a_minimal_config_takes_the_defaults(tmp_path):
    s = load_settings(minimal_config(tmp_path))
    assert s.data_root == tmp_path / "data"
    assert s.state_dir == Path.home() / ".local/share/experiment-tracker"
    assert (s.host, s.port, s.sync_cron) == ("127.0.0.1", 8000, "0 7 * * *")
    assert (s.running_window_min, s.job_match_window_min) == (15, 60)
    assert s.default_diff_ignore_keys == ("env.log_dir", "agent.run_name")
    assert s.default_table_columns == ("scalar:Train/mean_reward", "sweep")
    assert s.default_pinned_curves == ("Train/mean_reward", "Train/mean_episode_length")
    [src] = s.sources
    assert (src.adapter, src.skip, src.host, src.runs_path) == ("rslrl", (), "cl", "/remote/runs")
    assert s.sync_ssh_options == () and s.sync_own_ssh_connection is True
    assert s.render is None and s.play is None and s.describe is None and s.profile.name == "isaaclab"


def test_a_config_without_sources_loads_with_the_defaults_of_rsl_rl(tmp_path):
    s = load_settings(minimal_config(tmp_path, sources=False))
    assert s.sources == ()
    assert s.default_diff_ignore_keys == ("env.log_dir", "agent.run_name")
    assert s.default_table_columns == ("scalar:Train/mean_reward", "sweep")
    assert s.default_pinned_curves == ("Train/mean_reward", "Train/mean_episode_length")


def test_data_root_is_required(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[server]\nport = 8001\n')
    with pytest.raises(ConfigError, match=r"^paths\.data_root: required"):
        load_settings(path)


def test_every_config_error_is_a_value_error():
    assert issubclass(ConfigError, ValueError)


def test_missing_file_names_the_path_and_tracker_init(tmp_path):
    path = tmp_path / "nowhere" / "config.toml"
    with pytest.raises(ConfigError, match="not found") as e:
        load_settings(path)
    assert str(path) in str(e.value) and "tracker init" in str(e.value) and "\n" not in str(e.value)


def test_invalid_toml_gives_the_line(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[paths]\ndata_root = "/d"\nport = \n')
    with pytest.raises(ConfigError, match=r"^invalid TOML: .*line 3"):
        load_settings(path)


@pytest.mark.parametrize(("extra", "message"), [
    ("[sync]\nruning_interval_minutes = 10\n",
     r"^sync\.runing_interval_minutes: unknown key; did you mean running_interval_minutes\?$"),
    ("[sever]\nport = 8001\n", r"^sever: unknown key; did you mean server\?$"),
    ("[paths.extra]\nx = 1\n", r"^paths\.extra: unknown key"),
    ("[status]\nwindow = 3\n", r"^status\.window: unknown key"),
    ("[trash]\nkeep = 3\n", r"^trash\.keep: unknown key; did you mean keep_days\?$"),
    ("[defaults]\ntable_column = []\n", r"^defaults\.table_column: unknown key; did you mean table_columns\?$"),
    ("[lab]\nprofil = 'isaaclab'\n", r"^lab\.profil: unknown key; did you mean profile\?$"),
    ("[server]\nprot = 8001\n", r"^server\.prot: unknown key; did you mean port\?$"),
    ('[render]\nlab_dir = "~/lab"\npython = "p"\nepisode = 2\n',
     r"^render\.episode: unknown key; did you mean episodes\?"),
    ('[render]\nlab_dir = "~/lab"\npython = "p"\n[render.camera]\nwidht = 2\n', r"^render\.camera\.widht: unknown key"),
    ('[render]\nlab_dir = "~/lab"\npython = "p"\n[render.experiments.e]\ntask = "T"\noverride = []\n',
     r"^render\.experiments\.e\.override: unknown key; did you mean overrides\?"),
    ('[play]\nscript = "p.py"\nnum_env = 2\n', r"^play\.num_env: unknown key; did you mean num_envs\?"),
    ("[describe]\nmodle = 'opus'\n", r"^describe\.modle: unknown key; did you mean model\?"),
    ("[sync]\nzzz = 1\n", r"^sync\.zzz: unknown key \(known: cron, "),
])
def test_unknown_keys_are_refused_with_a_hint(tmp_path, extra, message):
    with pytest.raises(ConfigError, match=message):
        load_settings(minimal_config(tmp_path, extra=extra))


def test_unknown_source_key_names_the_block(tmp_path):
    path = minimal_config(tmp_path, extra='runs_pth = "/x"\n')
    with pytest.raises(ConfigError, match=r"^sources\[1\]\.runs_pth: unknown key; did you mean runs_path\?$"):
        load_settings(path)


def test_free_form_tables_take_any_name(tmp_path):
    extra = ('[render]\nlab_dir = "~/lab"\npython = "p"\n[render.env]\nANY_NAME = "x"\n'
             '[render.experiments.any_experiment]\ntask = "T"\n')
    r = load_settings(minimal_config(tmp_path, extra=extra)).render
    assert dict(r.env) == {"ANY_NAME": "x"} and r.experiments["any_experiment"].task == "T"


@pytest.mark.parametrize(("extra", "message"), [
    ('[render]\nlab_dir = "~/lab"\npython = "p"\n[render.env]\nN = 1\n', r"^render\.env\.N: expected a string"),
    ('[render]\nlab_dir = "~/lab"\npython = "p"\n[render.experiments.e]\noverrides = []\n',
     r"^render\.experiments\.e\.task: required"),
    ('[render]\nlab_dir = "~/lab"\npython = "p"\n[render.experiments.e]\ntask = "T"\noverrides = "a=1"\n',
     r"^render\.experiments\.e\.overrides: expected a list"),
    ('[render]\nlab_dir = "~/lab"\npython = "p"\nseed = "42"\n', r"^render\.seed: expected a whole number"),
    ("[server]\nport = \"8000\"\n", r"^server\.port: expected a whole number from 1 to 65535, got '8000'"),
    ("[server]\nport = 0\n", r"^server\.port: "),
    ("[server]\nport = true\n", r"^server\.port: "),
    ("[server]\nhost = 127\n", r"^server\.host: "),
    ("[sync]\ncron = 7\n", r"^sync\.cron: expected a cron expression, got 7"),
    ("[sync]\nssh_options = \"-v\"\n", r"^sync\.ssh_options: expected a list"),
    ("[sync]\nown_ssh_connection = \"no\"\n", r"^sync\.own_ssh_connection: expected true or false"),
    ("[status]\nrunning_window_minutes = \"15\"\n", r"^status\.running_window_minutes: expected a positive integer"),
    ("[status]\nslurm_match_window_minutes = 0\n", r"^status\.slurm_match_window_minutes: "),
    ("[status]\njob_match_window_minutes = 0\n", r"^status\.job_match_window_minutes: "),
    ("[defaults]\ntable_columns = \"sweep\"\n", r"^defaults\.table_columns: expected a list"),
    ("[defaults]\npinned_curves = [1]\n", r"^defaults\.pinned_curves: expected a list"),
    ("[lab]\nprofile = 3\n", r"^lab\.profile: "),
    ("sync = 3\n", r"^sync: expected a table"),
    ("[sources]\nname = \"x\"\n", r"^sources: expected \[\[sources\]\] blocks"),
])
def test_wrong_types_are_refused(tmp_path, extra, message):
    top_level = not extra.startswith("[")
    path = minimal_config(tmp_path, sources=False, extra="" if top_level else extra, top=extra if top_level else "")
    with pytest.raises(ConfigError, match=message):
        load_settings(path)


@pytest.mark.parametrize(("line", "message"), [
    ('skip = "logs"', r"^sources\[1\]\.skip: expected a list of non-empty strings, got 'logs'"),
    ("host = 3", r"^sources\[1\]\.host: expected an ssh host alias, got 3"),
    ("adapter = 3", r"^sources\[1\]\.adapter: "),
])
def test_wrong_source_types_are_refused(tmp_path, line, message):
    path = minimal_config(tmp_path)
    text = path.read_text()
    path.write_text((text.replace('host = "cl"\n', "") if line.startswith("host") else text) + line + "\n")
    with pytest.raises(ConfigError, match=message):
        load_settings(path)


@pytest.mark.parametrize("missing", ["name", "kind", "runs_path"])
def test_source_needs_name_kind_and_runs_path(tmp_path, missing):
    path = minimal_config(tmp_path)
    text = "\n".join(line for line in path.read_text().splitlines() if not line.startswith(f"{missing} ="))
    path.write_text(text + "\n")
    with pytest.raises(ConfigError, match=rf"^sources\[1\]\.{missing}: required"):
        load_settings(path)


def test_sources_must_be_blocks(tmp_path):
    path = minimal_config(tmp_path, sources=False, top='sources = ["a"]\n')
    with pytest.raises(ConfigError, match=r"^sources: expected \[\[sources\]\] blocks"):
        load_settings(path)


def test_the_existing_messages_are_config_errors(tmp_path):
    with pytest.raises(ConfigError, match=r"^sync\.cron: invalid cron expression 'soon'"):
        load_settings(write_config(tmp_path, cron="soon", sources=local_source("local", tmp_path)))
    with pytest.raises(ConfigError, match=r"^source 'weird': unknown kind"):
        load_settings(write_config(tmp_path, sources=local_source("weird", tmp_path, kind="ftp")))


@pytest.mark.parametrize("key", ["runs_path", "logs_path", "scripts_path"])
@pytest.mark.parametrize("value", ["~/runs", "runs", "./runs", "~"])
def test_ssh_paths_must_be_absolute(tmp_path, key, value):
    # runs_path is the core's; the launcher checks its own folders (it does not know the host)
    path = minimal_config(tmp_path, top=LAB_SECTION)
    text = path.read_text().replace('runs_path = "/remote/runs"',
                                    'runs_path = "/remote/runs"\nscheduler = "jobs"')
    text = text.replace('runs_path = "/remote/runs"', f'runs_path = "{value}"') if key == "runs_path" \
        else text + f'{key} = "{value}"\n'
    path.write_text(text)
    message = r"^source 'cl': runs_path .*absolute.*ssh cl pwd" if key == "runs_path" \
        else rf"^source 'cl': {key}: expected an absolute path"
    with pytest.raises(ConfigError, match=message):
        load_settings(path)


def test_local_paths_may_start_with_a_tilde(tmp_path):
    path = minimal_config(tmp_path, sources=False, extra=local_source("loc", Path("~/logs")))
    assert load_settings(path).source("loc").runs_path == str(Path.home() / "logs")


def test_state_dir_inside_data_root_is_fine_without_require_mount(tmp_path):
    s = load_settings(write_paths_config(tmp_path, "/mnt/disk/exp", "/mnt/disk/exp/state", None))
    assert s.state_dir == Path("/mnt/disk/exp/state")


def test_ssh_settings(tmp_path):
    path = minimal_config(tmp_path, extra="")
    path.write_text('[sync]\nssh_options = ["-o", "ConnectTimeout=60"]\nown_ssh_connection = false\n'
                    + path.read_text())
    s = load_settings(path)
    assert s.sync_ssh_options == ("-o", "ConnectTimeout=60") and s.sync_own_ssh_connection is False


def test_config_path_lookup_order(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TRACKER_CONFIG", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert config_path() == tmp_path / "xdg/experiment-tracker/config.toml"
    monkeypatch.delenv("XDG_CONFIG_HOME")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    assert config_path() == tmp_path / "home/.config/experiment-tracker/config.toml"
    (tmp_path / "config.toml").write_text("")
    assert config_path() == tmp_path / "config.toml"
    monkeypatch.setenv("TRACKER_CONFIG", str(tmp_path / "env.toml"))
    assert config_path() == tmp_path / "env.toml"
    assert config_path(Path("~/given.toml")) == tmp_path / "home/given.toml"


def test_the_example_config_takes_the_new_ssh_settings():
    s = load_settings(EXAMPLE_CONFIG)
    assert s.sync_ssh_options == () and s.sync_own_ssh_connection is True


def test_the_access_token_is_off_and_no_dev_origin_is_allowed_by_default(tmp_path):
    s = load_settings(minimal_config(tmp_path))
    assert s.require_token is False and s.dev_origins == ()


def test_dev_origins_are_kept_as_the_browser_writes_them(tmp_path):
    top = ('[server]\ntoken = true\ndev_origins = ["http://localhost:5173", "HTTP://LocalHost:5174/",'
           ' "https://dev.example:443", "http://127.0.0.1:80"]\n')
    s = load_settings(minimal_config(tmp_path, top=top))
    assert s.require_token is True
    assert s.dev_origins == ("http://localhost:5173", "http://localhost:5174", "https://dev.example",
                             "http://127.0.0.1")


@pytest.mark.parametrize(("server", "message"), [
    ('token = "yes"', r"^server\.token: expected true or false, got 'yes'$"),
    ('dev_origins = "http://localhost:5173"', r"^server\.dev_origins: expected a list of non-empty strings"),
    ('dev_origins = ["localhost:5173"]', r"^server\.dev_origins: 'localhost:5173' is not an origin; write it as"
                                         r' "http://localhost:5173" \(scheme, host and port only\)$'),
    ('dev_origins = ["http://localhost:5173/app"]', r"^server\.dev_origins: 'http://localhost:5173/app' is not an"),
    ('dev_origins = ["http://localhost:x"]', r"^server\.dev_origins: 'http://localhost:x' is not an"),
    ('dev_origins = ["null"]', r"^server\.dev_origins: 'null' is not an"),
    ('tokn = true', r"^server\.tokn: unknown key; did you mean token\?$"),
])
def test_wrong_server_access_settings_are_refused(tmp_path, server, message):
    with pytest.raises(ConfigError, match=message):
        load_settings(minimal_config(tmp_path, top=f"[server]\n{server}\n"))


def test_the_example_config_turns_the_access_token_on():
    s = load_settings(EXAMPLE_CONFIG)
    assert s.require_token is True and s.dev_origins == ()


@pytest.mark.parametrize("backups, keep", [("", 30), ("[backups]\nkeep = 7", 7), ("[backups]\nkeep = 0", 0)])
def test_backups_keep(tmp_path, backups, keep):
    path = write_config(tmp_path, sources=local_source("a", tmp_path) + backups)
    assert load_settings(path).backups_keep == keep


@pytest.mark.parametrize("value", ["-1", "1.5", '"30"', "true"])
def test_rejects_bad_backups_keep(tmp_path, value):
    path = write_config(tmp_path, sources=local_source("a", tmp_path) + f"[backups]\nkeep = {value}")
    with pytest.raises(ValueError, match=r"^backups\.keep: "):
        load_settings(path)


@pytest.mark.parametrize(("change", "setting"), [
    (lambda text, tmp_path: text.replace(f'data_root = "{tmp_path / "data"}"', 'data_root = "~nosuchuser/data"'),
     r"paths\.data_root"),
    (lambda text, tmp_path: text.replace('runs_path = "/runs"', 'runs_path = "~nosuchuser/runs"'),
     r"source 's': runs_path"),
    (lambda text, tmp_path: text + '[render]\nlab_dir = "/lab"\npython = "/lab/python"\n[render.env]\n'
                                   'DATA = "~nosuchuser/data"\n', r"render\.env\.DATA"),
])
def test_a_tilde_of_an_unknown_user_names_the_setting(tmp_path, change, setting):
    path = write_config(tmp_path, sources=source_block())
    path.write_text(change(path.read_text(), tmp_path))
    with pytest.raises(ConfigError, match=f"^{setting}: '~nosuchuser/[a-z]+': no home folder for its ~"):
        load_settings(path)


def test_chat_absent_is_off(settings):
    assert settings.chat is None


def test_chat_section_parsed(tmp_path, settings_text):
    path = tmp_path / "c.toml"
    path.write_text(settings_text + f'\n[chat]\ncwd = "{tmp_path}"\nadd_dirs = ["lab"]\n'
                    'path = ["~/bin"]\nallow = ["Read"]\n')
    cfg = load_settings(path).chat
    assert cfg.cwd == tmp_path
    assert cfg.add_dirs == ("lab",)
    assert cfg.path == (Path.home() / "bin",)
    assert cfg.allow == ("Read",)
    assert cfg.model == "opus"
    assert cfg.approval_timeout_minutes == 60
    assert cfg.log_lines == 500
    assert cfg.claude == Path.home() / ".local/bin/claude"


@pytest.mark.parametrize("body", [
    "",
    'cwd = "{tmp}/missing"',
    'cwd = "{tmp}"\nmodel = ""',
    'cwd = "{tmp}"\napproval_timeout_minutes = 0',
    'cwd = "{tmp}"\nallow = "Read"',
    'cwd = "{tmp}"\nunknown = 1',
])
def test_chat_bad_values_rejected(tmp_path, settings_text, body):
    path = tmp_path / "c.toml"
    path.write_text(settings_text + "\n[chat]\n" + body.replace("{tmp}", str(tmp_path)) + "\n")
    with pytest.raises(ValueError, match=r"^chat\."):
        load_settings(path)
