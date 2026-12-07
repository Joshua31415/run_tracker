import os
import shutil
import sqlite3
import threading
from pathlib import Path

import pytest

import tracker.annotations as annotations
import tracker.cli
from tracker.annotations import (AnnotationStore, DuplicateNameError, ExperimentNote, Group, NoteChangedError,
                                 RunAnnotations, SweepRow)
from tracker.cli import main

A, B = "grid/exp/2026-01-01_00-00-00_a", "grid/exp/2026-01-02_00-00-00_b"
REAL_MIGRATIONS = annotations.MIGRATIONS_DIR


def open_store(tmp_path: Path, *, migrate: bool = False) -> AnnotationStore:
    return AnnotationStore(tmp_path / "annotations.db", tmp_path / "backups", migrate=migrate)


@pytest.fixture
def store(tmp_path):
    s = open_store(tmp_path)
    yield s
    s.close()


LATEST = len(list(REAL_MIGRATIONS.glob('[0-9][0-9][0-9]_*.sql')))  # the newest real migration
NEXT = f"{LATEST + 1:03d}"


def user_version(db: Path) -> int:
    conn = sqlite3.connect(db)
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


def use_migrations(tmp_path: Path, monkeypatch, extra: dict[str, str]) -> Path:
    """Point the store at a copy of the real migrations plus `extra` files (name -> SQL)."""
    folder = tmp_path / "migrations"
    shutil.copytree(REAL_MIGRATIONS, folder, dirs_exist_ok=True)
    for name, sql in extra.items():
        (folder / name).write_text(sql)
    monkeypatch.setattr(annotations, "MIGRATIONS_DIR", folder)
    return folder


def test_defaults_for_unknown_run(store):
    assert store.get("x/y/z") == RunAnnotations(False, False, "", None, ())


def test_favorite_note_hidden_roundtrip(store):
    store.set_favorite(A, True); store.set_note(A, "# k=8\nworks"); store.set_hidden([A, B], True)
    assert store.get(A) == RunAnnotations(True, True, "# k=8\nworks", None, ())
    store.set_favorite(A, False); store.set_hidden([B], False)
    assert store.get(A).favorite is False and store.get(A).hidden is True and store.get(B).hidden is False


def test_viewed_defaults_to_false_and_roundtrips(store):
    assert store.get(A).viewed is False
    store.set_viewed([A, B], True)
    assert store.get(A).viewed is True and store.get(B).viewed is True
    store.set_viewed([B], False)
    assert store.get(A).viewed is True and store.get(B).viewed is False
    store.set_favorite(A, True)  # another flag leaves it alone
    assert store.get(A) == RunAnnotations(True, False, "", None, (), viewed=True)


def test_get_many_returns_every_requested_run(store):
    store.set_favorite(A, True); store.assign_tag([A, B], "t")
    got = store.get_many([A, B, "x/y/z"])
    assert got[A] == RunAnnotations(True, False, "", None, ("t",))
    assert got[B] == RunAnnotations(False, False, "", None, ("t",))
    assert got["x/y/z"] == RunAnnotations(False, False, "", None, ())
    assert store.get_many([]) == {}


def test_tags_assign_unassign_rename_delete(store):
    store.assign_tag([A, B], " promising "); assert store.list_tags() == [("promising", 2)]
    store.rename_tag("promising", "good"); assert store.get(A).tags == ("good",)
    store.assign_tag([A], "x")
    with pytest.raises(DuplicateNameError): store.rename_tag("x", "good")
    store.unassign_tag([A], "x"); assert store.list_tags() == [("good", 2), ("x", 0)]
    store.delete_tag("good"); assert store.get(B).tags == ()
    assert store.list_tags() == [("x", 0)]


def test_tags_on_a_run_are_sorted_and_not_duplicated(store):
    store.assign_tag([A], "b"); store.assign_tag([A], "a"); store.assign_tag([A, A], "b")
    assert store.get(A).tags == ("a", "b") and store.list_tags() == [("a", 1), ("b", 1)]


def test_empty_tag_and_group_names_are_rejected(store):
    for name in ("", "   "):
        with pytest.raises(ValueError): store.assign_tag([A], name)
        with pytest.raises(ValueError): store.create_group(name)
    store.assign_tag([A], "t"); g = store.create_group("g")
    with pytest.raises(ValueError): store.rename_tag("t", " ")
    with pytest.raises(ValueError): store.update_group(g.id, name="\t")
    assert store.list_tags() == [("t", 1)] and [x.name for x in store.list_groups()] == ["g"]


