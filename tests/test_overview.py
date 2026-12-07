"""Overview tests. The lab is faked: `tests/fake_overview.py` stands in for the lab's overview script
and runs under this Python; the plan, the command line, the placed file and its record are real."""

import fcntl
import json
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest
from render_helpers import FAKE_OVERVIEW, OVERVIEW_FILE, OVERVIEW_SCRIPT, indexed, local_scene, make_lab, make_run

import tracker.render
from tracker.config import RenderExperimentCfg
from tracker.overview import overview_all, overview_job, plan_overviews
from tracker.overview_manifest import OVERVIEW_MANIFEST, read_failed, read_overviews, write_overviews
from tracker.render import RenderBusy, Skipped, plan_renders, render_job
from tracker.render_manifest import read_manifest
from tracker.render_progress import LOCK_FILE, ProgressWriter, RenderProgress, read_progress
from tracker.visualizations import iteration_dir, visualization_count, visualization_groups

FAKE_PLAY = Path(__file__).with_name("fake_play.py")
RUN = "2026-01-01_00-00-00_a"
RID = f"loc/exp/{RUN}"


@pytest.fixture
def scene(tmp_path):
    """(settings, runs root) with the fake lab and one run of the `modes` task with two modes."""
    settings, root = local_scene(tmp_path, python=Path(sys.executable),
                                 env={"MODEL_PATH": "/models/last.pt", "FAKE_OVERVIEW_MODE": "ok",
                                      "FAKE_OVERVIEW_RECORD": str(tmp_path / "record.json")})
    make_lab(settings)
    make_run(root, "exp", RUN, modes=2)
    return settings, root


def with_mode(settings, mode):
    return replace(settings, render=replace(settings.render, env={**settings.render.env, "FAKE_OVERVIEW_MODE": mode}))


def with_hook(settings, monkeypatch, **changes) -> None:
    """Change the `modes` hook for the test."""
    hook = settings.profile.task_hook("Walk-Modes")
    monkeypatch.setattr(settings.profile, "task_hook", lambda task: replace(hook, **changes))


def plan(settings, **kwargs):
    store = indexed(settings)
    try:
        return plan_overviews(settings, store, **kwargs)
    finally:
        store.close()


def overview(settings, **kwargs):
    store = indexed(settings)
    try:
        return overview_all(settings, store, **kwargs)
    finally:
        store.close()


def folder_of(settings, iteration=100):
    return iteration_dir(settings, RID, iteration)


def test_renders_the_overview_of_a_checkpoint_and_records_what_it_was_made_from(scene, tmp_path):
    settings, root = scene
    [job], skipped = plan(settings)
    assert skipped == [] and (job.file, job.script, job.reason) == (OVERVIEW_FILE, OVERVIEW_SCRIPT, "new")
    assert (job.render.run_id, job.render.checkpoint.name, job.render.task) == (RID, "model_100.pt", "Walk-Modes")
    result = overview_job(settings, job)
    assert result.ok and result.error is None
    assert (result.run_id, result.checkpoint, result.file) == (RID, "model_100.pt", OVERVIEW_FILE)
    folder = folder_of(settings)
    assert sorted(p.name for p in folder.iterdir()) == [OVERVIEW_FILE, OVERVIEW_MANIFEST]
    assert (folder / OVERVIEW_FILE).read_bytes() == b"overview all_modes.mp4 seed 42"
    entry = read_overviews(folder)[OVERVIEW_FILE]
    assert (entry["checkpoint"], entry["seed"], entry["script"], entry["overrides"]) == (
        "model_100.pt", 42, OVERVIEW_SCRIPT, [])
    assert entry["task"] == "Walk-Modes" and entry["task_hook"] == "modes" and len(entry["task_hook_sha"]) == 64
    assert entry["lab_commit"] is None and entry["lab_dirty"] is False  # the fake lab is not a git checkout
    assert entry["rendered_at"] and read_failed(folder) == {}
    record = json.loads((tmp_path / "record.json").read_text())
    assert record["cwd"] == str(settings.render.lab_dir) and record["model"] == "/models/last.pt"
    argv = record["argv"]
    assert argv[:4] == ["--task", "Walk-Modes", "--checkpoint", str(root / "exp" / RUN / "model_100.pt")]
    assert argv[4] == "--output" and Path(argv[5]).name == OVERVIEW_FILE and argv[6:] == ["--seed", "42"]
    assert settings.render_tmp_dir in Path(argv[5]).parents  # written to a temporary folder, then placed
    assert list(settings.render_tmp_dir.iterdir()) == []
    log = settings.render_logs_dir / RID / "iter_000100.all_modes.mp4.log"
    assert log.read_text().startswith("rolling out every mode")
    assert plan(settings) == ([], [Skipped(RID, "up to date", "model_100.pt")])


