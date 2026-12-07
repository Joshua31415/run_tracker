"""What the server needs to know about systemd: whether it runs as the `experiment-tracker` user
service, and whether it can start a process in its own transient scope (outside the service's
cgroup, so that a stop of the service does not end it).
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

SERVICE_UNIT = "experiment-tracker.service"  # deploy/experiment-tracker.service
CGROUP_FILE = Path("/proc/self/cgroup")
# Runs a command in its own transient scope of the user's systemd (see `scope_command`);
# `--collect` unloads the scope when it ends, also after a failure.
SCOPE_RUN = ["systemd-run", "--user", "--scope", "--quiet", "--collect"]
# The scope of the render the server starts after a sync: `systemctl --user stop
# experiment-tracker-render.scope` stops it. While it runs, `systemd-run` with this name fails;
# a second render cannot start then anyway (it holds the render lock).
RENDER_SCOPE = "experiment-tracker-render"
# The scope of a playback started with "Run policy" (see `tracker.play`): `systemctl --user stop
# experiment-tracker-play.scope` stops it.
PLAY_SCOPE = "experiment-tracker-play"
SCOPE_CHECK_TIMEOUT_S = 5.0


def service_unit() -> str | None:
    """`SERVICE_UNIT` when systemd runs this process as that unit; None otherwise (started by
    hand, also inside another unit such as a tmux service)."""
    if "INVOCATION_ID" not in os.environ:
        return None
    try:
        cgroup = CGROUP_FILE.read_text(encoding="utf-8")
    except OSError:
        return None
    if any(line.rsplit("/", 1)[-1] == SERVICE_UNIT for line in cgroup.splitlines()):
        return SERVICE_UNIT
    return None


def scope_command(command: list[str], *, unit: str | None = None) -> list[str]:
    """`command` run in its own transient scope, named `<unit>.scope` when `unit` is given."""
    name = [f"--unit={unit}"] if unit is not None else []
    return [*SCOPE_RUN, *name, "--", *command]


def scopes_work() -> bool:
    """Whether scopes work here: runs `true` in an unnamed scope. False when `systemd-run` is
    missing, fails or takes longer than `SCOPE_CHECK_TIMEOUT_S`."""
    try:
        result = subprocess.run(scope_command(["true"]), capture_output=True, timeout=SCOPE_CHECK_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0
