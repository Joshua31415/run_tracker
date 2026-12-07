import contextlib
import json
import os
import re
import signal
import sys
import threading
import time

import pytest

from tracker import describe
from tracker.annotations import AnnotationStore
from tracker.config import DescribeCfg, load_settings
from tracker.diff import MISSING
from tracker.describe import (PROMPT, RETRY_AFTER_S, SCHEMA, DescribeError, Describer, PromptRun, build_prompt,
                              call_claude, parse_answer)
from tracker.index import IndexStore, RunContents
from tracker.models import RunRecord
from tracker.reference import Reference


def record(run_id: str, started: str | None, run_name: str = "") -> RunRecord:
    source, experiment, dir_name = run_id.split("/")
    return RunRecord(run_id=run_id, source=source, experiment=experiment, dir_name=dir_name, run_name=run_name,
                     display_name=run_name or dir_name, started=started, status="finished", status_as_of=None,
                     last_iteration=None, max_iterations=None, scalar_tags=(), visualization_count=0,
                     job_id=None, error=None)


COMMON = Reference("common", None, 5, [])
A, B, C, D, E = (f"eu/ex/{name}" for name in "abcde")


def spec_example() -> tuple[list[PromptRun], list[PromptRun], list[dict]]:
    """The spec's example: A–C described, D and E new, compared with the most common values."""
    earlier = [PromptRun(record(A, "2026-11-01T10:00:00", "base"), COMMON, "Base, weight 1.0"),
               PromptRun(record(B, "2026-11-01T11:00:00", "w05"), COMMON, "Weight 0.5 (weight sweep)"),
               PromptRun(record(C, "2026-11-01T12:00:00", "w2"), COMMON, "Weight 2.0 (weight sweep)")]
    new = [PromptRun(record(D, "2026-11-02T10:00:00", "nocurric"),
                     Reference("common", None, 5, [{"key": "env.curriculum.enabled", "baseline": True,
                                                    "value": False}]), None),
           PromptRun(record(E, "2026-11-02T11:00:00", "w4"),
                     Reference("run", A, 1, [{"key": "w", "baseline": 1.0, "value": 4.0},
                                             {"key": "extra", "baseline": MISSING, "value": "x|y"}]), None)]
    varied = [{"key": "w", "values": {A: 1.0, B: 0.5, C: 2.0, D: 1.0, E: 4.0}},
              {"key": "env.curriculum.enabled", "values": {A: True, B: True, C: True, D: False, E: True}}]
    return new, earlier, varied


def test_parse_answer_drops_unknown_and_fills_missing():
    summary, lines = parse_answer({"summary": " S ", "runs": [
        {"run_id": "a", "line": " x "}, {"run_id": "a", "line": "dup"}, {"run_id": "zz", "line": "?"}]}, ["a", "b"])
    assert summary == "S" and lines == {"a": "x", "b": ""}


def test_parse_answer_tolerates_malformed_entries():
    summary, lines = parse_answer({"summary": None, "runs": [
        "a", {"run_id": "a"}, {"run_id": 3, "line": "n"}, {"run_id": "b", "line": "y"}]}, ["a", "b"])
    assert summary == "" and lines == {"a": "", "b": "y"}
    assert parse_answer({}, ["a"]) == ("", {"a": ""})


def test_schema_requires_all_fields():
    assert SCHEMA["required"] == ["summary", "runs"]
    assert SCHEMA["properties"]["runs"]["items"]["required"] == ["run_id", "line"]


