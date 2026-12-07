"""Running ssh and rsync commands for the sync (`tracker.sync`) and the Cluster page (`tracker.cluster`).

All ssh calls to a host share one connection (`ControlMaster`, kept `CONTROL_PERSIST_S` after the
last call; see `ssh_base`), so a sync logs in once instead of once per step, and polling the queue
does not pay for a login each time; with `[sync] own_ssh_connection = false`, ~/.ssh/config decides.
A login the host refuses before it starts ("kex_exchange_identification: Connection reset by peer")
is tried again after each of `LOGIN_RETRY_DELAYS_S`; nothing ran on the host yet, so trying again
is safe.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import time

from tracker.config import Settings

# Keepalives end a connection that stops answering (e.g. the VPN dropped) after about a minute.
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=20",
       "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=4"]
# The shared connection stays this many seconds after its last call.
CONTROL_PERSIST_S = 120
# Seconds to wait before each new try of a login the host refused (see the module docstring).
LOGIN_RETRY_DELAYS_S = (5, 20)
# What ssh prints when the host drops the connection before the login starts.
_LOGIN_REFUSED = re.compile(r"(kex|ssh)_exchange_identification")
COMMAND_TIMEOUT_S = 30 * 60
ERROR_CHARS = 500

log = logging.getLogger(__name__)


class CommandFailed(Exception):
    """A command exited non-zero or timed out; the message is what goes into a sync's `last_error`."""


def ssh_base(settings: Settings) -> list[str]:
    """The ssh command (before the host): `[sync] ssh_options` first, so they win (ssh takes the first
    value of an option), then the tracker's own, then connection sharing unless `[sync]
    own_ssh_connection = false` leaves that to ~/.ssh/config. The socket goes in `$XDG_RUNTIME_DIR`
    (short, private), else in the state folder: a Unix socket path must stay under 108 bytes."""
    cmd = SSH[:1] + list(settings.sync_ssh_options) + SSH[1:]
    if not settings.sync_own_ssh_connection:
        return cmd
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    socket = f"{runtime_dir}/tracker-ssh-%C" if runtime_dir else f"{settings.state_dir}/ssh-%C"
    return cmd + ["-o", "ControlMaster=auto", "-o", f"ControlPath={socket}",
                  "-o", f"ControlPersist={CONTROL_PERSIST_S}"]


def failure_message(proc: subprocess.CompletedProcess[str], name: str) -> str:
    """Why the command `name` failed: its error output, else its exit code."""
    return proc.stderr.strip() or f"{name} exited with code {proc.returncode}"


def run_command(cmd: list[str], stdin: str | None = None, ok_codes: tuple[int, ...] = (0,),
                timeout_s: float | None = None) -> subprocess.CompletedProcess[str]:
    """Run `cmd`, again after each of `LOGIN_RETRY_DELAYS_S` while the host refuses the login.
    Raises `CommandFailed` on an exit code not in `ok_codes` or a timeout (`timeout_s`, by default
    `COMMAND_TIMEOUT_S`, per try)."""
    for delay_s in LOGIN_RETRY_DELAYS_S:
        try:
            return _run_once(cmd, stdin, ok_codes, timeout_s)
        except CommandFailed as e:
            if not _LOGIN_REFUSED.search(str(e)):
                raise
            log.info("%s: the host refused the login, trying again in %s s: %s", cmd[0], delay_s, e)
            _sleep(delay_s)
    return _run_once(cmd, stdin, ok_codes, timeout_s)


_sleep = time.sleep  # replaced in tests


def _run_once(cmd: list[str], stdin: str | None, ok_codes: tuple[int, ...],
              timeout_s: float | None) -> subprocess.CompletedProcess[str]:
    timeout_s = COMMAND_TIMEOUT_S if timeout_s is None else timeout_s
    try:
        proc = subprocess.run(cmd, input=stdin, capture_output=True, encoding="utf-8",
                              errors="surrogateescape", timeout=timeout_s)
    except subprocess.TimeoutExpired as e:
        stderr = e.stderr.decode(errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
        # The note goes last so that it survives cutting the message to its last characters.
        note = f"{cmd[0]} timed out after {timeout_s} s"
        raise CommandFailed(f"{stderr.strip()}\n{note}".strip()) from e
    except OSError as e:  # e.g. rsync or ssh not installed
        raise CommandFailed(f"{cmd[0]}: {e}") from e
    if proc.returncode not in ok_codes:
        raise CommandFailed(failure_message(proc, cmd[0]))
    return proc


def error_text(e: Exception) -> str:
    """`e` as it goes into `last_error` or `last_warning`: valid UTF-8, its last `ERROR_CHARS` characters."""
    message = str(e) if isinstance(e, CommandFailed) else f"{type(e).__name__}: {e}"
    return message.encode("utf-8", errors="replace").decode()[-ERROR_CHARS:]
