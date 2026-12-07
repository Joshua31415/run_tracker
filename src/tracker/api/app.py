"""The FastAPI app: the stores, the background jobs, the `/api` routes and the built frontend.

Paths under `/api` are the API: the routers in `API_ROUTERS`, and 404 for any other `/api` path
and method. Every other path is a file of the built frontend (`frontend_dir`), or `index.html`
so that client-side routes work. The folder is looked at on each request, so building the
frontend does not need a server restart.

Only requests whose Host header names a loopback host (`localhost` or `127.0.0.1`, any port) are
served; any other gets 400. The API has no login, so this keeps a web page from reaching it by
pointing its own domain at 127.0.0.1 (DNS rebinding). A request that may change something (any
method but GET, HEAD and OPTIONS) gets 403 when the browser says it comes from another page than
the dashboard's own (see `tracker.api.auth.CrossSiteGuard`), so a web page cannot start a sync or
delete runs either. With `[server] token`, every `/api` and `/mcp` request needs the access token
(`tracker.api.auth.TokenGuard`).

Responses of 1 KiB or more are gzip-compressed when the client accepts it, except visualizations (videos
and images are compressed already, and videos are read with Range requests).

With `start_scheduler` (the default), the app runs one job at startup (the sync if a scheduled one
was missed, else an index build) and the sync on the `sync.cron` schedule, all in the background
(see `tracker.scheduler`).

The app is the server (`tracker serve`), so it alone migrates `annotations.db` and rebuilds a
damaged index when it opens them (see `tracker.annotations` and `tracker.index`).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse, Response
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

from tracker.annotations import AnnotationStore
from tracker.cluster import ClusterCache
from tracker.api import (annotate, chatapi, clusterapi, describeapi, folderapi, playapi, renderapi, runs, serverapi,
                         syncapi, trashapi)
from tracker.api.auth import CrossSiteGuard, TokenGuard, access_token, allowed_origins, cookie_name
from tracker.chat import mcp
from tracker.chat.runner import ChatManager, register_approve_tool
from tracker.chat.tools import register_read_tools
from tracker.config import LOOPBACK_HOSTS, Settings
from tracker.describe import Describer
from tracker.index import DamagedIndex, IndexStore, delete_index, version_dir
from tracker.play import Player
from tracker.render_fix import RenderFixer, mark_interrupted
from tracker.scheduler import SyncRunner, scheduler_loop

NOT_BUILT = "The frontend is not built. Run `npm --prefix frontend run build`, then reload.\n"
PACKAGE_DIR = Path(__file__).resolve().parents[1]  # the `tracker` package
BUNDLED_FRONTEND = "web"  # the built frontend inside an installed wheel (see hatch_build.py)


def find_frontend(package_dir: Path = PACKAGE_DIR) -> Path:
    """The built frontend: the copy bundled in the installed package, else `frontend/dist` of the
    source checkout the package runs from (`<repo>/src/tracker`), built or not."""
    bundled = package_dir / BUNDLED_FRONTEND
    if (bundled / "index.html").is_file():
        return bundled
    return package_dir.parents[1] / "frontend" / "dist"
# index.html names the current asset files, so the browser must not use an old copy.
NO_CACHE = {"Cache-Control": "no-cache"}
API_METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
GZIP_MINIMUM_SIZE = 1024
UNCOMPRESSED_PATHS = frozenset({"/api/visualization"})

log = logging.getLogger(__name__)

# Every API router. Add new ones here: `create_app` includes them before the catch-all routes.
API_ROUTERS = (runs.router, annotate.router, syncapi.router, trashapi.router, serverapi.router, renderapi.router,
               playapi.router, folderapi.router, describeapi.router, clusterapi.router, chatapi.router, mcp.router)


def create_app(settings: Settings, *, frontend_dir: Path | None = None, start_scheduler: bool = True,
               allowed_hosts: Sequence[str] = LOOPBACK_HOSTS) -> FastAPI:
    """`frontend_dir` is the built frontend (see `find_frontend`); None serves only the API.
    `start_scheduler=False` runs no background jobs, and `allowed_hosts` replaces the accepted
    Host header names (both for tests)."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        scheduler = None
        try:
            if start_scheduler:
                app.state.sync_runner.trigger_startup()
                scheduler = asyncio.create_task(scheduler_loop(app.state.sync_runner, settings.sync_cron))
            yield
        finally:
            try:
                if scheduler is not None:
                    scheduler.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await scheduler
            finally:
                try:
                    if app.state.chat is not None:
                        app.state.chat.shutdown()
                finally:
                    app.state.player.close()
                    try:
                        app.state.index.close()
                    finally:
                        app.state.annotations.close()

    app = FastAPI(title="Experiment tracker", lifespan=lifespan,
                  docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json")
    # The last one added runs first.
    app.add_middleware(GZipExcept, minimum_size=GZIP_MINIMUM_SIZE, excluded_paths=UNCOMPRESSED_PATHS)
    if settings.require_token:
        app.add_middleware(TokenGuard, token=access_token(settings), cookie=cookie_name(settings.port))
    app.add_middleware(CrossSiteGuard, allowed_origins=allowed_origins(settings))
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(allowed_hosts))
    app.state.settings = settings
    app.state.index = _open_index(settings)
    app.state.annotations = AnnotationStore(settings.annotations_db, settings.backups_dir, migrate=True,
                                           keep_backups=settings.backups_keep)
    app.state.describer = Describer(settings, app.state.index, app.state.annotations)
    app.state.render_fixer = RenderFixer(settings, app.state.index, app.state.annotations)
    if app.state.render_fixer.enabled:
        mark_interrupted(settings)

    def after_job() -> None:  # after each sync and index job (an index job follows each render)
        app.state.describer.trigger()
        app.state.render_fixer.trigger()

    app.state.sync_runner = SyncRunner(settings, app.state.index, app.state.annotations, on_job_done=after_job)
    app.state.player = Player(settings, app.state.index, app.state.annotations)
    app.state.cluster = ClusterCache(settings)
    app.state.frontend_dir = frontend_dir
    app.state.chat = ChatManager(settings, settings.chat) if settings.chat is not None else None
    if app.state.chat is not None:
        # These replace tools of the same names, so every app may call them.
        register_read_tools()
        register_approve_tool(lambda app: app.state.chat)
    for router in API_ROUTERS:
        app.include_router(router)
    _add_catch_all_routes(app, frontend_dir)  # last: these match every path
    return app


