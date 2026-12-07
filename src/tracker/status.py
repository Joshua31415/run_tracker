"""Run status from the run's job (its scheduler's records and its log), whether training reached its
last iteration, and the event file's age."""

from tracker.models import RunJob

FINISHED = "finished"
FAILED = "failed"
RUNNING = "running"
TIMEOUT = "timeout"  # the scheduler ended the job at its time limit
CANCELLED = "cancelled"
STOPPED = "stopped"  # ended before its last iteration; the reason is not known
UNKNOWN = "unknown"


def derive_status(*, job: RunJob | None, reached_end: bool | None, events_mtime: float | None,
                  reference_time: float, running_window_min: int) -> str:
    """`reference_time` is the source's last successful sync (unix seconds), or now for local sources.
    `reached_end`: whether training got to its last iteration (see the adapter's `reached_end`).
    The first rule that applies decides:

    - the scheduler's records say how the job ended (`job.ended_as`): finished, timeout, cancelled
      or failed.
    - the job's log has an exit code: finished with exit 0, failed with any other code.
    - finished: without a job log, training reached its last iteration.
    - running: the event file changed within `running_window_min` minutes before `reference_time`.
    - stopped: training did not reach its last iteration (and the run is not running).
    - unknown: anything else.
    """
    if job is not None and job.ended_as is not None:
        return job.ended_as
    if job is not None and job.exit_code is not None:
        return FINISHED if job.exit_code == 0 else FAILED
    if (job is None or not job.has_log) and reached_end is True:
        return FINISHED
    if events_mtime is not None and reference_time - events_mtime <= running_window_min * 60:
        return RUNNING
    if reached_end is False:
        return STOPPED
    return UNKNOWN
