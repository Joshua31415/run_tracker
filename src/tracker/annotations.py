"""The annotation store: tags, favorites, viewed runs, the group tree and sweeps, run and project notes, baselines and UI settings.

`annotations.db` is the one file that cannot be rebuilt, so:

- Annotations are keyed by run ID (`<source>/<experiment>/<run_dir_name>`) and never refer to the
  index. They stay when a run leaves the index and reappear when it comes back.
- The schema version is `PRAGMA user_version`. Migrations are the files `NNN_<name>.sql` in
  `MIGRATIONS_DIR`, numbered 001, 002, ... without gaps. Each is applied in its own transaction
  together with the new `user_version`; if it fails, the database stays at the previous version
  and the error is raised. Migration files must not contain `BEGIN`/`COMMIT`.
- Only a store opened with `migrate=True` (by `serve`) migrates an existing database. Any other
  (a `tracker` command, which may run from newer code on disk than a running server) refuses an
  older one with `SchemaVersionError` and leaves it as it is; a new, empty database it creates.
  A database newer than the code is always refused.
- Before migrating a database that already has a schema, it is backed up to
  `annotations-YYYYMMDD-HHMMSS-pre-migration-N.db` (N = first pending migration).
- `backup_if_changed` writes `annotations-YYYYMMDD-HHMMSS.db` when the content differs from the
  newest backup. A second backup within the same second gets a counter: `...-HHMMSS-2.db`.
  Backups use the SQLite backup API and appear under their final name only when complete.
  After writing one, the oldest regular backups (by the time in the name) beyond `keep_backups`
  (`[backups] keep`) are deleted; pre-migration backups and any other file are never deleted.

The store is shared between threads (API thread pool, background jobs): one connection, opened
with `check_same_thread=False`, and a lock around every use of it.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

MIGRATIONS_DIR = Path(__file__).parent / "migrations"

_MIGRATION_NAME = re.compile(r"(\d{3})_.+\.sql")
log = logging.getLogger(__name__)

# The regular backups, the only ones that are pruned: no `-pre-migration-` part.
_REGULAR_BACKUP_NAME = re.compile(r"annotations-(\d{8}-\d{6})(?:-(\d+))?\.db")
# Timestamp, optional same-second counter, optional pre-migration marker.
_BACKUP_NAME = re.compile(r"annotations-(\d{8}-\d{6})(?:-(\d+))?(?:-pre-migration-\d+)?\.db")
_FLAG_COLUMNS = ("favorite", "hidden", "note", "baseline_run_id", "viewed")


@dataclass(frozen=True)
class RunAnnotations:
    favorite: bool
    hidden: bool
    note: str
    baseline_run_id: str | None
    tags: tuple[str, ...]  # sorted by name
    viewed: bool = False  # the run's page was opened (or it was marked as viewed)


@dataclass(frozen=True)
class ExperimentDescription:
    """Claude's summary of an experiment, and when it was last written or tried."""

    experiment: str
    summary: str  # "" until a summary was written
    model: str | None
    generated_at: float | None  # last successful write
    attempted_at: float | None  # last try, successful or not
    error: str | None  # why the last try failed; None after a success


@dataclass(frozen=True)
class ExperimentNote:
    """An experiment's note (a "project" note in the UI), Markdown."""

    experiment: str
    text: str  # "" when there is none
    updated_at: float | None  # last save; None when there is no note


@dataclass(frozen=True)
class Group:
    """A folder in the sidebar tree. Names are unique among the groups with the same parent."""

    id: int
    name: str
    description: str
    parent_id: int | None  # None: top level


@dataclass(frozen=True)
class SweepRow:
    """A sweep's place in the tree, its description and its takeaway. Only sweeps that were filed,
    described or given a takeaway have one."""

    name: str
    group_id: int | None  # None: not in a group
    description: str
    takeaway: str = ""  # what the sweep found, Markdown


@dataclass(frozen=True)
class DeletedRun:
    run_id: str
    deleted_at: float
    purged_at: float | None  # when its files were removed for good; None while they are on disk


class DuplicateNameError(ValueError):
    """A tag or group name that is already taken."""


class SchemaVersionError(RuntimeError):
    """The database's schema is newer than this code knows, or older and the store was opened
    without `migrate`. Nothing was changed."""