def test_group_update(store):
    g = store.create_group(" sweep ", "old")
    assert g == Group(g.id, "sweep", "old", None)
    assert store.update_group(g.id, description="new") == Group(g.id, "sweep", "new", None)
    assert store.update_group(g.id, name="renamed") == Group(g.id, "renamed", "new", None)
    store.create_group("other")
    with pytest.raises(DuplicateNameError): store.update_group(g.id, name="other")
    assert [x.name for x in store.list_groups()] == ["other", "renamed"]
    with pytest.raises(KeyError): store.update_group(999, description="x")


def test_groups_nest_and_names_are_unique_among_siblings(store):
    a = store.create_group("push-bonus"); b = store.create_group("classifier", parent_id=a.id)
    assert store.create_group("classifier").parent_id is None          # same name, other parent: fine
    with pytest.raises(DuplicateNameError): store.create_group("classifier", parent_id=a.id)
    with pytest.raises(DuplicateNameError): store.create_group("push-bonus")
    with pytest.raises(KeyError): store.create_group("x", parent_id=999)
    assert b.parent_id == a.id


def test_move_group_into_own_subtree_is_refused(store):
    a = store.create_group("a"); b = store.create_group("b", parent_id=a.id)
    with pytest.raises(ValueError): store.move_group(a.id, a.id)
    with pytest.raises(ValueError): store.move_group(a.id, b.id)
    assert store.move_group(b.id, None).parent_id is None


def test_move_group_refuses_a_name_clash_and_unknown_ids(store):
    a = store.create_group("a"); store.create_group("x"); b = store.create_group("x", parent_id=a.id)
    with pytest.raises(DuplicateNameError): store.move_group(b.id, None)
    with pytest.raises(KeyError): store.move_group(b.id, 999)
    with pytest.raises(KeyError): store.move_group(999, None)
    assert store.move_group(b.id, a.id).parent_id == a.id


def test_delete_group_moves_children_up(store):
    a = store.create_group("a"); b = store.create_group("b", parent_id=a.id); c = store.create_group("c", parent_id=b.id)
    store.file_sweep("s1", b.id)
    store.delete_group(b.id)
    assert {g.name: g.parent_id for g in store.list_groups()} == {"a": None, "c": a.id}
    assert store.list_sweeps() == [SweepRow("s1", a.id, "")]
    store.delete_group(999)  # unknown: no-op


def test_delete_group_refuses_a_name_clash(store):
    a = store.create_group("a"); store.create_group("lambda")
    store.create_group("lambda", parent_id=a.id)
    with pytest.raises(DuplicateNameError): store.delete_group(a.id)
    assert len(store.list_groups()) == 3


def test_delete_group_child_may_share_its_name(store):
    outer = store.create_group("lambda"); inner = store.create_group("lambda", parent_id=outer.id)
    store.delete_group(outer.id)
    assert store.list_groups() == [Group(inner.id, "lambda", "", None)]


def test_sweep_takeaway_is_set_listed_and_renamed(store):
    row = store.set_sweep_takeaway(" s ", "- k=8 works\n- more modes collapse")
    assert row == SweepRow("s", None, "", "- k=8 works\n- more modes collapse")
    assert store.list_sweeps() == [row]
    store.set_sweep_description("s", "d")
    assert store.list_sweeps()[0].takeaway == "- k=8 works\n- more modes collapse"
    store.set_hand_sweep([A], "s"); store.rename_hand_sweep("s", "t")
    assert store.list_sweeps() == [SweepRow("t", None, "d", "- k=8 works\n- more modes collapse")]
    with pytest.raises(ValueError):
        store.set_sweep_takeaway("", "x")


def test_rename_merges_the_takeaway(store):
    store.set_sweep_takeaway("new", "kept when old has none")
    store.set_sweep_description("old", "d")
    store.rename_hand_sweep("old", "new")
    assert store.list_sweeps()[0].takeaway == "kept when old has none"


def test_file_sweep_upserts_and_keeps_the_description(store):
    g = store.create_group("g")
    store.set_sweep_description("s", "text")
    assert store.file_sweep("s", g.id) == SweepRow("s", g.id, "text")
    assert store.file_sweep("s", None) == SweepRow("s", None, "text")
    with pytest.raises(KeyError): store.file_sweep("s", 999)
    assert store.set_sweep_description("t", "d") == SweepRow("t", None, "d")
    assert [s.name for s in store.list_sweeps()] == ["s", "t"]


