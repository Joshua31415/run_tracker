"""Config keys the training code renamed or added, so that runs from before and after such a change
are compared by meaning, not by key name.

A rename maps an old key to its new name. `old` and `new` are both exact keys, or both end in `.*`,
which renames every key under the prefix (`a.b.*` → `x.*` makes `a.b.c` into `x.c`). Renames are
applied in order, the first matching one wins, and a renamed key is matched again, so `a` → `b` and
`b` → `c` take `a` to `c`.

A default is the value of a key added later, for runs that do not have it. It fills the key only in
runs of a project (experiment name) in which at least one run has the key after renaming, so the
runs of other tasks are left without it.

They come from two places. The lab code records them in a file (`[lab] key_changes` in
config.toml, see `read_lab_key_changes`), and the UI settings `config_key_renames` and
`config_key_defaults` add to it and win over it. They apply wherever configs are compared: the
run's diff, the compare diff, the varying keys, the runs table's config columns and the pinned
keys. The index keeps every run's config as it was read; the Config tab shows that.

A render, an evaluation and "Run policy" replay a run in today's lab code with the lab's record
alone (see `renamed_overrides` and `added_keys`): a training override of a renamed key is given its
new name, and an added env key the run lacks is set to the value runs from before had.
"""

from __future__ import annotations

import logging
import math
import subprocess
import threading
import time
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from tracker.annotations import AnnotationStore
from tracker.index import IndexStore

if TYPE_CHECKING:
    from tracker.config import Settings

log = logging.getLogger(__name__)

RENAMES_SETTING = "config_key_renames"
DEFAULTS_SETTING = "config_key_defaults"


@dataclass(frozen=True)
class Rename:
    old: str
    new: str

    def apply(self, key: str) -> str | None:
        """The key's name after this rename; None if the rename does not match it."""
        if self.old.endswith(".*"):
            prefix = self.old[:-1]  # with the dot
            return self.new[:-1] + key[len(prefix):] if key.startswith(prefix) else None
        return self.new if key == self.old else None

    def invert(self, key: str) -> str | None:
        """The name this rename turns into `key`; None if it never gives `key`."""
        if self.new.endswith(".*"):
            prefix = self.new[:-1]
            return self.old[:-1] + key[len(prefix):] if key.startswith(prefix) else None
        return self.old if key == self.new else None


@dataclass(frozen=True)
class KeyChanges:
    renames: tuple[Rename, ...] = ()
    defaults: Mapping[str, Any] = field(default_factory=dict)  # key (its new name) → value
    _names: dict[str, str] = field(default_factory=dict, compare=False, repr=False)  # cache of `renamed`

    def __bool__(self) -> bool:
        return bool(self.renames or self.defaults)

    def renamed(self, key: str) -> str:
        """The key's current name. Stops at a name it has had before (renames in a cycle)."""
        if (name := self._names.get(key)) is None:
            name = self._names[key] = self._follow(key)
        return name

    def _follow(self, key: str) -> str:
        seen = {key}
        while True:
            new = next((n for rule in self.renames if (n := rule.apply(key)) is not None and n != key), None)
            if new is None or new in seen:
                return key
            seen.add(new)
            key = new

    def sources(self, key: str) -> set[str]:
        """Every name that `renamed` turns into `key`, `key` included."""
        found, frontier = {key}, [key]
        while frontier:
            current = frontier.pop()
            for rule in self.renames:
                old = rule.invert(current)
                if old is not None and old not in found:
                    found.add(old)
                    frontier.append(old)
        return {name for name in found if self.renamed(name) == key}

    def rename(self, config: Mapping[str, Any]) -> dict[str, Any]:
        """`config` under the current names. When an old and a new name meet, the value of the key
        that already had the new name wins; between two old names, the first."""
        if not self.renames:
            return dict(config)
        out: dict[str, Any] = {}
        for key, value in config.items():
            new = self.renamed(key)
            if new not in out or new == key:
                out[new] = value
        return out

    def fill(self, config: dict[str, Any], keys: Collection[str]) -> dict[str, Any]:
        """`config` (renamed) with the default of each of `keys` it lacks; changed in place."""
        for key in keys:
            if key in self.defaults and key not in config:
                config[key] = self.defaults[key]
        return config


