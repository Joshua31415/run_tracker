"""Claude's fixes of failed renders, with `[render.fix]` in config.toml.

A checkpoint whose render failed `[render] max_attempts` times with the same setup is skipped as
"failed before" (see `tracker.render`). After each sync and index job the server looks for such
checkpoints (`given_up`, the render's own plan) and groups them by their error with numbers and
paths left out (`error_key`), together with the lab commit: one cause often fails many runs.

For each group not investigated yet (`RenderFixer.run_pass`, at most `MAX_PER_PASS` per pass, one
at a time), Claude Code (`claude -p`, `[render.fix] model`) investigates and fixes the cause:

- The tracker's checkout and the lab's checkout each get a git worktree in the fix's folder
  (`<state_dir>/render_fixes/<id>/`) on a new branch `render-fix/<id>`. The branch starts from a
  commit of the checkout as it is, uncommitted and untracked files included (`snapshot`), since the
  render used those. The checkouts themselves, their index and their working tree are not changed.
- Claude may edit only the two worktrees: it works in the tracker's (`--add-dir` the lab's) with
  `--permission-mode acceptEdits`; edits of the checkouts and the data are denied. It may read the
  checkouts, the data, the render logs, run read-only git commands, and two scripts of the fix's
  folder: `try-render <run id> <checkpoint>` renders a failed checkpoint with the worktrees' code
  into `tries/` (`tracker render-try`; nothing is placed or recorded), `tracker-tests [args]` runs
  the tracker's tests on the tracker's worktree. Its answer follows `ANSWER_SCHEMA`.
- Then each worktree's changes are committed to its branch with Claude's message and the worktrees
  are removed; a branch without a change is deleted. The record `fix.json` says what was found,
  the branches, their base commit and how to apply each fix to the checkout (`git diff <base>
  <branch> | git apply`, which works on a checkout with uncommitted changes).

A group is not investigated again while its record exists, except after a failed investigation (the
CLI failed, timed out, or gave no answer) once `RETRY_AFTER_S` passed, and after an interrupted one
(the server stopped while Claude worked: such records are marked at the next start). Once a lab fix
is committed in the lab, the render tries the checkpoints again by itself (another lab commit);
after a fix of the tracker only, `tracker render --force --run <run>` does.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from tracker.annotations import AnnotationStore
from tracker.config import RenderFixCfg, Settings, config_path
from tracker.files import write_json
from tracker.index import IndexStore
from tracker.locks import try_lock
from tracker.render import plan_renders, read_lab_commit
from tracker.visualizations import visualization_dir

log = logging.getLogger(__name__)

FIXES_DIR = "render_fixes"  # under the state folder, one folder per investigation
RECORD_FILE = "fix.json"
LOCK_FILE = "fix.lock"  # held by a pass (`RenderFixer.run_pass`), in the server or `tracker render-fix`
BRANCH_PREFIX = "render-fix/"
FAILED_BEFORE = "failed before: "  # how the render's plan names a checkpoint it skips after `max_attempts`
MAX_PER_PASS = 3  # investigations started by one pass; the next pass takes the rest
MAX_RUNS_IN_PROMPT = 20
RETRY_AFTER_S = 6 * 3600  # a failed investigation is tried again after this
GIT_TIMEOUT_S = 300
_DRAIN_TIMEOUT_S = 10
_TAIL = 2000

# Record states. `running` while Claude works; `interrupted` when the server stopped meanwhile.
RUNNING, FIXED, NOT_FIXED, FAILED, INTERRUPTED = "running", "fixed", "not fixed", "failed", "interrupted"

ANSWER_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "description": "One line: the cause and what was done."},
        "diagnosis": {"type": "string", "description": "Markdown: what failed, the root cause, the evidence."},
        "cause": {"type": "string", "enum": ["tracker", "lab", "tracker and lab", "run data", "environment",
                                             "unknown"]},
        "fixed": {"type": "boolean", "description": "Whether the worktrees now hold a fix of the cause."},
        "verified": {"type": "boolean", "description": "Whether try-render succeeded with the fix."},
        "verification": {"type": "string", "description": "What was run to check the fix, and its outcome."},
        "commit_message": {"type": "string", "description": "Commit message for the changes in the worktrees."},
        "follow_up": {"type": "string", "description": "What the user still has to do or decide; empty if nothing."},
    },
    "required": ["summary", "diagnosis", "cause", "fixed", "verified", "verification", "commit_message",
                 "follow_up"],
    "additionalProperties": False,
}


class FixError(Exception):
    """An investigation could not be run, or gave no usable answer."""


@dataclass(frozen=True)
class GivenUp:
    """A checkpoint the render skips because it failed `max_attempts` times."""

    run_id: str
    checkpoint: str
    error: str


@dataclass(frozen=True)
class Group:
    """Given-up checkpoints with the same error (`error_key`) at the same lab commit."""

    key: str
    error: str  # the first checkpoint's error
    lab_commit: str | None
    checkpoints: tuple[GivenUp, ...]


def given_up(settings: Settings, store: IndexStore, deleted: frozenset[str] = frozenset()) -> list[GivenUp]:
    """The checkpoints the next render skips as "failed before", as its plan says."""
    _, skipped = plan_renders(settings, store, deleted=deleted)
    return [GivenUp(skip.run_id, skip.checkpoint, skip.reason.removeprefix(FAILED_BEFORE))
            for skip in skipped if skip.checkpoint is not None and skip.reason.startswith(FAILED_BEFORE)]


_PATH = re.compile(r"\S*/\S*")
_NUMBER = re.compile(r"\d+")


def error_key(error: str) -> str:
    """The error without what differs between runs: paths, then numbers."""
    return _NUMBER.sub("#", _PATH.sub("<path>", error)).strip()


def group(checkpoints: list[GivenUp], lab_commit: str | None) -> list[Group]:
    """The checkpoints by error key, in the order of each key's first checkpoint."""
    by_key: dict[str, list[GivenUp]] = {}
    for checkpoint in checkpoints:
        by_key.setdefault(error_key(checkpoint.error), []).append(checkpoint)
    return [Group(key=hashlib.sha256(f"{lab_commit}\n{key}".encode()).hexdigest()[:12], error=members[0].error,
                  lab_commit=lab_commit, checkpoints=tuple(members)) for key, members in by_key.items()]


