"""Load and validate `config.toml` into immutable settings.

Only `[paths] data_root` has no default; a config without `[[sources]]` loads too. Every problem
with the file is a `ConfigError` whose one-line message starts with the setting, e.g.
`sync.cron: ...` or `sources[1].kind: ...` (`sources[N]`: the N-th `[[sources]]` block). Keys the
tracker does not know are refused (see `KNOWN_KEYS`), with the closest known key as a hint. The
other keys of a `[[sources]]` block belong to the source's job launcher, which checks them (see
`tracker.launchers`).
"""

from __future__ import annotations

import difflib
import os
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from urllib.parse import urlsplit

from croniter import croniter

from tracker.adapters import RunFormatAdapter, get_adapter, known_adapters
from tracker.launchers import Launcher, get_launcher, known_launchers
from tracker.profiles import Profile, get_profile, load_profile_file, profile_names
from tracker.profiles.hooks import hook_files

SOURCE_KINDS = ("ssh", "local")
MIN_RUNNING_INTERVAL_MIN = 2  # the shortest `[sync] running_interval_minutes` other than 0 (off)
LOOPBACK_HOSTS = ("127.0.0.1", "localhost")  # the server has no login, so it must not be reachable from outside
DEFAULT_STATE_DIR = "~/.local/share/experiment-tracker"
DEFAULT_CRON = "0 7 * * *"
DEFAULT_ADAPTER = "rslrl"  # a source's run format when it names none; its `[defaults]` when there is no source

# The keys of each table the tracker reads ("": the top level; "sources": each [[sources]] block;
# "render.experiments": each [render.experiments.<name>]). Any other key is refused, so a new
# setting must be added here; a [[sources]] block also takes the keys of the job launchers
# (`Launcher.option_keys`). [render.env] is free: its keys are environment variable names.
KNOWN_KEYS: dict[str, tuple[str, ...]] = {
    "": ("lab", "paths", "server", "sync", "trash", "backups", "status", "defaults", "sources", "render", "play",
         "describe", "chat"),
    "lab": ("profile", "path", "key_changes"),
    "paths": ("data_root", "state_dir", "require_mount"),
    "server": ("host", "port", "token", "dev_origins"),
    "sync": ("cron", "running_interval_minutes", "checkpoint_every", "ssh_options", "own_ssh_connection"),
    "trash": ("keep_days",),
    "backups": ("keep",),
    # `slurm_match_window_minutes`: the old name of `job_match_window_minutes`
    "status": ("running_window_minutes", "job_match_window_minutes", "slurm_match_window_minutes"),
    "defaults": ("diff_ignore_keys", "table_columns", "pinned_curves"),
    "sources": ("name", "kind", "adapter", "host", "runs_path", "skip", "scheduler"),
    "render": ("lab_dir", "python", "episodes", "after_sync", "skip_running", "drop_overrides", "seed",
               "same_start", "timeout_minutes", "parallel_runs", "max_attempts", "env", "camera", "experiments",
               "fix"),
    "render.camera": ("eye", "lookat", "width", "height"),
    "render.fix": ("claude", "model", "tracker_repo", "python_path", "timeout_minutes", "max_budget_usd"),
    "render.experiments": ("task", "overrides"),
    "play": ("script", "num_envs", "args"),
    "describe": ("claude", "model", "timeout_minutes"),
    "chat": ("claude", "cwd", "model", "add_dirs", "path", "allow", "approval_timeout_minutes", "log_lines"),
}


class ConfigError(ValueError):
    """The config file cannot be used. The message is one line: the setting at fault (or what is
    wrong with the file), then what is wrong and what to do."""


@dataclass(frozen=True)
class SourceCfg:
    name: str
    kind: str  # "ssh" | "local"
    adapter: str  # "rslrl"
    host: str | None  # ssh alias; None for local
    runs_path: str  # remote path (ssh) or local path (local)
    skip: tuple[str, ...]  # folder names under runs_path, or under a group folder in it, that are not experiments
    scheduler: str | None = None  # the job launcher's name (see `tracker.launchers`); None: no job files
    # The block's keys that belong to the launcher (`Launcher.option_keys`), as its `check_options`
    # left them; read-only. Empty without a scheduler.
    launcher_options: Mapping[str, object] = field(default_factory=dict, hash=False)
    # The adapter named by `adapter` and the launcher named by `scheduler`, as `load_settings` resolved
    # them for the active profile. A source built otherwise gets the built-in ones of those names.
    run_format: RunFormatAdapter = field(default=None, compare=False, repr=False)
    launcher: Launcher | None = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "launcher_options", MappingProxyType(dict(self.launcher_options)))
        if self.run_format is None:
            object.__setattr__(self, "run_format", get_adapter(self.adapter))
        if self.launcher is None and self.scheduler is not None:
            object.__setattr__(self, "launcher", get_launcher(self.scheduler))
        # `dataclasses.replace` copies the objects: a changed name must come with its object.
        if self.run_format.name != self.adapter:
            raise ValueError(f"source {self.name!r}: run format {self.run_format.name!r} is not the adapter"
                             f" {self.adapter!r}")
        launcher = self.launcher.name if self.launcher is not None else None
        if launcher != self.scheduler:
            raise ValueError(f"source {self.name!r}: launcher {launcher!r} is not the scheduler {self.scheduler!r}")