def test_prompt_marks_new_runs_and_lists_earlier_lines():
    new, earlier, varied = spec_example()
    prompt = build_prompt("ex", new, earlier, varied, "Sweep of w over 0.5 / 1 / 2.")
    assert prompt.startswith(PROMPT)
    assert "Sweep of w over 0.5 / 1 / 2." in prompt
    assert "5 runs, 2 of them new" in prompt
    new_part = prompt[prompt.index("## New runs"):prompt.index("## Varied keys")]
    assert f"### {D}" in new_part and f"### {E}" in new_part and A not in new_part.replace(f"baseline run {A}", "")
    assert "reference: most common values of 5 runs" in new_part
    assert f"reference: baseline run {A}" in new_part
    assert "env.curriculum.enabled: true → false" in new_part
    assert "w: 1.0 → 4.0" in new_part
    assert 'extra: (absent) → "x|y"' in new_part
    table = prompt[prompt.index("## Varied keys"):prompt.index("## Earlier runs")]
    assert "| run | w | env.curriculum.enabled |" in table
    assert f"| {A} | 1.0 | true |" in table
    assert f"| {D} * | 1.0 | false |" in table
    assert f"| {E} * | 4.0 | true |" in table
    earlier_part = prompt[prompt.index("## Earlier runs"):]
    assert f"| {B} | w05 | 2026-11-01T11:00:00 | Weight 0.5 (weight sweep) |" in earlier_part
    assert "cut" not in prompt[len(PROMPT):].lower()


def test_prompt_without_summary_earlier_runs_or_reference():
    alone = PromptRun(record(A, None), Reference(None, None, 0, []), None)
    prompt = build_prompt("ex", [alone], [], [], "")
    assert "## Current summary\n(none yet)" in prompt
    assert "reference: none" in prompt and "started: unknown" in prompt
    assert "## Earlier runs\n(none)" in prompt


def test_prompt_escapes_pipes_in_table_cells():
    new, earlier, _ = spec_example()
    varied = [{"key": "mode", "values": {A: "a|b", B: "c", C: "c", D: "c", E: MISSING}}]
    prompt = build_prompt("ex", new, earlier, varied, "")
    assert f'| {A} | "a\\|b" |' in prompt and f"| {E} * | (absent) |" in prompt


def test_prompt_cut_drops_oldest_earlier_runs_first():
    new, earlier, varied = spec_example()
    full = build_prompt("ex", new, earlier, varied, "")
    prompt = build_prompt("ex", new, earlier, varied, "", max_chars=len(full) - 50)
    assert len(prompt) <= len(full) - 50
    data = prompt[len(PROMPT):]
    assert f"| {C} | w2 | 2026-11-01T12:00:00 | Weight 2.0 (weight sweep) |" in data  # newest earlier run kept
    assert A not in data.replace(f"baseline run {A}", "")  # oldest gone, from the table too
    assert "Base, weight 1.0" not in data
    assert "cut" in data.splitlines()[-1].lower() and "oldest" in data.splitlines()[-1]
    assert "5 runs, 2 of them new" in data                 # the totals still count every run


def test_prompt_cut_then_drops_keys_with_most_distinct_values():
    new, earlier, varied = spec_example()
    curriculum = varied[1]
    wide = {"key": "w", "values": {rid: f"{rid}-" + "w" * 400 for rid in (A, B, C, D, E)}}  # 5 distinct values
    room = len(build_prompt("ex", new, [], [curriculum], "")) + 300  # 300: room for the note on what was cut
    prompt = build_prompt("ex", new, earlier, [wide, curriculum], "", max_chars=room)
    assert len(prompt) <= room
    table = prompt[prompt.index("## Varied keys"):prompt.index("## Earlier runs")]
    assert "| run | env.curriculum.enabled |" in table and "www" not in table
    note = prompt.splitlines()[-1]
    assert "3 oldest of the 3 earlier runs" in note and note.endswith(": w.")
    # New runs are never cut, nor their differences.
    assert "w: 1.0 → 4.0" in prompt and f"### {D}" in prompt


