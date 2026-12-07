"""Command line: `tracker sync`, `tracker index [--rebuild]`, `tracker render`, `tracker render-try`,
`tracker render-fix`, `tracker serve`, `tracker url`, `tracker backup` and `tracker init [PATH]`. A render is followed by the
overviews of the checkpoints (see `tracker.overview`) and their evaluations (see `tracker.evaluate`). `render-try` renders one checkpoint into a
folder of its own, with the lab's paths pointed elsewhere (a fix's worktrees); `render-fix` has Claude
investigate the renders that failed `max_attempts` times, as the server does after each job (see
`tracker.render_fix`).

Settings come from `--config PATH`, else `$TRACKER_CONFIG`, else `config.toml` in the current
directory, else `~/.config/experiment-tracker/config.toml` (see `tracker.config.config_path`).
The file found is put in `$TRACKER_CONFIG`, so that child processes (the render the server starts)
read the same one. `tracker init` writes the example config there and needs no config itself. A config the tracker
cannot use is reported in one line on stderr, with exit code 2.

The commands may run from newer code on disk than a running server, so only `serve` migrates
`annotations.db`, rebuilds a damaged index and removes the index folders of other versions. `sync`
and `index` hold the job lock while they sync and build (see `tracker.locks`); `serve` holds the
server lock for its lifetime; `url` takes no lock. A refusal (the lock is held, the database is
older than the code, the index is damaged, the token file cannot be read) is one line on stderr,
with exit code 1.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.metadata
import logging
import os
import signal
import sys
import time
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

import uvicorn

from tracker import pipeline
from tracker.annotations import AnnotationStore, SchemaVersionError
from tracker.api.app import create_app, find_frontend
from tracker.api.auth import HIDE_TOKEN, TokenFileError, dashboard_url, server_address
from tracker.config import ConfigError, Settings, config_path, default_config_path, load_settings
from tracker.evaluate import EvalResult, EvalSummary, evaluate_all, plan_evaluations
from tracker.index import DamagedIndex, IndexStore, OutdatedIndex, delete_index, version_dir
from tracker.indexer import build_index
from tracker.locks import is_locked, job_lock_path, server_lock_path, try_lock
from tracker.overview import OverviewResult, OverviewSummary, overview_all, plan_overviews
from tracker.render import (JobResult, RenderBusy, RenderJob, RenderSummary, Skipped, plan_renders, render_all,
                            try_job)
from tracker.render_fix import MAX_PER_PASS as MAX_FIXES_PER_PASS
from tracker.render_fix import RenderFixer, due_groups, fixes_dir
from tracker.sync import SyncState

PACKAGE_DIR = Path(__file__).parent
EXAMPLE_CONFIG = "config.example.toml"  # in the wheel as tracker/config.example.toml (see hatch_build.py)
JOB_BUSY = "another sync or index build is running (the service's, or another `tracker` command)"
REBUILD_HINT = 'restart the service, or stop it and run "tracker index --rebuild"'
# How long `sync` and `index` try to take the job lock: the server's look at it (`is_running`,
# polled by the dashboard) holds it for a moment, which is not a running job.
JOB_LOCK_WAIT_S = 0.2

log = logging.getLogger(__name__)


class Refused(Exception):
    """A command that must not run now; `main` prints the message in one line and exits with 1."""


@contextlib.contextmanager
def _job_lock(settings: Settings) -> Iterator[None]:
    """Hold the job lock (see `tracker.locks`) for the block; Refused when another process holds it."""
    lock = try_lock(job_lock_path(settings), wait_s=JOB_LOCK_WAIT_S)
    if lock is None:
        raise Refused(JOB_BUSY)
    with lock:
        yield


def _deleted_run_ids(settings: Settings) -> frozenset[str]:
    """The runs deleted in the dashboard: not synced and not indexed (see `tracker.trash`)."""
    annotations = AnnotationStore(settings.annotations_db, settings.backups_dir, keep_backups=settings.backups_keep)
    try:
        return annotations.deleted_run_ids()
    finally:
        annotations.close()


def _print_index_stats(settings: Settings, stats: dict) -> bool:
    """Print the summary line of an index build (see `build_index`). False when the data disk was missing."""
    if stats["unavailable"]:
        print(f"index: data disk is not mounted ({settings.require_mount}); index left unchanged")
        return False
    print(f"index: {stats['indexed']} indexed, {stats['skipped']} skipped, {stats['errors']} errors")
    return True


def _open_index_to_write(settings: Settings) -> IndexStore:
    """The index for `sync` and `index`, created when missing. Refused when it is damaged: only
    `serve` and `tracker index --rebuild` rebuild it."""
    try:
        return IndexStore(settings.index_dir)
    except DamagedIndex as e:
        raise Refused(f"{e}; {REBUILD_HINT}") from None


def _index(settings: Settings) -> bool:
    """Build the index and print a summary line. False when the data disk was missing. The caller
    holds the job lock."""
    store = _open_index_to_write(settings)
    try:
        stats = build_index(settings, store, deleted=_deleted_run_ids(settings))
    finally:
        store.close()
    return _print_index_stats(settings, stats)


def _sync_line(state: SyncState) -> str:
    if state.last_error is not None:
        return f"{state.source}: error: {state.last_error}"
    if state.last_warning is not None:
        return f"{state.source}: ok (warning: {state.last_warning})"
    return f"{state.source}: ok"


def _cmd_sync(settings: Settings, args: argparse.Namespace) -> int:
    """The server's sync pipeline (`tracker.pipeline`), then the render unless `--no-render`."""
    stats: dict = {}
    with _job_lock(settings):
        store = _open_index_to_write(settings)
        try:
            annotations = AnnotationStore(settings.annotations_db, settings.backups_dir,
                                          keep_backups=settings.backups_keep)
            try:
                states = pipeline.sync_and_index(settings, store, annotations, on_index=stats.update)
            finally:
                annotations.close()
        finally:
            store.close()
    for state in states:
        print(_sync_line(state))
    indexed = _print_index_stats(settings, stats)
    render_failed = False
    if indexed and not args.no_render and settings.render is not None and settings.render.after_sync:
        failed = _render(settings)  # None: no render could start (e.g. another one is running)
        if failed is not None:
            render_failed = failed > 0
            _index_after_render(settings)
    return 1 if not indexed or render_failed or any(state.last_error is not None for state in states) else 0


