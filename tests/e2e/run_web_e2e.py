"""웹 런처 전체 흐름을 실제 크롬으로 조작해 확인한다 (수동 실행용).

    uv run python tests/e2e/run_web_e2e.py [스크린샷 폴더]

임시 데이터 폴더로 런처를 띄우고 → ＋로 프로필 생성 → 잘못된 주소 오류 표시 → 주소·날짜(둘째 날) 입력 → Ctrl+S 저장 →
[실행] 화면(방문 기록 안 늘어남) → 시작 → 단계 표시(프로필 목록·상태 카드)와 최신이 위인 로그 → 중지 →
좁은 화면 햄버거 서랍 → 설치·환경 화면 → [종료] → 탭이 닫힘. 단계마다 스크린샷을 남긴다.
"""
import functools
from selenium.webdriver import ActionChains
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
EXPECTED = 38
KAKAO = "e2e-kakao"   # 가짜 카카오 로그인 흐름 프로필 (런처 [카카오 인증 완료] 버튼 확인)

# 가짜 공연 사이트
h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(HERE / "site"))
h.log_message = lambda *a, **k: None
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h)
threading.Thread(target=srv.serve_forever, daemon=True).start()
SITE = f"http://127.0.0.1:{srv.server_address[1]}/main.html"

data = tempfile.mkdtemp(prefix="gms-e2e-")
os.environ["GMS_DATA"] = data   # 아래 app.paths 가 런처와 같은 폴더를 보도록 (크롬 닫기 확인)
sys.path.insert(0, str(ROOT))
from app.config import Profile, ProfileStore  # noqa: E402

