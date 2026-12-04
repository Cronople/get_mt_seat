"""예매 보조 흐름 (2026-12-04 결정).

프로그램이 하는 일
  1. 공연 페이지 열기 → 공지 팝업 닫기 → 로그인 (기존 ticketPage.login)
  2. 열린 페이지에서 '예매하기' 버튼이 생기는지 확인 (새로고침 없음, 화면 읽기만) → 날짜 선택 → 알림
  3. 사용자가 예매창을 열면: 보안문자 표시 감지 → 알림 / 지금 보이는 좌석 배치도에 선택 가능 좌석이 생기면 → 알림

프로그램이 하지 않는 일 (사용자가 직접)
  예매하기 클릭, 보안문자 입력, 구역·좌석 클릭, 다음 단계·결제. 구역을 돌아가며 클릭해 배치도를 다시 불러오는 일도 하지 않는다.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from selenium.common.exceptions import (
    NoSuchElementException, NoSuchFrameException, NoSuchWindowException, TimeoutException, WebDriverException,
)
from selenium.webdriver.common.by import By

from ..config.model import Profile
from ..diagnostics import save_screenshot
from ..notify import Notifier
from .essentialDef import wait_element
from .ticketPage import checkDateSector, login, selectDate

log = logging.getLogger("core.assist")

# 좌석 배치도에서 선택 가능한 좌석 수 (기존 settingJS와 같은 판별: 회색·빈 칸 제외). 읽기만 하고 클릭하지 않는다.
SEAT_COUNT_JS = """
const c = document.getElementById('ez_canvas');
if (!c) return -1;
let n = 0;
c.querySelectorAll('rect').forEach(r => {
  const f = r.getAttribute('fill');
  if (f && f !== '#DDDDDD' && f !== 'none') n++;
});
return n;
"""
SEAT_FRAME_ID = "oneStopFrame"
CAPTCHA_ID = "certification"
HEARTBEAT_SEC = 60
# 진행 단계 (런처가 로그의 "[단계 n/5] 이름" 줄을 읽어 화면에 표시한다 — app/procs.py STAGE_RE)
STAGES = {1: "접속·로그인", 2: "오픈 감지", 3: "날짜 선택", 4: "예매하기", 5: "좌석·결제"}


class Stopped(Exception):
    """사용자가 중지했거나 브라우저가 닫혔을 때."""


@dataclass
class WatchState:
    captcha_visible: bool = False
    seats: int = -1          # -1: 배치도 없음
    last_seat_notice: float = -1e9
    seat_stage: bool = False  # 5단계(좌석·결제) 표시를 이미 했는지


class AssistFlow:
    def __init__(self, driver, profile: Profile, notifier: Notifier, shots_dir: Optional[Path] = None,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
                 stop: Optional[threading.Event] = None):
        self.d = driver
        self.p = profile
        self.n = notifier
        self.shots_dir = shots_dir
        self.sleep = sleep
        self.clock = clock
        self.stop = stop or threading.Event()
        self.preset = profile.to_preset_dict()
        self.main_handle: Optional[str] = None

    # ---------- 공통 ----------
    def _check_stop(self) -> None:
        if self.stop.is_set():
            raise Stopped("중지 요청")
        try:
            handles = self.d.window_handles
        except WebDriverException as e:
            raise Stopped(f"브라우저 연결 끊김: {e.__class__.__name__}") from e
        if not handles:
            raise Stopped("브라우저가 닫힘")

    @staticmethod
    def stage(n: int, text: Optional[str] = None) -> None:
        log.info("[단계 %d/5] %s", n, text or STAGES[n])

    def _wait(self, sec: float) -> None:
        self._check_stop()
        self.sleep(sec)

    # ---------- 1. 준비 ----------
    def open_site(self) -> None:
        if not self.p.site:
            raise ValueError("공연 페이지 주소(site)가 비어 있습니다. 런처에서 입력하세요.")
        self.d.get(self.p.site)
        self.main_handle = self.d.current_window_handle
        try:
            wait_element(self.d, 3, (By.ID, "noticeAlert_layerpopup_cookie"), True)
            log.debug("공지 팝업 닫음")
        except (TimeoutException, NoSuchElementException):
            log.debug("공지 팝업 없음")

    def prepare(self) -> None:
        self.stage(1)
        self.open_site()
        if self.p.login_id:
            login(self.d, self.preset)
            self.d.switch_to.window(self.main_handle)
        else:
            log.info("로그인 정보가 없어 자동 로그인을 건너뜀 (브라우저에서 직접 로그인)")
        self.n.send(f"[{self.p.name}] 준비 완료 - 예매 오픈을 기다립니다")
        log.info("준비 완료, 예매 오픈 대기")

    # ---------- 2. 오픈 감지 ----------
    def wait_open(self) -> None:
        self.stage(2)
        last_beat = self.clock()
        while checkDateSector(self.d):  # True = 예매하기 버튼 아직 없음
            if self.clock() - last_beat >= HEARTBEAT_SEC:
                log.info("[대기] 예매 오픈 대기 중...")
                last_beat = self.clock()
            self._wait(self.p.open_check_interval)
        log.info("예매하기 버튼 감지 (오픈)")

    def select_date(self) -> str:
        if self.p.date_index is None:
            return "날짜는 직접 선택하세요"
        try:
            selectDate(self.d, str(self.p.date_index))
        except (TimeoutException, NoSuchElementException, IndexError, ValueError) as e:
            log.warning("날짜 자동 선택 실패: %s", e, exc_info=True)
            return "날짜 자동 선택 실패 - 직접 선택하세요"
        # 회차 목록이 뜰 때까지 기다리지 않고 바로 알린다 (기다리면 알림이 최대 수 초 늦어짐 - e2e에서 확인).
        return f"{self.p.date_index + 1}번째 날짜 선택 완료"

    # ---------- 3. 예매창 감시 ----------
    def wait_booking_window(self) -> str:
        last_beat = self.clock()
        while True:
            self._check_stop()
            others = [h for h in self.d.window_handles if h != self.main_handle]
            if others:
                return others[-1]
            if self.clock() - last_beat >= HEARTBEAT_SEC:
                log.info("[대기] 예매창이 열리기를 기다리는 중 (예매하기는 직접 누르세요)")
                last_beat = self.clock()
            self._wait(0.3)

    def _captcha_visible(self) -> bool:
        try:
            el = self.d.find_element(By.ID, CAPTCHA_ID)
        except NoSuchElementException:
            return False
        style = el.get_dom_attribute("style") or ""
        return bool(style) and "display: none" not in style

    def _seat_count(self) -> int:
        try:
            self.d.switch_to.frame(SEAT_FRAME_ID)
        except (NoSuchFrameException, NoSuchElementException):
            return -1
        try:
            n = self.d.execute_script(SEAT_COUNT_JS)
            return int(n) if n is not None else -1
        finally:
            self.d.switch_to.default_content()

    def poll_booking_window(self, st: WatchState) -> None:
        """예매창 한 번 읽기 → 상태 변화가 있으면 알림."""
        self.d.switch_to.default_content()
        cap = self._captcha_visible()
        if cap and not st.captcha_visible:
            self.n.send(f"[{self.p.name}] 보안문자 입력이 필요합니다")
            log.info("보안문자 표시 감지")
            self.stage(4, "보안문자")
            st.seat_stage = False
        elif st.captcha_visible and not cap:
            log.info("보안문자 통과 확인")
        st.captcha_visible = cap
        if cap:
            return
        if not st.seat_stage:
            self.stage(5)
            st.seat_stage = True

        seats = self._seat_count()
        now = self.clock()
        if seats > 0 and st.seats <= 0 and now - st.last_seat_notice >= self.p.seat_notify_cooldown:
            self.n.send(f"[{self.p.name}] 지금 보이는 배치도에 선택 가능한 좌석 {seats}석 - 직접 선택하세요")
            log.info("선택 가능 좌석 %d석 감지", seats)
            st.last_seat_notice = now
        elif seats != st.seats:
            log.debug("좌석 수 변화: %s → %s", st.seats, seats)
        st.seats = seats

    def watch_booking_window(self, handle: str) -> None:
        self.d.switch_to.window(handle)
        log.info("예매창 감시 시작 (읽기만 함)")
        st = WatchState()
        while True:
            self._check_stop()
            if handle not in self.d.window_handles:
                log.info("예매창이 닫혔습니다")
                self.d.switch_to.window(self.main_handle)
                return
            try:
                self.poll_booking_window(st)
            except NoSuchWindowException:
                continue  # 다음 반복에서 닫힘 처리
            except WebDriverException as e:
                # 페이지 전환 중 일시적인 오류는 흔하다. 기록만 하고 계속 감시한다.
                log.debug("예매창 읽기 일시 오류: %s", e.__class__.__name__, exc_info=True)
            self._wait(self.p.seat_watch_interval)

    # ---------- 전체 ----------
    def run(self) -> None:
        self.prepare()
        self.wait_open()
        self.stage(3)
        date_msg = self.select_date()
        self.n.send(f"[{self.p.name}] 예매 오픈! {date_msg} - 예매하기를 직접 누르세요")
        while True:  # 사용자가 예매창을 닫고 다시 열 수 있으므로 반복
            self.stage(4)
            handle = self.wait_booking_window()
            self.watch_booking_window(handle)

    def screenshot(self, tag: str = "error") -> Optional[Path]:
        if self.shots_dir is None:
            return None
        return save_screenshot(self.d, self.shots_dir, tag)
