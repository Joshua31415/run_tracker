"""Opening a run's folder or video folder in the desktop's file manager."""

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from tracker.api.app import create_app
from tracker.index import IndexStore
from tracker.indexer import build_index

TEST_HOSTS = ["testserver"]
RUN = "fx/g1_push/2026-10-09_13-32-35"
FIXTURE_RUN = Path(__file__).parent / "fixtures" / "runs" / "g1_push" / "2026-10-09_13-32-35"


@pytest.fixture
def opened(monkeypatch):
    """The commands run (`calls`), with a display; each exits with `result`."""
    opened = SimpleNamespace(calls=[], result={"code": 0, "stderr": ""})

    def run(cmd, **kwargs):
        opened.calls.append({"cmd": cmd, "env": kwargs["env"]})
        return subprocess.CompletedProcess(cmd, opened.result["code"], "", opened.result["stderr"])

    monkeypatch.setattr("tracker.desktop.subprocess.run", run)
    monkeypatch.setattr("tracker.desktop._platform", lambda: "linux")
    monkeypatch.setattr("tracker.desktop.display_environment", lambda: {"DISPLAY": ":1", "XAUTHORITY": "/x"})
    return opened


@pytest.fixture
def client(settings):
    store = IndexStore(settings.index_dir)
    try:
        build_index(settings, store, now=2e9)
    finally:
        store.close()
    with TestClient(create_app(settings, start_scheduler=False, allowed_hosts=TEST_HOSTS)) as c:
        yield c


def test_opens_the_run_folder_with_the_display(client, opened):
    r = client.post("/api/open-folder", json={"run_id": RUN, "what": "run"})
    assert r.status_code == 200 and r.json() == {"path": str(FIXTURE_RUN)}
    [call] = opened.calls
    assert call["cmd"] == ["gio", "open", str(FIXTURE_RUN)]
    assert call["env"]["DISPLAY"] == ":1" and call["env"]["XAUTHORITY"] == "/x"


def test_opens_a_video_folder_of_a_checkpoint_or_of_the_own_files(client, settings, opened):
    own = settings.visualizations_root / RUN
    checkpoint = own / "iter_009999"
    checkpoint.mkdir(parents=True)
    assert client.post("/api/open-folder", json={"run_id": RUN, "what": "visualizations", "iteration": 9999}).json() == {
        "path": str(checkpoint)}
    assert client.post("/api/open-folder", json={"run_id": RUN, "what": "visualizations"}).json() == {"path": str(own)}
    assert [c["cmd"][-1] for c in opened.calls] == [str(checkpoint), str(own)]


def test_a_folder_that_does_not_exist_is_not_opened(client, settings, opened):
    r = client.post("/api/open-folder", json={"run_id": RUN, "what": "visualizations", "iteration": 5})
    assert r.status_code == 404 and "does not exist (yet)" in r.json()["detail"]
    assert client.post("/api/open-folder", json={"run_id": "fx/g1_push/nope", "what": "run"}).status_code == 404
    assert opened.calls == []


def test_the_request_cannot_name_a_path(client, opened):
    for body in [{"run_id": RUN, "what": "/etc"}, {"run_id": RUN, "what": "visualizations", "iteration": -1},
                 {"run_id": RUN, "what": "visualizations", "iteration": "../x"}]:
        assert client.post("/api/open-folder", json=body).status_code == 422
    assert opened.calls == []


def test_without_a_display_or_when_the_command_fails(client, opened, monkeypatch):
    opened.result.update(code=4, stderr="gio: no handler")
    r = client.post("/api/open-folder", json={"run_id": RUN, "what": "run"})
    assert r.status_code == 500 and "gio: no handler" in r.json()["detail"]
    assert [c["cmd"][0] for c in opened.calls] == ["gio", "xdg-open"]  # xdg-open is tried after gio
    monkeypatch.setattr("tracker.desktop.display_environment", lambda: {})
    r = client.post("/api/open-folder", json={"run_id": RUN, "what": "run"})
    assert r.status_code == 409 and "no display" in r.json()["detail"]
    assert len(opened.calls) == 2


def test_without_a_desktop_system_the_answer_is_as_without_a_display(client, opened, monkeypatch):
    monkeypatch.setattr("tracker.desktop._platform", lambda: "win32")
    r = client.post("/api/open-folder", json={"run_id": RUN, "what": "run"})
    assert r.status_code == 409 and "no display" in r.json()["detail"]
    assert opened.calls == []


SHOW = ["gdbus", "call", "--session", "--dest", "org.freedesktop.FileManager1", "--object-path",
        "/org/freedesktop/FileManager1", "--method", "org.freedesktop.FileManager1.ShowItems"]


def test_shows_a_video_selected_in_its_folder(client, settings, opened):
    folder = settings.visualizations_root / RUN / "iter_009999"
    folder.mkdir(parents=True)
    (folder / "mode 0's.mp4").write_bytes(b"")
    r = client.post("/api/open-folder", json={"run_id": RUN, "what": "visualizations", "iteration": 9999, "file": "mode 0's.mp4"})
    assert r.status_code == 200 and r.json() == {"path": str(folder / "mode 0's.mp4")}
    [call] = opened.calls
    uri = (folder / "mode 0's.mp4").as_uri()
    assert uri.endswith("/mode%200%27s.mp4")  # the quote is encoded, so it cannot end the GVariant string
    assert call["cmd"] == [*SHOW, f"['{uri}']", ""] and call["env"]["DISPLAY"] == ":1"


def test_without_the_file_manager_interface_the_folder_is_opened(client, settings, opened):
    own = settings.visualizations_root / RUN
    own.mkdir(parents=True)
    (own / "a.mp4").write_bytes(b"")
    opened.result.update(code=1, stderr="no FileManager1")
    r = client.post("/api/open-folder", json={"run_id": RUN, "what": "visualizations", "file": "a.mp4"})
    assert r.status_code == 500  # all failed
    assert [c["cmd"][0] for c in opened.calls] == ["gdbus", "gio", "xdg-open"]
    assert opened.calls[1]["cmd"][-1] == opened.calls[2]["cmd"][-1] == str(own)


def test_only_a_video_the_folder_lists_is_shown(client, settings, opened):
    own = settings.visualizations_root / RUN
    own.mkdir(parents=True)
    (own / "notes.txt").write_text("x")
    for name in ["notes.txt", "../a.mp4", "nope.mp4"]:
        r = client.post("/api/open-folder", json={"run_id": RUN, "what": "visualizations", "file": name})
        assert r.status_code == 404, name
    assert client.post("/api/open-folder", json={"run_id": RUN, "what": "run", "file": "a.mp4"}).status_code == 422
    assert opened.calls == []