# --- the settings ---

def _string(value: Any, what: str) -> str:
    if not isinstance(value, str) or value.strip() != value or value == "":
        raise ValueError(f"{what} must be a non-empty key without spaces around it, got {value!r}")
    return value


def parse_renames(value: Any) -> tuple[Rename, ...]:
    """The `config_key_renames` setting: a list of {"old": key, "new": key}. Raises ValueError."""
    if not isinstance(value, list):
        raise ValueError("renames must be a list")
    renames: list[Rename] = []
    for item in value:
        if not isinstance(item, dict) or set(item) != {"old", "new"}:
            raise ValueError(f"a rename must be {{\"old\": …, \"new\": …}}, got {item!r}")
        old, new = _string(item["old"], "old"), _string(item["new"], "new")
        if old.endswith(".*") != new.endswith(".*"):
            raise ValueError(f"{old} → {new}: both keys must end in .* or neither")
        if any(k == ".*" or "*" in k.removesuffix(".*") for k in (old, new)):
            raise ValueError(f"{old} → {new}: * is allowed only as .* at the end, after a prefix")
        if old == new:
            raise ValueError(f"{old} is renamed to itself")
        if any(r.old == old for r in renames):
            raise ValueError(f"{old} is renamed twice")
        renames.append(Rename(old, new))
    return tuple(renames)


def _finite(value: Any) -> bool:
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, list):
        return all(_finite(v) for v in value)
    if isinstance(value, dict):
        return all(_finite(v) for v in value.values())
    return True


def parse_defaults(value: Any) -> dict[str, Any]:
    """The `config_key_defaults` setting: a list of {"key": key, "value": any JSON value}. Raises
    ValueError."""
    if not isinstance(value, list):
        raise ValueError("defaults must be a list")
    defaults: dict[str, Any] = {}
    for item in value:
        if not isinstance(item, dict) or set(item) != {"key", "value"}:
            raise ValueError(f"a default must be {{\"key\": …, \"value\": …}}, got {item!r}")
        key = _string(item["key"], "key")
        if "*" in key:
            raise ValueError(f"{key}: a default is for one key, without *")
        if key in defaults:
            raise ValueError(f"{key} has two defaults")
        if not _finite(item["value"]):
            raise ValueError(f"{key}: the value must not be NaN or infinite")
        defaults[key] = item["value"]
    return defaults


# --- the lab's record ---

LAB_CACHE_SECONDS = 30.0  # how long a read of the lab's files is reused
GIT_TIMEOUT_SECONDS = 10.0


@dataclass(frozen=True)
class LabKeyChanges:
    """The renames and defaults the lab code records. `files` are the files read; a file that could
    not be read or parsed is left out, with the reason in `problems`, as is an entry another file
    already gives differently."""
    renames: tuple[Rename, ...] = ()
    defaults: dict[str, Any] = field(default_factory=dict)
    files: tuple[str, ...] = ()
    problems: tuple[str, ...] = ()


def _worktree_files(path: Path) -> list[Path]:
    """`path`, then the file at the same place in every other worktree of its git repository."""
    def git(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-C", str(path.parent), "--no-optional-locks", *args],
                              capture_output=True, text=True, timeout=GIT_TIMEOUT_SECONDS)
    try:
        top = git("rev-parse", "--show-toplevel")
        listing = git("worktree", "list", "--porcelain")
    except (OSError, subprocess.TimeoutExpired) as e:  # no git, or a hung file system: the file alone
        log.warning("lab key changes: cannot list the worktrees of %s: %s", path, e)
        return [path]
    if top.returncode != 0 or listing.returncode != 0:  # not in a git repository
        return [path]
    relative = path.resolve().relative_to(Path(top.stdout.strip()).resolve())
    trees = [Path(line.removeprefix("worktree ")) for line in listing.stdout.splitlines() if line.startswith("worktree ")]
    return [path, *(tree / relative for tree in trees if (tree / relative).resolve() != path.resolve())]


