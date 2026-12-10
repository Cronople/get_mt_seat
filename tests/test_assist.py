"""보조 흐름을 가짜 브라우저로 검증한다: 감지·알림이 맞게 나가고, 예매하기·좌석 등은 절대 클릭하지 않는지."""
import threading
import types

import pytest
from selenium.common.exceptions import (NoAlertPresentException, NoSuchElementException, NoSuchFrameException,
                                        UnexpectedAlertPresentException)
from selenium.webdriver.common.by import By

from app.config import Profile
from app.core.assist import AssistFlow, Stopped


class FakeEl:
    def __init__(self, drv, key, style=None, children=None, text=""):
        self.drv, self.key, self.style, self.children, self.text = drv, key, style, children or {}, text

    def is_displayed(self):
        return True

    def click(self):
        self.drv.clicks.append(self.key)
        if self.key.startswith("date") and self.drv.date_clicked_at is None:
            self.drv.date_clicked_at = self.drv.tick

    def get_dom_attribute(self, name):
        return self.style() if (name == "style" and callable(self.style)) else self.style

    def find_elements(self, by=None, value=None):
        return self.children.get(value, [])

    def find_element(self, by=None, value=None):
        found = self.children.get(value, [])
        if not found:
            raise NoSuchElementException(value)
        return found[0]


class _SwitchTo:
    def __init__(self, d):
        self.d = d

    def window(self, h):
        assert h in self.d.handles
        self.d.cur_handle = h

    def frame(self, f):
        if not self.d._booking_page():
            raise NoSuchFrameException(f)
        self.d.in_frame = True

    def default_content(self):
        self.d.in_frame = False

    @property
    def alert(self):
        t = self.d._alert()
        if t is None:
            raise NoAlertPresentException()
        return types.SimpleNamespace(text=t, accept=self.d._accept_alert)