@pytest.fixture
def fake_cli(tmp_path):
    """A stand-in for the Claude CLI. It writes its argv, cwd and stdin to `calls.json` beside it,
    then behaves as the env var FAKE_CLAUDE says (default: a good answer)."""
    script = tmp_path / "bin" / "claude"
    script.parent.mkdir()
    script.write_text(f"""#!{sys.executable}
import json, os, subprocess, sys, time
from pathlib import Path
args, stdin = sys.argv[1:], sys.stdin.read()
Path(__file__).with_name("calls.json").write_text(json.dumps({{"args": args, "cwd": os.getcwd(), "stdin": stdin}}))
if "--json-schema" not in args or "--no-session-persistence" not in args or "--bare" in args:
    sys.exit("bad flags")
behavior = os.environ.get("FAKE_CLAUDE", "ok")
if behavior == "orphan":  # a process outside the CLI's group keeps its output pipes open
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True)
    Path(__file__).with_name("orphan.pid").write_text(str(child.pid))
    time.sleep(30)
if behavior == "sleep":
    time.sleep(30)
if behavior == "exit1":
    print("starting", file=sys.stderr)
    sys.exit("x" * 600 + "boom")
if behavior == "garbage":
    print("not json")
    sys.exit(0)
answer = {{"type": "result", "is_error": False, "result": f"read {{len(stdin)}} chars", "total_cost_usd": 0.01,
          "structured_output": {{"summary": "S", "runs": []}}}}
if behavior in ("is_error", "is_error_exit1"):
    answer.update(is_error=True, result="Invalid API key · Please run /login")
    del answer["structured_output"]
if behavior == "no_output":
    del answer["structured_output"]
print(json.dumps(answer))
sys.exit(1 if behavior == "is_error_exit1" else 0)
""")
    script.chmod(0o755)
    return script


def cfg_for(path, timeout_minutes: int = 1) -> DescribeCfg:
    return DescribeCfg(claude=path, model="sonnet", timeout_minutes=timeout_minutes)


def test_call_claude_reads_structured_output(fake_cli, tmp_path, caplog):
    caplog.set_level("INFO", logger="tracker.describe")
    work = tmp_path / "state"
    work.mkdir()
    assert call_claude(cfg_for(fake_cli), "the prompt", cwd=work) == {"summary": "S", "runs": []}
    call = json.loads((fake_cli.parent / "calls.json").read_text())
    assert call["stdin"] == "the prompt" and call["cwd"] == str(work)
    args = call["args"]
    assert args[:3] == ["-p", "--model", "sonnet"]
    assert args[args.index("--output-format") + 1] == "json"
    assert json.loads(args[args.index("--json-schema") + 1]) == SCHEMA
    assert args[args.index("--tools") + 1] == ""
    assert "0.01" in caplog.text


@pytest.mark.parametrize("behavior, reason", [
    ("missing", "not found"), ("is_error", "error: Invalid API key"), ("is_error_exit1", "error: Invalid API key"),
    ("exit1", r"exit.*code 1: x+boom$"), ("garbage", "JSON"), ("no_output", "structured_output"),
    ("sleep", "timed out after 1 min")])
def test_call_claude_failures(fake_cli, tmp_path, monkeypatch, behavior, reason):
    monkeypatch.setenv("FAKE_CLAUDE", behavior)
    if behavior == "sleep":
        monkeypatch.setattr(describe, "_SECONDS_PER_MINUTE", 0.01)
    path = tmp_path / "nowhere" / "claude" if behavior == "missing" else fake_cli
    started = time.monotonic()
    with pytest.raises(DescribeError, match=reason) as raised:
        call_claude(cfg_for(path), "p", cwd=tmp_path)
    assert len(str(raised.value)) < 600
    assert time.monotonic() - started < 5  # the sleeping CLI (30 s) was killed, not waited for