def _index_after_render(settings: Settings) -> None:
    """Build the index once more, so that the visualizations the render placed or removed and its
    evaluations are counted; skipped while another job runs (the render held no job lock, so the
    service may have started one meanwhile)."""
    lock = try_lock(job_lock_path(settings), wait_s=JOB_LOCK_WAIT_S)
    if lock is None:
        print("index: not updated after the render: another sync or index build is running")
        return
    with lock:
        _index(settings)


def _cmd_index(settings: Settings, args: argparse.Namespace) -> int:
    if args.rebuild and is_locked(server_lock_path(settings)):
        raise Refused(f"a server is running on {settings.state_dir} (the service, or `tracker serve`); stop it"
                      " before `tracker index --rebuild`")
    with _job_lock(settings):
        if args.rebuild:
            if not settings.data_root_available():
                print(f"index: data disk is not mounted ({settings.require_mount}); index not rebuilt")
                return 1
            delete_index(version_dir(settings.index_dir))
        return 0 if _index(settings) else 1


def _label(run_id: str, checkpoint: str | None) -> str:
    """How a render output line names what it is about: `<run id> @ <checkpoint>`, or the run alone."""
    return f"{run_id} @ {checkpoint}" if checkpoint is not None else run_id


def _print_skip(skip: Skipped) -> None:
    label = _label(skip.run_id, skip.checkpoint)
    print(f"{label}: error: {skip.reason}" if skip.error else f"{label}: skipped, {skip.reason}")


