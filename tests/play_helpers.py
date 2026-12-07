"""Shared builders for the run policy tests: a run with checkpoints, settings with `[render]` and
`[play]`, and a fake of the processes and systemd commands the server starts."""

import subprocess
import threading
from dataclasses import replace
from pathlib import Path

from render_helpers import indexed, local_scene, make_run

from tracker import play
from tracker.config import PlayCfg, RenderExperimentCfg

RUN = "2026-01-01_00-00-00_a"
RID = f"loc/exp/{RUN}"
PLAY_ARGS = ("--viz", "newton_gl", "--real-time")  # opens the lab's viewer window
SCOPE = "experiment-tracker-play.scope"
SCOPE_RUN = ["systemd-run", "--user", "--scope", "--quiet", "--collect"]


def play_scene(tmp_path: Path, *, modes=None, checkpoints=("model_100.pt", "model_200.pt"), **render_overrides):
    """Settings with `[render]` and `[play]` and one indexed run `RID` whose training command is
    known from `[render.experiments.exp]`: task `T`, overrides `a.b=1 env.curriculum.x=2`.
    Returns (settings, run folder)."""
    render = dict(experiments={"exp": RenderExperimentCfg(task="T", overrides=("a.b=1", "env.curriculum.x=2"))},
                  env={"LAB_VAR": "lab"})
    settings, root = local_scene(tmp_path, **{**render, **render_overrides})
    settings = replace(settings, play=PlayCfg(script=Path("scripts/play.py"), args=PLAY_ARGS))
    run_dir = make_run(root, "exp", RUN, modes=modes, checkpoints=checkpoints)
    indexed(settings).close()
    return settings, run_dir


class FakeProcess:
    """A started play process; it runs until `end` is called."""

    def __init__(self, system: "FakeSystem", command, **kwargs):
        self.args = command
        self.kwargs = kwargs
        self._system = system
        self.pid = system.next_pid
        system.next_pid += 1
        self.returncode = None
        self._ended = threading.Event()
        for line in system.log_lines:
            kwargs["stdout"].write(f"{line}\n".encode())
        system.processes.append(self)
        system.groups.add(self.pid)
        system.start_times[self.pid] = str(1000 + self.pid)

    def poll(self):
        return self.returncode if self._ended.is_set() else None

    def wait(self, timeout=None):
        if not self._ended.wait(timeout):
            raise subprocess.TimeoutExpired(self.args, timeout)
        return self.returncode

    def end(self, code: int) -> None:
        if not self._ended.is_set():
            self.returncode = code
            self._system.groups.discard(self.pid)
            self._ended.set()


class FakeSystem:
    """Stands in for `subprocess.Popen`, `subprocess.run` (systemctl, systemd-run), `os.killpg`,
    `os.getpgid` and what `/proc` tells about a process. Records what was started and asked."""

    def __init__(self):
        self.processes: list[FakeProcess] = []
        self.runs: list[list[str]] = []
        self.killed: list[tuple[int, int]] = []
        self.groups: set[int] = set()  # process groups that exist
        self.next_pid = 4000
        self.environment = "DISPLAY=:1\nXAUTHORITY=/x\nHOME=/home/u\n"  # `systemctl --user show-environment`
        self.scope_active = False
        self.scopes_work = True
        self.log_lines: list[str] = []  # what each started process writes to its log
        self.start_times: dict[int, str] = {}  # pid -> start time, as `/proc/<pid>/stat` has it
        self.boot_id = "boot-1"

    def install(self, monkeypatch) -> "FakeSystem":
        monkeypatch.setattr(play.subprocess, "Popen", lambda command, **kwargs: FakeProcess(self, command, **kwargs))
        monkeypatch.setattr(play.subprocess, "run", self.run)
        monkeypatch.setattr(play.os, "killpg", self.killpg)
        monkeypatch.setattr(play.os, "getpgid", self.getpgid)
        monkeypatch.setattr(play, "process_start_time", self.start_times.get)
        monkeypatch.setattr(play, "boot_id", lambda: self.boot_id)
        return self

    def run(self, command, **kwargs):
        self.runs.append(command)
        if command == ["systemctl", "--user", "show-environment"]:
            return subprocess.CompletedProcess(command, 0, stdout=self.environment, stderr="")
        if command == ["systemctl", "--user", "is-active", SCOPE]:
            state = "active" if self.scope_active else "inactive"
            return subprocess.CompletedProcess(command, 0 if self.scope_active else 3, stdout=f"{state}\n", stderr="")
        if command == ["systemctl", "--user", "stop", SCOPE]:
            self.scope_active = False
            for proc in self.processes:
                if proc.args[0] == "systemd-run":
                    proc.end(-15)
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")
        if command == [*SCOPE_RUN, "--", "true"]:
            return subprocess.CompletedProcess(command, 0 if self.scopes_work else 1, stdout="", stderr="")
        raise AssertionError(f"unexpected command {command}")

    def killpg(self, pgid: int, sig: int) -> None:
        if pgid not in self.groups:
            raise ProcessLookupError(pgid)
        self.killed.append((pgid, sig))
        self.groups.discard(pgid)
        for proc in self.processes:
            if proc.pid == pgid:
                proc.end(-sig)

    def getpgid(self, pid: int) -> int:
        if pid not in self.groups:
            raise ProcessLookupError(pid)
        return pid

    def end_all(self) -> None:
        for proc in self.processes:
            proc.end(0)


def install_fake_system(monkeypatch) -> FakeSystem:
    """The fake processes and systemd; the server's own environment has no display, and the server
    was started by hand (patch `tracker.systemd.service_unit` to change that)."""
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("XAUTHORITY", raising=False)
    monkeypatch.setattr("tracker.systemd.service_unit", lambda: None)
    return FakeSystem().install(monkeypatch)