def read_lab_key_changes(path: Path) -> LabKeyChanges:
    """The record at `path` in the lab checkout, and in the other worktrees of its repository, whose
    files may hold renames not merged yet; uncommitted edits count. The YAML file has the lists
    `renames` ({old, new}) and `added` ({key, value}, the value runs from before had); other sections
    (such as `removed`) are the lab's own. The first file that gives an old key or an added key wins."""
    renames: dict[str, tuple[Rename, Path]] = {}
    defaults: dict[str, tuple[Any, Path]] = {}
    files: list[str] = []
    problems: list[str] = []
    for file in _worktree_files(path):
        if not file.is_file():
            if file == path:
                problems.append(f"{file}: no such file")
            continue
        try:
            data = yaml.safe_load(file.read_text(encoding="utf-8")) or {}
            if not isinstance(data, dict):
                raise ValueError("expected a mapping with `renames` and `added`")
            file_renames = parse_renames(data.get("renames") or [])
            file_defaults = parse_defaults(data.get("added") or [])
        except (OSError, UnicodeDecodeError, yaml.YAMLError, ValueError) as e:
            problems.append(f"{file}: {e}")
            continue
        files.append(str(file))
        for rename in file_renames:
            kept, source = renames.setdefault(rename.old, (rename, file))
            if kept != rename:
                problems.append(f"{file}: {rename.old} → {rename.new} left out, {source} renames it to {kept.new}")
        for key, value in file_defaults.items():
            kept_value, source = defaults.setdefault(key, (value, file))
            if kept_value != value:
                problems.append(f"{file}: added {key} = {value!r} left out, {source} gives {kept_value!r}")
    return LabKeyChanges(tuple(r for r, _ in renames.values()), {k: v for k, (v, _) in defaults.items()},
                         tuple(files), tuple(problems))


_lab_cache: dict[Path, tuple[float, LabKeyChanges]] = {}
_lab_lock = threading.Lock()


def lab_key_changes(settings: Settings) -> LabKeyChanges:
    """`read_lab_key_changes` of `[lab] key_changes`, read again at most every `LAB_CACHE_SECONDS`;
    none when the setting is not there."""
    path = settings.lab_key_changes
    if path is None:
        return LabKeyChanges()
    with _lab_lock:
        cached = _lab_cache.get(path)
        if cached is not None and time.monotonic() - cached[0] < LAB_CACHE_SECONDS:
            return cached[1]
    changes = read_lab_key_changes(path)
    for problem in changes.problems:
        log.warning("lab key changes: %s", problem)
    with _lab_lock:
        _lab_cache[path] = (time.monotonic(), changes)
    return changes


# --- replaying a run in today's lab code ---

def override_key(override: str) -> str:
    """The config key a training override sets: `env.a.b=1`, `+env.a.b=1` and `~env.a.b` give `env.a.b`."""
    return override.split("=", 1)[0].lstrip("+~")


def renamed_overrides(lab: LabKeyChanges, overrides: Sequence[str]) -> tuple[str, ...]:
    """`overrides` with each key under its current name in the lab code (the lab's renames only: a UI
    rename says two keys mean the same, not that the code renamed one), so that a run trained before
    a rename can be played by the code after it."""
    if not lab.renames:
        return tuple(overrides)
    changes = KeyChanges(renames=lab.renames)
    out = []
    for override in overrides:
        key = override_key(override)
        prefix = override[:len(override) - len(override.lstrip("+~"))]
        out.append(prefix + changes.renamed(key) + override[len(prefix) + len(key):])
    return tuple(out)


