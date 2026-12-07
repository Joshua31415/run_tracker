import asyncio
import stat
import subprocess
import threading
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from testlab import PROFILE

from tracker import indexer
from tracker.annotations import AnnotationStore
from tracker.api.app import create_app
from tracker.config import SourceCfg
from tracker.index import IndexStore
from tracker.models import RunRecord
from tracker.scheduler import (
    SyncRunner,
    next_run_time,
    retry_delay_s,
    scheduler_loop,
    sync_is_overdue,
    sync_needs_retry,
)
from tracker.sync import SyncState, load_sync_states

TEST_HOSTS = ["testserver"]  # TestClient's default Host header

RID = "fx/g1_push/2026-10-09_13-32-35"


@pytest.fixture
def runner(settings):
    index = IndexStore(settings.index_dir)
    annotations = AnnotationStore(settings.annotations_db, settings.backups_dir)
    yield SyncRunner(settings, index, annotations)
    index.close()
    annotations.close()


def test_next_run_time():
    assert next_run_time("0 7 * * *", datetime(2026, 11, 18, 6, 0)) == datetime(2026, 11, 18, 7, 0)
    assert next_run_time("0 7 * * *", datetime(2026, 11, 18, 7, 0)) == datetime(2026, 11, 19, 7, 0)
    assert next_run_time("0 */6 * * *", datetime(2026, 11, 18, 7, 0)) == datetime(2026, 11, 18, 12, 0)


def test_run_blocking_indexes_and_backs_up(settings, runner):
    runner.run_blocking()
    assert runner.index.get_run(RID) is not None
    assert list(settings.backups_dir.glob("annotations-*.db"))
    assert runner.annotations.backup_if_changed() is None  # the backup holds the current content


@pytest.mark.parametrize("broken", ["tracker.pipeline.sync_all", "tracker.pipeline.build_index"])
def test_run_blocking_backs_up_even_when_sync_or_index_fails(settings, runner, monkeypatch, broken):
    def fail(*args, **kwargs):
        raise RuntimeError("broke")

    monkeypatch.setattr(broken, fail)
    with pytest.raises(RuntimeError, match="broke"):
        runner.run_blocking()
    assert list(settings.backups_dir.glob("annotations-*.db"))


def test_failing_sync_does_not_kill_the_runner(runner, monkeypatch, caplog):
    def broken(settings, **kwargs):
        raise RuntimeError("sync broke")

    monkeypatch.setattr("tracker.pipeline.sync_all", broken)
    assert runner.trigger()
    assert runner.wait(10) and not runner.is_running()
    assert "sync broke" in caplog.text
    monkeypatch.setattr("tracker.pipeline.sync_all", lambda settings, **kwargs: [])
    assert runner.trigger()
    assert runner.wait(10)
    assert runner.index.get_run(RID) is not None