def test_hand_sweeps_set_clear_rename(store):
    store.set_hand_sweep([A, B], " old ")
    assert store.hand_sweeps([A, B, "x"]) == {A: "old", B: "old"}
    store.set_sweep_description("old", "what it tests"); store.rename_hand_sweep("old", "new")
    assert store.hand_sweeps([A]) == {A: "new"} and store.list_sweeps() == [SweepRow("new", None, "what it tests")]
    store.set_hand_sweep([B], "other")
    with pytest.raises(DuplicateNameError): store.rename_hand_sweep("new", "other")
    store.set_hand_sweep([A], None)
    assert store.hand_sweeps([A, B]) == {B: "other"}
    with pytest.raises(ValueError): store.set_hand_sweep([A], "  ")
    with pytest.raises(ValueError): store.rename_hand_sweep("other", " ")


def test_sweep_names_are_stripped_and_must_not_be_empty(store):
    g = store.create_group("g")
    assert store.file_sweep(" s ", g.id) == SweepRow("s", g.id, "")
    assert store.set_sweep_description(" s ", "d") == SweepRow("s", g.id, "d")
    for call in (lambda: store.file_sweep(" ", None), lambda: store.set_sweep_description("", "d"),
                 lambda: store.rename_hand_sweep(" ", "x"), lambda: store.rename_hand_sweep("s", " ")):
        with pytest.raises(ValueError): call()


def test_rename_hand_sweep_same_name_is_a_no_op_and_unknown_old_is_404(store):
    store.set_hand_sweep([A], "s"); store.set_sweep_description("s", "d")
    store.rename_hand_sweep("s", " s ")
    assert store.hand_sweeps([A]) == {A: "s"} and store.list_sweeps() == [SweepRow("s", None, "d")]
    with pytest.raises(KeyError): store.rename_hand_sweep("nope", "x")
    store.set_sweep_description("row-only", "d")
    store.rename_hand_sweep(" row-only ", "moved")  # a sweep row alone is enough
    assert [s.name for s in store.list_sweeps()] == ["moved", "s"]


def test_rename_hand_sweep_onto_a_row_without_runs_merges_it(store):
    g, h = store.create_group("g"), store.create_group("h")
    # "dead" is left from a hand-set sweep whose runs were all cleared: only its row
    store.file_sweep("dead", g.id); store.set_sweep_description("dead", "old text")
    store.set_hand_sweep([A], "unfiled")  # no row: "dead"'s placement and text are kept
    store.rename_hand_sweep("unfiled", "dead")
    assert store.hand_sweeps([A]) == {A: "dead"} and store.list_sweeps() == [SweepRow("dead", g.id, "old text")]
    store.set_hand_sweep([A], None)
    store.set_hand_sweep([B], "filed"); store.file_sweep("filed", h.id)  # a row: its placement wins
    store.rename_hand_sweep("filed", "dead")
    assert store.hand_sweeps([B]) == {B: "dead"} and store.list_sweeps() == [SweepRow("dead", h.id, "old text")]
    store.set_hand_sweep([B], None)
    store.set_sweep_description("described", "new text")  # a row only, unfiled: "dead"'s place stays
    store.rename_hand_sweep("described", "dead")
    assert store.list_sweeps() == [SweepRow("dead", h.id, "new text")]
    store.set_hand_sweep([A], "live")
    with pytest.raises(DuplicateNameError): store.rename_hand_sweep("dead", "live")  # it has runs


def test_hand_sweeps_handles_many_runs(store):
    ids = [f"s/e/r{i}" for i in range(1200)]
    store.set_hand_sweep(ids, "big")
    assert len(store.hand_sweeps(ids)) == 1200


def version_4_db_with_groups(tmp_path: Path, monkeypatch) -> Path:
    """An annotations.db at version 4 with groups 3, 4, 5 (A is in 3 and 4, B in 5); MIGRATIONS_DIR is
    left pointing at the real migrations."""
    old = tmp_path / "old-migrations"
    old.mkdir()
    for path in REAL_MIGRATIONS.glob("00[1-4]_*.sql"):
        shutil.copy(path, old / path.name)
    monkeypatch.setattr(annotations, "MIGRATIONS_DIR", old)
    s = open_store(tmp_path); s.close()
    db = tmp_path / "annotations.db"
    conn = sqlite3.connect(db)
    conn.executemany("INSERT INTO groups (id, name, description) VALUES (?, ?, ?)",
                     [(3, "k-sweep", "k"), (4, "meeting", "m"), (5, "lambda", "l")])
    conn.executemany("INSERT INTO group_runs (group_id, run_id) VALUES (?, ?)", [(3, A), (4, A), (5, B)])
    conn.commit(); conn.close()
    assert user_version(db) == 4
    monkeypatch.setattr(annotations, "MIGRATIONS_DIR", REAL_MIGRATIONS)
    return db