def _open_index(settings: Settings) -> IndexStore:
    """The index, created when missing; a damaged one is deleted and created anew (the startup job
    then reads every run again)."""
    try:
        return IndexStore(settings.index_dir)
    except DamagedIndex as e:
        log.warning("%s; deleting it and its scalar files, the next index build reads every run again", e)
        delete_index(version_dir(settings.index_dir))
        return IndexStore(settings.index_dir)


def _add_catch_all_routes(app: FastAPI, frontend_dir: Path | None) -> None:
    @app.api_route("/api/{path:path}", methods=API_METHODS, include_in_schema=False)
    @app.api_route("/api", methods=API_METHODS, include_in_schema=False)
    def unknown_api_route() -> None:
        raise HTTPException(status_code=404)

    @app.get("/{path:path}", include_in_schema=False)
    def frontend(path: str) -> Response:
        index_html = frontend_dir / "index.html" if frontend_dir is not None else None
        if index_html is None or not index_html.is_file():
            looked_in = f"(Looked for {index_html}.)\n" if index_html is not None else ""
            return PlainTextResponse(NOT_BUILT + looked_in, headers=NO_CACHE)
        root = frontend_dir.resolve()
        file = (root / path).resolve()
        if path and file != index_html.resolve() and file.is_relative_to(root) and file.is_file():
            return FileResponse(file)
        return FileResponse(index_html, headers=NO_CACHE)


class GZipExcept:
    """`GZipMiddleware`, except for the paths in `excluded_paths`, whose responses pass untouched."""

    def __init__(self, app: ASGIApp, *, minimum_size: int, excluded_paths: frozenset[str]) -> None:
        self.app = app
        self.gzip = GZipMiddleware(app, minimum_size=minimum_size)
        self.excluded_paths = excluded_paths

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"] in self.excluded_paths:
            await self.app(scope, receive, send)
        else:
            await self.gzip(scope, receive, send)