@dataclass(frozen=True)
class RenderCameraCfg:
    """Camera pose relative to each env's origin [m], and the image size [px]."""

    eye: tuple[float, float, float] = (3.0, 0.0, 1.5)
    lookat: tuple[float, float, float] = (0.0, 0.0, 0.8)
    width: int = 1280
    height: int = 720


@dataclass(frozen=True)
class RenderExperimentCfg:
    """Task and overrides for the runs of one experiment whose training command is not known otherwise."""

    task: str
    overrides: tuple[str, ...] = ()


# The git checkout the tracker runs from (`src/tracker/` in it); the default `[render.fix] tracker_repo`.
TRACKER_CHECKOUT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class RenderFixCfg:
    """Claude's fixes of failed renders (see `tracker.render_fix`): Claude investigates a render
    that failed `max_attempts` times and commits a fix to a branch of the tracker's and the lab's
    checkout, never to the checkouts themselves."""

    claude: Path  # the Claude Code CLI, `~` expanded; it uses its own login
    tracker_repo: Path  # the git checkout of the tracker (with the lab folder, when that is in it)
    model: str = "claude-opus-5-5"  # any `--model` value of the CLI
    # Folders of the lab checkout, relative to it, put in front of PYTHONPATH when a fix is tried, so that
    # the lab's Python imports the fixed code of the lab's worktree instead of its installed checkout.
    python_path: tuple[str, ...] = ()
    timeout_minutes: int = 60  # per investigation
    max_budget_usd: float = 10.0  # per investigation (`claude --max-budget-usd`)


@dataclass(frozen=True)
class RenderCfg:
    lab_dir: Path  # the lab checkout the play script runs in
    python: Path  # absolute; the lab's Python interpreter
    episodes: int = 3
    after_sync: bool = True
    skip_running: bool = True
    drop_overrides: tuple[str, ...] = ()  # training-only override prefixes
    seed: int = 42
    same_start: bool = True  # every env (mode) starts its k-th episode from the same state
    timeout_minutes: int = 15  # per job: one checkpoint of a run
    parallel_runs: int = 1  # jobs (checkpoints) rendered at the same time
    max_attempts: int = 2  # failed renders of the same checkpoint, settings and lab commit before it is skipped
    env: Mapping[str, str] = field(default_factory=dict)  # extra environment variables for the play script
    camera: RenderCameraCfg = RenderCameraCfg()
    experiments: Mapping[str, RenderExperimentCfg] = field(default_factory=dict)
    fix: RenderFixCfg | None = None  # None: no [render.fix] section, failed renders are not investigated


@dataclass(frozen=True)
class PlayCfg:
    """"Run policy": the lab's own play script, run on the desktop (see `tracker.play`). Where the
    lab is, its Python and environment, and how a run's training command is found come from `[render]`."""

    script: Path  # relative to `[render] lab_dir`, or absolute
    num_envs: int = 8  # a run whose task hook names more variants (e.g. behavior modes) plays with that many
    args: tuple[str, ...] = ()  # extra arguments for the play script (e.g. what opens the lab's viewer window)


@dataclass(frozen=True)
class DescribeCfg:
    """Run descriptions written by Claude after each sync (see `tracker.describe`)."""

    claude: Path  # the Claude Code CLI, `~` expanded; it uses its own login
    model: str = "opus"  # any `--model` value of the CLI
    timeout_minutes: int = 5  # per experiment


@dataclass(frozen=True)
class ChatCfg:
    """The Claude chat panel (docs/chat.md)."""

    claude: Path  # the Claude Code CLI, `~` expanded; it uses its own login
    cwd: Path  # where Claude works: the lab checkout; `~` expanded, a directory
    model: str = "opus"  # any `--model` value of the CLI
    add_dirs: tuple[str, ...] = ()  # extra directories for Claude, relative to cwd
    path: tuple[Path, ...] = ()  # `~` expanded; put in front of PATH for Claude's commands
    allow: tuple[str, ...] = ()  # permission rules that run without asking
    approval_timeout_minutes: int = 60  # an approval nobody answers is denied after this
    log_lines: int = 500  # lines of a chat's log the page shows


