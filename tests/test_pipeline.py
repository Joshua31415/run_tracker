"""The sync pipeline (`tracker.pipeline`) that the server's sync job and `tracker sync` share."""

import fcntl
import shutil
import stat
from dataclasses import replace
from pathlib import Path

import pytest

import tracker.cli
from tracker import pipeline
from tracker.annotations import AnnotationStore
from tracker.cli import main
from tracker.config import SourceCfg
from tracker.index import IndexStore
from tracker.render_manifest import MANIFEST_FILE, write_manifest
from tracker.render_progress import LOCK_FILE
from tracker.scheduler import SyncRunner
from tracker.sync import SyncState
from tracker.visualizations import visualization_dir

FIXTURE_RUN = Path(__file__).parent / "fixtures" / "runs" / "g1_push" / "2026-10-09_13-32-35"
COPY = "cl/g1_push/2026-10-09_13-32-35"  # mirrored from the ssh source `cl`
LOCAL = "fx/g1_push/2026-10-09_13-32-35"


@pytest.fixture
def cli_settings(settings, tmp_path, monkeypatch):
    """The fixture settings plus an ssh source `cl` (a local folder, no host) with one mirrored run,
    an `rsync` on PATH that copies nothing, and `tracker.cli` reading these settings."""
    remote = tmp_path / "remote"
    remote.mkdir()
    src = SourceCfg(name="cl", kind="ssh", adapter="rslrl", host=None, runs_path=str(remote),
                    skip=())
    settings = replace(settings, sources=(*settings.sources, src))
    shutil.copytree(FIXTURE_RUN, settings.mirror_runs / COPY)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    rsync = bin_dir / "rsync"
    rsync.write_text("#!/bin/sh\nexit 0\n")
    rsync.chmod(rsync.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    monkeypatch.setattr(tracker.cli, "load_settings", lambda path: settings)
    return settings


def test_cli_sync_purges_trash_and_backs_up(cli_settings, capsys):
    annotations = AnnotationStore(cli_settings.annotations_db, cli_settings.backups_dir)
    annotations.mark_deleted([COPY], 0.0)  # long ago
    annotations.close()
    assert main(["sync"]) == 0
    out = capsys.readouterr().out
    assert "cl: ok" in out and "fx: ok" in out
    assert not (cli_settings.mirror_runs / COPY).exists()
    assert list(cli_settings.backups_dir.glob("annotations-*.db"))


def test_cli_sync_prints_a_sources_warning(cli_settings, capsys, monkeypatch):
    states = [SyncState(source="cl", kind="ssh", last_attempt=1.0, last_success=1.0, last_error=None,
                        last_warning="Slurm logs: no such folder"),
              SyncState(source="fx", kind="local", last_attempt=1.0, last_success=1.0, last_error=None)]
    monkeypatch.setattr("tracker.pipeline.sync_all", lambda settings, *, exclude: states)
    assert main(["sync"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert "cl: ok (warning: Slurm logs: no such folder)" in out and "fx: ok" in out


def test_server_and_cli_use_the_same_pipeline(cli_settings, monkeypatch):
    calls = []

    def fake(settings, index, annotations, *, on_index=None):
        calls.append(index)
        if on_index is not None:
            on_index({"indexed": 0, "skipped": 0, "errors": 0, "unavailable": False})
        return []

    monkeypatch.setattr(pipeline, "sync_and_index", fake)
    index = IndexStore(cli_settings.index_dir)
    annotations = AnnotationStore(cli_settings.annotations_db, cli_settings.backups_dir)
    try:
        SyncRunner(cli_settings, index, annotations).run_blocking()
        assert calls == [index]
        main(["sync", "--no-render"])
        assert len(calls) == 2 and calls[1] is not index
    finally:
        index.close()
        annotations.close()


@pytest.mark.parametrize("broken", ["tracker.pipeline.purge_expired",
                                    "tracker.pipeline.move_flat_videos_unless_rendering",
                                    "tracker.pipeline.sync_all", "tracker.pipeline.build_index"])
def test_backup_also_when_a_step_fails(cli_settings, monkeypatch, broken):
    def fail(*args, **kwargs):
        raise RuntimeError("broke")

    monkeypatch.setattr(broken, fail)
    index = IndexStore(cli_settings.index_dir)
    annotations = AnnotationStore(cli_settings.annotations_db, cli_settings.backups_dir)
    try:
        if broken.endswith(("purge_expired", "unless_rendering")):  # logged; the rest still runs
            assert [state.source for state in pipeline.sync_and_index(cli_settings, index, annotations)] == ["fx", "cl"]
        else:
            with pytest.raises(RuntimeError, match="broke"):
                pipeline.sync_and_index(cli_settings, index, annotations)
    finally:
        index.close()
        annotations.close()
    assert list(cli_settings.backups_dir.glob("annotations-*.db"))


def flat_videos(settings) -> None:
    """Videos of LOCAL rendered into its video folder itself (the layout before iteration folders)."""
    folder = visualization_dir(settings, LOCAL)
    folder.mkdir(parents=True)
    for name in ("mode_00.mp4", "mode_01.mp4", "mine.mp4"):
        (folder / name).write_bytes(b"video")
    write_manifest(folder, {name: {"checkpoint": "model_100.pt"} for name in ("mode_00.mp4", "mode_01.mp4")})


def test_pipeline_moves_before_indexing(cli_settings, monkeypatch):
    calls = []
    for name in ("move_flat_videos_unless_rendering", "build_index"):
        real = getattr(pipeline, name)
        monkeypatch.setattr(pipeline, name,
                            lambda *a, real=real, name=name, **kw: calls.append(name) or real(*a, **kw))
    flat_videos(cli_settings)
    index = IndexStore(cli_settings.index_dir)
    annotations = AnnotationStore(cli_settings.annotations_db, cli_settings.backups_dir)
    try:
        pipeline.sync_and_index(cli_settings, index, annotations)
        assert calls == ["move_flat_videos_unless_rendering", "build_index"]
        assert sorted(p.name for p in visualization_dir(cli_settings, LOCAL).iterdir()) == ["iter_000100", "mine.mp4"]
        assert index.get_run(LOCAL).visualization_count == 2  # the latest group's, not the own file
    finally:
        index.close()
        annotations.close()


def test_pipeline_leaves_the_move_to_a_running_render(cli_settings, monkeypatch):
    monkeypatch.setattr("tracker.render.LOCK_WAIT_S", 0.1)
    flat_videos(cli_settings)
    cli_settings.state_dir.mkdir(parents=True, exist_ok=True)
    index = IndexStore(cli_settings.index_dir)
    annotations = AnnotationStore(cli_settings.annotations_db, cli_settings.backups_dir)
    try:
        with (cli_settings.state_dir / LOCK_FILE).open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)  # a render runs
            assert [s.source for s in pipeline.sync_and_index(cli_settings, index, annotations)] == ["fx", "cl"]
        assert sorted(p.name for p in visualization_dir(cli_settings, LOCAL).iterdir()) == [
            "mine.mp4", "mode_00.mp4", "mode_01.mp4", MANIFEST_FILE]  # not moved
    finally:
        index.close()
        annotations.close()


def test_index_job_at_server_start_moves_too(cli_settings, monkeypatch):
    monkeypatch.setattr("tracker.scheduler.sync_is_overdue", lambda *args: False)  # no sync after it
    flat_videos(cli_settings)
    index = IndexStore(cli_settings.index_dir)
    annotations = AnnotationStore(cli_settings.annotations_db, cli_settings.backups_dir)
    try:
        runner = SyncRunner(cli_settings, index, annotations)
        assert runner.trigger_index() and runner.wait(10)  # an index build alone does not move
        assert (visualization_dir(cli_settings, LOCAL) / MANIFEST_FILE).is_file()
        assert runner.trigger_startup() and runner.wait(10)
        assert sorted(p.name for p in visualization_dir(cli_settings, LOCAL).iterdir()) == ["iter_000100", "mine.mp4"]
        assert index.get_run(LOCAL).visualization_count == 2
    finally:
        index.close()
        annotations.close()


def test_pipeline_logs_runs_whose_videos_could_not_be_moved(cli_settings, monkeypatch, caplog):
    import tracker.visualizations
    flat_videos(cli_settings)

    def failing(*args, **kwargs):
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(tracker.visualizations, "write_manifest", failing)
    index = IndexStore(cli_settings.index_dir)
    annotations = AnnotationStore(cli_settings.annotations_db, cli_settings.backups_dir)
    try:
        with caplog.at_level("INFO", logger="tracker.pipeline"):
            assert [state.source for state in pipeline.sync_and_index(cli_settings, index, annotations)] == ["fx", "cl"]
        assert index.get_run(LOCAL) is not None  # the rest of the pipeline ran
    finally:
        index.close()
        annotations.close()
    assert (f"could not move the videos of {LOCAL} into iteration folders: OSError: [Errno 5] Input/output error"
            in caplog.text)