def test_the_run_s_overrides_reach_the_script_after_the_seed(scene, tmp_path):
    settings, _ = scene
    experiments = {"exp": RenderExperimentCfg(task="Walk-Modes", overrides=("env.x=1", "env.curriculum.y=2"))}
    settings = replace(settings, render=replace(settings.render, experiments=experiments, seed=7))
    [job], _ = plan(settings)
    assert overview_job(settings, job).ok
    assert json.loads((tmp_path / "record.json").read_text())["argv"][6:] == ["--seed", "7", "env.x=1"]
    entry = read_overviews(folder_of(settings))[OVERVIEW_FILE]
    assert (entry["seed"], entry["overrides"], entry["dropped_overrides"]) == (7, ["env.x=1"], ["env.curriculum.y=2"])


def test_only_runs_with_variants_of_a_hook_with_overview_scripts_are_planned(scene, monkeypatch):
    """A task without hook, a hook without overview scripts and a run without modes get no overview."""
    settings, root = scene
    without_hook = {"exp": RenderExperimentCfg(task="Walk")}
    assert plan(replace(settings, render=replace(settings.render, experiments=without_hook))) == ([], [])
    make_run(root, "exp", "2026-01-02_00-00-00_b")  # no mode count: one play.mp4
    assert [job.render.run_id for job in plan(settings)[0]] == [RID]
    with_hook(settings, monkeypatch, overview_scripts={})
    assert plan(settings) == ([], [])


def test_a_checkpoint_with_up_to_date_videos_gets_only_its_overview(scene, monkeypatch):
    """The overview is a pass of its own: the recorder's videos are neither rendered again nor touched."""
    settings, _ = scene
    monkeypatch.setattr(tracker.render, "PLAY_SCRIPT", FAKE_PLAY)
    store = indexed(settings)
    [render] = plan_renders(settings, store)[0]
    assert render_job(settings, render).ok
    folder = folder_of(settings)
    before = {name: ((folder / name).read_bytes(), (folder / name).stat().st_mtime_ns)
              for name in ("mode_00.mp4", "mode_01.mp4", "render.json")}
    summary = overview_all(settings, store)
    assert [(r.file, r.ok) for r in summary.results] == [(OVERVIEW_FILE, True)]
    assert {name: ((folder / name).read_bytes(), (folder / name).stat().st_mtime_ns) for name in before} == before
    assert plan_renders(settings, store) == ([], [Skipped(RID, "up to date", "model_100.pt")])
    assert sorted(read_manifest(folder)) == ["mode_00.mp4", "mode_01.mp4"]  # render.json does not list the overview
    store.close()


def test_the_overview_is_listed_first_and_counted(scene, monkeypatch):
    settings, _ = scene
    monkeypatch.setattr(tracker.render, "PLAY_SCRIPT", FAKE_PLAY)
    with_hook(settings, monkeypatch, overview_scripts={"zz_all_modes.mp4": OVERVIEW_SCRIPT, "map.png": OVERVIEW_SCRIPT})
    store = indexed(settings)
    [render] = plan_renders(settings, store)[0]
    assert render_job(settings, render).ok
    assert overview_all(settings, store).failed == 0
    store.close()
    [group] = visualization_groups(settings, RID)
    assert [(v.name, v.kind) for v in group.visualizations] == [
        ("map.png", "image"), ("zz_all_modes.mp4", "video"), ("mode_00.mp4", "video"), ("mode_01.mp4", "video")]
    assert visualization_count([group]) == 4 and group.checkpoint == "model_100.pt"