# --- the records -----------------------------------------------------------------------------------

def fixes_dir(settings: Settings) -> Path:
    return settings.state_dir / FIXES_DIR


def read_records(settings: Settings) -> list[dict]:
    """Every investigation's record, the newest first; unreadable ones are left out."""
    records = []
    for path in fixes_dir(settings).glob(f"*/{RECORD_FILE}"):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(record, dict):
            records.append(record)
    return sorted(records, key=lambda record: str(record.get("started_at", "")), reverse=True)


def _write_record(folder: Path, record: dict) -> None:
    write_json(folder / RECORD_FILE, record, indent=2)


def mark_interrupted(settings: Settings) -> None:
    """Records still `running` (the server stopped while Claude worked) become `interrupted`; not
    while a pass holds the lock (its records are not interrupted)."""
    if not fixes_dir(settings).is_dir():
        return
    lock = try_lock(fixes_dir(settings) / LOCK_FILE)
    if lock is None:
        return
    with lock:
        for record in read_records(settings):
            if record.get("status") == RUNNING and isinstance(record.get("id"), str):
                record["status"] = INTERRUPTED
                with contextlib.suppress(OSError):
                    _write_record(fixes_dir(settings) / record["id"], record)


def is_due(group: Group, records: list[dict], now: float) -> bool:
    """Whether `group` is to be investigated: no record of its key, or only interrupted ones, or
    failed ones older than `RETRY_AFTER_S`."""
    for record in records:
        if record.get("key") != group.key:
            continue
        status = record.get("status")
        if status == INTERRUPTED:
            continue
        if status == FAILED and now - float(record.get("started_ts") or 0) > RETRY_AFTER_S:
            continue
        return False
    return True


# --- git -------------------------------------------------------------------------------------------