class FakeDriver:
    """tick = sleep 호출 횟수. 시나리오는 tick 기준으로 진행된다."""

    def __init__(self, open_at=3, window_at=6, captcha=(7, 9), seats_at=11, close_at=15, stop_at=17, stop=None,
                 preopen_at=None, url="https://ticket.melon.com/performance/index.htm?prodId=1", logged_out_at=None,
                 queue=None, alert=None, time_state=None):
        self.tick = 0
        self.clicks, self.visited = [], []
        self.handles = ["main"]
        self.cur_handle = "main"
        self.in_frame = False
        self.cfg = dict(open_at=open_at, window_at=window_at, captcha=captcha, seats_at=seats_at,
                        close_at=close_at, stop_at=stop_at, preopen_at=preopen_at, logged_out_at=logged_out_at,
                        queue=queue, alert=alert, time_state=time_state)
        self.url = url
        self.date_clicked_at = None
        self.stop = stop
        self.switch_to = _SwitchTo(self)
        self.dates = [FakeEl(self, f"date{i}") for i in range(3)]

    # 시나리오 진행
    def advance(self, _sec):
        self.tick += 1
        c = self.cfg
        if self.tick == c["window_at"]:
            self.handles.append("booking")  # 사용자가 예매하기를 누른 상황
        if self.tick == c["close_at"] and "booking" in self.handles:
            self.handles.remove("booking")
            self.cur_handle = "main"
        if self.tick >= c["stop_at"] and self.stop:
            self.stop.set()

    def _booking_page(self):
        return self.cur_handle == "booking"

    # WebDriver API
    @property
    def window_handles(self):
        return list(self.handles)

    @property
    def current_window_handle(self):
        return self.cur_handle

    def get(self, url):
        self.visited.append(url)

    def _alert(self):
        """사이트 안내창 (alert=(시작 tick, 끝 tick, 문구)): 떠 있는 동안 스크립트·요소 조작이 막힌다."""
        a = self.cfg.get("alert")
        return a[2] if a and a[0] <= self.tick < a[1] and not getattr(self, "alert_accepted", False) else None

    def _accept_alert(self):
        self.alert_accepted = True

    def _blocked(self):
        if self._alert() is not None:
            raise UnexpectedAlertPresentException(alert_text=self._alert())

    def find_element(self, by=None, value=None):
        self._blocked()
        if self.cur_handle == "main":
            if value == "noticeAlert_layerpopup_cookie":
                return FakeEl(self, value)
            if value == "ticketReservation_Btn" and self.tick >= self.cfg["open_at"]:
                return FakeEl(self, value)
            if value == "box_list_date" and self._dates_visible():
                return FakeEl(self, value, children={"item_date": self.dates})
            if value == "#section_time .box_type_list" and self.tick >= self.cfg["open_at"]:
                return FakeEl(self, value)
        elif not self.in_frame and value == "certification":
            a, b = self.cfg["captcha"]
            return FakeEl(self, value, style=lambda: "display: block;" if a <= self.tick < b else "display: none;")
        raise NoSuchElementException(value)

    def find_elements(self, by=None, value=None):
        try:
            return [self.find_element(by, value)]
        except NoSuchElementException:
            return []

    def _dates_visible(self):
        pre = self.cfg["preopen_at"]
        return self.tick >= (pre if pre is not None else self.cfg["open_at"])

    def _state(self):
        """실제 페이지의 __gmsState() 결과를 흉내 낸다 (사전 노출: 날짜·버튼이 오픈 전에 보이지만 open=False)."""
        c = self.cfg
        opened = self.tick >= c["open_at"]
        pre = c["preopen_at"] is not None and self.tick >= c["preopen_at"]
        lo = c["logged_out_at"] is not None and self.tick >= c["logged_out_at"]
        return {"open": opened, "btn": opened or pre, "enabled": opened or pre, "preopen": pre, "dates": 3 if (opened or pre) else 0,
                "openAt": 1000, "now": 1000 + self.tick, "loggedOut": lo, "url": self.url, "notice": False}

    def set_script_timeout(self, sec):
        pass

    def execute_script(self, js, *args):
        self._blocked()
        if "__gmsPerfDay" in js:
            return "2027010" + str(args[0] + 1)
        if "__gmsQueue" in js:
            qa = self.cfg.get("queue")
            on = bool(qa) and qa[0] <= self.tick < qa[1] and self.cur_handle == "main"
            return {"on": on, "count": str(max(1, 50 - self.tick)), "timeLeft": "10초", "__gmsQueue": 1}
        if "__gmsState" in js:
            assert "click" not in js
            return self._state()
        if "captchaImg" in js or "__gmsCap" in js:   # 런처 보안문자 카드용 그림·오답 문구 (가짜 창엔 그림 없음)
            return None
        if "__gmsPay" in js:   # 결제·완료 감지: 듣기만 함 (사용자는 [좌석 선택 완료]를 안 누름)
            return {"next": 0, "seat": True, "done": False}
        assert self.in_frame and "querySelectorAll('rect')" in js and "click" not in js
        return 5 if self.tick >= self.cfg["seats_at"] else 0

    def execute_async_script(self, js, *args):
        self._blocked()
        if "__gmsTime" in js:   # 회차 선택 확인: 기본은 날짜를 골랐으면 회차 1개가 골라진 것으로
            return dict(self.cfg.get("time_state") or {"ok": True, "ms": 0, "times": 1}, __gmsTime=1)
        assert "__gmsState" in js and "click" not in js
        return self._state()

    def save_screenshot(self, path):
        return True


class Rec:
    def __init__(self):
        self.msgs = []

    def send(self, text, wait=False):
        self.msgs.append(text)
        return []


def make(drv, stop, **kw):
    p = Profile(name="t", site="https://ticket.melon.com/performance/index.htm?prodId=1", date_index=1,
                seat_notify_cooldown=5, **kw)
    n = Rec()
    clock = {"t": 0.0}

    def sleep(sec):
        clock["t"] += sec
        drv.advance(sec)

    return AssistFlow(drv, p, n, sleep=sleep, clock=lambda: clock["t"], stop=stop, clock_check=False), n


