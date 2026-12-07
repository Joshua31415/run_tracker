"""Mirror ssh sources into the local mirror with rsync, keeping only the checkpoints of each run that count.

Per ssh source, the run transfer:
1. rsync the runs folder without checkpoints and without the skipped folders;
2. list the source's checkpoints, copy those of each run that count (the latest, plus those at
   multiples of `[sync] checkpoint_every`; see `tracker.adapters.kept_checkpoints`), then, once
   all of them are in the mirror, delete the run's other mirrored checkpoints. The mirror's highest
   iteration and its checkpoints at multiples of `checkpoint_every` stay even when the source no
   longer has them. A run the source lists no checkpoint for keeps what the mirror has.
   A checkpoint is a file the adapter's `checkpoint_glob` matches, which may name a subfolder of
   the run folder. A run format without checkpoints has no step 2: step 1 copies every file.
Then, only if the run transfer worked, the auxiliary steps of the source's job launcher (see
`tracker.launchers`), each on its own: folders to mirror (e.g. job logs and job scripts) and
read-only commands whose output is saved (e.g. job states).

The run transfer alone decides whether the sync worked (`last_success`, `last_error`). A failed
auxiliary step is logged and noted in `last_warning`; the other steps still run.

Nothing is ever deleted on the source, no rsync runs with `--delete`, and no run folder is removed
from the mirror. ssh sources are not synced while `require_mount` is not mounted. `local` sources
are read in place and copy nothing. The outcome per source is kept in
`<index_dir>/sync_state.json`.

Between syncs, `ask_job_running` asks an ssh source's host whether a job runs (see
`tracker.scheduler`). It records nothing.

The commands run through `tracker.remote`: all ssh calls to a host, here and on the Cluster page
(`tracker.cluster`), share one connection, so a sync logs in once instead of once per step. A login
the host refuses before it starts (e.g. a cluster's login nodes under load:
"kex_exchange_identification: Connection reset by peer") is tried again a few times.
"""

from __future__ import annotations

import json
import logging
import re
import shlex
import time
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath

from tracker.adapters import RunFormatAdapter, checkpoint_files, checkpoint_run, kept_checkpoints, pick_checkpoints
from tracker.config import Settings, SourceCfg
from tracker.files import write_json
from tracker.launchers import Mirror, Query, source_launcher
from tracker.remote import CommandFailed, error_text, failure_message, run_command, ssh_base

# rsync gives up after this many seconds without any data moving.
RSYNC_IO_TIMEOUT_S = 120
# The check whether a job runs (`ask_job_running`) is one short command.
CHECK_TIMEOUT_S = 2 * 60
# rsync's "some source files vanished": normal while runs on the source are live, not an error.
RSYNC_VANISHED = 24
# find's exit code when some paths could not be read, e.g. a folder removed during the walk.
FIND_PARTIAL = 1
STATE_FILE = "sync_state.json"

log = logging.getLogger(__name__)


@dataclass
class SyncState:
    source: str
    kind: str
    last_attempt: float | None
    last_success: float | None
    last_error: str | None  # why the last attempt failed; None when it worked
    last_warning: str | None = None  # the auxiliary steps that failed in the last attempt: "<step>: <error>; ..."


class CheckFailed(Exception):
    """The host could not be asked whether a job runs (see `ask_job_running`); the message says why."""


def _dir(path: str) -> str:
    """`path` with exactly one trailing slash, so rsync copies the folder's contents."""
    return path.rstrip("/") + "/"


def _remote(src: SourceCfg, path: str) -> str:
    return f"{src.host}:{_dir(path)}" if src.host else _dir(path)


def _rsync(settings: Settings, src: SourceCfg, *args: str, stdin: str | None = None) -> None:
    cmd = ["rsync", "-rt", f"--timeout={RSYNC_IO_TIMEOUT_S}"]
    if src.host:
        cmd += ["-e", shlex.join(ssh_base(settings))]
    run_command(cmd + list(args), stdin=stdin, ok_codes=(0, RSYNC_VANISHED))


