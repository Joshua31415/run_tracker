"""Who may use the API, besides the host check of `create_app`: the origin check of requests that
may change something (`CrossSiteGuard`), and the access token (`[server] token`, `TokenGuard`).

The origin check stops a web page in the browser, also one served by another program on this
machine, from changing anything. The token keeps out the other users of a machine they can log in
to: they can reach the loopback port too, but cannot read the token file.

The token is made on first use and kept in `<state_dir>/token`, readable by its owner only.
`tracker url` prints the link that carries it (`dashboard_url`); opening it once sets a cookie, which
the browser then sends with every request, also with those it makes itself (`<video src>`, `<img src>`).
Cookies are not bound to a port, so the cookie is named after the port (`cookie_name`): two servers on one
machine keep their own. For the same reason a page served on another port of this host gets the
cookie too; docs/operations.md tells users not to open other users' local pages in that browser.
"""

from __future__ import annotations

import hmac
import logging
import os
import re
import secrets
import tempfile
from pathlib import Path

from fastapi.responses import JSONResponse, RedirectResponse
from starlette.datastructures import URL, Headers
from starlette.requests import HTTPConnection
from starlette import status
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.websockets import WebSocketClose

from tracker.config import LOOPBACK_HOSTS, Settings, web_origin

READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})  # let through by `CrossSiteGuard`
TOKEN_FILE = "token"
TOKEN_BYTES = 32
TOKEN_PARAM = "token"  # the query parameter of the access link
COOKIE_PREFIX = "tracker_token_"  # + the server's port
COOKIE_MAX_AGE_S = 365 * 24 * 3600
TOKEN_REQUIRED = {"detail": "token required"}


class TokenFileError(Exception):
    """The token file cannot be used; the message names it and says what to do."""


MCP_PATH = "/mcp"  # the chat's MCP endpoint: the same data as `/api`, so the same token

log = logging.getLogger(__name__)


def token_path(settings: Settings) -> Path:
    return settings.state_dir / TOKEN_FILE


def cookie_name(port: int) -> str:
    return f"{COOKIE_PREFIX}{port}"


def access_token(settings: Settings) -> str:
    """The access token from the token file, made first when there is none. The file is written whole
    under another name and then linked into place, so another process reads either no file or the
    whole token, and of two that make one at once, both use the first one linked. A file other users
    may read is used, with a warning."""
    path = token_path(settings)
    if not path.exists():
        _make_token_file(path)
    try:
        mode = path.stat().st_mode & 0o777
        token = path.read_text().strip()
    except OSError as e:
        raise TokenFileError(f"cannot read {path}: {e.strerror}; run: chmod 600 {path} (as the user that runs the"
                             " server), or delete it, then restart the server") from None
    if mode != 0o600:
        log.warning("%s has mode %o, not 600, so other users may read the access token; run: chmod 600 %s",
                    path, mode, path)
    if not token:
        raise TokenFileError(f"{path} is empty; delete it, then restart the server")
    return token


