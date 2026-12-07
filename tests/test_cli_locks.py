"""The locks between `tracker` processes: one sync or index job at a time (`<state_dir>/job.lock`),
one server per state folder (`<state_dir>/server.lock`)."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

import tracker.cli
from tracker.cli import main
from tracker.index import IndexStore, version_dir
from tracker.indexer import build_index
from tracker.locks import is_locked

RID = "fx/g1_push/2026-10-09_13-32-35"
BUSY = "tracker: another sync or index build is running (the service's, or another `tracker` command)\n"


@pytest.fixture
def cli_settings(settings, monkeypatch):
    monkeypatch.setattr(tracker.cli, "load_settings", lambda path: settings)
    return settings


def job_lock(settings):
    return settings.state_dir / "job.lock"


def server_lock(settings):
    return settings.state_dir / "server.lock"


@pytest.mark.parametrize("command", [["sync"], ["sync", "--no-render"], ["index"], ["index", "--rebuild"]])
def test_sync_and_index_refuse_while_another_process_holds_the_job_lock(cli_settings, capsys, hold_lock, command):
    hold_lock(job_lock(cli_settings))
    assert main(command) == 1
    captured = capsys.readouterr()
    assert captured.err == BUSY and captured.out == ""
    assert not version_dir(cli_settings.index_dir).exists() and not cli_settings.annotations_db.exists()


@pytest.mark.parametrize("command", [["sync", "--no-render"], ["index"]])
def test_sync_and_index_wait_a_moment_for_a_lock_that_is_released(cli_settings, monkeypatch, hold_lock, command):
    # E.g. the server only looked whether the lock is held (`is_running`): that is not a running job.
    import tracker.locks
    holder = hold_lock(job_lock(cli_settings))
    waits = []

    def sleep(seconds):
        waits.append(seconds)
        holder.release()  # the lock is free before the next try

    monkeypatch.setattr(tracker.locks, "sleep", sleep)
    assert main(command) == 0
    assert len(waits) == 1 and IndexStore(cli_settings.index_dir).get_run(RID) is not None


def test_a_lock_held_longer_than_the_wait_is_busy(cli_settings, monkeypatch, capsys, hold_lock):
    import tracker.locks
    hold_lock(job_lock(cli_settings))
    waits = []
    monkeypatch.setattr(tracker.locks, "sleep", waits.append)
    clock = iter(range(1000))
    monkeypatch.setattr(tracker.locks, "monotonic", lambda: next(clock) * 0.05)
    assert main(["index"]) == 1
    assert capsys.readouterr().err == BUSY
    assert 2 <= len(waits) <= 5 and 0.1 <= sum(waits) <= 0.25


def test_index_rebuild_refused_by_the_job_lock_deletes_nothing(cli_settings, hold_lock):
    build_index(cli_settings, IndexStore(cli_settings.index_dir), now=2e9)
    hold_lock(job_lock(cli_settings))
    assert main(["index", "--rebuild"]) == 1
    assert IndexStore(cli_settings.index_dir).get_run(RID) is not None


@pytest.mark.parametrize("command", ["sync", "index"])
def test_sync_and_index_hold_the_job_lock_while_they_build(cli_settings, monkeypatch, command):
    held = []
    real = build_index

    def spy(settings, store, **kwargs):
        held.append(is_locked(job_lock(settings)))
        return real(settings, store, **kwargs)

    monkeypatch.setattr("tracker.cli.build_index", spy)
    monkeypatch.setattr("tracker.pipeline.build_index", spy)
    assert main([command]) == 0
    assert held == [True] and not is_locked(job_lock(cli_settings))


def test_sync_skips_the_index_after_its_render_while_another_job_runs(cli_settings, monkeypatch, capsys, hold_lock):
    # The render of `tracker sync` holds no job lock; the server may start a sync meanwhile.
    settings = replace(cli_settings, render=SimpleNamespace(after_sync=True))
    monkeypatch.setattr(tracker.cli, "load_settings", lambda path: settings)
    monkeypatch.setattr(tracker.cli, "_render", lambda s: hold_lock(job_lock(s)) and 0)
    assert main(["sync"]) == 0
    out = capsys.readouterr().out
    assert "index: not updated after the render: another sync or index build is running" in out


def test_a_second_server_on_the_same_state_folder_is_refused(cli_settings, monkeypatch, capsys, hold_lock):
    hold_lock(server_lock(cli_settings))
    monkeypatch.setattr(tracker.cli, "create_app", lambda *a, **kw: pytest.fail("the app must not be created"))
    monkeypatch.setattr(tracker.cli.uvicorn, "run", lambda *a, **kw: pytest.fail("must not serve"))
    assert main(["serve"]) == 1
    err = capsys.readouterr().err
    assert err == (f"tracker: another server is running on {cli_settings.state_dir} (the service, or another"
                   " `tracker serve`)\n")
    assert not cli_settings.annotations_db.exists()


def test_serve_holds_the_server_lock_from_before_the_app_opens_until_it_ends(cli_settings, monkeypatch):
    held = []
    monkeypatch.setattr(tracker.cli, "create_app",
                        lambda *a, **kw: held.append(("create_app", is_locked(server_lock(cli_settings)))))
    monkeypatch.setattr(tracker.cli.uvicorn, "run",
                        lambda *a, **kw: held.append(("run", is_locked(server_lock(cli_settings)))))
    assert main(["serve"]) == 0
    assert held == [("create_app", True), ("run", True)]
    assert not is_locked(server_lock(cli_settings))


def test_index_rebuild_is_refused_while_a_server_runs(cli_settings, capsys, hold_lock):
    # The server keeps its connection to the index; deleting it under the server would leave it
    # showing the old run list and updating the deleted file.
    build_index(cli_settings, IndexStore(cli_settings.index_dir), now=2e9)
    hold_lock(server_lock(cli_settings))
    assert main(["index", "--rebuild"]) == 1
    assert capsys.readouterr().err == (
        f"tracker: a server is running on {cli_settings.state_dir} (the service, or `tracker serve`);"
        " stop it before `tracker index --rebuild`\n")
    assert IndexStore(cli_settings.index_dir).get_run(RID) is not None


def test_plain_index_and_sync_run_next_to_a_server(cli_settings, hold_lock):
    hold_lock(server_lock(cli_settings))
    assert main(["index"]) == 0 and main(["sync", "--no-render"]) == 0
