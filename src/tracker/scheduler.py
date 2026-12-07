"""Background jobs of the server: the sync (on the cron schedule and on demand) and the job at
server start (the move of videos into iteration folders and an index build, followed by the sync if
one is overdue).

`SyncRunner` runs one job at a time in a background thread. A sync asked for while the index-only
job runs is queued and runs right after it; a sync asked for while a sync runs is not queued
(`trigger` returns False). A failing job is logged and does not stop later ones. A job holds the
job lock (`tracker.locks.JOB_LOCK`) from its start to its end, a sync queued behind it included;
while another process holds it (`tracker sync` or `tracker index`), the runner is busy as if a job
of its own ran: no job starts, and a sync asked for then is not queued.

The job at server start ends by removing what other versions of the code left in the index folder
(see `tracker.index.remove_other_versions`), after this version's index was built. When another
process holds the job lock at start, the job (and the decision whether a sync is overdue) waits
until it is free, for at most `INDEX_RETRY_LIMIT_S`. When it never got the lock, or the data disk
is not mounted (nothing is built), the clean-up waits for the next start.

A sync that could not reach an ssh source (for example at boot, before the network is up) is
tried again by `scheduler_loop`: after 1, 2, 5, 15 and 30 minutes, then every hour, until a sync
of that source works (see `sync_needs_retry`).

While a run trains, `scheduler_loop` also starts a sync every `[sync] running_interval_minutes`
(0 or absent: off), counted from the end of the last sync, or from a later attempt (see
`SyncRunner.sync_if_training`); a sync that ran while the check waited for the host is enough. It
asks each ssh source's job launcher whether a job runs, with one read-only command on the host
(at most once per interval and source); a source without a launcher counts as training when the
index shows one of its runs as running. A host that cannot be asked (e.g. the VPN is off) is
skipped quietly: no sync, no error in the dashboard, one log line when that starts and one when
it ends. A failed interval sync shows as the source's error like any other; it is retried only
under the rule above (no successful sync since the last scheduled time), else the next interval
tries again.

A sync is the pipeline in `tracker.pipeline` (the same as `tracker sync`). After it the runner
starts `tracker render` as a separate process when rendering is on (`[render] after_sync`). The
render does not hold the one-job lock, so a sync can be started while it runs. When it ends, the
runner builds the index once more so that the new visualizations appear. A sync that ends while a render
runs (a scheduled one, "Sync now" or an interval sync alike) queues one more render instead of
starting it; at most one is queued, and it starts once that render and the index build after it
ended (see `SyncRunner._start_render`).

A stop or restart of the service ends everything in the service's cgroup, a running sync's
`rsync` and `ssh` included. The render is kept out of it: under the service it runs in its own
transient systemd scope (`systemd-run --user --scope`, named `experiment-tracker-render.scope`),
so it survives a stop or restart; a server started by hand starts it in its own session. A
restarted server does not follow a render that outlived the old one, so that render's visualizations are
counted at the next index build; a sync while it runs queues a render that starts once it released
the render lock.
"Restart server" is refused while a render runs (see `tracker.api.serverapi`).

The schedule is a cron expression read in local time. `scheduler_loop` wakes at least once a
minute and compares against the clock, so a clock change (daylight saving time, suspend) does
not shift a run by the time slept.
"""

from __future__ import annotations

import asyncio
import logging
import math
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import IO

from croniter import croniter

from tracker import pipeline, systemd
from tracker.annotations import AnnotationStore
from tracker.config import Settings, SourceCfg
from tracker.index import IndexStore, remove_other_versions
from tracker.indexer import build_index
from tracker.launchers import source_launcher
from tracker.locks import is_locked, job_lock_path, try_lock
from tracker.render_progress import is_render_running, read_progress
from tracker.status import RUNNING
from tracker.sync import CheckFailed, SyncState, ask_job_running, load_sync_states