def _print_job(job: RenderJob) -> None:
    line = (f"{_label(job.run_id, job.checkpoint.name)}: {job.reason}, task {job.task}, "
            f"{len(job.visualizations)} visualizations")
    if job.overrides:
        line += f", overrides: {' '.join(job.overrides)}"
    if job.dropped_overrides:
        line += f", dropped: {' '.join(job.dropped_overrides)}"
    print(line)


def _print_result(result: JobResult) -> None:
    label = _label(result.run_id, result.checkpoint)
    if not result.ok:
        print(f"{label}: error: {result.error}", flush=True)
        return
    line = f"{label}: {len(result.rendered)} visualizations"
    if result.diverged:
        line += f", {len(result.diverged)} diverged ({', '.join(result.diverged)})"
    if result.no_frames:
        line += f", no video for {', '.join(result.no_frames)} (diverged at step 0)"
    differences = result.termination_differences or {}
    notes = []
    if names := differences.get("only_in_playback"):
        notes.append(f"played with terminations the run was not trained with: {', '.join(names)}")
    if names := differences.get("only_in_run"):
        notes.append(f"the run was trained with terminations the playback lacks: {', '.join(names)}")
    if notes:
        line += f" ({'; '.join(notes)})"
    print(line, flush=True)


def _print_summary(summary: RenderSummary) -> None:
    up_to_date = sum(skip.reason == "up to date" for skip in summary.skipped)
    diverged = sum(len(result.diverged) + len(result.no_frames) for result in summary.results)
    print(f"render: {summary.rendered} visualizations rendered, {diverged} diverged, {up_to_date} up to date, "
          f"{summary.failed} failed, {len(summary.skipped) - up_to_date} skipped")
    for skip in summary.skipped:
        if skip.reason != "up to date":
            _print_skip(skip)


def _print_evaluation(result: EvalResult) -> None:
    label = _label(result.run_id, result.checkpoint)
    if result.ok:
        print(f"{label}: evaluated, {len(result.scalars)} scalars", flush=True)
    else:
        print(f"{label}: evaluation error: {result.error}", flush=True)


def _print_evaluations(summary: EvalSummary) -> None:
    """The summary line of the evaluations; nothing when no task of the planned runs is evaluated."""
    if not summary.results and not summary.skipped:
        return
    up_to_date = sum(skip.reason == "up to date" for skip in summary.skipped)
    print(f"eval: {len(summary.results) - summary.failed} checkpoints evaluated, {up_to_date} up to date, "
          f"{summary.failed} failed, {len(summary.skipped) - up_to_date} skipped")
    for skip in summary.skipped:
        if skip.reason != "up to date":
            print(f"{_label(skip.run_id, skip.checkpoint)}: evaluation skipped, {skip.reason}")


def _print_overview(result: OverviewResult) -> None:
    label = _label(result.run_id, result.checkpoint)
    if result.ok:
        print(f"{label}: overview {result.file}", flush=True)
    else:
        print(f"{label}: overview error: {result.file}: {result.error}", flush=True)


def _print_overview_skips(skipped: Iterable[Skipped]) -> None:
    for skip in skipped:
        if skip.reason != "up to date":
            print(f"{_label(skip.run_id, skip.checkpoint)}: overview skipped, {skip.reason}")


def _print_overviews(summary: OverviewSummary) -> None:
    """The summary line of the overviews; nothing when no task of the planned runs has one."""
    if not summary.results and not summary.skipped:
        return
    up_to_date = sum(skip.reason == "up to date" for skip in summary.skipped)
    print(f"overview: {len(summary.results) - summary.failed} visualizations rendered, {up_to_date} up to date, "
          f"{summary.failed} failed, {len(summary.skipped) - up_to_date} skipped")
    _print_overview_skips(summary.skipped)


