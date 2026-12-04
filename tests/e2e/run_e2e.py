"""실제 크롬으로 가짜 공연 페이지를 열어 보조 흐름 전체를 확인한다 (수동 실행용).

    uv run python tests/e2e/run_e2e.py

사용자의 '예매하기' 클릭은 하네스가 대신한다(알림을 받은 뒤 selenium으로 클릭). 프로그램 자신은 누르지 않는다.
"""
import logging, sys, tempfile, threading, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from app.config import Profile
from app.core.assist import AssistFlow, Stopped
from app.logging_setup import setup_logging

setup_logging(1)
import functools, http.server
_handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(Path(__file__).parent / "site"))
_handler.log_message = lambda *a, **k: None
_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _handler)
threading.Thread(target=_srv.serve_forever, daemon=True).start()
site = f"http://127.0.0.1:{_srv.server_address[1]}/main.html"
opts = Options()
opts.add_argument(f"user-data-dir={tempfile.mkdtemp()}")
drv = webdriver.Chrome(options=opts)
stop = threading.Event()
msgs, user_clicks = [], []


class Harness:
    channels = ["fake"]

    def send(self, text, wait=False):
        msgs.append(text)
        print("NOTIFY:", text, flush=True)
        if "예매 오픈!" in text:  # 사용자가 알림을 보고 예매하기를 누름
            user_clicks.append("ticketReservation_Btn")
            drv.find_element(By.ID, "ticketReservation_Btn").click()
        if "좌석" in text:
            stop.set()
        return []


p = Profile(name="e2e", site=site, date_index=1, seat_watch_interval=0.5)
t0 = time.time()
try:
    AssistFlow(drv, p, Harness(), stop=stop).run()
except Stopped as e:
    print("STOPPED:", e)
drv.switch_to.window(drv.window_handles[0])
picked = drv.execute_script("return window.picked")
drv.quit()
ok = (len(msgs) == 4 and "준비 완료" in msgs[0] and "2번째 날짜 선택 완료" in msgs[1]
      and "보안문자" in msgs[2] and "좌석 2석" in msgs[3] and picked == 1)
print(f"RESULT {'PASS' if ok else 'FAIL'} picked_date={picked} elapsed={time.time()-t0:.1f}s msgs={len(msgs)}")
sys.exit(0 if ok else 1)
