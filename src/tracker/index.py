"""The index: a rebuildable cache of the run list, configs, reward terms and scalars.

Each schema version has its own folder, `<state_dir>/index/v<SCHEMA_VERSION>/` (see `version_dir`),
so code of another version, run while a server runs, never touches the server's index. In it,
`index.db` holds the runs, their flattened configs (JSON values), reward terms and statistics of
every scalar (see `ScalarStats`). The full scalar series of a run live in
`scalars/<sha1(run_id)[:16]>.npz` with arrays `<i>_steps`, `<i>_wall`, `<i>_values` and a JSON list
of the tags under `tags`. `sync_state.json` in `<state_dir>/index/` is not part of the index.

`index.db` also carries `SCHEMA_VERSION` in `PRAGMA user_version`. Opening an `IndexStore` never
deletes anything: a command that writes the index (`serve`, `sync`, `index`) creates the folder of
its version when it is missing (the next build fills it); a command that only reads (`render`)
gets `OutdatedIndex` instead. An `index.db` that SQLite cannot read or of another version gives
`DamagedIndex`; `serve` and `tracker index --rebuild` then delete it (`delete_index`) and build
anew. What other versions left (their folders, and the files directly in `index/` from before
the folders existed) is removed by `serve` alone, at start (`remove_other_versions`).

The store is shared between threads (API thread pool, background sync): one connection, opened
with `check_same_thread=False`, and a lock around every use of it.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import shutil
import sqlite3
import tempfile
import threading
import zipfile
from collections.abc import Callable, Iterable
from dataclasses import astuple, dataclass, fields
from pathlib import Path
from typing import Any

import numpy as np

from tracker.models import RewardTerm, RunRecord, ScalarSeries

# Raise when the tables change: the index then lives in a new folder (see the module docstring).
SCHEMA_VERSION = 6
DB_FILE = "index.db"
SCALARS_DIR = "scalars"
# SQLite may leave these next to the database.
DB_SIDE_FILES = ("-journal", "-wal", "-shm")
# `ScalarStats.mean_last` is the mean over this many of the last logged points.
MEAN_LAST_POINTS = 100
# What reading a damaged scalar file can raise (a missing file is handled on its own).
DAMAGED_FILE_ERRORS = (zipfile.BadZipFile, ValueError, OSError, KeyError, EOFError)

log = logging.getLogger(__name__)

_SCHEMA = """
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
    visualization_count INTEGER NOT NULL,
    job_id TEXT,
    error TEXT,
    sweep TEXT,
    sweep_description TEXT,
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
CREATE TABLE IF NOT EXISTS scalar_stats (
    run_id TEXT NOT NULL,
    tag TEXT NOT NULL,
    last REAL,                  -- see ScalarStats; NULL where the value is unknown
    max REAL,
    min REAL,
    mean_last REAL,
    PRIMARY KEY (run_id, tag)
);
"""

_RUN_FIELDS = tuple(f.name for f in fields(RunRecord))
_DATA_TABLES = ("config", "reward_terms", "scalar_stats")


@dataclass(frozen=True)
class ScalarStats:
    """Statistics of one scalar series. `last` is the last logged value, None when it is nan or
    infinite. `max`, `min` and `mean_last` (the mean of the last `MEAN_LAST_POINTS` points) leave
    nan and infinite values out; None when no value is left."""

    last: float | None = None
    max: float | None = None
    min: float | None = None
    mean_last: float | None = None

    @classmethod
    def of(cls, values: np.ndarray) -> ScalarStats:
        if not len(values):
            return cls()
        finite = values[np.isfinite(values)]
        recent = values[-MEAN_LAST_POINTS:]
        recent = recent[np.isfinite(recent)]
        return cls(last=_finite_or_none(float(values[-1])),
                   max=float(finite.max()) if len(finite) else None,
                   min=float(finite.min()) if len(finite) else None,
                   mean_last=_finite_or_none(float(recent.mean())) if len(recent) else None)


_STAT_FIELDS = tuple(f.name for f in fields(ScalarStats))


@dataclass(frozen=True)
class RunContents:
    """What is read from a run's files: replaced as a whole when the run changed."""

    config: dict[str, Any]
    reward_terms: list[RewardTerm]
    scalars: dict[str, ScalarSeries]


