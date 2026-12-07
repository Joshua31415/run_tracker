import os
import time
from dataclasses import replace

import pytest
from render_helpers import (
    COUNT_KEY,
    JOB_RUN,
    TASK,
    indexed,
    local_scene,
    make_run,
    mirrored_scene,
)
from testlab import jobs

import tracker.render
from tracker.config import RenderExperimentCfg
from tracker.render import RenderJob, Skipped, plan_renders
from tracker.render_manifest import MANIFEST_FILE, read_manifest, write_manifest
from tracker.visualizations import iteration_dir, move_flat_videos, visualization_dir

RUN = "2026-01-01_00-00-00_a"
RID = f"loc/exp/{RUN}"


def plan(settings, **kwargs):
    store = indexed(settings)
    try:
        return plan_renders(settings, store, **kwargs)
    finally:
        store.close()


def mark_rendered(settings, job: RenderJob, **entry) -> None:
    """Make `job`'s videos look rendered: the files and a matching manifest."""
    folder = iteration_dir(settings, job.run_id, job.iteration)
    folder.mkdir(parents=True, exist_ok=True)
    for name in job.visualizations:
        (folder / name).write_bytes(b"video")
    base = {"checkpoint": job.checkpoint.name, "episodes": job.episodes, "seed": job.seed, "same_start": True,
            "diverged": None}
    write_manifest(folder, {name: {**base, **entry} for name in job.visualizations})



def mark_failed(settings, job: RenderJob, **changes) -> None:
    """Record a failed render of `job` (two attempts unless changed), keeping the manifest's videos."""
    folder = iteration_dir(settings, job.run_id, job.iteration)
    failed = {"checkpoint": job.checkpoint.name, "episodes": job.episodes, "seed": job.seed, "same_start": True,
              "lab_commit": None, "overrides": list(job.overrides), "error": "boom", "attempts": 2,
              "failed_at": "2026-11-19T10:00:00", **changes}
    write_manifest(folder, read_manifest(folder), failed=failed)

def test_mode_run_gives_one_job_with_k_videos(tmp_path):
    settings, root = local_scene(tmp_path)
    run_dir = make_run(root, "exp", RUN, modes=4)
    jobs, skipped = plan(settings)
    assert skipped == []
    [job] = jobs
    assert job.run_id == RID and job.run_dir == run_dir and job.checkpoint == run_dir / "model_100.pt"
    assert job.variants == ("mode_00", "mode_01", "mode_02", "mode_03")
    assert job.visualizations == ("mode_00.mp4", "mode_01.mp4", "mode_02.mp4", "mode_03.mp4")
    assert (job.episodes, job.seed, job.reason) == (3, 42, "new")


def test_a_hook_s_replayed_config_keys_become_overrides(tmp_path):
    """The run's saved terrain friction is replayed, so that a default changed in the lab since does not apply."""
    settings, root = local_scene(tmp_path)
    run_dir = make_run(root, "exp", RUN, modes=2)
    with (run_dir / "params/env.yaml").open("a") as f:
        f.write("scene:\n  terrain:\n    friction: 0.8\n")
    [job] = plan(settings)[0]
    assert job.overrides == ("env.scene.terrain.friction=0.8",)
    set_in_training = RenderExperimentCfg(task=TASK, overrides=("env.scene.terrain.friction=1.0",))
    settings = replace(settings, render=replace(settings.render, experiments={"exp": set_in_training}))
    [job] = plan(settings)[0]
    assert job.overrides == ("env.scene.terrain.friction=1.0",)


CHANGES = """\
renames:
  - old: agent.algorithm.old_lr
    new: agent.algorithm.lr
added:
  - key: env.commands.mode.mirrored
    value: false
  - key: env.actions.motion.mirror
    value: null
  - key: agent.max_iterations_scale
    value: 1
"""