@dataclass(frozen=True)
class Settings:
    data_root: Path
    state_dir: Path
    require_mount: Path | None  # the mount point data_root lives on; None = no check
    host: str
    port: int
    sync_cron: str
    running_window_min: int
    job_match_window_min: int  # a run's job started at most this many minutes before the run's folder
    default_diff_ignore_keys: tuple[str, ...]
    default_table_columns: tuple[str, ...]
    default_pinned_curves: tuple[str, ...]
    sources: tuple[SourceCfg, ...]
    render: RenderCfg | None = None  # None: config.toml has no [render] section, rendering is off
    trash_keep_days: int = 30  # days a deleted run's files stay on disk (see tracker.trash)
    backups_keep: int = 30  # regular annotation backups kept (see `AnnotationStore.backup_if_changed`); 0: all
    play: PlayCfg | None = None  # None: config.toml has no [play] section, "Run policy" is off
    describe: DescribeCfg | None = None  # None: config.toml has no [describe] section, descriptions are off
    chat: ChatCfg | None = None  # None: config.toml has no [chat] section, the chat panel is off
    sync_running_interval_min: int = 0  # while a run trains, sync this often; 0: off (see `tracker.scheduler`)
    sync_checkpoint_every: int = 0  # also keep checkpoints at multiples of this iteration; 0: the latest only
    # The active lab profile: the built-in one named by `[lab] profile`, with the lab folder `[lab] path`
    # laid over it, or the lab folder's own (see `_lab_profile`).
    profile: Profile = field(default_factory=lambda: get_profile("isaaclab"))
    lab_key_changes: Path | None = None  # `[lab] key_changes`: the lab's record of renamed and added config keys
    sync_ssh_options: tuple[str, ...] = ()  # extra ssh arguments, before the tracker's own (see `remote.ssh_base`)
    sync_own_ssh_connection: bool = True  # False: no connection sharing options; ~/.ssh/config decides
    require_token: bool = False  # `[server] token`: every /api request needs the access token (see tracker.api.auth)
    dev_origins: tuple[str, ...] = ()  # `[server] dev_origins`: other pages that may change things, e.g. `npm run dev`

    @property
    def play_logs_dir(self) -> Path:
        return self.state_dir / "play_logs"

    @property
    def play_runs_dir(self) -> Path:
        """Folders of links to the run folders that are played (see `tracker.play`)."""
        return self.state_dir / "play_runs"

    @property
    def render_logs_dir(self) -> Path:
        return self.state_dir / "render_logs"

    @property
    def render_tmp_dir(self) -> Path:
        return self.state_dir / "render_tmp"

    @property
    def mirror_runs(self) -> Path:
        return self.data_root / "runs"

    @property
    def visualizations_root(self) -> Path:
        """The folder of the runs' visualizations. It is named `videos`, as it was when only videos
        were rendered, so that what is on the data disk stays where it is."""
        return self.data_root / "videos"

    @property
    def annotations_db(self) -> Path:
        return self.state_dir / "annotations.db"

    @property
    def backups_dir(self) -> Path:
        return self.state_dir / "backups"

    @property
    def index_dir(self) -> Path:
        return self.state_dir / "index"

    def data_root_available(self) -> bool:
        """False when `require_mount` is set but nothing is mounted there."""
        return self.require_mount is None or os.path.ismount(self.require_mount)

    def source(self, name: str) -> SourceCfg:
        for src in self.sources:
            if src.name == name:
                return src
        raise KeyError(f"unknown source {name!r}")

    def runs_root(self, src: SourceCfg) -> Path:
        """Where the source's runs are read from: the mirror for ssh, in place for local."""
        if src.kind == "ssh":
            return self.mirror_runs / src.name
        return Path(src.runs_path)

    def run_dir(self, src: SourceCfg, experiment: str, dir_name: str) -> Path:
        """The folder of the source's run `<experiment>/<dir_name>` on this machine (see `runs_root`)."""
        return self.runs_root(src) / experiment / dir_name


def _local_path(value: str, setting: str) -> Path:
    """`value` with a leading `~` or `~user` expanded. `setting` names it in the error when that
    user, or the home folder, is unknown."""
    try:
        return Path(value).expanduser()
    except RuntimeError:  # "Could not determine home directory."
        raise ConfigError(f"{setting}: {value!r}: no home folder for its ~; check the user name, or give the"
                          " path without ~") from None


def _check_keys(raw: Mapping, table: str, where: str | None = None, also: tuple[str, ...] = ()) -> None:
    """Refuse a key of `raw` that neither `KNOWN_KEYS[table]` nor `also` has, naming the closest known
    key. `where` names `raw` in the message (default: `table`)."""
    known = KNOWN_KEYS[table] + also
    where = table if where is None else where
    for key in raw:
        if key not in known:
            close = difflib.get_close_matches(key, known, n=1)
            hint = f"; did you mean {close[0]}?" if close else f" (known: {', '.join(known)})"
            raise ConfigError(f"{where + '.' if where else ''}{key}: unknown key{hint}")


def _table(raw: Mapping, key: str, where: str) -> dict:
    """`raw[key]`, which must be a table; empty when absent. `where` names it in the message."""
    value = raw.get(key, {})
    if not isinstance(value, dict):
        raise ConfigError(f"{where}: expected a table ([{where}]), got {value!r}")
    return value


def _section(raw: Mapping, table: str) -> dict:
    """The table `table` (dotted, e.g. "render.camera") of its parent table `raw`, with its keys
    checked; empty when absent."""
    section = _table(raw, table.rpartition(".")[2], table)
    _check_keys(section, table)
    return section


def _string(raw: Mapping, key: str, section: str, default: str | None = None,
            what: str = "a non-empty string") -> str | None:
    """`raw[key]`, a non-empty string; `default` when absent."""
    value = raw.get(key, default)
    if value is not None and (not isinstance(value, str) or not value):
        raise ConfigError(f"{section}.{key}: expected {what}, got {value!r}")
    return value


def _required_string(raw: Mapping, key: str, section: str, what: str) -> str:
    """`raw[key]`, a non-empty string that must be given; `what` says what it is."""
    if key not in raw:
        raise ConfigError(f"{section}.{key}: required, {what}")
    return _string(raw, key, section, what=what)


