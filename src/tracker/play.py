"""Run policy: play a run's checkpoint with the lab's own play script, in a window on the desktop.

What is played is built only from the index, the run's files and `config.toml`: a request's run ID
and checkpoint name are checked against the index and the run folder, and nothing else of the
request reaches the command line. The task and training overrides are found as for a render
(`tracker.render.train_setup`, then `[render] drop_overrides` and the task hook's replayed config
keys); the lab, its Python and its extra
environment come from `[render]`; the script, `num_envs` and extra arguments from `[play]`. A run
whose task has a hook that plays the task itself (`PLAYS_ITSELF`, see `tracker.profiles.hooks`) is
played by that hook instead of the lab's play script, with `[play] num_envs` only.

One playback at a time; a render may run at the same time. The lab's play script uses the
checkpoint's folder as its log folder and may write there, so the playback gets a folder of links
(`<state_dir>/play_runs/<run>/`, made anew at every start) and the checkpoint path points into it:
it has a real folder for each folder of the run folder and a link for each file, so new files land
there, not in the run folder. The played checkpoint itself is copied, not linked, so that a sync
replacing a training run's latest checkpoint does not take it away while the simulator starts.
Only a file the playback writes over by a name the run folder already has (e.g. `play_debug.npz`
from `--log`, in a run that has one) is written through its link into the run folder. The
playback's output goes to `<state_dir>/play_logs/<run>.log`, overwritten per start (`<run>` is the
run ID with "/" as "__").

Under the service the playback runs in its own systemd scope (`experiment-tracker-play.scope`):
it survives a restart of the service, and `systemctl --user stop experiment-tracker-play.scope`
ends it. A server started by hand starts it in its own session and stops it by killing its
process group. What the status needs after a server restart is kept in `<state_dir>/play.json`;
that group counts as the playback only while its leader has the recorded pid, start time and boot
ID, so a reused pid is never taken for it (nor killed).
Only the server process that started a playback learns its exit code, and with it the `error`. A
playback that ended while no server followed it gets its end recorded once, when a status or start
finds it gone; systemd is asked without holding the player's lock. A process that outlives the play
script keeps the scope active although the playback ended; the next start stops that scope first.

The display is looked up at every check and start (`tracker.desktop.display_environment`): from the
user's systemd manager, not from the server's own environment (the fallback), since after a reboot
the service starts before the desktop login.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from tracker import systemd
from tracker.adapters import RunFormatAdapter, checkpoint_files, kept_checkpoints
from tracker.annotations import AnnotationStore
from tracker.config import Settings
from tracker.desktop import NO_DISPLAY, display_environment
from tracker.files import write_json
from tracker.index import IndexStore
from tracker.profiles.base import split_overrides
from tracker.models import RunRecord
from tracker.render import log_tail, replayed_overrides, task_variants, train_setup
from tracker.render_manifest import read_manifest
from tracker.visualizations import IMAGE, checkpoint_dir, difference_warning, kind_of

STATE_FILE = "play.json"
PROC = Path("/proc")
BOOT_ID_FILE = PROC / "sys/kernel/random/boot_id"
STAT_START_TIME = 22  # field of `/proc/<pid>/stat`: when the process started, in clock ticks after boot
SYSTEMCTL_TIMEOUT_S = 10.0
STOP_TIMEOUT_S = 60.0  # `systemctl stop` returns once the scope's processes have ended
STOP_WAIT_S = 5.0  # how long a stop waits for a killed process group to go
STOP_POLL_S = 0.05
# Exit codes of a playback stopped from outside (`systemctl stop`, Ctrl-C): no error.
STOPPED_CODES = frozenset({-signal.SIGTERM, -signal.SIGINT})

SWITCHED_OFF = "Run policy is switched off ([play] in config.toml)."
NEEDS_RENDER = "Run policy needs the [render] section of config.toml (where the lab is)."
NO_CHECKPOINT = "This run has no checkpoint on this computer."
NO_SUCH_CHECKPOINT = "This run has no such checkpoint on this computer."
NO_TASK = "No training command is known for this run."
BUSY = "A policy is already playing: {run_id}. Stop it first."
LEFTOVER = ("Processes of an earlier playback still run and do not stop: "
            "systemctl --user stop {unit}.scope.")

log = logging.getLogger(__name__)


class UnknownRun(Exception):
    """The run ID is not in the index."""


class PlayRefused(Exception):
    """The playback cannot start; the message says why, in the dashboard's words."""


