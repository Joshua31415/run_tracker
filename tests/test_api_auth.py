"""Who can reach the API: the origin check of requests that may change something, and the access
token (`[server] token`, see `tracker.api.auth`)."""

import logging
import re
import stat
from dataclasses import replace

import pytest
from fastapi import WebSocket
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import tracker.api.auth
import tracker.cli
from tracker.api.app import create_app
from tracker.api.auth import HIDE_TOKEN, TokenFileError, access_token, token_path
from tracker.cli import main
from tracker.index import IndexStore
from tracker.indexer import build_index
from tracker.visualizations import visualization_dir

RID = "fx/g1_push/2026-10-09_13-32-35"
TEST_HOSTS = ["testserver"]  # TestClient's default Host header
WRITE = ("/api/settings/pinned_curves", {"value": []})  # a harmless request that changes something
REFUSED = {"detail": "cross-site request refused"}
TOKEN_REQUIRED = {"detail": "token required"}
ONE_YEAR_S = 365 * 24 * 3600
COOKIE = "tracker_token_8000"  # the cookie of the server on port 8000


def client_for(settings, **changes) -> TestClient:
    return TestClient(create_app(replace(settings, **changes), start_scheduler=False, allowed_hosts=TEST_HOSTS))


def write(client: TestClient, **headers):
    path, body = WRITE
    return client.put(path, json=body, headers=headers)


# --- origin check ---

def test_a_write_from_the_servers_own_origin_passes(settings):
    with client_for(settings) as c:
        for origin in ["http://localhost:8000", "http://127.0.0.1:8000"]:
            assert write(c, Origin=origin).status_code == 200, origin
            assert write(c, **{"Origin": origin, "Sec-Fetch-Site": "same-origin"}).status_code == 200, origin
        assert write(c).status_code == 200  # no Origin: curl, scripts
        assert write(c, **{"Sec-Fetch-Site": "none"}).status_code == 200


def test_a_write_from_another_local_port_is_refused(settings):
    with client_for(settings) as c:
        for headers in [{"Origin": "http://localhost:5173"}, {"Origin": "http://127.0.0.1:9000"},
                        {"Origin": "http://localhost"}, {"Origin": "https://localhost:8000"},
                        {"Origin": "http://localhost:5173", "Sec-Fetch-Site": "same-site"},
                        {"Sec-Fetch-Site": "same-site"}, {"Sec-Fetch-Site": "cross-site"},
                        {"Origin": "http://localhost:8000", "Sec-Fetch-Site": "cross-site"}]:
            r = write(c, **headers)
            assert r.status_code == 403 and r.json() == REFUSED, headers


def test_reads_from_another_port_pass(settings):
    with client_for(settings) as c:
        assert c.get("/api/runs", headers={"Origin": "http://localhost:5173", "Sec-Fetch-Site": "same-site"}
                     ).status_code == 200


@pytest.mark.parametrize(("port", "own", "other"), [
    (9000, "http://localhost:9000", "http://localhost:8000"),
    (80, "http://127.0.0.1", "http://127.0.0.1:8000"),  # the browser leaves the default port out
])
def test_the_own_origin_follows_the_configured_port(settings, port, own, other):
    with client_for(settings, port=port) as c:
        assert write(c, Origin=own).status_code == 200
        assert write(c, Origin=other).status_code == 403


def test_a_dev_origin_may_change_things(settings):
    with client_for(settings, dev_origins=("http://localhost:5173",)) as c:
        assert write(c, Origin="http://localhost:5173").status_code == 200
        assert write(c, **{"Origin": "http://localhost:5173", "Sec-Fetch-Site": "same-site"}).status_code == 200
        assert write(c, Origin="http://localhost:8000").status_code == 200
        assert write(c, Origin="http://localhost:5174").status_code == 403


# --- access token ---

@pytest.fixture
def dist(tmp_path):
    folder = tmp_path / "frontend" / "dist"
    (folder / "assets").mkdir(parents=True)
    (folder / "index.html").write_text("<html>app</html>")
    (folder / "assets" / "app.js").write_text("console.log(1)")
    return folder


def token_client(settings, dist) -> TestClient:
    app = create_app(replace(settings, require_token=True), frontend_dir=dist, start_scheduler=False,
                     allowed_hosts=TEST_HOSTS)
    return TestClient(app)


def test_without_the_token_setting_nothing_needs_a_token(settings, dist):
    app = create_app(settings, frontend_dir=dist, start_scheduler=False, allowed_hosts=TEST_HOSTS)
    with TestClient(app) as c:
        assert c.get("/api/runs").status_code == 200
        assert write(c).status_code == 200
        r = c.get("/?token=anything", follow_redirects=False)
        assert r.status_code == 200 and r.text == "<html>app</html>" and "set-cookie" not in r.headers
    assert not token_path(settings).exists()


