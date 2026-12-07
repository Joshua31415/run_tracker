"""The job launcher registry, and how a source picks its launcher by its `scheduler` key. The sources
use the test lab's launcher `jobs`."""

from dataclasses import replace

import pytest
from test_config import source_block, write_config
from testlab import LAB, PROFILE

from tracker.config import SourceCfg, load_settings
from tracker.launchers import get_launcher, known_launchers, source_launcher
from tracker.profiles import get_profile

JOBS = PROFILE.launchers()["jobs"]
LAB_SECTION = f'\n[lab]\npath = "{LAB}"\n'


def ssh_source(scheduler: str | None, **options: str) -> SourceCfg:
    return SourceCfg(name="cl", kind="ssh", adapter="rslrl", host="h", runs_path="/runs", skip=(),
                     scheduler=scheduler, launcher_options=options, launcher=JOBS if scheduler == "jobs" else None)


def jobs_config(tmp_path, lines: str = ""):
    """A config of one ssh source with `scheduler = "jobs"` and `lines`, with the test lab."""
    return write_config(tmp_path, sources=source_block(kind="ssh", host="h") + 'scheduler = "jobs"\n' + lines
                        + LAB_SECTION)


def test_a_lab_folder_adds_its_launchers_to_the_built_in_ones():
    built_in = set(known_launchers(get_profile("isaaclab")))
    assert "jobs" not in built_in
    assert set(known_launchers(PROFILE)) == built_in | {"jobs"}


def test_get_launcher_unknown_name():
    with pytest.raises(KeyError):
        get_launcher("pbs")
    with pytest.raises(KeyError):  # a lab folder's launcher is not a built-in one
        get_launcher("jobs")


def test_unknown_scheduler_makes_the_config_fail_to_load(tmp_path):
    with pytest.raises(ValueError, match=r"'s'.*'pbs'.*\bjobs\b"):
        load_settings(write_config(tmp_path, sources=source_block(kind="ssh", host="h") + 'scheduler = "pbs"\n'
                                   + LAB_SECTION))


def test_a_source_picks_its_launcher_by_scheduler(tmp_path):
    [src] = load_settings(jobs_config(tmp_path)).sources
    launcher = source_launcher(src)
    assert type(launcher).__name__ == "JobsLauncher" and launcher.name == "jobs"
    assert source_launcher(ssh_source(None)) is None


def test_a_source_built_by_hand_keeps_its_launcher_and_gets_the_built_in_adapter():
    src = ssh_source("jobs")
    assert src.launcher is JOBS and src.run_format.name == "rslrl"
    assert ssh_source(None).launcher is None
    with pytest.raises(KeyError):  # without the launcher, only a built-in one is found by its name
        SourceCfg(name="cl", kind="ssh", adapter="rslrl", host="h", runs_path="/runs", skip=(), scheduler="jobs")


def test_a_source_whose_launcher_is_not_its_scheduler_is_refused():
    with pytest.raises(ValueError, match="launcher 'jobs' is not the scheduler None"):
        replace(ssh_source("jobs"), scheduler=None)


def test_the_config_has_the_launcher_check_its_options(tmp_path):
    [src] = load_settings(jobs_config(tmp_path, 'logs_path = "/l"\nscripts_path = "/j"\n')).sources
    assert src.launcher_options == {"logs_path": "/l", "scripts_path": "/j"}
    [src] = load_settings(jobs_config(tmp_path)).sources
    assert src.launcher_options == {}
    with pytest.raises(ValueError, match=r"source 's': logs_path: expected an absolute path, got 'l'"):
        load_settings(jobs_config(tmp_path, 'logs_path = "l"\n'))


def test_a_source_built_by_hand_has_read_only_launcher_options():
    src = ssh_source("jobs", logs_path="/l")
    assert src.launcher_options == {"logs_path": "/l"} and ssh_source(None).launcher_options == {}
    with pytest.raises(TypeError):
        src.launcher_options["logs_path"] = "/x"  # type: ignore[index]
    assert hash(src) == hash(ssh_source("jobs", logs_path="/l"))