@pytest.mark.parametrize("watch", ["즉시", "간격"])
def test_full_flow_notifies_and_never_clicks_booking_or_seats(watch):
    import logging
    records = []
    h = logging.Handler()
    h.emit = records.append
    lg = logging.getLogger("core.assist")
    lg.addHandler(h)
    old = lg.level
    lg.setLevel(logging.INFO)
    stop = threading.Event()
    drv = FakeDriver(stop=stop)
    flow, n = make(drv, stop, open_watch=watch)
    with pytest.raises(Stopped):
        flow.run()

    # 클릭한 것: 공지 팝업 닫기, 선택한 날짜(2번째)뿐
    assert drv.clicks == ["noticeAlert_layerpopup_cookie", "date1"]
    assert "ticketReservation_Btn" not in drv.clicks
    assert drv.visited == ["https://ticket.melon.com/performance/index.htm?prodId=1"]

    msgs = n.msgs
    assert "준비 완료" in msgs[0]
    assert "예매 오픈" in msgs[1] and "2번째 날짜 선택 완료" in msgs[1] and "직접 누르세요" in msgs[1]
    assert "보안문자" in msgs[2]
    assert "좌석 5석" in msgs[3]
    assert len(msgs) == 4  # 좌석 알림은 0→N 변화 때 한 번만

    # 런처 단계 표시용 줄 (8단계): 1 → 2 → 4(날짜 선택·예매진입) → 예매창에서 보안문자(5)·좌석 탐색(6)
    lg.removeHandler(h)
    lg.setLevel(old)
    stages = [r.getMessage() for r in records if r.getMessage().startswith("[단계 ")]
    assert stages[:3] == ["[단계 1/8] 접속·로그인", "[단계 2/8] 오픈 대기", "[단계 4/8] 날짜 선택·예매진입"]
    assert "[단계 5/8] 보안문자" in stages and "[단계 6/8] 좌석 탐색" in stages
    assert stages.count("[단계 4/8] 날짜 선택·예매진입") >= 2   # 예매창을 닫으면 다시 4


def test_no_date_selection_when_unset():
    stop = threading.Event()
    drv = FakeDriver(stop=stop, stop_at=8)
    flow, n = make(drv, stop)
    flow.p.date_index = None
    with pytest.raises(Stopped):
        flow.run()
    assert drv.clicks == ["noticeAlert_layerpopup_cookie"]
    assert "날짜는 직접 선택하세요" in n.msgs[1]


def test_browser_closed_stops_cleanly():
    stop = threading.Event()
    drv = FakeDriver(open_at=99, stop=None)
    flow, n = make(drv, stop)
    orig = drv.advance

    def advance(sec):
        orig(sec)
        if drv.tick == 4:
            drv.handles.clear()  # 사용자가 크롬을 닫음

    drv.advance = advance
    with pytest.raises(Stopped, match="닫힘"):
        flow.run()


def test_missing_site_is_config_error():
    stop = threading.Event()
    flow, _ = make(FakeDriver(), stop)
    flow.p.site = ""
    with pytest.raises(ValueError, match="공연 페이지"):
        flow.run()


@pytest.mark.parametrize("watch", ["즉시", "간격"])
def test_preopen_dates_selected_early_but_notify_only_when_clickable(watch):
    """사전 노출(오픈 전 날짜·버튼 표시): 날짜는 미리 고르고, '예매 오픈' 알림은 실제 오픈 뒤에만 (C·A)."""
    stop = threading.Event()
    drv = FakeDriver(preopen_at=2, open_at=6, window_at=9, captcha=(10, 11), seats_at=12, close_at=99, stop_at=14, stop=stop)
    flow, n = make(drv, stop, open_watch=watch)
    sent = []
    orig = n.send
    n.send = lambda text, wait=False: (sent.append((drv.tick, text)), orig(text, wait))[1]
    with pytest.raises(Stopped):
        flow.run()
    assert drv.date_clicked_at is not None and drv.date_clicked_at < 6   # 오픈 전에 날짜 선택
    open_msgs = [(t, m) for t, m in sent if "예매 오픈!" in m]
    assert len(open_msgs) == 1 and open_msgs[0][0] >= 6                 # 알림은 오픈 뒤
    assert "ticketReservation_Btn" not in drv.clicks


