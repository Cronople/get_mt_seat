"""크롬 닫기 점검 (app/chrome_proc.py): 제품 크롬 설정(runner.chrome_options) 그대로.
1) 정상 종료(close_graceful): 예매 페이지 + 예매창(팝업)이 열린 프로필 크롬이 통째로 닫히고, 이름 앞부분이 같은
   다른 프로필(…-2) 크롬은 그대로. 닫기 직전에 받은 쿠키가 다음 실행에 남는다(카카오 간편로그인이 사라지던 원인 — 2026-12-08)
2) 비교: 강제 종료(close) 는 같은 쿠키가 사라진다
3) 정상 종료가 안 되는 크롬(포트 파일 없음 + 헤드리스라 창 닫기 요청도 안 먹음) → 남은 수 보고 → 강제 종료로 닫힘"""
from __future__ import annotations

import http.server
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from selenium import webdriver  # noqa: E402

from app import chrome_proc  # noqa: E402
from app.runner import chrome_options  # noqa: E402


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        if self.path.startswith("/set"):
            self.send_header("Set-Cookie", f"keep={self.path.split('=')[-1]}; Max-Age=86400; Path=/")
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write("<p>예매 페이지</p>".encode())

    def log_message(self, *a):
        pass


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_address[1]}"

base = Path(tempfile.mkdtemp(prefix="gms-close-"))
a, other, c, f = (base / "카카오 로그인 테스트2", base / "카카오 로그인 테스트2-2", base / "강제", base / "안닫힘")
results = {}
drivers = []


def chrome(p, headless=True):
    d = webdriver.Chrome(options=chrome_options(str(p), headless=headless))
    drivers.append(d)
    return d


def cookie_after_reopen(p):
    d = chrome(p)
    d.get(BASE + "/")
    v = d.get_cookie("keep")
    chrome_proc.close(p)
    return v and v["value"]


try:
    d1, d2 = chrome(a), chrome(other)
    d1.get(BASE + "/")
    d1.get(BASE + "/set?v=graceful")       # 닫기 직전에 받은 쿠키
    d1.execute_script("window.open('about:blank', 'oneStopFrame')")   # 예매창(팝업)
    time.sleep(1)
    results["팝업 열림"] = len(d1.window_handles) == 2
    results["찾기: 본체 1개씩"] = len(chrome_proc.find(a)) == 1 and len(chrome_proc.find(other)) == 1
    t0 = time.time()
    closed, left = chrome_proc.close_graceful(a)
    results[f"정상 종료 1개·남은 것 0 ({time.time() - t0:.1f}초)"] = (closed, left) == (1, 0)
    rest = [r for r in chrome_proc._processes() if str(a) in r["cmd"] and str(other) not in r["cmd"]]
    results["하위 프로세스도 없음"] = rest == []
    results["다른 프로필은 남음"] = len(chrome_proc.find(other)) == 1 and d2.title is not None
    results["다시 닫으면 0"] = chrome_proc.close_graceful(a) == (0, 0)
    results["정상 종료: 쿠키 남음"] = cookie_after_reopen(a) == "graceful"

    d3 = chrome(c)
    d3.get(BASE + "/")
    d3.get(BASE + "/set?v=force")
    time.sleep(1)
    chrome_proc.close(c)
    results["(비교) 강제 종료: 쿠키 사라짐"] = cookie_after_reopen(c) is None

    d4 = chrome(f)
    d4.get(BASE + "/")
    (f / "DevToolsActivePort").unlink()   # 정상 종료 요청 길이 없고, 헤드리스라 창 닫기 요청도 안 먹는 크롬
    closed, left = chrome_proc.close_graceful(f, timeout=4)
    results["안 닫히면 남은 수 보고"] = (closed, left) == (0, 1)
    results["그 뒤 강제 종료로 닫힘"] = chrome_proc.close(f) == 1 and chrome_proc.find(f) == []
finally:
    for d in drivers:
        try:
            d.quit()
        except Exception:  # noqa: BLE001
            pass
    for p in (a, other, c, f):
        chrome_proc.close(p)
for k, v in results.items():
    print(("PASS " if v else "FAIL ") + k)
sys.exit(0 if results and all(results.values()) else 1)