def test_only_one_job_at_a_time(runner, monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(SyncRunner, "run_blocking", lambda self: release.wait(10))
    try:
        assert runner.trigger()
        assert runner.is_running()
        assert not runner.trigger_index() and not runner.trigger()  # a running sync is not queued again
    finally:
        release.set()
    assert runner.wait(10) and not runner.is_running()


def test_sync_asked_for_during_the_index_job_runs_right_after_it(settings, runner, monkeypatch):
    release = threading.Event()
    calls = []

    def blocked_index(*args, **kwargs):
        calls.append("index")
        release.wait(10)
        return {}

    monkeypatch.setattr("tracker.scheduler.build_index", blocked_index)
    monkeypatch.setattr("tracker.pipeline.build_index", blocked_index)
    try:
        assert runner.trigger_index()  # the index build at server start
        assert runner.is_running()
        assert not runner.trigger_index()
        assert runner.trigger() and runner.trigger()  # queued once, not dropped
    finally:
        release.set()
    assert runner.wait(10) and not runner.is_running()
    assert calls == ["index", "index"]  # the startup index, then the queued sync's index
    [state] = load_sync_states(settings)
    assert state.last_attempt is not None  # the queued sync ran
    assert list(settings.backups_dir.glob("annotations-*.db"))


def test_sync_queued_behind_the_index_job_is_not_queued_twice(runner, monkeypatch):
    index_release, sync_release = threading.Event(), threading.Event()
    syncs = []
    monkeypatch.setattr("tracker.scheduler.build_index", lambda *a, **k: index_release.wait(10))
    monkeypatch.setattr(SyncRunner, "run_blocking", lambda self: syncs.append(1) or sync_release.wait(10))
    try:
        assert runner.trigger_index() and runner.trigger()
        index_release.set()
        for _ in range(500):  # until the queued sync has started
            if syncs:
                break
            threading.Event().wait(0.01)
        assert syncs and runner.is_running()
        assert not runner.trigger() and not runner.trigger_index()  # now a sync runs: 409
    finally:
        index_release.set()
        sync_release.set()
    assert runner.wait(10) and syncs == [1]


def test_queued_sync_runs_after_a_failing_index_job(runner, monkeypatch):
    synced = threading.Event()
    release = threading.Event()

    def broken_index(*args, **kwargs):
        release.wait(10)
        raise RuntimeError("index broke")

    monkeypatch.setattr(SyncRunner, "_index", lambda self: broken_index())
    monkeypatch.setattr(SyncRunner, "run_blocking", lambda self: synced.set())
    try:
        assert runner.trigger_index() and runner.trigger()
    finally:
        release.set()
    assert runner.wait(10) and synced.is_set()


def test_concurrent_triggers_start_one_job(runner, monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(SyncRunner, "run_blocking", lambda self: release.wait(10))
    results = []
    threads = [threading.Thread(target=lambda: results.append(runner.trigger())) for _ in range(8)]
    try:
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    finally:
        release.set()
    assert runner.wait(10)
    assert sorted(results) == [False] * 7 + [True]


INTERVAL_ON = SimpleNamespace(sync_running_interval_min=10)  # what `scheduler_loop` reads of a runner's settings


def test_scheduler_loop_triggers_when_due(monkeypatch):
    seen = []

    class Runner:
        settings = INTERVAL_ON

        def __init__(self):
            self.triggers = 0

        def trigger(self):
            self.triggers += 1
            return True

        def retry_if_failed(self):
            return False

        def sync_if_training(self):
            return False

    monkeypatch.setattr("tracker.scheduler.next_run_time",
                        lambda cron, after: seen.append(cron) or after + timedelta(milliseconds=20))
    runner = Runner()

    async def main():
        task = asyncio.create_task(scheduler_loop(runner, "0 7 * * *"))
        for _ in range(200):
            if runner.triggers >= 2:
                break
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(main())
    assert runner.triggers >= 2 and set(seen) == {"0 7 * * *"}


def test_scheduler_loop_survives_an_error(monkeypatch, caplog):
    class Runner:
        settings = INTERVAL_ON

        def __init__(self):
            self.triggers = 0

        def trigger(self):
            self.triggers += 1
            if self.triggers == 1:
                raise RuntimeError("trigger broke")
            return True

        def retry_if_failed(self):
            return False

        def sync_if_training(self):
            return False

    monkeypatch.setattr("tracker.scheduler.POLL_S", 0.01)
    monkeypatch.setattr("tracker.scheduler.next_run_time", lambda cron, after: after + timedelta(milliseconds=5))
    runner = Runner()

    async def main():
        task = asyncio.create_task(scheduler_loop(runner, "0 7 * * *"))
        for _ in range(300):
            if runner.triggers >= 2:
                break
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):  # cancelling still ends the loop
            await task

    asyncio.run(main())
    assert runner.triggers >= 2 and "trigger broke" in caplog.text


def test_scheduler_loop_checks_for_a_retry_while_waiting(monkeypatch):
    class Runner:
        settings = INTERVAL_ON

        retry_checks = 0

        def trigger(self):
            return True

        def retry_if_failed(self):
            self.retry_checks += 1
            return False

        def sync_if_training(self):
            return False

    monkeypatch.setattr("tracker.scheduler.POLL_S", 0.01)
    monkeypatch.setattr("tracker.scheduler.next_run_time", lambda cron, after: after + timedelta(hours=1))
    runner = Runner()

    async def main():
        task = asyncio.create_task(scheduler_loop(runner, "0 7 * * *"))
        for _ in range(300):
            if runner.retry_checks >= 3:
                break
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(main())
    assert runner.retry_checks >= 3


@pytest.mark.parametrize("broken", ["retry_if_failed", "sync_if_training"])
def test_a_failing_poll_step_does_not_block_the_scheduled_sync(monkeypatch, caplog, broken):
    # e.g. `index.list_runs()` raising on a broken index at every poll
    class Runner:
        settings = SimpleNamespace(sync_running_interval_min=10)

        def __init__(self):
            self.triggers = self.calls = 0

        def trigger(self):
            self.triggers += 1
            return True

        def retry_if_failed(self):
            return self.step("retry_if_failed")

        def sync_if_training(self):
            return self.step("sync_if_training")

        def step(self, name):
            if name != broken:
                return False
            self.calls += 1
            raise RuntimeError("index broke")

    monkeypatch.setattr("tracker.scheduler.POLL_S", 0.01)
    monkeypatch.setattr("tracker.scheduler.next_run_time", lambda cron, after: after + timedelta(milliseconds=100))
    runner = Runner()

    async def main():
        task = asyncio.create_task(scheduler_loop(runner, "0 7 * * *"))
        for _ in range(300):
            if runner.triggers >= 2:
                break
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(main())
    assert runner.triggers >= 2 and runner.calls >= 2  # the polls went on and the due time came
    logged = [r for r in caplog.records if "index broke" in (r.exc_text or "")]
    assert len(logged) in (runner.calls, runner.calls - 1)  # once per poll (the last may be cut off by the cancel)


def failed_state(last_attempt, last_success=None, source="cl", kind="ssh"):
    return SyncState(source=source, kind=kind, last_attempt=last_attempt, last_success=last_success,
                     last_error="ssh: connect to host h: Network is unreachable")


def test_sync_needs_retry():
    cron, now = "0 7 * * *", datetime(2026, 11, 19, 9, 0)  # last scheduled time: today 07:00
    yesterday = ts(2026, 11, 18, 7, 0)
    assert sync_needs_retry([failed_state(ts(2026, 11, 19, 8, 59))], cron, now)  # never succeeded
    assert sync_needs_retry([failed_state(ts(2026, 11, 19, 8, 59), last_success=yesterday)], cron, now)
    # the scheduled sync worked and a later "Sync now" failed: nothing was missed
    assert not sync_needs_retry([failed_state(ts(2026, 11, 19, 8, 0), last_success=ts(2026, 11, 19, 7, 0, 5))],
                                cron, now)
    # the last attempt worked, or there was none (the startup job handles that)
    ok = SyncState(source="cl", kind="ssh", last_attempt=yesterday, last_success=yesterday, last_error=None)
    assert not sync_needs_retry([ok], cron, now) and not sync_needs_retry([ssh_state(None)], cron, now)
    # one failed ssh source is enough; local sources do not count
    assert sync_needs_retry([replace(ok, source="b"), failed_state(ts(2026, 11, 19, 8, 59))], cron, now)
    assert not sync_needs_retry([failed_state(ts(2026, 11, 19, 8, 59), kind="local")], cron, now)
    assert not sync_needs_retry([], cron, now)


def test_retry_delay_grows_to_an_hour():
    delays = [retry_delay_s(n) for n in range(8)]
    assert delays[0] == 60 and delays == sorted(delays) and delays[-2:] == [3600, 3600]


def fail_all_ssh(runner, at: datetime):
    """What a sync that cannot reach the host leaves in sync_state.json."""
    import json
    states = {s.name: {"last_attempt": at.timestamp(), "last_success": None, "last_error": "unreachable"}
              for s in runner.settings.sources if s.kind == "ssh"}
    runner.settings.index_dir.mkdir(parents=True, exist_ok=True)
    (runner.settings.index_dir / "sync_state.json").write_text(json.dumps(states))


def test_runner_retries_a_failed_sync_with_growing_waits(settings, runner, monkeypatch):
    src = SourceCfg(name="cl", kind="ssh", adapter="rslrl", host="h", runs_path="/remote/runs",
                    skip=())
    runner.settings = settings = replace(settings, sources=(*settings.sources, src))
    synced = []
    monkeypatch.setattr("tracker.pipeline.sync_all", lambda s, **kw: synced.append(s) or [])
    failed_at = datetime(2026, 11, 19, 9, 0)
    fail_all_ssh(runner, failed_at)

    assert not runner.retry_if_failed(failed_at + timedelta(seconds=30))  # too early
    assert runner.retry_if_failed(failed_at + timedelta(seconds=61)) and runner.wait(10)
    assert len(synced) == 1
    # the retry failed too (the fake sync leaves the state as it was): the next wait is longer
    assert not runner.retry_if_failed(failed_at + timedelta(seconds=90))
    assert runner.retry_if_failed(failed_at + timedelta(seconds=121)) and runner.wait(10)
    assert len(synced) == 2


def test_runner_does_not_retry_after_a_successful_sync(settings, runner, monkeypatch):
    synced = []
    monkeypatch.setattr("tracker.pipeline.sync_all", lambda s, **kw: synced.append(s) or [])
    assert not runner.retry_if_failed(datetime(2026, 11, 19, 9, 0))  # one local source, never synced
    assert synced == []


def job_lock(settings):
    return settings.state_dir / "job.lock"


def test_runner_holds_the_job_lock_while_a_job_runs(settings, runner, monkeypatch):
    from tracker.locks import is_locked
    inside, release = threading.Event(), threading.Event()

    def slow_sync(s, **kw):
        inside.set()
        assert release.wait(10)
        return []

    monkeypatch.setattr("tracker.pipeline.sync_all", slow_sync)
    assert not is_locked(job_lock(settings))
    assert runner.trigger() and inside.wait(10)
    assert is_locked(job_lock(settings))
    release.set()
    assert runner.wait(10) and not is_locked(job_lock(settings))


def test_a_child_process_started_during_a_job_does_not_keep_the_job_lock(settings, runner, monkeypatch):
    # Like the render the server starts after a sync: it outlives the job, the lock must not.
    import sys

    from tracker.locks import is_locked
    children = []

    def sync_starting_a_child(s, **kw):
        children.append(subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"],
                                         stdin=subprocess.PIPE, start_new_session=True))
        return []

    monkeypatch.setattr("tracker.pipeline.sync_all", sync_starting_a_child)
    assert runner.trigger() and runner.wait(10)
    [child] = children
    try:
        assert child.poll() is None and not is_locked(job_lock(settings))
    finally:
        child.stdin.close()
        child.wait(10)


