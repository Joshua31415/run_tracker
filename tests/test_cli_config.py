"""The command line's config handling: `--config`, `tracker init`, one-line config errors, `--version`."""

import importlib.metadata
from pathlib import Path

import pytest

from tracker.cli import example_config_path, main
from tracker.config import load_settings

EXAMPLE_CONFIG = Path(__file__).parent.parent / "config.example.toml"


@pytest.fixture
def no_config(tmp_path, monkeypatch) -> Path:
    """No config anywhere: an empty current folder, no `$TRACKER_CONFIG`, `$XDG_CONFIG_HOME` in tmp_path.
    Returns the default config path."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TRACKER_CONFIG", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    return tmp_path / "xdg/experiment-tracker/config.toml"


def test_init_writes_the_example_to_the_default_path_without_a_config(no_config, capsys):
    assert main(["init"]) == 0
    assert no_config.read_text() == EXAMPLE_CONFIG.read_text()
    out = capsys.readouterr().out
    assert str(no_config) in out and "CHANGE" in out and "tracker serve" in out
    assert load_settings(no_config).sources  # the example loads as written


def test_init_writes_to_the_given_path_and_names_it_for_serve(no_config, tmp_path, capsys):
    path = tmp_path / "new/folder/my.toml"
    assert main(["init", str(path)]) == 0
    assert path.read_text() == EXAMPLE_CONFIG.read_text()
    assert f"tracker --config {path} serve" in capsys.readouterr().out


def test_init_refuses_to_overwrite(no_config, capsys):
    no_config.parent.mkdir(parents=True)
    no_config.write_text("mine")
    assert main(["init"]) == 1
    assert no_config.read_text() == "mine"
    assert str(no_config) in capsys.readouterr().err


def test_example_comes_from_the_package_when_bundled(tmp_path):
    package = tmp_path / "site-packages/tracker"
    package.mkdir(parents=True)
    assert example_config_path(package) == tmp_path / "config.example.toml"  # a checkout: <repo>/src/tracker
    (package / "config.example.toml").write_text("")
    assert example_config_path(package) == package / "config.example.toml"


def test_a_config_error_is_one_line_on_stderr_and_exit_code_2(tmp_path, capsys):
    path = tmp_path / "config.toml"
    path.write_text(f'[paths]\ndata_root = "{tmp_path}"\n[sync]\ncron = "soon"\n')
    assert main(["--config", str(path), "index"]) == 2
    captured = capsys.readouterr()
    assert captured.err == f"tracker: {path}: sync.cron: invalid cron expression 'soon'\n"
    assert captured.out == ""


def test_a_missing_config_names_tracker_init(no_config, capsys):
    assert main(["index"]) == 2
    err = capsys.readouterr().err
    assert err.startswith(f"tracker: {no_config}: ") and "tracker init" in err and err.count("\n") == 1


def test_config_option_chooses_the_file(no_config, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("TRACKER_CONFIG", str(tmp_path / "missing.toml"))  # --config wins over it
    path = tmp_path / "given.toml"
    path.write_text(f'[paths]\ndata_root = "{tmp_path / "data"}"\nstate_dir = "{tmp_path / "state"}"\n')
    assert main(["--config", str(path), "backup"]) == 0
    assert (tmp_path / "state/annotations.db").is_file()


def test_version(capsys):
    with pytest.raises(SystemExit) as e:
        main(["--version"])
    assert e.value.code == 0
    assert importlib.metadata.version("tracker") in capsys.readouterr().out


def test_child_processes_read_the_config_given_with_the_config_option(no_config, tmp_path, monkeypatch):
    # The server's render child runs `tracker render` without `--config`: it must find the same file,
    # also from another folder.
    import os
    import subprocess
    import sys

    from tracker import cli

    path = tmp_path / "given.toml"
    path.write_text(f'[paths]\ndata_root = "{tmp_path / "data"}"\nstate_dir = "{tmp_path / "state"}"\n')
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "config.toml").write_text("")  # what the child would find by itself
    read = []

    def backup_starting_a_child(settings, args):
        child = subprocess.run([sys.executable, "-c", "from tracker.config import config_path; print(config_path())"],
                               cwd=elsewhere, capture_output=True, text=True, check=True)
        read.append(child.stdout.strip())
        return 0

    monkeypatch.setattr(cli, "_cmd_backup", backup_starting_a_child)
    assert main(["--config", "given.toml", "backup"]) == 0  # relative to the current folder, tmp_path
    assert os.environ["TRACKER_CONFIG"] == str(path)
    assert read == [str(path)]


def test_a_config_path_with_a_tilde_of_an_unknown_user_is_one_line(capsys):
    assert main(["--config", "~nosuchuser/config.toml", "index"]) == 2
    assert capsys.readouterr().err == ("tracker: the config path: '~nosuchuser/config.toml': no home folder for its ~;"
                                       " check the user name, or give the path without ~\n")