def test_the_lab_s_key_changes_replay_an_older_run_in_today_s_code(tmp_path):
    """A renamed key of the training overrides gets its new name; a key the lab added since is set to the
    value runs from before had, where the run has that part of the config (it has no `actions.motion`). An
    agent key keeps today's default: the run has `agent.max_iterations`, but the section may be another class."""
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN, modes=2)
    (tmp_path / "changes.yaml").write_text(CHANGES)
    trained = RenderExperimentCfg(task=TASK, overrides=("agent.algorithm.old_lr=0.1",))
    settings = replace(settings, lab_key_changes=tmp_path / "changes.yaml",
                       render=replace(settings.render, experiments={"exp": trained}))
    [job] = plan(settings)[0]
    assert job.overrides == ("agent.algorithm.lr=0.1", "env.commands.mode.mirrored=false")
    assert job.added_keys == (("env.commands.mode.mirrored", False),)
    # a failure with other overrides (e.g. before the lab recorded the change) is tried again
    mark_failed(settings, job, overrides=["agent.algorithm.old_lr=0.1"])
    assert [j.run_id for j in plan(settings)[0]] == [RID]
    mark_failed(settings, job)
    assert plan(settings)[0] == []


def test_a_run_without_the_replayed_key_gets_no_override(tmp_path):
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN, modes=2)
    [job] = plan(settings)[0]
    assert job.overrides == ()


def test_single_mode_run_gets_mode_00(tmp_path):
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN, modes=1)
    [job] = plan(settings)[0]
    assert job.variants == ("mode_00",) and job.visualizations == ("mode_00.mp4",)


def test_run_without_modes_gets_play_mp4(tmp_path):
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN)
    [job] = plan(settings)[0]
    assert job.variants == () and job.visualizations == ("play.mp4",)


def test_task_without_hook_renders_one_video(tmp_path):
    settings, root = local_scene(tmp_path, experiments={"exp": RenderExperimentCfg(task="Walk")})
    make_run(root, "exp", RUN, modes=8)
    jobs, _ = plan_renders(settings, indexed(settings))
    assert [(j.variants, j.visualizations, j.task_hook) for j in jobs] == [((), ("play.mp4",), None)]


def test_mode_task_gets_one_video_per_mode(tmp_path):  # the helpers' fallback task is the `modes` hook's
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN, modes=2)
    (job,), _ = plan_renders(settings, indexed(settings))
    assert job.visualizations == ("mode_00.mp4", "mode_01.mp4") and job.task_hook.name == "modes"


@pytest.mark.parametrize(("returned", "reason"), [
    (["a/b"], "bad variants: ['a/b']"), (["x", "x"], "bad variants: ['x', 'x']"), (["play"], "bad variants: ['play']"),
    ([""], "bad variants: ['']"), ([["a"]], "bad variants: [['a']]"), ([{}], "bad variants: [{}]"),
    (["clip.mp4"], "bad variants: ['clip.mp4']"),  # its video would be clip.mp4.mp4
    (["mode_00", "map.png"], "image variants need a task hook that plays its task itself: ['map.png']"),
    (ValueError("bad mode count"), "bad mode count"),
])
def test_bad_variants_skip_the_run(tmp_path, monkeypatch, returned, reason):
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN, modes=2)  # run A
    make_run(root, "exp", "2026-01-02_00-00-00_b")  # run B: no mode count
    hook = settings.profile.task_hook(TASK)

    def variants(config):
        if COUNT_KEY not in config:
            return []
        if isinstance(returned, Exception):
            raise returned
        return returned

    monkeypatch.setattr(settings.profile, "task_hook", lambda task: replace(hook, variants=variants))
    jobs, skipped = plan(settings)
    assert skipped == [Skipped(RID, reason)] and [j.run_id for j in jobs] == ["loc/exp/2026-01-02_00-00-00_b"]
    assert jobs[0].visualizations == ("play.mp4",)


def test_failing_hook_skips_the_run(tmp_path, monkeypatch):
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN, modes=2)
    hook = settings.profile.task_hook(TASK)
    monkeypatch.setattr(settings.profile, "task_hook", lambda task: replace(hook, variants=lambda config: config[1]))
    assert plan(settings) == ([], [Skipped(RID, "task hook modes: KeyError: 1")])


def test_an_index_read_error_is_not_blamed_on_the_hook(tmp_path, monkeypatch):
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN, modes=2)
    store = indexed(settings)

    def unreadable(run_id):
        raise OSError("index gone")

    monkeypatch.setattr(store, "get_config", unreadable)
    assert plan_renders(settings, store) == (
        [], [Skipped(RID, "could not read its files: OSError: index gone", error=True)])
    store.close()


def test_two_hooks_matching_the_task_skip_the_run(tmp_path, monkeypatch):
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN, modes=2)
    hook = settings.profile.task_hook(TASK)
    monkeypatch.setattr(settings.profile, "_task_hooks", (hook, replace(hook, name="other")))
    assert plan(settings) == ([], [Skipped(RID, f"task {TASK}: matched by task hooks modes and other")])


