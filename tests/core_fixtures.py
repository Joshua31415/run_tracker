"""The fixtures of the core tests, also used by a lab folder's tests: each `conftest.py` imports them
(`from core_fixtures import *`).
"""

import os
import select
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from testlab import PROFILE as TEST_LAB

from tracker.config import Settings, load_settings

FIXTURE_RUNS = Path(__file__).parent / "fixtures" / "runs"


@pytest.fixture(autouse=True)
def no_desktop(monkeypatch):
    """`GET /api/server/info` says the server has no desktop, without asking the user's systemd
    for the display (`tracker.desktop.available_recently`); a test that needs one patches it back."""
    from tracker.api import serverapi
    monkeypatch.setattr(serverapi, "desktop_available", lambda: False)


@pytest.fixture(autouse=True)
def keep_tracker_config():
    """`tracker.cli.main` sets `$TRACKER_CONFIG` for its child processes; put back what it was, so
    that it does not reach the next test."""
    before = os.environ.get("TRACKER_CONFIG")
    yield
    if before is None:
        os.environ.pop("TRACKER_CONFIG", None)
    else:
        os.environ["TRACKER_CONFIG"] = before


@pytest.fixture
def settings_text(tmp_path) -> str:
    """The config.toml text of the `settings` fixture; tests append sections to it."""
    return f"""
[paths]
data_root = "{tmp_path / 'data'}"
state_dir = "{tmp_path / 'state'}"

[server]
host = "127.0.0.1"
port = 8000

[sync]
cron = "0 7 * * *"

[status]
running_window_minutes = 15
slurm_match_window_minutes = 30

[defaults]
diff_ignore_keys = ["env.log_dir", "agent.run_name"]
table_columns = ["scalar:Train/mean_reward"]
pinned_curves = ["Train/mean_reward", "Train/mean_episode_length"]

[[sources]]
name = "fx"
kind = "local"
adapter = "rslrl"
runs_path = "{FIXTURE_RUNS}"
"""


@pytest.fixture
def settings(tmp_path, settings_text) -> Settings:
    """Settings with data and state under tmp_path and one local source `fx` (tests/fixtures/runs)."""
    path = tmp_path / "config.toml"
    path.write_text(settings_text)
    return load_settings(path)


# Tries an exclusive flock on argv[1] without waiting, says whether it got it ("held" or "busy"),
# and holds it until stdin closes.
_HOLD_LOCK = """
import fcntl, sys
f = open(sys.argv[1], "a")
try:
    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    print("busy", flush=True)
    sys.exit(1)
print("held", flush=True)
sys.stdin.read()
"""
HOLD_LOCK_TIMEOUT_S = 10.0


@pytest.fixture
def hold_lock():
    """`hold_lock(path)` makes another process take an flock on `path` and hold it until the test
    ends, or until `release()` on what it returns is called. Fails (does not hang) when the process
    cannot take the lock or does not answer within `HOLD_LOCK_TIMEOUT_S`."""
    holders = []

    class Holder:
        def __init__(self, path: Path):
            path.parent.mkdir(parents=True, exist_ok=True)
            self.proc = subprocess.Popen([sys.executable, "-c", _HOLD_LOCK, str(path)], stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, text=True)
            holders.append(self)
            ready, _, _ = select.select([self.proc.stdout], [], [], HOLD_LOCK_TIMEOUT_S)
            answer = self.proc.stdout.readline() if ready else "(no answer)"
            if answer != "held\n":
                pytest.fail(f"the lock holder could not take the lock on {path}: {answer.strip()}")

        def release(self) -> None:
            if self.proc.returncode is None:
                self.proc.stdin.close()
                try:
                    self.proc.wait(HOLD_LOCK_TIMEOUT_S)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait()
                self.proc.stdout.close()

    yield Holder
    for holder in holders:
        holder.release()


@pytest.fixture
def chat_settings(tmp_path, settings_text) -> Settings:
    """Settings of `settings` plus a `[chat]` section (the fake Claude CLI is `tests/fake_claude.py`)."""
    (tmp_path / "bin").mkdir(exist_ok=True)
    fake = Path(__file__).parent / "fake_claude.py"
    path = tmp_path / "config.toml"
    path.write_text(settings_text + f"""
[chat]
cwd = "{tmp_path}"
claude = "{fake}"
add_dirs = ["lab"]
path = ["{tmp_path / 'bin'}"]
""")
    return replace(load_settings(path), profile=TEST_LAB)