def _git(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    try:
        done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                              timeout=GIT_TIMEOUT_S, env={**os.environ, **(env or {})})
    except (OSError, subprocess.SubprocessError) as e:
        raise FixError(f"git {args[0]} in {repo} failed: {e}") from e
    if done.returncode != 0:
        raise FixError(f"git {args[0]} in {repo} failed: {(done.stderr or done.stdout).strip()[-_TAIL:]}")
    return done.stdout.strip()


def snapshot(repo: Path) -> str:
    """A commit of the checkout `repo` as it is: HEAD when nothing is changed, else a commit on top of
    HEAD with the changed and untracked (not ignored) files. Made with an index of its own, so the
    checkout's index and working tree stay as they are."""
    head = _git(repo, "rev-parse", "HEAD")
    with tempfile.TemporaryDirectory() as tmp:
        env = {"GIT_INDEX_FILE": str(Path(tmp) / "index")}
        _git(repo, "read-tree", "HEAD", env=env)
        _git(repo, "add", "-A", env=env)
        tree = _git(repo, "write-tree", env=env)
    if tree == _git(repo, "rev-parse", "HEAD^{tree}"):
        return head
    return _git(repo, "commit-tree", tree, "-p", head, "-m", "render fix: the checkout as the failed render used it")


def add_worktree(repo: Path, folder: Path, branch: str) -> str:
    """A worktree of `repo` in `folder` on the new branch `branch`, at `snapshot(repo)`; returns that commit."""
    base = snapshot(repo)
    _git(repo, "worktree", "add", "-b", branch, str(folder), base)
    return base


def commit_and_remove(repo: Path, folder: Path, branch: str, message: str) -> tuple[str | None, str | None]:
    """Commit everything changed in the worktree `folder` to `branch`, remove the worktree, and
    return (the commit, None); (None, None) when nothing changed: then the branch is deleted. When
    the checkout's commit hooks refuse the commit (a worktree lacks the submodules, for example), it
    is committed without them and the second value is the hooks' complaint."""
    commit, hook_failure = None, None
    try:
        _git(folder, "add", "-A")
        if _git(folder, "status", "--porcelain"):
            message = message or "Fix a failed render"
            try:
                _git(folder, "commit", "-m", message)
            except FixError as e:
                hook_failure = str(e)
                _git(folder, "commit", "--no-verify", "-m", message)
            commit = _git(folder, "rev-parse", "HEAD")
    finally:
        _git(repo, "worktree", "remove", "--force", str(folder))
        if commit is None:
            with contextlib.suppress(FixError):
                _git(repo, "branch", "-D", branch)
    return commit, hook_failure


# --- the investigation -----------------------------------------------------------------------------

def _inside(path: Path, root: Path) -> Path | None:
    """`path` relative to `root`, or None when it is not inside it."""
    try:
        return path.resolve().relative_to(root.resolve())
    except (ValueError, OSError):
        return None


@dataclass(frozen=True)
class Workspace:
    folder: Path  # the fix's folder
    tracker: Path  # the tracker's worktree
    lab: Path  # the lab's worktree
    tracker_repo: Path
    lab_repo: Path


def _moved(path: Path | None, space: Workspace) -> Path | None:
    """Where `path` of a checkout is in the worktrees; None when it is in neither checkout."""
    if path is None:
        return None
    for repo, worktree in ((space.lab_repo, space.lab), (space.tracker_repo, space.tracker)):
        relative = _inside(path, repo)
        if relative is not None:
            return worktree / relative
    return None