def _list_checkpoints(settings: Settings, src: SourceCfg, adapter: RunFormatAdapter) -> list[str]:
    """Checkpoint paths relative to `runs_path`, without skipped folders and without login banners.
    find lists the files named like the last part of the adapter's `checkpoint_glob`; only those
    whose path matches the whole pattern, below a folder of `runs_path`, are kept.

    find exits 1 when part of the tree could not be read (normal while runs are live); that
    counts as success if it still listed at least one checkpoint."""
    root = _dir(src.runs_path)
    find = ["find", root]
    for name in src.skip:  # do not walk skipped folders; -path takes a glob pattern
        find += ["-path", _glob_escape(root + name), "-prune", "-o"]
    find += ["-name", PurePosixPath(adapter.checkpoint_glob).name, "-printf", "%P\\n"]
    proc = run_command(_on_host(settings, src, tuple(find)), ok_codes=(0, FIND_PARTIAL))
    paths = []
    for line in proc.stdout.splitlines():
        path = PurePosixPath(line)
        run = checkpoint_run(path, adapter)
        if (path.is_absolute() or ".." in path.parts or run is None or not run.parts
                or path.parts[0] in src.skip):
            continue
        paths.append(line)
    if proc.returncode != 0 and not paths:
        raise CommandFailed(failure_message(proc, "find"))
    return paths


def _glob_escape(text: str) -> str:
    """`text` as a find glob pattern that matches only itself."""
    return re.sub(r"([*?\[\]\\])", r"\\\1", text)


def _sync_checkpoints(settings: Settings, src: SourceCfg, adapter: RunFormatAdapter, dest: Path,
                      skipped_runs: list[str]) -> None:
    every = settings.sync_checkpoint_every
    listed = [rel for rel in _list_checkpoints(settings, src, adapter)
              if not any(rel.startswith(f"{run}/") for run in skipped_runs)]
    picked = pick_checkpoints(listed, adapter, every)
    if not picked:
        return
    _rsync(settings, src, "--files-from=-", _remote(src, src.runs_path), _dir(str(dest)),
           stdin="".join(f"{rel}\n" for rel in picked))
    by_run: dict[Path, set[Path]] = {}
    for rel in picked:
        run = checkpoint_run(PurePosixPath(rel), adapter)  # set: `pick_checkpoints` keeps only checkpoints
        by_run.setdefault(dest / run, set()).add(dest / rel)
    for run_dir, paths in by_run.items():
        if not all(path.is_file() for path in paths):
            continue  # only delete once every checkpoint of the run that counts is here
        keep = paths | set(kept_checkpoints(run_dir, adapter, every))
        for path in checkpoint_files(run_dir, adapter):
            if path not in keep:
                path.unlink()


def _transfer_runs(settings: Settings, src: SourceCfg, exclude: frozenset[str]) -> None:
    adapter = src.run_format
    dest = settings.mirror_runs / src.name
    dest.mkdir(parents=True, exist_ok=True)
    # Run folders (relative to the source's runs folder) that are not copied: deleted in the dashboard.
    skipped_runs = sorted(run_id.removeprefix(f"{src.name}/") for run_id in exclude
                          if run_id.startswith(f"{src.name}/"))
    # A skipped folder name counts at the top and inside a worktree folder (see `tracker.indexer`).
    # A checkpoint pattern with a "/" matches the end of a path, each `*` within one folder name.
    excludes = ([f"--exclude={adapter.checkpoint_glob}"] if adapter.checkpoint_glob else []) + (
        [f"--exclude={where}{_glob_escape(name)}/" for name in src.skip for where in ("/", "/*/")]
        + [f"--exclude=/{_glob_escape(rel)}/" for rel in skipped_runs])
    _rsync(settings, src, "--prune-empty-dirs", *excludes, _remote(src, src.runs_path), _dir(str(dest)))
    if adapter.checkpoint_glob:  # else every file was copied above
        _sync_checkpoints(settings, src, adapter, dest, skipped_runs)


def _on_host(settings: Settings, src: SourceCfg, command: tuple[str, ...]) -> list[str]:
    """`command` run on the source's host (through ssh), or here for a source without a host."""
    # ssh hands its arguments to the remote shell as one string, so quote them for that shell.
    return ssh_base(settings) + [src.host, shlex.join(command)] if src.host else list(command)


def _run_step(settings: Settings, src: SourceCfg, step: Mirror | Query) -> None:
    if isinstance(step, Mirror):
        step.dest.mkdir(parents=True, exist_ok=True)
        # Like the rest of the mirror, no file is ever removed here.
        files = [f"--include={step.include}", "--exclude=*"] if step.include is not None else []
        if step.subfolder is not None:
            sub = _glob_escape(step.subfolder)
            files = ["--prune-empty-dirs", "--include=/*/", f"--include=/*/{sub}/",
                     f"--include=/*/{sub}/{step.include or '*'}", "--exclude=*"]
        _rsync(settings, src, *files, _remote(src, step.remote_path), _dir(str(step.dest)))
    else:
        step.save(run_command(_on_host(settings, src, step.command)).stdout)