def _parse_source(raw: object, where: str, adapters: Mapping[str, RunFormatAdapter],
                  launchers: Mapping[str, Launcher]) -> SourceCfg:
    """One `[[sources]]` block; `where` (`sources[N]`) names it until its name is known. `adapters` and
    `launchers` are the ones it may name."""
    if not isinstance(raw, dict):
        raise ConfigError(f"sources: expected [[sources]] blocks, got {raw!r}")
    owners = _option_owners(launchers)
    _check_keys(raw, "sources", where, also=tuple(owners))
    if "name" not in raw:
        raise ConfigError(f"{where}.name: required, one folder name (it starts every run ID of the source)")
    name = raw["name"]
    if not isinstance(name, str):
        raise ConfigError(f"{where}.name: expected a string, got {name!r}")
    # The name is a folder name in the mirror and the first part of every run ID.
    if name in ("", ".", "..") or "/" in name:
        raise ConfigError(f"source name {name!r} is not allowed: it must be one folder name"
                          " (not empty, '.' or '..', no '/')")
    kind = _required_string(raw, "kind", where, f"one of {SOURCE_KINDS}")
    if kind not in SOURCE_KINDS:
        raise ConfigError(f"source {name!r}: unknown kind {kind!r} (expected one of {SOURCE_KINDS})")
    host = _string(raw, "host", where, what="an ssh host alias")
    if kind == "ssh" and not host:
        raise ConfigError(f"source {name!r}: an ssh source needs a host")
    adapter = _string(raw, "adapter", where, DEFAULT_ADAPTER, what="a run format name")
    if adapter not in adapters:
        raise ConfigError(f"source {name!r}: unknown adapter {adapter!r} (known: {', '.join(adapters)})")
    runs_path = _required_string(raw, "runs_path", where, "the folder of <experiment>/<run>/ folders")
    if kind == "ssh":  # remote commands get remote paths quoted, so the remote shell would not expand `~`
        if not runs_path.startswith("/"):
            raise ConfigError(f"source {name!r}: runs_path {runs_path!r} is not an absolute path; give the absolute"
                              f" path on {host} (`ssh {host} pwd` shows the home folder)")
    else:
        runs_path = str(_local_path(runs_path, f"source {name!r}: runs_path"))
    scheduler = _string(raw, "scheduler", where, what="a job launcher name")
    if scheduler is not None and scheduler not in launchers:
        raise ConfigError(f"source {name!r}: unknown scheduler {scheduler!r} (known: {', '.join(launchers)})")
    if scheduler is not None and kind != "ssh":
        raise ConfigError(f"source {name!r}: only an ssh source can have a scheduler; got {scheduler!r}")
    launcher = launchers[scheduler] if scheduler is not None else None
    return SourceCfg(
        name=name,
        kind=kind,
        adapter=adapter,
        host=host,
        runs_path=runs_path,
        skip=_string_list(raw, "skip", (), section=where),
        scheduler=scheduler,
        launcher_options=_launcher_options(raw, name, kind, launcher, owners),
        run_format=adapters[adapter],
        launcher=launcher,
    )


def _option_owners(launchers: Mapping[str, Launcher]) -> dict[str, tuple[str, ...]]:
    """Each `[[sources]]` key of a launcher (`Launcher.option_keys`), with the launchers that read it."""
    owners: dict[str, tuple[str, ...]] = {}
    for launcher in launchers.values():
        for key in getattr(launcher, "option_keys", ()):
            owners[key] = (*owners.get(key, ()), launcher.name)
    return owners


def _launcher_options(raw: Mapping, name: str, kind: str, launcher: Launcher | None,
                      owners: Mapping[str, tuple[str, ...]]) -> Mapping[str, object]:
    """The keys of the source `name` that belong to a launcher (`owners`), checked by its own `launcher`."""
    options = {key: value for key, value in raw.items() if key not in KNOWN_KEYS["sources"]}
    for key in options:
        if launcher is None and kind != "ssh":
            raise ConfigError(f"source {name!r}: only an ssh source can have a {key}")
        if launcher is None:
            raise ConfigError(f"source {name!r}: {key} needs a scheduler, whose job launcher reads it"
                              f" (known: {', '.join(owners[key])})")
        if launcher.name not in owners[key]:
            raise ConfigError(f"source {name!r}: {key} is not a setting of scheduler {launcher.name!r}; it is one"
                              f" of {', '.join(owners[key])}")
    check = getattr(launcher, "check_options", None)
    if check is None:  # a launcher without keys of its own (see `Launcher`)
        return options
    try:
        checked = check(name, kind, options)
    except ValueError as e:
        raise ConfigError(str(e)) from None
    return options if checked is None else checked


def _defaults_list(defaults: dict, key: str, sources: tuple[SourceCfg, ...]) -> tuple[str, ...]:
    """`[defaults] <key>`. When the file does not set it: the `default_<key>` values of the sources' run
    formats, in source order without duplicates; those of the default run format when there is no source."""
    adapters = [src.run_format for src in sources] or [get_adapter(DEFAULT_ADAPTER)]
    values = dict.fromkeys(value for adapter in adapters for value in getattr(adapter, f"default_{key}"))
    return _string_list(defaults, key, tuple(values), "defaults")


def _check_paths(data_root: Path, state_dir: Path, require_mount: Path | None) -> None:
    """With `require_mount` set (the data disk, e.g. NTFS over FUSE), data_root must be on it and the
    SQLite files in state_dir must not be. Without it, any two folders are fine."""
    if require_mount is None:
        return
    if not data_root.is_relative_to(require_mount):
        raise ConfigError(f"paths.data_root: {data_root} is not under paths.require_mount ({require_mount})")
    for disk, key in [(data_root, "data_root"), (require_mount, "require_mount")]:
        if state_dir.is_relative_to(disk):
            raise ConfigError(f"paths.state_dir: {state_dir} is under paths.{key} ({disk});"
                              " the SQLite files must not be on the data disk")


def _positive_int(raw: dict, key: str, default: int, section: str = "render") -> int:
    value = raw.get(key, default)
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ConfigError(f"{section}.{key}: expected a positive integer, got {value!r}")
    return value