def write_scripts(settings: Settings, cfg: RenderFixCfg, space: Workspace) -> None:
    """`try-render` and `tracker-tests` in the fix's folder (see the module doc)."""
    python = shlex.quote(sys.executable)
    src = shlex.quote(str(space.tracker / "src"))
    command = [f"PYTHONPATH={src}", "exec", python, "-m", "tracker.cli",
               "--config", shlex.quote(str(Path(os.environ.get("TRACKER_CONFIG") or config_path()).absolute())),
               "render-try", '--run "$1"', '--checkpoint "$2"', '--out "$out"',
               "--lab-dir", shlex.quote(str(space.lab))]
    lab_folder = _moved(settings.profile.bridge.parent, space)
    if lab_folder is not None:
        command += ["--lab-folder", shlex.quote(str(lab_folder))]
    key_changes = _moved(settings.lab_key_changes, space)
    if key_changes is not None:
        command += ["--key-changes", shlex.quote(str(key_changes))]
    for folder in cfg.python_path:
        command += ["--python-path", shlex.quote(str(space.lab / folder))]
    tries = shlex.quote(str(space.folder / "tries"))
    scripts = {
        "try-render": ("#!/bin/sh\n"
                       "# Render one checkpoint with the worktrees' code: try-render <run id> <checkpoint file name>\n"
                       '[ $# -eq 2 ] || { echo "usage: try-render <run id> <checkpoint file name>" >&2; exit 2; }\n'
                       f'out={tries}/$(date +%Y%m%d-%H%M%S)\n'
                       + " ".join(command) + "\n"),
        "tracker-tests": ("#!/bin/sh\n"
                          "# The tracker's tests on the tracker's worktree: tracker-tests [pytest arguments]\n"
                          f"cd {shlex.quote(str(space.tracker))} && PYTHONPATH={src} exec {python} -m pytest \"$@\"\n"),
    }
    for name, text in scripts.items():
        path = space.folder / name
        path.write_text(text, encoding="utf-8")
        path.chmod(0o755)


def _run_lines(settings: Settings, store: IndexStore, group: Group) -> list[str]:
    lines = []
    for checkpoint in group.checkpoints[:MAX_RUNS_IN_PROMPT]:
        record = store.get_run(checkpoint.run_id)
        run_dir = None
        if record is not None:
            with contextlib.suppress(KeyError, ValueError):
                run_dir = settings.run_dir(settings.source(record.source), record.experiment, record.dir_name)
        lines.append(f"- run `{checkpoint.run_id}`, checkpoint `{checkpoint.checkpoint}`\n"
                     f"  - run folder (saved config in `params/`): `{run_dir}`\n"
                     f"  - visualization folder (`iter_<N>/render.json` holds the failure record): "
                     f"`{visualization_dir(settings, checkpoint.run_id)}`\n"
                     f"  - play script logs: `{settings.render_logs_dir / checkpoint.run_id}/`\n"
                     f"  - error: {checkpoint.error}")
    if len(group.checkpoints) > MAX_RUNS_IN_PROMPT:
        lines.append(f"- and {len(group.checkpoints) - MAX_RUNS_IN_PROMPT} more checkpoints with this error")
    return lines


def build_prompt(settings: Settings, store: IndexStore, group: Group, space: Workspace, bases: dict[str, str],
                 earlier: list[dict]) -> str:
    render = settings.render
    assert render is not None
    lab_folder = settings.profile.bridge.parent
    earlier_text = "\n\n".join(
        f"### Investigation {record.get('id')} ({record.get('status')})\n{record.get('diagnosis') or record.get('error')}"
        for record in earlier) or "None."
    return f"""\
The experiment dashboard renders videos of each training run's checkpoints by playing the policy in
the lab's simulator. The renders below failed {render.max_attempts} times with the same setup, so
the dashboard has stopped trying them. Find the root cause and fix it in the code, so that these
checkpoints render again.

## The failure

Error (shared by every checkpoint below, apart from paths and numbers):

```
{group.error}
```

Lab commit of the failed renders: `{group.lab_commit}`

{chr(10).join(_run_lines(settings, store, group))}

How rendering works, the failure records and the setup check are described in
`docs/rendering.md` of the tracker. The render runs `src/tracker/render_play.py` with the lab's
Python ({render.python}) in the lab checkout, with the lab folder's `bridge.py` and task hooks
(lab folder: `{lab_folder}`); the tracker plans it in `src/tracker/render.py`.

## Where you work

- `{space.tracker}`: a git worktree of the tracker (`{space.tracker_repo}`), your working
  directory. Its project instructions are in its CLAUDE.md.
- `{space.lab}`: a git worktree of the lab (`{space.lab_repo}`). Read its CLAUDE.md and AGENTS.md.
  Its git submodules are not checked out: read them in `{space.lab_repo}`; a fix inside a submodule
  cannot be committed here, so describe it in `follow_up` instead.
- Both worktrees start from the checkouts exactly as the failed renders used them, uncommitted
  changes included (base commits: tracker `{bases['tracker']}`, lab `{bases['lab']}`).

Edit files only in these two worktrees. You may read the checkouts, the run and visualization folders
and the logs above, but not change them. Do not commit: the changes left in the worktrees are
committed for you with your `commit_message`, and the user decides whether to apply them.

## Tools

- `{space.folder}/try-render <run id> <checkpoint file name>`: renders that checkpoint with the
  code of both worktrees, into `{space.folder}/tries/`. Nothing is placed or recorded. It takes
  minutes (simulator start-up). Run it on at least one failed checkpoint once you have a fix.
- `{space.folder}/tracker-tests [pytest arguments]`: the tracker's tests on the tracker's
  worktree. Run the tests of the parts you changed.
- Read-only git commands (`git log`, `git show`, `git diff`, `git blame`, also with `-C <path>`).

## What to do

1. Read the play script logs and the failure records; find what fails and why. Check whether the
   lab's code changed since the runs were trained (the lab's git history), whether the tracker
   replays the run's setup correctly, or whether the run's own files are at fault.
2. Fix the root cause with the smallest change that is right for all runs, where the cause is.
   Do not make the render skip or hide the check that fails, and do not change the config file.
   If the cause is not in code (a damaged checkpoint, a missing file, the machine), change
   nothing and explain.
3. Verify with `try-render`; with tracker changes, also run its tests.
4. Answer with the summary, the diagnosis (with the evidence: log lines, commits), the cause, whether
   it is fixed and verified, the commit message and what the user still has to do.

## Earlier investigations of this error

{earlier_text}
"""


