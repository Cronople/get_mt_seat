"""LocalGuard: Host·Origin·토큰 검사 (HTTP·웹소켓)."""
import pytest
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route, WebSocketRoute
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.web.security import COOKIE, LocalGuard

TOKEN, PORT = "tok-123", 8765
BASE = f"http://127.0.0.1:{PORT}"


async def ws(websocket):
    await websocket.accept()
    await websocket.send_text("hi")
    await websocket.close()


inner = Starlette(routes=[Route("/", lambda r: PlainTextResponse("ok")), WebSocketRoute("/ws", ws)])
client = TestClient(LocalGuard(inner, TOKEN, PORT), base_url=BASE)


def test_no_token_denied():
    assert client.get("/", follow_redirects=False).status_code == 403


def test_wrong_token_denied():
    assert client.get("/?token=nope", follow_redirects=False).status_code == 403


def test_token_sets_cookie_and_strips_query():
    r = client.get("/?token=tok-123&x=1", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/?x=1"
    sc = r.headers["set-cookie"]
    assert f"{COOKIE}={TOKEN}" in sc and "HttpOnly" in sc and "SameSite=Strict" in sc


def test_cookie_allows():
    assert client.get("/", cookies={COOKIE: TOKEN}).text == "ok"


@pytest.mark.parametrize("headers", [
    {"host": "evil.test"},                       # DNS 리바인딩
    {"host": f"127.0.0.1:{PORT + 1}"},
    {"origin": "http://evil.test"},              # 다른 사이트에서 보낸 요청
    {"origin": f"http://127.0.0.1:{PORT + 1}"},
])
def test_bad_host_or_origin_denied_even_with_cookie(headers):
    assert client.get("/", cookies={COOKIE: TOKEN}, headers=headers).status_code == 403


def test_same_origin_allowed():
    assert client.get("/", cookies={COOKIE: TOKEN}, headers={"origin": BASE}).status_code == 200
    assert client.get("/", cookies={COOKIE: TOKEN}, headers={"origin": f"http://localhost:{PORT}",
                                                            "host": f"localhost:{PORT}"}).status_code == 200


def test_websocket_requires_cookie_and_origin():
    with client.websocket_connect("/ws", cookies={COOKIE: TOKEN},
                                  headers={"origin": BASE, "host": f"127.0.0.1:{PORT}"}) as c:
        assert c.receive_text() == "hi"
    host = {"host": f"127.0.0.1:{PORT}"}
    for kw in ({"cookies": {}, "headers": host},
               {"cookies": {COOKIE: TOKEN}, "headers": {**host, "origin": "http://evil.test"}}):
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws", **kw) as c:
                c.receive_text()