def _vec3(raw: dict, key: str, default: tuple[float, float, float]) -> tuple[float, float, float]:
    value = raw.get(key, default)
    if (not isinstance(value, (list, tuple)) or len(value) != 3
            or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in value)):
        raise ConfigError(f"render.camera.{key}: expected three numbers, got {value!r}")
    return (float(value[0]), float(value[1]), float(value[2]))


def _flag(raw: dict, key: str, default: bool, section: str = "render") -> bool:
    value = raw.get(key, default)
    if not isinstance(value, bool):
        raise ConfigError(f"{section}.{key}: expected true or false, got {value!r}")
    return value


def _string_list(raw: dict, key: str, default: tuple[str, ...], section: str = "render") -> tuple[str, ...]:
    value = raw.get(key, default)
    if not isinstance(value, (list, tuple)) or any(not isinstance(v, str) or not v for v in value):
        raise ConfigError(f"{section}.{key}: expected a list of non-empty strings, got {value!r}")
    return tuple(value)


def _render_env(raw: dict) -> dict[str, str]:
    """`[render.env]`: any variable names; the values are strings, `~` at the start expanded."""
    env = {}
    for name, value in _table(raw, "env", "render.env").items():
        if not isinstance(value, str):
            raise ConfigError(f"render.env.{name}: expected a string (put numbers in quotes), got {value!r}")
        env[name] = str(_local_path(value, f"render.env.{name}")) if value.startswith("~") else value
    return env


def _render_experiments(raw: dict) -> dict[str, RenderExperimentCfg]:
    """`[render.experiments.<name>]`: any experiment names; the keys of each are checked."""
    experiments = {}
    for name, exp in _table(raw, "experiments", "render.experiments").items():
        where = f"render.experiments.{name}"
        if not isinstance(exp, dict):
            raise ConfigError(f"{where}: expected a table ([{where}]), got {exp!r}")
        _check_keys(exp, "render.experiments", where)
        experiments[name] = RenderExperimentCfg(task=_required_string(exp, "task", where, "the task name"),
                                                overrides=_string_list(exp, "overrides", (), section=where))
    return experiments


def _parse_render(raw: dict, profile: Profile) -> RenderCfg:
    if "modes" in raw:
        raise ConfigError("render.modes: behavior modes moved to task hooks: "
                          + ", ".join(f"{folder}/" for folder in profile.task_dirs))
    _check_keys(raw, "render")
    for key in ("lab_dir", "python"):
        if not isinstance(raw.get(key), str) or not raw[key]:
            raise ConfigError(f"render.{key}: required, a path")
    lab_dir = _local_path(raw["lab_dir"], "render.lab_dir")
    python = _local_path(raw["python"], "render.python")
    cam, cam_defaults = _section(raw, "render.camera"), RenderCameraCfg()
    for key in ("width", "height"):
        value = cam.get(key, 1)
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            raise ConfigError(f"render.camera.{key}: expected a positive integer, got {value!r}")
    seed = raw.get("seed", 42)
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ConfigError(f"render.seed: expected a whole number, got {seed!r}")
    return RenderCfg(
        lab_dir=lab_dir,
        python=python if python.is_absolute() else lab_dir / python,
        episodes=_positive_int(raw, "episodes", 3),
        after_sync=_flag(raw, "after_sync", True),
        skip_running=_flag(raw, "skip_running", True),
        drop_overrides=_string_list(raw, "drop_overrides", ()),
        seed=seed,
        same_start=_flag(raw, "same_start", True),
        timeout_minutes=_positive_int(raw, "timeout_minutes", 15),
        parallel_runs=_positive_int(raw, "parallel_runs", 1),
        max_attempts=_positive_int(raw, "max_attempts", 2),
        env=_render_env(raw),
        camera=RenderCameraCfg(
            eye=_vec3(cam, "eye", cam_defaults.eye), lookat=_vec3(cam, "lookat", cam_defaults.lookat),
            width=cam.get("width", cam_defaults.width), height=cam.get("height", cam_defaults.height)),
        experiments=_render_experiments(raw),
        fix=_parse_render_fix(_table(raw, "fix", "render.fix")) if "fix" in raw else None,
    )


def _parse_render_fix(raw: dict) -> RenderFixCfg:
    _check_keys(raw, "render.fix")
    claude = raw.get("claude", "~/.local/bin/claude")
    if not isinstance(claude, str) or not claude:
        raise ConfigError(f"render.fix.claude: expected a path, got {claude!r}")
    model = raw.get("model", RenderFixCfg.model)
    if not isinstance(model, str) or not model.strip():
        raise ConfigError(f"render.fix.model: expected a non-empty string, got {model!r}")
    repo = raw.get("tracker_repo")
    if repo is not None and (not isinstance(repo, str) or not repo):
        raise ConfigError(f"render.fix.tracker_repo: expected a path, got {repo!r}")
    tracker_repo = _local_path(repo, "render.fix.tracker_repo") if repo is not None else TRACKER_CHECKOUT
    if not (tracker_repo / ".git").exists():
        raise ConfigError(f"render.fix.tracker_repo: not a git checkout: {tracker_repo}")
    python_path = _string_list(raw, "python_path", (), section="render.fix")
    for folder in python_path:
        if Path(folder).is_absolute() or ".." in Path(folder).parts:
            raise ConfigError(f"render.fix.python_path: {folder!r} is not a folder inside render.lab_dir")
    budget = raw.get("max_budget_usd", RenderFixCfg.max_budget_usd)
    if isinstance(budget, bool) or not isinstance(budget, (int, float)) or budget <= 0:
        raise ConfigError(f"render.fix.max_budget_usd: expected a positive number, got {budget!r}")
    return RenderFixCfg(
        claude=_local_path(claude, "render.fix.claude"),
        tracker_repo=tracker_repo,
        model=model.strip(),
        python_path=python_path,
        timeout_minutes=_positive_int(raw, "timeout_minutes", RenderFixCfg.timeout_minutes, section="render.fix"),
        max_budget_usd=float(budget),
    )