def test_a_checkpoint_with_only_an_overview_is_a_group_of_that_checkpoint(scene):
    settings, _ = scene
    assert overview(settings).failed == 0
    [group] = visualization_groups(settings, RID)
    assert ([v.name for v in group.visualizations], group.checkpoint, group.latest) == (
        [OVERVIEW_FILE], "model_100.pt", True)


def test_every_kept_checkpoint_gets_its_overview_once(scene):
    settings, root = scene
    settings = replace(settings, sync_checkpoint_every=2500)
    make_run(root, "exp", "2026-01-02_00-00-00_b", modes=2, checkpoints=("model_2500.pt", "model_5000.pt"))
    summary = overview(settings, run="_b")
    assert [(r.checkpoint, r.ok) for r in summary.results] == [("model_5000.pt", True), ("model_2500.pt", True)]
    assert summary.failed == 0 and summary.skipped == ()
    again = overview(settings)
    assert [(r.run_id, r.checkpoint) for r in again.results] == [(RID, "model_100.pt")]
    assert [skip.reason for skip in again.skipped] == ["up to date", "up to date"]


def test_an_overview_is_stale_when_what_it_was_made_from_changed_or_its_file_is_gone(scene, monkeypatch):
    settings, root = scene
    [job], _ = plan(settings)
    assert overview_job(settings, job).ok

    def reasons(changed):
        return [job.reason for job in plan(changed)[0]]

    assert reasons(settings) == []
    assert reasons(replace(settings, render=replace(settings.render, seed=7))) == ["settings changed"]
    overridden = {"exp": RenderExperimentCfg(task="Walk-Modes", overrides=("env.x=1",))}
    assert reasons(replace(settings, render=replace(settings.render, experiments=overridden))) == ["settings changed"]
    assert reasons(replace(settings, render=replace(settings.render, episodes=9))) == []  # not an overview's setting
    assert [job.reason for job in plan(settings, force=True)[0]] == ["forced"]

    other = "scripts/render_modes_again.py"
    (settings.render.lab_dir / other).write_text(FAKE_OVERVIEW.read_text())
    hook = settings.profile.task_hook("Walk-Modes")
    with monkeypatch.context() as patched:
        patched.setattr(settings.profile, "task_hook",
                        lambda task: replace(hook, overview_scripts={OVERVIEW_FILE: other}))
        assert reasons(settings) == ["settings changed"]

    (folder_of(settings) / OVERVIEW_FILE).unlink()
    assert reasons(settings) == ["missing file"]
    [job], _ = plan(settings)
    assert overview_job(settings, job).ok and reasons(settings) == []

    # another checkpoint file of the same iteration: the entry names the one it was made from
    folder = folder_of(settings)
    entries = read_overviews(folder)
    write_overviews(folder, {OVERVIEW_FILE: {**entries[OVERVIEW_FILE], "checkpoint": "model_100_old.pt"}}, {})
    assert reasons(settings) == ["new checkpoint"]
    (root / "exp" / RUN / "model_200.pt").write_bytes(b"newer")
    [newer] = plan(settings)[0]
    assert (newer.reason, newer.render.checkpoint.name, newer.render.iteration) == ("new", "model_200.pt", 200)


@pytest.mark.parametrize(("mode", "error"), [
    ("fail", "overview script exited with code 3"),
    ("nofile", "the overview script wrote no all_modes.mp4"),
    ("empty", "the overview script wrote no all_modes.mp4"),
])
def test_a_failed_overview_is_recorded_and_skipped_after_max_attempts(scene, mode, error):
    settings, _ = scene
    failing = with_mode(settings, mode)
    for attempts in (1, 2):
        [job], _ = plan(failing)
        result = overview_job(failing, job)
        assert not result.ok and error in result.error
        failed = read_failed(folder_of(settings))[OVERVIEW_FILE]
        assert (failed["attempts"], failed["checkpoint"], failed["script"]) == (attempts, "model_100.pt", OVERVIEW_SCRIPT)
        assert error in failed["error"] and failed["seed"] == 42
    assert read_overviews(folder_of(settings)) == {} and not (folder_of(settings) / OVERVIEW_FILE).exists()
    jobs, [skip] = plan(failing)
    assert jobs == [] and skip.checkpoint == "model_100.pt"
    assert skip.reason.startswith("failed before: all_modes.mp4: ")
    assert plan(replace(failing, render=replace(failing.render, seed=7)))[1] == []  # another setup is tried again
    [job], _ = plan(failing, force=True)
    assert overview_job(settings, job).ok and read_failed(folder_of(settings)) == {}


