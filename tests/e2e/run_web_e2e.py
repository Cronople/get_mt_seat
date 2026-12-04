"""웹 런처 전체 흐름을 실제 크롬으로 조작해 확인한다 (수동 실행용).

    uv run python tests/e2e/run_web_e2e.py [스크린샷 폴더]

임시 데이터 폴더로 런처를 띄우고 → ＋로 프로필 생성 → 잘못된 주소 오류 표시 → 주소·날짜(둘째 날) 입력 → Ctrl+S 저장 →
[실행] 화면(방문 기록 안 늘어남) → 시작 → 단계 표시(프로필 목록·상태 카드)와 최신이 위인 로그 → 중지 →
좁은 화면 햄버거 서랍 → 설치·환경 화면 → [종료] → 탭이 닫힘. 단계마다 스크린샷을 남긴다.
"""
import functools
import http.server
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from selenium import webdriver
from selenium.common.exceptions import WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

HERE = Path(__file__).parent
ROOT = HERE.parents[1]
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp())
OUT.mkdir(parents=True, exist_ok=True)
NAME = "e2e-web"
MOD = Keys.COMMAND if sys.platform == "darwin" else Keys.CONTROL  # 전체 선택·저장 단축키
EXPECTED = 18

# 가짜 공연 사이트
h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(HERE / "site"))
h.log_message = lambda *a, **k: None
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h)
threading.Thread(target=srv.serve_forever, daemon=True).start()
SITE = f"http://127.0.0.1:{srv.server_address[1]}/main.html"

data = tempfile.mkdtemp(prefix="gms-e2e-")
env = {**os.environ, "GMS_DATA": data, "GMS_NO_BROWSER": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
server = subprocess.Popen([sys.executable, "-m", "app"], cwd=ROOT, env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT)
url = None
t0 = time.time()
while time.time() - t0 < 60:
    line = server.stdout.readline().decode("utf-8", "replace")
    m = re.search(r"LAUNCHER_URL=(\S+)", line)
    if m:
        url = m.group(1)
        break
assert url, "런처가 시작되지 않음"
threading.Thread(target=lambda: [None for _ in iter(server.stdout.readline, b"")], daemon=True).start()

opts = webdriver.ChromeOptions()
opts.add_argument("--headless=new")
opts.add_argument("--window-size=1280,900")
opts.add_argument("--lang=ko-KR")
b = webdriver.Chrome(options=opts)
wait = WebDriverWait(b, 20)
results = {}


def k(key):
    """data-k 로 표시한 요소."""
    return wait.until(EC.element_to_be_clickable((By.CSS_SELECTOR, f"[data-k='{key}']")))


def inp(key):
    return wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, f"input[data-k='{key}'], [data-k='{key}'] input")))


def text_of(css):
    return b.find_element(By.CSS_SELECTOR, css).text


def ready():
    """서버와 웹소켓이 연결될 때까지 (연결 전 클릭은 사라진다)."""
    WebDriverWait(b, 20).until(lambda d: d.execute_script("return !!(window.socket && window.socket.connected)"))


def shot(name):
    b.save_screenshot(str(OUT / name))