def test_latest_checkpoint_wins(tmp_path):
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN, checkpoints=("model_100.pt", "model_9999.pt", "model_999.pt", "model_best.pt"))
    [job] = plan(settings)[0]
    assert job.checkpoint.name == "model_9999.pt"


def test_task_and_overrides_from_the_job_log(tmp_path):
    settings, root = mirrored_scene(tmp_path)
    make_run(root, "walk_modes", JOB_RUN, modes=1)
    [job] = plan(settings)[0]
    assert job.task == TASK
    assert job.overrides == ("env.commands.mode.num_modes=1", "agent.algorithm.warmup_iterations=0")
    assert job.dropped_overrides == ("env.curriculum.episode_length.params.initial_length_s=10.0",)


def test_job_log_without_command_falls_back(tmp_path):
    settings, root = mirrored_scene(tmp_path)
    log = next(jobs.logs_root(settings, settings.sources[0]).iterdir())
    log.write_text("".join(line for line in log.read_text().splitlines(keepends=True) if "command:" not in line))
    make_run(root, "exp", JOB_RUN)
    [job] = plan(settings)[0]
    assert job.task == TASK and job.overrides == ()  # the log's command has overrides


def test_fallback_experiment_entry(tmp_path):
    settings, root = local_scene(tmp_path)
    settings = replace(settings, render=replace(settings.render, experiments={
        "exp": replace(settings.render.experiments["exp"], overrides=("env.a=1", "env.curriculum.b=2"))}))
    make_run(root, "exp", RUN)
    [job] = plan(settings)[0]
    assert (job.task, job.overrides, job.dropped_overrides) == (
        TASK, ("env.a=1",), ("env.curriculum.b=2",))


def test_no_task_known(tmp_path):
    settings, root = local_scene(tmp_path)
    make_run(root, "other", RUN)
    assert plan(settings) == ([], [Skipped("loc/other/" + RUN, "no task known")])


def test_no_checkpoint(tmp_path):
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN, checkpoints=("model_best.pt",))
    assert plan(settings) == ([], [Skipped(RID, "no checkpoint")])


def test_no_params_folder_is_skipped_not_raised(tmp_path):
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN, params=False)
    make_run(root, "exp", "2026-01-02_00-00-00_b")
    jobs, skipped = plan(settings)
    assert skipped == [Skipped(RID, "no saved config")]
    assert [job.run_id for job in jobs] == ["loc/exp/2026-01-02_00-00-00_b"]


@pytest.mark.parametrize("value", ["0", "many", "2.5", "-1", "true"])
def test_bad_mode_count(tmp_path, value):
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN, modes=value)
    assert plan(settings) == ([], [Skipped(RID, "bad mode count")])


def test_running_run_skipped(tmp_path):
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN, events=True)
    store = indexed(settings, now=time.time())  # the events file was just written, so the run is `running`
    assert store.get_run(RID).status == "running"
    assert plan_renders(settings, store) == ([], [Skipped(RID, "running")])
    eager = replace(settings, render=replace(settings.render, skip_running=False))
    assert [job.run_id for job in plan_renders(eager, store)[0]] == [RID]
    store.close()


def test_up_to_date_and_reasons_to_render_again(tmp_path):
    settings, root = local_scene(tmp_path)
    run_dir = make_run(root, "exp", RUN, modes=2)
    [job] = plan(settings)[0]
    mark_rendered(settings, job)
    assert plan(settings) == ([], [Skipped(RID, "up to date", "model_100.pt")])
    assert [j.reason for j in plan(settings, force=True)[0]] == ["forced"]
    assert [j.reason for j in plan(settings, episodes=5)[0]] == ["settings changed"]
    assert plan(settings, episodes=5)[0][0].episodes == 5
    other_seed = replace(settings, render=replace(settings.render, seed=7))
    assert [j.reason for j in plan(other_seed)[0]] == ["settings changed"]

    (iteration_dir(settings, RID, 100) / "mode_01.mp4").unlink()
    assert [j.reason for j in plan(settings)[0]] == ["missing file"]
    mark_rendered(settings, job)

    (run_dir / "model_200.pt").write_bytes(b"newer")
    [newer] = plan(settings)[0]
    assert (newer.reason, newer.checkpoint.name, newer.iteration) == ("new checkpoint", "model_200.pt", 200)  # a new folder