def _interrupt(signum, frame) -> None:
    raise KeyboardInterrupt


def _open_index_to_read(settings: Settings) -> IndexStore | None:
    """The index for a command that only reads it; None (with the reason printed) when this
    version's index is missing or damaged. Nothing is created or deleted: a running server may
    still use the index of its own version."""
    try:
        return IndexStore(settings.index_dir, create=False)
    except OutdatedIndex as e:
        print(f'render: {e}; restart the service (or run "tracker index") first')
    except DamagedIndex as e:
        print(f"render: {e}; {REBUILD_HINT}")
    return None


def _render(settings: Settings, *, force_overview: bool = False, force_eval: bool = False, **filters) -> int | None:
    """Render, then make the overviews of the checkpoints of the same runs and evaluate them, and
    print the outcome. Returns the number of failed renders, overviews and evaluations; None when no
    render could be started (the reason is printed). `force_overview` makes again the overviews that
    are up to date, `force_eval` evaluates again what is up to date. A SIGTERM is handled like
    Ctrl-C, so that the play, overview and evaluation processes are stopped too."""
    store = _open_index_to_read(settings)
    if store is None:
        return None
    deleted = _deleted_run_ids(settings)
    started = time.time()
    previous = signal.signal(signal.SIGTERM, _interrupt)
    try:
        try:
            summary = render_all(settings, store, on_result=_print_result, deleted=deleted, **filters)
        except (RuntimeError, RenderBusy) as e:
            print(f"render: {e}")
            return None
        _print_summary(summary)
        same_runs = dict(run=filters.get("run"), experiment=filters.get("experiment"), deleted=deleted,
                         render_started=started)
        try:
            overviews = overview_all(settings, store, force=force_overview, on_result=_print_overview, **same_runs)
        except (RuntimeError, RenderBusy) as e:
            print(f"overview: {e}")
            return summary.failed + 1
        _print_overviews(overviews)
        try:
            evaluations = evaluate_all(settings, store, force=force_eval, on_result=_print_evaluation, **same_runs)
        except (RuntimeError, RenderBusy) as e:
            print(f"eval: {e}")
            return summary.failed + overviews.failed + 1
    finally:
        signal.signal(signal.SIGTERM, previous)
        store.close()
    _print_evaluations(evaluations)
    return summary.failed + overviews.failed + evaluations.failed


def _cmd_render(settings: Settings, args: argparse.Namespace) -> int:
    filters = dict(run=args.run, experiment=args.experiment, episodes=args.episodes, force=args.force)
    if args.dry_run:
        store = _open_index_to_read(settings)
        if store is None:
            return 1
        try:
            deleted = _deleted_run_ids(settings)
            jobs, skipped = plan_renders(settings, store, deleted=deleted, **filters)
            overviews, overviews_skipped = plan_overviews(settings, store, run=args.run, experiment=args.experiment,
                                                          force=args.force_overview, deleted=deleted)
            evaluations, _ = plan_evaluations(settings, store, run=args.run, experiment=args.experiment,
                                              force=args.force_eval, deleted=deleted)
        except RuntimeError as e:
            print(f"render: {e}")
            return 1
        finally:
            store.close()
        for job in jobs:
            _print_job(job)
        for skip in skipped:
            _print_skip(skip)
        for overview in overviews:
            line = (f"{_label(overview.render.run_id, overview.render.checkpoint.name)}: overview {overview.file}, "
                    f"{overview.reason}, task {overview.render.task}")
            print(f"{line}, overrides: {' '.join(overview.render.overrides)}" if overview.render.overrides else line)
        _print_overview_skips(overviews_skipped)
        for job in evaluations:
            line = f"{_label(job.run_id, job.checkpoint.name)}: evaluate, task {job.task}"
            print(f"{line}, overrides: {' '.join(job.overrides)}" if job.overrides else line)
        return 0
    failed = _render(settings, force_overview=args.force_overview, force_eval=args.force_eval, **filters)
    return 1 if failed is None or failed else 0