try:
    # 실제처럼 '새 탭에 런처 주소'로 연다 (webbrowser.open 과 같은 조건: 그 탭의 첫 기록이 런처 주소)
    first = b.current_window_handle
    b.execute_cdp_cmd("Target.createTarget", {"url": url})
    WebDriverWait(b, 10).until(lambda d: len(d.window_handles) == 2)
    b.switch_to.window(first)
    b.close()
    b.switch_to.window(b.window_handles[0])
    wait.until(EC.presence_of_element_located((By.XPATH, "//*[contains(text(),'프로필이 없습니다')]")))
    ready()
    results["토큰 진입"] = "gms_token" in {c["name"] for c in b.get_cookies()} and "token=" not in b.current_url

    # ＋ → 이름 입력 알림창
    k("new").click()
    wait.until(EC.visibility_of_element_located((By.CSS_SELECTOR, "input[data-k='ask']"))).send_keys(NAME)
    k("dlg-ok").click()
    wait.until(EC.text_to_be_present_in_element((By.CSS_SELECTOR, ".v-settings h1, .main h1"), NAME))
    edit_hidden_new = not b.find_element(By.CSS_SELECTOR, "[data-k='edit']").is_displayed()  # 새 프로필은 바로 편집 상태

    # 잘못된 주소 → 칸 아래 오류
    site = inp("site")
    site.send_keys("ticket.melon.com")
    k("save").click()
    wait.until(EC.presence_of_element_located((By.XPATH, "//*[contains(text(),'http(s):// 로 시작해야')]")))
    results["입력 오류 표시"] = True
    shot("web_validation.png")

    site.send_keys(MOD, "a")
    site.send_keys(SITE)
    # 날짜: 팝업에서 둘째 날
    k("date_index").click()
    wait.until(EC.element_to_be_clickable((By.XPATH, "//div[contains(@class,'q-item')][.//span[text()='둘째 날']]"))).click()
    # 로그인 방식: 고른 쪽만 색 (카카오 노랑 / 멜론 초록, 나머지 회색)
    seg = b.find_element(By.CSS_SELECTOR, "[data-k='login_method']")
    seg.find_element(By.XPATH, "./span[normalize-space()='카카오']").click()
    time.sleep(0.4)
    bg = lambda t: seg.find_element(By.XPATH, f"./span[normalize-space()='{t}']").value_of_css_property("background-color")
    kakao_ok = bg("카카오") == "rgba(254, 229, 0, 1)" and "0, 205, 60" not in bg("멜론")
    seg.find_element(By.XPATH, "./span[normalize-space()='멜론']").click()
    time.sleep(0.4)
    results["로그인 방식 색"] = kakao_ok and bg("멜론") == "rgba(0, 205, 60, 1)" and "254, 229" not in bg("카카오")
    site.send_keys(MOD, "s")  # Ctrl+S 저장
    wait.until(EC.presence_of_element_located((By.XPATH, f"//*[contains(text(),\"'{NAME}' 저장됨\")]")))
    saved = Path(data, "profiles", f"{NAME}.json").read_text(encoding="utf-8")
    results["저장(JSON)"] = SITE in saved and '"date_index": 1' in saved
    shot("web_settings.png")

    # 프로필 우클릭 메뉴: 스크롤바 없이 다 보임
    from selenium.webdriver import ActionChains
    ActionChains(b).context_click(b.find_element(By.CSS_SELECTOR, f"[data-k='pi-{NAME}']")).perform()
    menu = WebDriverWait(b, 5).until(EC.visibility_of_element_located((By.CSS_SELECTOR, ".q-menu")))
    time.sleep(0.4)
    sw = b.execute_script("const m=document.querySelector('.q-menu'); return [m.scrollWidth, m.clientWidth, m.scrollHeight, m.clientHeight]")
    shot("web_context_menu.png")
    results["우클릭 메뉴 스크롤 없음"] = sw[0] <= sw[1] and sw[2] <= sw[3] and "삭제" in menu.text
    b.find_element(By.TAG_NAME, "body").send_keys(Keys.ESCAPE)
    time.sleep(0.4)

    # 계정 [편집]: 누르면 사라지고, [저장]하면 다시 보임
    WebDriverWait(b, 5).until(lambda d: d.find_element(By.CSS_SELECTOR, "[data-k='edit']").is_displayed())
    k("edit").click()
    WebDriverWait(b, 5).until(lambda d: not d.find_element(By.CSS_SELECTOR, "[data-k='edit']").is_displayed())
    k("save").click()
    WebDriverWait(b, 5).until(lambda d: d.find_element(By.CSS_SELECTOR, "[data-k='edit']").is_displayed())
    results["편집 버튼(누르면 숨김·저장하면 다시)"] = edit_hidden_new

    # 저장 안 하고 이동 → 막고 저장 버튼 흔들기 + '저장하고 이동'
    b.find_element(By.CSS_SELECTOR, "[data-k='sec-고급'] .sec-h h2").click()
    inp("memo").send_keys("R석 A구역")
    k("view-run").click()
    WebDriverWait(b, 5).until(lambda d: d.find_element(By.CSS_SELECTOR, "[data-k='nudge']").is_displayed())
    blocked = (b.find_element(By.CSS_SELECTOR, "[data-k='save']").get_attribute("class").find("shake") >= 0
               and b.find_element(By.CSS_SELECTOR, "input[data-k='memo']").is_displayed())
    time.sleep(0.8)  # 맨 위로 스크롤되는 동안
    shot("web_nudge.png")
    k("nudge").click()
    wait.until(EC.visibility_of_element_located((By.CSS_SELECTOR, "[data-k='run']")))
    saved = Path(data, "profiles", f"{NAME}.json").read_text(encoding="utf-8")
    results["저장 안 하고 이동 막기"] = blocked and "R석 A구역" in saved

    # 실행 화면으로 (기록이 쌓이면 종료 때 탭을 못 닫으므로 확인)
    k("view-run").click()
    wait.until(EC.visibility_of_element_located((By.CSS_SELECTOR, "[data-k='run']")))
    hist = b.execute_script("return history.length")
    print("history.length:", hist)
    results["화면 전환(기록 1개)"] = hist == 1 and "view=run" in b.current_url
    k("run").click()
    k("dlg-yes").click()  # 알림 채널 없음 확인 → 시작
    WebDriverWait(b, 60).until(lambda d: "예매 오픈!" in text_of("[data-k='log']"))
    WebDriverWait(b, 10).until(lambda d: "직접 할 차례" in text_of(".card"))
    side = text_of(f"[data-k='pi-{NAME}']")
    log_lines = [r.text for r in b.find_elements(By.CSS_SELECTOR, "[data-k='log'] > .row")]
    first_open = next(i for i, t in enumerate(log_lines) if "예매 오픈!" in t)
    first_start = next(i for i, t in enumerate(log_lines) if "단계 1/5 · 접속" in t)
    results["단계 표시(목록·카드)"] = "4/5" in side and "직접" in side and "크롬에서 예매하기를 누르세요" in text_of(".card")
    results["로그 최신이 위"] = first_open < first_start
    shot("web_running.png")
    b.execute_cdp_cmd("Emulation.setDeviceMetricsOverride", {"width": 390, "height": 844, "deviceScaleFactor": 1, "mobile": True})
    time.sleep(0.6)
    shot("web_running_390.png")
    b.execute_cdp_cmd("Emulation.clearDeviceMetricsOverride", {})
    time.sleep(0.4)

    k("run").click()  # 중지
    WebDriverWait(b, 15).until(lambda d: "중지됨" in text_of("[data-k='log']"))
    lt = text_of("[data-k='log']")
    results["정상 종료 로그"] = "중지 요청을 받았습니다" in lt and "강제 종료" not in lt
    time.sleep(0.6)
    shot("web_stopped.png")

    # 날짜 직접 입력 (넷째 날부터)
    k("view-settings").click()
    k("date_index").click()
    wait.until(EC.element_to_be_clickable((By.XPATH, "//div[contains(@class,'q-item')][.//span[text()='직접 입력…']]"))).click()
    dc = WebDriverWait(b, 5).until(EC.visibility_of_element_located((By.CSS_SELECTOR, "input[data-k='date_custom']")))
    dc.send_keys(MOD, "a")
    dc.send_keys("5")
    time.sleep(0.6)
    dc.send_keys(MOD, "s")  # Ctrl+S 저장
    wait.until(lambda d: '"date_index": 4' in Path(data, "profiles", f"{NAME}.json").read_text(encoding="utf-8"))
    results["날짜 직접 입력"] = True
    shot("web_date_custom.png")

    # 구역 탭: 구역명 + 3×3 선호 위치 → 목록에 추가 → 저장하면 프로필에 기록
    k("view-zones").click()
    zn = wait.until(EC.visibility_of_element_located((By.CSS_SELECTOR, "input[data-k='zone-name']")))
    zn.send_keys("R석 A구역")
    k("cell-0").click()  # 시작 칸 (좌상단, 하늘색)
    k("cell-4").click()  # 방향 칸 (가운데, 남색 ↘)
    WebDriverWait(b, 5).until(lambda d: d.find_element(By.CSS_SELECTOR, "[data-k='cell-4']").text == "↘")
    from selenium.webdriver import ActionChains
    ActionChains(b).context_click(b.find_element(By.CSS_SELECTOR, "[data-k='cell-8']")).perform()  # 우클릭 = 제외 칸
    WebDriverWait(b, 5).until(lambda d: "excl" in d.find_element(By.CSS_SELECTOR, "[data-k='cell-8']").get_attribute("class"))
    pick_ok = ("start" in b.find_element(By.CSS_SELECTOR, "[data-k='cell-0']").get_attribute("class")
               and "toward" in b.find_element(By.CSS_SELECTOR, "[data-k='cell-4']").get_attribute("class"))
    # 'i'에 올리면 10×10 미리보기: (0,0) → (1,1) → (2,2) … 순서로 켜지고 지나온 칸은 past
    from selenium.webdriver import ActionChains
    ActionChains(b).move_to_element(b.find_element(By.CSS_SELECTOR, "[data-k='zone-info']")).perform()
    WebDriverWait(b, 5).until(lambda d: d.find_elements(By.CSS_SELECTOR, ".demo10 span.past"))
    time.sleep(0.5)
    demo = b.find_elements(By.CSS_SELECTOR, ".demo10 span")
    cls = [demo[i].get_attribute("class") for i in (0, 11, 22, 1, 10)]
    shot("web_zone_demo.png")
    n_excl = len(b.find_elements(By.CSS_SELECTOR, ".demo10 span.excl"))  # 우하단 3×3 = 3×3 좌석 9칸
    results["구역 시작·방향·설명"] = pick_ok and cls[0] == "past" and cls[1] in ("past", "now") and n_excl == 9
    ActionChains(b).move_by_offset(0, 300).perform()
    k("zone-add").click()
    zn.send_keys("S석", Keys.ENTER)
    wait.until(lambda d: len(d.find_elements(By.CSS_SELECTOR, "[data-k='zone-list'] .zitem")) == 2)
    shot("web_zones.png")
    k("zsave").click()
    import json as _json
    want = [{"name": "R석 A구역", "start": 0, "toward": 4, "exclude": [8]},
            {"name": "S석", "start": None, "toward": None, "exclude": []}]
    def zones_of():
        try:  # 저장(임시 파일 → 교체) 중에 읽으면 실패할 수 있다
            return _json.loads(Path(data, "profiles", f"{NAME}.json").read_text(encoding="utf-8"))["zones"]
        except (OSError, ValueError):
            return None
    try:
        WebDriverWait(b, 10).until(lambda d: zones_of() == want)
        results["구역 저장"] = True
    except Exception:  # noqa: BLE001
        print("zones in file:", zones_of())
        results["구역 저장"] = False

    # 좁은 화면: 햄버거로 프로필 서랍
    b.execute_cdp_cmd("Emulation.setDeviceMetricsOverride", {"width": 390, "height": 844, "deviceScaleFactor": 1, "mobile": True})
    time.sleep(0.5)
    b.find_element(By.CSS_SELECTOR, ".mnav .burger").click()
    time.sleep(0.5)
    x = b.execute_script("return document.querySelector('.side').getBoundingClientRect().x")
    results["햄버거 서랍"] = abs(x) < 2 and "drawer-open" in b.find_element(By.TAG_NAME, "body").get_attribute("class")
    shot("web_drawer_390.png")
    b.execute_script("document.querySelector('.scrim').click()")  # 서랍 바깥(어두운 부분) 누르기
    time.sleep(0.4)
    results["햄버거 서랍"] = results["햄버거 서랍"] and "drawer-open" not in b.find_element(By.TAG_NAME, "body").get_attribute("class")
    b.execute_cdp_cmd("Emulation.clearDeviceMetricsOverride", {})

    # 설치·환경 (기록을 쌓지 않는 이동)
    b.find_element(By.XPATH, "//header//span[normalize-space()='설치·환경']").click()
    WebDriverWait(b, 60).until(EC.presence_of_element_located(
        (By.XPATH, "//*[contains(text(),'모든 항목이 정상') or contains(text(),'확인이 필요한 항목')]")))
    ready()
    results["설치 화면"] = "환경 점검" in b.page_source and b.execute_script("return history.length") == 1
    WebDriverWait(b, 20).until(lambda d: "확인 중" not in text_of("[data-k='shortcut-state']"))
    results["바로가기 상태 표시"] = text_of("[data-k='shortcut-state']").startswith(("현재 바로가기 없음", "있음"))
    shot("web_setup.png")

    # 종료 → 탭이 닫힘
    b.find_element(By.CSS_SELECTOR, ".bar .iconbtn").click()
    k("dlg-danger").click()
    closed = False
    end = time.time() + 10
    while time.time() < end:
        try:
            if not b.window_handles:
                closed = True
                break
        except WebDriverException:
            closed = True  # 마지막 창이 닫히면 세션도 끝난다
            break
        time.sleep(0.2)
    results["종료 시 탭 닫힘"] = closed and server.wait(15) is not None
except Exception:
    try:
        shot("web_FAIL.png")
        print("FAIL JSON:", Path(data, "profiles", f"{NAME}.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        pass
    raise
finally:
    try:
        b.quit()
    except WebDriverException:
        pass
    if server.poll() is None:
        server.terminate()
        try:
            server.wait(10)
        except subprocess.TimeoutExpired:
            server.kill()
    # 실행기가 띄운 크롬(임시 데이터 폴더의 프로필) 정리
    if sys.platform == "win32":
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        f"Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" | Where-Object {{ $_.CommandLine -like '*{Path(data).name}*' }} | "
                        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"],
                       capture_output=True)

for key, v in results.items():
    print(("PASS " if v else "FAIL ") + key)
print("screenshots:", OUT)
sys.exit(0 if results and all(results.values()) and len(results) == EXPECTED else 1)