def test_call_claude_timeout_does_not_wait_for_a_process_holding_the_pipes(fake_cli, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE", "orphan")
    monkeypatch.setattr(describe, "_SECONDS_PER_MINUTE", 1)  # time for the fake to start its child
    monkeypatch.setattr(describe, "_DRAIN_TIMEOUT_S", 0.2)
    started = time.monotonic()
    try:
        with pytest.raises(DescribeError, match="timed out"):
            call_claude(cfg_for(fake_cli), "p", cwd=tmp_path)
        assert time.monotonic() - started < 5
    finally:
        pid_file = fake_cli.with_name("orphan.pid")
        if pid_file.exists():
            kill_and_wait(int(pid_file.read_text()))


def kill_and_wait(pid: int) -> None:
    """Kill a process that is not our child and wait until it is gone (its new parent reaps it)."""
    with contextlib.suppress(ProcessLookupError):
        os.kill(pid, signal.SIGKILL)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.01)
    raise AssertionError(f"process {pid} still exists")


# --- the Describer ---

T0 = 1_000_000.0


class FakeClaude:
    """Stands in for `call_claude`: records each prompt and answers with "line <dir name>" for
    every new run (except those in `leave_out`) and `summary`. `before_return` runs before the
    answer; `error` is raised instead of answering."""

    def __init__(self):
        self.prompts: list[str] = []
        self.summary = "Summary"
        self.leave_out: set[str] = set()
        self.before_return = None
        self.error: Exception | None = None

    def __call__(self, cfg: DescribeCfg, prompt: str) -> dict:
        self.prompts.append(prompt)
        if self.before_return is not None:
            self.before_return()
        if self.error is not None:
            raise self.error
        new = re.findall(r"^### (\S+)$", prompt, re.M)
        return {"summary": self.summary,
                "runs": [{"run_id": rid, "line": f"line {rid.rsplit('/', 1)[1]}"} for rid in new
                         if rid not in self.leave_out]}


@pytest.fixture
def describe_settings(tmp_path, settings_text):
    path = tmp_path / "config.toml"
    path.write_text(settings_text + f'\n[describe]\nclaude = "{tmp_path / "nowhere" / "claude"}"\nmodel = "opus"\n')
    return load_settings(path)


@pytest.fixture
def stores(tmp_path):
    index = IndexStore(tmp_path / "index")
    annotations = AnnotationStore(tmp_path / "annotations.db", tmp_path / "backups")
    yield index, annotations
    annotations.close()
    index.close()


@pytest.fixture
def now():
    return [T0]  # the clock of the describer under test; tests move it


@pytest.fixture
def claude():
    return FakeClaude()


@pytest.fixture
def describer(describe_settings, stores, claude, now):
    index, annotations = stores
    d = Describer(describe_settings, index, annotations, call=claude, clock=lambda: now[0])
    yield d
    assert d.wait(5)


def add_run(index: IndexStore, run_id: str, config: dict, started: str) -> None:
    index.upsert_run(record(run_id, started), fingerprint=None,
                     contents=RunContents(config=config, reward_terms=[], scalars={}))


EARLIER = {A: "Base, weight 1.0", B: "Weight 0.5 (weight sweep)", C: "Weight 2.0 (weight sweep)"}


def spec_stores(index: IndexStore, annotations: AnnotationStore) -> None:
    """The spec's example in the stores: A, B, C described, D and E new."""
    for i, (rid, w, curriculum) in enumerate([(A, 1.0, True), (B, 0.5, True), (C, 2.0, True), (D, 1.0, False),
                                              (E, 4.0, True)]):
        add_run(index, rid, {"w": w, "curriculum": curriculum}, f"2026-11-0{i + 1}T10:00:00")
    annotations.save_descriptions("ex", "Sweep of w over 0.5 / 1 / 2.", EARLIER, model="opus", at=T0 - 10)


def lines_of(annotations: AnnotationStore) -> dict[str, str]:
    return annotations.run_descriptions([A, B, C, D, E])