def _allowed_tools(settings: Settings, space: Workspace) -> list[str]:
    render = settings.render
    assert render is not None
    readable = [space.tracker_repo, space.lab_repo, settings.data_root, settings.render_logs_dir, space.folder,
                settings.profile.bridge.parent]
    if settings.lab_key_changes is not None:
        readable.append(settings.lab_key_changes.parent)
    tools = ["Glob", "Grep", *(f"Read(/{path.resolve()}/**)" for path in readable)]
    tools += [f"Bash({space.folder}/try-render *)", f"Bash({space.folder}/tracker-tests*)"]
    for command in ("status", "log", "show", "diff", "blame"):
        tools.append(f"Bash(git {command}*)")
        for repo in (space.tracker, space.lab, space.tracker_repo, space.lab_repo):
            tools.append(f"Bash(git -C {repo} {command}*)")
    return tools


def _denied_tools(settings: Settings, space: Workspace) -> list[str]:
    denied = [f"{tool}(/{path.resolve()}/**)" for tool in ("Edit", "Write", "NotebookEdit")
              for path in (space.tracker_repo, space.lab_repo, settings.data_root)]
    return denied + ["Bash(git push*)", "Bash(git commit*)", "Bash(git checkout*)", "Bash(git reset*)"]


def _kill_group(proc: subprocess.Popen) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGKILL)


