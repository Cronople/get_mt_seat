"""중지 후 이어서 시작 점검 (2026-12-08 사용자 요청) — 제품 코드 그대로: runner.build_driver / runner.attach_existing /
AssistFlow(resumed=True).

    uv run python tests/e2e/run_resume.py

1) 첫 실행: 예매하기(테스트 자동 클릭) → 보안문자 '나중에 입력' → 좌석 탐색(6) 에서 중지 (크롬은 남음)
2) 이어서 시작 ①: 남은 크롬에 다시 붙음(새 크롬 안 뜸) → 예매창 감시부터 → 바로 6(좌석 탐색). 1~4단계를 다시 하지 않음
3) 이어서 시작 ②: 사용자가 예매창을 닫은 뒤 → 공연 페이지를 다시 열지 않고(페이지 표시 그대로) 오픈 감지 → 4(날짜 선택·예매진입)
   → 예매하기 → 새 예매창 → 보안문자(5)
4) 남은 크롬이 있는데 붙을 수 없으면(포트 파일 없음) ReattachError
"""
from __future__ import annotations

import functools
import http.server
import logging
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ["GMS_DATA"] = tempfile.mkdtemp(prefix="gms-resume-")   # app.paths 보다 먼저 (크롬 프로필 폴더 위치)
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from app import chrome_proc  # noqa: E402
from app.config import Profile  # noqa: E402
from app.core.assist import AssistFlow, Stopped  # noqa: E402
from app.logging_setup import setup_logging  # noqa: E402
from app.paths import chrome_profile_dir  # noqa: E402
from app.runner import ReattachError, attach_existing, build_driver  # noqa: E402

setup_logging(1)
h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(Path(__file__).parent / "site"))
h.log_message = lambda *a, **k: None
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h)
threading.Thread(target=srv.serve_forever, daemon=True).start()
SITE = f"http://127.0.0.1:{srv.server_address[1]}/main.html?prodId=1&cap=IHALOT&capmode=submit&seatmode=zones"
NAME = "e2e-resume"
P = Profile(name=NAME, site=SITE, date_index=1, seat_watch_interval=0.5, test_click_reserve=True, captcha_later=True)
results = {}


class Logs(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, r):
        self.lines.append(r.getMessage())


class N:
    channels = ["fake"]

    def __init__(self, stop, stop_on):
        self.msgs, self.stop, self.stop_on = [], stop, stop_on

    def send(self, text, wait=False):
        self.msgs.append(text)
        print("NOTIFY:", text, flush=True)
        return []


def run(drv, resumed, until, timeout=40):
    """흐름을 돌리다가 로그에 until 이 나오면 중지 (런처 [중지]와 같음). 돌려줌: 단계 줄, 전체 로그."""
    stop = threading.Event()
    logs = Logs()
    for lg in ("core.assist", "core.ticketPage"):
        logging.getLogger(lg).addHandler(logs)

    def watch():
        t0 = time.time()
        while time.time() - t0 < timeout and not stop.is_set():
            if any(until in ln for ln in logs.lines):
                time.sleep(1.0)
                break
            time.sleep(0.2)
        stop.set()
    threading.Thread(target=watch, daemon=True).start()
    try:
        AssistFlow(drv, P, N(stop, ()), stop=stop, clock_check=False, resumed=resumed).run()
    except Stopped:
        pass
    for lg in ("core.assist", "core.ticketPage"):
        logging.getLogger(lg).removeHandler(logs)
    stages = [ln for ln in logs.lines if ln.startswith("[단계 ")]
    return stages, logs.lines


pdir = chrome_profile_dir(NAME)
try:
    # 1) 첫 실행 → 좌석 탐색에서 중지
    d1 = build_driver(NAME)
    st1, _ = run(d1, False, "[단계 6/8]")
    results["첫 실행: 좌석 탐색까지"] = "[단계 6/8] 좌석 탐색" in st1
    for hd in d1.window_handles:
        d1.switch_to.window(hd)
        if "main.html" in d1.current_url:
            d1.execute_script("window.__mark = 'kept'")     # 페이지를 다시 열면 사라지는 표시
            break
    pids = [r["pid"] for r in chrome_proc.find(pdir)]
    d1.service.stop()   # 실행기 프로세스가 끝난 것과 같음 (크롬은 남음)

    # 2) ① 예매창이 열린 채 이어서 시작 → 6부터
    d2 = attach_existing(NAME)
    same = d2 is not None and [r["pid"] for r in chrome_proc.find(pdir)] == pids
    st2, lg2 = run(d2, True, "[단계 6/8]")
    results["① 같은 크롬에 다시 연결"] = same
    results["① 예매창부터 → 바로 6(좌석 탐색), 1~5 없이"] = (st2 == ["[단계 6/8] 좌석 탐색"]
                                                    and any("예매창이 열려 있어 예매창 감시부터" in ln for ln in lg2))
    if not results["① 예매창부터 → 바로 6(좌석 탐색), 1~5 없이"]:
        print("STAGES ①:", st2)

    # 3) ② 사용자가 예매창을 닫고 이어서 시작 → 4부터 (공연 페이지 다시 열지 않음)
    main = None
    for hd in list(d2.window_handles):   # 창 순서는 정해져 있지 않다 → 주소로 예매창만 닫음
        d2.switch_to.window(hd)
        if "booking.html" in d2.current_url:
            d2.close()
        else:
            main = hd
    d2.switch_to.window(main)
    d2.service.stop()
    d3 = attach_existing(NAME)
    st3, lg3 = run(d3, True, "[단계 5/8]")
    kept = False
    for hd in d3.window_handles:
        d3.switch_to.window(hd)
        if "main.html" in d3.current_url:
            kept = d3.execute_script("return window.__mark") == "kept"
    i4 = st3.index("[단계 4/8] 날짜 선택·예매진입") if "[단계 4/8] 날짜 선택·예매진입" in st3 else -1
    results["② 예매창 닫고 → 페이지 그대로 4(날짜 선택·예매진입) → 5"] = (
        kept and i4 >= 0 and "[단계 5/8] 보안문자" in st3[i4:] and "[단계 3/8] 입장 대기열" not in st3
        and any("예매창이 없어 공연 페이지에서" in ln for ln in lg3) and any("공연 페이지가 열려 있어 다시 열지 않음" in ln for ln in lg3))
    if not results["② 예매창 닫고 → 페이지 그대로 4(날짜 선택·예매진입) → 5"]:
        print("STAGES ②:", st3, "kept:", kept)
    results["② 같은 크롬 (새로 안 뜸)"] = [r["pid"] for r in chrome_proc.find(pdir)] == pids
    d3.service.stop()

    # 4) 붙을 수 없는 남은 크롬 → 안내
    (pdir / "DevToolsActivePort").unlink()
    try:
        attach_existing(NAME)
        results["붙을 수 없으면 안내(ReattachError)"] = False
    except ReattachError as e:
        results["붙을 수 없으면 안내(ReattachError)"] = "[크롬 닫기]" in str(e)
finally:
    chrome_proc.close(pdir)
    results["정리: 크롬 닫힘"] = chrome_proc.find(pdir) == []

for k, v in results.items():
    print(("PASS " if v else "FAIL ") + k)
sys.exit(0 if results and all(results.values()) else 1)