def _cmd_render_try(settings: Settings, args: argparse.Namespace) -> int:
    """Render one checkpoint of one run into `--out`, as the render would, but nothing is placed or
    recorded. Exit code 0 when every visualization was written."""
    store = _open_index_to_read(settings)
    if store is None:
        return 1
    try:
        jobs, skipped = plan_renders(settings, store, run=args.run, force=True, deleted=_deleted_run_ids(settings))
    except RuntimeError as e:
        print(f"render: {e}")
        return 1
    finally:
        store.close()
    job = next((job for job in jobs if job.run_id == args.run and job.checkpoint.name == args.checkpoint), None)
    if job is None:
        reasons = [skip.reason for skip in skipped if skip.run_id == args.run]
        print(f"render: no render of {args.run} @ {args.checkpoint} can be planned"
              + (f": {'; '.join(reasons)}" if reasons else " (not a kept checkpoint of a run in the index)"))
        return 1
    _print_job(job)
    result = try_job(settings, job, Path(args.out))
    if not result.ok:
        print(f"render: failed: {result.error}")
        print(f"render: the play script's log: {Path(args.out) / 'play.log'}")
        return 1
    print(f"render: ok, {len(result.rendered)} visualizations in {args.out}"
          + (f", diverged: {', '.join(result.diverged)}" if result.diverged else "")
          + (f", no frames: {', '.join(result.no_frames)}" if result.no_frames else ""))
    return 0


def _cmd_render_fix(settings: Settings, args: argparse.Namespace) -> int:
    """One pass of the render fixer in the foreground; `--dry-run` lists what it would investigate."""
    if settings.render is None or settings.render.fix is None:
        print("render-fix: config.toml has no [render.fix] section")
        return 1
    store = _open_index_to_read(settings)
    if store is None:
        return 1
    annotations = AnnotationStore(settings.annotations_db, settings.backups_dir, keep_backups=settings.backups_keep)
    try:
        if args.dry_run:
            groups = due_groups(settings, store, annotations.deleted_run_ids(), time.time())
            for group in groups:
                print(f"{len(group.checkpoints)} checkpoints, lab commit {group.lab_commit}: {group.error}")
                for checkpoint in group.checkpoints:
                    print(f"  {_label(checkpoint.run_id, checkpoint.checkpoint)}")
            print(f"render-fix: {len(groups)} errors to investigate"
                  + (f" (at most {MAX_FIXES_PER_PASS} per pass)" if len(groups) > MAX_FIXES_PER_PASS else ""))
            return 0
        records = RenderFixer(settings, store, annotations).run_pass()
    finally:
        annotations.close()
        store.close()
    for record in records:
        print(f"{record['id']}: {record['status']}: {record.get('summary') or record.get('failure') or ''}")
        for name, branch in record.get("branches", {}).items():
            print(f"  {name}: branch {branch['branch']}; to apply: {branch['apply']}")
    print(f"render-fix: {len(records)} investigations; records in {fixes_dir(settings)}")
    return 1 if any(record["status"] == "failed" for record in records) else 0


def _point_at_fix(args: argparse.Namespace) -> Callable[[dict], None]:
    """The change `render-try` makes to the config file's content: the lab checkout, the lab folder
    and the lab's record of key changes as named by its options, and `--python-path` in front of the
    play script's PYTHONPATH. The lab's Python stays the configured one."""

    def patch(raw: dict) -> None:
        render = raw.get("render")
        if not isinstance(render, dict):
            return  # the config check reports it
        if args.lab_dir is not None:
            if isinstance(render.get("python"), str) and isinstance(render.get("lab_dir"), str):
                python = Path(render["python"]).expanduser()
                if not python.is_absolute():
                    python = Path(render["lab_dir"]).expanduser() / python
                render["python"] = str(python)
            render["lab_dir"] = args.lab_dir
        if args.python_path:
            env = render.setdefault("env", {})
            if isinstance(env, dict):
                env["PYTHONPATH"] = os.pathsep.join(args.python_path)
        lab = raw.setdefault("lab", {})
        if isinstance(lab, dict):
            if args.lab_folder is not None:
                lab["path"] = args.lab_folder
            if args.key_changes is not None:
                lab["key_changes"] = args.key_changes

    return patch


