"""Run descriptions written by Claude: a short line per run on what it tests, and a summary per
experiment of what its runs explore.

One Claude call per experiment: the prompt gives the runs not described yet ("new runs") with their
config differences against their reference (see `tracker.reference`), and the experiment's earlier
runs with their lines as read-only context, so a sweep whose runs arrive over several syncs is
still labeled as one sweep. Claude is run through the `claude` CLI in print mode with the user's
own login. Only the experiment's name, config values, run IDs and names, sources, start times,
statuses, the existing lines and the summary are sent. A run whose config could not be read is
left out until it is read.

`Describer` does this in the server, in its own background thread and outside the sync job's lock:
`trigger` (after each sync or index job) starts a pass over every experiment with new runs; a
trigger while a pass runs queues one more, at most one. A failed experiment keeps its lines and
summary, stores the error, and is tried again no sooner than `RETRY_AFTER_S` later. A run that
Claude's answer leaves out gets an empty line, so that it is not sent again. `regenerate` rewrites
the lines of all runs of one experiment and its summary.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Collection
from dataclasses import dataclass
from pathlib import Path

from tracker.annotations import AnnotationStore
from tracker.config import DescribeCfg, Settings
from tracker.diff import MISSING, diff_many
from tracker.index import IndexStore
from tracker.models import RunRecord
from tracker.key_changes import config_view
from tracker.reference import Reference, ignore_keys, run_reference

log = logging.getLogger(__name__)

_SECONDS_PER_MINUTE = 60  # tests make the timeout short through this
_STDERR_TAIL = 500  # characters of the CLI's stderr kept in an error
_DRAIN_TIMEOUT_S = 5  # after killing a timed-out CLI, wait this long at most for its output pipes to close
RETRY_AFTER_S = 3600  # an experiment whose last try failed is tried again no sooner than this

SCHEMA: dict = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "runs": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"run_id": {"type": "string"}, "line": {"type": "string"}},
                "required": ["run_id", "line"],
            },
        },
    },
    "required": ["summary", "runs"],
}

# The instructions at the top of every prompt. The experiment's data follows in the sections named here.
PROMPT = """\
You label training runs for an experiment tracking dashboard. The reader wants to see at a glance
what each run is about (a parameter sweep, an ablation, a base run) without reading its config.

Below is one experiment (a set of reinforcement learning training runs):
- "Current summary": what was written about the experiment before, if anything.
- "New runs": the runs to describe. For each, its config differences against its reference, as
  `key: reference value → run value`. The reference is a baseline run chosen by the user, or, when
  there is none, the most common value of each key among the experiment's runs. A run without
  differences has the reference's config.
- "Varied keys": the config keys whose values differ between the experiment's runs, one row per
  run, oldest first; * marks a new run. Keys that are the same in all runs are left out.
- "Earlier runs": runs described before, with their lines. Context only; their lines stay as they are.
Values are JSON; (absent) means the run's config does not have the key. Run names often hint at
the intent (for example "nocurric" for a run without the curriculum).

Write:
1. "runs": one line for each run under "New runs", and for no other run, with its exact ID as
   run_id. At most about 80 characters. Give the run's own values for the keys where it differs
   from its reference, then the sweep it belongs to in parentheses. A new run that adds a value to
   a sweep among the earlier runs continues that sweep: say so and use the name the earlier lines
   use for it. A run that turns something off or removes it is an ablation: start its line with
   "Ablation: " and what it turns off, then its other values in parentheses. A run without
   differences is a base run, or a repeat when the same config ran before. A run alone in its
   experiment has no differences and no varied keys: its line may only use the run's name.
2. "summary": what the experiment's runs explore, over all runs (earlier and new), in at most
   about four lines. Name each sweep with its keys and values, each ablation with what it turns
   off, the base run, and configs launched more than once. Update the current summary to cover
   the new runs; keep what is still right. For a single run, say it is a single run.

Rules:
- Say what a run tests, not how it turned out: no guesses about results, no praise.
- Only state what the configs and names show. When the intent is unclear, give the values only.
- Short key names when they are clear: "feet_air_time weight" for rewards.feet_air_time.weight.
- Plain text, no Markdown.

