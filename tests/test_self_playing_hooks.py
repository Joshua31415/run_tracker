"""Task hooks that play their task themselves (`PLAYS_ITSELF`): the test lab's `prior` hook."""

import shutil
import sys
from pathlib import Path

import pytest
from render_helpers import FIXTURE_EVENTS, indexed, local_scene

from tracker.config import RenderExperimentCfg
from tracker.profiles.hooks import load_hooks
from tracker.render import Skipped, plan_renders, render_job
from tracker.render_manifest import MANIFEST_FILE, read_manifest
from tracker.visualizations import iteration_dir

TASK = "Motion-Prior"
RUN = "2026-01-01_00-00-00_prior"
RID = f"loc/prior/{RUN}"


def prior_scene(tmp_path: Path, *, kind: bool = True, **render_overrides):
    """Settings whose experiment `prior` has the motion prior task, and one run of it without a saved
    env config."""
    settings, root = local_scene(tmp_path, experiments={"prior": RenderExperimentCfg(task=TASK)}, **render_overrides)
    run_dir = root / "prior" / RUN
    (run_dir / "params").mkdir(parents=True)
    (run_dir / "params/agent.yaml").write_text("model:\n  kind: diffusion\n" if kind else "seed: 1\n")
    shutil.copy(FIXTURE_EVENTS, run_dir / FIXTURE_EVENTS.name)
    (run_dir / "model_200000.pt").write_bytes(b"checkpoint")
    return settings, run_dir


def plan(settings):
    store = indexed(settings)
    try:
        return plan_renders(settings, store)
    finally:
        store.close()


def test_run_policy_starts_the_hook_of_a_self_playing_task_only(tmp_path):
    profile = local_scene(tmp_path)[0].profile

    def command(task):
        return profile.run_policy_command(Path("/lab/python"), Path("/lab/play.py"), task, Path("/runs/model_5.pt"),
                                          8, ("--viz", "newton_gl"), ("env.a=1",))

    hook = profile.task_hook(TASK)
    assert hook.name == "prior" and hook.plays_itself
    assert command(TASK) == ["/lab/python", str(hook.path), "--play", "--checkpoint", "/runs/model_5.pt",
                             "--num-envs", "8"]
    for task in ("Walk-Modes", "Some-Task-Without-Hook"):  # a hook without PLAYS_ITSELF, and none
        assert command(task) == ["/lab/python", "/lab/play.py", "--task", task, "--checkpoint", "/runs/model_5.pt",
                                 "--num_envs", "8", "--viz", "newton_gl", "env.a=1"]


def test_run_of_a_self_playing_task_needs_no_saved_env_config(tmp_path):
    settings, run_dir = prior_scene(tmp_path)
    jobs, skipped = plan(settings)
    assert skipped == []
    [job] = jobs
    assert (job.run_id, job.task, job.checkpoint) == (RID, TASK, run_dir / "model_200000.pt")
    assert job.variants == ("samples_1", "samples_4", "sample_map.png") and job.task_hook.plays_itself
    # a variant with an image suffix is that image file; any other is the video `<variant>.mp4`
    assert job.visualizations == ("samples_1.mp4", "samples_4.mp4", "sample_map.png")


def test_run_the_hook_does_not_accept_is_skipped(tmp_path):
    settings, _ = prior_scene(tmp_path, kind=False)
    assert plan(settings) == ([], [Skipped(RID, "not a motion prior run")])


def test_play_command_of_a_self_playing_task_runs_the_hook_file(tmp_path):
    settings, run_dir = prior_scene(tmp_path)
    [job] = plan(settings)[0]
    command = settings.profile.play_command(settings.render, job, Path("/out"), Path("/t/render_play.py"))
    assert command == [str(settings.render.python), str(job.task_hook.path), "--output-dir", "/out",
                       "--checkpoint", str(run_dir / "model_200000.pt"), "--episodes", "3", "--seed", "42",
                       "--variants", "samples_1", "samples_4", "sample_map.png"]


def test_the_hook_renders_videos_and_an_image(tmp_path):
    """The hook's videos and its image are placed and recorded together, and a missing image file makes
    the checkpoint stale like a missing video."""
    settings, _ = prior_scene(tmp_path, python=Path(sys.executable))
    settings.render.lab_dir.mkdir()
    [job] = plan(settings)[0]
    result = render_job(settings, job)
    assert result.ok and result.rendered == ("samples_1.mp4", "samples_4.mp4", "sample_map.png")
    assert result.diverged == () and result.no_frames == ()
    folder = iteration_dir(settings, RID, 200000)
    assert sorted(p.name for p in folder.iterdir()) == [MANIFEST_FILE, "sample_map.png", "samples_1.mp4",
                                                        "samples_4.mp4"]
    entries = read_manifest(folder)
    video, image = entries["samples_1.mp4"], entries["sample_map.png"]
    assert (video["frames"], video["episodes_recorded"], video["diverged"]) == (30, 3, None)
    assert not {"frames", "episodes_recorded", "diverged"} & image.keys()  # video-only
    for key in ("checkpoint", "episodes", "seed", "same_start", "task", "task_hook", "rendered_at"):
        assert image[key] == video[key], key
    assert plan(settings) == ([], [Skipped(RID, "up to date", "model_200000.pt")])
    (folder / "sample_map.png").unlink()
    assert [(j.reason, j.visualizations) for j in plan(settings)[0]] == [("missing file", job.visualizations)]


def test_plays_itself_must_be_a_bool(tmp_path):
    tasks = tmp_path / "profile" / "tasks"
    tasks.mkdir(parents=True)
    (tasks / "bad.py").write_text('MATCH = ["T"]\nPLAYS_ITSELF = "yes"\n\ndef variants(config):\n    return []\n')
    with pytest.raises(ValueError, match="PLAYS_ITSELF must be True or False"):
        load_hooks((tasks,))