POLL_S = 60.0
# Waits before the 1st, 2nd, ... retry of a failed sync, counted from the last attempt; the last
# value repeats.
RETRY_DELAYS_S = (60.0, 120.0, 300.0, 900.0, 1800.0, 3600.0)
RENDER_COMMAND = [sys.executable, "-m", "tracker.cli", "render"]
RENDER_LOG = "server-render.log"
RENDER_LOG_MAX_BYTES = 10 * 1024 * 1024  # a larger log is moved to `<name>.1` before the next render
# After a render and at server start: how often and for how long to try to start the index build while
# another job runs.
INDEX_RETRY_S = 5.0
INDEX_RETRY_LIMIT_S = 600.0
# While a render runs: how often to look whether it finished another run (then the index is updated).
RENDER_POLL_S = 5.0
# While `scheduler_loop` waits for `SyncRunner.sync_if_training` in its thread: how often it looks.
CHECK_POLL_S = 0.2

log = logging.getLogger(__name__)


def _rotate_render_log(path: Path) -> None:
    """Move the render log to `<name>.1` (replacing an older one) when it is over RENDER_LOG_MAX_BYTES.
    A failure is logged and ignored: the render then appends to the large log."""
    try:
        if path.stat().st_size > RENDER_LOG_MAX_BYTES:
            os.replace(path, path.with_name(path.name + ".1"))
    except FileNotFoundError:
        pass
    except OSError as err:
        log.warning("could not rotate the render log %s: %s", path, err)