def test_session_checks_notify_once():
    """D: 로그인 풀림·페이지 이탈은 한 번씩만 알린다."""
    stop = threading.Event()
    drv = FakeDriver(open_at=99, stop_at=60, stop=stop, logged_out_at=5)
    flow, n = make(drv, stop, login_id="someone", login_pw="pw", open_watch="간격", open_check_interval=1)
    flow.prepare = lambda: None
    with pytest.raises(Stopped):
        flow.run()
    assert sum("로그인이 풀린" in m for m in n.msgs) == 1
    drv2 = FakeDriver(open_at=99, stop_at=40, stop=threading.Event(), url="https://ticket.melon.com/main/index.htm")
    drv2.stop = stop2 = threading.Event()
    flow2, n2 = make(drv2, stop2, open_watch="간격", open_check_interval=1)
    flow2.prepare = lambda: None
    with pytest.raises(Stopped):
        flow2.run()
    assert sum("벗어났습니다" in m for m in n2.msgs) == 1


def test_queue_layer_is_logged_while_waiting_for_booking_window():
    """대기열 레이어가 보이는 동안 '대기열' 단계·순번을 기록하고, 예매창이 열리면 이어서 감시한다 (예매하기는 누르지 않음)."""
    import logging
    records = []
    h = logging.Handler()
    h.emit = records.append
    lg = logging.getLogger("core.assist")
    lg.addHandler(h)
    lg.setLevel(logging.INFO)
    try:
        stop = threading.Event()
        drv = FakeDriver(open_at=3, queue=(4, 40), window_at=40, captcha=(41, 42), seats_at=44, close_at=99, stop_at=46, stop=stop)
        flow, n = make(drv, stop, open_watch="간격")
        with pytest.raises(Stopped):
            flow.run()
    finally:
        lg.removeHandler(h)
    msgs = [r.getMessage() for r in records]
    assert "[단계 3/8] 입장 대기열" in msgs
    assert any(m.startswith("대기열 진입") for m in msgs) and any("대기열 통과" in m for m in msgs)
    assert "ticketReservation_Btn" not in drv.clicks


def _logs():
    import logging
    records = []
    h = logging.Handler()
    h.emit = records.append
    lg = logging.getLogger("core.assist")
    lg.addHandler(h)
    lg.setLevel(logging.INFO)
    return records, lambda: lg.removeHandler(h)


def test_queue_ends_without_booking_window_notifies_once():
    """대기열 레이어가 사라졌는데 5초 안에 예매창이 안 열리면 한 번 알리고 계속 지켜본다 — 다시 누르라고 하지 않는다
    (2026-12-07 사용자: 다시 누르면 대기열이 처음부터라 위험). 늦게라도 창이 열리면 이어서 감시."""
    records, done = _logs()
    try:
        stop = threading.Event()
        drv = FakeDriver(open_at=3, queue=(4, 10), window_at=60, captcha=(61, 62), seats_at=64, close_at=99, stop_at=66, stop=stop)
        flow, n = make(drv, stop, open_watch="간격")
        with pytest.raises(Stopped):
            flow.run()
    finally:
        done()
    msgs = [r.getMessage() for r in records]
    assert sum("아직 열리지 않았습니다 - 계속 지켜봅니다" in m for m in n.msgs) == 1
    assert not any("다시 누르세요" in m for m in n.msgs)   # 다시 누르면 대기열이 처음부터라 권하지 않음
    assert any("대기열 레이어 사라짐" in m for m in msgs)
    assert any("대기열 통과" in m and "대기열이 끝나고" in m for m in msgs)   # 늦게 열린 창도 계속 지켜보다 이어서 감시
    assert any("보안문자" in m for m in n.msgs)
    assert "ticketReservation_Btn" not in drv.clicks


