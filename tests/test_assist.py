"""보조 흐름을 가짜 브라우저로 검증한다: 감지·알림이 맞게 나가고, 예매하기·좌석 등은 절대 클릭하지 않는지."""
import threading

import pytest
from selenium.common.exceptions import NoSuchElementException, NoSuchFrameException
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


class FakeDriver:
    """tick = sleep 호출 횟수. 시나리오는 tick 기준으로 진행된다."""

    def __init__(self, open_at=3, window_at=6, captcha=(7, 9), seats_at=11, close_at=15, stop_at=17, stop=None):
        self.tick = 0
        self.clicks, self.visited = [], []
        self.handles = ["main"]
        self.cur_handle = "main"
        self.in_frame = False
        self.cfg = dict(open_at=open_at, window_at=window_at, captcha=captcha, seats_at=seats_at,
                        close_at=close_at, stop_at=stop_at)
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

    def find_element(self, by=None, value=None):
        if self.cur_handle == "main":
            if value == "noticeAlert_layerpopup_cookie":
                return FakeEl(self, value)
            if value == "ticketReservation_Btn" and self.tick >= self.cfg["open_at"]:
                return FakeEl(self, value)
            if value == "box_list_date" and self.tick >= self.cfg["open_at"]:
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

    def execute_script(self, js):
        assert self.in_frame and "querySelectorAll('rect')" in js and "click" not in js
        return 5 if self.tick >= self.cfg["seats_at"] else 0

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

    return AssistFlow(drv, p, n, sleep=sleep, clock=lambda: clock["t"], stop=stop), n


def test_full_flow_notifies_and_never_clicks_booking_or_seats():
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
    flow, n = make(drv, stop)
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

    # 런처 단계 표시용 줄: 1 → 2 → 3 → 4(예매하기) → 예매창에서 보안문자(4)·좌석(5)
    lg.removeHandler(h)
    lg.setLevel(old)
    stages = [r.getMessage() for r in records if r.getMessage().startswith("[단계 ")]
    assert stages[:4] == ["[단계 1/5] 접속·로그인", "[단계 2/5] 오픈 감지", "[단계 3/5] 날짜 선택", "[단계 4/5] 예매하기"]
    assert "[단계 4/5] 보안문자" in stages and "[단계 5/5] 좌석·결제" in stages  # 예매창을 닫으면 다시 4(예매하기)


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
