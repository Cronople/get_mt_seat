"""예매 오픈 실측 도구 — 여러 창으로 사전 노출·오픈 순간을 ms 단위로 기록 (2026-12-04 실측에서 만든 스크립트를 정식화).

원칙 (2026-12-04 사용자: "테스트용으로 만든 것도 최대한 기능 누락 없이"):
- 모든 창은 제품 흐름으로 페이지를 연다: AssistFlow.open_site (공지 '예매 안내' 레이어 닫기 포함). 날짜 선택·오픈 감지도 제품 코드.
- 기록은 tools/click_recorder.Recorder 하나로: 클릭·안내창·레이어·새 창·주소 변화·카운트다운·날짜·버튼 상태 + 스크린샷.
- 실전 전에 같은 계획을 가짜 사전 노출 페이지(tests/e2e/site/preopen.html)로 먼저 돌려 창별 점검을 통과해야 실전을 시작한다.

창 종류
- assist : 제품 보조 흐름 그대로 (AssistFlow.run) — '예매 오픈!' 알림 시각 기록 (예매하기는 누르지 않음)
- watch  : 기록만
- click  : 측정 전용 — 제품 코드로 날짜를 고르고 오픈을 감지한 뒤 [예매하기]를 실제 마우스 방식으로 누르고 반응을 기록
           (사용자가 실험용으로 요청한 경우에만 --clicks 로 켠다. 기본은 로그인 안 된 임시 프로필 → 로그인 페이지로 넘어감)
           --repeat 를 주면 끝 시각까지 '클릭 → (대기열) → 결과'를 반복한다. 회차마다 조건(VARIANTS: 다음 클릭까지 간격,
           다시 불러오기 여부)을 바꾸고, 창마다 화면/헤드리스를 번갈아 둔다. 대기열 없이 예매창이 열리면 실험을 끝낸다
           (2026-12-07 사용자: "계속 변인을 바꿔가며 테스트를 진행하며 대기열 없이 들어가진다면 실험 마무리로 종료").
           결과마다 cycle 기록 → cycles.csv
           결과 종류: booking(예매창, 대기열 거침) / free(대기열 없이 예매창 → 종료) / login(로그인 페이지) / alert(안내창)
                     / no_reaction(30초간 아무 반응 없음) / timeout / blocked(클릭이 가려짐)
           대기열이 끝나고 창이 늦게 열리면 결과로 끊지 않고 계속 기다려 '늦음(초)'으로 남긴다 (사용자: 보통 안 뜨는 경우가 없고,
           다시 누르면 대기열이 처음부터라 위험)
           다음 반복 전 정리: 안내창 확인 → 예매창 닫기 → 공연 페이지가 아니거나 조건이 '다시 불러오기'면 제품 방식(open_site)으로 열기
           --click-profile 이름: 그 런처 프로필의 크롬 폴더를 클릭 창 수만큼 복사해 같은 계정(로그인 상태)으로 연다
           (사용자: 한 계정으로 여러 대기열 등록 가능, 예매창은 실제로 하나뿐이라 영향 없음). 복사는 시작할 때 한 번 —
           그 프로필 크롬을 닫아 둔 채 실행할 것

사용:
  uv run python tools/measure_open.py --url "<공연 주소>" --start 18:54 --end 20:04 [--pairs 2] [--clicks 0]
  uv run python tools/measure_open.py --url "<주소>" --start 19:50 --end 21:00 --pairs 1 --clicks 4 --repeat --click-profile "<프로필>"
  uv run python tools/measure_open.py --rehearse-only [--clicks 3 --repeat]   # 가짜 페이지 리허설만
결과: <데이터 폴더>/logs/_measure/<날짜-시각>/ (results.json, status.txt, 창별 스크린샷)
"""
from __future__ import annotations

import argparse
import functools
import http.server
import json
import logging
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import Profile  # noqa: E402
from app.core.assist import AssistFlow, Stopped  # noqa: E402
from tools.click_recorder import Recorder, build, server_offset  # noqa: E402

QUEUE_MAX = 2400  # 클릭 1번당 결과를 기다리는 최대 시간(초) — 대기열이 30분가량 이어질 수 있음
NO_REACTION_SEC = 30   # 클릭 뒤 대기열·새 창·주소 변화·안내창이 하나도 없으면 '반응 없음'
# 반복 회차별 조건 (창마다 시작 위치를 달리해 같은 시각에 여러 조건이 섞이게)
VARIANTS = [dict(gap=5, reload=False), dict(gap=20, reload=True), dict(gap=60, reload=False),
            dict(gap=5, reload=True), dict(gap=20, reload=False), dict(gap=60, reload=True)]
