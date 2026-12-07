"""Evaluation tests. The lab is faked: `tests/fake_evaluate.py` stands in for the lab's evaluation
script and runs under this Python; the plan, the command line, the stored file and the index are real."""

import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from render_helpers import EVALUATION_SCRIPT, indexed, local_scene, make_lab, make_run

from tracker.config import RenderExperimentCfg
from tracker.eval_manifest import (
    EVAL_FILE,
    failure_record,
    fingerprint,
    read_evaluation,
    read_failed,
    run_scalars,
    same_failure,
    write_evaluation,
)
from tracker.evaluate import evaluate_all, evaluate_job, plan_evaluations
from tracker.indexer import build_index
from tracker.render import RenderBusy, Skipped
from tracker.visualizations import iteration_dir

RUN = "2026-01-01_00-00-00_a"
RID = f"loc/exp/{RUN}"
SCALARS = {"distinct_gaits": 2.0, "slowest_mode": 0.5, "separation_all": 1.5, "separation_left_arm": 2.0}


@pytest.fixture
def scene(tmp_path):
    """(settings, runs root) with the fake lab and one run of the `modes` task with two modes."""
    settings, root = local_scene(tmp_path, python=Path(sys.executable),
                                 env={"MODEL_PATH": "/models/last.pt", "FAKE_EVAL_MODE": "ok",
                                      "FAKE_EVAL_RECORD": str(tmp_path / "record.json")})
    make_lab(settings)
    make_run(root, "exp", RUN, modes=2)
    return settings, root


def with_mode(settings, mode):
    return replace(settings, render=replace(settings.render, env={**settings.render.env, "FAKE_EVAL_MODE": mode}))


def plan(settings, **kwargs):
    store = indexed(settings)
    try:
        return plan_evaluations(settings, store, **kwargs)
    finally:
        store.close()


def evaluate(settings, **kwargs):
    store = indexed(settings)
    try:
        return evaluate_all(settings, store, **kwargs)
    finally:
        store.close()


def folder_of(settings):
    return iteration_dir(settings, RID, 100)


def test_evaluates_a_checkpoint_and_stores_report_and_scalars(scene, tmp_path):
    settings, root = scene
    [job], skipped = plan(settings)
    assert skipped == [] and (job.run_id, job.checkpoint.name, job.task) == (RID, "model_100.pt", "Walk-Modes")
    result = evaluate_job(settings, job)
    assert result.ok and result.error is None and result.scalars == tuple(sorted(SCALARS))
    assert (result.run_id, result.checkpoint) == (RID, "model_100.pt")
    entry = read_evaluation(folder_of(settings))
    assert entry["scalars"] == SCALARS and entry["report"]["distinct_gaits"] == 2
    assert entry["checkpoint"] == "model_100.pt" and entry["task"] == "Walk-Modes"
    assert entry["task_hook"] == "modes" and len(entry["task_hook_sha"]) == 64
    assert entry["script"] == EVALUATION_SCRIPT and entry["evaluated_at"]
    assert entry["lab_commit"] is None and entry["lab_dirty"] is False  # the fake lab is not a git checkout
    assert read_failed(folder_of(settings)) is None
    record = json.loads((tmp_path / "record.json").read_text())
    assert record["cwd"] == str(settings.render.lab_dir) and record["model"] == "/models/last.pt"
    assert record["argv"][:4] == ["--task", "Walk-Modes", "--checkpoint", str(root / "exp" / RUN / "model_100.pt")]
    assert record["argv"][4] == "--output" and len(record["argv"]) == 6
    assert list(settings.render_tmp_dir.iterdir()) == []
    assert (settings.render_logs_dir / RID / "iter_000100.eval.log").read_text().startswith("starting the simulator")
    assert plan(settings) == ([], [Skipped(RID, "up to date", "model_100.pt")])


def test_the_run_s_training_overrides_reach_the_script(scene, tmp_path):
    settings, _ = scene
    experiments = {"exp": RenderExperimentCfg(task="Walk-Modes", overrides=("env.x=1", "env.curriculum.y=2"))}
    settings = replace(settings, render=replace(settings.render, experiments=experiments))
    [job], _ = plan(settings)
    assert evaluate_job(settings, job).ok
    assert json.loads((tmp_path / "record.json").read_text())["argv"][6:] == ["env.x=1"]  # the curriculum override is dropped
    assert read_evaluation(folder_of(settings))["dropped_overrides"] == ["env.curriculum.y=2"]


def test_a_task_without_evaluation_script_is_not_planned(scene):
    settings, _ = scene
    experiments = {"exp": RenderExperimentCfg(task="Walk")}
    assert plan(replace(settings, render=replace(settings.render, experiments=experiments))) == ([], [])