def test_job_lock_held_by_another_process_makes_the_runner_busy(settings, runner, monkeypatch, hold_lock):
    synced = []
    monkeypatch.setattr("tracker.pipeline.sync_all", lambda s, **kw: synced.append(1) or [])
    holder = hold_lock(job_lock(settings))
    assert runner.is_running()
    assert not runner.trigger() and not runner.trigger_index()
    assert synced == [] and runner.index.list_runs() == []
    holder.release()
    assert not runner.is_running()
    assert runner.trigger() and runner.wait(10) and synced == [1]


def test_sync_now_answers_busy_while_another_process_holds_the_job_lock(settings, hold_lock):
    hold_lock(job_lock(settings))
    with TestClient(create_app(settings, start_scheduler=False, allowed_hosts=TEST_HOSTS)) as c:
        assert c.get("/api/sync/status").json()["running"] is True
        assert c.post("/api/sync/run").status_code == 409


def test_scheduled_sync_is_skipped_while_another_process_holds_the_job_lock(settings, runner, monkeypatch,
                                                                           hold_lock, caplog):
    import logging
    caplog.set_level(logging.INFO, logger="tracker.scheduler")
    hold_lock(job_lock(settings))
    synced = []
    monkeypatch.setattr("tracker.pipeline.sync_all", lambda s, **kw: synced.append(1) or [])
    monkeypatch.setattr("tracker.scheduler.POLL_S", 0.01)
    monkeypatch.setattr("tracker.scheduler.next_run_time", lambda cron, after: after + timedelta(milliseconds=20))

    async def main():
        task = asyncio.create_task(scheduler_loop(runner, "0 7 * * *"))
        for _ in range(300):
            if "skipped" in caplog.text:
                break
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(main())
    assert synced == [] and "scheduled sync" in caplog.text and "skipped" in caplog.text


def test_startup_with_an_overdue_sync_indexes_first(settings, runner, monkeypatch):
    # An index of another version was deleted at start: the index build fills the run list
    # before the sync, which can take long, runs.
    from tracker import pipeline, scheduler
    src = SourceCfg(name="cl", kind="ssh", adapter="rslrl", host="h", runs_path="/remote/runs",
                    skip=())
    runner.settings = replace(settings, sources=(*settings.sources, src))  # never synced: overdue
    order = []
    real_build = indexer.build_index
    monkeypatch.setattr(scheduler, "build_index", lambda *a, **kw: order.append("index") or real_build(*a, **kw))
    monkeypatch.setattr(pipeline, "build_index", lambda *a, **kw: order.append("sync: index") or real_build(*a, **kw))
    monkeypatch.setattr(pipeline, "sync_all", lambda s, **kw: order.append("sync") or [])
    assert runner.trigger_startup(datetime(2026, 11, 19, 9, 0)) and runner.wait(10)
    assert order == ["index", "sync", "sync: index"]


def test_startup_waits_for_the_job_lock_of_another_process(settings, runner, monkeypatch, hold_lock):
    # A `tracker` command holds the job lock at server start: the index build at start, and the
    # overdue sync after it, run as soon as the command ends.
    from tracker import pipeline, scheduler
    monkeypatch.setattr(scheduler, "INDEX_RETRY_S", 0.01)
    src = SourceCfg(name="cl", kind="ssh", adapter="rslrl", host="h", runs_path="/remote/runs", skip=())
    runner.settings = replace(settings, sources=(*settings.sources, src))  # never synced: overdue
    order = []
    real_build = indexer.build_index
    monkeypatch.setattr(scheduler, "build_index", lambda *a, **kw: order.append("index") or real_build(*a, **kw))
    monkeypatch.setattr(pipeline, "build_index", lambda *a, **kw: order.append("sync: index") or real_build(*a, **kw))
    monkeypatch.setattr(pipeline, "sync_all", lambda s, **kw: order.append("sync") or [])
    holder = hold_lock(job_lock(settings))
    assert not runner.trigger_startup(datetime(2026, 11, 19, 9, 0))
    assert not wait_until(lambda: order, timeout=0.2)
    holder.release()
    assert wait_until(lambda: order == ["index", "sync", "sync: index"]) and runner.wait(10)
    assert runner.index.get_run(RID) is not None


def ssh_state(last_attempt):
    return SyncState(source="cl", kind="ssh", last_attempt=last_attempt, last_success=None, last_error=None)


def local_state(last_attempt):
    return SyncState(source="fx", kind="local", last_attempt=last_attempt, last_success=None, last_error=None)


def ts(*args) -> float:
    return datetime(*args).timestamp()


def test_sync_is_overdue():
    cron, now = "0 7 * * *", datetime(2026, 11, 19, 9, 0)  # last scheduled time: today 07:00
    assert sync_is_overdue([ssh_state(None)], cron, now)  # never synced
    assert sync_is_overdue([ssh_state(ts(2026, 11, 19, 6, 59))], cron, now)  # the 07:00 sync was missed
    assert not sync_is_overdue([ssh_state(ts(2026, 11, 19, 7, 0, 5))], cron, now)
    assert not sync_is_overdue([ssh_state(ts(2026, 11, 18, 7, 0))], cron, datetime(2026, 11, 19, 6, 0))
    # the newest attempt over the ssh sources counts; local sources do not
    both = [ssh_state(ts(2026, 11, 18, 7, 0)), replace(ssh_state(ts(2026, 11, 19, 8, 0)), source="b")]
    assert not sync_is_overdue(both, cron, now)
    assert sync_is_overdue([ssh_state(ts(2026, 11, 18, 7, 0)), local_state(ts(2026, 11, 19, 8, 0))], cron, now)
    # nothing to catch up without ssh sources
    assert not sync_is_overdue([], cron, now) and not sync_is_overdue([local_state(None)], cron, now)


# Syncing at a short interval while runs train

NOW = datetime(2026, 11, 19, 12, 0)
INTERVAL = timedelta(minutes=10)
# What the test lab's `job-states` prints: <id>|<name>|<state>|<start>|<end>
RUNNING_JOB = "21411600|Walk_live|RUNNING|2026-11-19T10:00:00|"
ENDED_JOBS = ("21411552|Walk_a|TIMEOUT|2026-11-18T22:54:39|2026-11-19T02:54:58\n"
              "21411553|Walk_b|COMPLETED|2026-11-18T22:54:39|2026-11-19T01:00:00")
FAKE_SSH = '#!/bin/sh\nwhile [ "$1" = "-o" ]; do shift 2; done\nshift\nexec sh -c "$*"\n'


def _script(path: Path, text: str) -> None:
    path.parent.mkdir(exist_ok=True)
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def fake_ssh(tmp_path, monkeypatch, script_text: str = FAKE_SSH) -> None:
    """An `ssh` in `bin/` that drops `-o` options and the host, then runs the command in a local
    shell, the way a remote shell would."""
    _script(tmp_path / "bin" / "ssh", script_text)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:/usr/bin:/bin")


def answer_job_states(tmp_path, output: str) -> None:
    """The fake host's `job-states` prints `output` and counts its calls in `bin/job-states.calls`."""
    _script(tmp_path / "bin" / "job-states",
            f"#!/bin/sh\necho call >> \"$(dirname \"$0\")/job-states.calls\"\ncat <<'EOF'\n{output}\nEOF\n")