REHEARSAL_VARIANTS = [dict(gap=1, reload=False), dict(gap=2, reload=True)]
# 종료 조건 점검: 2번째 시도부터 대기열 없이 예매창 → 실험이 스스로 끝나야 한다
FREE_CASES = [("&queue=3000&free=1", ["booking", "free"])]
# 리허설 클릭 창별 가상 케이스 (가짜 페이지 옵션 — tests/e2e/site/preopen.html 주석) 와 반복 시 기대 결과
REHEARSAL_CASES = [
    ("&queue=4000&fail=1&failmode=alert", ["alert", "booking"]),   # 대기열 끝에 '접속자가 많아' 안내창 → 다음엔 예매창
    ("&queue=4000&late=8000&stall=3000&flap=1&timedelay=1500&stale=2", ["booking", "booking"]),   # (B 창) 회차가 1.5초 걸리고 다른 날짜(둘째 날) 회차가 남음 + 대기열 정체·깜빡임, 끝나고 8초 뒤에야 예매창
    ("&queue=4000&login=1", ["login", "login"]),            # 로그인 안 된 창: 로그인 페이지 → 공연 페이지 다시 열고 반복
    ("&queue=3000&confirm=1", ["booking", "booking"]),   # (B 창) 예매하기 → 공연 확인창 → 확인하면 바로 예매창 (2026-12-07 18시 실측). 다시 누르면 안 됨
]


def soak_cases(minutes: float) -> list:
    """장시간 리허설 (실제 시간): 대기열이 거의 내내 이어지는 창 + 1분 대기열을 반복하는 창 + 로그인 창."""
    long_ms = int(minutes * 60e3 * 0.8)
    return [
        (f"&queue={long_ms}&stall=60000&flap=1&blocktitle=잠시 후 다시 시도", ["booking"]),
        ("&queue=60000&stall=10000&fail=1&failmode=alert", ["alert", "booking", "booking"]),
        ("&queue=4000&login=1", ["login", "login", "login"]),
    ]
NO_THROTTLE = ("--disable-background-timer-throttling", "--disable-backgrounding-occluded-windows",
               "--disable-renderer-backgrounding")
# (이름, 종류, 옵션) — 같은 조건을 pairs 개씩 만든다
BASE_PLAN = [
    ("보조_즉시", "assist", dict(watch="즉시")),
    ("보조_0.2초", "assist", dict(watch="간격")),
    ("기록_헤드리스", "watch", dict(headless=True)),
    ("기록_최소화", "watch", dict(headless=False, minimized=True)),
    ("기록_화면", "watch", dict(headless=False)),
]