def test_up_to_date_after_the_move(tmp_path):
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN, modes=2, checkpoints=("model_100.pt", "model_9999.pt"))
    [job] = plan(settings)[0]
    folder = visualization_dir(settings, RID)  # rendered before iteration folders: into the run's folder
    folder.mkdir(parents=True)
    for name in job.visualizations:
        (folder / name).write_bytes(b"video")
    base = {"checkpoint": "model_9999.pt", "episodes": job.episodes, "seed": job.seed, "same_start": True,
            "diverged": None}
    write_manifest(folder, {name: base for name in job.visualizations})
    assert move_flat_videos(settings).moved == 2
    assert plan(settings) == ([], [Skipped(RID, "up to date", "model_9999.pt")])


def test_entry_written_before_task_hooks_is_up_to_date(tmp_path):
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN, modes=2)
    [job] = plan(settings)[0]
    assert job.task_hook is not None
    # an entry as renders wrote it before task hooks: no `task_hook`, no `task_hook_sha`
    mark_rendered(settings, job, task=job.task, overrides=[], dropped_overrides=[], lab_commit="c", lab_dirty=False,
                  rendered_at="2026-11-19T10:00:00", episodes_recorded=3, frames=30, termination_differences=None)
    assert all("task_hook" not in entry for entry in read_manifest(iteration_dir(settings, RID, 100)).values())
    assert plan(settings) == ([], [Skipped(RID, "up to date", "model_100.pt")])


def test_diverged_video_is_up_to_date(tmp_path):
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN, modes=2)
    mark_rendered(settings, plan(settings)[0][0], diverged={"step": 36, "episode": 0})
    assert plan(settings) == ([], [Skipped(RID, "up to date", "model_100.pt")])


def test_corrupt_manifest_means_new(tmp_path):
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN)
    mark_rendered(settings, plan(settings)[0][0])
    (iteration_dir(settings, RID, 100) / MANIFEST_FILE).write_text('{"version": 1, "vid')
    assert [j.reason for j in plan(settings)[0]] == ["new"]


def test_filters(tmp_path):
    settings, root = local_scene(tmp_path)
    settings = replace(settings, render=replace(settings.render, experiments={
        **settings.render.experiments, "other": settings.render.experiments["exp"]}))
    for experiment, name in (("exp", "2026-01-01_00-00-00_k4"), ("exp", "2026-01-02_00-00-00_k8"),
                             ("other", "2026-01-03_00-00-00_k8")):
        make_run(root, experiment, name)
    ids = lambda **kw: [job.run_id for job in plan(settings, **kw)[0]]  # noqa: E731
    assert ids() == ["loc/exp/2026-01-01_00-00-00_k4", "loc/exp/2026-01-02_00-00-00_k8",
                     "loc/other/2026-01-03_00-00-00_k8"]
    assert ids(run="k8") == ["loc/exp/2026-01-02_00-00-00_k8", "loc/other/2026-01-03_00-00-00_k8"]
    assert ids(experiment="other") == ["loc/other/2026-01-03_00-00-00_k8"]
    assert ids(run="k8", experiment="exp") == ["loc/exp/2026-01-02_00-00-00_k8"]
    assert ids(experiment="oth") == []  # exact match only

    for job in plan(settings)[0]:
        mark_rendered(settings, job)
    jobs, skipped = plan(settings, run="k4", force=True)
    assert [(job.run_id, job.reason) for job in jobs] == [("loc/exp/2026-01-01_00-00-00_k4", "forced")]
    assert skipped == []  # runs outside the filter are not reported at all


def test_plan_writes_nothing(tmp_path):
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN, modes=2)
    store = indexed(settings)

    def snapshot():
        return sorted((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in tmp_path.rglob("*")
                      if "index" not in p.parts)

    before = snapshot()
    plan_renders(settings, store)
    assert snapshot() == before and not settings.visualizations_root.exists()
    store.close()


def test_rendering_off_plans_nothing(tmp_path):
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN)
    with pytest.raises(RuntimeError, match=r"\[render\]"):
        plan(replace(settings, render=None))
    assert os.listdir(root) == ["exp"]


JOB_SCRIPT = """\
command: python cli/train.py --task Walk-Modes --max_iterations 10000 env.commands.mode.num_modes=8 env.observations.mode_inference.history_length={length} --run_name modes-k8-win25
"""