class SyncRunner:
    """One per app (`app.state.sync_runner`). Jobs use the app's stores."""

    def __init__(self, settings: Settings, index: IndexStore, annotations: AnnotationStore, *,
                 clock: Callable[[], float] = time.time, on_job_done: Callable[[], None] | None = None):
        self.settings = settings
        self.index = index
        self.annotations = annotations
        self._clock = clock  # the time now, in unix seconds
        # Called after each finished sync or index job run by `_run` (never by `run_blocking` alone,
        # so `tracker sync` does not use it); the server starts the describer with it.
        self._on_job_done = on_job_done
        self._lock = threading.Lock()  # guards the five fields below
        self._job: str | None = None  # "sync" or "index" from the start of a job until it ends
        self._job_lock: IO | None = None  # the open job lock file while `_job` is set
        self._sync_queued = False  # a sync asked for while the index job runs
        self._thread: threading.Thread | None = None
        self._sync_ended_at: float | None = None  # when the last sync job ended (unix seconds, `clock`)
        self._retries = 0  # retries started since a sync last needed none; only `retry_if_failed` uses it
        # Only `sync_if_training` uses these: when it last asked each source's host whether a job runs
        # (unix seconds), and the sources whose host could not be asked the last time.
        self._checked: dict[str, float] = {}
        self._check_failing: set[str] = set()
        self._render_lock = threading.Lock()  # guards the two fields below
        # From the start of a render after a sync until the index build after it ended (see
        # `_follow_renders`), also while waiting for a render this runner did not start.
        self._render_followed = False
        self._render_queued = False  # one more render is wanted when the followed one ended

    def trigger(self) -> bool:
        """Start sync + index + backup in a background thread. While the index-only job runs, the
        sync is queued to run right after it (True). False while a sync runs, or while another
        process holds the job lock."""
        with self._lock:
            if self._job == "index":
                self._sync_queued = True
                return True
            return self._start(self.run_blocking, "sync")

    def trigger_index(self) -> bool:
        """Start an index build in a background thread; False if a job is already running (also one
        of another process)."""
        with self._lock:
            return self._start(self._index, "index")

    def trigger_startup(self, now: datetime | None = None) -> bool:
        """The job at server start: the move of videos into iteration folders (as in a sync) and an
        index build, then the full sync when a scheduled sync was missed (see `sync_is_overdue`).
        The index build comes first so that the run list is filled (for example after an index of
        another version was deleted) while the sync runs. While another process holds the job lock,
        both wait for it in a background thread (see `_when_free`) and this returns False."""
        if not self._start_startup_index():
            log.info("index build at start waits: another sync or index build is running (a `tracker` command)")
            threading.Thread(target=self._startup_when_free, args=(now,), name="tracker-startup-wait",
                             daemon=True).start()
            return False
        self._sync_if_overdue(now)
        return True

    def _start_startup_index(self) -> bool:
        with self._lock:
            return self._start(self._startup_index, "index")

    def _startup_when_free(self, now: datetime | None) -> None:
        """The job at server start, as soon as no other process holds the job lock (see `_when_free`)."""
        try:
            if self._when_free(self._start_startup_index, "index build at start"):
                self._sync_if_overdue(now)
        except Exception:
            log.exception("index build at start failed")

    def _sync_if_overdue(self, now: datetime | None) -> None:
        """Start the sync (queued behind the index build) when a scheduled one was missed."""
        now = datetime.now() if now is None else now
        if sync_is_overdue(load_sync_states(self.settings), self.settings.sync_cron, now):
            log.info("no sync since the last scheduled time (server was down, or never synced); syncing after"
                     " the index build")
            self.trigger()

    def retry_if_failed(self, now: datetime | None = None) -> bool:
        """Start a sync when the last one failed and its wait is over (see `sync_needs_retry` and
        `RETRY_DELAYS_S`). True when a sync was started. Called by `scheduler_loop` on every poll."""
        now = datetime.now() if now is None else now
        if self.is_running():
            return False
        states = load_sync_states(self.settings)
        if not sync_needs_retry(states, self.settings.sync_cron, now):
            self._retries = 0
            return False
        last_attempt = max(s.last_attempt for s in states if s.kind == "ssh" and s.last_attempt is not None)
        if now.timestamp() - last_attempt < retry_delay_s(self._retries):
            return False
        if not self.trigger():
            return False
        self._retries += 1
        log.info("the last sync failed; trying again (retry %d)", self._retries)
        return True

    def sync_if_training(self, now: datetime | None = None) -> bool:
        """Start a sync when `[sync] running_interval_minutes` passed since the last sync (see
        `_last_sync_s`) and a run of an ssh source trains (see the module doc). True when a sync was
        started. Called by `scheduler_loop` on every poll, outside the event loop: asking a host
        can take a while."""
        interval_min = self.settings.sync_running_interval_min
        if not interval_min or self.is_running():
            return False
        interval_s = interval_min * 60
        now_s = (datetime.now() if now is None else now).timestamp()
        last = self._last_sync_s()
        if last is not None and now_s - last < interval_s:
            return False
        running = {run.source for run in self.index.list_runs() if run.status == RUNNING}
        for src in self.settings.sources:
            if src.kind != "ssh":
                continue
            reason = self._training(src, src.name in running, now_s)
            if reason is None:
                continue
            newer = self._last_sync_s()
            if newer is not None and (last is None or newer > last):
                log.info("%s; not syncing: a sync ran meanwhile", reason)
                return False
            if not self.trigger():
                return False
            log.info("%s; syncing (every %d min while runs train)", reason, interval_min)
            return True
        return False

    def _last_sync_s(self) -> float | None:
        """What the interval of `sync_if_training` counts from: the later of the end of this
        runner's last sync job and the last attempt of an ssh source (unix seconds); None when
        neither is known."""
        times = [state.last_attempt for state in load_sync_states(self.settings)
                 if state.kind == "ssh" and state.last_attempt is not None]
        with self._lock:
            if self._sync_ended_at is not None:
                times.append(self._sync_ended_at)
        return max(times, default=None)

    def _training(self, src: SourceCfg, running_in_index: bool, now_s: float) -> str | None:
        """Why the ssh source `src` needs a sync now ("a job runs on <source>", ...); None when it
        does not, its host was asked less than one interval ago, or its host cannot be asked."""
        interval_min = self.settings.sync_running_interval_min
        in_index = f"the index shows a run of {src.name} as running"
        if source_launcher(src) is None:
            return in_index if running_in_index else None
        if now_s - self._checked.get(src.name, -math.inf) < interval_min * 60:
            return None
        self._checked[src.name] = now_s
        try:
            job_runs = ask_job_running(self.settings, src)
        except CheckFailed as e:
            if src.name not in self._check_failing:
                self._check_failing.add(src.name)
                log.info("cannot ask %s for running jobs: %s; trying again every %d min", src.name, e, interval_min)
            return None
        if src.name in self._check_failing:
            self._check_failing.discard(src.name)
            log.info("can ask %s for running jobs again", src.name)
        if job_runs:
            return f"a job runs on {src.name}"
        return in_index if running_in_index else None

    def is_running(self) -> bool:
        """True while a job runs, this runner's or another process's (it holds the job lock)."""
        with self._lock:
            # Under `_lock`, so that the look at the lock never makes `_start` of this runner fail.
            return self._job is not None or is_locked(job_lock_path(self.settings))

    def wait(self, timeout: float | None = None) -> bool:
        """Wait for the current job (and a sync queued behind it) to end; False if it still runs
        after `timeout` seconds."""
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
        return not self.is_running()

    def run_blocking(self) -> None:
        """The sync pipeline (`tracker.pipeline.sync_and_index`), then the render. Runs in the
        caller's thread and does not take the one-job lock."""
        pipeline.sync_and_index(self.settings, self.index, self.annotations)
        self._start_render()

    def _start_render(self) -> None:
        """Start `tracker render` (see `_launch_render`) and index again when it ends. While a
        render runs (one this runner follows, or one holding the render lock that it did not
        start: left by an earlier server, or started by hand), one more render is queued instead,
        at most one; it starts when that render ended (see `_follow_renders`). Never raises."""
        render = self.settings.render
        if render is None or not render.after_sync:
            return
        with self._render_lock:
            busy = self._render_followed or is_render_running(self.settings)
            if busy:
                self._render_queued = True
                log.info("a render is running; the render after this sync is queued and starts when it ends")
                if self._render_followed:
                    return
            self._render_followed = True
        proc = None if busy else self._launch_render()
        threading.Thread(target=self._follow_renders, args=(proc,), name="tracker-render-wait", daemon=True).start()

    def _follow_renders(self, proc: subprocess.Popen | None) -> None:
        """Follow the render `proc` and build the index after it (see `_index_after`). Then, while a
        render is queued: wait until no job runs and no render holds the render lock, and start it.
        `proc` None: no render to follow (one this runner did not start, or one that could not start)."""
        try:
            while True:
                if proc is not None:
                    self._index_after(proc)
                with self._render_lock:
                    if not self._render_queued:
                        self._render_followed = False
                        return
                while self.is_running() or is_render_running(self.settings):
                    time.sleep(RENDER_POLL_S)
                with self._render_lock:
                    self._render_queued = False
                log.info("starting the queued render")
                proc = self._launch_render()
        except BaseException:
            with self._render_lock:
                self._render_followed = False
            raise

    def _launch_render(self) -> subprocess.Popen | None:
        """Start `tracker render` in its own process; None when it could not start. Under the
        service the process runs in its own systemd scope when scopes work, so that it survives
        a stop of the service."""
        command = RENDER_COMMAND
        if systemd.service_unit() is not None:
            if systemd.scopes_work():
                command = systemd.scope_command(RENDER_COMMAND, unit=systemd.RENDER_SCOPE)
            else:
                log.warning("systemd-run --user --scope does not work; the render runs inside the service,"
                            " so a stop or restart of the service ends it")
        try:
            self.settings.render_logs_dir.mkdir(parents=True, exist_ok=True)
            _rotate_render_log(self.settings.render_logs_dir / RENDER_LOG)
            with (self.settings.render_logs_dir / RENDER_LOG).open("ab") as log_file:
                # Its own session, so that a signal to the server's process group does not reach it.
                # It reads the server's config file through the inherited $TRACKER_CONFIG, which
                # `tracker.cli.main` sets (also in a scope: `systemd-run --scope` runs the command itself).
                proc = subprocess.Popen(command, stdout=log_file, stderr=subprocess.STDOUT,
                                        start_new_session=True)
        except OSError:
            log.exception("could not start the render after the sync")
            return None
        log.info("render started (pid %s); its output is in %s", getattr(proc, "pid", "?"),
                 self.settings.render_logs_dir / RENDER_LOG)
        return proc

    def index_soon(self) -> None:
        """Build the index now, or as soon as the running job ends (in a background thread)."""
        if not self.trigger_index():
            threading.Thread(target=self._index_after, args=(None,), name="tracker-index-wait", daemon=True).start()

    def _index_after(self, proc: subprocess.Popen | None) -> None:
        try:
            if proc is not None:
                self._follow_render(proc)
            self._when_free(self.trigger_index, "index build")
        except Exception:
            log.exception("index build failed")

    def _when_free(self, start: Callable[[], bool], what: str) -> bool:
        """Call `start` (it starts a job, or returns False while another runs) every `INDEX_RETRY_S`
        until it starts one, for at most `INDEX_RETRY_LIMIT_S`. False (logged) when it never did."""
        deadline = time.monotonic() + INDEX_RETRY_LIMIT_S
        while not start():
            if time.monotonic() >= deadline:
                log.warning("%s skipped: another job kept running", what)
                return False
            time.sleep(INDEX_RETRY_S)
        return True

    def _follow_render(self, proc: subprocess.Popen) -> None:
        """Wait for the render to end. Each time it finished another checkpoint or evaluation, the
        index is updated, so that the new visualizations and curves show while the render goes on."""
        started = time.time()
        seen = 0
        while True:
            try:
                code = proc.wait(timeout=RENDER_POLL_S)
                break
            except subprocess.TimeoutExpired:
                progress = read_progress(self.settings)
                finished = progress.done + progress.evaluations_done if progress is not None else 0
                if progress is not None and progress.started_at >= started - 1 and finished > seen:
                    seen = finished
                    self.trigger_index()  # skipped while another job runs; the build at the end covers it
        progress = read_progress(self.settings)
        # Not 0: a checkpoint failed, or the render could not start (e.g. `systemd-run` failed); its
        # output says which.
        level, output = (logging.INFO, "") if code == 0 else (
            logging.WARNING, f"; its output is in {self.settings.render_logs_dir / RENDER_LOG}")
        if progress is not None and progress.started_at >= started - 1:
            evaluated = "" if progress.evaluations_total == 0 else (
                f"; {progress.evaluations_done - progress.evaluations_failed} of {progress.evaluations_total}"
                f" checkpoints evaluated, {progress.evaluations_failed} failed")
            log.log(level, "render ended (exit code %s): %d of %d checkpoints rendered, %d failed, %d visualizations%s%s",
                    code, progress.done - progress.failed, progress.total, progress.failed, progress.visualizations_done,
                    evaluated, output)
        else:
            log.log(level, "render ended (exit code %s)%s", code, output)

    def _index(self) -> dict:
        """Build the index; returns the build's result (see `build_index`)."""
        return build_index(self.settings, self.index, deleted=self.annotations.deleted_run_ids())

    def _startup_index(self) -> None:
        pipeline.move_videos(self.settings)  # not only at a sync: the run page shows the moved videos at once
        if self._index()["unavailable"]:
            log.info("the index of other versions is kept: the data disk is not mounted, so nothing was built")
            return
        remove_other_versions(self.settings.index_dir)  # after the build: see the module docstring

    def _start(self, job: Callable[[], object], name: str) -> bool:
        """Start `job` unless one runs, here or in another process (the job lock is held). The
        caller holds `_lock`."""
        if self._job is not None:
            return False
        lock = try_lock(job_lock_path(self.settings))
        if lock is None:
            return False
        self._job, self._job_lock = name, lock
        try:
            # Daemon: a sync can take long, and must not keep the server from shutting down.
            self._thread = threading.Thread(target=self._run, args=(job, name), name=f"tracker-{name}",
                                            daemon=True)
            self._thread.start()
        except BaseException:
            self._end_job()
            raise
        return True

    def _end_job(self) -> None:
        """Mark the job ended and release the job lock. The caller holds `_lock`."""
        self._job = None
        if self._job_lock is not None:
            self._job_lock.close()
            self._job_lock = None

    def _job_done(self, name: str) -> None:
        """Call `on_job_done`; an exception is logged and goes no further."""
        if self._on_job_done is None:
            return
        try:
            self._on_job_done()
        except Exception:
            log.exception("on_job_done failed after the %s job", name)

    def _run(self, job: Callable[[], object], name: str) -> None:
        try:
            while True:
                try:
                    job()
                except Exception:
                    log.exception("background %s failed", name)
                self._job_done(name)
                with self._lock:
                    if name == "sync":
                        self._sync_ended_at = self._clock()
                    if not self._sync_queued:
                        self._end_job()  # in the same locked step as the check, so no trigger is lost
                        return
                    self._sync_queued = False
                    self._job = name = "sync"
                job = self.run_blocking
        except BaseException:
            with self._lock:
                self._end_job()
                self._sync_queued = False
            raise