def test_only_new_runs_get_lines_and_old_lines_stay(describer, stores, claude):
    index, annotations = stores
    spec_stores(index, annotations)
    describer.run_pass()
    assert len(claude.prompts) == 1
    prompt = claude.prompts[0]
    new_part = prompt[prompt.index("## New runs"):prompt.index("## Varied keys")]
    assert f"### {D}" in new_part and f"### {E}" in new_part and f"### {A}" not in new_part
    assert "curriculum: true → false" in new_part  # against the most common values
    assert "Sweep of w over 0.5 / 1 / 2." in prompt and "| Weight 0.5 (weight sweep) |" in prompt
    assert lines_of(annotations) == {**EARLIER, D: "line d", E: "line e"}
    saved = annotations.experiment_description("ex")
    assert (saved.summary, saved.model, saved.generated_at, saved.error) == ("Summary", "opus", T0, None)


def test_no_new_runs_no_call(describer, stores, claude):
    index, annotations = stores
    spec_stores(index, annotations)
    annotations.save_descriptions("ex", "", {D: "d", E: "e"}, model="opus", at=T0 - 5)
    describer.run_pass()
    assert claude.prompts == []
    assert annotations.experiment_description("ex").attempted_at == T0 - 5


def test_failure_keeps_everything_and_records_error(describer, stores, claude, caplog):
    index, annotations = stores
    spec_stores(index, annotations)
    claude.error = DescribeError("logged out")
    describer.run_pass()
    assert lines_of(annotations) == EARLIER
    saved = annotations.experiment_description("ex")
    assert (saved.summary, saved.error, saved.attempted_at) == ("Sweep of w over 0.5 / 1 / 2.", "logged out", T0)
    assert "logged out" in caplog.text


def test_failed_experiment_waits_an_hour(describer, stores, claude, now):
    index, annotations = stores
    spec_stores(index, annotations)
    claude.error = DescribeError("logged out")
    describer.run_pass()
    claude.error = None
    now[0] = T0 + 59 * 60
    describer.run_pass()
    assert len(claude.prompts) == 1
    now[0] = T0 + 61 * 60
    describer.run_pass()
    assert len(claude.prompts) == 2
    assert lines_of(annotations)[D] == "line d"
    assert RETRY_AFTER_S == 3600


def test_one_failing_experiment_does_not_stop_the_next(describer, stores, claude):
    index, annotations = stores
    spec_stores(index, annotations)
    add_run(index, "eu/aa/x", {"w": 1.0}, "2026-11-01T10:00:00")

    def fail_first():
        if len(claude.prompts) == 1:
            raise OSError()  # not a DescribeError, and without a message

    claude.before_return = fail_first
    describer.run_pass()
    assert "## Experiment\naa\n" in claude.prompts[0] and "## Experiment\nex\n" in claude.prompts[1]
    assert annotations.experiment_description("aa").error == "OSError"
    assert annotations.run_descriptions(["eu/aa/x"]) == {}
    assert lines_of(annotations) == {**EARLIER, D: "line d", E: "line e"}


def test_failure_that_cannot_be_stored_does_not_stop_the_next(describer, stores, claude, monkeypatch, caplog):
    index, annotations = stores
    spec_stores(index, annotations)
    add_run(index, "eu/aa/x", {"w": 1.0}, "2026-11-01T10:00:00")

    def fail_first():
        if len(claude.prompts) == 1:
            raise DescribeError("logged out")

    def broken(experiment, error, *, at):
        raise RuntimeError("database is locked")

    claude.before_return = fail_first
    monkeypatch.setattr(annotations, "record_describe_failure", broken)
    describer.run_pass()
    assert len(claude.prompts) == 2
    assert "database is locked" in caplog.text
    assert annotations.experiment_description("aa") is None
    assert lines_of(annotations) == {**EARLIER, D: "line d", E: "line e"}


def test_run_left_out_gets_empty_line_and_is_not_sent_again(describer, stores, claude):
    index, annotations = stores
    spec_stores(index, annotations)
    claude.leave_out = {E}
    describer.run_pass()
    assert lines_of(annotations) == {**EARLIER, D: "line d", E: ""}
    describer.run_pass()
    assert len(claude.prompts) == 1