def test_migration_turns_groups_into_hand_sweeps(tmp_path, monkeypatch):
    version_4_db_with_groups(tmp_path, monkeypatch)
    store = open_store(tmp_path, migrate=True)
    try:
        assert store.list_groups() == []
        assert store.hand_sweeps([A, B]) == {A: "k-sweep", B: "lambda"}
        assert store.list_sweeps() == [SweepRow("k-sweep", None, "k"), SweepRow("lambda", None, "l"),
                                       SweepRow("meeting", None, "m")]
    finally:
        store.close()
    assert len(list((tmp_path / "backups").glob("annotations-*-pre-migration-5.db"))) == 1


def test_migration_keeps_group_ids_unused(tmp_path, monkeypatch):
    version_4_db_with_groups(tmp_path, monkeypatch)
    store = open_store(tmp_path, migrate=True)
    try:
        assert store.create_group("new").id > 5
    finally:
        store.close()


def test_baselines(store):
    # Which baseline applies to a run is decided by the API (`tracker.reference.effective_baseline`).
    assert not hasattr(store, "effective_baseline")
    store.set_experiment_baseline("grid", "exp", A)
    store.set_baseline(B, "grid/exp/other")
    assert store.get(B).baseline_run_id == "grid/exp/other"
    assert store.experiment_baselines() == {("grid", "exp"): A}
    store.set_baseline(B, None); store.set_experiment_baseline("grid", "exp", None)
    assert store.get(B).baseline_run_id is None and store.experiment_baselines() == {}
    with pytest.raises(ValueError): store.set_baseline(A, A)


def test_settings_roundtrip(store):
    assert store.get_setting("pinned_curves", ["d"]) == ["d"]
    store.set_setting("pinned_curves", ["Train/mean_reward"]); assert store.get_setting("pinned_curves", []) == ["Train/mean_reward"]
    store.set_setting("pinned_curves", {"a": 1}); assert store.get_setting("pinned_curves", []) == {"a": 1}


def test_reopening_keeps_data_and_does_not_rerun_migrations(tmp_path):
    s = open_store(tmp_path); s.assign_tag([A], "t"); s.set_note(A, "n"); s.close()
    s = open_store(tmp_path)    # 001_init.sql creates its tables without IF NOT EXISTS: a re-run would fail
    assert s.get(A).tags == ("t",) and s.get(A).note == "n"
    assert user_version(tmp_path / "annotations.db") == LATEST and list((tmp_path / "backups").iterdir()) == []
    s.close()


def test_pending_migration_backs_up_first(tmp_path, monkeypatch):
    s = open_store(tmp_path); s.assign_tag([A], "kept"); s.close()
    use_migrations(tmp_path, monkeypatch, {f"{NEXT}_extra.sql": "CREATE TABLE extra (x INTEGER);"})
    s = open_store(tmp_path, migrate=True); s.close()
    backups = list((tmp_path / "backups").iterdir())
    assert len(backups) == 1 and backups[0].match(f"annotations-*-pre-migration-{LATEST + 1}.db")
    assert user_version(backups[0]) == LATEST and user_version(tmp_path / "annotations.db") == LATEST + 1
    conn = sqlite3.connect(backups[0])
    try:
        assert conn.execute("SELECT name FROM tags").fetchall() == [("kept",)]
    finally:
        conn.close()


def test_fresh_database_makes_no_pre_migration_backup(tmp_path, monkeypatch):
    use_migrations(tmp_path, monkeypatch, {f"{NEXT}_extra.sql": "CREATE TABLE extra (x INTEGER);"})
    open_store(tmp_path).close()
    assert user_version(tmp_path / "annotations.db") == LATEST + 1
    assert list((tmp_path / "backups").iterdir()) == []


def test_failed_migration_rolls_back_and_raises(tmp_path, monkeypatch):
    s = open_store(tmp_path); s.assign_tag([A], "kept"); s.close()
    use_migrations(tmp_path, monkeypatch, {
        f"{NEXT}_bad.sql": "CREATE TABLE half (x INTEGER);\nUPDATE tags SET name = 'changed';\nINSERT INTO missing VALUES (1);"})
    with pytest.raises(sqlite3.OperationalError): open_store(tmp_path, migrate=True)
    db = tmp_path / "annotations.db"
    assert user_version(db) == LATEST
    conn = sqlite3.connect(db)
    try:
        assert conn.execute("SELECT name FROM sqlite_master WHERE name = 'half'").fetchall() == []
        assert conn.execute("SELECT name FROM tags").fetchall() == [("kept",)]
    finally:
        conn.close()