def sync_is_overdue(states: list[SyncState], cron: str, now: datetime) -> bool:
    """True when no ssh source was attempted since the last time `cron` matched before `now`
    (e.g. the desktop was off then), or none was ever attempted. False without ssh sources.
    `now` is naive local time, like the schedule."""
    attempts = [state.last_attempt for state in states if state.kind == "ssh"]
    if not attempts:
        return False
    known = [attempt for attempt in attempts if attempt is not None]
    if not known:
        return True
    previous = croniter(cron, now).get_prev(datetime)
    return datetime.fromtimestamp(max(known)) < previous


def sync_needs_retry(states: list[SyncState], cron: str, now: datetime) -> bool:
    """True when the last attempt of some ssh source failed and that source has no successful sync
    since the last time `cron` matched before `now`. A failed "Sync now" after a scheduled sync
    that worked is therefore not retried. `now` is naive local time, like the schedule."""
    previous = croniter(cron, now).get_prev(datetime)
    return any(
        state.kind == "ssh" and state.last_attempt is not None and state.last_error is not None
        and (state.last_success is None or datetime.fromtimestamp(state.last_success) < previous)
        for state in states
    )


def retry_delay_s(retries: int) -> float:
    """Seconds to wait after a failed attempt when `retries` retries were already made."""
    return RETRY_DELAYS_S[min(retries, len(RETRY_DELAYS_S) - 1)]