def _parse_play(raw: dict) -> PlayCfg:
    _check_keys(raw, "play")
    if not isinstance(raw.get("script"), str) or not raw["script"]:
        raise ConfigError("play.script: required, a path (relative to render.lab_dir)")
    return PlayCfg(
        script=_local_path(raw["script"], "play.script"),
        num_envs=_positive_int(raw, "num_envs", 8, section="play"),
        args=_string_list(raw, "args", PlayCfg.args, section="play"),
    )


def _parse_describe(raw: dict) -> DescribeCfg:
    _check_keys(raw, "describe")
    claude = raw.get("claude", "~/.local/bin/claude")
    if not isinstance(claude, str) or not claude:
        raise ConfigError(f"describe.claude: expected a path, got {claude!r}")
    model = raw.get("model", DescribeCfg.model)
    if not isinstance(model, str) or not model.strip():
        raise ConfigError(f"describe.model: expected a non-empty string, got {model!r}")
    return DescribeCfg(
        claude=_local_path(claude, "describe.claude"),
        model=model.strip(),
        timeout_minutes=_positive_int(raw, "timeout_minutes", DescribeCfg.timeout_minutes, section="describe"),
    )


def _parse_chat(raw: dict) -> ChatCfg:
    _check_keys(raw, "chat")
    claude = raw.get("claude", "~/.local/bin/claude")
    if not isinstance(claude, str) or not claude:
        raise ConfigError(f"chat.claude: expected a path, got {claude!r}")
    if not isinstance(raw.get("cwd"), str) or not raw["cwd"]:
        raise ConfigError("chat.cwd: required, a directory")
    cwd = _local_path(raw["cwd"], "chat.cwd")
    if not cwd.is_dir():
        raise ConfigError(f"chat.cwd: not a directory: {cwd}")
    model = raw.get("model", ChatCfg.model)
    if not isinstance(model, str) or not model.strip():
        raise ConfigError(f"chat.model: expected a non-empty string, got {model!r}")
    return ChatCfg(
        claude=_local_path(claude, "chat.claude"),
        cwd=cwd,
        model=model.strip(),
        add_dirs=_string_list(raw, "add_dirs", (), section="chat"),
        path=tuple(_local_path(p, "chat.path") for p in _string_list(raw, "path", (), section="chat")),
        allow=_string_list(raw, "allow", (), section="chat"),
        approval_timeout_minutes=_positive_int(raw, "approval_timeout_minutes", ChatCfg.approval_timeout_minutes,
                                               section="chat"),
        log_lines=_positive_int(raw, "log_lines", ChatCfg.log_lines, section="chat"),
    )


def _keep_days(raw: dict) -> int:
    days = raw.get("keep_days", 30)
    if isinstance(days, bool) or not isinstance(days, int) or days < 0:
        raise ConfigError(f"trash.keep_days: expected a whole number of days (0 or more), got {days!r}")
    return days


def _backups_keep(raw: dict) -> int:
    keep = raw.get("keep", 30)
    if isinstance(keep, bool) or not isinstance(keep, int) or keep < 0:
        raise ConfigError(f"backups.keep: expected 0 (keep all) or a whole number of backups; got {keep!r}")
    return keep


def _running_interval(raw: dict) -> int:
    minutes = raw.get("running_interval_minutes", 0)
    if (isinstance(minutes, bool) or not isinstance(minutes, int)
            or (minutes != 0 and minutes < MIN_RUNNING_INTERVAL_MIN)):
        raise ConfigError(f"sync.running_interval_minutes: expected 0 (off) or a whole number of minutes,"
                          f" at least {MIN_RUNNING_INTERVAL_MIN}; got {minutes!r}")
    return minutes


def _checkpoint_every(raw: dict) -> int:
    every = raw.get("checkpoint_every", 0)
    if isinstance(every, bool) or not isinstance(every, int) or every < 0:
        raise ConfigError(f"sync.checkpoint_every: expected 0 (the latest only) or a whole number of iterations;"
                          f" got {every!r}")
    return every


def _port(raw: dict) -> int:
    port = raw.get("port", 8000)
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ConfigError(f"server.port: expected a whole number from 1 to 65535, got {port!r}")
    return port


def web_origin(text: str) -> str | None:
    """`text` as a browser writes it in the `Origin` header: `<scheme>://<host>[:<port>]` in lower case,
    the scheme's default port left out. None when `text` is not the origin of an http or https page."""
    try:
        url = urlsplit(text)
        port = url.port
    except ValueError:  # a port that is not a number, an unclosed `[`
        return None
    if (url.scheme not in ("http", "https") or not url.hostname or url.path not in ("", "/") or url.query
            or url.fragment or url.username is not None):
        return None
    host = f"[{url.hostname}]" if ":" in url.hostname else url.hostname
    default_port = 80 if url.scheme == "http" else 443
    return f"{url.scheme}://{host}" if port in (None, default_port) else f"{url.scheme}://{host}:{port}"