def test_every_api_request_needs_the_token(settings, dist):
    with token_client(settings, dist) as c:
        for method, path in [("GET", "/api/runs"), ("GET", "/api/visualization"), ("POST", "/api/sync/run"),
                             ("PUT", WRITE[0]), ("GET", "/api/nope"), ("GET", "/api"), ("GET", "/api/docs")]:
            r = c.request(method, path)
            assert r.status_code == 401 and r.json() == TOKEN_REQUIRED, (method, path)
        assert c.head("/api/runs").status_code == 401
        assert c.options("/api/runs").status_code == 401


def test_the_chats_mcp_endpoint_needs_the_token_too(chat_settings, dist):
    # Its read tools serve the same data as /api, so they must not open a way around the token.
    with token_client(chat_settings, dist) as c:
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        r = c.post("/mcp", json=body)
        assert r.status_code == 401 and r.json() == TOKEN_REQUIRED
        r = c.post("/mcp", json=body, headers={"Authorization": f"Bearer {access_token(chat_settings)}"})
        assert r.status_code == 200 and r.json()["result"]["tools"]


def test_the_token_in_the_cookie_or_the_bearer_header_passes(settings, dist):
    with token_client(settings, dist) as c:
        token = access_token(settings)
        assert c.get("/api/runs", headers={"Authorization": f"Bearer {token}"}).status_code == 200
        assert c.get("/api/runs", headers={"Authorization": f"bearer {token}"}).status_code == 200
        assert write(c, Authorization=f"Bearer {token}").status_code == 200
        c.cookies.set(COOKIE, token)
        assert c.get("/api/runs").status_code == 200
        assert write(c, Origin="http://localhost:8000").status_code == 200


def test_a_wrong_token_is_refused(settings, dist):
    with token_client(settings, dist) as c:
        token = access_token(settings)
        for headers in [{"Authorization": f"Bearer {token}x"}, {"Authorization": f"Basic {token}"},
                        {"Authorization": token}, {"Authorization": "Bearer "}, {"Authorization": "Bearer é".encode()}]:
            r = c.get("/api/runs", headers=headers)
            assert r.status_code == 401 and r.json() == TOKEN_REQUIRED, headers
        c.cookies.set(COOKIE, token[:-1])
        assert c.get("/api/runs").status_code == 401


def test_a_video_loads_with_the_cookie_alone(settings, dist):
    # <video src> is a request of the browser itself: it carries the cookie but no Authorization header.
    store = IndexStore(settings.index_dir)
    try:
        build_index(settings, store, now=2e9)
    finally:
        store.close()
    folder = visualization_dir(settings, RID); folder.mkdir(parents=True)
    (folder / "a.mp4").write_bytes(b"\0" * 5000)
    with token_client(settings, dist) as c:
        c.cookies.set(COOKIE, access_token(settings))
        r = c.get("/api/visualization", params={"id": RID, "name": "a.mp4"}, headers={"Range": "bytes=0-9"})
        assert r.status_code == 206 and r.content == b"\0" * 10


