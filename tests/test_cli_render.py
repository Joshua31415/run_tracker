"""`tracker render` and the render step of `tracker sync`, through `tracker.cli.main` with the fake play script."""

import sys
from dataclasses import replace
from pathlib import Path

import pytest
from render_helpers import indexed, local_scene, make_lab, make_run
from test_render_run import FAKE_PLAY, RID, RUN, with_mode

import tracker.cli
import tracker.config
import tracker.render
from tracker.cli import main
from tracker.visualizations import iteration_dir


@pytest.fixture
def cli(tmp_path, monkeypatch):
    """A scene with one indexed run; `cli.settings` can be replaced before calling `main`."""
    monkeypatch.setattr(tracker.render, "PLAY_SCRIPT", FAKE_PLAY)
    settings, root = local_scene(tmp_path, python=Path(sys.executable),
                                 env={"FAKE_MODE": "ok", "FAKE_RECORD": str(tmp_path / "record.json")})
    make_lab(settings)
    make_run(root, "exp", RUN, modes=2)
    indexed(settings).close()

    class Scene:
        pass

    scene = Scene()
    scene.settings, scene.root, scene.tmp_path = settings, root, tmp_path
    monkeypatch.setattr(tracker.cli, "load_settings", lambda path: scene.settings)
    return scene