def _dev_origins(server: dict) -> tuple[str, ...]:
    origins = []
    for text in _string_list(server, "dev_origins", (), "server"):
        origin = web_origin(text)
        if origin is None:
            raise ConfigError(f'server.dev_origins: {text!r} is not an origin; write it as "http://localhost:5173"'
                              " (scheme, host and port only)")
        origins.append(origin)
    return tuple(origins)


def _lab_profile(lab: dict) -> Profile:
    """The active profile of the `[lab]` section. With a lab folder (`path`) that has a `profile.py`, its
    `PROFILE` (`profile`, if given, must be its name), with the stock IsaacLab bridge unless it has its
    own; else the built-in profile named by `profile`, with the lab folder, if any, laid over it. The
    adapters and launchers of a lab folder's profile are checked (see `_check_lab_parts`)."""
    name = _string(lab, "profile", "lab", what="a profile name")
    folder = _string(lab, "path", "lab", what="a path")
    if folder is None:
        return _built_in_profile(name or "isaaclab")
    # Absolute: the bridge and hook paths are passed to processes that run in `[render] lab_dir`.
    folder_path = _local_path(folder, "lab.path").absolute()
    if not folder_path.is_dir():
        raise ConfigError(f"lab.path: {folder_path} is not a folder; give the folder of your lab's profile.py,"
                          " bridge.py and tasks/")
    profile_file = folder_path / "profile.py"
    if not profile_file.is_file():
        profile = _built_in_profile(name or "isaaclab").with_lab_folder(folder_path)
    else:
        try:
            profile = load_profile_file(profile_file)
        except ValueError as e:
            raise ConfigError(f"lab.path: {e}") from None
        if name is not None and name != profile.name:
            raise ConfigError(f"lab.profile: {name!r} is not the profile of {profile_file}, which is named"
                              f" {profile.name!r}; set lab.profile to {profile.name!r} or remove it")
        if not profile.bridge.exists():  # the base Profile is stock IsaacLab
            profile.bridge = get_profile("isaaclab").bridge
        _check_lab_parts(profile, profile_file)
    try:  # the hooks themselves are read when first needed (see `Profile.task_hooks`)
        hook_files(profile.task_dirs)
    except ValueError as e:
        raise ConfigError(f"lab.path: {e}") from None
    return profile


def _check_lab_parts(profile: Profile, file: Path) -> None:
    """The adapters and launchers of the lab folder's profile (`file`): each listed under its own
    `name`, each adapter a `RunFormatAdapter` that reads the iteration of the checkpoints it finds,
    and each launcher with the methods the core calls without asking. Checked here so that a mistake
    in them is a `ConfigError` naming the file, also when no source uses them."""
    for kind, method in (("adapter", profile.adapters), ("launcher", profile.launchers)):
        where = f"lab.path: {file}: {method.__name__}()"
        try:
            parts = method()
        except Exception as e:  # the lab's own code
            raise ConfigError(f"{where} failed: {type(e).__name__}: {e}") from None
        if not isinstance(parts, dict):
            raise ConfigError(f"{where} must return a dict {{name: {kind}}}, got {type(parts).__name__}")
        for key, part in parts.items():
            if kind == "adapter" and not isinstance(part, RunFormatAdapter):
                raise ConfigError(f"lab.path: {file}: adapter {key!r} must be a subclass of"
                                  f" tracker.adapters.RunFormatAdapter, got {type(part).__name__}")
            name = getattr(part, "name", None)
            if name != key:
                problem = "has no name" if name is None else f"is named {name!r}"
                raise ConfigError(f"lab.path: {file}: {kind} {key!r} {problem}; {method.__name__}() must list"
                                  f" each {kind} under its own name")
            if kind == "launcher":
                required = ("sync_steps", "read_jobs", "running_check")
                missing = [member for member in required if not callable(getattr(part, member, None))]
                if missing:
                    raise ConfigError(f"lab.path: {file}: launcher {key!r} has no {missing[0]}(); a launcher needs"
                                      " sync_steps(), read_jobs() and running_check() (see docs/development.md)")
            elif part.checkpoint_glob and type(part).checkpoint_iteration is RunFormatAdapter.checkpoint_iteration:
                raise ConfigError(f"lab.path: {file}: adapter {key!r} sets checkpoint_glob but does not override"
                                  " checkpoint_iteration(); without it no checkpoint is found")


def _built_in_profile(name: str) -> Profile:
    if name not in profile_names():
        raise ConfigError(f"lab.profile: unknown profile {name!r} (known: {', '.join(profile_names())})")
    return get_profile(name)


def _check_bridge(path: Path, setting: str) -> None:
    """The simulator bridge of the active profile must be readable and valid Python. It is run only by the
    render script, in the lab's Python, so here it is compiled, not run."""
    try:
        source = path.read_bytes()
    except OSError as e:
        raise ConfigError(f"{setting}: simulator bridge {path} cannot be loaded: {e.strerror}") from None
    try:
        compile(source, str(path), "exec")
    except (SyntaxError, ValueError) as e:
        raise ConfigError(f"{setting}: simulator bridge {path} cannot be loaded: {type(e).__name__}: {e}") from None


def default_config_path() -> Path:
    """`${XDG_CONFIG_HOME:-~/.config}/experiment-tracker/config.toml`: where `tracker init` writes,
    and the last place `config_path` looks."""
    config_home = _local_path(os.environ.get("XDG_CONFIG_HOME") or "~/.config", "$XDG_CONFIG_HOME")
    return config_home / "experiment-tracker" / "config.toml"