def job_states_calls(tmp_path) -> int:
    calls = tmp_path / "bin" / "job-states.calls"
    return len(calls.read_text().splitlines()) if calls.exists() else 0


UNREACHABLE_SSH = "#!/bin/sh\necho 'ssh: connect to host fakehost port 22: Network is unreachable' >&2\nexit 255\n"


@pytest.fixture
def interval_runner(settings, tmp_path, monkeypatch):
    """A runner with an ssh source `cl` on a fake host whose launcher is the test lab's `jobs`,
    syncing every 10 min while runs train. The fake `job-states` lists no jobs until a test says
    otherwise."""
    fake_ssh(tmp_path, monkeypatch)
    answer_job_states(tmp_path, "")
    src = SourceCfg(name="cl", kind="ssh", adapter="rslrl", host="fakehost", runs_path="/remote/runs",
                    skip=(), scheduler="jobs", launcher=PROFILE.launchers()["jobs"])
    settings = replace(settings, sources=(*settings.sources, src), sync_running_interval_min=10, profile=PROFILE)
    index = IndexStore(settings.index_dir)
    annotations = AnnotationStore(settings.annotations_db, settings.backups_dir)
    # The runner's syncs end long before NOW unless a test says otherwise (see `ends_at`).
    yield SyncRunner(settings, index, annotations, clock=lambda: 0.0)
    index.close()
    annotations.close()


@pytest.fixture
def syncs(monkeypatch):
    """The syncs started (each a 1); a sync does nothing else."""
    started = []
    monkeypatch.setattr(SyncRunner, "run_blocking", lambda self: started.append(1))
    return started


def attempted_at(runner, at: datetime, *, success: datetime | None = None, error: str | None = None) -> None:
    """What a sync of every ssh source at `at` leaves in sync_state.json."""
    import json
    states = {s.name: {"last_attempt": at.timestamp(), "last_success": success.timestamp() if success else None,
                       "last_error": error} for s in runner.settings.sources if s.kind == "ssh"}
    runner.settings.index_dir.mkdir(parents=True, exist_ok=True)
    (runner.settings.index_dir / "sync_state.json").write_text(json.dumps(states))


def add_run(runner, source: str, status: str) -> None:
    run_id = f"{source}/exp/2026-11-19_10-00-00_live"
    runner.index.upsert_run(RunRecord(
        run_id=run_id, source=source, experiment="exp", dir_name=run_id.split("/")[-1], run_name="live",
        display_name="live", started=None, status=status, status_as_of=None, last_iteration=None,
        max_iterations=None, scalar_tags=(), visualization_count=0, job_id=None, error=None), fingerprint=None)


def ends_at(runner, at: datetime) -> None:
    """The runner's syncs end at `at` (its clock)."""
    runner._clock = lambda: at.timestamp()


def test_interval_counts_from_the_end_of_the_last_sync(interval_runner, tmp_path, monkeypatch):
    # The first sync after many checkpoints were added takes longer than the interval.
    answer_job_states(tmp_path, RUNNING_JOB)
    attempted_at(interval_runner, NOW - timedelta(minutes=11))
    started = []

    def long_sync(self):
        started.append(1)
        attempted_at(self, NOW)  # its attempt is recorded when it starts

    monkeypatch.setattr(SyncRunner, "run_blocking", long_sync)
    ends_at(interval_runner, NOW + timedelta(minutes=25))
    assert interval_runner.sync_if_training(NOW) and interval_runner.wait(10)
    for minutes in (26, 30, 34):  # 10 min after the attempt, but not after the end
        assert not interval_runner.sync_if_training(NOW + timedelta(minutes=minutes))
    assert started == [1] and job_states_calls(tmp_path) == 1
    assert interval_runner.sync_if_training(NOW + timedelta(minutes=35)) and interval_runner.wait(10)
    assert started == [1, 1]
    # a later attempt (e.g. a "Sync now" that failed early) counts from its start
    ends_at(interval_runner, NOW)
    attempted_at(interval_runner, NOW + timedelta(minutes=40))
    assert not interval_runner.sync_if_training(NOW + timedelta(minutes=45))
    assert started == [1, 1]


def test_no_interval_sync_when_a_sync_ran_during_the_check(interval_runner, syncs, monkeypatch):
    attempted_at(interval_runner, NOW - timedelta(minutes=11))
    asked = []

    def slow_answer(settings, src):
        asked.append(src.name)
        attempted_at(interval_runner, NOW - timedelta(seconds=10))  # "Sync now" ran while ssh waited
        return True

    monkeypatch.setattr("tracker.scheduler.ask_job_running", slow_answer)
    assert not interval_runner.sync_if_training(NOW)
    assert asked == ["cl"] and syncs == []


def test_interval_sync_starts_when_a_job_runs(interval_runner, syncs, tmp_path):
    attempted_at(interval_runner, NOW - timedelta(minutes=11))
    answer_job_states(tmp_path, RUNNING_JOB)
    assert interval_runner.sync_if_training(NOW) and interval_runner.wait(10)
    assert syncs == [1] and job_states_calls(tmp_path) == 1
    # no job runs any more, but the index still shows the run running: its last data is fetched
    answer_job_states(tmp_path, ENDED_JOBS)
    add_run(interval_runner, "cl", "running")
    attempted_at(interval_runner, NOW)
    assert interval_runner.sync_if_training(NOW + INTERVAL) and interval_runner.wait(10)
    assert syncs == [1, 1] and job_states_calls(tmp_path) == 2


def test_no_interval_sync_when_nothing_trains(interval_runner, syncs, tmp_path):
    attempted_at(interval_runner, NOW - timedelta(minutes=11))
    answer_job_states(tmp_path, ENDED_JOBS)
    add_run(interval_runner, "cl", "finished")
    add_run(interval_runner, "fx", "running")  # a local source: read in place, nothing to sync
    assert not interval_runner.sync_if_training(NOW)
    assert syncs == [] and job_states_calls(tmp_path) == 1


def test_no_interval_sync_before_the_interval_passed(interval_runner, syncs, tmp_path, monkeypatch):
    attempted_at(interval_runner, NOW - timedelta(minutes=5))
    answer_job_states(tmp_path, RUNNING_JOB)
    add_run(interval_runner, "cl", "running")
    assert not interval_runner.sync_if_training(NOW)
    # nor while a sync runs
    attempted_at(interval_runner, NOW - timedelta(minutes=11))
    monkeypatch.setattr(SyncRunner, "is_running", lambda self: True)
    assert not interval_runner.sync_if_training(NOW)
    assert syncs == [] and job_states_calls(tmp_path) == 0


def test_check_is_not_repeated_within_the_interval(interval_runner, syncs, tmp_path):
    attempted_at(interval_runner, NOW - timedelta(minutes=11))
    for minute in range(10):  # the scheduler polls every minute
        assert not interval_runner.sync_if_training(NOW + timedelta(minutes=minute))
    assert job_states_calls(tmp_path) == 1
    answer_job_states(tmp_path, RUNNING_JOB)
    assert interval_runner.sync_if_training(NOW + INTERVAL) and interval_runner.wait(10)
    assert syncs == [1] and job_states_calls(tmp_path) == 2


