"""로컬 웹 UI 보호 (U1 보안 조건).

프로필에 비밀번호·토큰이 들어 있으므로, 127.0.0.1에서만 열고 다음을 모두 검사한다 (HTTP·웹소켓 공통, 순수 ASGI):
  1. Host 헤더가 127.0.0.1:<port> 또는 localhost:<port>   → DNS 리바인딩 차단
  2. Origin 헤더가 있으면 같은 주소여야 함                    → 다른 웹사이트의 요청·웹소켓 차단
  3. 세션 토큰: 처음 한 번 `?token=` 으로 들어오면 HttpOnly·SameSite=Strict 쿠키로 바꾸고 주소에서 토큰을 지운다.
     이후 모든 요청은 쿠키의 토큰이 맞아야 한다.
"""
from __future__ import annotations

import hmac
from http.cookies import SimpleCookie
from typing import Iterable
from urllib.parse import parse_qsl, urlencode

COOKIE = "gms_token"


def _headers(scope) -> dict:
    return {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}


class LocalGuard:
    def __init__(self, app, token: str, port: int, hosts: Iterable[str] = ("127.0.0.1", "localhost")):
        self.app = app
        self.token = token
        self.port = port
        self.allowed_hosts = {f"{h}:{port}" for h in hosts}
        self.allowed_origins = {f"http://{h}:{port}" for h in hosts}

    def _token_ok(self, value: str | None) -> bool:
        return bool(value) and hmac.compare_digest(value, self.token)

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        h = _headers(scope)
        if h.get("host", "") not in self.allowed_hosts:
            return await self._deny(scope, send, "host")
        origin = h.get("origin")
        if origin is not None and origin not in self.allowed_origins:
            return await self._deny(scope, send, "origin")

        cookie = SimpleCookie()
        try:
            cookie.load(h.get("cookie", ""))
        except Exception:  # 형식이 깨진 쿠키는 없는 것으로 본다
            cookie = SimpleCookie()
        if COOKIE in cookie and self._token_ok(cookie[COOKIE].value):
            return await self.app(scope, receive, send)

        # 첫 진입: ?token=... → 쿠키 설정 후 토큰 없는 주소로 이동
        if scope["type"] == "http" and scope.get("method") == "GET":
            query = parse_qsl(scope.get("query_string", b"").decode("latin-1"), keep_blank_values=True)
            tok = next((v for k, v in query if k == "token"), None)
            if self._token_ok(tok):
                rest = urlencode([(k, v) for k, v in query if k != "token"])
                location = scope.get("path", "/") + (f"?{rest}" if rest else "")
                await send({"type": "http.response.start", "status": 303, "headers": [
                    (b"location", location.encode("latin-1")),
                    (b"set-cookie", f"{COOKIE}={self.token}; Path=/; HttpOnly; SameSite=Strict".encode()),
                    (b"cache-control", b"no-store"),
                ]})
                return await send({"type": "http.response.body", "body": b""})
        return await self._deny(scope, send, "token")

    @staticmethod
    async def _deny(scope, send, why: str):
        if scope["type"] == "websocket":
            return await send({"type": "websocket.close", "code": 4403})
        body = ("접근이 거부되었습니다. 런처를 실행한 창에 표시된 주소(또는 run 스크립트)로 다시 여세요. "
                f"[{why}]").encode("utf-8")
        await send({"type": "http.response.start", "status": 403,
                    "headers": [(b"content-type", b"text/plain; charset=utf-8")]})
        await send({"type": "http.response.body", "body": body})