def next_run_time(cron: str, after: datetime) -> datetime:
    """The first time strictly after `after` that matches `cron`, in the same (naive local) time."""
    return croniter(cron, after).get_next(datetime)


async def _in_daemon_thread(fn: Callable[[], object]) -> None:
    """Call `fn` in a daemon thread and wait for it without holding up the event loop. Unlike
    `asyncio.to_thread`, a call still waiting (e.g. for ssh) does not hold up the server's exit."""
    done = threading.Event()
    errors: list[Exception] = []

    def call() -> None:
        try:
            fn()
        except Exception as e:
            errors.append(e)
        finally:
            done.set()

    threading.Thread(target=call, name="tracker-running-check", daemon=True).start()
    while not done.is_set():
        await asyncio.sleep(CHECK_POLL_S)
    if errors:
        raise errors[0]


async def scheduler_loop(runner: SyncRunner, cron: str) -> None:
    """Trigger a sync at every time matching `cron` (local time), until cancelled. While waiting,
    retry a failed sync (`SyncRunner.retry_if_failed`) and sync while runs train
    (`SyncRunner.sync_if_training`). An error in one of these two steps is logged and the wait goes
    on, so that the scheduled sync still runs."""
    while True:
        try:
            due = next_run_time(cron, datetime.now())
            while (left := (due - datetime.now()).total_seconds()) > 0:
                await asyncio.sleep(min(left, POLL_S))
                try:
                    runner.retry_if_failed()
                except Exception:
                    log.exception("retry of a failed sync: check failed")
                if not runner.settings.sync_running_interval_min:
                    continue  # off: no thread for the check
                try:
                    await _in_daemon_thread(runner.sync_if_training)
                except Exception:
                    log.exception("sync while runs train: check failed")
            if not runner.trigger():
                log.info("scheduled sync at %s skipped: a sync is already running (the service's, or a"
                         " `tracker` command's)", due)
        except Exception:  # not CancelledError: that ends the loop
            log.exception("sync scheduler failed; trying again")
            await asyncio.sleep(POLL_S)