class Run:
    def __init__(self, url: str, out: Path, repeat: bool = False, click_profile: str | None = None,
                 variants: list | None = None):
        self.url, self.out = url, out
        self.repeat, self.click_profile = repeat, click_profile
        self.variants = variants or VARIANTS
        self.copies: dict = {}      # 클릭 창 이름 → 프로필 복사본 폴더
        self.free_found = None      # 대기열 없이 들어간 회차 (실험 종료 사유)
        self.stop = threading.Event()
        self.results: dict = {}
        self.lock = threading.Lock()
        self.recs: dict = {}        # 창 이름 → Recorder (응답 없음 감시)
        self.drivers: list = []     # 끝날 때 남은 크롬을 모두 닫기 위해 (2026-12-07: 끝난 뒤 크롬 19개가 남아 있었음)
        out.mkdir(parents=True, exist_ok=True)

    def close_all(self) -> None:
        """남은 측정 창을 모두 닫는다 (창 스레드가 제때 못 끝낸 경우 포함). 프로필 복사본 크롬도 폴더 기준으로 닫는다."""
        n = 0
        for d in self.drivers:
            try:
                d.quit()
                n += 1
            except Exception:  # noqa: BLE001
                pass
        try:
            from app import chrome_proc
            for dst in (self.out / "_profiles").glob("*"):
                n += chrome_proc.close(dst)
        except Exception:  # noqa: BLE001
            pass
        self.status(f"측정 창 정리 ({n})")

    def status(self, msg: str) -> None:
        line = f"{datetime.now():%H:%M:%S.%f}"[:-3] + " " + msg
        with self.lock:
            with (self.out / "status.txt").open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        print(line, flush=True)

    # ---------- 창 ----------
    force_headless = False
    time_index = None   # --time-index (회차가 여러 개인 공연)

    def _driver(self, opts: dict):
        headless = self.force_headless or opts.get("headless", True)
        d = build(opts.get("profile"), headless=headless, user_data_dir=opts.get("user_data_dir"))
        self.drivers.append(d)
        if opts.get("minimized") and not headless:
            d.minimize_window()
        return d

    def _flow(self, d, name: str, rec_events: list, watch: str = "즉시", url: str | None = None,
              preselect: bool = True) -> AssistFlow:
        class Notifier:
            def send(n_self, text, wait=False):
                rec_events.append([int(time.time() * 1000), "-", "notify", text])
                self.status(f"[{name}] 알림: {text}")
                return []
        p = Profile(name="measure", site=url or self.url, date_index=0, open_watch=watch, open_check_interval=0.2,
                    time_index=self.time_index)
        return AssistFlow(d, p, Notifier(), stop=self.stop, clock_check=False, preselect=preselect)

    def window(self, name: str, kind: str, opts: dict) -> None:
        events: list = []
        url = self.url + opts.get("extra", "")
        self.results[name] = {"kind": kind, "events": events, "expect": opts.get("expect"), "url": url,
                              "preselect": opts.get("preselect", True), "account": opts.get("account", "")}
        shots = self.out / name
        shots.mkdir(exist_ok=True)
        try:
            d = self._driver(opts)
        except Exception:  # noqa: BLE001
            self.results[name]["error"] = traceback.format_exc()[:1500]
            self.status(f"[{name}] 크롬 실행 실패")
            return
        try:
            flow = self._flow(d, name, events, opts.get("watch", "즉시"), url, opts.get("preselect", True))
            if kind == "assist":
                # 제품 보조 흐름 그대로. 같은 드라이버를 두 스레드가 쓰지 않도록 기록기는 붙이지 않고 로그·알림을 남긴다
                h = _ThreadLog(name, events)
                logging.getLogger("core.assist").addHandler(h)
                logging.getLogger("core.assist").setLevel(logging.INFO)
                try:
                    flow.run()
                except Stopped:
                    pass
                finally:
                    try:
                        d.save_screenshot(str(shots / "end.png"))
                    except Exception:  # noqa: BLE001
                        pass
                return
            rec = Recorder(d, url, shots)
            self.recs[name] = rec
            rec.events = events
            flow.open_site()                      # 제품과 같은 열기 (공지 레이어 닫기 포함)
            rec.poll()
            self.status(f"[{name}] 열림")
            if kind == "click":
                try:
                    from app.core.assist import STATE_JS
                    lo = (d.execute_script(STATE_JS) or {}).get("loggedOut")
                    if lo and opts.get("account"):
                        # 카카오 로그인은 멜론 쪽 세션 쿠키라 크롬을 닫으면 풀린다(2026-12-07 17:46 실측) → 제품 로그인 흐름 그대로
                        # (카카오 간편로그인이 저장돼 있으면 몇 초, 휴대폰 승인이 필요하면 런처 신호 파일을 기다림)
                        from app.config.store import ProfileStore
                        from app.core.ticketPage import login
                        acct = ProfileStore().load(opts["account"]).model_copy(update={"site": url})
                        self.status(f"[{name}] 로그인 안 됨 → '{acct.name}' 로그인 흐름 실행")
                        af = AssistFlow(d, acct, flow.n, stop=self.stop, clock_check=False)
                        af.main_handle = d.current_window_handle
                        try:
                            login(d, acct.to_preset_dict(), confirm=af._kakao_confirmed)
                        except Exception as e:  # noqa: BLE001 — 로그인 실패해도 창은 계속 기록
                            self.status(f"[{name}] 로그인 흐름 실패: {e.__class__.__name__}")
                        d.switch_to.window(af.main_handle)
                        if url.split("#")[0] not in d.current_url:
                            d.get(url)
                        flow.open_site()
                        lo = (d.execute_script(STATE_JS) or {}).get("loggedOut")
                    self.status(f"[{name}] 로그인 상태: {'안 됨' if lo else '됨'} ({'화면' if not opts.get('headless', True) else '헤드리스'})")
                    events.append([int(time.time() * 1000), "-", "login_state", not lo])
                except Exception:  # noqa: BLE001
                    pass
                self.click_loop(name, d, flow, rec, events, opts.get("vstart", 0))
                return
            while not self.stop.is_set() and rec.poll():
                time.sleep(0.2)
        except Stopped:
            pass
        except Exception:  # noqa: BLE001
            self.results[name]["error"] = traceback.format_exc()[:1500]
            self.status(f"[{name}] 오류: {traceback.format_exc().splitlines()[-1][:160]}")
            try:
                d.save_screenshot(str(shots / "error.png"))
            except Exception:  # noqa: BLE001
                pass
        finally:
            try:
                d.quit()
            except Exception:  # noqa: BLE001
                pass

    # ---------- 클릭 반복 ----------
    def click_loop(self, name: str, d, flow: AssistFlow, rec: Recorder, events: list, vstart: int = 0) -> None:
        n = 0
        while True:
            n += 1
            var = self.variants[(vstart + n - 1) % len(self.variants)]
            flow.date_msg = None
            st = flow.wait_open()             # 제품 코드: 레이어 닫기·(조건 A면) 사전 노출 때 날짜 미리 선택 → 예매하기 누를 수 있을 때
            pre_selected = flow.date_msg is not None
            if not pre_selected:              # 조건 B·사전 노출 없이 열린 화면: 제품과 같이 지금 날짜를 고른다
                flow.date_msg = flow.select_date()
            tr = flow.wait_time_ready()       # 제품과 같이: 고른 날짜의 회차가 골라진 순간 (안전장치)
            events.append([int(time.time() * 1000), "-", "time_ready", tr])
            cyc = self.click_once(d, flow, rec, events, n, st)   # 기록 수집(poll)은 클릭 뒤에 — 클릭이 늦어지지 않게
            cyc.update(path="A 미리 고름" if pre_selected else "B 오픈 뒤 고름(안전장치)", time_ready_ms=tr.get("wait_ms"),
                       time_ok=tr.get("ok"))
            cyc["variant"] = var if n > 1 else None    # 이 회차 전에 적용한 조건 (1회차는 오픈 직후 클릭)
            events.append([int(time.time() * 1000), "-", "cycle", cyc])
            self.status(f"[{name}] {n}회차 [{cyc['path']}] 오픈감지→클릭 {cyc.get('detect_to_click_ms')}ms · 회차확인 "
                        f"{cyc.get('time_ready_ms')}ms · 안내창 {cyc.get('alerts')}번 · 클릭→대기열 {cyc.get('click_to_queue_ms')}ms")
            self.status(f"[{name}] {n}회차: {cyc['outcome']}" + (f" (대기열 {cyc['queue_sec']}초, 첫 순번 {cyc['first_count']})"
                                                                 if cyc.get("queue_sec") is not None else "")
                        + (f", 대기열 끝나고 {cyc['late_sec']}초 뒤 창" if cyc.get("late_sec") else "")
                        + f" — 결과까지 {cyc.get('outcome_sec')}초" + (f" [조건 {cyc['variant']}]" if cyc["variant"] else ""))
            if cyc["outcome"] == "free" and self.free_found is None:
                self.free_found = (name, n)
                self.status(f"[{name}] {n}회차에 대기열 없이 예매창이 열림 → 실험 종료")
                self.stop.set()
            if not self.repeat or self.stop.is_set():
                return
            var = self.variants[(vstart + n) % len(self.variants)]   # 다음 회차 조건
            self.reset(d, flow, rec, url_ok=cyc["outcome"] != "login" and not var["reload"])
            end = time.time() + var["gap"]
            while time.time() < end and not self.stop.is_set():
                rec.poll()
                time.sleep(0.2)
            if self.stop.is_set():
                return

    def click_once(self, d, flow: AssistFlow, rec: Recorder, events: list, n: int, st: dict) -> dict:
        """[예매하기] 1번 → 결과가 날 때까지 기록. 결과 요약(dict)."""
        from selenium.common.exceptions import ElementClickInterceptedException
        from selenium.webdriver.common.by import By
        # 제품의 테스트 클릭 그대로 (안내창이 뜨면 확인 → 다시, 대기열·예매창이 나오면 멈춤) — 2026-12-07 사용자: A/B 비교
        r = flow.click_reserve()
        t = r.get("first_click_ms") or int(time.time() * 1000)
        detect = st.get("now")
        events.append([t, "-", "measure_click", {"n": n, "detect": detect, "openAt": st.get("openAt"), "reserve": r}])
        cyc = {"n": n, "click": t, "queue_start": None, "first_count": None, "last_count": None, "queue_sec": None,
               "outcome": None, "outcome_sec": None, "detail": None,
               "detect_to_click_ms": (t - detect) if (detect and r.get("first_click_ms")) else None,
               "tries": r.get("tries"), "alerts": r.get("alerts"), "reaction": r.get("reaction")}
        if not r.get("first_click_ms"):
            cyc.update(outcome="blocked", outcome_sec=0, detail=r.get("reaction"))
            return cyc
        i0 = len(events)
        new_tabs: set = set()
        end, done_at, q_end_at = time.time() + QUEUE_MAX, None, None
        while time.time() < end and rec.poll():
            for e in events[i0:]:
                k, v = e[2], e[3]
                if k == "queue_start" and cyc["queue_start"] is None:
                    cyc["queue_start"] = e[0]
                elif k == "queue":
                    c = (v or {}).get("count")
                    cyc["first_count"] = cyc["first_count"] or c
                    cyc["last_count"] = c
                elif k == "queue_start":
                    q_end_at = None
                elif k == "queue_end":
                    q_end_at = e[0] / 1000
                    if cyc["queue_start"]:
                        cyc["queue_sec"] = round((e[0] - cyc["queue_start"]) / 1000, 1)
                if k == "new_window":
                    new_tabs.add(e[1])
                if cyc["outcome"] is None:
                    u = str((v or {}).get("url", v) if isinstance(v, dict) else v)
                    if k == "alert_open":   # 안내창 (기록기가 한 번 기록 — 측정 창이라 다음 회차 전에 확인을 누른다)
                        cyc["outcome"], cyc["detail"] = "alert", str(v)
                        if cyc["queue_start"] and cyc["queue_sec"] is None:   # 안내창이 뜨면 기록이 멈추므로 대기열 시간을 여기서 끊는다
                            cyc["queue_sec"] = round((e[0] - cyc["queue_start"]) / 1000, 1)
                    elif k in ("window_change", "page", "new_window") and "login" in u.lower():
                        cyc["outcome"], cyc["detail"] = "login", u[:200]
                    elif k in ("new_window", "window_change") and e[1] in new_tabs and u and not u.startswith("about:"):
                        # 클릭 뒤 새로 생긴 창이 주소를 얻으면 예매창 (팝업은 about:blank 로 생긴 뒤 주소가 바뀐다)
                        cyc["outcome"], cyc["detail"] = ("booking" if cyc["queue_start"] else "free"), u[:200]
                        if q_end_at:
                            cyc["late_sec"] = round(e[0] / 1000 - q_end_at, 1)
                    if cyc["outcome"]:
                        cyc["outcome_sec"] = round((e[0] - t) / 1000, 3)
            i0 = len(events)
            if cyc["outcome"] is None:
                now = time.time()
                if cyc["queue_start"] is None and now - t / 1000 > NO_REACTION_SEC:
                    cyc["outcome"], cyc["outcome_sec"] = "no_reaction", round(now - t / 1000, 3)
            if cyc["outcome"] and done_at is None:
                done_at = time.time()
            if done_at and time.time() - done_at > 3 or self.stop.is_set():
                break
            time.sleep(0.05)
        if cyc["queue_start"] and cyc["queue_sec"] is None:
            cyc["queue_sec"] = round(time.time() - cyc["queue_start"] / 1000, 1)
        cyc["outcome"] = cyc["outcome"] or ("stopped" if self.stop.is_set() else "timeout")
        if cyc["queue_start"]:
            cyc["click_to_queue_ms"] = cyc["queue_start"] - t
        return cyc

    def reset(self, d, flow: AssistFlow, rec: Recorder, url_ok: bool) -> None:
        """다음 클릭 준비: 안내창 확인 → 다른 창(예매창·로그인 창) 닫기 → 공연 페이지가 아니면 제품 방식으로 다시 열기."""
        try:
            d.switch_to.alert.accept()
        except Exception:  # noqa: BLE001
            pass
        main = flow.main_handle
        for h in list(d.window_handles):
            if h != main:
                try:
                    d.switch_to.window(h)
                    d.close()
                except Exception:  # noqa: BLE001
                    pass
        d.switch_to.window(main)
        here = d.current_url
        if not url_ok or flow.p.site.split("?")[0].rsplit("/", 1)[-1] not in here:
            flow.open_site()
        rec.poll()

    def watchdog(self) -> None:
        """창이 60초 넘게 기록을 못 가져오면(웹드라이버 호출이 돌아오지 않음) 알리고 그 스레드가 멈춘 곳을 남긴다.
        2026-12-07 장시간 리허설에서 클릭 창 2개가 약 22~25분 뒤 아무 오류 없이 멈춘 일이 있어 추가."""
        import sys as _sys
        told: dict = {}
        while not self.stop.is_set():
            time.sleep(15)
            for name, rec in list(self.recs.items()):
                idle = time.time() - rec.beat
                if idle < 60:
                    told.pop(name, None)
                    continue
                if told.get(name, 0) >= 2 or (name in told and idle < 300):
                    continue
                told[name] = told.get(name, 0) + 1
                self.status(f"[{name}] 응답 없음 {idle:.0f}초 — 멈춘 위치를 hang_{name}.txt 에 남김")
                th = next((t for t in threading.enumerate() if t.name == name), None)
                fr = th and _sys._current_frames().get(th.ident)
                if fr is not None:
                    (self.out / f"hang_{name}_{told[name]}.txt").write_text(
                        "".join(traceback.format_stack(fr)), encoding="utf-8")

    def save(self) -> None:
        with self.lock:
            (self.out / "results.json").write_text(json.dumps(self.results, ensure_ascii=False), encoding="utf-8")
            rows = ["창,계정,회차,경로,오픈감지→클릭(ms),회차확인(ms),안내창,클릭횟수,클릭→대기열(ms),클릭,결과,결과까지(초),"
                    "대기열 시작(+초),대기열(초),첫 순번,마지막 순번,대기열 끝→창(초),조건,내용"]
            f = lambda ms: datetime.fromtimestamp(ms / 1000).strftime("%H:%M:%S.%f")[:-3] if ms else ""
            for name, r in self.results.items():
                for e in r.get("events", []):
                    if e[2] == "cycle":
                        c = e[3]
                        qs = round((c["queue_start"] - c["click"]) / 1000, 3) if c.get("queue_start") else ""
                        rows.append(",".join(str(x).replace(",", " ") for x in (
                            name, r.get("account", ""), c["n"], c.get("path", ""), c.get("detect_to_click_ms", ""), c.get("time_ready_ms", ""),
                            c.get("alerts", ""), c.get("tries", ""), c.get("click_to_queue_ms", ""), f(c["click"]), c["outcome"], c.get("outcome_sec"), qs, c.get("queue_sec") or "",
                            c.get("first_count") or "", c.get("last_count") or "", c.get("late_sec") or "",
                            (f"간격{c['variant']['gap']}초" + ("·다시불러오기" if c['variant']['reload'] else "")) if c.get("variant") else "오픈 직후",
                            (c.get("detail") or "")[:80])))
            (self.out / "cycles.csv").write_text("\n".join(rows) + "\n", encoding="utf-8-sig")


