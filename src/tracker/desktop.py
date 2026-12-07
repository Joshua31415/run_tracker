"""The desktop the server runs on: whether it can open a window there, and opening a folder (or a
file selected in its folder) in its file manager ("Open folder", "Show in folder").

Linux: there is a desktop while a display is known (`display_environment`). A folder opens with
`gio open`, else `xdg-open`; a file is shown selected through the freedesktop file manager
interface, else its folder is opened as above. macOS: `open` (`open -R` selects a file). Any other
system has no desktop: opening raises NoDisplay, as Linux does without a display.

The display is read from the user's systemd manager at every call, not from the server's own
environment (the fallback): after a reboot the service starts before the desktop login. "Run
policy" (`tracker.play`) reads it from here too.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

NO_DISPLAY = "The server has no display. Log in at the desktop."
DISPLAY_VARIABLES = ("DISPLAY", "XAUTHORITY")
SYSTEMCTL_TIMEOUT_S = 10.0
OPEN_TIMEOUT_S = 10.0
AVAILABLE_MAX_AGE_S = 5.0  # how long `available_recently` reuses an answer
OPEN_COMMAND = ("gio", "open")  # the desktop's default handler for folders (Files on GNOME)
FALLBACK_OPEN_COMMAND = ("xdg-open",)  # where `gio` is missing or fails
MACOS_OPEN_COMMAND = ("open",)
MACOS_SHOW_COMMAND = ("open", "-R")  # opens the file's folder in the Finder with the file selected
# The freedesktop file manager interface (Files on GNOME, Dolphin, Nemo, …): opens the folder of
# each URI with that file selected. The URI is added as a GVariant `as`, then the startup ID "".
SHOW_COMMAND = ("gdbus", "call", "--session", "--dest", "org.freedesktop.FileManager1",
                "--object-path", "/org/freedesktop/FileManager1", "--method", "org.freedesktop.FileManager1.ShowItems")


class NoDisplay(Exception):
    """The server has no display to open a window on."""


class OpenFailed(Exception):
    """The file manager could not be started; the message says why."""


def _platform() -> str:
    return sys.platform


def display_environment() -> dict[str, str]:
    """`DISPLAY` and `XAUTHORITY` as the user's systemd manager has them (the desktop login sets
    them there), each else from the server's own environment. Without `DISPLAY` there is no display."""
    found: dict[str, str] = {}
    try:
        result = subprocess.run(["systemctl", "--user", "show-environment"], capture_output=True, text=True,
                                timeout=SYSTEMCTL_TIMEOUT_S)
        if result.returncode == 0:
            for line in result.stdout.splitlines():
                name, sep, value = line.partition("=")
                if sep and value and name in DISPLAY_VARIABLES:
                    found[name] = value
    except (OSError, subprocess.SubprocessError):
        pass
    for name in DISPLAY_VARIABLES:
        if name not in found and os.environ.get(name):
            found[name] = os.environ[name]
    return found


def available() -> bool:
    """Whether a folder can be opened on the server's desktop now."""
    system = _platform()
    if system == "darwin":
        return True
    return system.startswith("linux") and "DISPLAY" in display_environment()


_last_check: tuple[float, bool] | None = None  # (monotonic time, answer) of the last `available` asked
_check_lock = threading.Lock()


def available_recently(now: float | None = None) -> bool:
    """`available`, asked at most once per `AVAILABLE_MAX_AGE_S` (on Linux it runs `systemctl`):
    for `GET /api/server/info`, which the dashboard may ask once a second. `now`: monotonic seconds."""
    global _last_check
    now = time.monotonic() if now is None else now
    with _check_lock:
        if _last_check is not None and now - _last_check[0] < AVAILABLE_MAX_AGE_S:
            return _last_check[1]
        answer = available()
        _last_check = (now, answer)
        return answer


def _environment() -> dict[str, str]:
    """The variables an opener needs on this system; NoDisplay when it has no desktop."""
    system = _platform()
    if system == "darwin":
        return {}
    if system.startswith("linux"):
        display = display_environment()
        if "DISPLAY" in display:
            return display
    raise NoDisplay(NO_DISPLAY)


Command = tuple[tuple[str, ...], list[str]]  # (the program and its fixed words, the arguments)


def _run(command: Command, env: dict[str, str]) -> str | None:
    """Run `command` with `env` added; None when it succeeded, else why not."""
    program, args = command
    name = " ".join(program[:2])
    try:
        result = subprocess.run([*program, *args], env={**os.environ, **env}, capture_output=True, text=True,
                                timeout=OPEN_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as e:
        return f"{name} did not run: {e}"
    if result.returncode != 0:
        return f"{name} failed: {result.stderr.strip() or f'exit code {result.returncode}'}"
    return None


def _first_that_works(commands: list[Command], env: dict[str, str]) -> None:
    """Run `commands` in order until one succeeds; OpenFailed with why each failed when none does."""
    errors = []
    for command in commands:
        error = _run(command, env)
        if error is None:
            return
        errors.append(error)
    raise OpenFailed("; ".join(errors))


def _open_commands(folder: Path) -> list[Command]:
    if _platform() == "darwin":
        return [(MACOS_OPEN_COMMAND, [str(folder)])]
    return [(OPEN_COMMAND, [str(folder)]), (FALLBACK_OPEN_COMMAND, [str(folder)])]


def open_folder(folder: Path) -> None:
    """Open `folder` in the desktop's file manager. NoDisplay without a desktop, OpenFailed when no
    opener works."""
    env = _environment()
    _first_that_works(_open_commands(folder), env)


def show_file(path: Path) -> None:
    """Open the folder of the file `path` in the desktop's file manager with the file selected.
    Without a file manager that offers this (Linux), the folder is opened as by `open_folder`.
    NoDisplay without a desktop, OpenFailed when nothing works."""
    env = _environment()
    if _platform() == "darwin":
        _first_that_works([(MACOS_SHOW_COMMAND, [str(path)])], env)
        return
    # `as_uri` percent-encodes quotes, so the URI can go between single quotes.
    _first_that_works([(SHOW_COMMAND, [f"['{path.as_uri()}']", ""]), *_open_commands(path.parent)], env)