def test_dry_run_prints_the_plan_and_renders_nothing(cli, capsys):
    make_run(cli.root, "exp", "2026-01-02_00-00-00_b", checkpoints=())
    indexed(cli.settings).close()
    assert main(["render", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert f"{RID} @ model_100.pt: new, task Walk-Modes, 2 visualizations" in out
    assert "loc/exp/2026-01-02_00-00-00_b: skipped, no checkpoint" in out
    assert not cli.settings.visualizations_root.exists()


def test_dry_run_names_the_checkpoint(cli, capsys):
    cli.settings = replace(cli.settings, sync_checkpoint_every=2500)
    make_run(cli.root, "exp", "2026-01-02_00-00-00_c", checkpoints=("model_2500.pt", "model_5000.pt"))
    indexed(cli.settings).close()
    assert main(["render", "--run", "_c"]) == 0
    assert "render: 2 visualizations rendered, 0 diverged, 0 up to date, 0 failed, 0 skipped" in capsys.readouterr().out
    (cli.root / "exp" / "2026-01-02_00-00-00_c" / "model_7500.pt").write_bytes(b"newer")
    assert main(["render", "--dry-run"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines == [
        f"{RID} @ model_100.pt: new, task Walk-Modes, 2 visualizations",
        "loc/exp/2026-01-02_00-00-00_c @ model_7500.pt: new checkpoint, task Walk-Modes, 1 visualizations",
        "loc/exp/2026-01-02_00-00-00_c @ model_5000.pt: skipped, up to date",
        "loc/exp/2026-01-02_00-00-00_c @ model_2500.pt: skipped, up to date",
        f"{RID} @ model_100.pt: overview all_modes.mp4, new, task Walk-Modes",  # run c has no modes: no overview
        f"{RID} @ model_100.pt: evaluate, task Walk-Modes",
        "loc/exp/2026-01-02_00-00-00_c @ model_7500.pt: evaluate, task Walk-Modes",
    ]
    assert main(["render"]) == 0
    assert "render: 3 visualizations rendered, 0 diverged, 2 up to date, 0 failed, 0 skipped" in capsys.readouterr().out


def test_dry_run_shows_a_run_whose_video_folder_cannot_be_listed(cli, capsys, monkeypatch):
    from test_render_run import unlistable

    from tracker.visualizations import visualization_dir
    make_run(cli.root, "exp", "2026-01-02_00-00-00_b")
    indexed(cli.settings).close()
    folder = visualization_dir(cli.settings, RID)
    folder.mkdir(parents=True)
    unlistable(monkeypatch, folder)
    assert main(["render", "--dry-run"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines == ["loc/exp/2026-01-02_00-00-00_b @ model_100.pt: new, task Walk-Modes, 1 visualizations",
                     f"{RID}: error: could not read its files: PermissionError: [Errno 13] Permission denied: '{folder}'",
                     "loc/exp/2026-01-02_00-00-00_b @ model_100.pt: evaluate, task Walk-Modes"]
    assert main(["render"]) == 1
    out = capsys.readouterr().out
    assert f"{RID}: error: could not read its files: " in out
    assert "render: 1 visualizations rendered, 0 diverged, 0 up to date, 1 failed, 0 skipped" in out


def test_dry_run_shows_overrides(cli, capsys):
    exp = replace(cli.settings.render.experiments["exp"], overrides=("env.a=1", "env.curriculum.b=2"))
    cli.settings = replace(cli.settings, render=replace(cli.settings.render, experiments={"exp": exp}))
    main(["render", "--dry-run"])
    out = capsys.readouterr().out
    assert "overrides: env.a=1" in out and "dropped: env.curriculum.b=2" in out


def test_render_prints_runs_and_summary(cli, capsys):
    assert main(["render"]) == 0
    out = capsys.readouterr().out
    assert f"{RID} @ model_100.pt: 2 visualizations\n" in out
    assert "render: 2 visualizations rendered, 0 diverged, 0 up to date, 0 failed, 0 skipped" in out
    assert (iteration_dir(cli.settings, RID, 100) / "mode_01.mp4").is_file()
    assert main(["render"]) == 0
    assert "render: 0 visualizations rendered, 0 diverged, 1 up to date, 0 failed, 0 skipped" in capsys.readouterr().out


def test_render_reports_diverged_and_skip_reasons(cli, capsys):
    make_run(cli.root, "other", "2026-01-02_00-00-00_b")
    indexed(cli.settings).close()
    cli.settings = with_mode(cli.settings, "diverged")
    assert main(["render"]) == 0
    out = capsys.readouterr().out
    assert f"{RID} @ model_100.pt: 2 visualizations, 1 diverged (mode_01.mp4)" in out
    assert "render: 2 visualizations rendered, 1 diverged, 0 up to date, 0 failed, 1 skipped" in out
    assert "loc/other/2026-01-02_00-00-00_b: skipped, no task known" in out


def test_failed_run_gives_exit_code_1(cli, capsys):
    cli.settings = with_mode(cli.settings, "fail")
    assert main(["render"]) == 1
    out = capsys.readouterr().out
    assert f"{RID} @ model_100.pt: error: " in out and "boom: the simulator crashed" in out
    assert "0 visualizations rendered, 0 diverged, 0 up to date, 1 failed, 0 skipped" in out


def test_no_render_section(cli, capsys):
    cli.settings = replace(cli.settings, render=None)
    assert main(["render"]) == 1
    assert "render: no [render] section in the config" in capsys.readouterr().out
    assert main(["render", "--dry-run"]) == 1


def test_data_disk_missing(cli, capsys):
    cli.settings = replace(cli.settings, require_mount=cli.tmp_path / "not-a-mount")
    assert main(["render"]) == 1
    assert "render: data disk is not mounted" in capsys.readouterr().out


def test_busy(cli, capsys, monkeypatch):
    def busy(*args, **kwargs):
        raise tracker.render.RenderBusy("another render is running")

    monkeypatch.setattr(tracker.cli, "render_all", busy)
    assert main(["render"]) == 1
    assert "render: another render is running" in capsys.readouterr().out


def test_flags_reach_the_planner(cli, capsys):
    assert main(["render", "--episodes", "5"]) == 0
    assert (iteration_dir(cli.settings, RID, 100) / "mode_00.mp4").read_bytes() == b"video mode_00.mp4 5"
    assert main(["render", "--episodes", "5", "--run", "nothing-matches"]) == 0
    assert "0 visualizations rendered, 0 diverged, 0 up to date" in capsys.readouterr().out
    assert main(["render", "--episodes", "5", "--force", "--experiment", "exp"]) == 0
    assert "2 visualizations rendered" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main(["render", "--episodes", "0"])



def test_run_that_failed_max_attempts_times_is_skipped(cli, capsys):
    cli.settings = with_mode(cli.settings, "fail")
    assert main(["render"]) == 1
    assert main(["render"]) == 1
    capsys.readouterr()
    assert main(["render", "--dry-run"]) == 0
    assert f"{RID} @ model_100.pt: skipped, failed before: " in capsys.readouterr().out
    assert main(["render"]) == 0  # a skipped run is not a failure of this render
    out = capsys.readouterr().out
    assert "0 visualizations rendered, 0 diverged, 0 up to date, 0 failed, 1 skipped" in out
    assert f"{RID} @ model_100.pt: skipped, failed before: " in out and "boom" in out
    assert main(["render", "--force"]) == 1  # tried again


def test_render_reports_a_mode_without_video(cli, capsys):
    cli.settings = with_mode(cli.settings, "diverged0")
    assert main(["render"]) == 0
    out = capsys.readouterr().out
    assert f"{RID} @ model_100.pt: 1 visualizations, no video for mode_00.mp4 (diverged at step 0)\n" in out
    assert "render: 1 visualizations rendered, 1 diverged, 0 up to date, 0 failed, 0 skipped" in out


@pytest.mark.parametrize(("differences", "note"), [
    ({"only_in_playback": ["fell_over"], "only_in_run": []},
     "(played with terminations the run was not trained with: fell_over)"),
    ({"only_in_playback": [], "only_in_run": ["a", "b"]},
     "(the run was trained with terminations the playback lacks: a, b)"),
    ({"only_in_playback": ["c"], "only_in_run": ["a"]},
     "(played with terminations the run was not trained with: c; "
     "the run was trained with terminations the playback lacks: a)"),
])
def test_render_notes_termination_differences(cli, capsys, differences, note):
    import json
    cli.settings = replace(cli.settings, render=replace(cli.settings.render, env={
        **cli.settings.render.env, "FAKE_TERMINATIONS": json.dumps(differences)}))
    assert main(["render"]) == 0
    assert f"{RID} @ model_100.pt: 2 visualizations {note}\n" in capsys.readouterr().out

# `tracker sync` renders after the index step

def visualization_count(settings) -> int:
    store = indexed(settings)
    try:
        return store.get_run(RID).visualization_count
    finally:
        store.close()


def stored_video_count(settings) -> int:
    """The video count as the last index build left it, without building again."""
    from tracker.index import IndexStore
    store = IndexStore(settings.index_dir)
    try:
        return store.get_run(RID).visualization_count
    finally:
        store.close()


def test_sync_renders_and_indexes_again(cli, capsys):
    assert main(["sync"]) == 0
    out = capsys.readouterr().out
    assert "loc: ok" in out and "render: 2 visualizations rendered" in out
    assert out.count("index:") == 2  # once before the render, once after it for the new videos
    assert stored_video_count(cli.settings) == 3  # the two modes and their overview


def test_sync_indexes_again_after_any_render(cli, capsys):
    # As the server does: a render can change the videos without placing one (it removes videos
    # it no longer makes), so the index is updated whenever the render ran.
    main(["sync"])
    capsys.readouterr()
    assert main(["sync"]) == 0
    out = capsys.readouterr().out
    assert "render: 0 visualizations rendered" in out and out.count("index:") == 2


def test_sync_counts_videos_a_render_only_removed(cli, capsys, monkeypatch):
    from tracker.render import RenderSummary
    assert main(["sync"]) == 0
    assert stored_video_count(cli.settings) == 3

    def remove_only(settings, store, **kwargs):
        for video in iteration_dir(settings, RID, 100).glob("*.mp4"):
            video.unlink()
        return RenderSummary(results=(), skipped=())

    monkeypatch.setattr(tracker.cli, "render_all", remove_only)
    assert main(["sync"]) == 0
    assert stored_video_count(cli.settings) == 1  # the overview, made again since its file was gone


def test_sync_does_not_index_again_when_no_render_ran(cli, capsys, monkeypatch):
    def busy(*args, **kwargs):
        raise tracker.render.RenderBusy("another render is running")

    monkeypatch.setattr(tracker.cli, "render_all", busy)
    assert main(["sync"]) == 0
    assert capsys.readouterr().out.count("index:") == 1


def test_sync_no_render_flag(cli, capsys):
    assert main(["sync", "--no-render"]) == 0
    assert "render" not in capsys.readouterr().out and not cli.settings.visualizations_root.exists()


def test_sync_respects_after_sync_and_missing_section(cli, capsys):
    full = cli.settings
    cli.settings = replace(full, render=replace(full.render, after_sync=False))
    assert main(["sync"]) == 0
    cli.settings = replace(full, render=None)
    assert main(["sync"]) == 0
    assert "render" not in capsys.readouterr().out and not full.visualizations_root.exists()


def test_sync_exit_code_when_a_render_fails(cli, capsys):
    cli.settings = with_mode(cli.settings, "fail")
    assert main(["sync"]) == 1
    assert "1 failed" in capsys.readouterr().out
    assert stored_video_count(cli.settings) == 1  # the run is still indexed; its overview does not need the render


def test_sync_when_another_render_is_running(cli, capsys, monkeypatch):
    def busy(*args, **kwargs):
        raise tracker.render.RenderBusy("another render is running")

    monkeypatch.setattr(tracker.cli, "render_all", busy)
    assert main(["sync"]) == 0
    assert "render: another render is running" in capsys.readouterr().out


def test_render_passes_the_deleted_runs(cli, monkeypatch):
    from tracker.annotations import AnnotationStore
    store = AnnotationStore(cli.settings.annotations_db, cli.settings.backups_dir)
    store.mark_deleted(["loc/exp/gone"], 0.0)
    store.close()
    seen = []
    real_plan = tracker.render.plan_renders

    def spy(*args, **kwargs):
        seen.append(kwargs.get("deleted"))
        return real_plan(*args, **kwargs)

    monkeypatch.setattr(tracker.cli, "plan_renders", spy)
    monkeypatch.setattr(tracker.render, "plan_renders", spy)
    assert main(["render", "--dry-run"]) == 0
    assert main(["render"]) == 0
    assert seen == [frozenset({"loc/exp/gone"})] * 2


@pytest.mark.parametrize("dry_run", [False, True])
def test_render_leaves_an_index_of_another_version_alone(cli, capsys, dry_run):
    # A render reads the index; only `serve`, `index` and `sync` create it (under a running server
    # of other code, a render started from this code must not change that server's index).
    import shutil

    from test_indexer import index_files, write_old_index

    from tracker.index import version_dir
    index_dir = cli.settings.index_dir
    shutil.rmtree(version_dir(index_dir))  # what the server of code before versioned folders left
    (index_dir / "sync_state.json").unlink(missing_ok=True)
    write_old_index(index_dir)
    before = index_files(index_dir)
    assert main(["render", "--dry-run"] if dry_run else ["render"]) == 1
    assert ('render: index is of another version; restart the service (or run "tracker index") first\n'
            in capsys.readouterr().out)
    assert index_files(index_dir) == before
    assert not cli.settings.visualizations_root.exists()


@pytest.mark.parametrize("dry_run", [False, True])
def test_render_leaves_a_damaged_index_alone(cli, capsys, dry_run):
    from test_indexer import index_files

    from tracker.index import version_dir
    index_dir = cli.settings.index_dir
    (version_dir(index_dir) / "index.db").write_bytes(b"not sqlite")
    before = index_files(index_dir)
    assert main(["render", "--dry-run"] if dry_run else ["render"]) == 1
    out = capsys.readouterr().out
    assert f"render: index {version_dir(index_dir) / 'index.db'} cannot be read" in out
    assert 'restart the service, or stop it and run "tracker index --rebuild"' in out
    assert index_files(index_dir) == before
    assert not cli.settings.visualizations_root.exists()


def test_render_evaluates_the_checkpoints_it_planned(cli, capsys):
    from tracker.eval_manifest import read_evaluation
    assert main(["render"]) == 0
    out = capsys.readouterr().out
    assert f"{RID} @ model_100.pt: evaluated, 4 scalars\n" in out
    assert "eval: 1 checkpoints evaluated, 0 up to date, 0 failed, 0 skipped" in out
    assert read_evaluation(iteration_dir(cli.settings, RID, 100))["scalars"]["distinct_gaits"] == 2.0
    assert main(["render"]) == 0
    assert "eval: 0 checkpoints evaluated, 1 up to date, 0 failed, 0 skipped" in capsys.readouterr().out
    assert main(["render", "--force-eval"]) == 0
    out = capsys.readouterr().out
    assert "render: 0 visualizations rendered" in out and "eval: 1 checkpoints evaluated, 0 up to date" in out


def test_failed_evaluation_gives_exit_code_1(cli, capsys):
    env = {**cli.settings.render.env, "FAKE_EVAL_MODE": "fail"}
    cli.settings = replace(cli.settings, render=replace(cli.settings.render, env=env))
    assert main(["render"]) == 1
    out = capsys.readouterr().out
    assert "render: 2 visualizations rendered, 0 diverged, 0 up to date, 0 failed, 0 skipped" in out
    assert f"{RID} @ model_100.pt: evaluation error: " in out and "boom: the evaluation crashed" in out
    assert "eval: 0 checkpoints evaluated, 0 up to date, 1 failed, 0 skipped" in out
    assert main(["render"]) == 1 and main(["render"]) == 0  # the second failure is the last attempt
    assert f"{RID} @ model_100.pt: evaluation skipped, failed before: " in capsys.readouterr().out


def test_render_makes_the_overviews_of_the_checkpoints_it_planned(cli, capsys):
    """`tracker render` runs the overview pass after the renders: once per checkpoint, again with
    `--force-overview`, and never as a reason to record the videos again."""
    assert main(["render"]) == 0
    out = capsys.readouterr().out
    assert f"{RID} @ model_100.pt: overview all_modes.mp4\n" in out
    assert "overview: 1 visualizations rendered, 0 up to date, 0 failed, 0 skipped" in out
    assert out.index("render: 2 visualizations rendered") < out.index("overview: 1") < out.index("eval: 1")
    folder = iteration_dir(cli.settings, RID, 100)
    assert (folder / "all_modes.mp4").read_bytes() == b"overview all_modes.mp4 seed 42"
    assert main(["render"]) == 0
    assert "overview: 0 visualizations rendered, 1 up to date, 0 failed, 0 skipped" in capsys.readouterr().out
    assert main(["render", "--dry-run"]) == 0
    assert "overview" not in capsys.readouterr().out
    assert main(["render", "--dry-run", "--force-overview"]) == 0
    assert f"{RID} @ model_100.pt: overview all_modes.mp4, forced, task Walk-Modes\n" in capsys.readouterr().out
    assert main(["render", "--force-overview"]) == 0
    out = capsys.readouterr().out
    assert "render: 0 visualizations rendered, 0 diverged, 1 up to date" in out and "overview: 1 visualizations" in out


def test_failed_overview_gives_exit_code_1_and_keeps_the_videos(cli, capsys):
    cli.settings = replace(cli.settings, render=replace(
        cli.settings.render, env={**cli.settings.render.env, "FAKE_OVERVIEW_MODE": "fail"}))
    for _ in range(2):
        assert main(["render"]) == 1
        out = capsys.readouterr().out
        assert f"{RID} @ model_100.pt: overview error: all_modes.mp4: " in out and "boom: the rollout crashed" in out
        assert "overview: 0 visualizations rendered, 0 up to date, 1 failed, 0 skipped" in out
    assert (iteration_dir(cli.settings, RID, 100) / "mode_01.mp4").is_file()
    assert main(["render"]) == 0  # failed before: left alone, and not a failure of this render
    out = capsys.readouterr().out
    assert "render: 0 visualizations rendered, 0 diverged, 1 up to date, 0 failed, 0 skipped" in out
    assert f"{RID} @ model_100.pt: overview skipped, failed before: all_modes.mp4: " in out


def test_a_lab_without_the_overview_script_renders_and_says_so(cli, capsys):
    (cli.settings.render.lab_dir / "scripts/render_all_modes.py").unlink()
    assert main(["render", "--dry-run"]) == 0
    assert f"{RID}: overview skipped, no overview script scripts/render_all_modes.py\n" in capsys.readouterr().out
    assert main(["render"]) == 0
    out = capsys.readouterr().out
    assert "overview: 0 visualizations rendered, 0 up to date, 0 failed, 1 skipped" in out
    assert f"{RID}: overview skipped, no overview script scripts/render_all_modes.py\n" in out


def test_a_task_without_evaluation_prints_no_eval_line(cli, capsys):
    exp = tracker.config.RenderExperimentCfg(task="Walk")
    cli.settings = replace(cli.settings, render=replace(cli.settings.render, experiments={"exp": exp}))
    assert main(["render"]) == 0
    assert "eval:" not in capsys.readouterr().out


def test_sync_indexes_the_evaluations(cli, capsys):
    assert main(["sync"]) == 0
    assert "eval: 1 checkpoints evaluated" in capsys.readouterr().out
    store = tracker.cli.IndexStore(cli.settings.index_dir)
    try:
        assert "Eval/distinct_gaits" in store.get_run(RID).scalar_tags
    finally:
        store.close()