class _ThreadLog(logging.Handler):
    """보조 흐름 로그를 그 창 기록으로 (해당 스레드 것만)."""
    def __init__(self, name, events):
        super().__init__()
        self.thread, self.events = threading.current_thread().name, events

    def emit(self, r):
        if threading.current_thread().name == self.thread:
            self.events.append([int(r.created * 1000), "-", "log", r.getMessage()])


def make_plan(pairs: int, clicks: int, click_profile: str | None = None) -> list:
    plan = [(f"{n}_{chr(97 + i)}", k, o) for i in range(pairs) for n, k, o in BASE_PLAN]
    # 클릭 창: 화면/헤드리스를 번갈아, 조건 시작 위치를 창마다 다르게
    # 조건 A(사전 노출 때 미리 고름)/B(오픈 뒤 고름 → 회차 확인 안전장치)를 번갈아 — 2026-12-07 사용자 요청
    plan += [(f"클릭_{chr(97 + i)}_{'A' if i % 2 == 0 else 'B'}", "click",
              dict(headless=bool((i // 2) % 2), vstart=i, preselect=(i % 2 == 0))) for i in range(clicks)]
    return plan


def copy_profiles(run: "Run", plan: list, profile: str) -> list:
    """런처 프로필의 크롬 폴더를 클릭 창마다 복사 (같은 계정·로그인 상태로 여러 창). 캐시·잠금 파일은 뺀다.
    profile 에 쉼표로 여러 개를 주면 A/B 한 쌍씩 번갈아 배정한다 (2026-12-07 사용자: 멜론·카카오 계정 둘 다)."""
    import shutil
    from app.paths import chrome_profile_dir
    names = [x.strip() for x in profile.split(",") if x.strip()]
    srcs = [Path(chrome_profile_dir(n)) for n in names]
    for n, src in zip(names, srcs):
        if not src.exists():
            raise SystemExit(f"프로필 크롬 폴더가 없습니다: {src} (런처에서 한 번 실행해 로그인해 두세요)")
    ign = shutil.ignore_patterns("Singleton*", "lockfile", "*Cache*", "Crashpad", "BrowserMetrics*", "*.tmp")
    out, i = [], 0
    for name, kind, opts in plan:
        if kind == "click":
            k = (i // 2) % len(names)
            i += 1
            src = srcs[k]
            dst = run.out / "_profiles" / name
            try:
                shutil.copytree(src, dst, ignore=ign, dirs_exist_ok=True)
            except shutil.Error as e:   # 크롬이 열려 있어 잠긴 파일 등
                run.status(f"[{name}] 프로필 복사 중 건너뛴 파일 {len(e.args[0])}개 (크롬이 열려 있으면 로그인이 안 따라올 수 있음)")
            opts = dict(opts, user_data_dir=str(dst), account=names[k])
            run.status(f"[{name}] 계정 프로필: {names[k]}")
        out.append((name, kind, opts))
    run.status(f"프로필 {names} 복사 완료 → 클릭 창 {i}개")
    return out


def rehearsal_plan(plan: list, repeat: bool, cases: list | None = None) -> list:
    """리허설: 클릭 창마다 가상 케이스를 하나씩 (반복 모드일 때). 로그인 프로필은 쓰지 않는다."""
    out, i = [], 0
    for name, kind, opts in plan:
        o = dict(opts, profile=None, user_data_dir=None)
        if kind == "click" and repeat:
            cases = cases or REHEARSAL_CASES
            extra, expect = cases[i % len(cases)]
            o.update(extra=extra, expect=expect)
            i += 1
        elif kind == "click":
            o.update(extra="&queue=4000")   # 대기열 4초 흉내 (클릭 창이 대기열 → 예매창 흐름을 기록하는지 점검)
        out.append((name, kind, o))
    return out


def launch(run: Run, plan: list, gap: float) -> list:
    threading.Thread(target=run.watchdog, name="watchdog", daemon=True).start()
    threads = []
    for name, kind, opts in plan:
        t = threading.Thread(target=run.window, args=(name, kind, opts), name=name, daemon=True)
        t.start()
        threads.append(t)
        time.sleep(gap)
    return threads


# ---------- 리허설 (가짜 사전 노출 페이지) ----------
def check(run: Run) -> list[str]:
    """창별 점검. 문제 목록 (비면 통과)."""
    problems = []
    for name, r in run.results.items():
        ev = r["events"]
        kinds = {e[2] for e in ev}
        if r.get("error"):
            problems.append(f"{name}: 오류 {r['error'].strip().splitlines()[-1][:120]}")
            continue
        if r["kind"] == "assist":
            if not any(e[2] == "notify" and "예매 오픈!" in str(e[3]) for e in ev):
                problems.append(f"{name}: '예매 오픈!' 알림 없음")
            if not any(e[2] == "log" and "날짜 선택 완료" in str(e[3]) for e in ev):
                problems.append(f"{name}: 날짜 미리 선택 기록 없음")
        else:
            if "page" not in kinds:
                problems.append(f"{name}: 기록기 동작 안 함")
            if not any(e[2] == "layer_closed" for e in ev) and any(e[2] == "layer" for e in ev):
                problems.append(f"{name}: 예매 안내 레이어가 닫히지 않음")
            if not any(e[2] == "dates" for e in ev) and not any(e[2] == "state" and (e[3] or {}).get("dates") for e in ev):
                problems.append(f"{name}: 날짜 표시 기록 없음")
            if r["kind"] == "click":
                if "measure_click" not in kinds or "click" not in kinds:
                    problems.append(f"{name}: 클릭 기록 없음")
                cycles = [e[3] for e in ev if e[2] == "cycle"]
                expect = r.get("expect")
                c1 = cycles[0] if cycles else {}
                want_path = "A" if r.get("preselect", True) else "B"
                if c1 and not str(c1.get("path", "")).startswith(want_path):
                    problems.append(f"{name}: 1회차 경로 {c1.get('path')} (기대 {want_path})")
                if c1 and c1.get("outcome") not in ("login", "blocked") and ((c1.get("tries") or 1) > 1 or not c1.get("time_ok")):
                    # 다시 누른 적이 없어야 한다 (회차 미선택 안내창 → 재클릭). 공연 확인창처럼 확인만 누르고 끝난 안내창은 괜찮다
                    problems.append(f"{name}: 1회차 클릭 {c1.get('tries')}번(안내창 {c1.get('alerts')}번)·회차 확인 {c1.get('time_ok')}")
                if c1 and want_path == "A" and (c1.get("detect_to_click_ms") is None or c1["detect_to_click_ms"] > 100):
                    problems.append(f"{name}: 미리 고른 창인데 오픈 감지→클릭 {c1.get('detect_to_click_ms')}ms")
                if expect:   # 반복 모드: 케이스별 결과 순서
                    got = [c["outcome"].split(":")[0] for c in cycles]
                    if got[:len(expect)] != expect:
                        problems.append(f"{name}: 회차 결과 {got} (기대 {expect})")
                    need_q = [c for c, x in zip(cycles, expect) if x not in ("login", "free")]
                    if not all(c.get("queue_start") and c.get("first_count") for c in need_q):
                        problems.append(f"{name}: 회차별 대기열 기록 없음 {need_q}")
                    if "late=" in r.get("url", "") and not all((c.get("late_sec") or 0) >= 5 for c in cycles[:len(expect)]):
                        problems.append(f"{name}: 늦게 열린 예매창을 기다리지 못함 {[c.get('late_sec') for c in cycles]}")
                    if any(c["outcome"] == "free" for c in cycles) and not r.get("stopped_run"):
                        problems.append(f"{name}: 대기열 없이 들어갔는데 실험이 끝나지 않음")
                    if r.get("variants_used") is not None and len(r["variants_used"]) < min(2, max(0, len(cycles) - 1)):
                        problems.append(f"{name}: 회차별 조건이 바뀌지 않음 {r['variants_used']}")
                else:
                    if not any(e[2] in ("new_window", "window_change") and "booking" in str(e[3]) for e in ev):
                        problems.append(f"{name}: 클릭 뒤 반응(예매창) 기록 없음")
                    if not ({"queue_start", "queue", "queue_end"} <= kinds):
                        problems.append(f"{name}: 대기열 레이어·순번 기록 없음")
            if not any(e[2] == "screenshot" for e in ev):
                problems.append(f"{name}: 스크린샷 없음")
    return problems


def rehearse(plan: list, out: Path, repeat: bool = False, soak_min: float = 0, free_check: bool = False) -> bool:
    site = ROOT / "tests" / "e2e" / "site"
    h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(site))
    h.log_message = lambda *a, **k: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    gap = 1.0
    open_ms = int((len(plan) * gap + 12) * 1000)  # 모든 창이 열린 뒤 오픈 — 모든 창이 같은 시각에 열린다 (?at=)
    at = int(time.time() * 1000) + open_ms
    # 대기열 4초 흉내 (클릭 창이 대기열 → 예매창 흐름을 기록하는지 점검)
    sub = "soak" if soak_min else "rehearsal_free" if free_check else "rehearsal"
    run = Run(f"http://127.0.0.1:{srv.server_address[1]}/preopen.html?at={at}", out / sub, repeat=bool(repeat or soak_min),
              variants=[dict(gap=10, reload=False), dict(gap=10, reload=True)] if soak_min else REHEARSAL_VARIANTS)
    cases = soak_cases(soak_min) if soak_min else FREE_CASES if free_check else None
    plan = rehearsal_plan(plan, bool(repeat or soak_min), cases)
    run.force_headless = True   # 리허설 창은 화면에 띄우지 않는다
    run.status(f"리허설 시작: 창 {len(plan)}개, 가짜 페이지 오픈까지 {open_ms / 1000:.0f}초")
    threads = launch(run, plan, gap)
    # 오픈 + 대기열(4초) + 예매창 뒤 기록 여유. 반복 모드는 케이스별 2회차까지 (정체·깜빡임·창 안 열림 판정 포함)
    end = time.time() + max(0, at / 1000 - time.time()) + (soak_min * 60 + 20 if soak_min else 45 if repeat else 14)
    while time.time() < end and not run.stop.is_set():
        time.sleep(0.5)
    stopped_by_free = run.stop.is_set()
    run.stop.set()
    for t in threads:
        t.join(timeout=30)
    run.close_all()
    for r in run.results.values():
        cyc = [e[3] for e in r["events"] if e[2] == "cycle"]
        r["variants_used"] = sorted({json.dumps(c["variant"], sort_keys=True) for c in cyc if c.get("variant")})
        r["stopped_run"] = stopped_by_free
    run.save()
    srv.shutdown()
    problems = check(run)
    for name in run.results:
        mine = [p for p in problems if p.startswith(name + ":")]
        run.status(f"점검 {'PASS' if not mine else 'FAIL'} {name}" + (" — " + " / ".join(m.split(': ', 1)[1] for m in mine) if mine else ""))
    run.status("리허설 " + ("통과" if not problems else f"실패 ({len(problems)}건) — 실전을 시작하지 않습니다"))
    return not problems


def wait_until(hhmm: str) -> None:
    h, m = map(int, hhmm.split(":"))
    target = datetime.now().replace(hour=h, minute=m, second=0, microsecond=0)
    while datetime.now() < target:
        time.sleep(min(30, max(0.2, (target - datetime.now()).total_seconds())))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="예매 오픈 실측 (리허설 통과 후 실전)")
    ap.add_argument("--url")
    ap.add_argument("--start", help="창을 열기 시작할 시각 HH:MM")
    ap.add_argument("--end", help="기록을 끝낼 시각 HH:MM")
    ap.add_argument("--pairs", type=int, default=2, help="같은 조건 창 개수 (기본 2)")
    ap.add_argument("--clicks", type=int, default=0, help="측정 전용 클릭 창 개수 (기본 0)")
    ap.add_argument("--gap", type=float, default=10, help="창을 여는 간격(초)")
    ap.add_argument("--repeat", action="store_true", help="클릭 창: 끝 시각까지 조건을 바꿔 가며 반복, 대기열 없이 들어가면 종료")
    ap.add_argument("--click-profile", help="클릭 창에 쓸 런처 프로필(로그인된 크롬) — 창마다 복사해 같은 계정으로. 쉼표로 여러 개면 A/B 한 쌍씩 번갈아")
    ap.add_argument("--time-index", type=int, help="회차 (1 = 첫째). 회차가 여러 개인 공연에서만")
    ap.add_argument("--rehearse-only", action="store_true")
    ap.add_argument("--soak", type=float, default=0, help="장시간 리허설(분, 실제 시간): 긴 대기열·반복 클릭이 끝까지 기록되는지")
    a = ap.parse_args(argv)
    from app.paths import LOGS_DIR
    out = LOGS_DIR / "_measure" / f"{datetime.now():%Y%m%d-%H%M%S}"
    plan = make_plan(a.pairs, a.clicks, a.click_profile)
    if a.soak:
        ok = rehearse(make_plan(a.pairs, max(a.clicks, 3)), out, True, a.soak)
        print(f"장시간 리허설 {'통과' if ok else '실패'}. 기록: {out / 'soak'}")
        return 0 if ok else 1
    if not rehearse(plan, out, a.repeat) or (a.repeat and not rehearse(make_plan(0, 1), out, True, free_check=True)):
        print(f"리허설 실패. 기록: {out}")
        return 1
    if a.rehearse_only:
        print(f"리허설 통과. 기록: {out / 'rehearsal'}")
        return 0
    if not (a.url and a.start and a.end):
        ap.error("실전에는 --url --start --end 가 필요합니다")
    run = Run(a.url, out / "live", repeat=a.repeat, click_profile=a.click_profile)
    if a.time_index:
        run.time_index = a.time_index - 1
    if a.click_profile:
        plan = copy_profiles(run, plan, a.click_profile)
    run.status(f"대기: {a.start} 시작, {a.end} 끝, 창 {len(plan)}개")
    wait_until(a.start)
    try:
        run.results["_offset_start_ms"] = {"kind": "meta", "events": [], "value": server_offset(a.url)}
    except Exception as e:  # noqa: BLE001
        run.status(f"서버 시계 확인 실패 {e.__class__.__name__}")
    threads = launch(run, plan, a.gap)
    run.status("모든 창 열림")
    eh, em = map(int, a.end.split(":"))
    end_t = datetime.now().replace(hour=eh, minute=em, second=0, microsecond=0)
    while datetime.now() < end_t and not run.stop.is_set():   # 대기열 없이 들어가면 그 자리에서 끝
        run.stop.wait(15)
        run.save()
    if run.free_found:
        run.status(f"실험 종료: {run.free_found[0]} {run.free_found[1]}회차에 대기열 없이 입장")
    run.stop.set()
    for t in threads:
        t.join(timeout=30)
    run.close_all()
    try:
        run.results["_offset_end_ms"] = {"kind": "meta", "events": [], "value": server_offset(a.url, 4)}
    except Exception:  # noqa: BLE001
        pass
    run.save()
    run.status(f"끝. 기록: {out / 'live'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