def test_unreachable_host_is_quiet(interval_runner, syncs, tmp_path, monkeypatch, caplog):
    import logging

    caplog.set_level(logging.INFO, logger="tracker")
    attempted_at(interval_runner, NOW - timedelta(minutes=11), success=NOW - timedelta(minutes=11))
    add_run(interval_runner, "cl", "running")  # as the last sync saw it
    state_file = interval_runner.settings.index_dir / "sync_state.json"
    before = state_file.read_bytes()
    fake_ssh(tmp_path, monkeypatch, UNREACHABLE_SSH)
    for n in range(10):
        assert not interval_runner.sync_if_training(NOW + n * INTERVAL)
    assert syncs == [] and state_file.read_bytes() == before  # no sync, no error in the dashboard
    [failing] = [r for r in caplog.records if r.name.startswith("tracker")]
    assert failing.levelname == "INFO" and failing.getMessage() == (
        "cannot ask cl for running jobs: ssh: connect to host fakehost port 22: Network is unreachable;"
        " trying again every 10 min")
    caplog.clear()
    fake_ssh(tmp_path, monkeypatch)  # the VPN is back
    assert interval_runner.sync_if_training(NOW + 10 * INTERVAL) and interval_runner.wait(10)
    assert syncs == [1]
    assert [r.getMessage() for r in caplog.records if "for running jobs" in r.getMessage()] == [
        "can ask cl for running jobs again"]


def test_failed_interval_sync_is_not_put_on_the_retry_schedule(interval_runner, tmp_path, monkeypatch):
    scheduled = datetime(2026, 11, 19, 7, 0, 5)
    attempted_at(interval_runner, scheduled, success=scheduled)  # the 07:00 sync worked
    answer_job_states(tmp_path, RUNNING_JOB)
    failed_at = datetime(2026, 11, 19, 9, 0)
    syncs = []

    def failing_sync(self):
        syncs.append(1)
        attempted_at(self, failed_at, success=scheduled, error="rsync: connection unexpectedly closed")

    monkeypatch.setattr(SyncRunner, "run_blocking", failing_sync)
    assert interval_runner.sync_if_training(failed_at) and interval_runner.wait(10)
    [state] = [s for s in load_sync_states(interval_runner.settings) if s.kind == "ssh"]
    assert state.last_error  # shown like any failed sync
    for minutes in (1, 2, 5, 9):
        assert not interval_runner.retry_if_failed(failed_at + timedelta(minutes=minutes))
    assert syncs == [1]
    # the next interval tries again
    assert interval_runner.sync_if_training(failed_at + INTERVAL) and interval_runner.wait(10)
    assert syncs == [1, 1]


def test_source_without_a_launcher_follows_the_index_only(interval_runner, syncs, tmp_path):
    [src] = [s for s in interval_runner.settings.sources if s.kind == "ssh"]
    without = replace(src, scheduler=None, launcher=None)
    interval_runner.settings = replace(interval_runner.settings,
                                       sources=(*interval_runner.settings.sources[:-1], without))
    attempted_at(interval_runner, NOW - timedelta(minutes=11))
    answer_job_states(tmp_path, RUNNING_JOB)
    assert not interval_runner.sync_if_training(NOW)
    add_run(interval_runner, "cl", "running")
    assert interval_runner.sync_if_training(NOW) and interval_runner.wait(10)
    assert syncs == [1] and job_states_calls(tmp_path) == 0


def test_no_check_when_the_interval_is_off(interval_runner, syncs, tmp_path, settings):
    assert settings.sync_running_interval_min == 0  # absent from config.toml: off
    interval_runner.settings = replace(interval_runner.settings, sync_running_interval_min=0)
    attempted_at(interval_runner, NOW - timedelta(days=1))
    answer_job_states(tmp_path, RUNNING_JOB)
    add_run(interval_runner, "cl", "running")
    assert not interval_runner.sync_if_training(NOW)
    assert syncs == [] and job_states_calls(tmp_path) == 0


def test_check_does_not_block_the_scheduler_loop(monkeypatch):
    release, check_threads = threading.Event(), []

    class Runner:
        settings = INTERVAL_ON

        def trigger(self):
            return True

        def retry_if_failed(self):
            return False

        def sync_if_training(self):
            check_threads.append(threading.current_thread())
            release.wait(10)  # e.g. ssh waiting for a host that does not answer
            return False

    monkeypatch.setattr("tracker.scheduler.POLL_S", 0.01)
    monkeypatch.setattr("tracker.scheduler.next_run_time", lambda cron, after: after + timedelta(hours=1))

    async def main():
        task = asyncio.create_task(scheduler_loop(Runner(), "0 7 * * *"))
        for _ in range(300):
            if check_threads:
                break
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.05)  # the event loop goes on while the check waits
        assert len(check_threads) == 1
        release.set()
        for _ in range(300):  # the loop polls again once the check ended
            if len(check_threads) >= 2:
                break
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    try:
        asyncio.run(main())
    finally:
        release.set()
    assert len(check_threads) >= 2 and threading.main_thread() not in check_threads


def test_no_check_thread_when_the_interval_is_off(monkeypatch):
    class Runner:
        settings = SimpleNamespace(sync_running_interval_min=0)
        retry_checks = 0
        training_checks = 0

        def trigger(self):
            return True

        def retry_if_failed(self):
            self.retry_checks += 1
            return False

        def sync_if_training(self):
            self.training_checks += 1
            return False

    started = []
    real_thread = threading.Thread

    def thread(*args, **kwargs):
        started.append(kwargs.get("name"))
        return real_thread(*args, **kwargs)

    monkeypatch.setattr("tracker.scheduler.threading.Thread", thread)
    monkeypatch.setattr("tracker.scheduler.POLL_S", 0.01)
    monkeypatch.setattr("tracker.scheduler.next_run_time", lambda cron, after: after + timedelta(hours=1))
    runner = Runner()

    async def main():
        task = asyncio.create_task(scheduler_loop(runner, "0 7 * * *"))
        for _ in range(300):
            if runner.retry_checks >= 3:
                break
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(main())
    assert runner.retry_checks >= 3 and runner.training_checks == 0 and "tracker-running-check" not in started


def test_app_indexes_at_start_without_blocking_and_runs_the_scheduler(settings, monkeypatch):
    release = threading.Event()
    loops = []

    def slow_build_index(settings, store, **kwargs):
        release.wait(10)
        return indexer.build_index(settings, store, **kwargs)

    async def fake_loop(runner, cron):
        loops.append(cron)
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            loops.append("cancelled")
            raise

    monkeypatch.setattr("tracker.scheduler.build_index", slow_build_index)
    monkeypatch.setattr("tracker.api.app.scheduler_loop", fake_loop)
    app = create_app(settings, allowed_hosts=TEST_HOSTS)
    with TestClient(app) as c:
        try:
            assert c.get("/api/sync/status").json()["running"] is True  # startup did not wait for the index
            assert [s["last_attempt"] for s in c.get("/api/sync/status").json()["sources"]] == [None]
            assert c.post("/api/sync/run").status_code == 202  # queued behind the index build
        finally:
            release.set()
        assert app.state.sync_runner.wait(10)
        assert [r["run_id"] for r in c.get("/api/runs").json()["runs"]] == [RID]
        assert [s["last_attempt"] is not None for s in c.get("/api/sync/status").json()["sources"]] == [True]
    assert loops == ["0 7 * * *", "cancelled"]