def test_a_failed_overview_leaves_the_videos_and_the_earlier_overview(scene, monkeypatch):
    """A failing overview neither fails nor removes the recorder's videos, and keeps the overview it had."""
    settings, _ = scene
    monkeypatch.setattr(tracker.render, "PLAY_SCRIPT", FAKE_PLAY)
    store = indexed(settings)
    [render] = plan_renders(settings, store)[0]
    assert render_job(settings, render).ok
    [job], _ = plan_overviews(settings, store)
    assert overview_job(settings, job).ok
    folder = folder_of(settings)
    before = {p.name: p.read_bytes() for p in folder.iterdir() if p.name != OVERVIEW_MANIFEST}
    assert not overview_job(with_mode(settings, "fail"), replace(job, reason="forced")).ok
    assert {p.name: p.read_bytes() for p in folder.iterdir() if p.name != OVERVIEW_MANIFEST} == before
    assert sorted(read_overviews(folder)) == [OVERVIEW_FILE] and read_failed(folder)[OVERVIEW_FILE]["attempts"] == 1
    assert plan_renders(settings, store) == ([], [Skipped(RID, "up to date", "model_100.pt")])
    assert read_manifest(folder)["mode_00.mp4"]["frames"] == 30 and "failed" not in json.loads(
        (folder / "render.json").read_text())
    store.close()


def test_a_timeout_kills_the_script(scene):
    settings, _ = scene
    hanging = with_mode(settings, "hang")
    hanging = replace(hanging, render=replace(hanging.render, timeout_minutes=0.01))
    [job], _ = plan(hanging)
    result = overview_job(hanging, job)
    assert not result.ok and "timed out" in result.error


def test_a_missing_script_skips_the_run_and_records_nothing(scene):
    """While the lab has no such script, nothing is run and no failed attempt is counted."""
    settings, _ = scene
    (settings.render.lab_dir / OVERVIEW_SCRIPT).unlink()
    assert plan(settings) == ([], [Skipped(RID, f"no overview script {OVERVIEW_SCRIPT}")])
    summary = overview(settings)
    assert summary.results == () and summary.failed == 0
    assert not folder_of(settings).exists()


@pytest.mark.parametrize("name", ["all modes.mp4", "../all.mp4", "all_modes.webm", "all_modes", "notes.txt",
                                  ".hidden.mp4", "play.mp4", "mode_00.mp4", ""])
def test_bad_overview_file_names_skip_the_run_s_overviews(scene, monkeypatch, name):
    """A name that is not `<name>.mp4` or an image's, or that is one of the run's variant files, is refused."""
    settings, _ = scene
    with_hook(settings, monkeypatch, overview_scripts={name: OVERVIEW_SCRIPT, "fine.png": OVERVIEW_SCRIPT})
    assert plan(settings) == ([], [Skipped(RID, f"bad overview files: [{name!r}]")])


def test_a_file_put_there_by_hand_is_not_overwritten(scene):
    settings, _ = scene
    folder = folder_of(settings)
    folder.mkdir(parents=True)
    (folder / OVERVIEW_FILE).write_bytes(b"mine")
    [job], _ = plan(settings)
    result = overview_job(settings, job)
    assert not result.ok and "was not made by an overview script" in result.error
    assert (folder / OVERVIEW_FILE).read_bytes() == b"mine" and read_failed(folder) == {}  # not a failed attempt


def test_one_failure_does_not_stop_the_other_overviews(scene):
    settings, root = scene
    make_run(root, "exp", "2026-01-02_00-00-00_b", modes=2)
    (settings.render.lab_dir / OVERVIEW_SCRIPT).write_text(
        "import sys\nif '_a/' in ' '.join(sys.argv): sys.exit(5)\n" + FAKE_OVERVIEW.read_text())
    seen = []
    summary = overview(settings, on_result=seen.append)
    assert [(r.run_id.rsplit("_", 1)[1], r.ok) for r in summary.results] == [("a", False), ("b", True)]
    assert summary.failed == 1 and list(summary.results) == seen