class NoteChangedError(Exception):
    """A note save that expected another stored note than the one found (it was changed elsewhere
    meanwhile). Nothing was written."""


def _timestamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _placeholders(items: list) -> str:
    return ",".join("?" * len(items))


def _clean_name(name: str, what: str) -> str:
    stripped = name.strip()
    if not stripped:
        raise ValueError(f"{what} name must not be empty")
    return stripped


def _migrations() -> list[tuple[int, Path]]:
    found = sorted((int(m[1]), path) for path in MIGRATIONS_DIR.iterdir()
                   if (m := _MIGRATION_NAME.fullmatch(path.name)))
    numbers = [n for n, _ in found]
    if numbers != list(range(1, len(found) + 1)):
        raise RuntimeError(f"migrations in {MIGRATIONS_DIR} must be numbered 001, 002, ... without gaps;"
                           f" found {numbers}")
    return found


def _user_version(conn: sqlite3.Connection) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


def _content_hash(conn: sqlite3.Connection) -> str:
    h = hashlib.sha256(f"user_version {_user_version(conn)}\n".encode())
    for line in conn.iterdump():
        h.update(line.encode())
        h.update(b"\n")
    return h.hexdigest()


def _file_hash(path: Path) -> str | None:
    """Content hash of the database at `path`, opened read-only; None if it cannot be read."""
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    except sqlite3.Error:
        return None
    try:
        return _content_hash(conn)
    except sqlite3.Error:
        return None
    finally:
        conn.close()