def test_app_runs_the_full_sync_at_start_when_one_is_overdue(settings, monkeypatch):
    # An ssh source that never synced. sync_all is replaced, so nothing contacts a host.
    src = SourceCfg(name="cl", kind="ssh", adapter="rslrl", host="h", runs_path="/remote/runs",
                    skip=())
    settings = replace(settings, sources=(*settings.sources, src))
    synced = []
    monkeypatch.setattr("tracker.pipeline.sync_all", lambda s, **kw: synced.append(s) or [])
    monkeypatch.setattr("tracker.api.app.scheduler_loop", lambda runner, cron: asyncio.sleep(0))
    app = create_app(settings, allowed_hosts=TEST_HOSTS)
    with TestClient(app) as c:
        assert app.state.sync_runner.wait(10)
        assert synced == [settings]  # the full job: sync, index, backup
        assert [r["run_id"] for r in c.get("/api/runs").json()["runs"]] == [RID]
    assert list(settings.backups_dir.glob("annotations-*.db"))


def test_app_only_indexes_at_start_when_no_sync_is_overdue(settings, monkeypatch):
    synced = []
    monkeypatch.setattr("tracker.pipeline.sync_all", lambda s, **kw: synced.append(s) or [])
    monkeypatch.setattr("tracker.api.app.scheduler_loop", lambda runner, cron: asyncio.sleep(0))
    app = create_app(settings, allowed_hosts=TEST_HOSTS)  # one local source: nothing to catch up
    with TestClient(app) as c:
        assert app.state.sync_runner.wait(10)
        assert synced == []
        assert [r["run_id"] for r in c.get("/api/runs").json()["runs"]] == [RID]


def test_first_start_after_versioned_folders_builds_the_new_index_then_removes_the_old_one(settings, monkeypatch):
    # An install of code before versioned index folders: `index/index.db`, `index/scalars/` and
    # `index/sync_state.json`, and an annotations.db at the latest schema. The first start of this
    # code keeps annotations.db and sync_state.json as they are, builds the index in its own
    # folder (reading every run again), and only then removes the old index files.
    from test_indexer import user_version, write_old_index

    from tracker.index import SCHEMA_VERSION, version_dir
    write_old_index(settings.index_dir)  # with the fixture run and a sync_state.json
    (settings.index_dir / "index.db-journal").write_bytes(b"journal")
    (settings.index_dir / f"v{SCHEMA_VERSION - 1}").mkdir()
    (settings.index_dir / "notes.txt").write_text("not the tracker's")
    annotations = AnnotationStore(settings.annotations_db, settings.backups_dir)
    annotations.set_note(RID, "keep me")
    annotations.close()
    files = [settings.annotations_db, settings.index_dir / "sync_state.json", settings.index_dir / "notes.txt"]
    before = [path.read_bytes() for path in files]
    order = []
    real_build = indexer.build_index

    def build(*args, **kwargs):
        order.append(("build", (settings.index_dir / "index.db").exists()))
        return real_build(*args, **kwargs)

    monkeypatch.setattr("tracker.scheduler.build_index", build)
    monkeypatch.setattr("tracker.api.app.scheduler_loop", lambda runner, cron: asyncio.sleep(0))
    app = create_app(settings, allowed_hosts=TEST_HOSTS)
    with TestClient(app) as c:
        assert app.state.sync_runner.wait(10)
        [run] = c.get("/api/runs").json()["runs"]
        assert run["run_id"] == RID and run["annotations"]["note"] == "keep me"
        scalars = c.get("/api/scalars", params={"ids": RID, "tags": "Train/mean_reward"}).json()
        assert "Train/mean_reward" in scalars[RID]  # read again, not trusted from the old index
    assert order == [("build", True)]  # the old index was still there while the new one was built
    assert user_version(settings.index_dir) == SCHEMA_VERSION
    assert sorted(p.name for p in settings.index_dir.iterdir()) == sorted(
        ["notes.txt", "sync_state.json", version_dir(settings.index_dir).name])
    assert [path.read_bytes() for path in files] == before


def test_startup_without_the_data_disk_keeps_the_old_index_until_a_build_ran(settings, runner, tmp_path):
    # Without the disk the build reads nothing: the new index is empty, so the old one stays until
    # a start with the disk has built the new one ("build, then remove").
    from test_indexer import write_old_index
    write_old_index(settings.index_dir)
    plain = tmp_path / "not_a_mount"
    plain.mkdir()
    runner.settings = replace(settings, require_mount=plain)
    assert runner.trigger_startup(datetime(2026, 11, 19, 9, 0)) and runner.wait(10)
    assert runner.index.list_runs() == []
    assert (settings.index_dir / "index.db").is_file() and (settings.index_dir / "scalars").is_dir()
    runner.settings = settings
    assert runner.trigger_startup(datetime(2026, 11, 19, 9, 0)) and runner.wait(10)
    assert runner.index.get_run(RID) is not None
    assert not (settings.index_dir / "index.db").exists() and not (settings.index_dir / "scalars").exists()


def test_serve_rebuilds_a_damaged_index_at_start(settings, monkeypatch):
    from tracker.index import version_dir
    IndexStore(settings.index_dir).close()
    (version_dir(settings.index_dir) / "index.db").write_bytes(b"not sqlite")
    (settings.index_dir / "sync_state.json").write_text('{"kept": true}')
    monkeypatch.setattr("tracker.api.app.scheduler_loop", lambda runner, cron: asyncio.sleep(0))
    app = create_app(settings, allowed_hosts=TEST_HOSTS)
    with TestClient(app) as c:
        assert app.state.sync_runner.wait(10)
        assert [r["run_id"] for r in c.get("/api/runs").json()["runs"]] == [RID]
    assert (settings.index_dir / "sync_state.json").read_text() == '{"kept": true}'


def test_app_without_scheduler_does_not_index(settings):
    app = create_app(settings, start_scheduler=False, allowed_hosts=TEST_HOSTS)
    with TestClient(app) as c:
        assert c.get("/api/sync/status").json()["running"] is False
        assert c.get("/api/runs").json()["runs"] == []


# Rendering after a sync

@pytest.fixture
def render_runner(settings, tmp_path, monkeypatch):
    """A runner whose settings have rendering on, with `subprocess.Popen` replaced by a fake whose
    `wait` blocks until `release` is set. Yields (runner, started commands, release)."""
    from dataclasses import replace

    from tracker import scheduler
    from tracker.config import RenderCfg

    started, release = [], threading.Event()

    class FakeProcess:
        def __init__(self, command, **kwargs):
            started.append((command, kwargs))

        def wait(self, timeout=None):
            if not release.wait(10 if timeout is None else timeout):
                assert timeout is not None
                raise subprocess.TimeoutExpired("render", timeout)
            return 0

    monkeypatch.setattr(scheduler.subprocess, "Popen", FakeProcess)
    monkeypatch.setattr(scheduler, "INDEX_RETRY_S", 0.01)
    monkeypatch.setattr("tracker.systemd.service_unit", lambda: None)  # started by hand, unless a test says otherwise
    settings = replace(settings, render=RenderCfg(lab_dir=tmp_path / "lab", python=tmp_path / "lab/python"))
    index = IndexStore(settings.index_dir)
    annotations = AnnotationStore(settings.annotations_db, settings.backups_dir)
    yield SyncRunner(settings, index, annotations), started, release
    release.set()
    index.close()
    annotations.close()