def test_overviews_wait_for_the_render_lock(scene):
    settings, _ = scene
    settings.state_dir.mkdir(parents=True, exist_ok=True)
    with (settings.state_dir / LOCK_FILE).open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with pytest.raises(RenderBusy):
            overview(settings)


def test_running_runs_are_skipped_with_the_render_s_setting(scene):
    """`skip_running` holds for the overviews: they are planned for the checkpoints a render is planned for."""
    settings, root = scene
    make_run(root, "exp", "2026-01-02_00-00-00_b", modes=2, events=True)
    store = indexed(settings, now=time.time())  # the events file was just written, so that run is `running`
    try:
        assert store.get_run("loc/exp/2026-01-02_00-00-00_b").status == "running"
        assert [job.render.run_id for job in plan_overviews(settings, store)[0]] == [RID]
        unskipped = replace(settings, render=replace(settings.render, skip_running=False))
        assert [job.render.run_id for job in plan_overviews(unskipped, store)[0]] == [
            RID, "loc/exp/2026-01-02_00-00-00_b"]
    finally:
        store.close()


def test_overviews_continue_the_render_s_progress_as_renders(scene):
    settings, root = scene
    make_run(root, "exp", "2026-01-02_00-00-00_b", modes=2)
    ProgressWriter(settings, RenderProgress(started_at=1000.0, total=2, done=2, visualizations_total=4,
                                            visualizations_done=4)).finish()
    during = []
    summary = overview(settings, render_started=1000.0, on_result=lambda result: during.append(read_progress(settings)))
    assert summary.failed == 0 and len(during) == 2
    assert (during[0].started_at, during[0].total, during[0].done, during[0].finished_at) == (1000.0, 4, 3, None)
    assert (during[0].visualizations_total, during[0].visualizations_done) == (6, 5)
    end = read_progress(settings)
    assert (end.total, end.done, end.failed, end.visualizations_done, end.current) == (4, 4, 0, 6, ())
    assert end.finished_at is not None


def test_overviews_alone_start_their_own_progress_and_name_the_run(scene, monkeypatch):
    import tracker.overview
    settings, _ = scene
    ProgressWriter(settings, RenderProgress(started_at=1000.0, total=5, done=5)).finish()  # an earlier render
    seen = []
    real = tracker.overview.overview_job
    monkeypatch.setattr(tracker.overview, "overview_job",
                        lambda settings, job: (seen.append(read_progress(settings)), real(settings, job))[1])
    overview(with_mode(settings, "fail"), render_started=2000.0)
    assert seen[0].current == (RID,) and seen[0].total == 1 and seen[0].started_at > 1000.0
    end = read_progress(settings)
    assert (end.total, end.done, end.failed, end.visualizations_done) == (1, 1, 1, 0)


def test_nothing_to_render_leaves_the_progress_file(scene):
    settings, _ = scene
    assert overview(settings).failed == 0
    before = read_progress(settings)
    assert overview(settings).results == () and read_progress(settings) == before


def test_manifest_round_trip_and_unreadable_files(tmp_path):
    assert read_overviews(tmp_path) == {} and read_failed(tmp_path) == {}
    write_overviews(tmp_path, {"a.mp4": {"checkpoint": "model_1.pt"}}, {"b.png": {"attempts": 1}})
    assert read_overviews(tmp_path) == {"a.mp4": {"checkpoint": "model_1.pt"}}
    assert read_failed(tmp_path) == {"b.png": {"attempts": 1}}
    write_overviews(tmp_path, {"a.mp4": {"checkpoint": "model_1.pt"}}, {})
    assert json.loads((tmp_path / OVERVIEW_MANIFEST).read_text()) == {
        "version": 1, "overviews": {"a.mp4": {"checkpoint": "model_1.pt"}}}
    for content in ('{"version": 1, "over', "[]", '{"overviews": 3, "failed": [1]}', '{"overviews": {"a.mp4": 3}}'):
        (tmp_path / OVERVIEW_MANIFEST).write_text(content)
        assert read_overviews(tmp_path) == {} and read_failed(tmp_path) == {}