def scripted_scene(tmp_path):
    """An ssh source without job logs, with two mirrored job scripts for the same run name."""
    settings, root = mirrored_scene(tmp_path)
    src = replace(settings.sources[0], launcher_options={**settings.sources[0].launcher_options,
                                                     "scripts_path": "/remote/jobs"})
    settings = replace(settings, sources=(src,))
    for log in jobs.logs_root(settings, src).iterdir():
        log.unlink()
    scripts = jobs.scripts_root(settings, src)
    scripts.mkdir(parents=True)
    (scripts / "Walk-Modes_modes-k8-win25_20261118_162403.job").write_text(JOB_SCRIPT.format(length=10))
    (scripts / "Walk-Modes_modes-k8-win25_20261118_162619.job").write_text(JOB_SCRIPT.format(length=25))
    make_run(root, "walk_modes", "2026-11-18_23-14-55_modes-k8-win25", modes=8)
    return settings, src


def test_without_a_known_job_the_newest_script_before_the_run_is_used(tmp_path):
    settings, src = scripted_scene(tmp_path)
    [job] = plan(settings)[0]
    assert job.task == TASK
    assert job.overrides[-1] == "env.observations.mode_inference.history_length=25"


def test_a_deleted_run_keeps_its_job_script(tmp_path):
    settings, src = scripted_scene(tmp_path)
    scripts = jobs.scripts_root(settings, src)
    for script in scripts.iterdir():
        script.unlink()
    (scripts / "Task_long_k8_20261118_230000.job").write_text(
        JOB_SCRIPT.format(length=10).replace("modes-k8-win25", "long_k8"))
    root = settings.runs_root(src)
    make_run(root, "other", "2026-11-18_23-14-55_k8", modes=8)
    k8 = f"{src.name}/other/2026-11-18_23-14-55_k8"
    assert [job.run_id for job in plan(settings, run="_k8")[0]] == [k8]  # long_k8's script counts as k8's
    deleted = frozenset({f"{src.name}/other/2026-11-18_23-14-50_long_k8"})  # its files were removed
    assert plan(settings, run="_k8", deleted=deleted) == ([], [Skipped(k8, "no task known")])


def test_run_skipped_after_max_attempts(tmp_path):
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN, modes=2)
    [job] = plan(settings)[0]
    mark_failed(settings, job, attempts=1)
    assert [j.reason for j in plan(settings)[0]] == ["new"]  # tried again until it has failed max_attempts times
    mark_failed(settings, job)
    assert plan(settings) == ([], [Skipped(RID, "failed before: boom", "model_100.pt")])
    patient = replace(settings, render=replace(settings.render, max_attempts=3))
    assert [j.run_id for j in plan(patient)[0]] == [RID]
    mark_failed(settings, job, error="play script exited with code 3: Traceback\n  File x\n\nboom")
    assert plan(settings) == ([], [Skipped(RID, "failed before: play script exited with code 3: Traceback; "
                                                "File x; boom", "model_100.pt")])  # one line


def test_failed_run_retried_when_something_changed(tmp_path, monkeypatch):
    settings, root = local_scene(tmp_path)
    run_dir = make_run(root, "exp", RUN, modes=2)
    [job] = plan(settings)[0]
    mark_rendered(settings, job)
    (run_dir / "model_200.pt").write_bytes(b"newer")
    [newer] = plan(settings)[0]
    mark_failed(settings, newer)
    assert plan(settings) == ([], [Skipped(RID, "failed before: boom", "model_200.pt")])

    (iteration_dir(settings, RID, 200) / MANIFEST_FILE).unlink()
    mark_failed(settings, job)  # it failed on the older checkpoint: recorded in that checkpoint's folder
    assert [j.reason for j in plan(settings)[0]] == ["new checkpoint"]  # 100 has videos
    mark_failed(settings, newer)
    assert [j.episodes for j in plan(settings, episodes=5)[0]] == [5]
    for change in ({"seed": 7}, {"same_start": False}):
        changed = replace(settings, render=replace(settings.render, **change))
        assert [j.run_id for j in plan(changed)[0]] == [RID]
    assert [j.reason for j in plan(settings, force=True)[0]] == ["forced"]
    monkeypatch.setattr(tracker.render, "read_lab_commit", lambda lab_dir: "def")  # another lab commit
    assert [j.run_id for j in plan(settings)[0]] == [RID]


