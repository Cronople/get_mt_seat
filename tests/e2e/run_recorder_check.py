"""tools/click_recorder.py 확인: 가짜 사전 노출 페이지에서 (시험용으로 직접) 오픈 전·후에 예매하기를 눌러 기록이 남는지."""
import functools, http.server, sys, threading, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from selenium.webdriver.common.by import By
from tools.click_recorder import Recorder, build, summarize

h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(Path(__file__).parent / "site"))
h.log_message = lambda *a, **k: None
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h)
threading.Thread(target=srv.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{srv.server_address[1]}/preopen.html?open=6000"
d = build(None, headless=True)
rec = Recorder(d, url)
d.get(url)


def pump(sec):
    end = time.time() + sec
    while time.time() < end:
        rec.poll()
        time.sleep(0.05)


try:
    pump(0.5)
    d.find_element(By.ID, "noticeAlert_layerpopup_close").click()   # 예매 안내 레이어 닫기 (실제 페이지처럼)
    pump(2.5)                                 # 사전 노출까지
    d.find_element(By.CSS_SELECTOR, "#box_list_date .item_date").click()   # 날짜 선택 (회차가 골라져야 예매하기가 동작 — 실제 페이지와 같게)
    pump(0.3)
    d.find_element(By.ID, "ticketReservation_Btn").click()   # 오픈 전 클릭 → 안내창
    pump(0.5)
    d.switch_to.alert.accept()                # 사용자가 안내창을 닫음
    open_at = d.execute_script("return window.openAt")
    pump(max(0.5, (open_at / 1000 - time.time()) + 0.3))
    d.find_element(By.ID, "ticketReservation_Btn").click()   # 오픈 뒤 클릭 → 예매창
    pump(1.5)
finally:
    d.quit()
lines = summarize(rec.events)
print("\n".join(lines))
kinds = {e[2] for e in rec.events}
alerts = [e[3] for e in rec.events if e[2] == "alert"]
ok = ({"click", "alert", "alert_closed", "window.open", "new_window", "layer", "layer_closed"} <= kinds and alerts == ["티켓 오픈 전입니다"]
      and any("booking.html" in str(e[3]) for e in rec.events if e[2] in ("new_window", "window_change"))
      and any(e[2] == "page_ready" and e[3].get("counterDt") for e in rec.events))
print("RESULT", "PASS" if ok else "FAIL", sorted(kinds))
sys.exit(0 if ok else 1)