def count_index_builds(monkeypatch):
    """Count the index builds of syncs and of index-only jobs."""
    from tracker import pipeline, scheduler

    calls, real = [], scheduler.build_index

    def counting(settings, store, **kwargs):
        calls.append(1)
        return real(settings, store, **kwargs)

    monkeypatch.setattr(scheduler, "build_index", counting)
    monkeypatch.setattr(pipeline, "build_index", counting)
    return calls


def wait_until(condition, timeout=10.0):
    import time
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.01)
    return condition()


def test_sync_starts_a_render_process_and_indexes_after_it(render_runner, monkeypatch):
    import sys
    runner, started, release = render_runner
    builds = count_index_builds(monkeypatch)
    assert runner.trigger() and runner.wait(10)
    [(command, kwargs)] = started
    assert command == [sys.executable, "-m", "tracker.cli", "render"]
    assert kwargs["start_new_session"] is True
    assert len(builds) == 1
    # The render is still running: the one-job lock is free, so "Sync now" keeps working.
    assert not runner.is_running()
    assert runner.trigger_index() and runner.wait(10)
    assert len(builds) == 2
    release.set()
    assert wait_until(lambda: len(builds) == 3)  # the index build after the render
    assert (runner.settings.render_logs_dir / "server-render.log").is_file()


def test_render_log_over_10_mb_is_rotated_before_a_render(render_runner):
    runner, started, release = render_runner
    logs = runner.settings.render_logs_dir
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "server-render.log").write_bytes(b"x" * (10 * 1024 * 1024 + 1))
    (logs / "server-render.log.1").write_bytes(b"older")
    assert runner.trigger() and runner.wait(10)
    assert (logs / "server-render.log.1").stat().st_size == 10 * 1024 * 1024 + 1  # replaced the older one
    assert (logs / "server-render.log").stat().st_size == 0  # the new render writes to a new log
    release.set()


def test_render_log_up_to_10_mb_is_kept(render_runner):
    runner, started, release = render_runner
    logs = runner.settings.render_logs_dir
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "server-render.log").write_bytes(b"x" * (10 * 1024 * 1024))
    assert runner.trigger() and runner.wait(10)
    assert (logs / "server-render.log").stat().st_size == 10 * 1024 * 1024
    assert not (logs / "server-render.log.1").exists()
    release.set()


def test_index_after_render_waits_for_a_running_job(render_runner, monkeypatch):
    from tracker import scheduler
    runner, started, release = render_runner
    assert runner.trigger() and runner.wait(10)
    builds = count_index_builds(monkeypatch)
    hold = threading.Event()
    assert runner._start(lambda: hold.wait(10), "blocker")  # another job holds the one-job lock
    release.set()
    assert not wait_until(lambda: len(builds) > 0, timeout=0.2)
    hold.set()
    assert wait_until(lambda: len(builds) == 1)
    assert scheduler.INDEX_RETRY_S == 0.01


@pytest.mark.parametrize("change", ["no_section", "after_sync_off"])
def test_no_render_process_when_rendering_is_off(render_runner, change):
    from dataclasses import replace
    runner, started, release = render_runner
    render = None if change == "no_section" else replace(runner.settings.render, after_sync=False)
    runner.settings = replace(runner.settings, render=render)
    runner.run_blocking()
    assert started == []


def test_render_process_that_cannot_start_is_logged(render_runner, monkeypatch, caplog):
    from tracker import scheduler
    runner, started, release = render_runner

    def broken(*args, **kwargs):
        raise OSError("cannot fork")

    monkeypatch.setattr(scheduler.subprocess, "Popen", broken)
    runner.run_blocking()  # does not raise
    assert "cannot fork" in caplog.text
    assert runner.index.get_run(RID) is not None


def test_the_render_process_reads_the_config_of_the_server(runner, monkeypatch, tmp_path):
    # `tracker.cli.main` puts the server's config file in $TRACKER_CONFIG; the render child inherits it.
    import sys

    from tracker import scheduler
    monkeypatch.setattr("tracker.systemd.service_unit", lambda: None)
    monkeypatch.setattr(scheduler, "RENDER_COMMAND", [sys.executable, "-c",
                                                      "import os; print(os.environ['TRACKER_CONFIG'])"])
    monkeypatch.setenv("TRACKER_CONFIG", str(tmp_path / "server.toml"))
    proc = runner._launch_render()
    assert proc.wait(30) == 0
    assert (runner.settings.render_logs_dir / "server-render.log").read_text() == f"{tmp_path / 'server.toml'}\n"


def test_index_is_updated_while_the_render_finishes_runs(render_runner, monkeypatch, caplog):
    import logging
    import time

    from tracker import scheduler
    from tracker.render_progress import ProgressWriter, RenderProgress
    runner, started, release = render_runner
    monkeypatch.setattr(scheduler, "RENDER_POLL_S", 0.02)
    builds = count_index_builds(monkeypatch)
    caplog.set_level(logging.INFO)
    assert runner.trigger() and runner.wait(10)
    assert len(builds) == 1 and "render started" in caplog.text
    progress = ProgressWriter(runner.settings, RenderProgress(started_at=time.time(), total=2, visualizations_total=2))
    time.sleep(0.1)
    assert len(builds) == 1  # no run finished yet
    progress.start("a")
    progress.end("a", ok=True, visualizations=1)
    # until that build ended: one asked for while it runs is skipped (the build at the end covers it)
    assert wait_until(lambda: len(builds) == 2 and not runner.is_running())
    progress.end("b", ok=False, visualizations=0)
    assert wait_until(lambda: len(builds) == 3)
    progress.finish()
    release.set()
    assert wait_until(lambda: len(builds) == 4)  # the build after the render
    ended = "render ended (exit code 0): 1 of 2 checkpoints rendered, 1 failed, 1 visualizations"
    assert wait_until(lambda: ended in caplog.text)


def fake_systemd_run(monkeypatch, outcome):
    """Replace `systemd-run` calls made through `subprocess.run`: `outcome` is an exit code, or an
    exception to raise. Other commands run for real. Returns the `systemd-run` commands."""
    real_run, calls = subprocess.run, []

    def run(cmd, **kwargs):
        if cmd[0] != "systemd-run":
            return real_run(cmd, **kwargs)
        calls.append(cmd)
        if isinstance(outcome, BaseException):
            raise outcome
        return subprocess.CompletedProcess(cmd, outcome, stdout=b"", stderr=b"")

    monkeypatch.setattr(subprocess, "run", run)
    return calls


def test_render_runs_in_its_own_scope_under_the_service(render_runner, monkeypatch):
    import sys
    runner, started, release = render_runner
    monkeypatch.setattr("tracker.systemd.service_unit", lambda: "experiment-tracker.service")
    checks = fake_systemd_run(monkeypatch, 0)
    assert runner.trigger() and runner.wait(10)
    assert checks == [["systemd-run", "--user", "--scope", "--quiet", "--collect", "--", "true"]]
    [(command, kwargs)] = started
    # A fixed name, so that `systemctl --user stop experiment-tracker-render.scope` stops it.
    assert command == ["systemd-run", "--user", "--scope", "--quiet", "--collect",
                       "--unit=experiment-tracker-render", "--", sys.executable, "-m", "tracker.cli", "render"]
    assert kwargs["start_new_session"] is True