def config_path(path: Path | None = None) -> Path:
    """The config file: `path` (`tracker --config`), else `$TRACKER_CONFIG`, else `config.toml` in the
    current directory if it exists, else `default_config_path()`; `~` expanded."""
    if path is None:
        if os.environ.get("TRACKER_CONFIG"):
            path = Path(os.environ["TRACKER_CONFIG"])
        elif Path("config.toml").exists():
            path = Path.cwd() / "config.toml"
        else:
            return default_config_path()
    return _local_path(str(path), "the config path")


def load_settings(path: Path | None = None, *, patch: Callable[[dict], None] | None = None) -> Settings:
    """Read the config file chosen by `config_path(path)`. Raises `ConfigError` for any problem with it.
    `patch` may change the file's content before it is read (`tracker render-try` points the lab's
    paths at a fix's worktrees with it)."""
    file = config_path(path)
    try:
        with file.open("rb") as f:
            raw = tomllib.load(f)
    except FileNotFoundError:
        raise ConfigError(f'not found; create it with "tracker init {file}", or name another file with'
                          " --config or $TRACKER_CONFIG") from None
    except OSError as e:
        raise ConfigError(f"cannot be read: {e.strerror}") from None
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise ConfigError(f"invalid TOML: {e}") from None
    if patch is not None:
        patch(raw)
    _check_keys(raw, "")

    server = _section(raw, "server")
    host = server.get("host", "127.0.0.1")
    if host not in LOOPBACK_HOSTS:
        raise ConfigError(f"server.host: {host!r} is not allowed; the server listens on loopback only"
                          f" ({' or '.join(LOOPBACK_HOSTS)})")

    sync = _section(raw, "sync")
    cron = _string(sync, "cron", "sync", DEFAULT_CRON, what="a cron expression")
    if not croniter.is_valid(cron):
        raise ConfigError(f"sync.cron: invalid cron expression {cron!r}")

    lab = _section(raw, "lab")
    profile = _lab_profile(lab)
    lab_key_changes = _string(lab, "key_changes", "lab", what="a path")

    raw_sources = raw.get("sources", [])
    if not isinstance(raw_sources, list):
        raise ConfigError(f"sources: expected [[sources]] blocks, got {raw_sources!r}")
    adapters, launchers = known_adapters(profile), known_launchers(profile)
    sources = tuple(_parse_source(s, f"sources[{i}]", adapters, launchers)
                    for i, s in enumerate(raw_sources, start=1))
    seen: set[str] = set()
    for src in sources:
        if src.name in seen:
            raise ConfigError(f"source {src.name!r} is defined more than once")
        seen.add(src.name)

    paths = _section(raw, "paths")
    data_root = _local_path(_required_string(
        paths, "data_root", "paths", 'the folder for the mirror and visualizations, e.g. "~/experiment-tracker-data"'),
        "paths.data_root")
    state_dir = _local_path(_string(paths, "state_dir", "paths", DEFAULT_STATE_DIR, what="a path"),
                            "paths.state_dir")
    require_mount = _string(paths, "require_mount", "paths", what="a path")
    require_mount = _local_path(require_mount, "paths.require_mount") if require_mount is not None else None
    _check_paths(data_root, state_dir, require_mount)

    render = _parse_render(_table(raw, "render", "render"), profile) if "render" in raw else None
    if render is not None:
        _check_bridge(profile.bridge, "lab.path" if "path" in lab else "lab.profile")

    status = _section(raw, "status")
    if "job_match_window_minutes" in status and "slurm_match_window_minutes" in status:
        raise ConfigError("status.job_match_window_minutes: give it or its old name slurm_match_window_minutes,"
                          " not both")
    match_window_key = "slurm_match_window_minutes" if "slurm_match_window_minutes" in status \
        else "job_match_window_minutes"
    defaults = _section(raw, "defaults")
    return Settings(
        data_root=data_root,
        state_dir=state_dir,
        require_mount=require_mount,
        host=host,
        port=_port(server),
        sync_cron=cron,
        running_window_min=_positive_int(status, "running_window_minutes", 15, section="status"),
        job_match_window_min=_positive_int(status, match_window_key, 60, section="status"),
        default_diff_ignore_keys=_defaults_list(defaults, "diff_ignore_keys", sources),
        default_table_columns=_defaults_list(defaults, "table_columns", sources),
        default_pinned_curves=_defaults_list(defaults, "pinned_curves", sources),
        sources=sources,
        render=render,
        trash_keep_days=_keep_days(_section(raw, "trash")),
        backups_keep=_backups_keep(_section(raw, "backups")),
        play=_parse_play(_table(raw, "play", "play")) if "play" in raw else None,
        describe=_parse_describe(_table(raw, "describe", "describe")) if "describe" in raw else None,
        chat=_parse_chat(_table(raw, "chat", "chat")) if "chat" in raw else None,
        sync_running_interval_min=_running_interval(sync),
        sync_checkpoint_every=_checkpoint_every(sync),
        profile=profile,
        lab_key_changes=_local_path(lab_key_changes, "lab.key_changes") if lab_key_changes is not None else None,
        sync_ssh_options=_string_list(sync, "ssh_options", (), "sync"),
        sync_own_ssh_connection=_flag(sync, "own_ssh_connection", True, "sync"),
        require_token=_flag(server, "token", False, "server"),
        dev_origins=_dev_origins(server),
    )