def _positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return value


def _cmd_serve(settings: Settings, args: argparse.Namespace) -> int:
    """Serve while holding the server lock, taken before the app opens (and migrates) the stores."""
    lock = try_lock(server_lock_path(settings))
    if lock is None:
        raise Refused(f"another server is running on {settings.state_dir} (the service, or another `tracker serve`)")
    with lock:
        # The tracker's own log lines (sync results, failed jobs); uvicorn configures its loggers itself.
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
        # tensorboard's event reader logs a line per run and index build at INFO.
        logging.getLogger("tensorboard").setLevel(logging.WARNING)
        # uvicorn's request lines would show the token of an opened access link.
        logging.getLogger("uvicorn.access").addFilter(HIDE_TOKEN)
        # Not the access link: the service log is readable by more accounts than the token file.
        log.info("open the dashboard at %s%s", server_address(settings),
                 " (run `tracker url` for the access link)" if settings.require_token else "")
        # A chat's pending approval holds its `/mcp` request open for up to an hour; a stop or restart
        # waits at most 5 s for open requests, then cancels them.
        uvicorn.run(create_app(settings, frontend_dir=find_frontend()), host=settings.host, port=settings.port,
                    timeout_graceful_shutdown=5)
    return 0


def _cmd_url(settings: Settings, args: argparse.Namespace) -> int:
    """Print the dashboard's address: the access link when `[server] token` is on (see `tracker.api.auth`)."""
    print(dashboard_url(settings))
    return 0


def _cmd_backup(settings: Settings, args: argparse.Namespace) -> int:
    store = AnnotationStore(settings.annotations_db, settings.backups_dir, keep_backups=settings.backups_keep)
    try:
        path = store.backup_if_changed()
    finally:
        store.close()
    print(path if path is not None else "no changes")
    return 0


def example_config_path(package_dir: Path = PACKAGE_DIR) -> Path:
    """The example config: the copy bundled in the installed package, else `config.example.toml` of
    the source checkout the package runs from (`<repo>/src/tracker`)."""
    bundled = package_dir / EXAMPLE_CONFIG
    return bundled if bundled.is_file() else package_dir.parents[1] / EXAMPLE_CONFIG