@pytest.mark.parametrize("migrate", [False, True])
def test_database_newer_than_the_code_is_refused(tmp_path, migrate):
    open_store(tmp_path).close()
    conn = sqlite3.connect(tmp_path / "annotations.db"); conn.execute("PRAGMA user_version = 99"); conn.close()
    with pytest.raises(annotations.SchemaVersionError, match="99"): open_store(tmp_path, migrate=migrate)


def test_older_database_is_refused_without_migrating(tmp_path, monkeypatch):
    # Only `serve` migrates: a command from newer code on disk must not change the database under
    # a running server of the older code.
    s = open_store(tmp_path); s.assign_tag([A], "kept"); s.close()
    db = tmp_path / "annotations.db"
    before = db.read_bytes()
    use_migrations(tmp_path, monkeypatch, {f"{NEXT}_extra.sql": "CREATE TABLE extra (x INTEGER);"})
    with pytest.raises(annotations.SchemaVersionError,
                       match=f"{db} is of an older version .*; restart the service first"):
        open_store(tmp_path)
    assert db.read_bytes() == before and user_version(db) == LATEST
    assert sorted(p.name for p in tmp_path.iterdir()) == ["annotations.db", "backups", "migrations"]
    assert list((tmp_path / "backups").iterdir()) == []


def test_fresh_database_is_created_without_migrate(tmp_path):
    # Creating a new database is not a migration: nothing can be using it yet.
    s = open_store(tmp_path); s.assign_tag([A], "t"); s.close()
    assert user_version(tmp_path / "annotations.db") == LATEST


