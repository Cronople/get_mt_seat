"""로컬 웹 UI 서버 (U1 NiceGUI).

- 127.0.0.1의 빈 포트에서만 연다. 실행마다 새 토큰을 만들고 LocalGuard로 Host·Origin·토큰을 검사한다.
- 한 번에 하나만 실행: DATA_DIR/server.json 에 주소를 남기고, 이미 떠 있으면 그 주소를 브라우저로 열고 끝낸다.
- 수명: 화면의 [종료] 버튼, 또는 연결된 브라우저 탭이 없고 실행 중인 감시도 없는 상태가 IDLE_EXIT 초 지속되면 종료.
"""
from __future__ import annotations

import json
import logging
import os
import secrets
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import Optional

from .. import clock_sync
from ..logging_setup import setup_logging
from ..paths import DATA_DIR, LOGS_DIR, SERVER_FILE
from .security import LocalGuard

log = logging.getLogger("web")
IDLE_EXIT = int(os.environ.get("GMS_IDLE_EXIT", "900"))  # 15분


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _existing_url() -> Optional[str]:
    try:
        info = json.loads(SERVER_FILE.read_text(encoding="utf-8"))
        url = f"http://127.0.0.1:{info['port']}/?token={info['token']}"
        req = urllib.request.Request(url, method="GET")
        opener = urllib.request.build_opener(_NoRedirect)
        try:
            opener.open(req, timeout=2)
        except urllib.error.HTTPError as e:
            if e.code != 303:
                return None
        return url
    except (OSError, ValueError, KeyError):
        return None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def _write_server_file(port: int, token: str) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SERVER_FILE.write_text(json.dumps({"port": port, "token": token, "pid": os.getpid()}), encoding="utf-8")
    try:
        os.chmod(SERVER_FILE, 0o600)
    except OSError:
        pass


def _remove_server_file() -> None:
    try:
        info = json.loads(SERVER_FILE.read_text(encoding="utf-8"))
        if info.get("pid") == os.getpid():
            SERVER_FILE.unlink()
    except (OSError, ValueError):
        pass


def serve(start_path: str = "/") -> int:
    setup_logging(2, LOGS_DIR / "_launcher", "launcher")
    no_browser = bool(os.environ.get("GMS_NO_BROWSER"))

    url = _existing_url()
    if url:
        print(f"이미 실행 중인 런처를 엽니다: {url.split('?')[0]}", flush=True)
        if not no_browser:
            webbrowser.open(url.replace("/?", f"{start_path}?", 1))
        return 0

    from nicegui import Client, app, ui

    from . import pages
    from ..procs import RunManager

    port = int(os.environ.get("GMS_PORT") or free_port())
    token = secrets.token_urlsafe(24)
    app.add_middleware(LocalGuard, token=token, port=port)
    runs = RunManager()
    pages.register(runs)

    entry = f"http://127.0.0.1:{port}{start_path}?token={token}"
    state = {"idle_since": time.monotonic()}

    def on_startup():
        _write_server_file(port, token)
        # PC 시계 상시 맞추기가 켜져 있으면 런처가 켜지자마자 도우미 시작 (2026-12-08 사용자 요청). 확인창 때문에 따로
        if clock_sync.load_settings(DATA_DIR)["clock_auto"]:
            threading.Thread(target=lambda: log.info("PC 시계 상시 맞추기 도우미: %s",
                                                     clock_sync.start_agent(DATA_DIR, os.getpid())),
                             name="clock-agent", daemon=True).start()
        print(f"LAUNCHER_URL={entry}", flush=True)
        print("런처가 브라우저에서 열립니다. 이 창을 닫으면 런처가 종료됩니다.", flush=True)
        if not no_browser:
            webbrowser.open(entry)

    def on_shutdown():
        runs.stop_all()
        _remove_server_file()
        log.info("런처 종료")

    def idle_check():
        connected = sum(1 for c in Client.instances.values() if c.has_socket_connection)
        if connected or runs.any_alive():
            state["idle_since"] = time.monotonic()
        elif time.monotonic() - state["idle_since"] > IDLE_EXIT:
            log.info("연결된 화면과 실행 중인 감시가 없어 런처를 종료합니다")
            app.shutdown()

    app.on_startup(on_startup)
    app.on_shutdown(on_shutdown)
    app.timer(30, idle_check)

    ui.run(host="127.0.0.1", port=port, title="get_mt_seat 예매 보조", language="ko-KR", show=False,
           reload=False, dark=None, show_welcome_message=False, favicon=Path(__file__).resolve().parents[1] / "assets" / "icon.ico", uvicorn_logging_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(serve())
