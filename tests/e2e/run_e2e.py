"""실제 크롬으로 가짜 공연 페이지를 열어 보조 흐름 전체를 확인한다 (수동 실행용).

    uv run python tests/e2e/run_e2e.py            # 전체
    uv run python tests/e2e/run_e2e.py 대기열      # 이름에 '대기열'이 들어간 시나리오만

사용자의 행동(예매하기 클릭, 안내창 확인, 예매창 닫기)은 하네스가 알림을 받고 대신한다. 프로그램 자신은 누르지 않는다.
크롬 설정은 제품 것(app.runner.chrome_options)을 그대로 쓴다. E2E_PROMPT=default 로 하면 예전 설정(안내창 자동 닫힘)으로 돈다.
가상 케이스 (2026-12-07: 인기 공연은 대기열이 30분가량 이어질 수 있음) — 페이지 옵션은 site/preopen.html 주석.
"""
import logging, os, re, sys, tempfile, threading, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from selenium import webdriver
from selenium.webdriver.common.by import By
from app.config import Profile
from app.core import assist
from app.core.assist import AssistFlow, Stopped
from app.logging_setup import setup_logging
from app.runner import chrome_options

setup_logging(1)
import functools, http.server
_handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(Path(__file__).parent / "site"))
_handler.log_message = lambda *a, **k: None
_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _handler)
threading.Thread(target=_srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{_srv.server_address[1]}"
assist.QUEUE_STALL_SEC = 4   # 시험용으로 짧게 (실제 60초)


class Logs(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, r):
        self.lines.append(r.getMessage())


def click(drv):
    drv.switch_to.window(drv.window_handles[0])
    drv.find_element(By.ID, "ticketReservation_Btn").click()


def later(sec, fn):
    threading.Timer(sec, fn).start()


def time_check(d, want):
    """회차 지정 확인: 안내창 0번, 둘째 날, 원하는 회차로 예매."""
    b, day, tm = d.execute_script("return [window.blocked, window.bookedDay, window.bookedTime]")
    probs = [] if (b or 0) == 0 else [f"안내창 {b}번 (0이어야 함)"]
    probs += [] if day == "20270102" else [f"다른 날짜로 예매: {day}"]
    probs += [] if (tm or "").startswith(want) else [f"회차 {tm} (기대 {want})"]
    return probs


def pick_time_user(text, drv, ctx):
    """'예매 오픈!'(자동 클릭 안 함) 알림을 보고 첫째 회차를 직접 고른 뒤 예매하기."""
    if "예매 오픈!" in text:
        drv.find_element(By.CSS_SELECTOR, "#list_time .item_time button").click()
        drv.find_element(By.ID, "ticketReservation_Btn").click()


def cap_check(d, lg, on):
    """[테스트] 보안문자 표시: 입력칸은 비어 있어야 함(입력·제출 안 함). OFF 면 OCR 모듈이 아예 안 올라와야 함."""
    probs = []
    for h in d.window_handles:
        d.switch_to.window(h)
        if d.find_elements(By.ID, "label-for-captcha"):
            v = d.execute_script("return document.getElementById('label-for-captcha').value")
            if v:
                probs.append(f"보안문자 입력칸에 값이 들어감 '{v}'")
    d.switch_to.window(d.window_handles[0])
    shown = [ln for ln in lg.lines if "보안문자 표시:" in ln]
    if not on:
        if shown:
            probs.append(f"OFF 인데 표시됨 {shown}")
        if any(m.endswith("recognize_word") or m == "onnxruntime" for m in sys.modules):
            probs.append("OFF 인데 OCR 모듈이 올라옴")
    return probs


def cap_retry_check(d, lg):
    """오답 1번 → 프로그램이 새로고침 1번 → 새 이미지 표시. 제출은 사용자(가짜 페이지)만 2번."""
    probs = []
    for h in d.window_handles:
        d.switch_to.window(h)
        if d.find_elements(By.ID, "btnReload"):
            r, n = d.execute_script("return [window.capReloads, window.capSubmits]")
            if r != 1:
                probs.append(f"새로고침 {r}번 (1이어야 함)")
            if n != 2:
                probs.append(f"제출 {n}번 (사용자 2번이어야 함)")
    d.switch_to.window(d.window_handles[0])
    order = [ln for ln in lg.lines if ("보안문자 표시:" in ln and "모델 준비" not in ln) or "오답 문구" in ln]
    if not (len(order) >= 3 and "IHALOT" in order[0] and "오답 문구" in order[1] and "IKCSWD" in order[2]):
        probs.append(f"로그 순서 다름 {order}")
    return probs


def seat_test_check(d, lg):
    """[테스트] 보안문자 나중에 입력: 보안문자는 채우지도 제출하지도 않고, [좌석 선택 완료]는 누르지 않는다."""
    probs = []
    for h in d.window_handles:
        d.switch_to.window(h)
        if d.find_elements(By.ID, "btn_later"):
            v, subs, later = d.execute_script("return [document.getElementById('label-for-captcha').value, "
                                              "window.capSubmits, window.laterClicks]")
            if v or subs:
                probs.append(f"보안문자 입력칸 '{v}' · 제출 {subs}번 (둘 다 없어야 함)")
            if later != 1:
                probs.append(f"'나중에 입력' {later}번 (1이어야 함)")
            d.switch_to.frame("oneStopFrame")
            nc, pk = d.execute_script("return [window.nextClicks, window.picked]")
            d.switch_to.default_content()
            if nc:
                probs.append(f"[좌석 선택 완료] {nc}번 눌림 (0이어야 함)")
            if pk != 1:
                probs.append(f"사용자 좌석 선택 {pk} (가짜 사용자 1석)")
    d.switch_to.window(d.window_handles[0])
    return probs


def auto_seat_check(d, lg):
    """[테스트] 구역·좌석 자동: 빈 구역(2층 D) 건너뜀 → 2층 C 에서 선호 위치(뒤쪽 오른쪽) 좌석부터 → 이선좌 안내 → 다음 좌석.
    보안문자는 채우지·제출하지 않고, [좌석 선택 완료]는 누르지 않는다."""
    probs = []
    for h in d.window_handles:
        d.switch_to.window(h)
        if d.find_elements(By.ID, "btn_later"):
            v, subs = d.execute_script("return [document.getElementById('label-for-captcha').value, window.capSubmits]")
            if v or subs:
                probs.append(f"보안문자 입력칸 '{v}' · 제출 {subs}번")
            d.switch_to.frame("oneStopFrame")
            nc, pk, clicks = d.execute_script("return [window.nextClicks, window.picked, window.seatClicks]")
            d.switch_to.default_content()
            if nc:
                probs.append(f"[좌석 선택 완료] {nc}번 눌림 (0이어야 함)")
            # 2층 C: 60석 중 뒤쪽 22석 선택 가능, 15열 × 4줄. 뒤쪽 오른쪽 끝 = 좌석 59 → rect 60 (0번은 배경)
            if pk != 1 or len(clicks) != 2 or clicks[0] != 60:
                probs.append(f"좌석 클릭 {clicks} · 선택 {pk} (기대: 60 먼저(이선좌) → 다음 좌석, 1석)")
    d.switch_to.window(d.window_handles[0])
    return probs


def pick_check(first, n_clicks=1):
    """[테스트] 구역 자동: 처음 누른 좌석이 rect first, 누른 횟수 n_clicks, 1석 선택, [좌석 선택 완료] 0번, 보안문자 입력 없음."""
    def check(d, lg):
        probs = []
        for h in d.window_handles:
            d.switch_to.window(h)
            if d.find_elements(By.ID, "btn_later"):
                v, subs = d.execute_script("return [document.getElementById('label-for-captcha').value, window.capSubmits]")
                if v or subs:
                    probs.append(f"보안문자 입력칸 '{v}' · 제출 {subs}번")
                d.switch_to.frame("oneStopFrame")
                nc, pk, clicks = d.execute_script("return [window.nextClicks, window.picked, window.seatClicks]")
                d.switch_to.default_content()
                if nc:
                    probs.append(f"[좌석 선택 완료] {nc}번 눌림 (0이어야 함)")
                if pk != 1 or len(clicks) != n_clicks or clicks[0] != first:
                    probs.append(f"좌석 클릭 {clicks} · 선택 {pk} (기대: {first} 먼저, {n_clicks}번, 1석)")
        d.switch_to.window(d.window_handles[0])
        return probs
    return check


PAY_SHOTS = tempfile.mkdtemp(prefix="gms-pay-")


def pay_check(d, lg):
    """좌석 선택 완료는 1번만, 보안문자는 입력·제출 안 함, 결제 화면(스크린샷·HTML) 저장."""
    probs = []
    for h in d.window_handles:
        d.switch_to.window(h)
        if d.find_elements(By.ID, "btn_later"):
            v, subs = d.execute_script("return [document.getElementById('label-for-captcha').value, window.capSubmits]")
            if v or subs:
                probs.append(f"보안문자 입력칸 '{v}' · 제출 {subs}번")
            d.switch_to.frame("oneStopFrame")
            nc = d.execute_script("return window.nextClicks")
            d.switch_to.default_content()
            if nc != 1:
                probs.append(f"[좌석 선택 완료] {nc}번 (1번이어야 함)")
    d.switch_to.window(d.window_handles[0])
    pngs = list(Path(PAY_SHOTS).glob("pay-*.png"))
    htmls = list(Path(PAY_SHOTS).glob("pay-*.html"))
    if not (pngs and htmls and "가격/할인 선택" in htmls[0].read_text(encoding="utf-8")):
        probs.append(f"결제 화면 저장 없음 {pngs} {htmls}")
    # 결제 화면 기록: 화면이 바뀔 때마다 png·html·json, json 에는 그 사이 클릭 (좌석 선택 완료 등)
    import json as _j
    recs = sorted(Path(PAY_SHOTS, "pay_record").glob("*.json"))
    evs = [e for r in recs for e in _j.loads(r.read_text(encoding="utf-8"))["events_before"]]
    if len(recs) < 3 or not any("nextTicketSelection" in str(e) for e in evs)             or not any("가격/할인 선택" in Path(str(r)[:-5] + ".html").read_text(encoding="utf-8") for r in recs):
        probs.append(f"결제 화면 기록 부족 {[r.name for r in recs]} {evs[:5]}")
    return probs


def paystate_check(want: dict, next_clicks: int = 1):
    """결제 자동 진행: 가짜 stepDelvy 가 남긴 top.gmsPay 와 [좌석 선택 완료] 횟수, 보안문자 입력 안 함."""
    def check(d, lg):
        probs = []
        for h in d.window_handles:
            d.switch_to.window(h)
            if d.find_elements(By.ID, "btn_later"):
                v, subs = d.execute_script("return [document.getElementById('label-for-captcha').value, window.capSubmits]")
                if v or subs:
                    probs.append(f"보안문자 입력칸 '{v}' · 제출 {subs}번")
                st = d.execute_script("return window.gmsPay || {}")

                for k, v in want.items():
                    if st.get(k) != v:
                        probs.append(f"결제 화면 {k}={st.get(k)!r} (기대 {v!r})")
        d.switch_to.window(d.window_handles[0])
        n = sum(1 for ln in lg.lines if "[좌석 선택 완료] 자동 클릭" in ln)
        if n != next_clicks:
            probs.append(f"[좌석 선택 완료] 자동 클릭 {n}번 (기대 {next_clicks})")
        return probs
    return check


def scenario(name, page, watch="즉시", user=None, expect_msgs=None, expect_logs=(), attempts=None, profile_kw=None, bg=None, check=None, max_lag_ms=1500,
             flow_kw=None, stop_on=("좌석",)):
    """user(text, drv, ctx): 알림을 받은 사용자의 행동 (기본: '예매 오픈!'에 예매하기 클릭, 좌석 알림에 종료)."""
    site = f"{BASE}/{page}"
    opts = chrome_options(tempfile.mkdtemp())
    if os.environ.get("E2E_PROMPT") == "default":
        opts.set_capability("unhandledPromptBehavior", "dismiss and notify")
    drv = webdriver.Chrome(options=opts)
    stop = threading.Event()
    msgs, info, ctx = [], {}, {"stop": stop}
    logs = Logs()
    logging.getLogger("core.assist").addHandler(logs)
    logging.getLogger("core.ticketPage").addHandler(logs)
    if bg:   # 알림과 무관하게 화면을 보고 움직이는 사용자 (예: 카카오 휴대폰 승인 후 런처 버튼)
        threading.Thread(target=bg, args=(drv, ctx, logs), daemon=True).start()

    class Harness:
        channels = ["fake"]

        def send(self, text, wait=False):
            msgs.append(text)
            print("NOTIFY:", text, flush=True)
            if "예매 오픈!" in text:
                info["open_lag_ms"] = drv.execute_script("return window.openAt ? Date.now() - window.openAt : null")
                info["picked_before_open"] = drv.execute_script("return window.picked")
            if user:
                user(text, drv, ctx)
            elif "예매 오픈!" in text:   # 사용자가 알림을 보고 예매하기를 누름
                drv.find_element(By.ID, "ticketReservation_Btn").click()
            if any(s in text for s in stop_on):
                stop.set()
            return []

    p = Profile(name="e2e", site=site, date_index=1, seat_watch_interval=0.5, open_watch=watch, **(profile_kw or {}))
    t0 = time.time()
    err = None
    try:
        AssistFlow(drv, p, Harness(), stop=stop, clock_check=False, **(flow_kw or {})).run()
    except Stopped as e:
        print("STOPPED:", e)
    except Exception as e:  # noqa: BLE001 — 흐름이 오류로 멈춤 = 실패
        err = f"{e.__class__.__name__}: {str(e)[:120]}"
        print("ERROR:", err)
        import traceback; traceback.print_exc()
    logging.getLogger("core.assist").removeHandler(logs)
    logging.getLogger("core.ticketPage").removeHandler(logs)
    try:
        drv.switch_to.alert.accept()
    except Exception:  # noqa: BLE001
        pass
    drv.switch_to.window(drv.window_handles[0])
    picked = drv.execute_script("return window.picked")
    n_att = drv.execute_script("return window.attempts")
    extra_probs = check(drv, logs) if check else []
    drv.quit()
    exp = expect_msgs or ["준비 완료", "2번째 날짜 선택 완료", "보안문자", "좌석 2석"]
    probs = []
    if err:
        probs.append("흐름 오류 " + err)
    if len(msgs) != len(exp) or not all(e in m for e, m in zip(exp, msgs)):
        probs.append(f"알림 순서 다름 {msgs}")
    if picked != 1:
        probs.append(f"날짜 선택 {picked}")
    if page.startswith("preopen") and not (info.get("picked_before_open") == 1 and info.get("open_lag_ms") is not None
                                           and 0 <= info["open_lag_ms"] < max_lag_ms):
        probs.append(f"오픈 알림 지연·사전 선택 {info}")
    for want in expect_logs:
        # re: 로 시작하면 정규식 (Windows 시계 해상도 ~16ms 때문에 '0ms' 정확 일치가 가끔 16ms 로 흔들림 — 2026-12-08)
        hit = (lambda ln: re.search(want[3:], ln)) if want.startswith("re:") else (lambda ln: want in ln)
        if not any(hit(ln) for ln in logs.lines):
            probs.append(f"로그 없음 '{want}'")
    probs += extra_probs
    if attempts is not None and n_att != attempts:
        probs.append(f"예매하기 시도 {n_att}회 (기대 {attempts})")
    ok = not probs
    print(f"RESULT {'PASS' if ok else 'FAIL'} [{name}] {page} {watch} open_lag_ms={info.get('open_lag_ms')} "
          f"elapsed={time.time()-t0:.1f}s msgs={len(msgs)}" + ("" if ok else " — " + " / ".join(probs)), flush=True)
    return ok


# ---------- 가상 사용자 행동 ----------
def early_click_user(text, drv, ctx):
    """PC 시계가 빨라 오픈 전에 예매하기를 누름 → '오픈 전' 안내창 (프로그램이 확인을 누름) → 오픈 알림에 다시 누름."""
    if "준비 완료" in text:
        def go():
            for _ in range(100):   # 사전 노출(버튼 등장)까지
                try:
                    if drv.execute_script("return !!window.preexposedAt"):
                        break
                except Exception:  # noqa: BLE001
                    pass
                time.sleep(0.1)
            drv.execute_script("setTimeout(() => document.getElementById('ticketReservation_Btn').click(), 0)")   # 사용자 클릭 (안내창이 스크립트 응답을 막지 않게)
            ctx["early"] = time.time()
        threading.Thread(target=go, daemon=True).start()
    if "예매 오픈!" in text:
        drv.find_element(By.ID, "ticketReservation_Btn").click()


def retry_user(text, drv, ctx):
    """사이트가 '잠시 후 다시 시도' 안내창을 띄웠을 때만(프로그램이 확인을 눌러 닫고 알림) 사용자가 판단해 다시 누름.
    창이 늦게 열리는 경우엔 다시 누르지 않는다 (다시 누르면 대기열이 처음부터)."""
    if "예매 오픈!" in text:
        drv.find_element(By.ID, "ticketReservation_Btn").click()
    if "사이트 안내창" in text and "다시 시도" in text:
        ctx["site_said_retry"] = True
    if "아직 열리지 않았" in text and ctx.pop("site_said_retry", False):
        later(0.5, lambda: click(drv))


def reopen_user(text, drv, ctx):
    """예매창이 열려 보안문자가 보이면 한 번은 창을 닫고 예매하기를 다시 누름 (대기열을 다시 거침)."""
    if "예매 오픈!" in text:
        drv.find_element(By.ID, "ticketReservation_Btn").click()
    if "보안문자" in text and not ctx.get("closed"):
        ctx["closed"] = True

        def go():
            time.sleep(0.3)
            main = drv.window_handles[0]
            for h in drv.window_handles[1:]:
                drv.switch_to.window(h)
                drv.close()
            drv.switch_to.window(main)
            time.sleep(2)
            click(drv)
        threading.Thread(target=go, daemon=True).start()


def kakao_form_check(drv, logs, submits=1):
    """카카오 입력: 아이디·비밀번호가 들어가고 간편로그인 정보 저장이 체크됐는지, [로그인] 횟수."""
    import json as _j
    f = _j.loads(drv.execute_script("return localStorage.getItem('kakaoForm')") or "{}")
    probs = []
    if not f:
        return ["카카오 입력 기록 없음"]
    if f["idLen"] != len("kakao-e2e") or f["pwLen"] != len("pw"):
        probs.append(f"아이디·비밀번호 입력 안 됨 {f}")
    if not f["save"]:
        probs.append("간편로그인 정보 저장 체크 안 됨")
    if f.get("submits") != submits:
        probs.append(f"[로그인] {f.get('submits')}번 (기대 {submits})")
    return probs


def kakao_quiz_user(drv, ctx, logs):
    """보안 확인 문제가 나오면 2초 뒤 직접 푼다 (가짜 정답 버튼). 그 뒤 승인을 늦게 하고 런처 [카카오 인증 완료]."""
    for _ in range(600):
        if any("[단계 1/8] 카카오 보안 확인" in ln for ln in logs.lines):
            time.sleep(2)
            drv.execute_script("document.getElementById('quizSolve').click()")
            ctx["solved"] = time.time()
            break
        time.sleep(0.1)
    kakao_late_user(drv, ctx, logs)


def kakao_late_user(drv, ctx, logs):
    """카카오 휴대폰 승인을 늦게 한 사용자: 화면이 저절로 안 넘어가므로 런처 [카카오 인증 완료]를 누른다 (= 신호 파일)."""
    from app.paths import kakao_confirm_flag
    for _ in range(600):
        if any("[단계 1/8] 카카오 인증" in ln for ln in logs.lines):
            time.sleep(4)   # 승인을 늦게 함
            f = kakao_confirm_flag("e2e")
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("e2e", encoding="utf-8")
            ctx["confirm_sent"] = time.time()
            return
        time.sleep(0.1)


SCENARIOS = [
    ("카카오 로그인(승인 늦게→런처 인증 완료)", dict(page="ticket.melon.com/show.html", bg=kakao_late_user,
                                          profile_kw=dict(login_method="카카오", login_id="kakao-e2e", login_pw="pw"),
                                          expect_logs=["카카오 로그인 확인 화면 - 휴대폰 승인 대기", "런처에서 '카카오 인증 완료' 받음",
                                                       "사용자 '인증 완료'에 따라 [확인] 누름", "[계속하기] 누름", "로그인 완료",
                                                       "간편로그인 정보 저장 체크 됨"],
                                          check=kakao_form_check)),
    ("카카오 보안 확인 문제(풀면 카카오가 이어감)", dict(page="ticket.melon.com/show.html?quiz=auto", bg=kakao_quiz_user,
                                          profile_kw=dict(login_method="카카오", login_id="kakao-e2e", login_pw="pw"),
                                          expect_logs=["카카오 보안 확인 문제 표시", "보안 확인 문제가 사라짐 - 자동 진행",
                                                       "런처에서 '카카오 인증 완료' 받음", "로그인 완료"],
                                          check=kakao_form_check)),
    ("카카오 보안 확인 문제(풀어도 입력 화면에 머묾→다시 로그인)", dict(page="ticket.melon.com/show.html?quiz=manual", bg=kakao_quiz_user,
                                          profile_kw=dict(login_method="카카오", login_id="kakao-e2e", login_pw="pw"),
                                          expect_logs=["카카오 보안 확인 문제 표시", "보안 확인 뒤 로그인 화면에 머묾 - 다시 입력하고 [로그인]",
                                                       "런처에서 '카카오 인증 완료' 받음", "로그인 완료"],
                                          check=lambda d, lg: kakao_form_check(d, lg, submits=2))),
    ("기본", dict(page="main.html")),
    # 2026-12-08 [테스트] 보안문자 표시 (실제 샘플 tests/ocr_samples → site/cap). OFF 를 ON 보다 먼저 (모듈 안 올라옴 확인)
    ("보안문자 표시 OFF(기본) → OCR 안 불러옴", dict(page="main.html?cap=IHALOT", check=lambda d, lg: cap_check(d, lg, False))),
    ("보안문자 표시 ON: 멜론식 data URL·새로고침되면 다시 읽음", dict(
        page="main.html?cap=IHALOT,IKCSWD", profile_kw=dict(captcha_display=True),
        expect_logs=["보안문자 표시: 모델 준비", "보안문자 표시: IHALOT", "보안문자 표시: IKCSWD", "보안문자 통과 확인"],
        check=lambda d, lg: cap_check(d, lg, True))),
    ("보안문자 표시 ON: 오답 문구 → 새로고침 → 새 이미지 표시 (실측 214071 구조)", dict(
        page="main.html?cap=IHALOT,IKCSWD&capmode=submit&capuser=ZZZZZZ", profile_kw=dict(captcha_display=True),
        expect_logs=["보안문자 오답 문구 확인 ('문자를 정확히 입력해 주세요')", "보안문자 표시: IKCSWD", "보안문자 통과 확인"],
        check=cap_retry_check)),
    ("[테스트] 보안문자 나중에 입력 → 구역·좌석 확인 (실측 214310 구조)", dict(
        page="main.html?cap=IHALOT&capmode=submit&seatmode=zones&seatuser=2", profile_kw=dict(captcha_later=True),
        expect_msgs=["준비 완료", "2번째 날짜 선택 완료", "보안문자", "2 층 C 구역: 선택 가능한 좌석 22석",
                     "Floor 층 F1 구역: 선택 가능한 좌석 3석"], stop_on=("F1",),
        expect_logs=["보안문자 '나중에 입력' 누름", "구역 확인: 2 층 C 구역 - 선택 가능 22석", "좌석 1석 선택됨 (2 층 C 구역)",
                     "구역 확인: Floor 층 F1 구역 - 선택 가능 3석", "보안문자 창 닫힘 ('나중에 입력'"],
        check=seat_test_check)),
    ("[테스트] 구역·좌석 자동 선택: 빈 구역 건너뜀·등급 잘못 골라도 찾음·앞부분 일치 우선·선호 위치·이선좌 → 1석, 좌석 선택 완료 안 누름", dict(
        page="main.html?cap=IHALOT&capmode=submit&seatmode=zones&taken=1&remain=1",
        profile_kw=dict(captcha_later=True, auto_seat=True,   # 2층 c 를 1등급(VIP)으로 저장 — 214232 '1등급 · 5구역' 같은 경우
                        zones=[{"grade": 1, "name": "2층 d"}, {"grade": 0, "name": "2층 c", "start": 8}]),
        expect_msgs=["준비 완료", "2번째 날짜 선택 완료", "보안문자", "[테스트] 2 층 C 구역 좌석 1석을 골랐습니다"],
        stop_on=("골랐습니다",),
        expect_logs=["구역 자동: 2등급 · 2층 d → 2 층 D 구역 (일반석) - 선택 가능 0석",
                     "구역 자동: 1등급 · 2층 c - VIP석 목록에 없어 2등급(일반석)에서 찾음: 2 층 C 구역",
                     "구역 자동: 1등급 · 2층 c → 2 층 C 구역 (일반석) - 선택 가능 22석",
                     "사이트 안내 '이미 선택된 좌석입니다.' - 다음 좌석", "좌석 자동 선택: 2 층 C 구역 에서 1석 골랐음"],
        check=auto_seat_check)),
    ("[테스트] 구역 자동: 예매창 막 열렸을 때 iframe 없어도 목록 1번부터 · 한 구역에 두 등급 → 그 등급 색 좌석만", dict(
        page="main.html?cap=IHALOT&capmode=submit&seatmode=zones&mixed=1&framelate=1500",
        profile_kw=dict(captcha_later=True, auto_seat=True,   # 1번 VIP석 2층 c, 2번 일반석 2층 c (같은 구역, 다른 등급)
                        zones=[{"grade": 0, "name": "2층 c", "start": 8}, {"grade": 1, "name": "2층 c", "start": 8}]),
        expect_msgs=["준비 완료", "2번째 날짜 선택 완료", "보안문자", "[테스트] 2 층 C 구역 좌석 1석을 골랐습니다"],
        stop_on=("골랐습니다",),
        expect_logs=["구역 자동: 1등급 · 2층 c → 2 층 C 구역 (VIP석) - 선택 가능 3석 (다른 등급 19석 제외)",
                     "좌석 자동 선택: 2 층 C 구역 에서 1석 골랐음"],
        check=pick_check(60))),    # VIP 3석 = 맨 뒤 오른쪽 끝 rect 58~60 → 뒤쪽 오른쪽 시작이면 60
    ("[테스트] 구역 자동: 한 구역에 두 등급 → 일반석이면 VIP 색 좌석은 건너뜀", dict(
        page="main.html?cap=IHALOT&capmode=submit&seatmode=zones&mixed=1",
        profile_kw=dict(captcha_later=True, auto_seat=True, zones=[{"grade": 1, "name": "2층 c", "start": 8}]),
        expect_msgs=["준비 완료", "2번째 날짜 선택 완료", "보안문자", "[테스트] 2 층 C 구역 좌석 1석을 골랐습니다"],
        stop_on=("골랐습니다",),
        expect_logs=["구역 자동: 2등급 · 2층 c → 2 층 C 구역 (일반석) - 선택 가능 19석 (다른 등급 3석 제외)"],
        check=pick_check(57))),   # 일반석 중 맨 뒤 오른쪽 = rect 57
    ("[테스트] 구역 자동: 구역명 비움 = 구역 없는 예매창 → 지금 배치도에서 그 등급 색 좌석만", dict(
        page="main.html?cap=IHALOT&capmode=submit&seatmode=zones&mixed=1&single=1",
        profile_kw=dict(captcha_later=True, auto_seat=True, zones=[{"grade": 1, "name": "", "start": 8}]),
        expect_msgs=["준비 완료", "2번째 날짜 선택 완료", "보안문자", "[테스트] 지금 배치도 좌석 1석을 골랐습니다"],
        stop_on=("골랐습니다",),
        expect_logs=["구역 자동: 2등급 · 구역 없음 → 지금 배치도 (일반석) - 선택 가능 19석 (다른 등급 3석 제외)"],
        check=pick_check(57))),
    ("단계 7·8: 사용자가 [좌석 선택 완료] → 결제 단계 → 완료 문구 (프로그램은 듣기만)", dict(
        page="main.html?cap=IHALOT&capmode=submit&seatmode=zones&seatuser=3&pay=1", profile_kw=dict(captcha_later=True),
        expect_msgs=["준비 완료", "2번째 날짜 선택 완료", "보안문자", "2 층 C 구역: 선택 가능한 좌석 22석", "예매 완료 문구가 보입니다"],
        stop_on=("예매 완료",),
        expect_logs=["좌석 1석 선택됨 (2 층 C 구역)", "[좌석 선택 완료]를 누름 - 결제 단계", "[단계 7/8] 결제", "[단계 8/8] 완료"])),
    ("[테스트] 좌석 선택 완료 자동 클릭 → 결제 단계 감지·화면 저장 (보안문자는 입력 안 함)", dict(
        page="main.html?cap=IHALOT&capmode=submit&seatmode=zones&pay=1",
        profile_kw=dict(captcha_later=True, auto_seat=True, auto_next=True, pay_record=True,
                        zones=[{"grade": 1, "name": "2층 c", "start": 8}]),
        flow_kw=dict(shots_dir=PAY_SHOTS),
        expect_msgs=["준비 완료", "2번째 날짜 선택 완료", "보안문자", "[테스트] 2 층 C 구역 좌석 1석을 골랐습니다",
                     "[테스트] [좌석 선택 완료]를 눌렀습니다 (1석)", "예매 완료 문구가 보입니다"],
        stop_on=("예매 완료",),
        expect_logs=["[테스트] [좌석 선택 완료] 자동 클릭 (1석, 1번째)", "[좌석 선택 완료]를 누름 - 결제 단계", "[단계 7/8] 결제",
                     "[테스트] 기록 1:",
                     "[테스트] 결제 화면 저장", "[단계 8/8] 완료"],
        check=pay_check)),
    ("[테스트] 결제 자동 진행: 기본가 1매 → 다음 → 배송 → 무통장(하나은행·미발행) → 전체 동의 → 결제하기 직전에서 멈춤", dict(
        page="main.html?cap=IHALOT&seatmode=zones&pay=2",
        profile_kw=dict(auto_seat=True, auto_next=True, auto_pay=True, zones=[{"grade": 1, "name": "2층 c", "start": 8}]),
        expect_msgs=["준비 완료", "2번째 날짜 선택 완료", "보안문자", "좌석 1석을 골랐습니다", "[좌석 선택 완료]를 눌렀습니다",
                     "결제하기 직전입니다 (무통장 입금, 배송)"],
        stop_on=("결제하기 직전",),
        expect_logs=["결제 자동: 가격 - S 기본가 1매 → [다음]", "결제 자동: 수령 방법 배송 · 결제 수단 무통장 입금 (하나은행 · 현금영수증 미발행 예) · 전체 동의 예",
                     "결제하기 직전까지 진행"],
        check=paystate_check({"ticketSel": 1, "delivery": "DV0003", "method": "무통장입금", "bank": "81", "cash": "", "final": 0}))),
    ("[테스트] 결제 자동 진행: 무통장 불가 → 2순위 카카오페이 카드(다른 결제 수단 펼침) → 결제하기 자동 클릭(토글) → 완료", dict(
        page="main.html?cap=IHALOT&seatmode=zones&pay=2&novbank=1&delv=all",
        profile_kw=dict(auto_seat=True, auto_next=True, auto_pay=True, zones=[{"grade": 1, "name": "2층 c", "start": 8}], auto_pay_final=True, pay_method_1="무통장 입금", pay_method_2="카카오페이 카드"),
        expect_msgs=["준비 완료", "2번째 날짜 선택 완료", "보안문자", "좌석 1석을 골랐습니다", "[좌석 선택 완료]를 눌렀습니다",
                     "[테스트] 결제하기를 눌렀습니다 (카카오페이 카드)", "예매 완료 문구가 보입니다"],
        stop_on=("예매 완료",),
        expect_logs=["결제 수단 카카오페이 카드", "[테스트] 결제하기 자동 클릭 (카카오페이 카드)", "[단계 8/8] 완료"],
        check=paystate_check({"delivery": "DV0003", "method": "카카오페이 카드", "final": 1}))),
    ("[테스트] 결제 자동 진행: 주문자 이메일·배송지 주소 비어 있음 → 알림, 결제하기 토글이 켜져 있어도 누르지 않음", dict(
        page="main.html?cap=IHALOT&seatmode=zones&pay=2&noemail=1&noaddr=1",
        profile_kw=dict(auto_seat=True, auto_next=True, auto_pay=True, zones=[{"grade": 1, "name": "2층 c", "start": 8}], auto_pay_final=True),
        expect_msgs=["준비 완료", "2번째 날짜 선택 완료", "보안문자", "좌석 1석을 골랐습니다", "[좌석 선택 완료]를 눌렀습니다",
                     "결제 화면 확인 필요 - 주문자 정보 비어 있음: 이메일 / 배송지 정보 비어 있음: 주소"],
        stop_on=("확인 필요",),
        check=paystate_check({"final": 0}))),
    ("[테스트] 보안문자 나중에 입력 → 좌석 선택 완료 → 결제 전 보안문자 → 지나면 좌석 선택 완료 한 번 더 → 결제 화면", dict(
        page="main.html?cap=IHALOT&capmode=submit&seatmode=zones&pay=2&recap=1",
        profile_kw=dict(auto_seat=True, auto_next=True, auto_pay=True, zones=[{"grade": 1, "name": "2층 c", "start": 8}], captcha_later=True),
        expect_msgs=["준비 완료", "2번째 날짜 선택 완료", "보안문자", "좌석 1석을 골랐습니다", "[좌석 선택 완료]를 눌렀습니다",
                     "보안문자", "[좌석 선택 완료]를 눌렀습니다", "결제하기 직전입니다"],
        stop_on=("결제하기 직전",),
        check=paystate_check({"final": 0, "method": "무통장입금"}, next_clicks=2))),
    ("[테스트] 2석 연석(가운데 빈 좌석 건너뜀) → 좌석 선택 완료 → 확인창(좌석등급과 가격) 확인 → 기본가 2매 → 결제하기 직전", dict(
        page="main.html?cap=IHALOT&seatmode=zones&pay=2&confirm=1&gap=1",
        profile_kw=dict(auto_seat=True, auto_next=True, auto_pay=True, zones=[{"grade": 1, "name": "2층 c", "start": 8}], seat_count=2, adjacent=True),
        expect_msgs=["준비 완료", "2번째 날짜 선택 완료", "보안문자", "좌석 2석을 골랐습니다 (연석)", "[좌석 선택 완료]를 눌렀습니다 (2석)",
                     "결제하기 직전입니다"],
        stop_on=("결제하기 직전",),
        expect_logs=["좌석 자동 선택: 2 층 C 구역 에서 2석 골랐음 (연석)", "사이트 확인창 '선택하신 좌석등급과 가격이 맞는지 확인해주세요' → 확인",
                     "결제 자동: 가격 - S 기본가 2매 → [다음]"],
        check=paystate_check({"ticketSel": 2, "final": 0}))),
    ("[테스트] 좌석 선택 완료 → '다른 고객님이 결제 중인 좌석' → 좌석 풀고 다른 좌석 → 다시 좌석 선택 완료 → 결제 화면", dict(
        page="main.html?cap=IHALOT&seatmode=zones&pay=2&steal=1",
        profile_kw=dict(auto_seat=True, auto_next=True, auto_pay=True, zones=[{"grade": 1, "name": "2층 c", "start": 8}]),
        expect_msgs=["준비 완료", "2번째 날짜 선택 완료", "보안문자", "좌석 1석을 골랐습니다", "[좌석 선택 완료]를 눌렀습니다",
                     "다른 고객님이 결제 중인 좌석입니다.' - 다른 좌석을 다시 고릅니다", "좌석 1석을 골랐습니다",
                     "[좌석 선택 완료]를 눌렀습니다", "결제하기 직전입니다"],
        stop_on=("결제하기 직전",),
        expect_logs=["→ 그 좌석을 빼고 다시 고름", "[좌석 선택 완료] 자동 클릭 (1석, 2번째)"],
        check=paystate_check({"ticketSel": 1, "final": 0}, next_clicks=2))),
    ("[테스트] 보안문자 나중에 입력 → 결제 전 보안문자를 두 번 요구 → 그때마다 좌석 선택 완료 다시 → 결제 화면", dict(
        page="main.html?cap=IHALOT&capmode=submit&seatmode=zones&pay=2&recap=2",
        profile_kw=dict(auto_seat=True, auto_next=True, auto_pay=True, zones=[{"grade": 1, "name": "2층 c", "start": 8}], captcha_later=True),
        expect_msgs=["준비 완료", "2번째 날짜 선택 완료", "보안문자", "좌석 1석을 골랐습니다", "[좌석 선택 완료]를 눌렀습니다",
                     "보안문자", "[좌석 선택 완료]를 눌렀습니다", "보안문자", "[좌석 선택 완료]를 눌렀습니다", "결제하기 직전입니다"],
        stop_on=("결제하기 직전",),
        check=paystate_check({"final": 0}, next_clicks=3))),
    ("[테스트] 좌석 선택 완료 뒤 모르는 안내창 → 누르지 않고 알림", dict(
        page="main.html?cap=IHALOT&seatmode=zones&pay=2&oddalert=1",
        profile_kw=dict(auto_seat=True, auto_next=True, auto_pay=True, zones=[{"grade": 1, "name": "2층 c", "start": 8}]),
        expect_msgs=["준비 완료", "2번째 날짜 선택 완료", "보안문자", "좌석 1석을 골랐습니다", "[좌석 선택 완료]를 눌렀습니다",
                     "예매창 안내창: '시험용 모르는 안내' - 직접 확인하세요"],
        stop_on=("직접 확인하세요",),
        expect_logs=["모르는 안내창 '시험용 모르는 안내' - 누르지 않음"])),
    ("보안문자 표시 ON: 파일 주소 이미지(canvas)", dict(
        page="main.html?cap=IKCSWD&capurl=1", profile_kw=dict(captcha_display=True),
        expect_logs=["보안문자 표시: IKCSWD"], check=lambda d, lg: cap_check(d, lg, True))),
    ("테스트 예매하기 자동 클릭(대기열)", dict(page="preopen.html?open=8000&queue=3000", user=lambda t, d, c: None,
                                    profile_kw=dict(test_click_reserve=True),
                                    expect_msgs=["준비 완료", "[테스트] 예매하기를 자동으로 눌렀습니다", "보안문자", "좌석 2석"],
                                    expect_logs=["[테스트] 예매하기 자동 클릭", "대기열 통과"], attempts=1)),
    ("테스트 자동 클릭: 회차 늦게(이전 날짜 회차 남음) → 회차 뜬 순간 클릭", dict(
        page="preopen.html?open=8000&queue=3000&timedelay=5500&stale=1", user=lambda t, d, c: None,
        profile_kw=dict(test_click_reserve=True),
        expect_msgs=["준비 완료", "[테스트] 예매하기를 자동으로 눌렀습니다", "보안문자", "좌석 2석"],
        expect_logs=["회차 선택 확인", "1번째 클릭에 반응: 대기열", "대기열 통과"], attempts=1,
        max_lag_ms=2500,   # 회차가 오픈 1.5초 뒤에야 정해지는 케이스라 알림도 그만큼 늦는 게 맞다
        check=lambda d, lg: ([] if (d.execute_script("return window.blocked") or 0) == 0
                             else [f"안내창 {d.execute_script('return window.blocked')}번 (0이어야 함)"])
        + ([] if d.execute_script("return window.bookedDay") == "20270102"
           else [f"다른 날짜로 예매: {d.execute_script('return window.bookedDay')}"]))),
    ("테스트 자동 클릭: 예매하기 → 공연 확인창(confirm) → 확인 뒤 다시 누르지 않음", dict(
        page="preopen.html?open=8000&confirm=1", user=lambda t, d, c: None,
        profile_kw=dict(test_click_reserve=True),
        expect_msgs=["준비 완료", "사이트 안내창 '랩록 밴드의 단독 공연'", "[테스트] 예매하기를 자동으로 눌렀습니다", "보안문자", "좌석 2석"],
        expect_logs=["안내창 확인 뒤 반응: 예매창 (다시 누르지 않음"], attempts=1,
        check=lambda d, lg: [] if (d.execute_script("return window.reserveCalls") or 0) == 1
        else [f"예매 요청 {d.execute_script('return window.reserveCalls')}번 (1이어야 함 — 2026-12-07 18시 실측 재현)"])),
    ("회차 지정(둘째)·사전 노출 때 미리 고름 → 오픈 즉시 클릭", dict(
        page="preopen.html?open=8000&times=3&queue=2000", user=lambda t, d, c: None,
        profile_kw=dict(test_click_reserve=True, time_index=1),
        expect_msgs=["준비 완료", "2번째 날짜 선택 완료 · 2번째 회차(2회 19:00)", "보안문자", "좌석 2석"],
        expect_logs=[r"re:회차 선택 확인 \(기다린 시간 ([0-9]|[1-4][0-9])ms", "1번째 클릭에 반응: 대기열"], attempts=1,
        check=lambda d, lg: time_check(d, "2회"))),
    ("회차 지정(셋째)·오픈 뒤 고름(안전장치)", dict(
        page="preopen.html?open=8000&times=3&queue=2000&timedelay=300", user=lambda t, d, c: None,
        profile_kw=dict(test_click_reserve=True, time_index=2), flow_kw=dict(preselect=False),
        expect_msgs=["준비 완료", "2번째 날짜 선택 완료 · 3번째 회차(3회 20:00)", "보안문자", "좌석 2석"],
        expect_logs=["회차 선택 확인", "1번째 클릭에 반응: 대기열"], attempts=1, max_lag_ms=2000,
        check=lambda d, lg: time_check(d, "3회"))),
    ("회차 여러 개·설정 없음 → 바로 알림, 테스트 클릭 안 함", dict(
        page="preopen.html?open=8000&times=3&queue=2000", user=pick_time_user,
        profile_kw=dict(test_click_reserve=True),
        expect_msgs=["준비 완료", "사전 노출 확인: 회차가 3개", "자동 클릭 안 함", "보안문자", "좌석 2석"],
        expect_logs=["회차가 골라지지 않아 예매하기 자동 클릭을 하지 않음"], attempts=1,
        check=lambda d, lg: time_check(d, "1회"))),
    ("사전노출 즉시", dict(page="preopen.html?open=8000")),
    ("사전노출 간격", dict(page="preopen.html?open=8000", watch="간격")),
    ("대기열 3초", dict(page="preopen.html?open=8000&queue=3000",
                    expect_logs=["대기열 진입", "대기열 통과 - 예매창 열림"])),
    ("오픈 전 클릭(시계 빠름)", dict(page="preopen.html?open=9000&queue=2000", user=early_click_user,
                              expect_logs=["사이트 안내창 표시: 티켓 오픈 전입니다 - 확인을 눌러 닫음", "대기열 통과"], attempts=1)),
    ("대기열 길게·정체·깜빡임·문구", dict(page="preopen.html?open=8000&queue=10000&stall=12000&flap=1&blocktitle=잠시 후 다시 시도",
                                 expect_logs=["대기열 진입", "순번이", "레이어 사라짐", "다시 보임", "안내 문구 바뀜",
                                              "대기열 통과 - 예매창 열림"])),
    ("대기열 끝·창 늦게 열림(계속 지켜봄)", dict(page="preopen.html?open=8000&queue=3000&late=9000",
                                     expect_msgs=["준비 완료", "2번째 날짜 선택 완료", "아직 열리지 않았습니다 - 계속 지켜봅니다", "보안문자", "좌석 2석"],
                                     expect_logs=["예매창이 열리지 않음 - 계속 지켜봄", "대기열이 끝나고"], attempts=1)),
    ("대기열 끝 안내창→자동 확인→재클릭", dict(page="preopen.html?open=8000&queue=3000&fail=1&failmode=alert", user=retry_user,
                                      expect_msgs=["준비 완료", "2번째 날짜 선택 완료", "사이트 안내창 '접속자가 많아", "아직 열리지 않았습니다",
                                                   "보안문자", "좌석 2석"],
                                      expect_logs=["확인을 눌러 닫음", "대기열 통과"], attempts=2)),
    ("예매창 닫고 다시(대기열 2번)", dict(page="preopen.html?open=8000&queue=3000", user=reopen_user,
                                  expect_msgs=["준비 완료", "2번째 날짜 선택 완료", "보안문자", "보안문자", "좌석 2석"],
                                  expect_logs=["예매창이 닫혔습니다", "대기열 통과"], attempts=2)),
]

if os.environ.get("SOAK_MIN"):   # 장시간: 대기열이 SOAK_MIN분 가까이 이어지는 동안 제품 흐름이 끝까지 버티는지 (실제 시간)
    _ms = int(float(os.environ["SOAK_MIN"]) * 60e3)
    SCENARIOS.append(("대기열 장시간 SOAK", dict(page=f"preopen.html?open=8000&queue={_ms}&stall=60000&flap=1&blocktitle=잠시 후 다시 시도",
                                             expect_logs=["대기열 진입", "순번이", "다시 보임", "대기열 통과 - 예매창 열림"])))

SCENARIO_TIMEOUT = 180   # 초 — 가장 긴 시나리오가 약 40초


def run_parallel(picked, jobs: int) -> int:
    """시나리오마다 따로 프로세스(각자 크롬·임시 프로필·가짜 사이트 서버)로 jobs 개씩 동시에 돌린다 (2026-12-08: 차례로 돌면 약 10분).
    각 시나리오 출력은 로그 파일로, 실패한 것만 끝부분을 보여 준다."""
    import concurrent.futures
    import subprocess
    logdir = Path(tempfile.mkdtemp(prefix="gms-e2e-logs-"))
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    t0 = time.time()

    def attempt(idx, k):
        log_path = logdir / f"{idx:02d}{'-retry' if k else ''}.log"
        # 시나리오마다 데이터 폴더를 따로: 같은 프로필 이름('e2e')의 신호 파일(카카오 인증 완료·보안문자 카드)을 동시에 쓰면
        # 서로 지운다 (2026-12-08: 카카오 시나리오가 다른 시나리오 시작 때 신호가 지워져 5분 기다림)
        penv = {**env, "GMS_DATA": tempfile.mkdtemp(prefix="gms-e2e-data-")}
        with open(log_path, "wb") as fp:
            try:
                rc = subprocess.run([sys.executable, __file__, "--index", str(idx)], stdout=fp, stderr=subprocess.STDOUT,
                                    env=penv, timeout=SCENARIO_TIMEOUT).returncode
            except subprocess.TimeoutExpired:   # 멈춘 시나리오는 실패로 (전체가 멈추지 않게)
                rc = -1
        text = log_path.read_text(encoding="utf-8", errors="replace")
        line = next((ln for ln in text.splitlines() if ln.startswith("RESULT ")),
                    f"RESULT FAIL [{SCENARIOS[idx][0]}] ({SCENARIO_TIMEOUT}초 안에 끝나지 않음)" if rc == -1
                    else f"RESULT FAIL [{SCENARIOS[idx][0]}] (결과 줄 없음)")
        return rc == 0, line, log_path

    def one(idx):
        ok, line, log_path = attempt(idx, 0)
        if not ok:   # 동시 실행 부하로 흔들린 것인지 한 번 더 — 다시 해서 통과하면 '재시도 통과'로 표시 (숨기지 않음)
            ok2, line2, log2 = attempt(idx, 1)
            if ok2:
                return idx, True, line2 + f"  (첫 시도 실패 → 재시도 통과: {log_path})", log2
        return idx, ok, line, log_path

    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as ex:
        for idx, ok, line, log_path in ex.map(one, picked):
            print(line, flush=True)
            if not ok:
                print("  --- 로그 끝부분:", log_path)
                print("\n".join("  " + ln for ln in log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-25:]))
            results.append((SCENARIOS[idx][0], ok))
    print("\n".join(f"{'PASS' if ok else 'FAIL'} {n}" for n, ok in results))
    print(f"{sum(ok for _, ok in results)}/{len(results)} 통과 · {time.time() - t0:.0f}초 · 동시 {jobs}개 · 로그 {logdir}")
    return 0 if all(ok for _, ok in results) else 1


if __name__ == "__main__":
    # 사용: run_e2e.py [이름 일부] [-j 동시 개수(기본 4, 1 이면 차례로)]  /  내부용: --index N (시나리오 하나만)
    args = sys.argv[1:]
    if args[:1] == ["--index"]:
        n, kw = SCENARIOS[int(args[1])]
        sys.exit(0 if scenario(n, **kw) else 1)
    jobs = int(os.environ.get("E2E_JOBS") or 4)
    if "-j" in args:
        k = args.index("-j")
        jobs = int(args[k + 1])
        del args[k:k + 2]
    only = args[0] if args else ""
    picked = [i for i, (n, _) in enumerate(SCENARIOS) if only in n]
    if jobs > 1 and len(picked) > 1:
        sys.exit(run_parallel(picked, jobs))
    results = [(SCENARIOS[i][0], scenario(*SCENARIOS[i][:1], **SCENARIOS[i][1])) for i in picked]
    print("\n".join(f"{'PASS' if ok else 'FAIL'} {n}" for n, ok in results))
    sys.exit(0 if all(ok for _, ok in results) else 1)