def test_run_deleted_during_call_gets_no_line(describer, stores, claude):
    index, annotations = stores
    spec_stores(index, annotations)
    claude.before_return = lambda: index.remove_runs([D])
    describer.run_pass()
    assert lines_of(annotations) == {**EARLIER, E: "line e"}
    assert annotations.experiment_description("ex").error is None


def test_run_with_unreadable_config_waits_until_its_config_is_read(describer, stores, claude):
    index, annotations = stores
    add_run(index, A, {}, "2026-11-01T10:00:00")  # the indexer stores {} when the config cannot be read
    add_run(index, B, {"w": 1.0, "curriculum": True}, "2026-11-02T10:00:00")
    describer.run_pass()
    assert len(claude.prompts) == 1
    prompt = claude.prompts[0]
    assert A not in prompt and f"### {B}" in prompt
    assert "1 runs, 1 of them new" in prompt and "## Varied keys\n(none)" in prompt
    assert lines_of(annotations) == {B: "line b"}
    describer.run_pass()  # A still has no config: no call
    assert len(claude.prompts) == 1

    add_run(index, A, {"w": 2.0, "curriculum": True}, "2026-11-01T10:00:00")  # read at a later index
    describer.run_pass()
    assert len(claude.prompts) == 2
    prompt = claude.prompts[1]
    new_part = prompt[prompt.index("## New runs"):prompt.index("## Varied keys")]
    assert f"### {A}" in new_part and f"### {B}" not in new_part
    assert lines_of(annotations) == {A: "line a", B: "line b"}


def test_configs_are_read_once_per_experiment(describer, stores, claude, monkeypatch):
    index, annotations = stores
    for i in range(6):
        add_run(index, f"eu/ex/r{i}", {"w": float(i)}, f"2026-11-0{i + 1}T10:00:00")
    calls = {"get_configs": 0, "list_runs": 0}

    def counted(name):
        method = getattr(index, name)

        def call(*args, **kwargs):
            calls[name] += 1
            return method(*args, **kwargs)
        return call

    for name in calls:
        monkeypatch.setattr(index, name, counted(name))
    describer.run_pass()
    assert len(claude.prompts) == 1 and "most common values of 6 runs" in claude.prompts[0]
    assert calls == {"get_configs": 1, "list_runs": 3}  # not once per run


def test_finished_at_moves_only_when_an_experiment_was_tried(describer, stores, claude, now):
    index, annotations = stores
    spec_stores(index, annotations)

    def finished_at_after(job) -> float | None:
        job()
        assert describer.wait(5)
        return describer.status()["finished_at"]

    assert finished_at_after(describer.trigger) == T0
    now[0] = T0 + 10
    assert finished_at_after(describer.trigger) == T0  # nothing new
    add_run(index, "eu/broken/x", {}, "2026-11-03T10:00:00")
    assert finished_at_after(describer.trigger) == T0  # only a run without a config
    add_run(index, "eu/ex/f", {"w": 8.0, "curriculum": True}, "2026-11-06T10:00:00")
    claude.error = DescribeError("logged out")
    assert finished_at_after(describer.trigger) == T0 + 10  # a failure counts
    now[0] = T0 + 20
    assert finished_at_after(describer.trigger) == T0 + 10  # waiting after the failure
    now[0] = T0 + 30
    claude.error = None
    assert finished_at_after(lambda: describer.regenerate("ex")) == T0 + 30
    now[0] = T0 + 40
    assert finished_at_after(lambda: describer.regenerate("broken")) == T0 + 40  # a regenerate always counts


def test_empty_summary_keeps_the_stored_one(describer, stores, claude):
    index, annotations = stores
    spec_stores(index, annotations)
    claude.summary = ""
    describer.run_pass()
    saved = annotations.experiment_description("ex")
    assert (saved.summary, saved.generated_at, saved.error) == ("Sweep of w over 0.5 / 1 / 2.", T0, None)
    assert lines_of(annotations)[D] == "line d"