def test_cli_refuses_an_older_database_in_one_line(settings, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(tracker.cli, "load_settings", lambda path: settings)
    AnnotationStore(settings.annotations_db, settings.backups_dir).close()
    before = settings.annotations_db.read_bytes()
    use_migrations(tmp_path, monkeypatch, {f"{NEXT}_extra.sql": "CREATE TABLE extra (x INTEGER);"})
    assert main(["backup"]) == 1
    err = capsys.readouterr().err
    assert err.startswith(f"tracker: {settings.annotations_db} is of an older version") and err.count("\n") == 1
    assert settings.annotations_db.read_bytes() == before


def test_serve_migrates(settings, tmp_path, monkeypatch):
    from dataclasses import replace

    from fastapi.testclient import TestClient

    from tracker.api.app import create_app
    db = version_4_db_with_groups(tmp_path, monkeypatch)
    app = create_app(replace(settings, state_dir=tmp_path), start_scheduler=False, allowed_hosts=["testserver"])
    with TestClient(app):
        pass
    assert user_version(db) == LATEST


def test_migrations_ship_inside_the_package():
    assert REAL_MIGRATIONS == Path(annotations.__file__).parent / "migrations"
    assert (REAL_MIGRATIONS / "001_init.sql").is_file()


def test_backup_if_changed(store, tmp_path):
    first = store.backup_if_changed(); assert first is not None      # first backup
    assert store.backup_if_changed() is None          # nothing changed
    store.set_favorite(A, True); second = store.backup_if_changed(); assert second is not None
    assert first != second and first.exists() and second.exists()   # same second: names must still differ
    assert first.match("annotations-????????-??????*.db") and second.parent == tmp_path / "backups"
    assert store.backup_if_changed() is None
    copy = AnnotationStore(second, tmp_path / "unused"); assert copy.get(A).favorite is True; copy.close()
    assert [p.name for p in (tmp_path / "backups").iterdir() if not p.name.startswith("annotations-")] == []


def make_backups(folder: Path, count: int) -> list[Path]:
    """`count` regular backups, one per day from 20260101, oldest first; the newest has the newest mtime
    only by chance (the test sets mtimes backwards on purpose)."""
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for day in range(count):
        path = folder / f"annotations-{20260101 + day}-000000.db"
        path.write_bytes(b"old backup")
        os.utime(path, (1_000_000 - day, 1_000_000 - day))  # the oldest name has the newest mtime
        paths.append(path)
    return paths


def test_backup_removes_only_the_oldest_regular_backup_beyond_keep(tmp_path):
    backups = tmp_path / "backups"
    regular = make_backups(backups, 31)
    pre = backups / "annotations-20251201-000000-pre-migration-5.db"
    pre.write_bytes(b"pre")
    other = backups / "notes.txt"
    other.write_bytes(b"mine")
    store = AnnotationStore(tmp_path / "annotations.db", backups, keep_backups=30)
    try:
        new = store.backup_if_changed()
    finally:
        store.close()
    assert new is not None and new.exists()
    # 31 old + the new one is 32 regular backups: the two oldest by name go, the 30 newest stay.
    assert [p for p in regular if not p.exists()] == regular[:2]
    assert pre.exists() and other.exists()


def test_backup_with_31_regular_backups_after_writing_loses_exactly_the_oldest(tmp_path):
    backups = tmp_path / "backups"
    regular = make_backups(backups, 30)  # with the new one: 31
    pre = backups / "annotations-20251201-000000-pre-migration-5.db"
    pre.write_bytes(b"pre")
    other = backups / "README"
    other.write_bytes(b"mine")
    store = AnnotationStore(tmp_path / "annotations.db", backups, keep_backups=30)
    try:
        new = store.backup_if_changed()
    finally:
        store.close()
    assert sorted(p.name for p in backups.iterdir()) == sorted(
        [p.name for p in regular[1:]] + [new.name, pre.name, other.name])


def test_backup_keep_zero_deletes_nothing(tmp_path):
    backups = tmp_path / "backups"
    regular = make_backups(backups, 40)
    store = AnnotationStore(tmp_path / "annotations.db", backups, keep_backups=0)
    try:
        assert store.backup_if_changed() is not None
    finally:
        store.close()
    assert all(p.exists() for p in regular)


def test_backup_default_keeps_30(tmp_path):
    backups = tmp_path / "backups"
    regular = make_backups(backups, 14)  # about what a live install has
    store = AnnotationStore(tmp_path / "annotations.db", backups)
    try:
        store.backup_if_changed()
    finally:
        store.close()
    assert all(p.exists() for p in regular)


def test_backup_default_is_30(tmp_path):
    backups = tmp_path / "backups"
    regular = make_backups(backups, 30)  # with the new one: 31, so the default removes exactly the oldest
    store = AnnotationStore(tmp_path / "annotations.db", backups)
    try:
        new = store.backup_if_changed()
    finally:
        store.close()
    assert [p for p in regular if not p.exists()] == regular[:1] and new.exists()


def test_a_folder_or_symlink_with_a_backup_name_is_neither_deleted_nor_counted(tmp_path):
    backups = tmp_path / "backups"
    regular = make_backups(backups, 3)
    folder = backups / "annotations-20250101-000000.db"
    folder.mkdir()
    target = tmp_path / "elsewhere.db"
    target.write_bytes(b"x")
    link = backups / "annotations-20250102-000000.db"
    link.symlink_to(target)
    store = AnnotationStore(tmp_path / "annotations.db", backups, keep_backups=3)
    try:
        new = store.backup_if_changed()
    finally:
        store.close()
    assert folder.is_dir() and link.is_symlink() and target.exists()
    assert [p for p in regular if not p.exists()] == regular[:1]  # 3 real + new = 4: keep 3 of them
    assert new.exists()


def test_pruning_never_removes_the_new_backup_nor_a_pre_migration_one(tmp_path, monkeypatch):
    backups = tmp_path / "backups"
    make_backups(backups, 3)
    pre = backups / "annotations-20260101-000000-pre-migration-4.db"
    pre.write_bytes(b"pre")
    monkeypatch.setattr(annotations, "_timestamp", lambda: "20200101-000000")  # a clock set back: sorts oldest
    store = AnnotationStore(tmp_path / "annotations.db", backups, keep_backups=1)
    try:
        new = store.backup_if_changed()
    finally:
        store.close()
    assert new.exists() and pre.exists()


def test_a_failed_removal_does_not_fail_the_backup(tmp_path, monkeypatch, caplog):
    backups = tmp_path / "backups"
    old = make_backups(backups, 5)
    store = AnnotationStore(tmp_path / "annotations.db", backups, keep_backups=2)
    real_unlink = Path.unlink

    def unlink(self, missing_ok=False):
        if self.name.startswith("annotations-"):  # not the backup's own temporary file
            raise PermissionError("no")
        real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)
    try:
        assert store.backup_if_changed() is not None
    finally:
        store.close()
    assert all(p.exists() for p in old)
    assert "could not delete the old backup" in caplog.text


def test_backup_compares_with_the_newest_backup(store, tmp_path, monkeypatch):
    stamps = iter(["20260101-000000", "20260102-000000", "20260103-000000"])
    monkeypatch.setattr(annotations, "_timestamp", lambda: next(stamps))
    store.backup_if_changed()
    store.set_favorite(A, True); store.backup_if_changed()
    store.set_favorite(A, False)    # same content as the oldest backup, but not the newest
    assert store.backup_if_changed().name == "annotations-20260103-000000.db"


