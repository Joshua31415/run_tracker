"""Shared builders for the render tests: run folders, settings with a `[render]` section, an index."""

import shutil
from pathlib import Path

from testlab import PROFILE, jobs

from tracker.config import RenderCfg, RenderExperimentCfg, Settings, SourceCfg
from tracker.index import IndexStore
from tracker.indexer import build_index

FIXTURES = Path(__file__).parent / "fixtures"
FIXTURE_EVENTS = next((FIXTURES / "runs/g1_push/2026-10-09_13-32-35").glob("events.out.tfevents.*"))
TASK = "Walk-Modes"  # the task of the test lab's `modes` hook
JOB_LOG = FIXTURES / "jobs/Walk-Modes_base-k1_21283453.log"
JOB_RUN = "2026-11-17_18-26-35_base-k1"  # starts within the match window of JOB_LOG
COUNT_KEY = "env.commands.mode.num_modes"
LONG_AGO = 2e9  # an index time far after every file's mtime, so no run looks `running`
FAKE_EVALUATE = Path(__file__).with_name("fake_evaluate.py")
EVALUATION_SCRIPT = "scripts/evaluate_modes.py"  # what the test lab's `modes` hook names
FAKE_OVERVIEW = Path(__file__).with_name("fake_overview.py")
OVERVIEW_SCRIPT = "scripts/render_all_modes.py"  # the script of the `modes` hook's overview
OVERVIEW_FILE = "all_modes.mp4"  # what that script makes


def make_run(root: Path, experiment: str, name: str, *, modes=None, checkpoints=("model_100.pt",),
             params: bool = True, events: bool = False) -> Path:
    run_dir = root / experiment / name
    run_dir.mkdir(parents=True)
    if params:
        (run_dir / "params").mkdir()
        (run_dir / "params/agent.yaml").write_text("seed: 42\nmax_iterations: 10000\n")
        env = "decimation: 4\n"
        if modes is not None:
            env += f"commands:\n  mode:\n    num_modes: {modes}\n"
        (run_dir / "params/env.yaml").write_text(env)
    if events or not params:
        shutil.copy(FIXTURE_EVENTS, run_dir / FIXTURE_EVENTS.name)
    for checkpoint in checkpoints:
        (run_dir / checkpoint).write_bytes(b"checkpoint")
    return run_dir


def make_lab(settings: Settings) -> None:
    """The fake lab checkout of `settings`, with `fake_evaluate.py` as the `modes` hook's evaluation script
    and `fake_overview.py` as its overview script."""
    script = settings.render.lab_dir / EVALUATION_SCRIPT
    script.parent.mkdir(parents=True)
    shutil.copy(FAKE_EVALUATE, script)
    shutil.copy(FAKE_OVERVIEW, settings.render.lab_dir / OVERVIEW_SCRIPT)


def make_render(tmp_path: Path, **overrides) -> RenderCfg:
    values = dict(lab_dir=tmp_path / "lab", python=tmp_path / "lab/python", drop_overrides=("env.curriculum.",),
                  experiments={"exp": RenderExperimentCfg(task=TASK)})
    values.update(overrides)
    return RenderCfg(**values)


def make_settings(tmp_path: Path, *sources: SourceCfg, render: RenderCfg | None = None) -> Settings:
    return Settings(
        data_root=tmp_path / "data", state_dir=tmp_path / "state", require_mount=None,
        host="127.0.0.1", port=8000,
        sync_cron="0 7 * * *", running_window_min=15, job_match_window_min=30,
        default_diff_ignore_keys=(), default_table_columns=(), default_pinned_curves=(),
        sources=sources, render=render, profile=PROFILE,
    )


def local_source(path: Path, name: str = "loc") -> SourceCfg:
    return SourceCfg(name=name, kind="local", adapter="rslrl", host=None, runs_path=str(path),
                     skip=())


def local_scene(tmp_path: Path, **render_overrides) -> tuple[Settings, Path]:
    """Settings with one local source `loc` whose (still empty) runs folder is returned."""
    root = tmp_path / "runs"
    root.mkdir()
    return make_settings(tmp_path, local_source(root), render=make_render(tmp_path, **render_overrides)), root


def mirrored_scene(tmp_path: Path, **render_overrides) -> tuple[Settings, Path]:
    """Settings with one ssh-kind source `eu` of the test lab's `jobs` launcher, its mirror holding the
    fixture job log. Returns the mirror's runs folder."""
    src = SourceCfg(name="eu", kind="ssh", adapter="rslrl", host=None, runs_path="/remote/runs",
                    skip=("jobs",), scheduler="jobs", launcher=PROFILE.launchers()["jobs"],
                    launcher_options={"logs_path": "/remote/runs/jobs"})
    settings = make_settings(tmp_path, src, render=make_render(tmp_path, **render_overrides))
    root = settings.runs_root(src)
    root.mkdir(parents=True)
    jobs.logs_root(settings, src).mkdir(parents=True)
    shutil.copy(JOB_LOG, jobs.logs_root(settings, src) / JOB_LOG.name)
    return settings, root


def indexed(settings: Settings, *, now: float = LONG_AGO) -> IndexStore:
    store = IndexStore(settings.index_dir)
    build_index(settings, store, now=now)
    return store