class Blocking:
    """Makes the fake Claude call wait until `release` is set; `entered` is set when it waits."""

    def __init__(self, claude: FakeClaude):
        self.entered = threading.Event()
        self.release = threading.Event()
        claude.before_return = self

    def __call__(self):
        self.entered.set()
        assert self.release.wait(5)


def test_regenerate_rewrites_all_lines(describer, stores, claude):
    index, annotations = stores
    spec_stores(index, annotations)
    block = Blocking(claude)
    describer.trigger()
    assert block.entered.wait(5)
    status = describer.status()
    assert (status["running"], status["experiment"]) == (True, "ex")
    assert describer.regenerate("ex") is False
    block.release.set()
    assert describer.wait(5)
    status = describer.status()
    assert (status["running"], status["experiment"], status["finished_at"]) == (False, None, T0)

    claude.prompts.clear()
    claude.summary = "New summary"
    assert describer.regenerate("ex") is True
    assert describer.wait(5)
    assert len(claude.prompts) == 1
    prompt = claude.prompts[0]
    new_part = prompt[prompt.index("## New runs"):prompt.index("## Varied keys")]
    assert all(f"### {rid}" in new_part for rid in (A, B, C, D, E))
    assert "## Earlier runs\n(none)" in prompt
    assert "## Current summary\nSummary\n" in prompt  # the one the pass above wrote
    assert lines_of(annotations) == {rid: f"line {rid[-1]}" for rid in (A, B, C, D, E)}
    assert annotations.experiment_description("ex").summary == "New summary"


def test_regenerate_ignores_the_retry_wait_and_retries_left_out_runs(describer, stores, claude):
    index, annotations = stores
    spec_stores(index, annotations)
    claude.leave_out = {E}
    describer.run_pass()
    assert lines_of(annotations)[E] == ""
    annotations.record_describe_failure("ex", "logged out", at=T0)
    claude.leave_out = set()
    assert describer.regenerate("ex") is True
    assert describer.wait(5)
    assert lines_of(annotations)[E] == "line e"
    assert annotations.experiment_description("ex").error is None


def test_trigger_during_a_pass_queues_one_more(describer, stores, claude, monkeypatch):
    index, annotations = stores
    spec_stores(index, annotations)
    passes = []
    run_pass = describer.run_pass
    monkeypatch.setattr(describer, "run_pass", lambda: (passes.append(1), run_pass()))
    block = Blocking(claude)
    describer.trigger()
    assert block.entered.wait(5)
    for _ in range(3):
        describer.trigger()
    block.release.set()
    assert describer.wait(5)
    assert len(passes) == 2
    assert not describer.status()["running"]


def test_disabled_describer_does_nothing(settings, stores, claude):
    index, annotations = stores
    spec_stores(index, annotations)
    d = Describer(settings, index, annotations, call=claude)
    assert settings.describe is None and d.enabled is False
    d.trigger()
    assert not any(t.name == "tracker-describe" for t in threading.enumerate())
    assert d.regenerate("ex") is False
    assert d.status() == {"enabled": False, "running": False, "experiment": None, "finished_at": None}
    d.run_pass()
    assert claude.prompts == []


def test_thread_survives_unexpected_error(describer, stores, claude, monkeypatch, caplog):
    index, annotations = stores
    spec_stores(index, annotations)
    list_runs = index.list_runs

    def broken():
        raise RuntimeError("index broken")

    monkeypatch.setattr(index, "list_runs", broken)
    describer.trigger()
    assert describer.wait(5)
    assert "index broken" in caplog.text
    assert describer.status()["running"] is False
    monkeypatch.setattr(index, "list_runs", list_runs)
    describer.trigger()
    assert describer.wait(5)
    assert len(claude.prompts) == 1