def test_failure_of_an_up_to_date_run_is_ignored(tmp_path):
    settings, root = local_scene(tmp_path)
    make_run(root, "exp", RUN)
    [job] = plan(settings)[0]
    mark_rendered(settings, job)
    mark_failed(settings, job)  # e.g. a forced render that failed: the videos are still current
    assert plan(settings) == ([], [Skipped(RID, "up to date", "model_100.pt")])


# Every kept checkpoint (`[sync] checkpoint_every`) gets its own job.

KEPT = ("model_2500.pt", "model_5000.pt", "model_9999.pt")


def keeping(settings, every: int = 2500):
    return replace(settings, sync_checkpoint_every=every)


def test_plan_has_a_job_per_kept_checkpoint(tmp_path):
    settings, root = local_scene(tmp_path)
    settings = keeping(settings)
    run_dir = make_run(root, "exp", RUN, modes=2, checkpoints=(*KEPT, "model_3000.pt"))  # 3000 is not kept
    jobs, skipped = plan(settings)
    assert skipped == []
    assert [(job.checkpoint, job.iteration, job.reason) for job in jobs] == [
        (run_dir / "model_9999.pt", 9999, "new"), (run_dir / "model_5000.pt", 5000, "new"),
        (run_dir / "model_2500.pt", 2500, "new")]
    assert len({iteration_dir(settings, RID, job.iteration) for job in jobs}) == 3
    assert all(job.visualizations == ("mode_00.mp4", "mode_01.mp4") for job in jobs)

    mark_rendered(settings, jobs[0])
    jobs, skipped = plan(settings)
    assert [(job.iteration, job.reason) for job in jobs] == [(5000, "new checkpoint"), (2500, "new checkpoint")]
    assert skipped == [Skipped(RID, "up to date", "model_9999.pt")]
    assert [job.iteration for job in plan(keeping(settings, 0))[0]] == []  # 0: the latest only


def test_checkpoints_are_rendered_latest_first(tmp_path):
    settings, root = local_scene(tmp_path)
    settings = keeping(settings)
    make_run(root, "exp", "2026-01-02_00-00-00_b", checkpoints=("model_2500.pt", "model_7500.pt", "model_5000.pt"))
    make_run(root, "exp", RUN, checkpoints=KEPT)
    assert [(job.run_id, job.iteration) for job in plan(settings)[0]] == [
        (RID, 9999), (RID, 5000), (RID, 2500),
        ("loc/exp/2026-01-02_00-00-00_b", 7500), ("loc/exp/2026-01-02_00-00-00_b", 5000),
        ("loc/exp/2026-01-02_00-00-00_b", 2500)]


def test_failure_memory_is_per_checkpoint(tmp_path):
    settings, root = local_scene(tmp_path)
    settings = keeping(settings)
    make_run(root, "exp", RUN, checkpoints=KEPT)
    jobs = plan(settings)[0]
    mark_failed(settings, jobs[2])  # 2500 failed twice
    jobs, skipped = plan(settings)
    assert [job.iteration for job in jobs] == [9999, 5000]
    assert skipped == [Skipped(RID, "failed before: boom", "model_2500.pt")]
    assert [job.iteration for job in plan(settings, force=True)[0]] == [9999, 5000, 2500]


def test_running_run_is_skipped_for_all_checkpoints(tmp_path):
    settings, root = local_scene(tmp_path)
    settings = keeping(settings)
    make_run(root, "exp", RUN, checkpoints=KEPT, events=True)
    store = indexed(settings, now=time.time())
    assert plan_renders(settings, store) == ([], [Skipped(RID, "running")])
    eager = replace(settings, render=replace(settings.render, skip_running=False))
    assert [job.iteration for job in plan_renders(eager, store)[0]] == [9999, 5000, 2500]
    store.close()


def test_new_or_new_checkpoint(tmp_path):
    # "new checkpoint" when another iteration folder of the run has videos; "new" when none has.
    settings, root = local_scene(tmp_path)
    run_dir = make_run(root, "exp", RUN, checkpoints=("model_100.pt",))
    [job] = plan(settings)[0]
    folder = iteration_dir(settings, RID, 100)
    folder.mkdir(parents=True)
    write_manifest(folder, {})  # a folder without videos counts as nothing rendered
    (run_dir / "model_200.pt").write_bytes(b"newer")
    assert [(j.iteration, j.reason) for j in plan(settings)[0]] == [(200, "new")]
    mark_rendered(settings, job)
    assert [(j.iteration, j.reason) for j in plan(settings)[0]] == [(200, "new checkpoint")]