def _dump(value: Any) -> str:
    # nan/inf are kept (as JSON's NaN/Infinity extension); values JSON does not know, such as
    # YAML dates, are stored as text.
    return json.dumps(value, default=str)


def _finite_or_none(value: float) -> float | None:
    return value if math.isfinite(value) else None


def _placeholders(items: list) -> str:
    return ",".join("?" * len(items))


def downsample(series: ScalarSeries, max_points: int) -> ScalarSeries:
    """`max_points` evenly spaced points; the first and last point are always kept (so
    `max_points=1` gives two points). A series of at most `max_points` points is returned as is."""
    if max_points < 1:
        raise ValueError(f"max_points must be at least 1, got {max_points}")
    n = len(series.steps)
    if n <= max_points:
        return series
    idx = np.unique(np.round(np.linspace(0, n - 1, max(max_points, 2))).astype(np.int64))
    return ScalarSeries(steps=series.steps[idx], wall_times=series.wall_times[idx],
                        values=series.values[idx])


def version_dir(index_dir: Path) -> Path:
    """The folder of this code's index in `index_dir` (`<state_dir>/index`): `v<SCHEMA_VERSION>`."""
    return index_dir / f"v{SCHEMA_VERSION}"


def delete_index(folder: Path) -> None:
    """Delete `index.db` and the scalar files in `folder` (a `version_dir`)."""
    db = folder / DB_FILE
    for path in [db, *(db.with_name(db.name + suffix) for suffix in DB_SIDE_FILES)]:
        path.unlink(missing_ok=True)
    shutil.rmtree(folder / SCALARS_DIR, ignore_errors=True)


def remove_other_versions(index_dir: Path) -> None:
    """Delete what other versions of the code left in `index_dir` (`<state_dir>/index`): the folders
    `v<N>` of other versions, and `index.db` (with its SQLite side files) and `scalars/` of code from
    before versioned folders. Nothing else is touched: `sync_state.json`, this version's folder, and
    anything of another name or kind (a symlink, a file named `v<N>`) stay. Only `serve` calls it,
    at start: code of another version may still be running from them. A failure is logged."""
    current = version_dir(index_dir).name
    legacy_files = {DB_FILE, *(DB_FILE + suffix for suffix in DB_SIDE_FILES)}
    try:
        entries = sorted(index_dir.iterdir())
    except FileNotFoundError:
        return
    for path in entries:
        name = path.name
        try:
            if path.is_symlink():
                continue
            if name in legacy_files and path.is_file():
                path.unlink()
            elif path.is_dir() and (name == SCALARS_DIR or (_is_version_folder(name) and name != current)):
                shutil.rmtree(path)
            else:
                continue
        except OSError as e:
            log.warning("could not remove %s, left by another version of the tracker: %s", path, e)
            continue
        log.info("removed %s, left by another version of the tracker", path)


def _is_version_folder(name: str) -> bool:
    """`v<N>` as `version_dir` names it: no sign, no leading zero."""
    digits = name[1:]
    return name.startswith("v") and digits.isdigit() and digits.isascii() and name == f"v{int(digits)}"


class OutdatedIndex(Exception):
    """The folder of this version's index is missing, and the store was opened by a command that only
    reads (`create=False`): the index there, if any, is of another version. Nothing was changed."""


class DamagedIndex(Exception):
    """This version's `index.db` cannot be read or is of another version. Nothing was deleted."""