def test_annotations_do_not_depend_on_the_index(tmp_path):
    s = open_store(tmp_path)
    s.set_favorite("nowhere/unknown/run", True); s.assign_tag(["nowhere/unknown/run"], "orphan"); s.close()
    s = open_store(tmp_path)
    assert s.get("nowhere/unknown/run").favorite is True and s.list_tags() == [("orphan", 1)]
    s.close()


def test_store_is_safe_across_threads(store):
    errors = []

    def work():
        try:
            for i in range(50):
                store.assign_tag([f"s/e/r{i}"], "t")
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=work) for _ in range(4)]
    for t in threads: t.start()
    for t in threads: t.join()
    assert errors == [] and store.list_tags() == [("t", 50)]


# CLI
def test_cli_backup(settings, monkeypatch, capsys):
    monkeypatch.setattr(tracker.cli, "load_settings", lambda path: settings)
    assert main(["backup"]) == 0
    out = capsys.readouterr().out.strip()
    assert Path(out).parent == settings.backups_dir and Path(out).is_file()
    assert main(["backup"]) == 0 and capsys.readouterr().out.strip() == "no changes"


def test_deleted_runs(store):
    store.mark_deleted([A, B], 100.0)
    store.mark_deleted([A], 200.0)  # already deleted: keeps its time
    assert store.deleted_run_ids() == {A, B}
    store.mark_purged([B], 300.0)
    assert [(d.run_id, d.deleted_at, d.purged_at) for d in store.deleted_runs()] == [(A, 100.0, None), (B, 100.0, 300.0)]
    store.unmark_deleted([B])
    assert store.deleted_run_ids() == {A}


def test_descriptions_roundtrip(store):
    store.save_descriptions("ex", "Sweep of w.", {"s/ex/a": "w=1", "s/ex/b": ""}, model="opus", at=100.0)
    assert store.run_descriptions(["s/ex/a", "s/ex/b", "s/ex/c"]) == {"s/ex/a": "w=1", "s/ex/b": ""}
    assert store.described_run_ids() == {"s/ex/a", "s/ex/b"}
    d = store.experiment_description("ex")
    assert (d.summary, d.model, d.generated_at, d.attempted_at, d.error) == ("Sweep of w.", "opus", 100.0, 100.0, None)


def test_failure_keeps_summary_and_success_clears_error(store):
    store.save_descriptions("ex", "S1", {"s/ex/a": "x"}, model="opus", at=1.0)
    store.record_describe_failure("ex", "logged out", at=2.0)
    d = store.experiment_description("ex")
    assert (d.summary, d.error, d.attempted_at, d.generated_at) == ("S1", "logged out", 2.0, 1.0)
    store.save_descriptions("ex", "", {"s/ex/b": "y"}, model="opus", at=3.0)
    d = store.experiment_description("ex")
    assert (d.summary, d.error) == ("S1", None)  # empty summary keeps the old one
    assert store.run_descriptions(["s/ex/a"]) == {"s/ex/a": "x"}  # untouched


def test_failure_without_earlier_success(store):
    store.record_describe_failure("ex", "timeout", at=5.0)
    d = store.experiment_description("ex")
    assert (d.summary, d.generated_at, d.attempted_at, d.error) == ("", None, 5.0, "timeout")


def test_replace_drops_old_lines(store):
    store.save_descriptions("ex", "S", {"s/ex/a": "x", "s/ex/b": "y"}, model="m", at=1.0)
    store.save_descriptions("ex", "S2", {"s/ex/a": "x2"}, model="m", at=2.0, replace=["s/ex/a", "s/ex/b"])
    assert store.run_descriptions(["s/ex/a", "s/ex/b"]) == {"s/ex/a": "x2"}


def test_unknown_experiment_has_no_description(store):
    assert store.experiment_description("nope") is None


def test_run_descriptions_with_many_ids(store):
    ids = [f"s/ex/r{i}" for i in range(1200)]
    store.save_descriptions("ex", "S", {rid: "l" for rid in ids}, model="m", at=1.0)
    assert len(store.run_descriptions(ids)) == 1200


def test_experiment_note_roundtrip_and_listing(store):
    assert store.experiment_note("g1") == ExperimentNote("g1", "", None)
    store.set_experiment_note("g1", "# findings", at=10.0)
    store.set_experiment_note("a0", "ideas", at=11.0)
    assert store.experiment_note("g1") == ExperimentNote("g1", "# findings", 10.0)
    assert store.experiment_notes() == [ExperimentNote("a0", "ideas", 11.0), ExperimentNote("g1", "# findings", 10.0)]
    store.set_experiment_note("g1", "# findings", at=20.0)  # the same text keeps its time
    assert store.experiment_note("g1").updated_at == 10.0
    store.set_experiment_note("g1", "", at=30.0)  # empty removes it
    assert store.experiment_note("g1") == ExperimentNote("g1", "", None)
    assert [n.experiment for n in store.experiment_notes()] == ["a0"]