def call_claude(settings: Settings, cfg: RenderFixCfg, prompt: str, space: Workspace) -> dict:
    """Run Claude Code on `prompt` in the tracker's worktree and return its CLI output (JSON) with
    the answer under `structured_output`. Raises FixError when the CLI is not found, times out, fails
    or gives no answer. Its output and errors are kept in `claude.json` and `claude.err` of the fix's folder."""
    command = [str(cfg.claude), "-p", "--model", cfg.model, "--output-format", "json",
               "--json-schema", json.dumps(ANSWER_SCHEMA), "--permission-mode", "acceptEdits",
               "--add-dir", str(space.lab), "--max-budget-usd", f"{cfg.max_budget_usd:g}",
               "--no-session-persistence",
               "--allowedTools", *_allowed_tools(settings, space),
               "--disallowedTools", *_denied_tools(settings, space)]
    try:
        # Its own session, so that a timeout also kills what the CLI started (a try-render's simulator).
        proc = subprocess.Popen(command, cwd=space.tracker, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                                start_new_session=True)
    except FileNotFoundError:
        raise FixError(f"Claude CLI not found: {cfg.claude}") from None
    except OSError as e:
        raise FixError(f"could not start the Claude CLI: {e}") from None
    try:
        stdout, stderr = proc.communicate(prompt, timeout=cfg.timeout_minutes * 60)
    except BaseException as e:  # timed out, or interrupted
        _kill_group(proc)
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.communicate(timeout=_DRAIN_TIMEOUT_S)
        if isinstance(e, subprocess.TimeoutExpired):
            raise FixError(f"Claude CLI timed out after {cfg.timeout_minutes} min") from None
        raise
    with contextlib.suppress(OSError):
        (space.folder / "claude.json").write_text(stdout, encoding="utf-8")
        (space.folder / "claude.err").write_text(stderr, encoding="utf-8")
    try:
        output = json.loads(stdout)
    except json.JSONDecodeError:
        output = None
    if isinstance(output, dict) and output.get("is_error"):
        raise FixError(f"Claude answered with an error: {str(output.get('result') or output.get('subtype'))[:_TAIL]}")
    if proc.returncode != 0:
        raise FixError(f"Claude CLI exited with code {proc.returncode}: {(stderr.strip() or stdout.strip())[-_TAIL:]}")
    if not isinstance(output, dict) or not isinstance(output.get("structured_output"), dict):
        raise FixError(f"Claude gave no answer: {stdout.strip()[:200]!r}")
    return output


def _apply_command(repo: Path, base: str, branch: str) -> str:
    return f"git -C {shlex.quote(str(repo))} diff {base} {branch} | git -C {shlex.quote(str(repo))} apply"


def investigate(settings: Settings, store: IndexStore, group: Group, *, records: list[dict],
                call: Callable[[Settings, RenderFixCfg, str, Workspace], dict] = call_claude,
                clock: Callable[[], float] = time.time) -> dict:
    """Investigate `group` (see the module doc) and return its record, also when it failed."""
    render = settings.render
    assert render is not None and render.fix is not None
    cfg = render.fix
    started = clock()
    fix_id = f"{datetime.fromtimestamp(started).strftime('%Y%m%d-%H%M%S')}-{group.key[:6]}"
    folder = fixes_dir(settings) / fix_id
    folder.mkdir(parents=True, exist_ok=False)
    branch = BRANCH_PREFIX + fix_id
    space = Workspace(folder=folder, tracker=folder / "tracker", lab=folder / "lab",
                      tracker_repo=cfg.tracker_repo, lab_repo=render.lab_dir)
    record: dict = {
        "id": fix_id, "key": group.key, "status": RUNNING, "error": group.error, "lab_commit": group.lab_commit,
        "checkpoints": [{"run_id": c.run_id, "checkpoint": c.checkpoint} for c in group.checkpoints],
        "model": cfg.model, "started_at": datetime.fromtimestamp(started).isoformat(timespec="seconds"),
        "started_ts": started, "branches": {},
    }
    _write_record(folder, record)
    made: list[tuple[str, Path, Path]] = []  # (name, repo, worktree) of the worktrees made so far
    try:
        bases = {}
        for name, repo, worktree in (("tracker", space.tracker_repo, space.tracker), ("lab", space.lab_repo, space.lab)):
            bases[name] = add_worktree(repo, worktree, branch)
            made.append((name, repo, worktree))
        write_scripts(settings, cfg, space)
        earlier = [r for r in records if r.get("key") == group.key or r.get("error") == group.error]
        prompt = build_prompt(settings, store, group, space, bases, earlier)
        (folder / "prompt.md").write_text(prompt, encoding="utf-8")
        log.info("render fix %s: asking Claude (%s) about %d failed checkpoints: %s", fix_id, cfg.model,
                 len(group.checkpoints), group.error[:200])
        output = call(settings, cfg, prompt, space)
        answer = output["structured_output"]
        record.update({key: answer.get(key) for key in ANSWER_SCHEMA["properties"]})
        record["cost_usd"] = output.get("total_cost_usd")
        for name, repo, worktree in made:
            commit, hook_failure = commit_and_remove(repo, worktree, branch, str(answer.get("commit_message") or ""))
            if commit is not None:
                record["branches"][name] = {"repo": str(repo), "branch": branch, "base": bases[name],
                                            "commit": commit, "apply": _apply_command(repo, bases[name], branch)}
                if hook_failure is not None:
                    record["branches"][name]["hook_failure"] = hook_failure
        made = []
        record["status"] = FIXED if record["branches"] else NOT_FIXED
    except Exception as e:
        log.exception("render fix %s failed", fix_id)
        record["status"] = FAILED
        record["failure"] = str(e) or type(e).__name__
    finally:
        for _name, repo, worktree in made:  # left by a failure: remove them, keep nothing half done
            with contextlib.suppress(FixError):
                _git(repo, "worktree", "remove", "--force", str(worktree))
            with contextlib.suppress(FixError):
                _git(repo, "branch", "-D", branch)
        record["finished_at"] = datetime.fromtimestamp(clock()).isoformat(timespec="seconds")
        with contextlib.suppress(OSError):
            _write_record(folder, record)
    log.info("render fix %s: %s; %s", fix_id, record["status"], record.get("summary") or record.get("failure"))
    return record