def added_keys(lab: LabKeyChanges, config: Mapping[str, Any], overrides: Sequence[str]) -> dict[str, Any]:
    """The lab's added keys that a replay of a run sets to the value runs from before had: those the
    run's flattened `config` (renamed, see `KeyChanges.rename`) lacks and `overrides` do not set,
    and only where the config has the key's parent (`env.commands.mode` for `env.commands.mode.x`),
    so that the runs of a task without that part are left alone."""
    already = {override_key(override) for override in overrides}
    parents = set()
    for key in config:
        parts = key.split(".")
        parents.update(".".join(parts[:i]) for i in range(1, len(parts)))
    return {key: value for key, value in lab.defaults.items()
            if key not in config and key not in already and "." in key and key.rsplit(".", 1)[0] in parents}


def key_changes(annotations: AnnotationStore, lab: LabKeyChanges) -> KeyChanges:
    """The renames and defaults set in the UI, then those of the lab (`lab`) that the UI does not
    give: a UI rename of the same old key, or a UI default of the same key, wins."""
    ui_renames = parse_renames(annotations.get_setting(RENAMES_SETTING, []))
    olds = {rename.old for rename in ui_renames}
    return KeyChanges((*ui_renames, *(rename for rename in lab.renames if rename.old not in olds)),
                      {**lab.defaults, **parse_defaults(annotations.get_setting(DEFAULTS_SETTING, []))})


# --- configs as compared ---

class ConfigView:
    """Run configs from the index with `changes` applied: renamed keys under their new names, added
    keys filled with their defaults."""

    def __init__(self, index: IndexStore, changes: KeyChanges):
        self.index = index
        self.changes = changes
        self._defaults_in: dict[str, set[str]] | None = None  # experiment → its default keys

    def _keys_with_default(self, experiment: str) -> set[str]:
        """The keys with a default that some run of `experiment` has, after renaming."""
        if self._defaults_in is None:
            sources = {raw: key for key in self.changes.defaults for raw in self.changes.sources(key)}
            self._defaults_in = {}
            for exp, raw in self.index.experiments_with_keys(list(sources)):
                self._defaults_in.setdefault(exp, set()).add(sources[raw])
        return self._defaults_in.get(experiment, set())

    def _apply(self, config: dict[str, Any], experiment: str | None) -> dict[str, Any]:
        config = self.changes.rename(config)
        if self.changes.defaults and experiment is not None:
            self.changes.fill(config, self._keys_with_default(experiment))
        return config

    def _experiments(self, run_ids: Collection[str]) -> dict[str, str]:
        wanted = set(run_ids)
        return {r.run_id: r.experiment for r in self.index.list_runs() if r.run_id in wanted}

    def get(self, run_id: str) -> dict[str, Any]:
        return self.get_many([run_id])[run_id]

    def get_many(self, run_ids: list[str]) -> dict[str, dict[str, Any]]:
        """The configs of every requested run; {} for a run without one."""
        configs = self.index.get_configs(run_ids)
        if not self.changes:
            return configs
        experiments = self._experiments(run_ids) if self.changes.defaults else {}
        # A run whose config could not be read has {} (see the indexer) and gets no defaults.
        return {rid: self._apply(config, experiments.get(rid) if config else None) for rid, config in configs.items()}

    def values(self, run_ids: list[str], keys: list[str]) -> dict[str, dict[str, Any]]:
        """Every requested run and key; None where a run has no such key. Only `keys` are read, so a
        run whose config could not be read gets the defaults here."""
        if not self.changes:
            return self.index.get_config_values(run_ids, keys)
        raw = sorted({source for key in keys for source in self.changes.sources(key)})
        configs = self.index.get_configs(run_ids, raw)
        experiments = self._experiments(run_ids) if self.changes.defaults else {}
        out = {}
        for rid, config in configs.items():
            config = self._apply(config, experiments.get(rid))
            out[rid] = {key: config.get(key) for key in keys}
        return out

    def all_keys(self) -> list[str]:
        """Every config key of any run, under its current name, with the keys that have a default."""
        keys = self.index.all_config_keys()
        if not self.changes:
            return keys
        return sorted({self.changes.renamed(k) for k in keys} | set(self.changes.defaults))


def config_view(index: IndexStore, annotations: AnnotationStore, settings: Settings) -> ConfigView:
    return ConfigView(index, key_changes(annotations, lab_key_changes(settings)))