def disabled_reason(settings: Settings) -> str | None:
    """Why "Run policy" is off for the whole dashboard; None when it is on."""
    if settings.play is None:
        return SWITCHED_OFF
    if settings.render is None:
        return NEEDS_RENDER
    return None


def _file_name(run_id: str) -> str:
    return run_id.replace("/", "__")


def links_dir(settings: Settings, run_id: str) -> Path:
    return settings.play_runs_dir / _file_name(run_id)


def log_path(settings: Settings, run_id: str) -> Path:
    return settings.play_logs_dir / f"{_file_name(run_id)}.log"


def termination_differences(settings: Settings, run_id: str, checkpoint: str) -> dict | None:
    """What the last render of `checkpoint` recorded about termination terms that differ from the
    run's training (`{"only_in_playback": [...], "only_in_run": [...]}`, see
    `tracker.render_manifest`); None without a render of it or without a record. Only the
    checkpoint's iteration folder is read (see `tracker.visualizations`)."""
    folder = checkpoint_dir(settings, run_id, checkpoint)
    entries = [entry for entry in (read_manifest(folder) if folder is not None else {}).values()
               if entry.get("checkpoint") == checkpoint]
    if not entries:
        return None
    differences = max(entries, key=lambda entry: str(entry.get("rendered_at") or "")).get("termination_differences")
    return differences if isinstance(differences, dict) else None


def _checkpoints(run_dir: Path, adapter: RunFormatAdapter) -> dict[str, str]:
    """The run's checkpoint files by name, with their path relative to the run folder (the adapter's
    `checkpoint_glob` may name a subfolder)."""
    return {path.name: path.relative_to(run_dir).as_posix() for path in checkpoint_files(run_dir, adapter)}


def _link_tree(source: Path, target: Path) -> None:
    """Make `target` with a real folder for each folder of `source` (recursively) and a link for
    each other entry (files, and links, which are not followed)."""
    target.mkdir()
    with os.scandir(source) as entries:
        for entry in sorted(entries, key=lambda entry: entry.name):
            if entry.is_dir(follow_symlinks=False):
                _link_tree(Path(entry.path), target / entry.name)
            else:
                (target / entry.name).symlink_to(entry.path)


def _link_run_folder(run_dir: Path, links: Path, checkpoint: str) -> None:
    """Make `links` anew as a folder of links to `run_dir` (see `_link_tree`), with a copy of the
    file `checkpoint` (a path relative to `run_dir`) instead of its link: a sync may replace a
    training run's latest checkpoint while the simulator starts. The old folder holds only folders,
    links, that copy and what a playback wrote there; removing it does not follow the links."""
    if links.is_symlink() or links.is_file():
        links.unlink()
    elif links.exists():
        shutil.rmtree(links)
    links.parent.mkdir(parents=True, exist_ok=True)
    _link_tree(run_dir, links)
    (links / checkpoint).unlink()
    shutil.copy2(run_dir / checkpoint, links / checkpoint)