env = {**os.environ, "GMS_DATA": data, "GMS_NO_BROWSER": "1", "GMS_CLOCK_DRYRUN": "1",   # 상시 맞추기: 시계는 안 바꿈
       "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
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


def lamp(name):
    """프로필 표시등 색 (2026-12-08: 음표 자리)."""
    return b.find_element(By.CSS_SELECTOR, f"[data-k='pi-{name}'] .ic").get_attribute("data-lamp")


def disabled(key):
    return b.find_element(By.CSS_SELECTOR, f"[data-k='{key}']").get_attribute("disabled") is not None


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

    # 프로필 0개 → 만들기 창이 저절로. 취소 버튼 없음, Esc·바깥 클릭으로 닫히지 않음 (2026-12-08)
    ask = wait.until(EC.visibility_of_element_located((By.CSS_SELECTOR, "input[data-k='ask']")))
    no_cancel = not b.find_elements(By.CSS_SELECTOR, "[data-k='dlg-cancel']")
    ask.send_keys(Keys.ESCAPE)
    time.sleep(0.5)
    b.execute_script("const bd = document.querySelector('.q-dialog__backdrop'); bd && bd.click()")
    time.sleep(0.6)
    still = ask.is_displayed()
    shot("web_first_profile.png")
    ask.send_keys(NAME)
    k("dlg-ok").click()
    results["프로필 0개 → 만들기 창(취소 불가)"] = no_cancel and still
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
    WebDriverWait(b, 10).until(lambda d: "4/8" in text_of(f"[data-k='pi-{NAME}']"))
    side = text_of(f"[data-k='pi-{NAME}']")
    log_lines = [r.text for r in b.find_elements(By.CSS_SELECTOR, "[data-k='log'] > .row")]
    first_open = next(i for i, t in enumerate(log_lines) if "예매 오픈!" in t)
    first_start = next(i for i, t in enumerate(log_lines) if "단계 1/8 · 접속" in t)
    steps = [e.text.split("\n")[0] for e in b.find_elements(By.CSS_SELECTOR, ".prog .ps b")]
    results["8단계 표시(목록·카드)"] = ("4/8 날짜 선택·예매진입" in side and "예매창이 열리길 기다리는 중" in text_of(".card")
                                  and steps == ["접속·로그인", "오픈 대기", "입장 대기열", "날짜 선택·예매진입", "보안문자",
                                                "좌석 탐색", "결제", "완료"])
    if not results["8단계 표시(목록·카드)"]:
        print("STEPS:", side, steps)
    results["로그 최신이 위"] = first_open < first_start
    # 표시등: 실행 중 초록, 선택된 프로필에서도 상태 글자 색이 남음, 실행 중 이름 변경·삭제 메뉴 꺼짐 (2026-12-08)
    s_color = b.find_element(By.CSS_SELECTOR, f"[data-k='pi-{NAME}'] .s").value_of_css_property("color")
    ActionChains(b).context_click(b.find_element(By.CSS_SELECTOR, f"[data-k='pi-{NAME}']")).perform()
    time.sleep(0.5)
    locked = [("disabled" in e.get_attribute("class")) for e in b.find_elements(By.CSS_SELECTOR, ".q-menu [data-k='menu-rename'], .q-menu [data-k='menu-delete']")]
    shot("web_running_menu.png")
    b.find_element(By.TAG_NAME, "body").send_keys(Keys.ESCAPE)
    time.sleep(0.3)
    results["표시등 초록·선택 항목 색 유지·실행 중 메뉴 잠금"] = (lamp(NAME) == "green" and "255, 255, 255" not in s_color
                                                     and locked == [True, True])
    if not results["표시등 초록·선택 항목 색 유지·실행 중 메뉴 잠금"]:
        print("LAMP:", lamp(NAME), s_color, locked)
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
    if not results["정상 종료 로그"]:
        print("STOP LOG:", lt[:1500])
    # 중지 뒤 크롬 창이 남아 있으면 프로필에 '중지 · 크롬 열림' + 빨간 표시등
    try:
        WebDriverWait(b, 10).until(lambda d: lamp(NAME) == "red" and "크롬 열림" in text_of(f"[data-k='pi-{NAME}']"))
        results["중지 후 크롬 열림 표시(빨강)"] = True
    except Exception:  # noqa: BLE001
        print("RED:", lamp(NAME), text_of(f"[data-k='pi-{NAME}']"))
        results["중지 후 크롬 열림 표시(빨강)"] = False
    # 로그 지우기 (화면만 — 파일은 그대로)
    k("log-clear").click()
    WebDriverWait(b, 5).until(lambda d: "아직 로그가 없습니다" in text_of("[data-k='log']"))
    results["로그 지우기"] = (Path(data, "logs", NAME, "run.log").stat().st_size > 0)
    time.sleep(0.6)
    shot("web_stopped.png")

    # 카카오 휴대폰 승인을 늦게 한 경우: 실행 화면에 [카카오 인증 완료]가 나타나고, 누르면 [확인]→[계속하기]→로그인 완료
    ProfileStore(Path(data) / "profiles", restrict=False).save(Profile(
        name=KAKAO, login_method="카카오", login_id="kakao-e2e", login_pw="pw", headless=True,   # 헤드리스 실행도 함께 확인
        site=f"http://127.0.0.1:{srv.server_address[1]}/ticket.melon.com/show.html"))
    b.refresh()   # 새 프로필을 목록에 (새로고침은 방문 기록을 늘리지 않음)
    ready()
    wait.until(EC.element_to_be_clickable((By.CSS_SELECTOR, f"[data-k='pi-{KAKAO}']")))
    b.find_element(By.CSS_SELECTOR, f"[data-k='pi-{KAKAO}']").click()
    time.sleep(1.0)
    k("run").click()
    k("dlg-yes").click()
    WebDriverWait(b, 60).until(lambda d: d.find_element(By.CSS_SELECTOR, "[data-k='kakao-ok']").is_displayed())
    card = text_of(".card")
    shot("web_kakao_confirm.png")
    k("kakao-ok").click()
    WebDriverWait(b, 30).until(lambda d: "로그인 완료" in text_of("[data-k='log']"))
    lt = text_of("[data-k='log']")
    hidden = not b.find_element(By.CSS_SELECTOR, "[data-k='kakao-ok']").is_displayed()
    results["카카오 인증 완료 버튼"] = ("카카오톡에서 로그인을 승인하세요" in card and "인증 완료' 받음" in lt
                                 and "[계속하기] 누름" in lt and hidden and "헤드리스로 실행" in lt)
    # 실행 중에 [크롬 닫기]: 확인 → 중지 → 이 프로필 크롬(헤드리스)만 닫힘, 다른 프로필 크롬은 남음 (2026-12-07)
    from app import chrome_proc
    from app.paths import chrome_profile_dir
    before = len(chrome_proc.find(chrome_profile_dir(KAKAO)))
    other_before = len(chrome_proc.find(chrome_profile_dir(NAME)))
    # 2026-12-08: [크롬 닫기]는 시작 버튼 왼쪽, 실행 중엔 비활성 → 중지 뒤 누르면 정상 종료 (그동안 [강제 종료]로 바뀜)
    cb = b.find_element(By.CSS_SELECTOR, "[data-k='close-chrome']")
    in_title = b.execute_script("return arguments[0].nextElementSibling === document.querySelector(\"[data-k='run']\")", cb)   # 9. [크롬 닫기] [시작] 순서
    off_while_run = cb.get_attribute("disabled") is not None
    k("run").click()   # 중지
    WebDriverWait(b, 20).until(lambda d: "중지됨" in text_of("[data-k='log']"))
    WebDriverWait(b, 5).until(lambda d: cb.get_attribute("disabled") is None)
    shot("web_close_chrome.png")
    cb.click()
    WebDriverWait(b, 5).until(lambda d: "강제 종료" in cb.text)
    became_force = True
    WebDriverWait(b, 40).until(lambda d: "크롬 닫음" in text_of("[data-k='log']"))
    lt = text_of("[data-k='log']")
    after = len(chrome_proc.find(chrome_profile_dir(KAKAO)))
    other_after = len(chrome_proc.find(chrome_profile_dir(NAME)))
    WebDriverWait(b, 5).until(lambda d: "크롬 닫기" in cb.text)
    try:
        WebDriverWait(b, 10).until(lambda d: lamp(KAKAO) == "gray")
        results["크롬 닫으면 회색 표시등"] = "크롬 열림" not in text_of(f"[data-k='pi-{KAKAO}']")
    except Exception:  # noqa: BLE001
        print("GRAY:", lamp(KAKAO))
        results["크롬 닫으면 회색 표시등"] = False
    results["크롬 닫기"] = (in_title and off_while_run and became_force and before == 1 and after == 0
                         and "정상 종료" in lt and other_after == other_before)
    if not results["크롬 닫기"]:
        print("CLOSE:", in_title, off_while_run, before, after, other_before, other_after, lt[:600])
    b.find_element(By.CSS_SELECTOR, f"[data-k='pi-{NAME}']").click()
    time.sleep(1.0)

    # 보안문자 입력 카드 (2026-12-08): 실행 화면에 보안문자 그림 → 틀린 글자 → 오답 문구 → 맞는 글자 → 통과
    CAP = "e2e-captcha"
    ProfileStore(Path(data) / "profiles", restrict=False).save(Profile(
        name=CAP, site=f"http://127.0.0.1:{srv.server_address[1]}/main.html?cap=IHALOT,IKCSWD&capmode=submit",
        test_click_reserve=True, date_index=1, headless=True))
    b.refresh()
    ready()
    wait.until(EC.element_to_be_clickable((By.CSS_SELECTOR, f"[data-k='pi-{CAP}']"))).click()
    time.sleep(1.0)
    k("view-run").click()
    k("run").click()
    k("dlg-yes").click()
    card = WebDriverWait(b, 60).until(EC.visibility_of_element_located((By.CSS_SELECTOR, "[data-k='captcha-card']")))
    img_ok = (b.find_element(By.CSS_SELECTOR, "[data-k='captcha-img'] img").get_attribute("src") or "").startswith("data:image")
    empty = inp("captcha-input").get_attribute("value") == ""      # 미리 채우지 않음
    inp("captcha-input").send_keys("ZZZZZZ", Keys.ENTER)
    WebDriverWait(b, 20).until(lambda d: "정확히 입력" in text_of("[data-k='captcha-err']"))
    shot("web_captcha_card.png")
    inp("captcha-input").send_keys("ihalot")
    k("captcha-send").click()
    try:
        WebDriverWait(b, 20).until(lambda d: "보안문자 통과 확인" in text_of("[data-k='log']"))
        WebDriverWait(b, 10).until(lambda d: not d.find_element(By.CSS_SELECTOR, "[data-k='captcha-card']").is_displayed())
        lt = text_of("[data-k='log']")
        results["보안문자 입력 카드(그림·오답·통과)"] = img_ok and empty and "런처에서 받은 보안문자(6자)" in lt
    except Exception:  # noqa: BLE001
        print("CAPLOG:", text_of("[data-k='log']")[:800])
        results["보안문자 입력 카드(그림·오답·통과)"] = False
    k("run").click()   # 중지
    WebDriverWait(b, 20).until(lambda d: "중지됨" in text_of("[data-k='log']"))
    b.find_element(By.CSS_SELECTOR, f"[data-k='pi-{NAME}']").click()
    time.sleep(1.0)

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

    # 회차 선택 (2026-12-07): 둘째 회차로 저장 → JSON time_index 1, 다시 자동 → null
    def saved_js():
        return Path(data, "profiles", f"{NAME}.json").read_text(encoding="utf-8")
    k("time_index").click()
    wait.until(EC.element_to_be_clickable((By.XPATH, "//div[contains(@class,'q-item')][.//span[text()='둘째 회차']]"))).click()
    time.sleep(0.4)
    b.execute_script("document.querySelector(\"[data-k='save']\").click()")
    t1 = WebDriverWait(b, 10).until(lambda d: '"time_index": 1' in saved_js())
    peek = text_of("body")
    k("time_index").click()
    wait.until(EC.element_to_be_clickable((By.XPATH, "//div[contains(@class,'q-item')][.//span[text()='자동 (1개일 때)']]"))).click()
    time.sleep(0.4)
    b.execute_script("document.querySelector(\"[data-k='save']\").click()")
    t2 = WebDriverWait(b, 10).until(lambda d: '"time_index": null' in saved_js())
    results["회차 선택 저장"] = bool(t1 and t2 and "둘째 회차" in peek)

    # 고급 > '테스트: 예매하기 자동 클릭' 스위치가 프로필에 저장되는지 (켜서 저장 → 확인 → 다시 꺼서 저장)
    def test_click_saved(v):
        js = Path(data, "profiles", f"{NAME}.json").read_text(encoding="utf-8")
        t = "true" if v else "false"
        return f'"test_click_reserve": {t}' in js and f'"headless": {t}' in js and f'"captcha_display": {t}' in js and f'"captcha_later": {t}' in js and f'"auto_seat": {t}' in js and f'"auto_next": {t}' in js and f'"pay_record": {t}' in js
    sw = b.find_element(By.CSS_SELECTOR, "[data-k='test_click_reserve']")
    sw_h = b.find_element(By.CSS_SELECTOR, "[data-k='headless']")
    sw_c = b.find_element(By.CSS_SELECTOR, "[data-k='captcha_display']")
    sw_l = b.find_element(By.CSS_SELECTOR, "[data-k='captcha_later']")
    sw_a = b.find_element(By.CSS_SELECTOR, "[data-k='auto_seat']")
    sw_n = b.find_element(By.CSS_SELECTOR, "[data-k='auto_next']")
    sw_r = b.find_element(By.CSS_SELECTOR, "[data-k='pay_record']")
    if not sw.is_displayed():
        b.find_element(By.CSS_SELECTOR, "[data-k='sec-고급'] .sec-h h2").click()
        WebDriverWait(b, 5).until(lambda d: sw.is_displayed())
    save_js = "document.querySelector(\"[data-k='save']\").click()"   # 위쪽 고정 막대에 가려질 수 있어 스크립트로
    sw.click()
    sw_h.click()
    sw_c.click()
    sw_l.click()
    sw_a.click()
    sw_n.click()
    sw_r.click()
    WebDriverWait(b, 5).until(lambda d: d.find_element(By.CSS_SELECTOR, "[data-k='save']").is_displayed())
    b.execute_script(save_js)
    on_ok = WebDriverWait(b, 10).until(lambda d: test_click_saved(True))
    b.execute_script("arguments[0].scrollIntoView({block:'center'})", sw_c)
    time.sleep(0.4)
    shot("web_captcha_display.png")
    sw.click()
    sw_h.click()
    sw_c.click()
    sw_l.click()
    sw_a.click()
    sw_n.click()
    sw_r.click()
    WebDriverWait(b, 5).until(lambda d: d.find_element(By.CSS_SELECTOR, "[data-k='save']").is_displayed())
    b.execute_script(save_js)
    off_ok = WebDriverWait(b, 10).until(lambda d: test_click_saved(False))
    results["테스트 자동 클릭·보안문자 표시·헤드리스 저장"] = bool(on_ok and off_ok)
    # 좌석 수 · 연석 (2026-12-08): 1석이면 연석 스위치 숨김, 2석이면 보임 → 켜서 저장
    adj_hidden_1 = not b.find_element(By.CSS_SELECTOR, "[data-k='adjacent']").is_displayed()
    b.execute_script("arguments[0].scrollIntoView({block:'center'})", b.find_element(By.CSS_SELECTOR, "[data-k='seat_count']"))
    k("seat_count").click()
    wait.until(EC.element_to_be_clickable((By.XPATH, "//div[contains(@class,'q-item')][.//span[text()='2석']]"))).click()
    WebDriverWait(b, 5).until(lambda d: d.find_element(By.CSS_SELECTOR, "[data-k='adjacent']").is_displayed())
    b.find_element(By.CSS_SELECTOR, "[data-k='adjacent']").click()
    time.sleep(0.4)
    b.execute_script(save_js)
    try:
        WebDriverWait(b, 10).until(lambda d: '"seat_count": 2' in saved_js() and '"adjacent": true' in saved_js())
        results["좌석 수·연석 저장"] = adj_hidden_1
    except Exception:  # noqa: BLE001
        results["좌석 수·연석 저장"] = False
    b.execute_script("arguments[0].scrollIntoView({block:'center'})", b.find_element(By.CSS_SELECTOR, "[data-k='seat_count']"))
    time.sleep(0.3)
    shot("web_seat_count.png")
    # 결제 수단 1·2순위 (2026-12-08)
    b.execute_script("document.querySelector(\"[data-k='sec-결제'] .sec-h h2\").click()")   # 위쪽 고정 막대에 가려질 수 있어
    b.execute_script("arguments[0].scrollIntoView({block:'center'})", b.find_element(By.CSS_SELECTOR, "[data-k='sec-결제']"))
    time.sleep(0.5)
    k("pay_method_1").click()
    wait.until(EC.element_to_be_clickable((By.XPATH, "//div[contains(@class,'q-item')][.//span[text()='카카오페이 카드']]"))).click()
    k("pay_method_2").click()
    wait.until(EC.element_to_be_clickable((By.XPATH, "//div[contains(@class,'q-item')][.//span[text()='무통장 입금']]"))).click()
    time.sleep(0.4)
    b.execute_script(save_js)
    try:
        WebDriverWait(b, 10).until(lambda d: '"pay_method_1": "카카오페이 카드"' in saved_js() and '"pay_method_2": "무통장 입금"' in saved_js())
        peek = b.execute_script("return document.querySelector(\"[data-k='sec-결제'] .peek\").textContent")
        results["결제 수단 1·2순위 저장"] = peek == "카카오페이 카드 → 무통장 입금"
        if not results["결제 수단 1·2순위 저장"]:
            print("PAY PEEK:", peek)
    except Exception:  # noqa: BLE001
        results["결제 수단 1·2순위 저장"] = False
    b.execute_script("arguments[0].scrollIntoView({block:'center'})", b.find_element(By.CSS_SELECTOR, "[data-k='sec-결제']"))
    time.sleep(0.3)
    shot("web_pay_methods.png")
    shot("web_date_custom.png")

    # 구역 탭: 구역명 + 3×3 선호 위치 → 목록에 추가 → 저장하면 프로필에 기록
    k("view-zones").click()
    zn = wait.until(EC.visibility_of_element_located((By.CSS_SELECTOR, "input[data-k='zone-name']")))
    # 좌석 등급 (2026-12-08): 날짜처럼 1~3등급 + 직접 입력
    def pick_grade(label):
        k("zone-grade").click()
        wait.until(EC.element_to_be_clickable((By.XPATH, f"//div[contains(@class,'q-item')][.//span[text()='{label}']]"))).click()
        time.sleep(0.3)
    pick_grade("2등급 (예: 일반석)")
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
    import json as _json
    def zones_of():
        try:  # 저장(임시 파일 → 교체) 중에 읽으면 실패할 수 있다
            return _json.loads(Path(data, "profiles", f"{NAME}.json").read_text(encoding="utf-8"))["zones"]
        except (OSError, ValueError):
            return None
    addb = b.find_element(By.CSS_SELECTOR, "[data-k='zone-add']")
    ar = b.execute_script("const r=arguments[0].getBoundingClientRect(), i=arguments[0].querySelector('.q-icon').getBoundingClientRect();"
                          "return [r.left, r.right, i.left]", addb)
    results["목록에 추가 버튼 오른쪽"] = ar[2] > (ar[0] + ar[1]) / 2
    k("zone-add").click()
    z1 = [{"grade": 1, "name": "R석 A구역", "start": 0, "toward": 4, "exclude": [8]}]
    WebDriverWait(b, 10).until(lambda d: zones_of() == z1)   # 2. 추가하면 바로 저장
    auto1 = disabled("zsave")
    pick_grade("직접 입력…")
    gc = inp("zone-grade-custom")
    gc.send_keys(MOD, "a")
    gc.send_keys("4")
    zn.send_keys("S석", Keys.ENTER)
    pick_grade("3등급 (예: 시야제한석)")
    k("cell-8").click()
    k("zone-add").click()      # 4. 구역명 비우고 추가 (구역 없는 예매창)
    wait.until(lambda d: len(d.find_elements(By.CSS_SELECTOR, "[data-k='zone-list'] .zitem")) == 3)
    shot("web_zones.png")
    want = z1 + [{"grade": 3, "name": "S석", "start": None, "toward": None, "exclude": []},
                 {"grade": 2, "name": "", "start": 8, "toward": None, "exclude": []}]
    badges = [e.text for e in b.find_elements(By.CSS_SELECTOR, "[data-k='zone-list'] .zgrade")]
    try:
        WebDriverWait(b, 10).until(lambda d: zones_of() == want)
        results["구역 추가 = 자동 저장"] = auto1 and badges == ["2등급", "4등급", "3등급"] and disabled("zsave")
        results["구역명 없이 추가"] = "구역 없음" in text_of("[data-k='zone-2']")
        if not results["구역 추가 = 자동 저장"]:
            print("zone badges:", badges, auto1)
    except Exception:  # noqa: BLE001
        print("zones in file:", zones_of())
        results["구역 추가 = 자동 저장"] = results["구역명 없이 추가"] = False
    # 3. 바꿨다가 되돌리면(아래로 → 위로) [저장]이 다시 꺼짐
    b.find_element(By.CSS_SELECTOR, "[data-k='zone-0'] [title='아래로']").click()
    WebDriverWait(b, 5).until(lambda d: not disabled("zsave"))
    b.find_element(By.CSS_SELECTOR, "[data-k='zone-1'] [title='위로']").click()
    try:
        WebDriverWait(b, 5).until(lambda d: disabled("zsave"))
        results["되돌리면 저장 꺼짐"] = True
    except Exception:  # noqa: BLE001
        results["되돌리면 저장 꺼짐"] = False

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

    # 프로필을 모두 삭제 → 만들기 창이 다시 (취소 불가) (2026-12-08)
    for n in (KAKAO, "e2e-captcha", NAME):
        ActionChains(b).context_click(b.find_element(By.CSS_SELECTOR, f"[data-k='pi-{n}']")).perform()
        WebDriverWait(b, 5).until(EC.visibility_of_element_located(
            (By.XPATH, "//div[contains(@class,'q-menu')]//*[normalize-space()='삭제…']"))).click()
        k("dlg-danger").click()
        time.sleep(0.8)
    ask = wait.until(EC.visibility_of_element_located((By.CSS_SELECTOR, "input[data-k='ask']")))
    no_cancel = not b.find_elements(By.CSS_SELECTOR, "[data-k='dlg-cancel']")
    ask.send_keys("e2e-again")
    k("dlg-ok").click()
    wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, "[data-k='pi-e2e-again']")))
    results["모두 삭제 → 만들기 창"] = no_cancel and Path(data, "profiles", "e2e-again.json").exists()

    # 설치·환경 (기록을 쌓지 않는 이동)
    b.find_element(By.XPATH, "//header//span[normalize-space()='설치·환경']").click()
    WebDriverWait(b, 60).until(EC.presence_of_element_located(
        (By.XPATH, "//*[contains(text(),'모든 항목이 정상') or contains(text(),'확인이 필요한 항목')]")))
    ready()
    results["설치 화면"] = "환경 점검" in b.page_source and b.execute_script("return history.length") == 1
    order = [e.text.strip() for e in b.find_elements(By.CSS_SELECTOR, "main .sec-h h2")]
    want_order = ["바로가기", "PC 시계 (멜론 서버 기준)", "이 컴퓨터", "패키지 업데이트", "환경 점검", "v1 설정 가져오기 (선택)"]
    results["설치 화면 순서"] = order == want_order
    if not results["설치 화면 순서"]:
        print("ORDER:", order)
    WebDriverWait(b, 20).until(lambda d: "확인 중" not in text_of("[data-k='shortcut-state']"))
    results["바로가기 상태 표시"] = text_of("[data-k='shortcut-state']").startswith(("현재 바로가기 없음", "있음"))
    # PC 시계 (멜론 서버 기준) 측정 표시 — [서버 시간에 맞추기]는 Windows 확인창이 떠서 여기서는 누르지 않음
    WebDriverWait(b, 40).until(lambda d: "측정 중" not in text_of("[data-k='clock-state']"))
    ct = text_of("[data-k='clock-state']")
    results["PC 시계 표시"] = ("서버" in ct and "오차" in ct) or "측정 실패" in ct
    print("CLOCK:", ct)
    # 상시 맞추기 (2026-12-08): 켜면 저장 + 도우미가 바로 측정, 간격 저장, 끄면 도우미 끝
    import json as _json
    from app import clock_sync as _cs
    def cset():
        return _cs.load_settings(data)
    b.execute_script("arguments[0].scrollIntoView({block:'center'})", b.find_element(By.CSS_SELECTOR, "[data-k='clock-auto']"))
    b.find_element(By.CSS_SELECTOR, "[data-k='clock-auto']").click()
    WebDriverWait(b, 10).until(lambda d: cset()["clock_auto"])
    WebDriverWait(b, 40).until(lambda d: "마지막" in text_of("[data-k='clock-agent']"))
    iv = inp("clock-interval")
    iv.send_keys(MOD, "a")
    iv.send_keys("3")
    WebDriverWait(b, 10).until(lambda d: cset()["clock_interval_min"] == 3)
    WebDriverWait(b, 10).until(lambda d: "3분마다" in text_of("[data-k='clock-agent']"))
    agent_pid = _cs.read_state(data).get("agent_pid")
    at = text_of("[data-k='clock-agent']")
    print("AGENT:", at)
    time.sleep(0.3)
    shot("web_clock_sync.png")
    results["상시 맞추기 켜기(바로 측정·간격 저장)"] = bool(agent_pid) and _cs.pid_alive(agent_pid) and "켜짐" in at
    b.find_element(By.CSS_SELECTOR, "[data-k='clock-auto']").click()
    WebDriverWait(b, 10).until(lambda d: not cset()["clock_auto"])
    try:
        WebDriverWait(b, 15).until(lambda d: not _cs.pid_alive(agent_pid))
        results["상시 맞추기 끄기(도우미 끝)"] = "꺼짐" in text_of("[data-k='clock-agent']")
    except Exception:  # noqa: BLE001
        results["상시 맞추기 끄기(도우미 끝)"] = False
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