def due_groups(settings: Settings, store: IndexStore, deleted: frozenset[str], now: float) -> list[Group]:
    """The groups of given-up checkpoints that are to be investigated now."""
    render = settings.render
    if render is None:
        return []
    checkpoints = given_up(settings, store, deleted)
    if not checkpoints:
        return []
    records = read_records(settings)
    return [g for g in group(checkpoints, read_lab_commit(render.lab_dir)) if is_due(g, records, now)]


class RenderFixer:
    """One per app (`app.state.render_fixer`). Runs one pass at a time in a daemon thread."""

    def __init__(self, settings: Settings, index: IndexStore, annotations: AnnotationStore, *,
                 call: Callable[[Settings, RenderFixCfg, str, Workspace], dict] = call_claude,
                 clock: Callable[[], float] = time.time):
        self.settings = settings
        self.index = index
        self.annotations = annotations
        self._call = call
        self._clock = clock
        self._lock = threading.Lock()  # guards the four fields below
        self._running = False
        self._queued = False
        self._current: str | None = None  # the error being investigated now
        self._thread: threading.Thread | None = None

    @property
    def enabled(self) -> bool:
        return self.settings.render is not None and self.settings.render.fix is not None

    def trigger(self) -> None:
        """Start a pass in a background thread; while one runs, queue one more. Nothing when off."""
        if not self.enabled:
            return
        with self._lock:
            if self._running:
                self._queued = True
                return
            self._running = True
            self._thread = threading.Thread(target=self._run, name="tracker-render-fix", daemon=True)
            self._thread.start()

    def status(self) -> dict:
        with self._lock:
            return {"enabled": self.enabled, "running": self._running, "current": self._current}

    def wait(self, timeout: float | None = None) -> bool:
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
        with self._lock:
            return not self._running

    def run_pass(self) -> list[dict]:
        """Investigate the due groups, at most `MAX_PER_PASS`, in the caller's thread; their records.
        Nothing while another process (`tracker render-fix`, or the server) runs a pass."""
        if not self.enabled:
            return []
        lock = try_lock(fixes_dir(self.settings) / LOCK_FILE)
        if lock is None:
            log.info("render fixes: another process investigates failed renders; not starting a pass")
            return []
        with lock:
            groups = due_groups(self.settings, self.index, self.annotations.deleted_run_ids(), self._clock())
            done = []
            for group_ in groups[:MAX_PER_PASS]:
                with self._lock:
                    self._current = group_.error
                try:
                    done.append(investigate(self.settings, self.index, group_, records=read_records(self.settings),
                                            call=self._call, clock=self._clock))
                finally:
                    with self._lock:
                        self._current = None
            return done

    def _run(self) -> None:
        try:
            while True:
                try:
                    self.run_pass()
                except Exception:
                    log.exception("render fixes: background pass failed")
                with self._lock:
                    if not self._queued:
                        self._running = False
                        return
                    self._queued = False
        except BaseException:
            with self._lock:
                self._running = False
                self._queued = False
            raise