def _make_token_file(path: Path) -> None:
    """Write a new token to `path` (mode 0600), unless another process makes it first."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".token-")  # mode 0600
        try:
            with os.fdopen(fd, "w") as f:
                f.write(secrets.token_urlsafe(TOKEN_BYTES) + "\n")
            try:
                os.link(tmp, path)
            except FileExistsError:
                pass  # another process made it first
        finally:
            os.unlink(tmp)
    except OSError as e:
        raise TokenFileError(f"cannot create {path}: {e.strerror}; make its folder ([paths] state_dir) a folder"
                             " this user can write to, or write a random token into the file yourself and run:"
                             f" chmod 600 {path}") from None


def server_address(settings: Settings) -> str:
    """The dashboard's address, by the name `localhost` (the server listens on loopback only). The
    cookie belongs to the host name, so the access link and the address opened use the same one."""
    return f"http://localhost:{settings.port}/"


def dashboard_url(settings: Settings) -> str:
    """The address to open; with the access token on, the link that carries it (made if needed)."""
    address = server_address(settings)
    return f"{address}?{TOKEN_PARAM}={access_token(settings)}" if settings.require_token else address


def allowed_origins(settings: Settings) -> frozenset[str]:
    """The pages that may change things: the dashboard's own (either loopback name, the configured
    port) and `[server] dev_origins`."""
    own = {web_origin(f"http://{host}:{settings.port}") for host in LOOPBACK_HOSTS}
    return frozenset(own | set(settings.dev_origins))


class CrossSiteGuard:
    """Answers 403 to a request whose method is not in `READ_METHODS` when the browser says it comes
    from another page: its `Origin` is not one of `allowed_origins` (`null` included), its
    `Sec-Fetch-Site` is `cross-site`, or it is `same-site` (another port of this machine) without
    an allowed `Origin`. A request with neither header (curl, the tests) passes."""

    def __init__(self, app: ASGIApp, *, allowed_origins: frozenset[str]) -> None:
        self.app = app
        self.allowed_origins = allowed_origins

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] not in READ_METHODS and self._from_another_page(scope):
            await JSONResponse({"detail": "cross-site request refused"}, status_code=403)(scope, receive, send)
            return
        await self.app(scope, receive, send)

    def _from_another_page(self, scope: Scope) -> bool:
        headers = Headers(scope=scope)
        site = headers.get("sec-fetch-site")
        origin = headers.get("origin")
        if site == "cross-site":
            return True
        if origin is None:
            return site == "same-site"
        return web_origin(origin) not in self.allowed_origins


class TokenGuard:
    """Answers 401 to an `/api` or `/mcp` request (the chat's tools, see `tracker.chat.mcp`) without
    the access token, in the `cookie` cookie or an `Authorization: Bearer` header. A page opened with `?token=<token>` gets the cookie and a
    redirect to the same address without the parameter; with a wrong token, the 401. The
    frontend's files need no token: they hold no data. Any other kind of connection to an `/api`
    path (a WebSocket) is refused; the app's lifespan passes."""

    def __init__(self, app: ASGIApp, *, token: str, cookie: str) -> None:
        self.app = app
        self.token = token.encode()
        self.cookie = cookie

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "")
        is_api = scope["type"] != "lifespan" and (path in ("/api", MCP_PATH) or path.startswith("/api/"))
        if scope["type"] == "websocket" and is_api:
            await WebSocketClose(code=status.WS_1008_POLICY_VIOLATION)(scope, receive, send)
            return
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        conn = HTTPConnection(scope)
        if is_api:
            if not (self._matches(conn.cookies.get(self.cookie)) or self._matches(_bearer(conn.headers))):
                await _token_required(scope, receive, send)
                return
        elif TOKEN_PARAM in conn.query_params and scope["method"] in ("GET", "HEAD"):
            if not self._matches(conn.query_params[TOKEN_PARAM]):
                await _token_required(scope, receive, send)
                return
            # Absolute, so that a path starting with `//` cannot send the browser to another host.
            response = RedirectResponse(str(URL(scope=scope).remove_query_params(TOKEN_PARAM)), status_code=303,
                                        headers={"Cache-Control": "no-store"})
            # Not `Secure`: the server is plain http on loopback.
            response.headers["Set-Cookie"] = (f"{self.cookie}={self.token.decode()}; Max-Age={COOKIE_MAX_AGE_S};"
                                              " Path=/; HttpOnly; SameSite=Strict")
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)

    def _matches(self, given: str | None) -> bool:
        return given is not None and hmac.compare_digest(given.encode(), self.token)


def _bearer(headers: Headers) -> str | None:
    scheme, _, value = headers.get("authorization", "").partition(" ")
    return value if scheme.lower() == "bearer" else None


async def _token_required(scope: Scope, receive: Receive, send: Send) -> None:
    await JSONResponse(TOKEN_REQUIRED, status_code=401, headers={"WWW-Authenticate": "Bearer"})(scope, receive, send)


class HideToken(logging.Filter):
    """Replaces the value of the `token` query parameter in uvicorn's request lines (`uvicorn.access`),
    so the access token is not written to the log."""

    PATTERN = re.compile(rf"([?&]{TOKEN_PARAM}=)[^&\s]*")

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(self.PATTERN.sub(r"\1hidden", arg) if isinstance(arg, str) else arg
                                for arg in record.args)
        return True


HIDE_TOKEN = HideToken()  # one instance, so that adding it to a logger twice adds it once