def test_alert_before_open_does_not_stop_flow():
    """오픈 전에 예매하기를 눌러 '오픈 전' 안내창이 떠도 흐름이 멈추지 않고, 닫히면 날짜 선택·오픈 알림을 이어 간다."""
    records, done = _logs()
    try:
        stop = threading.Event()
        drv = FakeDriver(open_at=8, preopen_at=2, alert=(2, 6, "티켓 오픈 전입니다"), window_at=12, captcha=(13, 14),
                         seats_at=16, close_at=99, stop_at=18, stop=stop)
        flow, n = make(drv, stop, open_watch="간격")
        with pytest.raises(Stopped):
            flow.run()
    finally:
        done()
    msgs = [r.getMessage() for r in records]
    assert sum("사이트 안내창 표시: 티켓 오픈 전입니다" in m for m in msgs) == 1
    assert any("예매 오픈!" in m and "2번째 날짜 선택 완료" in m for m in n.msgs)
    assert not any("사이트 안내창" in m for m in n.msgs)   # 사용자가 직접 누른 것이라 알림은 보내지 않음
    assert drv.alert_accepted                              # 예매 전 단계 안내창은 프로그램이 확인을 눌러 닫는다


def test_alert_while_waiting_for_booking_window_is_notified_once():
    """대기열 중·뒤에 뜬 사이트 안내창(예: 접속자가 많아…)은 확인을 눌러 닫고 한 번 알린다 (2026-12-07 사용자 요청)."""
    stop = threading.Event()
    drv = FakeDriver(open_at=3, queue=(4, 8), alert=(8, 20, "접속자가 많아 잠시 후 다시 시도해 주세요."), window_at=50,
                     captcha=(51, 52), seats_at=54, close_at=99, stop_at=56, stop=stop)
    flow, n = make(drv, stop, open_watch="간격")
    with pytest.raises(Stopped):
        flow.run()
    assert sum("사이트 안내창 '접속자가 많아" in m and "닫았습니다" in m for m in n.msgs) == 1
    assert drv.alert_accepted


def test_test_click_reserve_clicks_booking_once():
    """테스트 설정(test_click_reserve)을 켜면 오픈 때 예매하기를 프로그램이 1번 누른다. 기본은 누르지 않는다 (위 테스트들)."""
    stop = threading.Event()
    drv = FakeDriver(stop=stop)
    flow, n = make(drv, stop, open_watch="간격", test_click_reserve=True)
    with pytest.raises(Stopped):
        flow.run()
    assert drv.clicks.count("ticketReservation_Btn") == 1
    assert any("[테스트] 예매하기를 자동으로 눌렀습니다" in m for m in n.msgs)


def test_open_notice_says_when_several_showtimes_need_user_choice():
    """회차가 여러 개라 자동으로 안 골라지면 알림에 '회차를 고른 뒤'를 붙인다 (그냥 누르면 '공연 날짜와 시간을 선택해주세요.')."""
    stop = threading.Event()
    drv = FakeDriver(open_at=3, window_at=200, captcha=(201, 202), seats_at=204, close_at=999, stop_at=206, stop=stop,
                     time_state={"ok": False, "times": 3, "multi": True})
    flow, n = make(drv, stop, open_watch="간격")
    with pytest.raises(Stopped):
        flow.run()
    assert any("예매 오픈!" in m and "회차가 3개" in m and "직접 고른 뒤" in m for m in n.msgs)


def test_several_showtimes_without_setting_skip_test_click():
    """회차 설정 없이 여러 개면 [테스트] 자동 클릭을 하지 않는다 (누르면 안내창만 반복)."""
    stop = threading.Event()
    drv = FakeDriver(open_at=3, window_at=200, captcha=(201, 202), seats_at=204, close_at=999, stop_at=206, stop=stop,
                     time_state={"ok": False, "times": 2, "multi": True})
    flow, n = make(drv, stop, open_watch="간격", test_click_reserve=True)
    with pytest.raises(Stopped):
        flow.run()
    assert drv.clicks.count("ticketReservation_Btn") == 0
    assert any("자동 클릭 안 함" in m for m in n.msgs)


def test_time_index_picked_is_in_open_notice():
    stop = threading.Event()
    drv = FakeDriver(open_at=3, window_at=200, captcha=(201, 202), seats_at=204, close_at=999, stop_at=206, stop=stop,
                     time_state={"ok": True, "times": 2, "label": "2회 19:00", "ms": 40})
    flow, n = make(drv, stop, open_watch="간격", time_index=1)
    with pytest.raises(Stopped):
        flow.run()
    assert any("예매 오픈!" in m and "2번째 회차(2회 19:00)" in m for m in n.msgs)
