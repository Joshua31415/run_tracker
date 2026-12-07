"""The status rules, fed the way the indexer feeds them: the run's job as a launcher gives it (the
test lab's `jobs` states), the iteration counts through the rsl_rl adapter (`reached_end`)."""

from testlab import jobs

from tracker.adapters import get_adapter
from tracker.models import RunJob
from tracker.status import derive_status as derive

ADAPTER = get_adapter("rslrl")


def derive_status(*, job: RunJob | None, last_iteration: int | None, max_iterations: int | None,
                  events_mtime: float | None, reference_time: float, running_window_min: int) -> str:
    return derive(job=job, reached_end=ADAPTER.reached_end(last_iteration, max_iterations),
                  events_mtime=events_mtime, reference_time=reference_time, running_window_min=running_window_min)


def _log(exit_code: int | None, state: str | None = None) -> RunJob:
    """A job with a log: `exit_code` once it finished, None while it runs; `state` from the scheduler."""
    return RunJob(job_id="1", has_log=True, exit_code=exit_code,
                  ended_as=jobs.ENDED_STATES.get(state) if state is not None else None)


def test_status_table():
    ok, bad, live = _log(0), _log(1), _log(None)
    kw = dict(last_iteration=500, max_iterations=3000, reference_time=1000.0, running_window_min=15)
    assert derive_status(job=ok, events_mtime=0.0, **kw) == "finished"
    assert derive_status(job=bad, events_mtime=999.0, **kw) == "failed"
    assert derive_status(job=live, events_mtime=1000.0 - 14 * 60, **kw) == "running"
    assert derive_status(job=live, events_mtime=1000.0 - 16 * 60, **kw) == "stopped"  # 500 of 3000, not running
    assert derive_status(job=None, events_mtime=None, **kw) == "stopped"
    assert derive_status(job=None, events_mtime=1000.0 - 60, **kw) == "running"
    assert derive_status(job=None, events_mtime=0.0, last_iteration=2999, max_iterations=3000,
                         reference_time=1000.0, running_window_min=15) == "finished"
    assert derive_status(job=None, events_mtime=None, last_iteration=None, max_iterations=None,
                         reference_time=1000.0, running_window_min=15) == "unknown"


def test_iteration_count_only_decides_without_job_log():
    kw = dict(last_iteration=2999, max_iterations=3000, events_mtime=0.0, reference_time=1000.0,
              running_window_min=15)
    assert derive_status(job=_log(None), **kw) == "unknown"
    assert derive_status(job=None, **kw) == "finished"
    # a job known only from the scheduler's records, without a log, leaves it to the iteration count
    assert derive_status(job=_job("RUNNING"), **kw) == "finished"


def _job(state: str) -> RunJob:
    """A job known only from the scheduler's records, in `state`."""
    return RunJob(job_id="7", has_log=False, exit_code=None, ended_as=jobs.ENDED_STATES.get(state))


def test_an_ended_job_decides_first():
    stale = dict(last_iteration=500, max_iterations=3000, events_mtime=0.0, reference_time=1000.0,
                 running_window_min=15)
    expected = {"COMPLETED": "finished", "TIMEOUT": "timeout", "CANCELLED": "cancelled", "FAILED": "failed"}
    for state, status in expected.items():
        assert derive_status(job=_job(state), **stale) == status
    # also over a log that says otherwise, and over fresh event files
    assert derive_status(job=_log(0, state="TIMEOUT"), **stale) == "timeout"
    assert derive_status(job=_job("TIMEOUT"), **{**stale, "events_mtime": 999.0}) == "timeout"


def test_a_job_that_has_not_ended_decides_nothing():
    kw = dict(last_iteration=500, max_iterations=3000, reference_time=1000.0, running_window_min=15)
    for state in ("RUNNING", "PENDING", "SOMETHING_NEW"):
        assert derive_status(job=_job(state), events_mtime=999.0, **kw) == "running"
        assert derive_status(job=_job(state), events_mtime=0.0, **kw) == "stopped"  # the saved state is old
