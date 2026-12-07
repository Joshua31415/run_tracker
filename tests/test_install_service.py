"""`deploy/install-service.sh` warns about a missing config only when `tracker serve`, run by the service in the
repo folder, would find none: not `$TRACKER_CONFIG`, not the repo's `config.toml`, not the XDG config. The service
has the environment of the user's systemd manager, not the shell's: the script asks the manager for it, and uses
the shell's values when it gets none. The script runs on a copy of `deploy/` with a fake `systemctl` (which prints
`$FAKE_MANAGER_ENV` for `show-environment`) and `uv`, so nothing is installed."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

DEPLOY = Path(__file__).parent.parent / "deploy"
WARNING = "warning:"


@pytest.fixture
def run_script(tmp_path):
    """Runs the script of a copied repo folder; returns (stderr, the folder, the env) via a callable."""
    repo = tmp_path / "repo"
    shutil.copytree(DEPLOY, repo / "deploy")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, script in (("systemctl", '[ "$2" = show-environment ] && printf "%s" "$FAKE_MANAGER_ENV"\n'),
                         ("uv", "")):
        fake = bin_dir / name
        fake.write_text(f"#!/bin/sh\n{script}exit 0\n")
        fake.chmod(0o755)
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path / "home"), "UV": str(bin_dir / "uv"),
           "XDG_CONFIG_HOME": str(tmp_path / "xdg")}

    def run(**extra: str) -> str:
        result = subprocess.run([str(repo / "deploy/install-service.sh")], env={**env, **extra},
                                capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, result.stderr
        assert (tmp_path / "xdg/systemd/user/experiment-tracker.service").is_file()
        return result.stderr

    run.repo = repo
    return run


def test_warns_when_no_config_is_found(run_script, tmp_path):
    stderr = run_script()
    assert WARNING in stderr
    assert str(run_script.repo / "config.toml") in stderr
    assert str(tmp_path / "xdg/experiment-tracker/config.toml") in stderr and "tracker init" in stderr


def test_no_warning_with_config_toml_in_the_repo_folder(run_script):
    (run_script.repo / "config.toml").write_text("")
    assert WARNING not in run_script()


def test_no_warning_with_the_config_tracker_init_writes(run_script, tmp_path):
    xdg_config = tmp_path / "xdg/experiment-tracker/config.toml"
    xdg_config.parent.mkdir(parents=True)
    xdg_config.write_text("")
    assert WARNING not in run_script()


def test_the_xdg_config_defaults_to_home_config(run_script, tmp_path):
    home_config = tmp_path / "home/.config/experiment-tracker/config.toml"
    home_config.parent.mkdir(parents=True)
    home_config.write_text("")
    assert WARNING in run_script()  # XDG_CONFIG_HOME is set, so ~/.config is not where tracker looks
    stderr = run_script(XDG_CONFIG_HOME="")
    assert WARNING not in stderr


def test_no_warning_with_tracker_config_set_to_a_file(run_script, tmp_path):
    given = tmp_path / "given.toml"
    given.write_text("")
    assert WARNING not in run_script(TRACKER_CONFIG=str(given))
    assert WARNING in run_script(TRACKER_CONFIG=str(tmp_path / "missing.toml"))


def test_the_script_is_executable():
    assert os.access(DEPLOY / "install-service.sh", os.X_OK)


def manager_env(tmp_path, **variables: str) -> str:
    """What `systemctl --user show-environment` prints for a manager with `variables` set."""
    return "".join(f"{name}={value}\n" for name, value in {"HOME": str(tmp_path / "home"), **variables}.items())


def test_the_service_does_not_see_the_shell_tracker_config(run_script, tmp_path):
    given = tmp_path / "given.toml"
    given.write_text("")
    stderr = run_script(TRACKER_CONFIG=str(given), FAKE_MANAGER_ENV=manager_env(tmp_path))
    assert f"the service does not see this shell's $TRACKER_CONFIG ({given})" in stderr
    assert "neither" in stderr  # and it finds no config of its own
    stderr = run_script(TRACKER_CONFIG=str(given), FAKE_MANAGER_ENV=manager_env(tmp_path, TRACKER_CONFIG=str(given)))
    assert WARNING not in stderr


def test_the_service_reads_the_xdg_config_of_the_manager_environment(run_script, tmp_path):
    home_config = tmp_path / "home/.config/experiment-tracker/config.toml"
    home_config.parent.mkdir(parents=True)
    home_config.write_text("")
    # The shell's XDG_CONFIG_HOME (tmp_path / "xdg") is not the service's: it has none, so ~/.config.
    assert WARNING not in run_script(FAKE_MANAGER_ENV=manager_env(tmp_path))
    stderr = run_script(FAKE_MANAGER_ENV=manager_env(tmp_path, XDG_CONFIG_HOME=str(tmp_path / "other")))
    assert WARNING in stderr and str(tmp_path / "other/experiment-tracker/config.toml") in stderr