def test_render_scope_that_cannot_start_is_logged(render_runner, monkeypatch, caplog):
    # `systemd-run` fails (a scope of that name still running is caught before: its render holds
    # the render lock). It ends at once with a non-zero exit code; that is logged, and the index
    # build still runs.
    from tracker import scheduler
    runner, started, release = render_runner
    monkeypatch.setattr("tracker.systemd.service_unit", lambda: "experiment-tracker.service")
    fake_systemd_run(monkeypatch, 0)

    class FailingScope:
        def __init__(self, command, **kwargs):
            started.append((command, kwargs))

        def wait(self, timeout=None):
            return 1

    monkeypatch.setattr(scheduler.subprocess, "Popen", FailingScope)
    builds = count_index_builds(monkeypatch)
    assert runner.trigger()  # the render ends at once, so its index build may follow before `wait` looks
    assert wait_until(lambda: len(builds) == 2)  # the sync's build and the one after the render
    assert wait_until(lambda: not runner.is_running())
    [(command, _)] = started
    assert "--unit=experiment-tracker-render" in command
    log_file = str(runner.settings.render_logs_dir / "server-render.log")
    assert wait_until(lambda: any(r.levelname == "WARNING" and "exit code 1" in r.getMessage()
                                  and log_file in r.getMessage() for r in caplog.records))


@pytest.mark.parametrize("outcome", [1, FileNotFoundError("systemd-run"), subprocess.TimeoutExpired("systemd-run", 5)])
def test_render_without_working_scopes_starts_plain_and_warns(render_runner, monkeypatch, caplog, outcome):
    import sys
    runner, started, release = render_runner
    monkeypatch.setattr("tracker.systemd.service_unit", lambda: "experiment-tracker.service")
    checks = fake_systemd_run(monkeypatch, outcome)
    assert runner.trigger() and runner.wait(10)
    assert len(checks) == 1
    [(command, _)] = started
    assert command == [sys.executable, "-m", "tracker.cli", "render"]
    assert any(r.levelname == "WARNING" and "systemd-run" in r.getMessage() for r in caplog.records)


def test_render_of_a_server_started_by_hand_does_not_use_systemd_run(render_runner, monkeypatch):
    import sys
    runner, started, release = render_runner
    checks = fake_systemd_run(monkeypatch, 0)
    assert runner.trigger() and runner.wait(10)
    assert checks == []
    [(command, _)] = started
    assert command == [sys.executable, "-m", "tracker.cli", "render"]


class FakeRender:
    """A render process the runner started; it runs until the test calls `end`."""

    def __init__(self, started: list, command, **kwargs):
        self.command = command
        self._ended = threading.Event()
        started.append(self)

    def wait(self, timeout=None):
        if not self._ended.wait(10 if timeout is None else timeout):
            assert timeout is not None
            raise subprocess.TimeoutExpired("render", timeout)
        return 0

    def end(self) -> None:
        self._ended.set()


def fake_renders(monkeypatch) -> list[FakeRender]:
    from tracker import scheduler
    started: list[FakeRender] = []
    monkeypatch.setattr(scheduler.subprocess, "Popen", lambda command, **kwargs: FakeRender(started, command, **kwargs))
    monkeypatch.setattr(scheduler, "RENDER_POLL_S", 0.01)
    return started


def tracker_records(caplog, text: str) -> list:
    return [r for r in caplog.records if r.name.startswith("tracker") and text in r.getMessage()]


@pytest.mark.parametrize("server", ["service", "by hand"])
def test_a_sync_during_a_render_queues_one_more_render(render_runner, monkeypatch, caplog, server):
    # A run that finished while a render ran is rendered when that render ends, not at 07:00.
    import logging
    import time
    runner, _, _ = render_runner
    if server == "service":  # the render runs in its scope, whose name is taken while it runs
        monkeypatch.setattr("tracker.systemd.service_unit", lambda: "experiment-tracker.service")
        fake_systemd_run(monkeypatch, 0)
    renders = fake_renders(monkeypatch)
    builds = count_index_builds(monkeypatch)
    caplog.set_level(logging.INFO)
    assert runner.trigger() and runner.wait(10)
    [first] = renders
    for _ in range(2):  # two syncs end while it runs ("Sync now" or the interval: the same)
        assert runner.trigger() and runner.wait(10)
    assert len(renders) == 1 and len(builds) == 3
    queued = tracker_records(caplog, "queued")
    assert len(queued) == 2 and {r.levelname for r in queued} == {"INFO"}
    first.end()
    assert wait_until(lambda: len(renders) == 2)
    assert len(builds) == 4  # the index build after the first render came first
    second = renders[1]
    assert second.command == first.command
    if server == "service":
        assert "--unit=experiment-tracker-render" in second.command
    second.end()
    assert wait_until(lambda: len(builds) == 5)
    time.sleep(0.1)
    assert len(renders) == 2  # at most one was queued, and none follows without a sync in between
    assert not [r for r in caplog.records if r.name.startswith("tracker") and r.levelno >= logging.WARNING]


def test_no_render_is_queued_without_a_sync_during_a_render(render_runner, monkeypatch):
    import time
    runner, _, _ = render_runner
    renders = fake_renders(monkeypatch)
    builds = count_index_builds(monkeypatch)
    assert runner.trigger() and runner.wait(10)
    renders[0].end()
    assert wait_until(lambda: len(builds) == 2)
    time.sleep(0.1)
    assert len(renders) == 1
    assert runner.trigger() and runner.wait(10)  # a later sync renders as before
    assert len(renders) == 2


def test_a_render_this_server_did_not_start_is_waited_for(render_runner, monkeypatch, caplog):
    # One that outlived an earlier server, or `tracker render` started by hand: it holds the render lock.
    import fcntl
    import logging
    import time
    runner, _, _ = render_runner
    renders = fake_renders(monkeypatch)
    builds = count_index_builds(monkeypatch)
    caplog.set_level(logging.INFO)
    monkeypatch.setattr("tracker.render.LOCK_WAIT_S", 0.05)  # the sync's move of videos waits that long for the lock
    runner.settings.state_dir.mkdir(parents=True, exist_ok=True)
    held = (runner.settings.state_dir / "render.lock").open("w")
    try:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert runner.trigger() and runner.wait(10)
        assert runner.trigger() and runner.wait(10)
        time.sleep(0.1)
        assert renders == [] and len(tracker_records(caplog, "queued")) == 2
    finally:
        held.close()  # that render ends
    assert wait_until(lambda: len(renders) == 1)
    renders[0].end()
    assert wait_until(lambda: len(builds) == 3)  # two syncs, the build after the render
    time.sleep(0.1)
    assert len(renders) == 1
    assert not [r for r in caplog.records if r.name.startswith("tracker") and r.levelno >= logging.WARNING]


def test_job_done_callback_after_sync_and_index(settings, monkeypatch, caplog):
    monkeypatch.setattr("tracker.pipeline.sync_all", lambda settings, **kwargs: [])
    index = IndexStore(settings.index_dir)
    annotations = AnnotationStore(settings.annotations_db, settings.backups_dir)
    calls = []

    def done():
        calls.append(1)
        raise RuntimeError("callback broke")

    runner = SyncRunner(settings, index, annotations, on_job_done=done)
    try:
        assert runner.trigger()
        assert runner.wait(10) and not runner.is_running()
        assert len(calls) == 1
        assert runner.trigger_index()
        assert runner.wait(10) and not runner.is_running()
        assert len(calls) == 2
        assert "callback broke" in caplog.text
        runner.run_blocking()  # the CLI path: no callback
        assert len(calls) == 2
    finally:
        index.close()
        annotations.close()