class AnnotationStore:
    def __init__(self, db_path: Path, backups_dir: Path, *, migrate: bool = False, keep_backups: int = 30):
        """`migrate`: apply pending migrations to an existing database (`serve` only, see the module
        docstring); without, an older database raises SchemaVersionError. `keep_backups`: how many
        regular backups `backup_if_changed` leaves in place; 0: all."""
        self.db_path = db_path
        self.backups_dir = backups_dir
        self.keep_backups = keep_backups
        db_path.parent.mkdir(parents=True, exist_ok=True)
        backups_dir.mkdir(parents=True, exist_ok=True)
        self._migrate(allowed=migrate)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False, timeout=30)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # --- runs ---

    def get(self, run_id: str) -> RunAnnotations:
        return self.get_many([run_id])[run_id]

    def get_many(self, run_ids: list[str]) -> dict[str, RunAnnotations]:
        """Every requested run; defaults for runs without annotations."""
        ids = list(dict.fromkeys(run_ids))
        if not ids:
            return {}
        where = f"run_id IN ({_placeholders(ids)})"
        with self._lock:
            flags = self._conn.execute(
                f"SELECT run_id, {','.join(_FLAG_COLUMNS)} FROM run_flags WHERE {where}", ids).fetchall()
            tags = self._conn.execute(
                f"SELECT run_id, name FROM run_tags JOIN tags ON tags.id = run_tags.tag_id WHERE {where}"
                " ORDER BY name", ids).fetchall()
        values: dict[str, dict[str, Any]] = {
            rid: {"favorite": False, "hidden": False, "note": "", "baseline_run_id": None, "tags": [], "viewed": False}
            for rid in ids}
        for rid, favorite, hidden, note, baseline, viewed in flags:
            values[rid].update(favorite=bool(favorite), hidden=bool(hidden), note=note, baseline_run_id=baseline,
                               viewed=bool(viewed))
        for rid, name in tags:
            values[rid]["tags"].append(name)
        return {rid: RunAnnotations(v["favorite"], v["hidden"], v["note"], v["baseline_run_id"],
                                    tuple(v["tags"]), v["viewed"]) for rid, v in values.items()}

    def set_favorite(self, run_id: str, value: bool) -> None:
        self._set_flag([run_id], "favorite", int(bool(value)))

    def set_hidden(self, run_ids: list[str], value: bool) -> None:
        self._set_flag(run_ids, "hidden", int(bool(value)))

    def set_viewed(self, run_ids: list[str], value: bool) -> None:
        self._set_flag(run_ids, "viewed", int(bool(value)))

    def set_note(self, run_id: str, text: str, *, expected: str | None = None) -> None:
        """Store the run's note. With `expected`, only when the stored note still equals it (the
        text the writer started from) or already equals `text`; else `NoteChangedError`."""
        with self._lock, self._conn:
            if expected is not None:
                row = self._conn.execute("SELECT note FROM run_flags WHERE run_id = ?", (run_id,)).fetchone()
                current = row[0] if row is not None and row[0] is not None else ""
                if current not in (expected, text):
                    raise NoteChangedError(f"the note of {run_id} was changed elsewhere")
            self._conn.execute(
                "INSERT INTO run_flags (run_id, note) VALUES (?, ?)"
                " ON CONFLICT (run_id) DO UPDATE SET note = excluded.note", (run_id, text))

    # --- deleted runs (see tracker.trash) ---

    def mark_deleted(self, run_ids: list[str], at: float) -> None:
        """A run that is already deleted keeps its time."""
        with self._lock, self._conn:
            self._conn.executemany("INSERT OR IGNORE INTO deleted_runs (run_id, deleted_at) VALUES (?, ?)",
                                   [(rid, at) for rid in run_ids])

    def unmark_deleted(self, run_ids: list[str]) -> None:
        with self._lock, self._conn:
            self._conn.executemany("DELETE FROM deleted_runs WHERE run_id = ?", [(rid,) for rid in run_ids])

    def mark_purged(self, run_ids: list[str], at: float) -> None:
        with self._lock, self._conn:
            self._conn.executemany("UPDATE deleted_runs SET purged_at = ? WHERE run_id = ?",
                                   [(at, rid) for rid in run_ids])

    def deleted_runs(self) -> list[DeletedRun]:
        """Newest deletion first."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT run_id, deleted_at, purged_at FROM deleted_runs ORDER BY deleted_at DESC, run_id").fetchall()
        return [DeletedRun(*row) for row in rows]

    def deleted_run_ids(self) -> frozenset[str]:
        return frozenset(record.run_id for record in self.deleted_runs())

    # --- baselines ---

    def set_baseline(self, run_id: str, baseline_run_id: str | None) -> None:
        """The run's own baseline; None clears it (the experiment's default applies again)."""
        if baseline_run_id == run_id:
            raise ValueError(f"run {run_id!r} cannot be its own baseline")
        self._set_flag([run_id], "baseline_run_id", baseline_run_id)

    def set_experiment_baseline(self, source: str, experiment: str, run_id: str | None) -> None:
        """The default baseline for the runs of one experiment folder; None clears it."""
        with self._lock, self._conn:
            if run_id is None:
                self._conn.execute("DELETE FROM experiment_baselines WHERE source = ? AND experiment = ?",
                                   (source, experiment))
            else:
                self._conn.execute(
                    "INSERT OR REPLACE INTO experiment_baselines (source, experiment, run_id) VALUES (?, ?, ?)",
                    (source, experiment, run_id))

    def experiment_baselines(self) -> dict[tuple[str, str], str]:
        with self._lock:
            rows = self._conn.execute("SELECT source, experiment, run_id FROM experiment_baselines").fetchall()
        return {(source, experiment): run_id for source, experiment, run_id in rows}

    # --- tags ---

    def list_tags(self) -> list[tuple[str, int]]:
        """Every tag with its number of runs (0 for a tag no run has any more), sorted by name."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT name, COUNT(run_tags.run_id) FROM tags LEFT JOIN run_tags ON run_tags.tag_id = tags.id"
                " GROUP BY tags.id ORDER BY name").fetchall()
        return [(name, count) for name, count in rows]

    def assign_tag(self, run_ids: list[str], tag: str) -> None:
        """Tag the runs; the tag is created when new. The name is stripped."""
        name = _clean_name(tag, "tag")
        with self._lock, self._conn:
            self._conn.execute("INSERT INTO tags (name) VALUES (?) ON CONFLICT (name) DO NOTHING", (name,))
            tag_id = self._conn.execute("SELECT id FROM tags WHERE name = ?", (name,)).fetchone()[0]
            self._conn.executemany("INSERT OR IGNORE INTO run_tags (run_id, tag_id) VALUES (?, ?)",
                                   [(rid, tag_id) for rid in run_ids])

    def unassign_tag(self, run_ids: list[str], tag: str) -> None:
        """Remove the tag from the runs. The tag itself stays (see `delete_tag`)."""
        with self._lock, self._conn:
            self._conn.executemany(
                "DELETE FROM run_tags WHERE run_id = ? AND tag_id = (SELECT id FROM tags WHERE name = ?)",
                [(rid, tag.strip()) for rid in run_ids])

    def rename_tag(self, old: str, new: str) -> None:
        """KeyError if `old` does not exist, ValueError if `new` is empty, DuplicateNameError if it exists."""
        old, new = old.strip(), _clean_name(new, "tag")
        with self._lock, self._conn:
            if self._conn.execute("SELECT 1 FROM tags WHERE name = ?", (old,)).fetchone() is None:
                raise KeyError(f"no tag {old!r}")
            if new == old:
                return
            try:
                self._conn.execute("UPDATE tags SET name = ? WHERE name = ?", (new, old))
            except sqlite3.IntegrityError:
                raise DuplicateNameError(f"tag {new!r} already exists") from None

    def delete_tag(self, tag: str) -> None:
        """Delete the tag and remove it from every run. Nothing happens for an unknown tag."""
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM run_tags WHERE tag_id IN (SELECT id FROM tags WHERE name = ?)",
                               (tag.strip(),))
            self._conn.execute("DELETE FROM tags WHERE name = ?", (tag.strip(),))

    # --- groups ---

    def list_groups(self) -> list[Group]:
        """Sorted by name, then ID."""
        with self._lock:
            rows = self._conn.execute("SELECT id, name, description, parent_id FROM groups ORDER BY name, id")
            return [Group(*row) for row in rows]

    def create_group(self, name: str, description: str = "", parent_id: int | None = None) -> Group:
        """ValueError if the name is empty, KeyError for an unknown parent, DuplicateNameError if a group
        with that parent has the name. The name is stripped."""
        name = _clean_name(name, "group")
        with self._lock, self._conn:
            if parent_id is not None:
                self._require_group(parent_id)
            self._require_free_name(name, parent_id, exclude=None)
            group_id = self._conn.execute("INSERT INTO groups (name, description, parent_id) VALUES (?, ?, ?)",
                                          (name, description, parent_id)).lastrowid
            return self._read_group(group_id)

    def update_group(self, group_id: int, *, name: str | None = None, description: str | None = None) -> Group:
        """Change the given fields. KeyError for an unknown group; ValueError if the name is empty,
        DuplicateNameError if a sibling has it."""
        if name is not None:
            name = _clean_name(name, "group")
        with self._lock, self._conn:
            group = self._read_group(group_id)
            if name is not None:
                self._require_free_name(name, group.parent_id, exclude=group_id)
                self._conn.execute("UPDATE groups SET name = ? WHERE id = ?", (name, group_id))
            if description is not None:
                self._conn.execute("UPDATE groups SET description = ? WHERE id = ?", (description, group_id))
            return self._read_group(group_id)

    def move_group(self, group_id: int, parent_id: int | None) -> Group:
        """KeyError for an unknown group or parent; ValueError if the parent is the group or inside it;
        DuplicateNameError if the new siblings have its name."""
        with self._lock, self._conn:
            group = self._read_group(group_id)
            if parent_id is not None:
                self._require_group(parent_id)
            ancestor = parent_id
            while ancestor is not None:
                if ancestor == group_id:
                    raise ValueError(f"cannot move group {group_id} into itself or its subgroups")
                ancestor = self._conn.execute("SELECT parent_id FROM groups WHERE id = ?", (ancestor,)).fetchone()[0]
            self._require_free_name(group.name, parent_id, exclude=group_id)
            self._conn.execute("UPDATE groups SET parent_id = ? WHERE id = ?", (parent_id, group_id))
            return self._read_group(group_id)

    def delete_group(self, group_id: int) -> None:
        """Its subgroups and sweeps move to its parent. Nothing happens for an unknown group.
        DuplicateNameError, with nothing changed, if a subgroup's name is taken in the parent."""
        with self._lock, self._conn:
            row = self._conn.execute("SELECT parent_id FROM groups WHERE id = ?", (group_id,)).fetchone()
            if row is None:
                return
            parent_id = row[0]
            for _, name in self._conn.execute("SELECT id, name FROM groups WHERE parent_id = ?",
                                              (group_id,)).fetchall():
                self._require_free_name(name, parent_id, exclude=group_id)
            self._conn.execute("UPDATE groups SET parent_id = ? WHERE parent_id = ?", (parent_id, group_id))
            self._conn.execute("UPDATE sweeps SET group_id = ? WHERE group_id = ?", (parent_id, group_id))
            self._conn.execute("DELETE FROM groups WHERE id = ?", (group_id,))

    # --- sweeps ---

    def list_sweeps(self) -> list[SweepRow]:
        """Sorted by name."""
        with self._lock:
            rows = self._conn.execute("SELECT name, group_id, description, takeaway FROM sweeps ORDER BY name")
            return [SweepRow(*row) for row in rows]

    def file_sweep(self, name: str, group_id: int | None) -> SweepRow:
        """Put the sweep in the group (None: out of any group). The name is stripped; ValueError if it is
        empty. KeyError for an unknown group."""
        name = _clean_name(name, "sweep")
        with self._lock, self._conn:
            if group_id is not None:
                self._require_group(group_id)
            self._conn.execute("INSERT INTO sweeps (name, group_id) VALUES (?, ?)"
                               " ON CONFLICT (name) DO UPDATE SET group_id = excluded.group_id", (name, group_id))
            return self._read_sweep(name)

    def move_items(self, group_ids: list[int], sweep_names: list[str], parent_id: int | None) -> None:
        """Move the groups and sweeps into the group `parent_id` (None: the top level), all or nothing.
        Sweep names are stripped. KeyError for an unknown target or group; ValueError if a sweep name is
        empty or the target is a moved group or inside one; DuplicateNameError if two moved groups, or a
        moved group and a group already in the target, share a name."""
        sweep_names = [_clean_name(name, "sweep") for name in sweep_names]
        moved = list(dict.fromkeys(group_ids))
        with self._lock, self._conn:
            if parent_id is not None:
                self._require_group(parent_id)
            groups = [self._read_group(group_id) for group_id in moved]
            ancestor = parent_id
            while ancestor is not None:
                if ancestor in moved:
                    raise ValueError(f"cannot move group {ancestor} into itself or its subgroups")
                ancestor = self._conn.execute("SELECT parent_id FROM groups WHERE id = ?", (ancestor,)).fetchone()[0]
            taken = {name for group_id, name in
                     self._conn.execute("SELECT id, name FROM groups WHERE parent_id IS ?", (parent_id,))
                     if group_id not in moved}
            for group in groups:
                if group.name in taken:
                    raise DuplicateNameError(f"group {group.name!r} already exists here")
                taken.add(group.name)
            self._conn.executemany("UPDATE groups SET parent_id = ? WHERE id = ?",
                                   [(parent_id, group_id) for group_id in moved])
            self._conn.executemany("INSERT INTO sweeps (name, group_id) VALUES (?, ?)"
                                   " ON CONFLICT (name) DO UPDATE SET group_id = excluded.group_id",
                                   [(name, parent_id) for name in sweep_names])

    def set_sweep_description(self, name: str, description: str) -> SweepRow:
        """Set the sweep's dashboard description, creating its row if needed. The name is stripped;
        ValueError if it is empty."""
        name = _clean_name(name, "sweep")
        with self._lock, self._conn:
            self._conn.execute("INSERT INTO sweeps (name, description) VALUES (?, ?)"
                               " ON CONFLICT (name) DO UPDATE SET description = excluded.description",
                               (name, description))
            return self._read_sweep(name)

    def set_sweep_takeaway(self, name: str, takeaway: str) -> SweepRow:
        """Set what the sweep found, creating its row if needed. The name is stripped; ValueError if it
        is empty."""
        name = _clean_name(name, "sweep")
        with self._lock, self._conn:
            self._conn.execute("INSERT INTO sweeps (name, takeaway) VALUES (?, ?)"
                               " ON CONFLICT (name) DO UPDATE SET takeaway = excluded.takeaway",
                               (name, takeaway))
            return self._read_sweep(name)

    def hand_sweeps(self, run_ids: list[str]) -> dict[str, str]:
        """The sweep set by hand for each given run that has one."""
        found: dict[str, str] = {}
        with self._lock:
            for i in range(0, len(run_ids), 500):  # stay below SQLite's variable limit
                chunk = run_ids[i:i + 500]
                rows = self._conn.execute(
                    f"SELECT run_id, sweep FROM run_sweeps WHERE run_id IN ({_placeholders(chunk)})",
                    chunk).fetchall()
                found.update(rows)
        return found

    def set_hand_sweep(self, run_ids: list[str], sweep: str | None) -> None:
        """Set the runs' sweep by hand; None clears it. ValueError if the name is empty. The name is stripped."""
        if sweep is not None:
            sweep = _clean_name(sweep, "sweep")
        with self._lock, self._conn:
            if sweep is None:
                self._conn.executemany("DELETE FROM run_sweeps WHERE run_id = ?", [(rid,) for rid in run_ids])
            else:
                self._conn.executemany(
                    "INSERT INTO run_sweeps (run_id, sweep) VALUES (?, ?)"
                    " ON CONFLICT (run_id) DO UPDATE SET sweep = excluded.sweep", [(rid, sweep) for rid in run_ids])

    def rename_hand_sweep(self, old: str, new: str) -> None:
        """Move the hand-set runs and the sweep's placement, description and takeaway to the new name. Both names
        are stripped; the same name twice changes nothing. ValueError if a name is empty, KeyError if
        `old` has no hand-set runs and no row, DuplicateNameError if `new` has hand-set runs. A row of
        `new` without hand-set runs (its runs were cleared, say) is merged: `old`'s placement,
        description and takeaway win where `old` has them."""
        old = _clean_name(old, "sweep")
        new = _clean_name(new, "sweep")
        with self._lock, self._conn:
            known = self._conn.execute("SELECT 1 FROM run_sweeps WHERE sweep = ? UNION ALL"
                                       " SELECT 1 FROM sweeps WHERE name = ?", (old, old)).fetchone()
            if known is None:
                raise KeyError(f"no sweep {old!r}")
            if old == new:
                return
            if self._conn.execute("SELECT 1 FROM run_sweeps WHERE sweep = ?", (new,)).fetchone() is not None:
                raise DuplicateNameError(f"sweep {new!r} already exists")
            columns = "SELECT group_id, description, takeaway FROM sweeps WHERE name = ?"
            source = self._conn.execute(columns, (old,)).fetchone()
            target = self._conn.execute(columns, (new,)).fetchone()
            self._conn.execute("UPDATE run_sweeps SET sweep = ? WHERE sweep = ?", (new, old))
            if source is None:
                return  # `new`'s row, if any, stays as it is
            group_id = source[0] if source[0] is not None or target is None else target[0]
            description = source[1] if source[1] or target is None else target[1]
            takeaway = source[2] if source[2] or target is None else target[2]
            self._conn.execute("DELETE FROM sweeps WHERE name = ?", (new,))
            self._conn.execute("UPDATE sweeps SET name = ?, group_id = ?, description = ?, takeaway = ? WHERE name = ?",
                               (new, group_id, description, takeaway, old))

    # --- settings ---

    def get_setting(self, key: str, default: Any) -> Any:
        with self._lock:
            row = self._conn.execute("SELECT value_json FROM settings WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row is not None else default

    def set_setting(self, key: str, value: Any) -> None:
        """`value` must be JSON-serializable (TypeError/ValueError otherwise)."""
        value_json = json.dumps(value, allow_nan=False)
        with self._lock, self._conn:
            self._conn.execute("INSERT OR REPLACE INTO settings (key, value_json) VALUES (?, ?)", (key, value_json))

    # --- descriptions ---

    def run_descriptions(self, run_ids: list[str]) -> dict[str, str]:
        """The description line of each given run that has a row; the line may be ""."""
        found: dict[str, str] = {}
        with self._lock:
            for i in range(0, len(run_ids), 500):  # stay below SQLite's variable limit
                chunk = run_ids[i:i + 500]
                rows = self._conn.execute(
                    f"SELECT run_id, line FROM run_descriptions WHERE run_id IN ({','.join('?' * len(chunk))})",
                    chunk).fetchall()
                found.update(rows)
        return found

    def described_run_ids(self) -> frozenset[str]:
        """The IDs of all runs that have a description row."""
        with self._lock:
            return frozenset(r[0] for r in self._conn.execute("SELECT run_id FROM run_descriptions"))

    def experiment_description(self, experiment: str) -> ExperimentDescription | None:
        """The experiment's summary row, or None if it was never described or tried."""
        with self._lock:
            row = self._conn.execute(
                "SELECT experiment, summary, model, generated_at, attempted_at, error"
                " FROM experiment_descriptions WHERE experiment = ?", (experiment,)).fetchone()
        return ExperimentDescription(*row) if row is not None else None

    def save_descriptions(self, experiment: str, summary: str, lines: dict[str, str], *, model: str, at: float,
                          replace: Collection[str] = ()) -> None:
        """In one transaction: delete the lines of `replace`, store `lines`, and record a successful
        try for the experiment. An empty `summary` keeps the stored one."""
        with self._lock, self._conn:
            self._conn.executemany("DELETE FROM run_descriptions WHERE run_id = ?", [(rid,) for rid in replace])
            self._conn.executemany(
                "INSERT OR REPLACE INTO run_descriptions (run_id, line, model, generated_at) VALUES (?, ?, ?, ?)",
                [(rid, line, model, at) for rid, line in lines.items()])
            self._conn.execute(
                "INSERT INTO experiment_descriptions (experiment, summary, model, generated_at, attempted_at, error)"
                " VALUES (?, ?, ?, ?, ?, NULL)"
                " ON CONFLICT (experiment) DO UPDATE SET"
                " summary = CASE WHEN excluded.summary = '' THEN summary ELSE excluded.summary END,"
                " model = excluded.model, generated_at = excluded.generated_at,"
                " attempted_at = excluded.attempted_at, error = NULL",
                (experiment, summary, model, at, at))

    def record_describe_failure(self, experiment: str, error: str, *, at: float) -> None:
        """Note a failed try; the stored summary and lines stay."""
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO experiment_descriptions (experiment, attempted_at, error) VALUES (?, ?, ?)"
                " ON CONFLICT (experiment) DO UPDATE SET attempted_at = excluded.attempted_at,"
                " error = excluded.error",
                (experiment, at, error))

    # --- experiment notes ---

    def experiment_note(self, experiment: str) -> ExperimentNote:
        """The experiment's note; empty when it has none."""
        with self._lock:
            row = self._conn.execute("SELECT text, updated_at FROM experiment_notes WHERE experiment = ?",
                                     (experiment,)).fetchone()
        return ExperimentNote(experiment, *row) if row is not None else ExperimentNote(experiment, "", None)

    def experiment_notes(self) -> list[ExperimentNote]:
        """Every experiment that has a note, by name."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT experiment, text, updated_at FROM experiment_notes ORDER BY experiment").fetchall()
        return [ExperimentNote(*row) for row in rows]

    def set_experiment_note(self, experiment: str, text: str, *, at: float, expected: str | None = None) -> None:
        """Store the experiment's note; an empty text removes it. With `expected`, only when the
        stored note still equals it (the text the writer started from) or already equals `text`;
        else `NoteChangedError`. Saving the stored text again changes nothing, not even the time."""
        with self._lock, self._conn:
            row = self._conn.execute("SELECT text FROM experiment_notes WHERE experiment = ?", (experiment,)).fetchone()
            current = row[0] if row is not None else ""
            if expected is not None and current not in (expected, text):
                raise NoteChangedError(f"the note of {experiment} was changed elsewhere")
            if current == text:
                return
            if text == "":
                self._conn.execute("DELETE FROM experiment_notes WHERE experiment = ?", (experiment,))
            else:
                self._conn.execute(
                    "INSERT INTO experiment_notes (experiment, text, updated_at) VALUES (?, ?, ?)"
                    " ON CONFLICT (experiment) DO UPDATE SET text = excluded.text, updated_at = excluded.updated_at",
                    (experiment, text, at))

    # --- backups ---

    def backup_if_changed(self) -> Path | None:
        """A dated copy of the database when its content differs from the newest backup; else None."""
        with self._lock:
            newest = self._newest_backup()
            if newest is not None and _file_hash(newest) == _content_hash(self._conn):
                return None
            written = self._write_backup(self._conn)
            self._prune_backups(written)
            return written

    # --- helpers ---

    def _set_flag(self, run_ids: Iterable[str], column: str, value: Any) -> None:
        assert column in _FLAG_COLUMNS
        with self._lock, self._conn:
            self._conn.executemany(
                f"INSERT INTO run_flags (run_id, {column}) VALUES (?, ?)"
                f" ON CONFLICT (run_id) DO UPDATE SET {column} = excluded.{column}",
                [(rid, value) for rid in run_ids])

    def _require_group(self, group_id: int) -> None:
        if self._conn.execute("SELECT 1 FROM groups WHERE id = ?", (group_id,)).fetchone() is None:
            raise KeyError(f"no group {group_id}")

    def _require_free_name(self, name: str, parent_id: int | None, *, exclude: int | None) -> None:
        """DuplicateNameError if a group other than `exclude` with that parent has the name."""
        if self._conn.execute("SELECT 1 FROM groups WHERE name = ? AND parent_id IS ? AND id != ?",
                              (name, parent_id, -1 if exclude is None else exclude)).fetchone() is not None:
            raise DuplicateNameError(f"group {name!r} already exists here")

    def _read_group(self, group_id: int) -> Group:
        """Call with the lock held."""
        row = self._conn.execute("SELECT name, description, parent_id FROM groups WHERE id = ?",
                                 (group_id,)).fetchone()
        if row is None:
            raise KeyError(f"no group {group_id}")
        return Group(group_id, *row)

    def _read_sweep(self, name: str) -> SweepRow:
        """Call with the lock held."""
        return SweepRow(*self._conn.execute("SELECT name, group_id, description, takeaway FROM sweeps"
                                            " WHERE name = ?", (name,)).fetchone())

    def _migrate(self, *, allowed: bool) -> None:
        """Apply pending migrations, each in its own transaction, after backing up an existing schema.
        Without `allowed`, only a new database (version 0) is set up; an older one is refused."""
        migrations = _migrations()
        latest = migrations[-1][0] if migrations else 0
        # autocommit=True: no implicit transactions, and executescript does not commit ours.
        conn = sqlite3.connect(self.db_path, autocommit=True, timeout=30)
        try:
            version = _user_version(conn)
            if version > latest:
                raise SchemaVersionError(f"{self.db_path} has schema version {version}, newer than the latest"
                                         f" migration this code knows ({latest}); refusing to open it")
            pending = [(n, path) for n, path in migrations if n > version]
            if pending and version > 0 and not allowed:
                raise SchemaVersionError(f"{self.db_path} is of an older version (schema {version}, this code:"
                                         f" {latest}); restart the service first, which migrates it")
            if pending and version > 0:
                self._write_backup(conn, f"-pre-migration-{pending[0][0]}")
            for n, path in pending:
                sql = path.read_text(encoding="utf-8")
                conn.execute("BEGIN IMMEDIATE")
                try:
                    if _user_version(conn) < n:  # another process may have applied it meanwhile
                        conn.executescript(sql)
                        conn.execute(f"PRAGMA user_version = {n}")
                    conn.execute("COMMIT")
                except BaseException:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise
        finally:
            conn.close()

    def _backups(self) -> list[tuple[tuple[str, int], Path]]:
        """Backup files with their (timestamp, counter) sort key, oldest first."""
        found = []
        for path in self.backups_dir.iterdir():
            if m := _BACKUP_NAME.fullmatch(path.name):
                found.append(((m[1], int(m[2] or 1)), path))
        return sorted(found)

    def _prune_backups(self, written: Path) -> None:
        """Delete the oldest regular backups beyond `keep_backups`, oldest by the time in the name (a
        copied file has a new mtime). Only files named like `annotations-YYYYMMDD-HHMMSS[-N].db` are
        candidates: never a `-pre-migration-` backup, never another file, never `written`. A file that
        cannot be deleted is left and logged: the backup itself succeeded."""
        if self.keep_backups <= 0:
            return
        regular = [path for _, path in self._backups()
                   if _REGULAR_BACKUP_NAME.fullmatch(path.name) and path.is_file() and not path.is_symlink()]
        for path in regular[:max(0, len(regular) - self.keep_backups)]:
            if path == written:
                continue
            try:
                path.unlink()
            except OSError as err:
                log.warning("could not delete the old backup %s: %s", path, err)

    def _newest_backup(self) -> Path | None:
        backups = self._backups()
        return backups[-1][1] if backups else None

    def _write_backup(self, conn: sqlite3.Connection, suffix: str = "") -> Path:
        stamp = _timestamp()
        counters = [counter for (s, counter), _ in self._backups() if s == stamp]
        counter = max(counters) + 1 if counters else 1
        name = f"annotations-{stamp}{f'-{counter}' if counter > 1 else ''}{suffix}.db"
        final = self.backups_dir / name
        tmp = self.backups_dir / f".{name}.tmp"
        tmp.unlink(missing_ok=True)
        try:
            dest = sqlite3.connect(tmp)
            try:
                conn.backup(dest)
            finally:
                dest.close()
            os.replace(tmp, final)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        return final