def test_opening_a_page_with_the_token_sets_the_cookie_and_drops_the_parameter(settings, dist):
    with token_client(settings, dist) as c:
        token = access_token(settings)
        r = c.get(f"/run?id=a%2Fb&token={token}&tab=x", follow_redirects=False)
        assert r.status_code == 303
        assert r.headers["location"] == "http://testserver/run?id=a%2Fb&tab=x"
        assert r.headers["set-cookie"] == (f"{COOKIE}={token}; Max-Age={ONE_YEAR_S}; Path=/; HttpOnly;"
                                           " SameSite=Strict")
        assert "secure" not in r.headers["set-cookie"].lower()
        assert r.headers["cache-control"] == "no-store"
        r = c.get(f"/?token={token}", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "http://testserver/"
        r = c.get("/?token=" + token)  # followed: the cookie is kept, and the API answers
        assert r.status_code == 200 and r.text == "<html>app</html>"
        assert c.get("/api/runs").status_code == 200


def test_the_cookie_is_named_after_the_port(settings, dist):
    # Cookies are not bound to a port: two servers on one machine must not overwrite each other's.
    s = replace(settings, require_token=True, port=9000)
    with TestClient(create_app(s, frontend_dir=dist, start_scheduler=False, allowed_hosts=TEST_HOSTS)) as c:
        token = access_token(s)
        r = c.get(f"/?token={token}", follow_redirects=False)
        assert r.headers["set-cookie"].startswith(f"tracker_token_9000={token};")
        for name in ["tracker_token", COOKIE]:  # another port's cookie, or one without the port
            c.cookies.clear()
            c.cookies.set(name, token)
            assert c.get("/api/runs").status_code == 401, name
        c.cookies.clear()
        c.cookies.set("tracker_token_9000", token)
        assert c.get("/api/runs").status_code == 200


def test_a_path_starting_with_two_slashes_is_redirected_on_the_same_host(settings, dist):
    with token_client(settings, dist) as c:
        r = c.get(f"http://testserver//evil.example/?token={access_token(settings)}", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "http://testserver//evil.example/"


def test_the_token_parameter_on_an_api_path_sets_no_cookie(settings, dist):
    with token_client(settings, dist) as c:
        r = c.get(f"/api/runs?token={access_token(settings)}", follow_redirects=False)
        assert r.status_code == 401 and r.json() == TOKEN_REQUIRED and "set-cookie" not in r.headers


def test_a_websocket_on_an_api_path_is_refused(settings, dist):
    async def echo(websocket: WebSocket):
        await websocket.accept()
        await websocket.send_text("open")
        await websocket.close()

    for require_token, opens in [(False, True), (True, False)]:
        app = create_app(replace(settings, require_token=require_token), frontend_dir=dist, start_scheduler=False,
                         allowed_hosts=TEST_HOSTS)
        app.add_api_websocket_route("/api/ws", echo)
        with TestClient(app) as c:
            c.cookies.set(COOKIE, access_token(settings))
            if opens:
                with c.websocket_connect("/api/ws") as ws:
                    assert ws.receive_text() == "open"
            else:
                with pytest.raises(WebSocketDisconnect):
                    with c.websocket_connect("/api/ws") as ws:
                        ws.receive_text()


def test_a_page_with_a_wrong_token_gets_no_cookie(settings, dist):
    with token_client(settings, dist) as c:
        for query in ["token=wrong", "token=", f"token={access_token(settings)}x"]:
            r = c.get(f"/?{query}", follow_redirects=False)
            assert r.status_code == 401 and r.json() == TOKEN_REQUIRED and "set-cookie" not in r.headers, query
        assert not c.cookies


def test_the_frontend_files_need_no_token(settings, dist):
    with token_client(settings, dist) as c:
        for path in ["/", "/run", "/index.html", "/assets/app.js"]:
            assert c.get(path).status_code == 200, path


def test_the_token_file_is_private_and_reused(settings):
    token = access_token(settings)
    path = token_path(settings)
    assert path == settings.state_dir / "token"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", token)  # 32 random bytes, URL-safe base64
    assert access_token(settings) == token
    assert [p.name for p in settings.state_dir.iterdir()] == ["token"]  # no file left over


def test_two_creators_of_the_token_both_get_the_first_ones(settings, monkeypatch):
    path = token_path(settings)

    def winner_writes_first(nbytes):  # another process creates the file while this one makes its token
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("the-winners-token\n")
        return "the-losers-token"

    monkeypatch.setattr(tracker.api.auth.secrets, "token_urlsafe", winner_writes_first)
    assert access_token(settings) == "the-winners-token"
    assert [p.name for p in settings.state_dir.iterdir()] == ["token"]


def test_a_token_file_others_can_read_is_used_with_a_warning(settings, caplog):
    path = token_path(settings)
    path.parent.mkdir(parents=True)
    path.write_text("the-token\n")
    path.chmod(0o644)
    with caplog.at_level(logging.WARNING, logger="tracker.api.auth"):
        assert access_token(settings) == "the-token"
    assert [r.getMessage() for r in caplog.records] == [
        f"{path} has mode 644, not 600, so other users may read the access token; run: chmod 600 {path}"]


def test_a_token_file_that_cannot_be_made_is_one_error_with_what_to_do(settings, monkeypatch):
    path = token_path(settings)
    settings.state_dir.parent.mkdir(parents=True, exist_ok=True)
    settings.state_dir.write_text("")  # a file where the folder should be
    with pytest.raises(TokenFileError, match=f"^cannot create {re.escape(str(path))}: File exists; make"):
        access_token(settings)
    settings.state_dir.unlink()

    def no_hard_links(src, dst):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(tracker.api.auth.os, "link", no_hard_links)
    with pytest.raises(TokenFileError, match=f"^cannot create {re.escape(str(path))}: Operation not permitted;"):
        access_token(settings)
    assert list(settings.state_dir.iterdir()) == []  # the temporary file is gone


def test_a_token_file_that_cannot_be_read_is_one_error_with_what_to_do(settings):
    path = token_path(settings)
    path.parent.mkdir(parents=True)
    path.write_text("the-token\n")
    path.chmod(0)
    try:
        with pytest.raises(TokenFileError, match=f"^cannot read {re.escape(str(path))}: Permission denied; run:"
                                                 f" chmod 600 {re.escape(str(path))}"):
            access_token(settings)
    finally:
        path.chmod(0o600)


def test_an_empty_token_file_is_refused_with_what_to_do(settings):
    path = token_path(settings)
    path.parent.mkdir(parents=True)
    path.write_text("\n")
    with pytest.raises(TokenFileError, match=f"^{re.escape(str(path))} is empty; delete it"):
        access_token(settings)


# --- tracker url, tracker serve ---

@pytest.fixture
def cli_settings(settings, monkeypatch):
    def use(**changes):
        changed = replace(settings, **changes)
        monkeypatch.setattr(tracker.cli, "load_settings", lambda path: changed)
        return changed
    return use


def test_url_prints_the_plain_address_without_the_token_setting(cli_settings, capsys):
    s = cli_settings()
    assert main(["url"]) == 0
    assert capsys.readouterr().out == "http://localhost:8000/\n"  # the name of the README's address
    assert not token_path(s).exists()


def test_url_prints_the_access_link_and_creates_the_token(cli_settings, capsys, hold_lock):
    s = cli_settings(require_token=True, host="127.0.0.1", port=8123)
    hold_lock(s.state_dir / "server.lock")  # works while the server runs
    assert main(["url"]) == 0
    assert capsys.readouterr().out == f"http://localhost:8123/?token={access_token(s)}\n"


def test_url_reports_a_broken_token_file_in_one_line(cli_settings, capsys):
    s = cli_settings(require_token=True)
    token_path(s).parent.mkdir(parents=True)
    token_path(s).write_text("")
    assert main(["url"]) == 1
    assert capsys.readouterr().err == f"tracker: {token_path(s)} is empty; delete it, then restart the server\n"


def test_url_reports_a_token_file_it_cannot_make_in_one_line(cli_settings, capsys):
    s = cli_settings(require_token=True)
    s.state_dir.parent.mkdir(parents=True, exist_ok=True)
    s.state_dir.write_text("")
    assert main(["url"]) == 1
    err = capsys.readouterr().err
    assert err.startswith(f"tracker: cannot create {token_path(s)}: ") and err.count("\n") == 1


def test_serve_reports_a_broken_token_file_in_one_line(cli_settings, monkeypatch, capsys):
    s = cli_settings(require_token=True)
    token_path(s).parent.mkdir(parents=True)
    token_path(s).write_text("")
    monkeypatch.setattr(tracker.cli.uvicorn, "run", lambda *a, **kw: pytest.fail("must not serve"))
    monkeypatch.setattr("logging.basicConfig", lambda **kwargs: None)
    assert main(["serve"]) == 1
    assert capsys.readouterr().err == f"tracker: {token_path(s)} is empty; delete it, then restart the server\n"


def serve_log(monkeypatch, caplog) -> list[str]:
    """The tracker's log lines of `tracker serve`, with the app and uvicorn replaced."""
    monkeypatch.setattr(tracker.cli, "create_app", lambda *a, **kw: None)
    monkeypatch.setattr(tracker.cli.uvicorn, "run", lambda *a, **kw: None)
    monkeypatch.setattr("logging.basicConfig", lambda **kwargs: None)
    with caplog.at_level(logging.INFO, logger="tracker.cli"):
        assert main(["serve"]) == 0
    return [r.getMessage() for r in caplog.records if r.name == "tracker.cli"]


def test_serve_logs_the_address_without_the_token_setting(cli_settings, monkeypatch, caplog):
    cli_settings()
    assert serve_log(monkeypatch, caplog) == ["open the dashboard at http://localhost:8000/"]


def test_serve_does_not_log_the_token_and_hides_it_in_request_lines(cli_settings, monkeypatch, caplog):
    # The service log is readable by more accounts than the token file.
    s = cli_settings(require_token=True)
    token = access_token(s)
    assert serve_log(monkeypatch, caplog) == [
        "open the dashboard at http://localhost:8000/ (run `tracker url` for the access link)"]
    assert not [r for r in caplog.records if token in r.getMessage()]
    # uvicorn's access log line, as uvicorn writes it
    assert HIDE_TOKEN in logging.getLogger("uvicorn.access").filters
    record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                               ("127.0.0.1:5000", "GET", f"/run?id=x&token={token}&b=1", "1.1", 303), None)
    assert HIDE_TOKEN.filter(record)
    assert record.getMessage() == '127.0.0.1:5000 - "GET /run?id=x&token=hidden&b=1 HTTP/1.1" 303'