def _scope_active() -> bool:
    try:
        result = subprocess.run(["systemctl", "--user", "is-active", f"{systemd.PLAY_SCOPE}.scope"],
                                capture_output=True, text=True, timeout=SYSTEMCTL_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def process_start_time(pid: int) -> str | None:
    """When the process `pid` started (`/proc/<pid>/stat`); None when it is gone."""
    try:
        stat = (PROC / str(pid) / "stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    fields = stat.rpartition(")")[2].split()  # after the command name, which may hold spaces; from field 3
    return fields[STAT_START_TIME - 3] if len(fields) > STAT_START_TIME - 3 else None


def boot_id() -> str | None:
    """This boot's ID; None when it cannot be read."""
    try:
        return BOOT_ID_FILE.read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def _group_alive(state: dict) -> bool:
    """Whether the process group the playback of `state` started as is still there: a group led by
    the recorded pid, whose leader started at the recorded time in this boot."""
    pid, started, boot = state.get("pid"), state.get("pid_start"), state.get("boot_id")
    if not isinstance(pid, int) or isinstance(pid, bool) or started is None or boot is None:
        return False
    try:
        if os.getpgid(pid) != pid:
            return False
    except OSError:
        return False
    return boot_id() == boot and process_start_time(pid) == started


def _stop_scope() -> None:
    """`systemctl --user stop` the playback's scope; returns once its processes ended. Never raises."""
    try:
        subprocess.run(["systemctl", "--user", "stop", f"{systemd.PLAY_SCOPE}.scope"], capture_output=True,
                       text=True, timeout=STOP_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError):
        log.exception("could not stop %s.scope", systemd.PLAY_SCOPE)


def _end(pid: int, in_scope: bool) -> None:
    """Stop a playback: its scope, else its process group. Never raises."""
    if in_scope:
        _stop_scope()
        return
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except OSError:
        log.exception("could not stop the playback (process group %s)", pid)


@dataclass(frozen=True)
class _Prepared:
    """A run's playback as far as it could be worked out; `reason` says why it cannot start."""

    run_dir: Path | None
    checkpoint: str | None  # the checkpoint's file name
    checkpoint_path: str | None  # the checkpoint's path relative to `run_dir`
    num_envs: int | None
    task: str | None
    overrides: tuple[str, ...]
    display: dict[str, str]
    reason: str | None


class Player:
    """One per app (`app.state.player`)."""

    def __init__(self, settings: Settings, index: IndexStore, annotations: AnnotationStore):
        self.settings = settings
        self.index = index
        self.annotations = annotations
        self._start_lock = threading.Lock()  # one start at a time; status and stop do not wait for it
        self._lock = threading.RLock()  # guards the fields below and the state file
        self._proc: subprocess.Popen | None = None  # the playback this server started, until it ended
        self._stopped = False  # a stop of `_proc` was asked for: its exit code is no error
        self._state_file = settings.state_dir / STATE_FILE

    def close(self) -> None:
        """Stop following the playback (at server shutdown); it keeps running."""
        with self._lock:
            self._proc = None

    def status(self) -> dict:
        """The running playback, else the last one (`running` false); `enabled` and `reason` as in
        `disabled_reason`. `error` holds the last lines of the log when the last playback ended
        with an error."""
        state, running = self._current()
        return self._status(state, running)

    def check(self, run_id: str, checkpoint: str | None) -> dict:
        """Whether the run can be played (`reason` when not), which checkpoint (`checkpoint` None:
        the newest) with how many envs, and the `warning` the last render of that checkpoint
        gives. Raises UnknownRun."""
        prepared = self._prepare(run_id, checkpoint)
        warning = None
        if prepared.checkpoint is not None:
            warning = difference_warning(termination_differences(self.settings, run_id, prepared.checkpoint))
        return {"available": prepared.reason is None, "reason": prepared.reason, "checkpoint": prepared.checkpoint,
                "num_envs": prepared.num_envs, "warning": warning}

    def start(self, run_id: str, checkpoint: str | None) -> dict:
        """Start playing the run's checkpoint (None: the newest). Returns the status. Raises
        UnknownRun, and PlayRefused when it cannot start."""
        # The slow lookups (job files, the display, the scope check) are made before the lock is
        # taken, so that status requests do not wait for them.
        prepared = self._prepare(run_id, checkpoint)
        if prepared.reason is not None:
            raise PlayRefused(prepared.reason)
        render, play = self.settings.render, self.settings.play  # both set: see `disabled_reason`
        links = links_dir(self.settings, run_id)
        command = self.settings.profile.run_policy_command(render.python, render.lab_dir / play.script, prepared.task,
                                     links / prepared.checkpoint_path, prepared.num_envs, play.args,
                                     prepared.overrides)
        in_scope = False
        if systemd.service_unit() is not None:
            if systemd.scopes_work():
                command, in_scope = systemd.scope_command(command, unit=systemd.PLAY_SCOPE), True
            else:
                log.warning("systemd-run --user --scope does not work; the playback runs inside the service,"
                            " so a stop or restart of the service ends it")
        output = log_path(self.settings, run_id)
        # One start at a time, so that no playback starts between the checks below and this start.
        # Status requests do not wait for the checks (which ask systemd), only for the start itself.
        with self._start_lock:
            busy = self._busy_reason()  # again: another start may have come first
            if busy is not None:
                raise PlayRefused(busy)
            if in_scope and _scope_active():  # nothing plays, yet the scope of an earlier playback is there
                self._stop_leftover_scope()
            with self._lock:
                try:
                    _link_run_folder(prepared.run_dir, links, prepared.checkpoint_path)
                    output.parent.mkdir(parents=True, exist_ok=True)
                    with output.open("wb") as log_file:
                        # Its own session, so that a stop by hand reaches the simulator's processes too.
                        proc = subprocess.Popen(command, cwd=render.lab_dir,
                                                env={**os.environ, **prepared.display, **render.env},
                                                stdout=log_file, stderr=subprocess.STDOUT, start_new_session=True)
                except OSError as e:
                    raise PlayRefused(f"Could not start the play script: {e}") from e
                state = {"run_id": run_id, "checkpoint": prepared.checkpoint, "num_envs": prepared.num_envs,
                         "started_at": time.time(), "pid": proc.pid, "pid_start": process_start_time(proc.pid),
                         "boot_id": boot_id(), "in_scope": in_scope, "ended_at": None, "error": None}
                try:
                    self._write_state(state)
                except OSError as e:
                    _end(proc.pid, in_scope)
                    raise PlayRefused(f"Could not record the playback in {self._state_file}: {e}") from e
                self._proc, self._stopped = proc, False
                threading.Thread(target=self._follow, args=(proc,), name="tracker-play-wait", daemon=True).start()
                log.info("playback of %s (%s) started (pid %s); its output is in %s", run_id, prepared.checkpoint,
                         proc.pid, output)
                return self._status(state, True)

    def stop(self) -> dict:
        """Stop the playback, if one runs. Returns the status."""
        with self._lock:
            self._reap()
            state = self._read_state()
            if state is None or not self._is_running(state):
                return self._status(state, False)
            proc = self._proc
            if proc is not None:
                self._stopped = True
            pid, in_scope, recorded = state["pid"], bool(state.get("in_scope")), state
        _end(pid, in_scope)  # outside the lock: `systemctl stop` waits for the processes to end
        if proc is not None:
            try:
                proc.wait(timeout=STOP_WAIT_S)
            except subprocess.TimeoutExpired:
                pass
        else:
            deadline = time.monotonic() + STOP_WAIT_S
            while (_scope_active() if in_scope else _group_alive(recorded)) and time.monotonic() < deadline:
                time.sleep(STOP_POLL_S)
        with self._lock:
            self._reap()
            state = self._read_state()
            if (proc is None and state is not None and state.get("pid") == pid and state.get("ended_at") is None
                    and not self._is_running(state)):
                state = {**state, "ended_at": time.time(), "error": None}
                self._write_state(state)
            return self._status(state, state is not None and self._is_running(state))

    def _prepare(self, run_id: str, checkpoint: str | None) -> _Prepared:
        """Takes `_lock` only for the check whether a playback runs. Once a reason is known, the
        later lookups are skipped."""
        record = self.index.get_run(run_id)
        if record is None:
            raise UnknownRun(run_id)
        reason = disabled_reason(self.settings)
        if reason is not None:
            return _Prepared(None, None, None, None, None, (), {}, reason)
        render = self.settings.render  # set: see `disabled_reason`
        src = next((src for src in self.settings.sources if src.name == record.source), None)
        run_dir, checkpoints, latest = None, {}, None
        if src is not None:  # None: the source was removed from config.toml
            run_dir = self.settings.run_dir(src, record.experiment, record.dir_name)
            adapter = src.run_format
            checkpoints = _checkpoints(run_dir, adapter)
            kept = kept_checkpoints(run_dir, adapter, 0)  # 0: the latest only
            latest = kept[-1].name if kept else None
        if checkpoint is None:
            name = latest
            reason = NO_CHECKPOINT if name is None else None
        else:  # only a name the run folder has: no path, no other file
            name = checkpoint if checkpoint in checkpoints else None
            reason = NO_SUCH_CHECKPOINT if name is None else None
        setup, display = None, {}
        if reason is None:  # then `src` is set: it has a checkpoint
            setup = train_setup(self.settings, self.index, record, self.annotations.deleted_run_ids())
            reason = NO_TASK if setup is None else None
        if reason is None:
            display = display_environment()
            reason = NO_DISPLAY if "DISPLAY" not in display else None
        if reason is None:
            reason = self._busy_reason()
        task = setup[0] if setup is not None else None
        overrides: tuple[str, ...] = ()
        if setup is not None:
            overrides = replayed_overrides(self.settings, self.index, record.run_id, setup[0],
                                           split_overrides(setup[1], render.drop_overrides)[0])
        return _Prepared(run_dir=run_dir, checkpoint=name, checkpoint_path=checkpoints.get(name),
                         num_envs=self._num_envs(record, task), task=task, overrides=overrides, display=display,
                         reason=reason)

    def _busy_reason(self) -> str | None:
        """The reason a start is refused while a playback runs; None when none runs."""
        state, running = self._current()
        return BUSY.format(run_id=state["run_id"]) if running else None

    def _current(self) -> tuple[dict | None, bool]:
        """The recorded playback and whether it runs. systemd is asked without holding `_lock`. A
        playback found ended that this server did not follow gets its `ended_at` recorded (once:
        later calls do not ask again)."""
        with self._lock:
            self._reap()
            state = self._read_state()
            running = self._known_running(state)
        if running is not None:
            return state, running
        running = _scope_active() if state.get("in_scope") else _group_alive(state)
        with self._lock:
            self._reap()
            if self._read_state() != state:  # a start, stop or end came meanwhile: look again
                return self._current()
            if running:
                return state, True
            state = {**state, "ended_at": time.time(), "error": None}
            try:
                self._write_state(state)
            except OSError:
                log.exception("could not record the end of the playback in %s", self._state_file)
            return state, False

    def _stop_leftover_scope(self) -> None:
        """Stop the scope an earlier playback left (a process outlived its play script), and wait
        for it to be gone, at most `STOP_WAIT_S` after the stop. Raises PlayRefused when it stays."""
        log.warning("%s.scope is still active, though no playback is recorded as running; stopping it",
                    systemd.PLAY_SCOPE)
        _stop_scope()
        deadline = time.monotonic() + STOP_WAIT_S
        while _scope_active():
            if time.monotonic() >= deadline:
                raise PlayRefused(LEFTOVER.format(unit=systemd.PLAY_SCOPE))
            time.sleep(STOP_POLL_S)

    def _num_envs(self, record: RunRecord, task: str | None) -> int:
        """`[play] num_envs`, or the number of video variants the task's hook names for the run (one
        per behavior mode, say; an image variant is not played) when that is larger; `[play] num_envs`
        when the task is not known, has no hook, or its hook fails. `[play]` is set."""
        play = self.settings.play
        if task is None:
            return play.num_envs
        try:
            _, variants = task_variants(self.settings, self.index, record.run_id, task)
        except ValueError:
            return play.num_envs
        return max(play.num_envs, sum(kind_of(variant) != IMAGE for variant in variants))

    def _status(self, state: dict | None, running: bool) -> dict:
        reason = disabled_reason(self.settings)
        last = state or {}
        return {"enabled": reason is None, "reason": reason, "running": running,
                "run_id": last.get("run_id"), "checkpoint": last.get("checkpoint"), "num_envs": last.get("num_envs"),
                "started_at": last.get("started_at"), "ended_at": None if running else last.get("ended_at"),
                "error": None if running else last.get("error")}

    def _is_running(self, state: dict) -> bool:
        """The caller holds `_lock` and has called `_reap`."""
        running = self._known_running(state)
        if running is not None:
            return running
        return _scope_active() if state.get("in_scope") else _group_alive(state)

    def _known_running(self, state: dict | None) -> bool | None:
        """Whether the playback of `state` runs, when that is known without asking systemd or
        `/proc`: not when it was not recorded as ended and this server does not follow it (None).
        The caller holds `_lock` and has called `_reap`."""
        if state is None or state.get("ended_at") is not None:
            return False
        if self._proc is not None and self._proc.pid == state.get("pid"):
            return True
        return None

    def _reap(self) -> None:
        """Record the end of the followed playback if it ended."""
        proc = self._proc
        if proc is not None and proc.poll() is not None:
            self._finish(proc, proc.returncode)

    def _follow(self, proc: subprocess.Popen) -> None:
        try:
            code = proc.wait()
            self._finish(proc, code)
        except Exception:
            log.exception("following the playback failed")

    def _finish(self, proc: subprocess.Popen, code: int) -> None:
        """Record that the playback `proc` ended with `code`, once."""
        with self._lock:
            if self._proc is not proc:
                return
            self._proc = None
            state = self._read_state()
            if state is None or state.get("pid") != proc.pid:
                return
            error = None
            if code != 0 and not self._stopped and code not in STOPPED_CODES:
                error = (log_tail(log_path(self.settings, state["run_id"]))
                         or f"The play script exited with code {code}.")
                log.warning("playback of %s ended with exit code %s", state["run_id"], code)
            try:
                self._write_state({**state, "ended_at": time.time(), "error": error})
            except OSError:
                log.exception("could not record the end of the playback in %s", self._state_file)

    def _read_state(self) -> dict | None:
        try:
            state = json.loads(self._state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return state if isinstance(state, dict) and isinstance(state.get("run_id"), str) else None

    def _write_state(self, state: dict) -> None:
        write_json(self._state_file, state)
