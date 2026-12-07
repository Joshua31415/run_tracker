"""Whether the server has a desktop, and opening a folder (or a file selected in it) there. No opener
is run: the commands go to a fake `subprocess.run`."""

import subprocess
from types import SimpleNamespace

import pytest

from tracker import desktop

SHOW = ["gdbus", "call", "--session", "--dest", "org.freedesktop.FileManager1", "--object-path",
        "/org/freedesktop/FileManager1", "--method", "org.freedesktop.FileManager1.ShowItems"]


@pytest.fixture
def system(monkeypatch):
    """A Linux server with a display. `failing` names the commands (first word) that exit 1;
    `calls` are the commands run, with their environment."""
    system = SimpleNamespace(calls=[], failing=set())

    def run(cmd, **kwargs):
        system.calls.append({"cmd": cmd, "env": kwargs["env"]})
        if cmd[0] in system.failing:
            return subprocess.CompletedProcess(cmd, 1, "", f"{cmd[0]}: no handler")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(desktop.subprocess, "run", run)
    monkeypatch.setattr(desktop, "_platform", lambda: "linux")
    monkeypatch.setattr(desktop, "display_environment", lambda: {"DISPLAY": ":1", "XAUTHORITY": "/x"})
    return system


def commands(system):
    return [call["cmd"] for call in system.calls]


def test_linux_with_a_display_opens_with_gio(system, tmp_path):
    assert desktop.available() is True
    desktop.open_folder(tmp_path)
    assert commands(system) == [["gio", "open", str(tmp_path)]]
    assert system.calls[0]["env"]["DISPLAY"] == ":1" and system.calls[0]["env"]["XAUTHORITY"] == "/x"


def test_linux_falls_back_to_xdg_open(system, tmp_path):
    system.failing = {"gio"}
    desktop.open_folder(tmp_path)
    assert commands(system) == [["gio", "open", str(tmp_path)], ["xdg-open", str(tmp_path)]]
    assert system.calls[1]["env"]["DISPLAY"] == ":1"


def test_linux_reports_why_when_no_opener_works(system, tmp_path):
    system.failing = {"gio", "xdg-open"}
    with pytest.raises(desktop.OpenFailed, match="gio open failed: gio: no handler.*xdg-open failed"):
        desktop.open_folder(tmp_path)


def test_linux_shows_a_file_selected_then_opens_its_folder(system, tmp_path):
    video = tmp_path / "a.mp4"
    desktop.show_file(video)
    assert commands(system) == [[*SHOW, f"['{video.as_uri()}']", ""]]
    system.calls.clear()
    system.failing = {"gdbus"}
    desktop.show_file(video)
    assert commands(system) == [[*SHOW, f"['{video.as_uri()}']", ""], ["gio", "open", str(tmp_path)]]
    system.calls.clear()
    system.failing = {"gdbus", "gio"}
    desktop.show_file(video)
    assert commands(system)[1:] == [["gio", "open", str(tmp_path)], ["xdg-open", str(tmp_path)]]


def test_linux_without_a_display_has_no_desktop(system, monkeypatch, tmp_path):
    monkeypatch.setattr(desktop, "display_environment", lambda: {"XAUTHORITY": "/x"})
    assert desktop.available() is False
    with pytest.raises(desktop.NoDisplay, match="no display"):
        desktop.open_folder(tmp_path)
    with pytest.raises(desktop.NoDisplay):
        desktop.show_file(tmp_path / "a.mp4")
    assert system.calls == []


def test_macos_uses_open(system, monkeypatch, tmp_path):
    monkeypatch.setattr(desktop, "_platform", lambda: "darwin")
    monkeypatch.setattr(desktop, "display_environment", lambda: pytest.fail("no display lookup on macOS"))
    assert desktop.available() is True
    desktop.open_folder(tmp_path)
    desktop.show_file(tmp_path / "a.mp4")
    assert commands(system) == [["open", str(tmp_path)], ["open", "-R", str(tmp_path / "a.mp4")]]
    system.failing = {"open"}
    with pytest.raises(desktop.OpenFailed, match="open failed"):
        desktop.open_folder(tmp_path)


def test_other_systems_have_no_desktop(system, monkeypatch, tmp_path):
    monkeypatch.setattr(desktop, "_platform", lambda: "win32")
    assert desktop.available() is False
    with pytest.raises(desktop.NoDisplay):
        desktop.open_folder(tmp_path)
    assert system.calls == []


def test_display_comes_from_the_user_manager_then_the_environment(monkeypatch):
    def run(cmd, **kwargs):
        assert cmd == ["systemctl", "--user", "show-environment"]
        return subprocess.CompletedProcess(cmd, 0, "HOME=/h\nDISPLAY=:1\n", "")

    monkeypatch.setattr(desktop.subprocess, "run", run)
    monkeypatch.setenv("XAUTHORITY", "/env-x")
    monkeypatch.setenv("DISPLAY", ":9")
    assert desktop.display_environment() == {"DISPLAY": ":1", "XAUTHORITY": "/env-x"}


def test_available_recently_asks_at_most_every_few_seconds(monkeypatch):
    """`GET /api/server/info` asks this at every call (also once a second while the restart button
    waits): the display lookup runs once per `AVAILABLE_MAX_AGE_S`."""
    asked = []

    def run(cmd, **kwargs):
        asked.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "DISPLAY=:1\n", "")

    monkeypatch.setattr(desktop.subprocess, "run", run)
    monkeypatch.setattr(desktop, "_platform", lambda: "linux")
    monkeypatch.setattr(desktop, "_last_check", None)
    assert desktop.available_recently(now=100.0) is True
    assert desktop.available_recently(now=104.9) is True
    assert asked == [["systemctl", "--user", "show-environment"]]
    assert desktop.available_recently(now=105.0) is True
    assert len(asked) == 2