def test_experiment_note_with_expected_refuses_a_note_changed_elsewhere(store):
    store.set_experiment_note("g1", "first", at=1.0, expected="")  # no note counts as ""
    store.set_experiment_note("g1", "second", at=2.0, expected="first")
    with pytest.raises(NoteChangedError):
        store.set_experiment_note("g1", "mine", at=3.0, expected="first")
    assert store.experiment_note("g1").text == "second"
    store.set_experiment_note("g1", "second", at=4.0, expected="first")  # already saved: not a conflict
    store.set_experiment_note("g1", "forced", at=5.0)
    assert store.experiment_note("g1").text == "forced"


def test_experiment_notes_survive_reopening(tmp_path):
    s = open_store(tmp_path)
    s.set_experiment_note("g1", "kept", at=1.0)
    s.close()
    s = open_store(tmp_path)
    try:
        assert s.experiment_note("g1").text == "kept"
    finally:
        s.close()


def sweep_groups(store) -> dict[str, int | None]:
    return {s.name: s.group_id for s in store.list_sweeps()}


def group_parents(store) -> dict[str, int | None]:
    return {g.name: g.parent_id for g in store.list_groups()}


def test_move_items_moves_groups_and_sweeps(store):
    t = store.create_group("t"); a = store.create_group("a"); b = store.create_group("b")
    store.file_sweep("s1", None)                                   # s2 has no row yet
    store.move_items([a.id, b.id], ["s1", "s2"], t.id)
    assert group_parents(store) == {"t": None, "a": t.id, "b": t.id}
    assert sweep_groups(store) == {"s1": t.id, "s2": t.id}


def test_move_items_to_top_level(store):
    t = store.create_group("t"); a = store.create_group("a", parent_id=t.id)
    store.file_sweep("s", t.id)
    store.move_items([a.id], ["s"], None)
    assert group_parents(store) == {"t": None, "a": None}
    assert sweep_groups(store) == {"s": None}


def test_move_items_already_there_is_noop(store):
    t = store.create_group("t"); a = store.create_group("a", parent_id=t.id); b = store.create_group("b")
    store.move_items([a.id, b.id], [], t.id)
    assert group_parents(store) == {"t": None, "a": t.id, "b": t.id}


def test_move_items_unknown_target_or_group(store):
    t = store.create_group("t"); a = store.create_group("a")
    with pytest.raises(KeyError): store.move_items([a.id], ["s"], 999)
    with pytest.raises(KeyError): store.move_items([a.id, 999], ["s"], t.id)
    assert group_parents(store) == {"t": None, "a": None}
    assert sweep_groups(store) == {}


def test_move_items_into_itself_or_below(store):
    a = store.create_group("a"); b = store.create_group("b", parent_id=a.id); c = store.create_group("c")
    with pytest.raises(ValueError): store.move_items([c.id, a.id], ["s"], a.id)
    with pytest.raises(ValueError): store.move_items([c.id, a.id], ["s"], b.id)
    assert group_parents(store) == {"a": None, "b": a.id, "c": None}
    assert sweep_groups(store) == {}


def test_move_items_clash_with_existing(store):
    t = store.create_group("t"); store.create_group("x", parent_id=t.id); x = store.create_group("x")
    with pytest.raises(DuplicateNameError, match="'x'"): store.move_items([x.id], ["s"], t.id)
    assert group_parents(store)["x"] is None
    assert sweep_groups(store) == {}


def test_move_items_clash_between_moved_groups(store):
    t = store.create_group("t"); p = store.create_group("p")
    x1 = store.create_group("x"); x2 = store.create_group("x", parent_id=p.id)
    with pytest.raises(DuplicateNameError, match="'x'"): store.move_items([x1.id, x2.id], ["s"], t.id)
    assert [g.parent_id for g in store.list_groups() if g.name == "x"] == [None, p.id]
    assert sweep_groups(store) == {}


def test_move_items_strips_sweep_names_and_rejects_empty(store):
    t = store.create_group("t")
    store.move_items([], ["  s  "], t.id)
    assert sweep_groups(store) == {"s": t.id}
    with pytest.raises(ValueError): store.move_items([], ["u", " "], t.id)
    assert sweep_groups(store) == {"s": t.id}
