"""Server routes: facts about the running server, its systemd status, and restarting it.

The restart only works when systemd runs the server as the `experiment-tracker` user service: it
asks systemd to restart that unit. A server started by hand (also inside another unit, such as a
tmux service) cannot restart itself.
"""

from __future__ import annotations

import os
import re
import subprocess
import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from tracker.api.renderapi import render_status
from tracker.api import deps
from tracker.cluster import cluster_sources
from tracker.config import Settings
from tracker.desktop import available_recently as desktop_available
from tracker.launchers import launcher_label, reads_sweeps, shows_job_logs, source_launcher
from tracker.play import disabled_reason as play_disabled_reason
from tracker.render_progress import is_render_running
from tracker.systemd import service_unit

router = APIRouter(prefix="/api/server")

STARTED_AT = time.time()  # when this server process loaded; changes with every restart
STATUS_JOURNAL_LINES = 5000  # journal lines asked of `systemctl status`, before the filter below
STATUS_LOG_LINES = 50  # journal lines shown below the unit's state, after it
# A uvicorn access log line of a GET that worked: `... "GET /api/runs HTTP/1.1" 200 OK`.
SUCCESSFUL_GET = re.compile(r'"GET [^"]*" [23]\d\d')
LOG_NOTE = "(successful GET requests are left out)\n"  # above the log part


def _without_successful_gets(text: str) -> str:
    """`systemctl status` output with the access log lines of GETs that worked left out of its
    log part, only the last `STATUS_LOG_LINES` lines of the rest kept, and `LOG_NOTE` above them.
    The part above the log (the unit's state and processes, up to the first empty line) stays as
    it is."""
    header, blank, log_part = text.partition("\n\n")
    if not blank:
        return text
    lines = [line for line in log_part.splitlines() if not SUCCESSFUL_GET.search(line)]
    kept = lines[-STATUS_LOG_LINES:]
    return header + blank + LOG_NOTE + "".join(f"{line}\n" for line in kept)


class Restart(BaseModel):
    confirm: bool  # a JSON body is required, so that a plain cross-site form post cannot restart


def _sources(settings: Settings) -> list[dict]:
    """What the dashboard shows and says for each source, in config order."""
    with_cluster = {src.name for src in cluster_sources(settings)}
    entries = []
    for src in settings.sources:
        launcher = source_launcher(src)
        entries.append({
            "name": src.name,
            "kind": src.kind,
            "launcher": launcher.name if launcher is not None else None,
            "job_log": launcher is not None and shows_job_logs(launcher),
            "cluster": src.name in with_cluster,
            "sweeps_from_jobs": launcher is not None and reads_sweeps(launcher),
            "step": src.run_format.step_name,
        })
    return entries


@router.get("/info")
def server_info(request: Request) -> dict:
    """Facts about the server and what this install has, read once by the dashboard: `features`
    (rendering, "Run policy", run descriptions, and `desktop`: a folder can be opened on the
    server's desktop now), `sources` (per source: its launcher, whether it has a job log and a
    Cluster page, whether its sweeps come from its jobs, and what one step of its runs is called)
    and `terms` (what "Run policy" plays in, and each launcher source's name for its job system)."""
    settings = deps.settings(request)
    unit = service_unit()
    return {
        "started_at": STARTED_AT,
        "restartable": unit is not None,
        "unit": unit,
        "trash_keep_days": settings.trash_keep_days,
        "cluster_sources": [src.name for src in cluster_sources(settings)],
        "features": {
            "render": settings.render is not None,
            "play": play_disabled_reason(settings) is None,
            "describe": settings.describe is not None,
            "desktop": desktop_available(),
            "chat": settings.chat is not None,
            "render_fix": settings.render is not None and settings.render.fix is not None,
        },
        "sources": _sources(settings),
        "terms": {
            "play_target": settings.profile.display_name,
            "launcher_label": {src.name: launcher_label(launcher) for src in settings.sources
                               if (launcher := source_launcher(src)) is not None},
        },
    }


@router.get("/status")
def server_status(request: Request) -> dict:
    """The output of `systemctl --user status` for the service: its state, processes and the
    latest log lines, without the request lines of GETs that worked. A server started by hand has
    no unit; then the text says so. `render` is the render's state (as `GET /api/render/status`):
    it runs as its own process and writes to its own log, so the service's log lines do not show
    how far it is."""
    render = render_status(request)
    unit = service_unit()
    if unit is None:
        return {"unit": None, "render": render,
                "text": f"The server (pid {os.getpid()}) was started by hand, not by systemd; "
                        "its log is in the terminal it was started from."}
    try:
        # The exit code is not checked: it is not 0 for a unit that is not running, and the
        # output says why.
        result = subprocess.run(["systemctl", "--user", "status", unit, "--no-pager", "--full",
                                 f"--lines={STATUS_JOURNAL_LINES}"],
                                capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise HTTPException(status_code=500, detail=f"could not run systemctl: {e}") from None
    return {"unit": unit, "render": render, "text": _without_successful_gets(result.stdout) + result.stderr}


@router.post("/restart", status_code=202)
def restart_server(request: Request, body: Restart) -> dict:
    """Ask systemd to restart the service. 409 when the server was started by hand, while a sync
    or index build runs (the restart would cut it off), and while a render runs."""
    if not body.confirm:
        raise HTTPException(status_code=400, detail="confirm must be true")
    unit = service_unit()
    if unit is None:
        raise HTTPException(status_code=409, detail="The server was not started by systemd; restart it by hand.")
    if request.app.state.sync_runner.is_running():
        raise HTTPException(status_code=409, detail="A sync or index build is running; restart when it is done.")
    if is_render_running(deps.settings(request)):
        raise HTTPException(status_code=409, detail="A render is running; restart when it is done.")
    try:
        # --no-block: systemd queues the restart and this command returns before the server stops.
        subprocess.Popen(["systemctl", "--user", "--no-block", "restart", unit],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"could not run systemctl: {e}") from None
    return {"restarting": True}