def _open_current(path: Path) -> sqlite3.Connection:
    """A connection to `path` with the current schema. Raises DamagedIndex when the file holds an
    index of another version or is not a database SQLite can read."""
    conn = sqlite3.connect(path, check_same_thread=False, timeout=30)
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        empty = conn.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] == 0
        if version == SCHEMA_VERSION or (version == 0 and empty):
            # One transaction: another process never sees the tables without the version, which it
            # would take for a damaged index.
            conn.executescript(f"BEGIN IMMEDIATE;{_SCHEMA}PRAGMA user_version = {SCHEMA_VERSION};COMMIT;")
            return conn
        reason = f"is of another version ({version}, this code: {SCHEMA_VERSION})"
    except sqlite3.OperationalError:  # e.g. locked or an I/O error: not a damaged index
        conn.close()
        raise
    except sqlite3.DatabaseError as e:  # not a database, or a damaged one
        reason = f"cannot be read ({e})"
    conn.close()
    raise DamagedIndex(f"index {path} {reason}")


class IndexStore:
    def __init__(self, index_dir: Path, *, create: bool = True):
        """Open this version's index in `index_dir` (`<state_dir>/index`, see `version_dir`).
        `create`: create its folder and `index.db` when missing; else (a command that only reads)
        raise OutdatedIndex. Raises DamagedIndex when `index.db` cannot be used. Deletes nothing."""
        self.folder = version_dir(index_dir)
        self.scalars_dir = self.folder / SCALARS_DIR
        if not create and not (self.folder / DB_FILE).is_file():
            raise OutdatedIndex("index is of another version")
        self.folder.mkdir(parents=True, exist_ok=True)
        conn = _open_current(self.folder / DB_FILE)
        self.scalars_dir.mkdir(exist_ok=True)
        self._lock = threading.Lock()
        self._conn = conn
        self._conn.row_factory = sqlite3.Row

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # --- reading ---

    def list_runs(self) -> list[RunRecord]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM runs ORDER BY run_id").fetchall()
        return [self._record(row) for row in rows]

    def get_run(self, run_id: str) -> RunRecord | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        return self._record(row) if row is not None else None

    def get_fingerprint(self, run_id: str) -> str | None:
        """The fingerprint the run was last read with; None if unknown or to be read again."""
        with self._lock:
            row = self._conn.execute("SELECT fingerprint FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        return row[0] if row is not None else None

    def get_config(self, run_id: str) -> dict[str, Any]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT key, value_json FROM config WHERE run_id = ? ORDER BY rowid", (run_id,)).fetchall()
        return {key: json.loads(value) for key, value in rows}

    def get_configs(self, run_ids: list[str], keys: list[str] | None = None) -> dict[str, dict[str, Any]]:
        """The configs of every requested run, in one query; {} for a run without one. With `keys`,
        only those keys (the ones a run has)."""
        out: dict[str, dict[str, Any]] = {rid: {} for rid in run_ids}
        if not run_ids or keys == []:
            return out
        only = "" if keys is None else f" AND key IN ({_placeholders(keys)})"
        with self._lock:
            rows = self._conn.execute(
                f"SELECT run_id, key, value_json FROM config WHERE run_id IN ({_placeholders(run_ids)}){only}"
                " ORDER BY rowid", [*run_ids, *(keys or [])]).fetchall()
        for run_id, key, value in rows:
            out[run_id][key] = json.loads(value)
        return out

    def get_config_values(self, run_ids: list[str], keys: list[str]) -> dict[str, dict[str, Any]]:
        """Every requested run and key; None where a run has no such key."""
        out: dict[str, dict[str, Any]] = {rid: dict.fromkeys(keys) for rid in run_ids}
        if not run_ids or not keys:
            return out
        with self._lock:
            rows = self._conn.execute(
                f"SELECT run_id, key, value_json FROM config WHERE run_id IN ({_placeholders(run_ids)})"
                f" AND key IN ({_placeholders(keys)})", [*run_ids, *keys]).fetchall()
        for run_id, key, value in rows:
            out[run_id][key] = json.loads(value)
        return out

    def get_reward_terms(self, run_id: str) -> list[RewardTerm]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT name, weight, func, params_json FROM reward_terms WHERE run_id = ? ORDER BY position",
                (run_id,)).fetchall()
        return [RewardTerm(name=name, weight=weight, func=func, params=json.loads(params))
                for name, weight, func, params in rows]

    def get_scalar_stats(self, run_ids: list[str], tags: list[str]) -> dict[str, dict[str, ScalarStats]]:
        """Every requested run and tag; `ScalarStats()` (all None) where a run has no such tag."""
        out = {rid: dict.fromkeys(tags, ScalarStats()) for rid in run_ids}
        if not run_ids or not tags:
            return out
        with self._lock:
            rows = self._conn.execute(
                f"SELECT run_id, tag, {','.join(_STAT_FIELDS)} FROM scalar_stats"
                f" WHERE run_id IN ({_placeholders(run_ids)}) AND tag IN ({_placeholders(tags)})",
                [*run_ids, *tags]).fetchall()
        for run_id, tag, *values in rows:
            out[run_id][tag] = ScalarStats(*values)
        return out

    def get_scalars(self, run_id: str, tags: list[str], max_points: int = 2000) -> dict[str, ScalarSeries]:
        """The requested series, downsampled to about `max_points`; tags the run lacks are left out.
        {} when the run has no scalar file (unknown run, or the file was removed meanwhile). A
        damaged file is logged and also gives {}; the run's fingerprint is cleared, so the next
        build reads the run again and writes the file anew."""
        try:
            series = self._read_scalars(run_id, tags)
        except FileNotFoundError:
            return {}
        except DAMAGED_FILE_ERRORS as e:
            log.warning("could not read the scalar file of %s (%s: %s); it is written again at the next "
                        "index build", run_id, type(e).__name__, e)
            with self._lock, self._conn:
                self._conn.execute("UPDATE runs SET fingerprint = NULL WHERE run_id = ?", (run_id,))
            return {}
        return {tag: downsample(s, max_points) for tag, s in series.items()}

    def _read_scalars(self, run_id: str, tags: list[str]) -> dict[str, ScalarSeries]:
        out: dict[str, ScalarSeries] = {}
        with np.load(self._scalars_path(run_id), allow_pickle=False) as data:
            stored = json.loads(str(data["tags"]))
            for tag in tags:
                if tag not in stored or tag in out:
                    continue
                i = stored.index(tag)
                out[tag] = ScalarSeries(steps=data[f"{i}_steps"], wall_times=data[f"{i}_wall"],
                                        values=data[f"{i}_values"])
        return out

    def experiments_with_keys(self, keys: list[str]) -> set[tuple[str, str]]:
        """(experiment, key) for each of `keys` that some run of the experiment has."""
        if not keys:
            return set()
        with self._lock:
            rows = self._conn.execute(
                "SELECT DISTINCT r.experiment, c.key FROM config c JOIN runs r USING (run_id)"
                f" WHERE c.key IN ({_placeholders(keys)})", keys).fetchall()
        return {(experiment, key) for experiment, key in rows}

    def all_config_keys(self) -> list[str]:
        with self._lock:
            rows = self._conn.execute("SELECT DISTINCT key FROM config ORDER BY key").fetchall()
        return [row[0] for row in rows]

    def all_scalar_tags(self) -> list[str]:
        with self._lock:
            rows = self._conn.execute("SELECT DISTINCT tag FROM scalar_stats ORDER BY tag").fetchall()
        return [row[0] for row in rows]

    # --- writing (used by the indexer only) ---

    def upsert_run(self, record: RunRecord, *, fingerprint: str | None,
                   contents: RunContents | None = None) -> None:
        """Store `record`. With `contents`, the run's config, reward terms and scalars are replaced;
        without, the stored ones are kept. `fingerprint=None` makes the next build read the run again."""
        if contents is not None:
            self._write_scalars(record.run_id, contents.scalars)
        row = [getattr(record, name) for name in _RUN_FIELDS]
        row[_RUN_FIELDS.index("scalar_tags")] = json.dumps(list(record.scalar_tags))
        columns = [*_RUN_FIELDS, "fingerprint"]
        with self._lock, self._conn:
            self._conn.execute(
                f"INSERT OR REPLACE INTO runs ({','.join(columns)}) VALUES ({_placeholders(columns)})",
                [*row, fingerprint])
            if contents is None:
                return
            for table in _DATA_TABLES:
                self._conn.execute(f"DELETE FROM {table} WHERE run_id = ?", (record.run_id,))
            self._conn.executemany(
                "INSERT INTO config (run_id, key, value_json) VALUES (?, ?, ?)",
                [(record.run_id, key, _dump(value)) for key, value in contents.config.items()])
            self._conn.executemany(
                "INSERT INTO reward_terms (run_id, position, name, weight, func, params_json)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                [(record.run_id, i, t.name, t.weight, t.func, _dump(t.params))
                 for i, t in enumerate(contents.reward_terms)])
            self._conn.executemany(
                f"INSERT INTO scalar_stats (run_id, tag, {','.join(_STAT_FIELDS)})"
                f" VALUES ({_placeholders(['', '', *_STAT_FIELDS])})",
                [(record.run_id, tag, *astuple(ScalarStats.of(np.asarray(s.values, dtype=np.float64))))
                 for tag, s in contents.scalars.items()])

    def remove_missing(self, keep_ids: set[str]) -> None:
        """Remove every run whose ID is not in `keep_ids`, with its data and scalar file."""
        self._remove(lambda rid: rid not in keep_ids)

    def remove_runs(self, run_ids: Iterable[str]) -> None:
        """Remove these runs, with their data and scalar files."""
        gone = set(run_ids)
        self._remove(lambda rid: rid in gone)

    def _remove(self, is_gone: Callable[[str], bool]) -> None:
        with self._lock, self._conn:
            ids = [row[0] for row in self._conn.execute("SELECT run_id FROM runs")]
            gone = [(rid,) for rid in ids if is_gone(rid)]
            for table in ("runs", *_DATA_TABLES):
                self._conn.executemany(f"DELETE FROM {table} WHERE run_id = ?", gone)
        for (rid,) in gone:
            self._scalars_path(rid).unlink(missing_ok=True)

    # --- helpers ---

    def _record(self, row: sqlite3.Row) -> RunRecord:
        values = {name: row[name] for name in _RUN_FIELDS}
        values["scalar_tags"] = tuple(json.loads(values["scalar_tags"]))
        return RunRecord(**values)

    def _scalars_path(self, run_id: str) -> Path:
        return self.scalars_dir / f"{hashlib.sha1(run_id.encode()).hexdigest()[:16]}.npz"

    def _write_scalars(self, run_id: str, scalars: dict[str, ScalarSeries]) -> None:
        """Replace the run's scalar file atomically, so readers never see a half-written one."""
        path = self._scalars_path(run_id)
        if not scalars:
            path.unlink(missing_ok=True)
            return
        tags = list(scalars)
        arrays = {"tags": np.array(json.dumps(tags))}
        for i, tag in enumerate(tags):
            s = scalars[tag]
            arrays[f"{i}_steps"] = np.asarray(s.steps, dtype=np.int64)
            arrays[f"{i}_wall"] = np.asarray(s.wall_times, dtype=np.float64)
            arrays[f"{i}_values"] = np.asarray(s.values, dtype=np.float64)
        fd, tmp = tempfile.mkstemp(dir=self.scalars_dir, prefix=".", suffix=".npz.tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                np.savez(f, **arrays)
            os.replace(tmp, path)
        except BaseException:
            os.unlink(tmp)
            raise