Example. Earlier runs swept the feet_air_time weight (lines "Base, weight 1.0", "Weight 0.5
(weight sweep)", "Weight 2.0 (weight sweep)"). Two new runs, against the most common values:
- differences `rewards.feet_air_time.weight: 1.0 → 4.0`
  line: Weight 4.0 (continues weight sweep)
- differences `env.curriculum.enabled: true → false`
  line: Ablation: curriculum off (weight 1.0)
summary: Sweep of feet_air_time weight over 0.5 / 1 / 2 / 4; one curriculum ablation at weight 1.
A line in a grid over two keys: "k = 8, λ = 0.004 (k × λ grid)".
"""


@dataclass(frozen=True)
class PromptRun:
    """A run as the prompt shows it. `line` is the run's existing line for an earlier run, None
    for a new run."""
    record: RunRecord
    reference: Reference
    line: str | None


class DescribeError(Exception):
    """The Claude call failed; the message says why in a few words."""


def _value(value) -> str:
    return "(absent)" if value == MISSING else json.dumps(value, ensure_ascii=False)


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _reference_text(reference: Reference) -> str:
    if reference.kind == "run":
        return f"baseline run {reference.baseline}"
    if reference.kind == "common":
        return f"most common values of {reference.runs} runs"
    return "none"


def _started(record: RunRecord):
    """Oldest first; runs without a start time last, as in `tracker.reference`."""
    return record.started is None, record.started or "", record.run_id


def _age(run: PromptRun):
    return _started(run.record)


def _new_run(run: PromptRun) -> str:
    r = run.record
    lines = [f"### {r.run_id}", f"source: {r.source}", f"name: {r.display_name}",
             f"started: {r.started or 'unknown'}", f"status: {r.status}",
             f"reference: {_reference_text(run.reference)}"]
    if run.reference.kind is None:
        lines.append("differences: none (the only run of the experiment)")
    elif not run.reference.rows:
        lines.append("differences: none (same config as the reference)")
    else:
        lines.append("differences:")
        lines += [f"  {row['key']}: {_value(row['baseline'])} → {_value(row['value'])}" for row in run.reference.rows]
    return "\n".join(lines)


def _cells(varied: list[dict]) -> dict[str, dict[str, str]]:
    """The table cell of every varied key and run: key -> run ID -> text."""
    return {row["key"]: {run_id: _cell(_value(v)) for run_id, v in row["values"].items()} for row in varied}


def _varied_table(runs: list[PromptRun], keys: list[str], cells: dict[str, dict[str, str]]) -> str:
    if not keys:
        return "(none)"
    lines = ["| run | " + " | ".join(_cell(key) for key in keys) + " |", "| --- |" + " --- |" * len(keys)]
    for run in runs:
        rid = run.record.run_id
        label = rid + (" *" if run.line is None else "")
        lines.append(f"| {_cell(label)} | " + " | ".join(cells[key].get(rid, "(absent)") for key in keys) + " |")
    return "\n".join(lines)


def _earlier_table(earlier: list[PromptRun]) -> str:
    if not earlier:
        return "(none)"
    lines = ["| run | name | started | line |", "| --- | --- | --- | --- |"]
    for run in earlier:
        r = run.record
        lines.append(f"| {_cell(r.run_id)} | {_cell(r.display_name)} | {r.started or 'unknown'} | "
                     f"{_cell(run.line or '(none)')} |")
    return "\n".join(lines)


def _distinct(row: dict) -> int:
    return len({json.dumps(v, sort_keys=True) for v in row["values"].values()})


def _render(experiment: str, new: list[PromptRun], earlier: list[PromptRun], keys: list[str],
            cells: dict[str, dict[str, str]], summary: str, total: int, note: str) -> str:
    runs = sorted([*new, *earlier], key=_age)
    parts = [
        PROMPT,
        f"## Experiment\n{experiment}\n{total} runs, {len(new)} of them new",
        f"## Current summary\n{summary.strip() or '(none yet)'}",
        "## New runs\n" + "\n\n".join(_new_run(run) for run in new),
        f"## Varied keys\n{_varied_table(runs, keys, cells)}",
        f"## Earlier runs\n{_earlier_table(earlier)}",
    ]
    if note:
        parts.append(note)
    return "\n\n".join(parts) + "\n"


def _cut_note(dropped_runs: int, total_earlier: int, dropped_keys: list[str]) -> str:
    cuts = []
    if dropped_runs:
        cuts.append(f'the {dropped_runs} oldest of the {total_earlier} earlier runs (from "Varied keys" and '
                    f'"Earlier runs")')
    if dropped_keys:
        cuts.append("the varied keys with the most distinct values: " + ", ".join(dropped_keys))
    return "Cut to keep this prompt short: " + " and ".join(cuts) + "." if cuts else ""


def build_prompt(experiment: str, new: list[PromptRun], earlier: list[PromptRun], varied: list[dict], summary: str,
                 *, max_chars: int = 100_000) -> str:
    """The prompt for one Claude call: `PROMPT`, then the experiment's data. `varied` are the
    `tracker.diff.diff_many` rows over all the experiment's runs; `summary` is the current summary
    ("" for none).

    Over `max_chars`, earlier runs are left out, oldest first, then the varied keys with the most
    distinct values; a last line says what was cut. New runs and their differences are never cut,
    so the prompt can stay longer than `max_chars`."""
    total = len(new) + len(earlier)
    cells = _cells(varied)  # formatted once; the cut below renders the prompt again after each step
    kept_runs = sorted(earlier, key=_age)
    kept_keys = [row["key"] for row in varied]
    dropped_keys: list[str] = []
    # Most distinct values (over all runs) first; ties by key, so the cut is the same each time.
    by_width = [row["key"] for row in sorted(varied, key=lambda row: (-_distinct(row), row["key"]))]

    def render() -> str:
        note = _cut_note(len(earlier) - len(kept_runs), len(earlier), dropped_keys)
        return _render(experiment, new, kept_runs, kept_keys, cells, summary, total, note)

    prompt = render()
    while len(prompt) > max_chars and kept_runs:
        kept_runs.pop(0)
        prompt = render()
    while len(prompt) > max_chars and kept_keys:
        widest = by_width.pop(0)
        kept_keys.remove(widest)
        dropped_keys.append(widest)
        prompt = render()
    return prompt


def _kill_group(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def call_claude(cfg: DescribeCfg, prompt: str, *, cwd: Path) -> dict:
    """Run the Claude CLI on `prompt` (sent on stdin) in `cwd` and return its answer: the object
    matching `SCHEMA`. Raises DescribeError when the CLI is not found, takes longer than
    `cfg.timeout_minutes`, fails, or gives no usable answer."""
    command = [str(cfg.claude), "-p", "--model", cfg.model, "--output-format", "json",
               "--json-schema", json.dumps(SCHEMA), "--tools", "", "--no-session-persistence"]
    started = time.monotonic()
    try:
        # Its own session, so that a timeout also kills what the CLI started.
        proc = subprocess.Popen(command, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                                start_new_session=True)
    except FileNotFoundError:
        raise DescribeError(f"Claude CLI not found: {cfg.claude}") from None
    except OSError as e:
        raise DescribeError(f"could not start the Claude CLI: {e}") from None
    try:
        stdout, stderr = proc.communicate(prompt, timeout=cfg.timeout_minutes * _SECONDS_PER_MINUTE)
    except BaseException as e:  # timed out, or interrupted
        _kill_group(proc)
        try:  # bounded: a process outside the group may still hold the pipes
            proc.communicate(timeout=_DRAIN_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            # Give up on the output: close our ends of the pipes and reap the killed CLI.
            for pipe in (proc.stdin, proc.stdout, proc.stderr):
                with contextlib.suppress(OSError):
                    pipe.close()
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=_DRAIN_TIMEOUT_S)
        if isinstance(e, subprocess.TimeoutExpired):
            raise DescribeError(f"Claude CLI timed out after {cfg.timeout_minutes} min") from None
        raise
    try:
        output = json.loads(stdout)
    except json.JSONDecodeError:
        output = None
    # A failed call (e.g. not logged in) can still print its JSON, with the reason in `result`.
    if isinstance(output, dict) and output.get("is_error"):
        raise DescribeError(f"Claude answered with an error: {str(output.get('result', ''))[:_STDERR_TAIL]}")
    if proc.returncode != 0:
        detail = (stderr.strip() or stdout.strip())[-_STDERR_TAIL:]
        raise DescribeError(f"Claude CLI exited with code {proc.returncode}: {detail}")
    if not isinstance(output, dict):
        raise DescribeError(f"Claude CLI output is not a JSON object: {stdout.strip()[:100]!r}")
    answer = output.get("structured_output")
    if not isinstance(answer, dict):
        raise DescribeError("Claude's answer has no structured_output")
    log.info("Claude (%s) answered in %.1f s, cost $%s", cfg.model, time.monotonic() - started,
             output.get("total_cost_usd", "?"))
    return answer


def parse_answer(answer: dict, new_ids: Collection[str]) -> tuple[str, dict[str, str]]:
    """The summary and a line for every run of `new_ids`, both stripped. Lines for other runs are
    dropped, the first line of a run wins, and a run the answer leaves out gets ""."""
    summary = answer.get("summary")
    lines: dict[str, str] = {}
    runs = answer.get("runs")
    for item in runs if isinstance(runs, list) else []:
        if not isinstance(item, dict):
            continue
        run_id, line = item.get("run_id"), item.get("line")
        if isinstance(run_id, str) and isinstance(line, str) and run_id in new_ids and run_id not in lines:
            lines[run_id] = line.strip()
    return (summary.strip() if isinstance(summary, str) else ""), {rid: lines.get(rid, "") for rid in new_ids}


class Describer:
    """One per app (`app.state.describer`). Runs one pass or regenerate at a time, in a daemon
    thread, with the app's stores (see the module doc)."""

    def __init__(self, settings: Settings, index: IndexStore, annotations: AnnotationStore, *,
                 call: Callable[[DescribeCfg, str], dict] | None = None, clock: Callable[[], float] = time.time):
        self.settings = settings
        self.index = index
        self.annotations = annotations
        # Claude's answer to a prompt; tests pass a fake.
        self._call = call if call is not None else (
            lambda cfg, prompt: call_claude(cfg, prompt, cwd=settings.state_dir))
        self._clock = clock  # the time now, in unix seconds
        self._lock = threading.Lock()  # guards the five fields below
        self._running = False  # from the start of a pass or regenerate until it ends
        self._queued = False  # a pass asked for while one runs
        self._thread: threading.Thread | None = None
        self._experiment: str | None = None  # the experiment being described now
        # When the last pass that tried an experiment, or the last regenerate, ended (unix seconds,
        # `clock`). The frontend refetches the runs when it changes, so a pass with nothing to do leaves it.
        self._finished_at: float | None = None
        self._tried = False  # the current job asked Claude (or failed) for an experiment; only its thread uses it

    @property
    def enabled(self) -> bool:
        return self.settings.describe is not None

    def trigger(self) -> None:
        """Start a pass (`run_pass`) in a background thread. While a pass or regenerate runs, one
        more pass is queued to run right after it. Does nothing when `[describe]` is off."""
        if not self.enabled:
            return
        with self._lock:
            if self._running:
                self._queued = True
                return
            self._start(self.run_pass)

    def regenerate(self, experiment: str) -> bool:
        """Describe `experiment` again in a background thread: all its runs count as new, their
        lines and the summary are rewritten, and a wait after a failure is ignored. False when a
        pass or regenerate runs, or `[describe]` is off."""
        if not self.enabled:
            return False
        with self._lock:
            if self._running:
                return False
            self._start(lambda: self._regenerate(experiment))
            return True

    def status(self) -> dict:
        """Whether describing is on and runs, the experiment being described now (None between
        experiments and when idle), and when the last pass that tried an experiment (successful or
        not), or the last regenerate, ended (None before the first)."""
        with self._lock:
            return {"enabled": self.enabled, "running": self._running, "experiment": self._experiment,
                    "finished_at": self._finished_at}

    def wait(self, timeout: float | None = None) -> bool:
        """Wait for the current pass (and one queued behind it) to end; False if it still runs
        after `timeout` seconds."""
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
        with self._lock:
            return not self._running

    def run_pass(self) -> None:
        """Describe every due experiment, one Claude call each, sorted by name, in the caller's
        thread. An experiment is due when it has a run without a line, unless its last try failed
        less than `RETRY_AFTER_S` ago. A failing experiment does not stop the pass."""
        cfg = self.settings.describe
        if cfg is None:
            return
        described = self.annotations.described_run_ids()
        due = sorted({run.experiment for run in self.index.list_runs() if run.run_id not in described})
        for experiment in due:
            last = self.annotations.experiment_description(experiment)
            if (last is not None and last.error is not None and last.attempted_at is not None
                    and last.attempted_at > self._clock() - RETRY_AFTER_S):
                log.debug("run descriptions of %s: last try failed less than %d min ago; not trying yet",
                          experiment, RETRY_AFTER_S // 60)
                continue
            self._describe(cfg, experiment, regenerate=False)

    def _regenerate(self, experiment: str) -> None:
        self._tried = True  # a regenerate always moves `finished_at`
        cfg = self.settings.describe
        if cfg is not None:
            self._describe(cfg, experiment, regenerate=True)

    def _describe(self, cfg: DescribeCfg, experiment: str, *, regenerate: bool) -> None:
        """One Claude call for `experiment`; a failure is logged and stored with the experiment."""
        with self._lock:
            self._experiment = experiment
        try:
            if self._describe_or_raise(cfg, experiment, regenerate=regenerate):
                self._tried = True
        except Exception as e:  # not only DescribeError: e.g. an OSError from the CLI's pipes
            self._tried = True
            log.exception("run descriptions of %s failed", experiment)
            try:  # a database error here must not stop the pass either
                self.annotations.record_describe_failure(experiment, str(e) or type(e).__name__, at=self._clock())
            except Exception:
                log.exception("run descriptions of %s: could not store the failure", experiment)
        finally:
            with self._lock:
                self._experiment = None

    def _describe_or_raise(self, cfg: DescribeCfg, experiment: str, *, regenerate: bool) -> bool:
        """True when Claude was asked; False when the experiment has no new run to describe."""
        # Read again here: the index can change while an earlier experiment of the pass is described.
        runs = sorted((r for r in self.index.list_runs() if r.experiment == experiment), key=_started)
        # A run whose config could not be read has {} (see the indexer): left out of the prompt and
        # the references, where every key would look varied. It gets a line once its config is read.
        view = config_view(self.index, self.annotations, self.settings)
        configs = {rid: config for rid, config in view.get_many([r.run_id for r in runs]).items() if config}
        runs = [r for r in runs if r.run_id in configs]
        lines = {} if regenerate else self.annotations.run_descriptions(list(configs))
        new = [r for r in runs if r.run_id not in lines]
        if not new:
            return False
        ignore = ignore_keys(self.settings, self.annotations)

        def prompt_run(record: RunRecord) -> PromptRun:
            return PromptRun(record, run_reference(self.index, self.annotations, record, ignore, configs=configs, view=view),
                             lines.get(record.run_id))

        current = self.annotations.experiment_description(experiment)
        prompt = build_prompt(experiment, [prompt_run(r) for r in new],
                              [prompt_run(r) for r in runs if r.run_id in lines],
                              diff_many(configs, ignore), current.summary if current else "")
        log.info("run descriptions of %s: asking Claude (%s) about %d of %d runs (%d characters)",
                 experiment, cfg.model, len(new), len(runs), len(prompt))
        summary, answered = parse_answer(self._call(cfg, prompt), [r.run_id for r in new])
        # The call takes minutes: keep only runs still in the index, and in a pass still without a line.
        in_index = {r.run_id: r.experiment for r in self.index.list_runs()}
        if regenerate:
            keep = {rid: line for rid, line in answered.items() if rid in in_index}
            replace = [rid for rid, exp in in_index.items() if exp == experiment]
        else:
            described = self.annotations.described_run_ids()
            keep = {rid: line for rid, line in answered.items() if rid in in_index and rid not in described}
            replace = []
        self.annotations.save_descriptions(experiment, summary, keep, model=cfg.model, at=self._clock(),
                                           replace=replace)
        log.info("run descriptions of %s: %d lines written", experiment, len(keep))
        return True

    def _start(self, job: Callable[[], None]) -> None:
        """Start `job` in a background thread. The caller holds `_lock` and checked `_running`."""
        self._running = True
        try:
            # Daemon: a Claude call can take minutes, and must not keep the server from shutting down.
            self._thread = threading.Thread(target=self._run, args=(job,), name="tracker-describe", daemon=True)
            self._thread.start()
        except BaseException:
            self._running = False
            raise

    def _run(self, job: Callable[[], None]) -> None:
        try:
            while True:
                self._tried = False
                try:
                    job()
                except Exception:
                    log.exception("run descriptions: background pass failed")
                with self._lock:
                    if self._tried:
                        self._finished_at = self._clock()
                    if not self._queued:
                        self._running = False  # in the same locked step as the check, so no trigger is lost
                        return
                    self._queued = False
                job = self.run_pass
        except BaseException:
            with self._lock:
                self._running = False
                self._queued = False
            raise