def _run_auxiliary_steps(settings: Settings, src: SourceCfg) -> str | None:
    """Run every auxiliary step, also after one failed. Returns the failures as "<step>: <error>",
    joined with "; "; None when all worked."""
    launcher = source_launcher(src)
    if launcher is None:
        return None
    try:
        steps = tuple(launcher.sync_steps(settings, src))
    except Exception as e:  # a bug in the launcher's code: the run transfer must still be recorded
        log.warning("sync of %s: the launcher's sync steps failed: %s", src.name, error_text(e), exc_info=True)
        return f"the launcher's sync steps: {error_text(e)}"
    warnings = []
    for step in steps:
        try:
            _run_step(settings, src, step)
        except Exception as e:  # also a bug in the launcher's code: the run transfer must still be recorded
            error = error_text(e)
            # The traceback only where the cause is not a command or file error.
            log.warning("sync of %s: %s failed: %s", src.name, step.name, error,
                        exc_info=not isinstance(e, (CommandFailed, OSError)))
            warnings.append(f"{step.name}: {error}")
    return "; ".join(warnings) or None


def _state_path(settings: Settings) -> Path:
    return settings.index_dir / STATE_FILE


def _read_states(settings: Settings) -> dict[str, dict]:
    """The saved states by source name. A missing, unreadable or corrupt file counts as no state
    yet; the next sync rewrites it."""
    path = _state_path(settings)
    if not path.is_file():
        return {}
    try:
        states = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # ValueError covers JSON and UTF-8 decode errors
        return {}
    return states if isinstance(states, dict) else {}


def _write_states(settings: Settings, states: dict[str, dict]) -> None:
    write_json(_state_path(settings), states, indent=2)


def _state_for(src: SourceCfg, saved: dict[str, dict]) -> SyncState:
    raw = saved.get(src.name)
    if not isinstance(raw, dict):
        raw = {}
    return SyncState(source=src.name, kind=src.kind, last_attempt=raw.get("last_attempt"),
                     last_success=raw.get("last_success"), last_error=raw.get("last_error"),
                     last_warning=raw.get("last_warning"))


def sync_source(settings: Settings, src: SourceCfg, *, now: float | None = None,
                exclude: frozenset[str] = frozenset()) -> SyncState:
    """Sync one source and record the outcome. A failed run transfer sets `last_error` and keeps
    the previous `last_success`; it does not raise. Failed auxiliary steps set `last_warning` only.
    Runs whose ID is in `exclude` (deleted in the dashboard) are not copied."""
    now = time.time() if now is None else now
    saved = _read_states(settings)
    state = _state_for(src, saved)
    state.last_attempt = now
    state.last_warning = None
    if src.kind == "ssh" and not settings.data_root_available():
        # Without the disk, rsync would fill the empty mount point folder on the system disk.
        state.last_error = f"data disk is not mounted: {settings.require_mount}"
    else:
        try:
            if src.kind == "ssh":
                _transfer_runs(settings, src, exclude)
        except (CommandFailed, OSError) as e:
            state.last_error = error_text(e)
        else:
            state.last_success = now
            state.last_error = None
            if src.kind == "ssh":
                state.last_warning = _run_auxiliary_steps(settings, src)
    saved[src.name] = asdict(state)
    _write_states(settings, saved)
    if state.last_error is None:
        log.info("sync of %s: ok", src.name)
    else:
        log.warning("sync of %s failed: %s", src.name, state.last_error)
    return state


def ask_job_running(settings: Settings, src: SourceCfg) -> bool | None:
    """Whether a job runs now on the ssh source's host, as its job launcher's read-only check tells
    (one command). None when the source has no launcher. Writes nothing: neither the sync state nor
    the saved job states. Raises `CheckFailed` when the host could not be asked."""
    launcher = source_launcher(src)
    if launcher is None:
        return None
    check = launcher.running_check()
    try:
        output = run_command(_on_host(settings, src, check.command), timeout_s=CHECK_TIMEOUT_S).stdout
    except CommandFailed as e:
        raise CheckFailed(error_text(e)) from e
    return check.any_running(output)


def sync_all(settings: Settings, *, exclude: frozenset[str] = frozenset()) -> list[SyncState]:
    return [sync_source(settings, src, exclude=exclude) for src in settings.sources]


def load_sync_states(settings: Settings) -> list[SyncState]:
    """One state per configured source; a source that never synced has all times `None`."""
    saved = _read_states(settings)
    return [_state_for(src, saved) for src in settings.sources]