def test_every_kept_checkpoint_is_evaluated_once(scene):
    settings, root = scene
    settings = replace(settings, sync_checkpoint_every=2500)
    make_run(root, "exp", "2026-01-02_00-00-00_b", modes=2, checkpoints=("model_2500.pt", "model_5000.pt"))
    summary = evaluate(settings, run="_b")
    assert [(r.checkpoint, r.ok) for r in summary.results] == [("model_5000.pt", True), ("model_2500.pt", True)]
    assert summary.failed == 0 and summary.skipped == ()
    again = evaluate(settings)
    assert [(r.run_id, r.checkpoint) for r in again.results] == [(RID, "model_100.pt")]
    assert [skip.reason for skip in again.skipped] == ["up to date", "up to date"]


@pytest.mark.parametrize(("mode", "error"), [
    ("fail", "evaluation script exited with code 3"),
    ("noreport", "left no readable report"),
    ("badreport", "report is not a JSON object"),
])
def test_a_failed_evaluation_is_recorded_and_skipped_after_max_attempts(scene, mode, error):
    settings, _ = scene
    failing = with_mode(settings, mode)
    for attempts in (1, 2):
        [job], _ = plan(failing)
        result = evaluate_job(failing, job)
        assert not result.ok and error in result.error and result.scalars == ()
        failed = read_failed(folder_of(settings))
        assert failed["attempts"] == attempts and failed["checkpoint"] == "model_100.pt" and error in failed["error"]
    assert read_evaluation(folder_of(settings)) is None
    jobs, [skip] = plan(failing)
    assert jobs == [] and skip.reason.startswith("failed before: ") and skip.checkpoint == "model_100.pt"
    [job], _ = plan(failing, force=True)
    assert evaluate_job(settings, job).ok and read_failed(folder_of(settings)) is None


def test_a_failure_keeps_the_earlier_evaluation(scene):
    settings, _ = scene
    [job], _ = plan(settings)
    assert evaluate_job(settings, job).ok
    assert not evaluate_job(with_mode(settings, "fail"), job).ok
    assert read_evaluation(folder_of(settings))["scalars"] == SCALARS and read_failed(folder_of(settings))["attempts"] == 1


def test_a_timeout_kills_the_script(scene):
    settings, _ = scene
    hanging = with_mode(settings, "hang")
    hanging = replace(hanging, render=replace(hanging.render, timeout_minutes=0.01))
    [job], _ = plan(hanging)
    result = evaluate_job(hanging, job)
    assert not result.ok and "timed out" in result.error


@pytest.mark.parametrize("scalars", [lambda report: 1 / 0, lambda report: {"a b": 1.0}, lambda report: {"a": "1"},
                                     lambda report: {"a": float("nan")}, lambda report: {"a": True}, lambda report: [1]])
def test_a_hook_that_gives_no_usable_scalars_fails_the_evaluation(scene, scalars):
    settings, _ = scene
    [job], _ = plan(settings)
    job = replace(job, task_hook=replace(job.task_hook, evaluation_scalars=scalars))
    result = evaluate_job(settings, job)
    assert not result.ok and "task hook modes" in result.error
    assert read_evaluation(folder_of(settings)) is None and read_failed(folder_of(settings))["attempts"] == 1


def test_one_failure_does_not_stop_the_other_evaluations(scene):
    settings, root = scene
    make_run(root, "exp", "2026-01-02_00-00-00_b", modes=2)
    (settings.render.lab_dir / EVALUATION_SCRIPT).write_text(
        "import sys\nif '_a/' in ' '.join(sys.argv): sys.exit(5)\n" + (Path(__file__).with_name("fake_evaluate.py")).read_text())
    seen = []
    summary = evaluate(settings, on_result=seen.append)
    assert [(r.run_id.rsplit("_", 1)[1], r.ok) for r in summary.results] == [("a", False), ("b", True)]
    assert summary.failed == 1 and list(summary.results) == seen


def test_evaluations_wait_for_the_render_lock(scene):
    import fcntl

    from tracker.render_progress import LOCK_FILE
    settings, _ = scene
    settings.state_dir.mkdir(parents=True, exist_ok=True)
    with (settings.state_dir / LOCK_FILE).open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with pytest.raises(RenderBusy):
            evaluate(settings)


def test_evaluated_checkpoints_become_curves_in_the_index(scene):
    settings, root = scene
    settings = replace(settings, sync_checkpoint_every=2500)
    make_run(root, "exp", "2026-01-02_00-00-00_b", modes=2, checkpoints=("model_2500.pt", "model_5000.pt"), events=True)
    rid = "loc/exp/2026-01-02_00-00-00_b"
    store = indexed(settings)
    try:
        before = store.get_run(rid).scalar_tags
        assert not any(tag.startswith("Eval/") for tag in before)
        evaluate_all(settings, store, run="_b")
        assert build_index(settings, store, now=2e9)["indexed"] == 1  # only the evaluated run is read again
        record = store.get_run(rid)
        assert set(record.scalar_tags) == set(before) | {f"Eval/{name}" for name in SCALARS}
        series = store.get_scalars(rid, ["Eval/distinct_gaits"])["Eval/distinct_gaits"]
        assert series.steps.tolist() == [2500, 5000] and series.values.tolist() == [2.0, 2.0]
        assert build_index(settings, store, now=2e9)["indexed"] == 0
    finally:
        store.close()