def _cmd_init(args: argparse.Namespace) -> int:
    """Write the example config to PATH, else to `--config`, else to the default path; never overwrite."""
    given = args.path or args.config
    path = Path(given).expanduser() if given is not None else default_config_path()
    if path.exists():
        print(f"tracker: {path} exists; not overwritten", file=sys.stderr)
        return 1
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(example_config_path().read_text())
    serve = "tracker serve" if path.absolute() == config_path().absolute() else f"tracker --config {path} serve"
    print(f"wrote {path}\nnext:\n  1. edit the values marked CHANGE in it\n  2. {serve}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tracker", description="Experiment tracking dashboard.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {importlib.metadata.version('tracker')}")
    parser.add_argument("--config", metavar="PATH", help="the config file (default: $TRACKER_CONFIG, else"
                        " ./config.toml, else ~/.config/experiment-tracker/config.toml)")
    commands = parser.add_subparsers(dest="command", required=True)
    sync = commands.add_parser("sync", help="mirror the ssh sources, update the index, then render new checkpoints")
    sync.add_argument("--no-render", action="store_true", help="do not render visualizations after the sync")
    sync.set_defaults(func=_cmd_sync)
    index = commands.add_parser("index", help="update the index from the mirror and local sources")
    index.add_argument("--rebuild", action="store_true", help="delete the index first and build it from scratch")
    index.set_defaults(func=_cmd_index)
    render = commands.add_parser(
        "render", help="render visualizations (videos, images) of each run's kept checkpoints, then evaluate them")
    render.add_argument("--run", metavar="TEXT", help="only runs whose ID contains TEXT (all their kept checkpoints)")
    render.add_argument("--experiment", metavar="NAME", help="only runs of this experiment")
    render.add_argument("--episodes", type=_positive_int, metavar="N",
                        help="episodes per video, instead of the config's")
    render.add_argument("--force", action="store_true", help="render again even when the visualizations are up to date")
    render.add_argument("--force-overview", action="store_true",
                        help="make the overviews again even when they are up to date or failed before")
    render.add_argument("--force-eval", action="store_true",
                        help="evaluate again even when the evaluations are up to date")
    render.add_argument("--dry-run", action="store_true", help="print what would be rendered and render nothing")
    render.set_defaults(func=_cmd_render)
    render_fix = commands.add_parser(
        "render-fix", help="have Claude investigate and fix the renders that failed max_attempts times")
    render_fix.add_argument("--dry-run", action="store_true", help="list what would be investigated; ask nobody")
    render_fix.set_defaults(func=_cmd_render_fix)
    render_try = commands.add_parser(
        "render-try", help="render one checkpoint into a folder of its own, nothing placed or recorded (to try a fix)")
    render_try.add_argument("--run", required=True, metavar="RUN_ID", help="the run's ID")
    render_try.add_argument("--checkpoint", required=True, metavar="NAME", help="the checkpoint's file name")
    render_try.add_argument("--out", required=True, metavar="DIR", help="where the visualizations and the log go")
    render_try.add_argument("--lab-dir", metavar="DIR", help="the lab checkout to play in, instead of render.lab_dir")
    render_try.add_argument("--lab-folder", metavar="DIR", help="the lab folder, instead of lab.path")
    render_try.add_argument("--key-changes", metavar="FILE", help="the lab's record of key changes, instead of"
                            " lab.key_changes")
    render_try.add_argument("--python-path", action="append", default=[], metavar="DIR",
                            help="put in front of the play script's PYTHONPATH (repeatable)")
    render_try.set_defaults(func=_cmd_render_try)
    commands.add_parser("serve", help="serve the dashboard on the configured host and port"
                        ).set_defaults(func=_cmd_serve)
    commands.add_parser("url", help="print the dashboard's address; with [server] token, the link that lets you in"
                        ).set_defaults(func=_cmd_url)
    commands.add_parser("backup", help="back up the annotation database if it changed since the last backup"
                        ).set_defaults(func=_cmd_backup)
    init = commands.add_parser("init", help="write the example config to edit (needs no config)")
    init.add_argument("path", nargs="?", metavar="PATH",
                      help="where to write it (default: --config, else ~/.config/experiment-tracker/config.toml)")
    args = parser.parse_args(argv)
    if args.command == "init":
        return _cmd_init(args)
    try:
        path = config_path(Path(args.config) if args.config is not None else None)
    except ConfigError as e:
        print(f"tracker: {e}", file=sys.stderr)
        return 2
    try:
        settings = (load_settings(path, patch=_point_at_fix(args)) if args.command == "render-try"
                    else load_settings(path))
    except ConfigError as e:
        print(f"tracker: {path}: {e}", file=sys.stderr)
        return 2
    # Child processes (the render the server starts after a sync) read the same file, wherever they run.
    os.environ["TRACKER_CONFIG"] = str(path.absolute())
    try:
        return args.func(settings, args)
    except (Refused, SchemaVersionError, TokenFileError) as e:
        print(f"tracker: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