def test_eval_file_round_trip_and_failure_counting(tmp_path):
    assert read_evaluation(tmp_path) is None and read_failed(tmp_path) is None
    setup = {"checkpoint": "model_1.pt", "lab_commit": "abc", "task_hook_sha": "s", "overrides": ["env.a=1"]}
    first = failure_record(None, error="boom", failed_at="2026-11-26T12:00:00", **setup)
    second = failure_record(first, error="boom", failed_at="2026-11-26T12:01:00", **setup)
    other = failure_record(second, error="boom", failed_at="2026-11-26T12:02:00", **{**setup, "lab_commit": "def"})
    assert (first["attempts"], second["attempts"], other["attempts"]) == (1, 2, 1)
    assert same_failure(second, **setup) and not same_failure(second, **{**setup, "checkpoint": "model_2.pt"})
    assert not same_failure(second, **{**setup, "overrides": ["env.a=2"]})
    assert not same_failure({k: v for k, v in second.items() if k != "overrides"}, **setup)  # an older record
    write_evaluation(tmp_path, {"checkpoint": "model_1.pt", "scalars": {"a": 1.0}}, failed=second)
    assert read_evaluation(tmp_path)["scalars"] == {"a": 1.0} and read_failed(tmp_path) == second
    (tmp_path / EVAL_FILE).write_text("not json")
    assert read_evaluation(tmp_path) is None and read_failed(tmp_path) is None


def test_run_scalars_and_fingerprint_follow_the_evaluations(scene):
    settings, _ = scene
    assert fingerprint(settings, RID) == "" and run_scalars(settings, RID) == {}
    write_evaluation(iteration_dir(settings, RID, 200), {
        "checkpoint": "model_200.pt", "evaluated_at": "2026-11-26T12:00:00", "scalars": {"a": 2.0, "b": 5}})
    write_evaluation(iteration_dir(settings, RID, 100), {
        "checkpoint": "model_100.pt", "evaluated_at": "2026-11-26T11:00:00", "scalars": {"a": 1.0}})
    write_evaluation(iteration_dir(settings, RID, 300), None, failed={"attempts": 1})  # a failure gives no point
    first = fingerprint(settings, RID)
    scalars = run_scalars(settings, RID)
    assert set(scalars) == {"Eval/a", "Eval/b"}
    assert scalars["Eval/a"].steps.tolist() == [100, 200] and scalars["Eval/a"].values.tolist() == [1.0, 2.0]
    assert scalars["Eval/b"].steps.tolist() == [200] and scalars["Eval/a"].wall_times[0] < scalars["Eval/a"].wall_times[1]
    write_evaluation(iteration_dir(settings, RID, 400), {"checkpoint": "model_400.pt", "scalars": {"a": 4.0}})
    assert first and fingerprint(settings, RID) != first


def test_evaluations_continue_the_render_s_progress(scene):
    from tracker.render_progress import ProgressWriter, RenderProgress, read_progress
    settings, root = scene
    make_run(root, "exp", "2026-01-02_00-00-00_b", modes=2)
    rendered = ProgressWriter(settings, RenderProgress(started_at=1000.0, total=2, done=2, visualizations_total=4, visualizations_done=4))
    rendered.finish()
    during = []
    summary = evaluate(settings, render_started=1000.0, on_result=lambda result: during.append(read_progress(settings)))
    assert summary.failed == 0 and len(during) == 2
    assert (during[0].evaluations_total, during[0].evaluations_done, during[0].finished_at) == (2, 1, None)
    assert (during[0].started_at, during[0].done, during[0].visualizations_done) == (1000.0, 2, 4)  # the render's counts stay
    end = read_progress(settings)
    assert (end.evaluations_done, end.evaluations_failed, end.evaluating) == (2, 0, ()) and end.finished_at is not None


def test_evaluations_alone_start_their_own_progress_and_name_the_run(scene, monkeypatch):
    import tracker.evaluate
    from tracker.render_progress import ProgressWriter, RenderProgress, read_progress
    settings, _ = scene
    ProgressWriter(settings, RenderProgress(started_at=1000.0, total=5, done=5)).finish()  # an earlier render
    seen = []
    real = tracker.evaluate.evaluate_job
    monkeypatch.setattr(tracker.evaluate, "evaluate_job",
                        lambda settings, job: (seen.append(read_progress(settings)), real(settings, job))[1])
    evaluate(with_mode(settings, "fail"), render_started=2000.0)
    assert seen[0].evaluating == (RID,) and seen[0].total == 0 and seen[0].started_at > 1000.0
    end = read_progress(settings)
    assert (end.evaluations_total, end.evaluations_done, end.evaluations_failed) == (1, 1, 1)


def test_nothing_to_evaluate_leaves_the_progress_file(scene):
    from tracker.render_progress import ProgressWriter, RenderProgress, read_progress
    settings, _ = scene
    evaluate(settings)
    ProgressWriter(settings, RenderProgress(started_at=3000.0, total=1, done=1)).finish()
    before = read_progress(settings)
    assert evaluate(settings).results == () and read_progress(settings) == before
