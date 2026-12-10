"""웹 UI 화면 (U1 NiceGUI): 런처(/)와 설치·환경 화면(/setup).

디자인: docs/design/launcher-*.html (Apple HIG 참고, 2026-12-04 사용자 결정) — 스타일은 theme.css.
- 런처: 왼쪽 프로필 목록(우클릭: 이름 변경·복제·삭제, 실행 중이면 단계·경과 시간) + 상단 [설정|실행] 전환.
  좁은 화면(≤860px)은 왼쪽 햄버거로 여는 서랍, 휴대폰 너비(≤700px)는 iOS식 상단 내비 + 하단 탭바.
- 설정↔실행 전환과 설치 화면 이동은 브라우저 방문 기록을 쌓지 않는다(location.replace) →
  [종료] 때 window.close()로 탭을 닫을 수 있다(기록이 1개인 탭만 스크립트로 닫을 수 있음). 막히면 안내 화면.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional

from nicegui import run as ng_run
from nicegui import ui
from pydantic import ValidationError

from .. import __version__, setup_env, shortcuts
from .. import zones as zones_mod
from ..config import Profile, ProfileError, ProfileStore, migrate_legacy_dir
from ..config.model import Zone
from ..notify import Notifier
from .. import chrome_proc, clock_sync
from ..paths import (DATA_DIR, LEGACY_DATA_DIR, LOGS_DIR, ROOT, captcha_answer_file, captcha_image_file, chrome_profile_dir,
                     kakao_confirm_flag, profile_log_dir)
from ..procs import DONE, ERROR, IDLE, RUNNING, STOPPING, RunManager

log = logging.getLogger("web.pages")
THEME = (Path(__file__).with_name("theme.css")).read_text(encoding="utf-8")
ORDINALS = ["첫째", "둘째", "셋째", "넷째", "다섯째", "여섯째", "일곱째", "여덟째", "아홉째", "열째",
            "열한째", "열두째", "열셋째", "열넷째", "열다섯째"]
DATE_CUSTOM = -2
DATE_OPTIONS = {0: "첫째 날", 1: "둘째 날", 2: "셋째 날", DATE_CUSTOM: "직접 입력…"}
SEAT_COUNT_OPTIONS = {1: "미선택 (1석)", 2: "2석", 3: "3석", 4: "4석"}   # 2026-12-08
PAY_METHODS = ["무통장 입금", "카카오페이 머니", "카카오페이 카드"]   # 결제 수단 (2026-12-08)
GRADE_CUSTOM = -2   # 좌석 등급: 4등급부터 직접 (2026-12-08)
GRADE_OPTIONS = {0: "1등급 (예: VIP석)", 1: "2등급 (예: 일반석)", 2: "3등급 (예: 시야제한석)", GRADE_CUSTOM: "직접 입력…"}
TIME_AUTO = -1   # 회차 자동 (None) — 선택 상자는 None 값을 다루기 번거로워 -1로
TIME_OPTIONS = {TIME_AUTO: "자동 (1개일 때)", 0: "첫째 회차", 1: "둘째 회차", 2: "셋째 회차", 3: "넷째 회차", 4: "다섯째 회차"}
MELON_HOME = "https://ticket.melon.com/"


def zone_tag(grade: int, name: str) -> str:
    return f"{zones_mod.grade_label(grade, True)} · {name or '구역 없음'}"


def day_label(i: Optional[int]) -> str:
    if i is None:
        return "날짜 직접"
    return f"{ORDINALS[i]} 날" if 0 <= i < len(ORDINALS) else f"{i + 1}번째 날"
# 실행 단계 (2026-12-08 사용자 결정 8단계 — app/core/assist.py STAGES 와 같은 순서)
STAGE_NAMES = ["접속·로그인", "오픈 대기", "입장 대기열", "날짜 선택·예매진입", "보안문자", "좌석 탐색", "결제", "완료"]
STAGE_ME = {5, 6, 7}       # 사용자가 직접 할 차례 (주황)
STAGE_WAIT = {2, 3}        # 기다리는 중 (노랑)
STAGE_TITLE = {"접속·로그인": "공연 페이지에 접속해 로그인하는 중", "오픈 대기": "예매 오픈을 기다리는 중",
               "날짜 선택·예매진입": "날짜를 고르고 예매창이 열리길 기다리는 중",
               "보안문자": "보안문자를 입력하세요", "좌석 탐색": "좌석을 고르고 [좌석 선택 완료]를 누르세요",
               "결제": "가격·할인을 고르고 결제를 진행하세요", "완료": "예매 완료 문구가 보입니다 - 예매 내역을 확인하세요",
               "입장 대기열": "대기열에서 기다리는 중 - 차례가 되면 예매창이 열립니다",
               "카카오 인증": "휴대폰 카카오톡에서 로그인을 승인하세요",
               "카카오 보안 확인": "크롬 창에서 카카오 보안 확인 문제를 직접 풀어 주세요"}
LOG_RE = re.compile(r"^(\d\d:\d\d:\d\d) \[(\w+)\] (.*)$")
LV_RANK = {"d": 0, "i": 1, "ok": 1, "w": 2, "e": 3}
LOG_FILTERS = {1: "모두", 2: "경고·오류", 3: "오류"}
MAX_LOG_ROWS = 400

CLOSE_JS = """
(() => {
  window.close();
  setTimeout(() => {
    document.body.classList.remove('drawer-open');
    document.body.innerHTML = '<div class="closed"><div class="box"><div class="appicon">⏻</div>'
      + '<h2>런처를 종료했습니다</h2><p>이 탭은 닫아도 됩니다. <kbd>Ctrl+W</kbd> / <kbd>⌘W</kbd></p></div></div>';
  }, 250);
})();
"""
CLOSED_CSS = """
.closed{position:fixed;inset:0;background:var(--bg);display:grid;place-items:center;text-align:center;padding:16px;font-family:var(--font);color:var(--label)}
.closed .box{display:flex;flex-direction:column;align-items:center;gap:8px;max-width:360px}
.closed .appicon{width:64px;height:64px;border-radius:15px;background:var(--fill2);color:var(--label2);font-size:30px}
.closed h2{margin:6px 0 0;font-size:22px;font-weight:700} .closed p{margin:0;color:var(--label2)}
"""
DRAWER_JS = """
<script>
document.addEventListener('click', e => {
  const b = document.body;
  if (e.target.closest('[data-drawer]')) { b.classList.toggle('drawer-open'); return; }
  if (e.target.closest('.scrim')) { b.classList.remove('drawer-open'); return; }
  if (e.target.closest('.pi') && !e.target.closest('.more')) b.classList.remove('drawer-open');
});
// [구역] 'i' 설명: 10×10 칸을 data-order 순서대로 하나씩 켠다 (지금 칸 = now, 지나온 칸 = past)
setInterval(() => {
  document.querySelectorAll('.demo10').forEach(d => {
    const ex = d.getAttribute('data-excl') || 'none';
    const key = (d.getAttribute('data-order') || 'none') + '|' + ex;
    const base = () => { d.querySelectorAll('span').forEach(s => s.className = '');
      if (ex !== 'none') ex.split(',').forEach(i => d.children[+i].className = 'excl'); };
    if (d._key !== key) { d._key = key; const o = key.split('|')[0];
      d._order = o === 'none' ? [] : o.split(',').map(Number); d._k = 0; base(); }
    const o = d._order, cells = d.children;
    if (!o.length) return;
    if (d._k < o.length) {
      if (d._k > 0) cells[o[d._k - 1]].className = 'past';
      cells[o[d._k]].className = 'now';
    } else if (d._k === o.length) { cells[o[d._k - 1]].className = 'past'; }
    else if (d._k > o.length + 16) { d._k = -1; base(); }
    d._k++;
  });
}, 60);
</script>
"""


# ============================================================ 작은 도우미
def T(text: str = "", tag: str = "span", cls: str = "") -> ui.label:
    """원하는 태그의 텍스트 요소."""
    el = ui.label(text)
    el.tag = tag
    if cls:
        el.classes(cls)
    return el


def E(tag: str = "div", cls: str = "") -> ui.element:
    return ui.element(tag).classes(cls) if cls else ui.element(tag)


def Btn(text: str = "", cls: str = "pill", icon: Optional[str] = None, on_click: Optional[Callable] = None,
        key: Optional[str] = None, icon_right: Optional[str] = None) -> ui.element:
    """Quasar 버튼 대신 쓰는 단순 버튼 (모양은 theme.css)."""
    b = E("button", cls)
    with b:
        if icon:
            ui.icon(icon)
        if text:
            T(text)
        if icon_right:
            ui.icon(icon_right)
    if on_click:
        b.on("click", on_click)
    if key:
        b.props(f"data-k={key}")
    return b


def set_disabled(el: ui.element, disabled: bool) -> None:
    if disabled == ("disabled" in el.props):
        return
    if disabled:
        el.props("disabled")
    else:
        el.props(remove="disabled")


def setcls(el: ui.element, value: str) -> None:
    """클래스가 실제로 바뀔 때만 보낸다 (0.5초 갱신에서 불필요한 전송 방지)."""
    want = value.split()
    if "hidden" in el.classes:  # set_visibility(False) 가 붙인 클래스는 유지
        want.append("hidden")
    if list(el.classes) != want:
        el.classes(replace=" ".join(want))


def go(path: str) -> None:
    """방문 기록을 쌓지 않는 이동 (탭 닫기 조건 유지)."""
    ui.run_javascript(f"location.replace({json.dumps(path)})")


def open_path(p: Path) -> None:
    """서버가 사용자 PC에서 돌고 있으므로 OS 파일 탐색기로 직접 연다."""
    p.mkdir(parents=True, exist_ok=True) if not p.suffix else None
    if sys.platform == "win32":
        os.startfile(str(p))  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(p)])
    else:
        subprocess.Popen(["xdg-open", str(p)])


def fmt_elapsed(sec: float) -> str:
    sec = max(0, int(sec))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def fmt_clock(ts: float) -> str:
    t = time.localtime(ts)
    return f"{'오전' if t.tm_hour < 12 else '오후'} {(t.tm_hour % 12) or 12}:{t.tm_min:02d}"


class Seg:
    """세그먼트 컨트롤 (macOS)."""

    def __init__(self, options: Dict, value, on_change: Optional[Callable] = None, cls: str = "seg"):
        self.value = value
        self.on_change = on_change
        self.spans = {}
        with E("div", cls) as self.root:
            for k, label in options.items():
                s = T(label)
                s.on("click", lambda k=k: self.set(k, user=True))
                self.spans[k] = s
        self._paint()

    def set(self, v, user: bool = False) -> None:
        if v == self.value:
            return
        self.value = v
        self._paint()
        if user and self.on_change:
            self.on_change(v)

    def _paint(self) -> None:
        for k, s in self.spans.items():
            s.classes(add="on") if k == self.value else s.classes(remove="on")


def icon_data_uri() -> str:
    import base64
    p = Path(__file__).resolve().parents[1] / "assets" / "icon.png"
    try:
        return "data:image/png;base64," + base64.b64encode(p.read_bytes()).decode()
    except OSError:
        return ""


def install_page(view_cls: str = "") -> None:
    ui.add_css(THEME + CLOSED_CSS)
    ui.add_body_html(DRAWER_JS)
    ui.dark_mode(None)  # 시스템 설정 따름
    ui.query("body").classes("gms")


async def alert(title: str, text: str = "", buttons: Optional[Dict[str, str]] = None, icon: str = "confirmation_number",
                ask: Optional[str] = None, value: str = "", persistent: bool = False) -> Optional[str]:
    """macOS 알림창. buttons: {키: 글자} — 첫 키가 기본(파랑), 'cancel' 은 회색, 'danger:' 로 시작하는 키는 빨강.
    ask 가 있으면 입력칸을 보여 주고 확인 시 입력값을 돌려준다."""
    buttons = buttons or {"ok": "확인"}
    d = ui.dialog()
    if persistent:   # 바깥 클릭·Esc 로 닫히지 않음 (버튼으로만)
        d.props("persistent")
    with d, ui.card().classes("alert"):
        with E("div", "appicon"):
            ui.icon(icon)
        T(title, "h3")
        if text:
            T(text, "p")
        inp = None
        if ask is not None:
            inp = ui.input(placeholder=ask, value=value).props("dense borderless autofocus data-k=ask")
            inp.on("keydown.enter", lambda: d.submit(next(iter(buttons))))
        with E("div", "btns"):
            for i, (k, label) in enumerate(buttons.items()):
                cls = "pill" + (" redfill" if k.startswith("danger") else " blue" if i == 0 and k != "cancel" else "")
                Btn(label, cls, on_click=lambda k=k: d.submit(k), key=f"dlg-{k}")
    r = await d
    if inp is not None:
        return inp.value.strip() if r and r != "cancel" else None
    return r


async def confirm_shutdown(runs: RunManager) -> None:
    from nicegui import Client, app
    alive = [n for n, r in runs.runs.items() if r.alive]
    text = "열려 있는 런처 탭이 모두 닫힙니다."
    if alive:
        text = f"실행 중인 감시 {len(alive)}개가 함께 중지되고, " + text + " 크롬 창은 그대로 남습니다."
    r = await alert("런처를 종료하겠습니까?", text, {"danger": "종료", "cancel": "취소"})
    if r != "danger":
        return
    log.info("화면에서 종료 요청 — 열린 탭에 닫기 지시")
    for c in list(Client.instances.values()):
        if c.has_socket_connection:
            try:
                c.run_javascript(CLOSE_JS)
            except Exception:  # noqa: BLE001 — 탭마다 실패해도 종료는 진행
                log.debug("탭 닫기 지시 실패", exc_info=True)
    await asyncio.sleep(0.8)
    app.shutdown()


@dataclass
class LogEntry:
    tm: str
    lv: str  # d i ok w e
    msg: str


def parse_line(line: str, prev: Optional[LogEntry]) -> LogEntry:
    m = LOG_RE.match(line)
    if m:
        tm, lvname, msg = m.groups()
        lv = {"DEBUG": "d", "INFO": "i", "WARNING": "w", "ERROR": "e", "CRITICAL": "e"}.get(lvname, "i")
        if lv == "i" and msg.startswith("[단계 "):
            lv = "ok"
            msg = re.sub(r"^\[단계 (\d+)/(\d+)\] ", r"단계 \1/\2 · ", msg)
        return LogEntry(tm, lv, msg)
    if line.startswith("====="):
        lv = "e" if "오류" in line else "ok"
        return LogEntry(time.strftime("%H:%M:%S"), lv, line.strip("= ").strip())
    return LogEntry("", prev.lv if prev else "i", line)  # traceback 등 이어지는 줄


# 프로필 표시등 (2026-12-08 사용자 결정): 정상 작동 초록 · 대기 중 노랑 · 사용자 행동 필요 주황 ·
# 중지(크롬 창 켜짐) 빨강 · 중지(크롬 창 꺼짐) 회색 · 절차 완료 파랑
LAMP_TEXT = {"green": "정상 작동", "yellow": "대기 중", "orange": "직접 할 차례", "red": "중지 · 크롬 열림",
             "gray": "중지", "blue": "완료"}
USER_TEXTS = ("카카오 인증", "카카오 보안 확인")


def lamp_of(run, chrome_open: bool) -> str:
    """실행 상태(+크롬이 남아 있는지) → 표시등 색."""
    if run is not None and run.stage == 8:
        return "blue"
    if run is not None and run.alive:
        if run.state == STOPPING:
            return "red"
        if run.stage_text in USER_TEXTS or run.stage in STAGE_ME:
            return "orange"
        if run.stage in STAGE_WAIT:
            return "yellow"
        return "green"
    return "red" if chrome_open else "gray"


# ============================================================ 런처
class LauncherPage:
    def __init__(self, store: ProfileStore, runs: RunManager, view: str = "settings"):
        self.store = store
        self.runs = runs
        self.view = view if view in ("settings", "zones", "run") else "settings"
        self.current: Optional[str] = None
        self.dirty = False
        self._loading = False
        self._legacy: dict = {}
        self._seq = 0
        self._entries: List[LogEntry] = []
        self._fresh: List[ui.element] = []
        self._items: Dict[str, dict] = {}
        self._sig = ""
        self._editing = False
        self._pending: Optional[Callable] = None
        self.titles: List[ui.label] = []
        self.saved_labels: List[ui.label] = []
        self.save_btns: List[ui.element] = []
        self.revert_btns: List[ui.element] = []
        self.nudges: List[ui.element] = []
        self.zones: List[dict] = []
        self._pick: dict = {"start": None, "toward": None, "exclude": []}
        self._closing: Dict[str, str] = {}   # 프로필 → 'closing'(정상 종료 중) / 'stuck'(안 닫힘) — 버튼이 [강제 종료]
        self._requiring = False   # 프로필 0개 → 만들기 창을 띄운 중
        self._chrome_open: set = set()   # 크롬이 떠 있는 프로필 (몇 초마다 확인 — 중지 뒤에도 남은 창 표시)
        self._scanning = False
        self._saved_snap: Optional[dict] = None   # 마지막 저장 상태 (되돌리면 [저장]이 꺼지도록 비교)
        self.fields: Dict[str, ui.element] = {}
        self.test_meta: Dict[str, ui.label] = {}

    # ---------- 구성 ----------
    def build(self) -> None:
        install_page()
        E("div", "scrim")
        with E("div", "mnav m-only"):
            Btn("", "burger iconbtn", icon="menu").props("data-drawer aria-label=프로필")
            with E("div", "ttl"):
                self.m_dot = T("", "i", "dot live")
                self.m_title = T("")
            with E("span", "savewrap"):
                self.m_save = Btn("저장", "save", on_click=self.save)
                self.m_nudge = Btn("저장하고 이동", "nudge", icon_right="arrow_forward", on_click=self._save_and_go)
            self.save_btns.append(self.m_save)
            self.nudges.append(self.m_nudge)
            Btn("", "iconbtn", icon="add", on_click=self.new_profile).props("aria-label=신규")
            Btn("", "iconbtn", icon="power_settings_new", on_click=lambda: confirm_shutdown(self.runs)).props(
                "aria-label=종료")
        with E("div", "win"):
            with E("aside", "side"):
                with E("div", "side-top"):
                    with E("span", "appicon"):
                        ui.icon("confirmation_number")
                    T("get_mt_seat", "b")
                    Btn("", "iconbtn", icon="add", on_click=self.new_profile, key="new").props("title=신규 생성")
                T("프로필", "h5")
                self.plist = E("div", "plist")
                T("우클릭: 이름 변경 · 복제 · 삭제\nv1 설정 가져오기는 [설치·환경]에서", "p", "foot").style(
                    "white-space:pre-line")
            with E("div", "content"):
                with E("header", "bar"):
                    with E("div", "l"):
                        Btn("", "burger iconbtn", icon="menu").props("data-drawer aria-label=프로필")
                        T("런처", "span", "navlink on")
                        T("설치·환경", "span", "navlink").on("click", self.to_setup)
                    with E("nav", "seg") as nav:
                        self.seg_set = T("설정").on("click", lambda: self.show("settings"))
                        self.seg_zone = T("구역").on("click", lambda: self.show("zones"))
                        self.seg_zone.props("data-k=view-zones")
                        with E("span") as self.seg_run:
                            T("실행")
                            self.seg_badge = T("", "span", "badge")
                        self.seg_run.on("click", lambda: self.show("run"))
                        self.seg_run.props("data-k=view-run")
                        self.seg_set.props("data-k=view-settings")
                    with E("div", "r"):
                        Btn("", "iconbtn", icon="power_settings_new", on_click=lambda: confirm_shutdown(self.runs),
                            key="power").props("title=런처 종료")
                with E("main", "main"):
                    self.v_settings = E("div")
                    with self.v_settings:
                        self._build_settings()
                    self.v_zones = E("div")
                    with self.v_zones:
                        self._build_zones()
                    self.v_run = E("div")
                    with self.v_run:
                        self._build_run()
        with E("div", "runfab") as self.runfab:
            self.btn_run2 = Btn("시작", "pill blue", icon="play_arrow", on_click=self.toggle_run)
        with E("nav", "tabbar m-only"):
            self.tab_set = E("span")
            with self.tab_set:
                ui.icon("tune")
                T("설정")
            self.tab_set.on("click", lambda: self.show("settings"))
            self.tab_zone = E("span")
            with self.tab_zone:
                ui.icon("grid_view")
                T("구역")
            self.tab_zone.on("click", lambda: self.show("zones"))
            self.tab_run = E("span")
            with self.tab_run:
                ui.icon("show_chart")
                T("실행")
                self.tab_badge = T("", "span", "badge")
            self.tab_run.on("click", lambda: self.show("run"))
            with E("span").on("click", self.to_setup):
                ui.icon("build")
                T("설치·환경")
        ui.keyboard(on_key=self._on_key, ignore=[])
        ui.timer(0.5, self.tick)
        ui.timer(3.0, self._scan_chrome)
        ui.timer(0.1, self._scan_chrome, once=True)
        self.refresh_list()
        for n in self.nudges:
            n.set_visibility(False)
        self.show(self.view)

    # ---------- 저장 안 한 변경이 있을 때 이동 막기 ----------
    def _blocked(self, action: Callable) -> bool:
        """변경이 남아 있으면 이동을 막고 저장 버튼을 흔든다. 막았으면 True."""
        if not (self.dirty and self.current):
            return False
        self._pending = action
        if self.view == "run":
            self.show("settings", force=True)
        btns = self.save_btns
        for b in btns:
            b.classes(remove="shake")
        ui.timer(0.02, lambda: [b.classes(add="shake") for b in btns], once=True)
        ui.timer(0.7, lambda: [b.classes(remove="shake") for b in btns], once=True)
        for n in self.nudges:
            n.set_visibility(True)
        ui.run_javascript("window.scrollTo({top: 0, behavior: 'smooth'})")  # 저장 버튼이 보이도록
        return True

    def _hide_nudge(self) -> None:
        self._pending = None
        for n in self.nudges:
            n.set_visibility(False)

    async def _save_and_go(self) -> None:
        action = self._pending
        if not self.save():
            return
        if action:
            r = action()
            if asyncio.iscoroutine(r):
                await r

    def to_setup(self) -> None:
        if not self._blocked(self.to_setup):
            go("/setup")

    def show(self, view: str, force: bool = False) -> None:
        # 설정↔구역은 같은 프로필 편집이라 자유롭게, 실행 화면으로 갈 때만 저장 여부를 확인
        if not force and view == "run" and self.view != "run" and self._blocked(lambda: self.show(view)):
            return
        self.view = view
        for v, panel, seg, tab in (("settings", self.v_settings, self.seg_set, self.tab_set),
                                   ("zones", self.v_zones, self.seg_zone, self.tab_zone),
                                   ("run", self.v_run, self.seg_run, self.tab_run)):
            panel.set_visibility(v == view)
            for el in (seg, tab):
                el.classes(add="on") if v == view else el.classes(remove="on")
        self.runfab.set_visibility(view == "run")
        self._update_controls()
        # 새로고침해도 같은 화면이 되도록 주소만 바꾼다 (기록은 쌓지 않음)
        ui.run_javascript(f"history.replaceState(null, '', '/?view={view}')")

    def _field(self, key: str, el: ui.element) -> ui.element:
        self.fields[key] = el
        el.on_value_change(self._changed)
        el.props(f"data-k={key}")
        return el

    def _section(self, title: str, opened: bool):
        sec = E("section", "sec" + (" open" if opened else ""))
        with sec:
            with E("div", "sec-h"):
                with E("span").style("display:flex;align-items:center;gap:6px;min-width:0;flex:1") as hit:
                    with E("span", "chev"):
                        ui.icon("chevron_right")
                    T(title, "h2")
                    peek = T("", "span", "peek")
                hit.on("click", lambda: sec.classes(toggle="open"))
                r = E("span", "r")
        sec.props(f"data-k=sec-{title}")
        return sec, peek, r

    @staticmethod
    def _row(cls: str = "row") -> ui.element:
        return E("div", cls)

    def _edit_title(self, prefix: str = "") -> None:
        """설정·구역 화면 공통 제목 줄: 프로필명 · 마지막 저장 · [되돌리기] [저장] (+ 저장하고 이동)."""
        with E("div", "title"):
            with E("div"):
                self.titles.append(T("", "h1"))
                self.saved_labels.append(T("", "div", "subt"))
            with E("div", "r"):
                self.revert_btns.append(Btn("되돌리기", "pill", on_click=self.revert, key=f"{prefix}revert"))
                with E("span", "savewrap"):
                    self.save_btns.append(Btn("저장", "pill blue", on_click=self.save, key=f"{prefix}save"))
                    self.nudges.append(Btn("저장하고 이동", "nudge", icon_right="arrow_forward",
                                           on_click=self._save_and_go, key=f"{prefix}nudge"))

    def _build_settings(self) -> None:
        f = self._field
        self._edit_title()

        # 계정 — 보기 모드, [편집]으로 수정
        self.sec_acc, self.peek_acc, r = self._section("계정", True)
        with r:
            self.btn_edit = T("편집", "span", "link").on("click", lambda: self.set_editing(True))
            self.btn_edit.props("data-k=edit")
        with self.sec_acc:
            with E("div", "grp"):
                with self._row() as self.row_method:
                    T("로그인 방식", "span", "k")
                    E("span", "grow")
                    self.seg_method = Seg({"멜론": "멜론", "카카오": "카카오"}, "멜론", lambda v: self._changed(),
                                          "seg small ro")
                    self.seg_method.root.props("data-k=login_method")
                    self.seg_method.root.classes("method")
                    self.seg_method.spans["멜론"].classes("m-melon")
                    self.seg_method.spans["카카오"].classes("m-kakao")
                with self._row() as self.row_id:
                    T("아이디", "span", "k")
                    f("login_id", ui.input(placeholder="비워 두면 자동 로그인을 건너뜀").props("borderless dense"))
                with self._row() as self.row_pw:
                    T("비밀번호", "span", "k")
                    f("login_pw", ui.input(password=True, password_toggle_button=True).props("borderless dense"))
            T("이 PC에만 저장되며 현재 사용자만 열어 볼 수 있습니다.", "p", "note")

        # 공연
        self.sec_show, self.peek_show, r = self._section("공연", True)
        with r:
            T("사이트 열기", "span", "link").on("click", self.open_site)
        with self.sec_show:
            with E("div", "grp"):
                with self._row("row editing"):
                    T("주소", "span", "k")
                    f("site", ui.input(placeholder="https://ticket.melon.com/performance/index.htm?prodId=…").props(
                        "borderless dense"))
                with self._row():
                    T("날짜", "span", "k")
                    E("span", "grow")
                    self.date_custom = f("date_custom", ui.number(value=4, min=1, max=99, step=1, format="%d",
                                                               prefix="위에서", suffix="번째").props(
                        "borderless dense").classes("narrow wide"))
                    sel = f("date_index", ui.select(DATE_OPTIONS, value=0).props(
                        "borderless dense options-dense popup-content-class=gms-pop").classes("popup"))
                    self.date_custom.bind_visibility_from(sel, "value", lambda v: v == DATE_CUSTOM)
                with self._row():
                    T("좌석 수", "span", "k")
                    E("span", "grow")
                    seat_sel = f("seat_count", ui.select(SEAT_COUNT_OPTIONS, value=1).props(
                        "borderless dense options-dense popup-content-class=gms-pop").classes("popup"))
                with self._row() as self.adj_row:
                    T("연석 (가로로 붙은 좌석)", "span", "name")
                    E("span", "grow")
                    f("adjacent", ui.switch().classes("ios"))
                self.adj_row.bind_visibility_from(seat_sel, "value", lambda v: (v or 1) >= 2)
                with self._row():
                    T("회차", "span", "k")
                    E("span", "grow")
                    f("time_index", ui.select(TIME_OPTIONS, value=TIME_AUTO).props(
                        "borderless dense options-dense popup-content-class=gms-pop").classes("popup"))
            T("주소를 비워 두면 [사이트 열기]는 멜론티켓 홈으로 갑니다.\n"
              "예매가 열리면 위에서부터 이 순서의 날짜를 선택합니다. 고르지 않으면 첫째 날, 넷째 날부터는 [직접 입력].\n"
              "회차가 여러 개인 날은 사이트가 회차를 고르지 않습니다 — [회차]를 정해 두면 날짜와 함께 그 회차를 누릅니다.\n"
              "좌석 수: 자동 좌석 선택이 고를 좌석 수(미선택 = 1석). 2석 이상이면 연석을 켜면 같은 줄에 가로로 붙은 좌석만 고릅니다.",
              "p", "note")

        # 결제 (2026-12-08 사용자 요청): 결제 수단 1·2순위
        self.sec_pay, self.peek_pay, _ = self._section("결제", False)
        with self.sec_pay:
            with E("div", "grp"):
                with self._row():
                    T("결제 수단 1순위", "span", "k")
                    E("span", "grow")
                    f("pay_method_1", ui.select(PAY_METHODS, value="무통장 입금").props(
                        "borderless dense options-dense popup-content-class=gms-pop").classes("popup"))
                with self._row():
                    T("결제 수단 2순위", "span", "k")
                    E("span", "grow")
                    f("pay_method_2", ui.select(["없음"] + PAY_METHODS, value="카카오페이 머니").props(
                        "borderless dense options-dense popup-content-class=gms-pop").classes("popup"))
            T("결제 단계에서 1순위 수단이 안 되면(비활성) 2순위를 고릅니다. 무통장 입금은 입금 은행 하나은행·현금영수증 미발행, "
              "카카오페이는 '다른 결제 수단'을 펼친 뒤 고릅니다. 고급의 '테스트: 결제 단계 자동 진행'을 켰을 때 씁니다.", "p", "note")

        # 알림 — 종류별 스위치, 켜면 아래 입력이 펼쳐짐
        self.sec_noti, self.peek_noti, _ = self._section("알림", False)
        with self.sec_noti:
            with E("div", "grp"):
                for key, name, icon, color, subs in (
                    ("tg", "텔레그램", "send", "var(--tg)",
                     [("tg_token", "봇 토큰", "123456789:AA…", True), ("tg_chat", "채팅 ID", "숫자 또는 @채널", False)]),
                    ("slack", "Slack", "tag", "var(--purple)",
                     [("slack_url", "웹훅 URL", "https://hooks.slack.com/services/…", False)]),
                    ("discord", "Discord", "chat_bubble", "var(--indigo)",
                     [("discord_url", "웹훅 URL", "https://discord.com/api/webhooks/…", False)]),
                ):
                    with self._row("row has-ic"):
                        with E("span", "tile").style(f"background:{color}"):
                            ui.icon(icon)
                        T(name, "span", "name")
                        self.test_meta[name] = T("", "span", "meta")
                        sw = f(f"{key}_on", ui.switch().classes("ios"))
                    with E("div", "sub") as sub:
                        for k, label, ph, pw in subs:
                            with self._row("row editing"):
                                T(label, "span", "k")
                                f(k, ui.input(placeholder=ph, password=pw, password_toggle_button=pw).props(
                                    "borderless dense"))
                    sub.bind_visibility_from(sw, "value")
                with self._row("row action") as act:
                    ui.icon("notifications_none")
                    T("테스트 알림 보내기")
                act.on("click", self.send_test)
                act.props("data-k=send-test")
            T("켠 채널 모두로 동시에 보냅니다. 텔레그램 봇: @BotFather → /newbot → 받은 토큰 입력 → 봇에게 아무 메시지 → "
              "api.telegram.org/bot<토큰>/getUpdates 에서 chat.id 확인", "p", "note")

        # 고급
        self.sec_adv, self.peek_adv, _ = self._section("고급", False)
        with self.sec_adv:
            with E("div", "grp"):
                with self._row():
                    T("오픈 감지 방식", "span", "k")
                    E("span", "grow")
                    watch = f("open_watch", ui.select({"즉시": "즉시 (권장)", "간격": "간격마다 확인"}, value="즉시").props(
                        "borderless dense options-dense").classes("popup"))
                for key, label, val, mn, mx, step, fmt in (
                    ("open_check_interval", "오픈 감지 간격", 0.2, 0.1, 5, 0.1, "%.1f"),
                    ("seat_watch_interval", "좌석 감지 간격", 1.0, 0.5, 30, 0.5, "%.1f"),
                    ("seat_notify_cooldown", "같은 좌석 알림 간격", 30, 5, 600, 5, "%d"),
                ):
                    with self._row("row editing"):
                        T(label, "span", "k")
                        E("span", "grow")
                        f(key, ui.number(value=val, min=mn, max=mx, step=step, suffix="초", format=fmt).props(
                            "borderless dense").classes("narrow"))
                with self._row("row editing"):
                    T("메모", "span", "k")
                    f("memo", ui.input(placeholder="선호 구역·좌석, 결제 수단 등 (표시용)").props("borderless dense"))
                with self._row():
                    T("테스트: 예매하기 자동 클릭", "span", "name")
                    E("span", "grow")
                    f("test_click_reserve", ui.switch().classes("ios"))
                with self._row():
                    T("테스트: 보안문자 표시 (로그에만)", "span", "name")
                    E("span", "grow")
                    f("captcha_display", ui.switch().classes("ios"))
                with self._row():
                    T("테스트: 보안문자 나중에 입력 (좌석 먼저 보기)", "span", "name")
                    E("span", "grow")
                    f("captcha_later", ui.switch().classes("ios"))
                with self._row():
                    T("테스트: 구역·좌석 자동 선택 ([구역] 탭대로)", "span", "name")
                    E("span", "grow")
                    f("auto_seat", ui.switch().classes("ios"))
                with self._row():
                    T("테스트: 좌석 선택 완료 자동 클릭 (결제 단계 확인)", "span", "name")
                    E("span", "grow")
                    f("auto_next", ui.switch().classes("ios"))
                with self._row():
                    T("테스트: 결제 단계 자동 진행 (결제하기 직전까지)", "span", "name")
                    E("span", "grow")
                    f("auto_pay", ui.switch().classes("ios"))
                with self._row():
                    T("테스트: 결제하기 자동 클릭 (실제 주문이 생김)", "span", "name")
                    E("span", "grow")
                    f("auto_pay_final", ui.switch().classes("ios"))
                with self._row():
                    T("테스트: 결제 단계 화면 기록 (누르지 않음)", "span", "name")
                    E("span", "grow")
                    f("pay_record", ui.switch().classes("ios"))
                with self._row():
                    T("헤드리스로 실행 (크롬 창 숨김)", "span", "name")
                    E("span", "grow")
                    f("headless", ui.switch().classes("ios"))
                with self._row():
                    T("자세한 로그로 실행", "span", "name")
                    self.debug_sw = ui.switch().classes("ios")  # 프로필 값이 아님 (이번 화면에서만)
            T("즉시: 페이지가 바뀌는 순간과 페이지에 적힌 오픈 시각에 바로 반응합니다 (권장). 간격: 위 '오픈 감지 간격'마다 확인합니다.\n"
              "감지는 페이지를 읽기만 하고 클릭하지 않습니다(날짜 선택 제외). '테스트: 예매하기 자동 클릭'을 켜면 오픈 때 예매하기를 "
              "1번 눌러 줍니다(시험용 — 평소엔 끄세요). '테스트: 보안문자 표시'를 켜면 예매창 보안문자를 읽어 로그에 글자를 "
              "보여 줍니다(입력은 직접 — 시험용). '테스트: 보안문자 나중에 입력'을 켜면 보안문자 창의 '좌석 먼저 확인하고 나중에 "
              "입력하기'를 눌러 좌석 화면으로 넘어갑니다(보안문자는 결제 전에 직접 — 시험용). '테스트: 구역·좌석 자동 선택'을 켜면 "
              "[구역] 탭 목록 순서대로 등급·구역을 열고 선호 위치 순서로 좌석 1석을 골라 알려 줍니다(시험용). '테스트: 좌석 선택 완료 자동 클릭'을 켜면 고른 좌석이 있을 때 [좌석 선택 완료]를 1번 눌러 결제 단계로 넘어가고 그 화면을 로그 폴더에 저장합니다(보안문자 입력·결제는 직접 — 시험용). 헤드리스는 크롬 창 없이 실행합니다(시험용 — 보안문자·좌석을 직접 볼 수 없음). "
              "자세한 로그는 문제를 찾을 때만 켜세요.", "p", "note")
        self.form_error = T("", "p", "note err")

    # ---------- 구역 (껍데기: 기록만, 실행에는 아직 안 쓰임) ----------
    def _build_zones(self) -> None:
        self._edit_title("z")
        with E("div", "sec-h").style("cursor:default"):
            T("구역 추가", "h2")
        with E("div", "grp"):
            with self._row("row editing"):
                T("좌석 등급", "span", "k")
                E("span", "grow")
                self.zone_grade_custom = ui.number(value=4, min=1, max=99, step=1, format="%d", prefix="위에서",
                                                   suffix="번째").props("borderless dense data-k=zone-grade-custom").classes(
                    "narrow wide")
                self.zone_grade = ui.select(GRADE_OPTIONS, value=0).props(
                    "borderless dense options-dense popup-content-class=gms-pop data-k=zone-grade").classes("popup")
                self.zone_grade_custom.bind_visibility_from(self.zone_grade, "value", lambda v: v == GRADE_CUSTOM)
            with self._row("row editing"):
                T("구역명", "span", "k")
                self.zone_name = ui.input(placeholder="예: R석 A구역 (구역 없는 공연은 비워 둠)").props(
                    "borderless dense data-k=zone-name")
                self.zone_name.on("keydown.enter", self.add_zone)
            with self._row("row").style("align-items:flex-start;padding-top:10px;padding-bottom:12px"):
                with E("span", "k").style("display:flex;align-items:center;gap:6px"):
                    T("선호 위치")
                    with E("span", "info").props("data-k=zone-info tabindex=0"):
                        T("i")
                        with ui.tooltip().classes("demo-tip").props("max-width=none"):
                            T("설명", "b")
                            self.demo_text = T("", "div", "demo-text")
                            self.demo = E("div", "demo10").props("data-order=none")
                            with self.demo:
                                for _ in range(100):
                                    E("span")
                            T("하늘색: 지금 보는 칸 · 연한 하늘색: 지나온 칸 · 빨강: 제외(건너뜀) — 10×10 좌석 예시",
                              "div", "demo-legend")
                E("span", "grow")
                with E("div", "cellpick"):
                    T("무대", "div", "stage")
                    with E("div", "cells"):
                        self.cell_els = []
                        for i in range(9):
                            c = T("", "span", "cell").props(f"data-k=cell-{i}")
                            c.on("click", lambda i=i: self._toggle_cell(i))
                            c.on("contextmenu.prevent", lambda i=i: self._toggle_exclude(i))  # 우클릭 = 제외 칸
                            self.cell_els.append(c)
            with self._row("row action").style("justify-content:flex-end") as add:
                ui.icon("add_circle_outline")
                T("목록에 추가")
            add.on("click", self.add_zone)
            add.props("data-k=zone-add")
        T("먼저 시작 칸(하늘색)을 고르고, 필요하면 한 칸 더 눌러 방향(남색, 화살표)을 정하세요. 위쪽이 무대입니다.\n"
          "시작 칸을 다시 누르면 모두 지워지고, 방향 칸을 다시 누르면 방향만 지워집니다. 'i'에 올리면 살펴보는 순서가 보입니다.\n"
          "우클릭하면 제외 칸(어두운 빨강)이 되어 그 위치의 좌석은 건너뜁니다. 다시 우클릭하면 해제됩니다.\n"
          "좌석 등급은 예매창 '좌석등급/잔여석' 목록에서 위에서 몇 번째 등급인지입니다 (공연마다 이름이 다름). 같은 구역 이름이 "
          "여러 등급에 있을 수 있어 등급과 함께 정합니다. 구역명은 일부만 써도 되고 대소문자·빈칸은 무시합니다 "
          "(예: '2층 c' → '2 층 C 구역'). 구역 없이 바로 좌석 배치도가 나오는 예매창이면 구역명을 비워 두세요 "
          "(좌석 등급과 선호 위치만으로 고릅니다). 목록에 추가하면 바로 저장됩니다.",
          "p", "note")
        E("div").style("height:22px")
        with E("div", "sec-h").style("cursor:default"):
            T("선호 구역 목록", "h2")
            self.zone_count = T("", "span", "peek").style("display:inline")
        self.zone_list = E("div", "grp zlist").props("data-k=zone-list")
        T("위에 있을수록 우선입니다. 고급의 '테스트: 구역·좌석 자동 선택'을 켜면 이 순서대로 구역을 열고(좌석이 없으면 다음 구역, "
          "목록 끝이면 처음부터) 선호 위치 순서로 좌석 1석을 고릅니다. [좌석 선택 완료]는 누르지 않습니다.", "p", "note")
        self._paint_pick()

    def _toggle_cell(self, i: int) -> None:
        """첫 클릭 = 시작 칸, 두 번째 클릭 = 방향 칸 (시작 칸 다시 누르면 전부 해제, 방향 칸 다시 누르면 방향 해제)."""
        pk = self._pick
        if i in pk["exclude"]:
            ui.notify("제외 칸입니다. 우클릭으로 해제한 뒤 고르세요.", type="warning")
            return
        if pk["start"] is None:
            pk["start"] = i
        elif i == pk["start"]:
            pk["start"] = pk["toward"] = None
        elif i == pk["toward"]:
            pk["toward"] = None
        else:
            pk["toward"] = i
        self._paint_pick()

    def _toggle_exclude(self, i: int) -> None:
        """우클릭: 제외 칸 켜기/끄기. 시작·방향 칸이었다면 그 선택은 풀린다."""
        pk = self._pick
        if i in pk["exclude"]:
            pk["exclude"].remove(i)
        else:
            if i == pk["start"]:
                pk["start"] = pk["toward"] = None
            elif i == pk["toward"]:
                pk["toward"] = None
            pk["exclude"] = sorted(pk["exclude"] + [i])
        self._paint_pick()

    def _paint_pick(self) -> None:
        start, toward, excl = self._pick["start"], self._pick["toward"], self._pick["exclude"]
        for i, c in enumerate(self.cell_els):
            if i in excl:
                setcls(c, "cell excl")
                c.text = ""
            elif i == start:
                setcls(c, "cell start")
                c.text = ""
            elif i == toward:
                setcls(c, "cell toward")
                c.text = zones_mod.arrow(start, toward)
            else:
                setcls(c, "cell")
                c.text = ""
        order = zones_mod.scan_order(start, toward, exclude=excl)
        skipped = zones_mod.excluded_cells(excl)
        # 쉼표 목록 (props 파서가 [] 를 지움)
        self.demo.props(f"data-order={','.join(map(str, order)) or 'none'} "
                        f"data-excl={','.join(map(str, skipped)) or 'none'}")
        if start is None:
            self.demo_text.text = "시작 칸을 고르면 그 구역 안 좌석을 어떤 순서로 살펴볼지 보여 줍니다."
        elif toward is None:
            self.demo_text.text = "시작 칸에서 정사각형으로 넓혀 가며 살펴봅니다."
        else:
            self.demo_text.text = f"시작 칸에서 {zones_mod.arrow(start, toward)} 방향으로 한 줄씩 살펴보고, 먼 쪽 줄로 넘어갑니다."

    def _zone_grade_index(self) -> int:
        v = self.zone_grade.value
        if v == GRADE_CUSTOM:
            try:
                return max(0, min(98, int(self.zone_grade_custom.value or 1) - 1))
            except (TypeError, ValueError):
                return 0
        return int(v or 0)

    def add_zone(self) -> None:
        """목록에 추가 → 바로 저장 (구역 목록만 — 다른 칸의 저장 안 한 변경은 그대로 둠). 구역명은 비워도 됨(단일 구역 예매창)."""
        if not self.current:
            return
        name = (self.zone_name.value or "").strip()
        grade = self._zone_grade_index()
        if any(z["name"] == name and z.get("grade", 0) == grade for z in self.zones):
            ui.notify(f"'{zone_tag(grade, name)}' 은(는) 이미 목록에 있습니다", type="warning")
            return
        self.zones.append({"grade": grade, "name": name, "start": self._pick["start"], "toward": self._pick["toward"],
                           "exclude": list(self._pick["exclude"])})
        if not self._save_zones():
            self.zones.pop()
            return
        self.zone_name.value = ""
        self._pick = {"start": None, "toward": None, "exclude": []}
        self._paint_pick()
        self._render_zones()
        self._changed()
        ui.notify(f"'{zone_tag(grade, name)}' 추가 · 저장됨", type="positive")

    def _save_zones(self) -> bool:
        """저장된 프로필에 구역 목록만 바꿔 저장 (목록에 추가 = 자동 저장, 2026-12-08 사용자 요청)."""
        try:
            stored = self.store.load(self.current)
            p = stored.model_copy(update={"zones": [Zone.model_validate(z) for z in self.zones]})
            self.store.save(p)
        except (ProfileError, ValidationError) as e:
            ui.notify(f"구역을 저장하지 못했습니다: {e}", type="negative", multi_line=True)
            return False
        if self._saved_snap is not None:
            self._saved_snap["zones"] = json.dumps(self.zones, ensure_ascii=False, sort_keys=True)
        self._saved_text()
        return True

    def _zone_move(self, i: int, d: int) -> None:
        j = i + d
        if 0 <= j < len(self.zones):
            self.zones[i], self.zones[j] = self.zones[j], self.zones[i]
            self._render_zones()
            self._changed()

    def _zone_del(self, i: int) -> None:
        del self.zones[i]
        self._render_zones()
        self._changed()

    def _render_zones(self) -> None:
        self.zone_list.clear()
        self.zone_count.text = f"{len(self.zones)}개" if self.zones else ""
        with self.zone_list:
            if not self.zones:
                T("아직 추가한 구역이 없습니다.", "div", "empty")
            for i, z in enumerate(self.zones):
                with self._row("row zitem").props(f"data-k=zone-{i}"):
                    T(str(i + 1), "span", "zno")
                    with E("span", "name"):
                        T(zones_mod.grade_label(z.get("grade", 0), True), "span", "zgrade")
                        T(z["name"]) if z["name"] else T("구역 없음 (바로 좌석)", "span", "znone")
                    with E("div", "cells mini"):
                        for c in range(9):
                            if c in z.get("exclude", ()):
                                T("", "span", "cell excl")
                            elif c == z["start"]:
                                T("", "span", "cell start")
                            elif c == z["toward"]:
                                T(zones_mod.arrow(z["start"], z["toward"]), "span", "cell toward")
                            else:
                                T("", "span", "cell")
                    Btn("", "iconbtn", icon="arrow_upward", on_click=lambda i=i: self._zone_move(i, -1)).props(
                        "title=위로" + (" disabled" if i == 0 else ""))
                    Btn("", "iconbtn", icon="arrow_downward", on_click=lambda i=i: self._zone_move(i, 1)).props(
                        "title=아래로" + (" disabled" if i == len(self.zones) - 1 else ""))
                    Btn("", "iconbtn del", icon="remove_circle_outline", on_click=lambda i=i: self._zone_del(i)).props(
                        "title=삭제")

    def _build_run(self) -> None:
        with E("div", "title"):
            with E("div"):
                self.run_title = T("", "h1")
                self.run_sub = T("", "div", "subt")
            with E("div", "r"):
                # 크롬 닫기: 시작 버튼 왼쪽 (2026-12-08 사용자 요청으로 자리 바꿈), 실행 중에는 비활성 — 가동 중 실수로 끄지 않게.
                # 누르면 정상 종료(로그인 정보 저장) → 그동안·실패 시 [강제 종료]로 바뀜
                self.btn_close = Btn("크롬 닫기", "pill", icon="cancel_presentation", on_click=self.close_chrome,
                                     key="close-chrome")
                self.btn_run = Btn("시작", "pill blue", icon="play_arrow", on_click=self.toggle_run, key="run")
        with E("section", "card idle") as self.card:
            with E("div", "top"):
                with E("div").style("min-width:0"):
                    with E("span", "state"):
                        self.st_dot = T("", "i", "dot")
                        self.st_k = T("대기")
                    self.st_t = T("시작 전", "h3")
                    self.st_s = T("", "p")
                with E("div", "clock"):
                    self.clock = T("--:--", "b", "num")
                    self.clock_s = T("", "small")
            with E("div", "prog"):
                self.ps = []
                for i, name in enumerate(STAGE_NAMES):
                    with E("div", "ps") as p:
                        E("div", "cap")
                        T(name, "b")
                        me = (i + 1) in STAGE_ME
                        T("" if i + 1 == len(STAGE_NAMES) else "직접" if me else "자동", "small", "me" if me else "")
                    self.ps.append(p)
            self.cur = T("", "div", "cur")
            # 카카오 휴대폰 승인을 늦게 하면 크롬 화면이 저절로 넘어가지 않는다 → 사용자가 승인 후 눌러 알려 준다 (2026-12-07)
            self.kakao_btn = Btn("카카오 인증 완료", "pill kakao", icon="verified_user", on_click=self._send_kakao_confirm,
                                 key="kakao-ok")
            self.kakao_btn.set_visibility(False)
            # 보안문자 입력 카드 (2026-12-08 사용자 요청): 실행 중인 크롬의 보안문자 그림을 보여 주고, 사용자가 읽어 입력하면
            # 크롬 입력칸에 넣고 [입력완료]를 누른다. 입력칸은 비워 둔다 (OCR 글자를 채우지 않음 — 읽고 쓰는 건 사용자)
            with E("div", "capcard").props("data-k=captcha-card") as self.cap_card:
                self.cap_img = ui.image("").props("no-spinner no-transition data-k=captcha-img").classes("capimg")
                with E("div", "capin"):
                    self.cap_err = T("", "div", "caperr").props("data-k=captcha-err")
                    with E("div", "caprow"):
                        self.cap_input = ui.input(placeholder="보이는 글자 6자").props(
                            "outlined dense maxlength=10 autocomplete=off data-k=captcha-input").classes("capbox")
                        self.cap_input.on("keydown.enter", self._send_captcha)
                        Btn("입력·확인", "pill blue", icon="keyboard_return", on_click=self._send_captcha, key="captcha-send")
                        Btn("새로고침", "pill", icon="refresh", on_click=self._reload_captcha, key="captcha-reload")
                    self.cap_note = T("크롬의 보안문자 입력칸에 넣고 [입력완료]를 누릅니다.", "div", "capnote")
            self.cap_card.set_visibility(False)
            self._cap_key = None
        with E("div", "log-h"):
            T("로그", "h2")
            T("최신 항목이 위", "small")
            with E("span", "r"):
                self.log_filter = Seg(LOG_FILTERS, 1, lambda v: self._render_log(), "seg small")
                with E("span", "link").on("click", self.open_logs):
                    ui.icon("folder_open")
                    T("폴더")
                with E("span", "link").on("click", self.show_crash):
                    ui.icon("description")
                    T("오류 보고서")
                with E("span", "link").on("click", self.clear_log).props("data-k=log-clear"):
                    ui.icon("delete_sweep")
                    T("지우기")
        self.log_box = E("div", "grp log").props("data-k=log")

    # ---------- 프로필 목록 ----------
    def refresh_list(self, select: Optional[str] = None) -> None:
        select = select or self.current
        names = self.store.names()
        self.plist.clear()
        self._items = {}
        with self.plist:
            if not names:
                T("프로필이 없습니다. ＋를 눌러 만드세요.", "div", "empty")
                ui.timer(0.05, self.require_profile, once=True)
        if select not in names:
            select = names[0] if names else None
        with self.plist:
            for n in names:
                self._build_item(n, n == select)
        if select != self.current:
            self._load(select)
        self._update_controls()

    def _build_item(self, name: str, on: bool) -> None:
        try:
            p = self.store.load(name)
            summary = f"{p.login_method} · {day_label(p.date_index)}"
        except ProfileError:
            summary = "읽을 수 없는 프로필"
        item = E("div", "pi" + (" on" if on else ""))
        item.props(f'data-k="pi-{name}"')
        with item:
            with E("span", "ic") as ic:
                lamp = T("", "i", "lamp gray")
            with E("div", "t"):
                T(name, "b")
                with E("div", "s") as s:
                    dot = T("", "i", "dot live")
                    txt = T(summary)
                    tm = T("", "span", "num")
            locked = []
            with Btn("", "more", icon="more_horiz"):
                locked += self._menu(name, ui.menu())
            locked += self._menu(name, ui.context_menu())
        item.on("click", lambda n=name: self.select(n))
        self._items[name] = {"el": item, "s": s, "dot": dot, "txt": txt, "tm": tm, "summary": summary, "lamp": lamp,
                             "ic": ic, "locked": locked, "lk": None}
        self._paint_item(name)

    def _menu(self, name: str, menu) -> list:
        """우클릭·… 메뉴. 실행 중에는 이름 변경·삭제가 꺼진다 (2026-12-08 사용자 요청) — 그 두 항목을 돌려줌."""
        with menu:
            ren = ui.menu_item("이름 변경…", on_click=lambda: self.rename_profile(name)).props("data-k=menu-rename")
            ui.menu_item("복제", on_click=lambda: self.duplicate_profile(name))
            ui.separator()
            dele = ui.menu_item("삭제…", on_click=lambda: self.delete_profile(name)).classes("del").props("data-k=menu-delete")
        return [ren, dele]

    def _stage_info(self, name: str):
        """(종류, 짧은 글, 경과 초) — 종류: run/me/err/stop/None"""
        run = self.runs.runs.get(name)
        chrome = name in self._chrome_open
        if run and run.state in (RUNNING, STOPPING) and run.alive:
            el = time.time() - (run.started_at or time.time())
            if run.state == STOPPING:
                return "run", "중지하는 중", el
            if run.stage:
                me = run.stage in STAGE_ME or run.stage_text in USER_TEXTS
                return ("me" if me else "run"), f"{run.stage}/{len(STAGE_NAMES)} {run.stage_text}" + (" · 직접" if me else ""), el
            return "run", "시작하는 중", el
        if run and run.state == ERROR:
            return "err", "오류로 종료" + (" · 크롬 열림" if chrome else ""), None
        if chrome:   # 중지(또는 런처 밖에서 열림) 뒤 크롬 창이 남아 있음 (2026-12-08 사용자 요청)
            return "stop", ("완료 · " if run and run.stage == 8 else "중지 · ") + "크롬 열림", None
        return None, None, None

    def _paint_item(self, name: str) -> None:
        it = self._items.get(name)
        if not it:
            return
        kind, text, el = self._stage_info(name)
        run = self.runs.runs.get(name)
        setcls(it["s"], "s" + (f" {kind}" if kind else ""))
        it["dot"].set_visibility(kind in ("run", "me"))
        it["txt"].text = text or it["summary"]
        it["tm"].text = fmt_elapsed(el) if el is not None else ""
        lamp = lamp_of(run, name in self._chrome_open)
        if it.get("lampc") != lamp:
            it["lampc"] = lamp
            setcls(it["lamp"], f"lamp {lamp}")
            it["ic"].props(f'title="{LAMP_TEXT[lamp]}" data-lamp={lamp}')
        alive = bool(run and run.alive)
        if it["lk"] != alive:   # 실행 중에는 이름 변경·삭제 막기
            it["lk"] = alive
            for m in it["locked"]:
                m.set_enabled(not alive)

    async def _scan_chrome(self) -> None:
        """프로필별로 크롬이 떠 있는지 (중지 뒤 남은 창 → 빨간 표시등 '중지 · 크롬 열림'). 프로세스 목록은 한 번만 읽는다."""
        if self._scanning or not self._items:
            return
        self._scanning = True
        try:
            names = list(self._items)
            found = await ng_run.io_bound(chrome_proc.open_profiles, {n: chrome_profile_dir(n) for n in names})
            self._chrome_open = set(found)
        except Exception as e:  # noqa: BLE001
            log.debug("크롬 확인 실패: %s", e)
        finally:
            self._scanning = False

    async def select(self, name: str) -> None:
        if name == self.current or self._blocked(lambda: self.select(name)):
            return
        self._load(name)
        for n, it in self._items.items():
            it["el"].classes(add="on") if n == name else it["el"].classes(remove="on")

    def _load(self, name: Optional[str]) -> None:
        self.current = name
        p = None
        if name:
            try:
                p = self.store.load(name)
            except ProfileError as e:
                ui.notify(str(e), type="negative", multi_line=True)
        self._fill(p)
        self._entries, self._seq = [], 0
        self._pull_log()
        self._render_log()
        self._set_dirty(False)
        self.set_editing(bool(p) and not p.login_id)

    def _fill(self, p: Optional[Profile]) -> None:
        self._loading = True
        try:
            self._clear_errors()
            for t in self.titles + [self.run_title]:
                t.text = p.name if p else "프로필을 만드세요"
            self.m_title.text = p.name if p else "get_mt_seat"
            self._saved_text()
            for t in self.test_meta.values():
                t.text = ""
            if p is None:
                self.run_sub.text = ""
                self.zones = []
                self._render_zones()
                return
            self._legacy = dict(p.legacy)
            F = self.fields
            self.seg_method.set(p.login_method)
            F["login_id"].value = p.login_id
            F["login_pw"].value = p.login_pw
            F["site"].value = p.site
            idx = 0 if p.date_index is None else p.date_index
            F["date_index"].value = idx if idx in DATE_OPTIONS else DATE_CUSTOM
            F["date_custom"].value = idx + 1 if idx >= 3 else 4
            F["time_index"].value = TIME_AUTO if p.time_index is None else min(p.time_index, max(TIME_OPTIONS))
            F["open_check_interval"].value = p.open_check_interval
            F["open_watch"].value = p.open_watch
            F["test_click_reserve"].value = p.test_click_reserve
            F["captcha_display"].value = p.captcha_display
            F["captcha_later"].value = p.captcha_later
            F["auto_seat"].value = p.auto_seat
            F["auto_next"].value = p.auto_next
            F["pay_record"].value = p.pay_record
            F["seat_count"].value = p.seat_count if p.seat_count in SEAT_COUNT_OPTIONS else 1
            F["adjacent"].value = p.adjacent
            F["auto_pay"].value = p.auto_pay
            F["auto_pay_final"].value = p.auto_pay_final
            F["pay_method_1"].value = p.pay_method_1
            F["pay_method_2"].value = p.pay_method_2
            F["headless"].value = p.headless
            F["seat_watch_interval"].value = p.seat_watch_interval
            F["seat_notify_cooldown"].value = p.seat_notify_cooldown
            F["memo"].value = p.memo
            by = {type(c).__name__: c for c in p.notify}
            tg, sl, dc = by.get("TelegramChannel"), by.get("SlackChannel"), by.get("DiscordChannel")
            F["tg_on"].value = bool(tg and tg.enabled)
            F["tg_token"].value = tg.bot_token if tg else ""
            F["tg_chat"].value = tg.chat_id if tg else ""
            F["slack_on"].value = bool(sl and sl.enabled)
            F["slack_url"].value = sl.webhook_url if sl else ""
            F["discord_on"].value = bool(dc and dc.enabled)
            F["discord_url"].value = dc.webhook_url if dc else ""
            self.zones = [{"grade": z.grade, "name": z.name, "start": z.start, "toward": z.toward, "exclude": list(z.exclude)}
                          for z in p.zones]
            self._render_zones()
            self._peeks()
        finally:
            self._loading = False
        self._saved_snap = self._snap() if p is not None else None

    def _saved_text(self) -> None:
        text = ""
        if self.current:
            try:
                text = f"마지막 저장 {fmt_clock(self.store.path_for(self.current).stat().st_mtime)}"
            except OSError:
                pass
        for lb in self.saved_labels:
            lb.text = text

    def _peeks(self) -> None:
        F = self.fields
        self.peek_acc.text = f"{self.seg_method.value} · {F['login_id'].value or '로그인 정보 없음'}"
        site = (F["site"].value or "").split("//")[-1].split("/")[0] or "주소 없음"
        tv = self.fields["time_index"].value
        sc = int(F["seat_count"].value or 1)
        self.peek_show.text = f"{site} · {day_label(self._date_index())}" + (
            f" · {TIME_OPTIONS[tv]}" if tv not in (None, TIME_AUTO) and tv in TIME_OPTIONS else "") + (
            f" · {sc}석" + (" 연석" if F["adjacent"].value else "") if sc >= 2 else "")
        on = [n for k, n in (("tg_on", "텔레그램"), ("slack_on", "Slack"), ("discord_on", "Discord")) if F[k].value]
        self.peek_noti.text = (", ".join(on) + " 켬") if on else "꺼짐"
        p2 = F["pay_method_2"].value
        self.peek_pay.text = f"{F['pay_method_1'].value}" + (f" → {p2}" if p2 and p2 != "없음" else "")
        self.peek_adv.text = (f"오픈 감지 {F['open_watch'].value or '즉시'} · 좌석 {F['seat_watch_interval'].value}초 · "
                              f"알림 간격 {F['seat_notify_cooldown'].value}초"
                              + (" · 테스트: 예매하기 자동 클릭" if F["test_click_reserve"].value else "")
                              + (" · 테스트: 보안문자 표시" if F["captcha_display"].value else "")
                              + (" · 테스트: 보안문자 나중에" if F["captcha_later"].value else "")
                              + (" · 테스트: 구역·좌석 자동" if F["auto_seat"].value else "")
                              + (" · 테스트: 좌석 선택 완료 자동" if F["auto_next"].value else "")
                              + (" · 테스트: 결제 자동 진행" if F["auto_pay"].value else "")
                              + (" · 테스트: 결제하기 자동" if F["auto_pay_final"].value else "")
                              + (" · 테스트: 결제 화면 기록" if F["pay_record"].value else "")
                              + (" · 헤드리스" if F["headless"].value else ""))
        p_method = self.seg_method.value
        day = day_label(self._date_index())
        self.run_sub.text = f"{p_method} · {day}"

    def _date_index(self) -> int:
        v = self.fields["date_index"].value
        if v == DATE_CUSTOM:
            try:
                return max(0, int(self.fields["date_custom"].value or 1) - 1)
            except (TypeError, ValueError):
                return 0
        return int(v or 0)

    def set_editing(self, on: bool) -> None:
        self._editing = on
        self.btn_edit.set_visibility(not on)  # 편집 중에는 숨기고, [저장]하면 다시 보임
        self._update_controls()
        self.seg_method.root.classes(remove="ro") if on else self.seg_method.root.classes(add="ro")
        for key, row in (("login_id", self.row_id), ("login_pw", self.row_pw)):
            el = self.fields[key]
            if on:
                el.props(remove="readonly")
                row.classes(add="editing")
            else:
                el.props("readonly")
                row.classes(remove="editing")

    # ---------- 편집·저장 ----------
    def _snap(self) -> dict:
        """지금 화면의 편집 값 (저장 상태와 비교용 — 추가했다 지우는 등 결과가 같으면 [저장]이 꺼진다, 2026-12-08)."""
        d = {k: el.value for k, el in self.fields.items()}
        d["login_method"] = self.seg_method.value
        d["zones"] = json.dumps(self.zones, ensure_ascii=False, sort_keys=True)
        return d

    def _changed(self, *_):
        if not self._loading and self.current:
            self._set_dirty(self._saved_snap is None or self._snap() != self._saved_snap)
            self._peeks()

    def _set_dirty(self, d: bool) -> None:
        self.dirty = d
        self._update_controls()

    def _update_controls(self) -> None:
        has = self.current is not None
        run = self.runs.runs.get(self.current) if has else None
        alive = bool(run and run.alive)
        pending = has and (self.dirty or self._editing)  # 편집 중이면 바뀐 게 없어도 [저장]으로 마칠 수 있게
        for b in self.save_btns + self.revert_btns:
            if b is not self.m_save:
                set_disabled(b, not pending)
        self.m_save.set_visibility(pending and self.view != "run")
        for b in (self.btn_run, self.btn_run2):
            set_disabled(b, not has or bool(run and run.state == STOPPING))
        self._paint_close(alive)
        n_alive = sum(1 for r in self.runs.runs.values() if r.alive)
        for b in (self.seg_badge, self.tab_badge):
            b.text = str(n_alive)
            b.set_visibility(n_alive > 0)
        self._paint_run(run, alive)

    def _paint_close(self, alive: bool) -> None:
        """[크롬 닫기] ↔ [강제 종료] (이 프로필 크롬을 정상 종료하는 중이거나 정상 종료가 안 됐을 때)."""
        if not hasattr(self, "btn_close"):
            return
        force = bool(self.current and self._closing.get(self.current))
        if getattr(self, "_close_force", None) != force:
            self._close_force = force
            self.btn_close.clear()
            with self.btn_close:
                ui.icon("dangerous" if force else "cancel_presentation")
                T("강제 종료" if force else "크롬 닫기")
            setcls(self.btn_close, "pill redfill" if force else "pill")
        set_disabled(self.btn_close, not self.current or alive)
        self.btn_close.props(f"title={'실행 중에는 닫을 수 없습니다 - 먼저 중지하세요' if alive else '이 프로필의 크롬(예매창 포함)을 닫습니다'}")

    def _close_log(self, name: str, line: str) -> None:
        run = self.runs.runs.get(name)
        if run:
            run.add(f"===== {line} =====")

    async def close_chrome(self) -> None:
        """이 프로필의 크롬(예매 페이지·예매창·헤드리스 모두)을 닫는다. 실행 중에는 닫지 않는다 (먼저 중지).
        2026-12-08: 강제 종료하면 크롬이 막 저장한 쿠키(카카오 간편로그인 등)가 사라진다(실측) → 정상 종료가 기본,
        그동안·정상 종료가 안 되면 버튼이 [강제 종료]로 바뀌고 누르면 예전처럼 강제 종료."""
        name = self.current
        if not name:
            return
        run = self.runs.runs.get(name)
        if run and run.alive:
            ui.notify("실행 중에는 크롬을 닫을 수 없습니다. 먼저 [중지]하세요", type="warning")
            return
        pdir = chrome_profile_dir(name)
        if self._closing.get(name):   # [강제 종료]
            try:
                n = await ng_run.io_bound(chrome_proc.close, pdir)
            except Exception as e:  # noqa: BLE001
                log.warning("크롬 강제 종료 실패: %s", e)
                ui.notify(f"크롬을 닫지 못했습니다: {e.__class__.__name__}", type="negative")
                return
            self._closing.pop(name, None)
            self._close_log(name, f"크롬 강제 종료 ({n}개)")
            ui.notify(f"'{name}' 크롬을 강제 종료했습니다", type="warning")
            self._update_controls()
            return
        self._closing[name] = "closing"
        self._update_controls()
        try:
            closed, left = await ng_run.io_bound(chrome_proc.close_graceful, pdir)
        except Exception as e:  # noqa: BLE001
            log.warning("크롬 정상 종료 실패: %s", e)
            closed, left = 0, 1
        if not self._closing.get(name):   # 기다리는 사이 [강제 종료]로 이미 닫음
            return
        if left:
            self._closing[name] = "stuck"
            self._close_log(name, "크롬이 정상 종료되지 않았습니다 - [강제 종료]를 누르면 바로 닫습니다")
            ui.notify("크롬이 정상 종료되지 않았습니다. [강제 종료]를 누르세요", type="warning")
        else:
            self._closing.pop(name, None)
            self._close_log(name, f"크롬 닫음 ({closed}개, 정상 종료 - 로그인 정보 저장됨)" if closed else "열린 크롬 없음")
            ui.notify(f"'{name}' 크롬을 닫았습니다 (예매창 포함)" if closed else f"'{name}' 로 열린 크롬이 없습니다",
                      type="positive" if closed else "info")
        self._update_controls()

    def _send_kakao_confirm(self) -> None:
        if not self.current:
            return
        flag = kakao_confirm_flag(self.current)
        flag.parent.mkdir(parents=True, exist_ok=True)
        flag.write_text(time.strftime("%H:%M:%S"), encoding="utf-8")
        ui.notify("인증 완료를 보냈습니다 - 크롬의 카카오 [확인]을 누릅니다", type="positive")

    def _send_captcha(self) -> None:
        text = (self.cap_input.value or "").strip()
        if not self.current or not text:
            ui.notify("보안문자를 입력하세요", type="warning")
            return
        f = captcha_answer_file(self.current)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
        self.cap_input.value = ""
        self.cap_note.text = f"보냈습니다 ({fmt_clock(time.time())}) - 크롬에 입력하고 [입력완료]를 누릅니다"
        ui.notify("보안문자를 보냈습니다", type="positive")

    def _reload_captcha(self) -> None:
        if not self.current:
            return
        f = captcha_answer_file(self.current)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("__reload__", encoding="utf-8")
        self.cap_note.text = "새로고침을 요청했습니다 - 새 그림이 곧 나타납니다"

    def _paint_captcha(self, run, alive: bool) -> None:
        """실행 중이고 보안문자 단계이며 그림이 있으면 카드 표시 (그림·오답 문구가 바뀔 때만 다시 그림)."""
        data = None
        if alive and run is not None and run.stage == 5 and self.current:
            try:
                f = captcha_image_file(self.current)
                if f.exists():
                    data = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = None
        if not data:
            if self._cap_key is not None:
                self._cap_key = None
                self.cap_card.set_visibility(False)
            return
        if data.get("key") != self._cap_key:
            first = self._cap_key is None
            self._cap_key = data.get("key")
            self.cap_img.set_source(data.get("img") or "")
            err = data.get("err")
            self.cap_err.text = f"'{err}' - 새 글자를 입력하세요" if err else ""
            self.cap_card.set_visibility(True)
            if first:
                self.cap_note.text = "크롬의 보안문자 입력칸에 넣고 [입력완료]를 누릅니다."
                self.cap_input.run_method("focus")

    def _paint_run(self, run, alive: bool) -> None:
        # 시작/중지 버튼 (바뀔 때만 다시 그림)
        if getattr(self, "_btn_alive", None) != alive:
            self._btn_alive = alive
            for b in (self.btn_run, self.btn_run2):
                b.clear()
                with b:
                    ui.icon("stop" if alive else "play_arrow")
                    T("중지" if alive else "시작")
                setcls(b, "pill " + ("red" if alive else "blue"))
        kind, _, _ = self._stage_info(self.current) if self.current else (None, None, None)
        self.m_dot.set_visibility(kind in ("run", "me"))
        setcls(self.m_dot, "dot live" + (" me" if kind == "me" else ""))
        p_interval = self.fields["open_check_interval"].value
        if not alive:
            st = run.state if run else IDLE
            k, t, s, cls = {
                ERROR: ("오류로 종료", "오류로 멈췄습니다", "아래 로그나 [오류 보고서]에서 원인을 확인하세요.", "card err"),
                DONE: ("종료됨", "중지했습니다", "다시 시작하려면 [시작]을 누르세요." + (
                    " 크롬 창이 아직 열려 있어 [시작]하면 지금 화면에서 이어서 진행합니다 (예매창이 있으면 보안문자·좌석부터, "
                    "없으면 오픈 감지·날짜 선택부터). 처음부터 하려면 [크롬 닫기] 후 시작하세요." if self.current in self._chrome_open
                    else ""), "card idle"),
            }.get(st, ("대기", "시작 전", "시작하면 크롬이 열리고 로그인까지 자동으로 진행됩니다.", "card idle"))
            setcls(self.card, cls)
            setcls(self.st_dot, "dot")
            self.st_k.text, self.st_t.text, self.st_s.text = k, t, s
            self.clock.text = "--:--"
            self.clock_s.text = "아직 시작하지 않음" if st == IDLE else ""
            for p in self.ps:
                setcls(p, "ps")
            self.cur.text = ""
            self.kakao_btn.set_visibility(False)
            self._paint_captcha(run, False)
            return
        stage, stext = run.stage, run.stage_text
        self.kakao_btn.set_visibility(stext == "카카오 인증" and run.state != STOPPING)
        self._paint_captcha(run, alive and run.state != STOPPING)
        me = stage in STAGE_ME or stext in USER_TEXTS
        setcls(self.card, "card me" if me else "card")
        setcls(self.st_dot, "dot live")
        if run.state == STOPPING:
            self.st_k.text, self.st_t.text, self.st_s.text = "중지 중", "중지하는 중", "정상 종료를 기다립니다 (3초 뒤 강제 종료)."
        else:
            self.st_k.text = ("완료" if stage == 8 else "직접 할 차례" if me else "대기 중" if stage in STAGE_WAIT
                              else "자동 진행 중")
            self.st_t.text = STAGE_TITLE.get(stext, "시작하는 중" if not stage else stext)
            self.st_s.text = {
                1: ("승인 후에도 크롬 화면이 넘어가지 않으면 아래 [카카오 인증 완료]를 누르세요." if stext == "카카오 인증"
                    else "공연 페이지를 열고 공지 팝업을 닫은 뒤 로그인합니다."),
                2: f"새로고침 없이 {p_interval}초마다 화면을 확인합니다.",
                3: "공연 페이지의 대기열 레이어가 사라지고 예매창이 열리면 이어서 지켜봅니다.",
                4: "설정한 순서의 날짜를 골라 두었습니다. 예매창이 열리면 보안문자 창과 좌석을 지켜봅니다.",
                5: "보안문자를 입력하면 좌석 배치도를 지켜봅니다.",
                6: "지금 보이는 배치도에 선택 가능한 좌석이 생기면 알려 드립니다.",
                7: "가격·할인·결제는 크롬에서 직접 진행하세요. 프로그램은 누르지 않습니다.",
                8: "예매 내역에서 결과를 확인하세요.",
            }.get(stage, "크롬을 여는 중입니다.")
        el = time.time() - (run.started_at or time.time())
        self.clock.text = fmt_elapsed(el)
        self.clock_s.text = f"경과 · {fmt_clock(run.started_at)} 시작" if run.started_at else ""
        # 지나온 단계는 done (대기열은 예매진입 뒤에 나와 순서가 뒤바뀔 수 있어 '지금보다 앞 + 지나온 단계'로 표시)
        for i, p in enumerate(self.ps, start=1):
            setcls(p, "ps" + (" now" if i == stage else " done" if i < stage else ""))
        self.cur.text = f"{stage}/{len(STAGE_NAMES)} · {STAGE_NAMES[stage - 1]}" + (" (직접)" if me else "") if stage else ""

    def _clear_errors(self) -> None:
        for el in self.fields.values():
            if hasattr(el, "error"):
                el.error = None
        self.form_error.text = ""

    def build_profile(self) -> Optional[Profile]:
        """입력값 → Profile. 오류는 해당 칸 아래에 표시하고 None."""
        self._clear_errors()
        F = {k: v.value for k, v in self.fields.items()}
        data = {
            "name": self.current, "login_method": self.seg_method.value, "login_id": (F["login_id"] or "").strip(),
            "login_pw": F["login_pw"] or "", "site": (F["site"] or "").strip(),
            "date_index": self._date_index(),
            "time_index": None if F["time_index"] in (None, TIME_AUTO) else int(F["time_index"]),
            "open_check_interval": F["open_check_interval"], "seat_watch_interval": F["seat_watch_interval"],
            "open_watch": F["open_watch"] or "즉시",
            "test_click_reserve": bool(F["test_click_reserve"]),
            "captcha_display": bool(F["captcha_display"]),
            "captcha_later": bool(F["captcha_later"]),
            "auto_seat": bool(F["auto_seat"]),
            "auto_next": bool(F["auto_next"]),
            "pay_record": bool(F["pay_record"]),
            "seat_count": int(F["seat_count"] or 1), "adjacent": bool(F["adjacent"]) and int(F["seat_count"] or 1) >= 2,
            "auto_pay": bool(F["auto_pay"]), "auto_pay_final": bool(F["auto_pay_final"]),
            "pay_method_1": F["pay_method_1"] or "무통장 입금", "pay_method_2": F["pay_method_2"] or "없음",
            "headless": bool(F["headless"]),
            "seat_notify_cooldown": int(F["seat_notify_cooldown"] or 0), "memo": F["memo"] or "",
            "legacy": self._legacy, "notify": [],
            "zones": [dict(z) for z in self.zones],
        }
        key_of = []
        if F["tg_on"] or F["tg_token"] or F["tg_chat"]:
            data["notify"].append({"type": "telegram", "enabled": bool(F["tg_on"]),
                                   "bot_token": F["tg_token"] or "", "chat_id": F["tg_chat"] or ""})
            key_of.append("tg_token")
        if F["slack_on"] or F["slack_url"]:
            data["notify"].append({"type": "slack", "enabled": bool(F["slack_on"]), "webhook_url": F["slack_url"] or ""})
            key_of.append("slack_url")
        if F["discord_on"] or F["discord_url"]:
            data["notify"].append({"type": "discord", "enabled": bool(F["discord_on"]),
                                   "webhook_url": F["discord_url"] or ""})
            key_of.append("discord_url")
        try:
            p = Profile.model_validate(data)
        except ValidationError as e:
            other = []
            for err in e.errors():
                loc, msg = err.get("loc", ()), err.get("msg", "").removeprefix("Value error, ")
                key = str(loc[0]) if loc else ""
                if key == "notify" and len(loc) >= 3 and isinstance(loc[1], int):
                    key = key_of[loc[1]]
                    if loc[2] == "chat_id":
                        key = "tg_chat"
                el = self.fields.get(key)
                if el is not None and hasattr(el, "error"):
                    el.error = msg
                    self._open_section_of(key)
                else:
                    other.append(msg)
            self.form_error.text = "\n".join(other)
            return None
        if F["tg_on"] and not ((F["tg_token"] or "").strip() and (F["tg_chat"] or "").strip()):
            self.fields["tg_token"].error = "봇 토큰과 채팅 ID를 모두 입력하세요"
            self._open_section_of("tg_token")
            return None
        return p

    def _open_section_of(self, key: str) -> None:
        sec = (self.sec_noti if key.startswith(("tg_", "slack", "discord")) else
               self.sec_adv if key in ("open_check_interval", "open_watch", "seat_watch_interval", "seat_notify_cooldown",
                                       "memo") else
               self.sec_acc if key.startswith("login") else self.sec_show)
        sec.classes(add="open")
        if sec is self.sec_acc:
            self.set_editing(True)

    def save(self) -> bool:
        if not self.current:
            return False
        p = self.build_profile()
        if p is None:
            ui.notify("저장하지 못했습니다. 빨간 글씨를 확인하세요.", type="warning")
            return False
        try:
            self.store.save(p)
        except ProfileError as e:
            ui.notify(str(e), type="negative", multi_line=True)
            return False
        self._saved_snap = self._snap()
        self._set_dirty(False)
        self._hide_nudge()
        self._saved_text()
        self.set_editing(False)
        it = self._items.get(p.name)
        if it:
            it["summary"] = f"{p.login_method} · {day_label(p.date_index)}"
            self._paint_item(p.name)
        ui.notify(f"'{p.name}' 저장됨", type="positive")
        return True

    def revert(self) -> None:
        if self.current:
            p = self.store.load(self.current)
            self._fill(p)
            self._set_dirty(False)
            self.set_editing(not p.login_id)
            self._hide_nudge()

    def _on_key(self, e) -> None:
        if e.action.keydown and e.key == "s" and (e.modifiers.ctrl or e.modifiers.meta):
            self.save()

    def open_site(self) -> None:
        url = (self.fields["site"].value or "").strip()
        ui.navigate.to(url if url.startswith(("http://", "https://")) else MELON_HOME, new_tab=True)

    # ---------- 프로필 관리 ----------
    async def _ask_new_name(self, title: str, default: str = "") -> Optional[str]:
        name = await alert(title, "크롬 프로필 폴더 이름으로도 쓰입니다.", {"ok": "확인", "cancel": "취소"},
                           icon="music_note", ask="프로필 이름", value=default)
        return self._check_new_name(name)

    def _check_new_name(self, name: Optional[str]) -> Optional[str]:
        if not name:
            return None
        try:
            Profile(name=name)
        except ValidationError as e:
            ui.notify(e.errors()[0]["msg"].removeprefix("Value error, "), type="warning")
            return None
        if self.store.exists(name):
            ui.notify(f"'{name}' 프로필이 이미 있습니다", type="warning")
            return None
        return name

    async def require_profile(self) -> None:
        """프로필이 0개(처음 실행·모두 삭제)면 만들기 창을 띄운다. 취소·바깥 클릭·Esc 로 닫히지 않는다 (2026-12-08 사용자 요청)."""
        if self._requiring or self.store.names():
            return
        self._requiring = True
        try:
            while not self.store.names():
                name = await alert("프로필을 만드세요", "프로필이 하나도 없습니다. 먼저 하나 만들어야 런처를 쓸 수 있습니다. "
                                   "크롬 프로필 폴더 이름으로도 쓰입니다.", {"ok": "만들기"}, icon="music_note",
                                   ask="프로필 이름", persistent=True)
                name = self._check_new_name(name)
                if name:
                    self.store.save(Profile(name=name))
                    self.refresh_list(name)
                    self._load(name)
                    self.show("settings")
                elif not self.store.names():
                    ui.notify("프로필 이름을 입력하세요", type="warning")
        finally:
            self._requiring = False

    async def new_profile(self) -> None:
        if self._blocked(self.new_profile):
            return
        name = await self._ask_new_name("새 프로필")
        if name:
            self.store.save(Profile(name=name))
            self.refresh_list(name)
            self._load(name)
            self.show("settings")

    async def duplicate_profile(self, src: Optional[str] = None) -> None:
        src = src or self.current
        if not src or self._blocked(lambda: self.duplicate_profile(src)):
            return
        name = await self._ask_new_name("프로필 복제", f"{src}-2")
        if name:
            try:
                self.store.duplicate(src, name)
            except ProfileError as e:
                ui.notify(str(e), type="negative")
                return
            self.refresh_list(name)
            self._load(name)
            ui.notify("복제했습니다. 날짜 등 다른 부분만 고쳐 저장하세요.")

    async def rename_profile(self, old: Optional[str] = None) -> None:
        old = old or self.current
        if not old:
            return
        if self.runs.runs.get(old) and self.runs.runs[old].alive:
            ui.notify("실행 중인 프로필은 이름을 바꿀 수 없습니다. 먼저 중지하세요.", type="warning")
            return
        if old == self.current and self._blocked(lambda: self.rename_profile(old)):
            return
        name = await self._ask_new_name("이름 변경", old)
        if name:
            try:
                self.store.rename(old, name)
            except ProfileError as e:
                ui.notify(str(e), type="negative")
                return
            self.runs.runs.pop(old, None)
            if old == self.current:
                self.current = None
            self.refresh_list(name)
            self._load(name)

    async def delete_profile(self, name: Optional[str] = None) -> None:
        name = name or self.current
        if not name:
            return
        if self.runs.runs.get(name) and self.runs.runs[name].alive:
            ui.notify("실행 중인 프로필은 삭제할 수 없습니다. 먼저 중지하세요.", type="warning")
            return
        r = await alert(f"'{name}' 프로필을 삭제하겠습니까?", "로그 파일은 남습니다. 이 동작은 되돌릴 수 없습니다.",
                        {"danger": "삭제", "cancel": "취소"}, icon="delete_outline")
        if r == "danger":
            self.store.delete(name)
            self.runs.runs.pop(name, None)
            if name == self.current:
                self.current = None
                self._set_dirty(False)
            self.refresh_list()

    # ---------- 알림 테스트 ----------
    async def send_test(self) -> None:
        p = self.build_profile()
        for t in self.test_meta.values():
            setcls(t, "meta")
            t.text = ""
        if p is None:
            ui.notify("입력 오류를 먼저 고치세요", type="warning")
            return
        chans = p.active_channels()
        if not chans:
            ui.notify("켠 알림 채널이 없습니다", type="warning")
            return
        for t in self.test_meta.values():
            t.text = ""
        res = await ng_run.io_bound(Notifier(chans).send, f"[{p.name}] get_mt_seat 테스트 알림입니다", True)
        names = {"telegram": "텔레그램", "slack": "Slack", "discord": "Discord"}
        for r in res:
            t = self.test_meta.get(names.get(r.channel.lower(), r.channel))
            if t is None:
                continue
            t.text = f"✓ {fmt_clock(time.time())} 테스트 성공" if r.ok else f"실패: {r.detail}"
            setcls(t, "meta " + ("ok" if r.ok else "no"))

    # ---------- 실행 ----------
    async def toggle_run(self) -> None:
        run = self.runs.runs.get(self.current) if self.current else None
        if run and run.alive:
            self.stop()
        else:
            await self.start()

    async def start(self) -> None:
        name = self.current
        if not name:
            return
        if self.dirty:
            r = await alert("변경 사항을 저장하고 시작하겠습니까?", "", {"yes": "저장 후 시작", "cancel": "취소"})
            if r != "yes" or not self.save():
                return
        try:
            p = self.store.load(name)
        except ProfileError as e:
            ui.notify(str(e), type="negative")
            return
        if not p.site:
            self.show("settings")
            self.fields["site"].error = "공연 페이지 주소를 입력하세요"
            return
        if not p.active_channels():
            r = await alert("켜진 알림 채널이 없습니다", "화면 로그로만 알 수 있습니다. 그래도 시작하겠습니까?",
                            {"yes": "시작", "cancel": "취소"}, icon="notifications_off")
            if r != "yes":
                return
        try:
            self.runs.start(name, 1 if self.debug_sw.value else 2)
        except (RuntimeError, OSError) as e:
            ui.notify(f"실행 실패: {e}", type="negative")
            return
        self._entries, self._seq = [], 0
        self._render_log()
        self.show("run")
        self._paint_item(name)

    def stop(self) -> None:
        if self.current:
            self.runs.stop(self.current)
            self._update_controls()

    # ---------- 로그 (최신이 위) ----------
    def _visible(self, e: LogEntry) -> bool:
        return LV_RANK[e.lv] >= {1: 0, 2: 2, 3: 3}[self.log_filter.value]

    def _add_row(self, e: LogEntry, fresh: bool) -> None:
        with self.log_box:
            row = E("div", f"row {e.lv}" + (" new" if fresh else ""))
            with row:
                T(e.tm, "span", "tm")
                T("", "span", f"lv {e.lv}")
                T(e.msg, "span", "msg")
        row.move(target_index=0)
        if fresh:
            self._fresh.append(row)
        kids = list(self.log_box.default_slot.children)
        for old in kids[MAX_LOG_ROWS:]:
            self.log_box.remove(old)

    def _render_log(self) -> None:
        self.log_box.clear()
        self._fresh = []
        shown = [e for e in self._entries if self._visible(e)][-MAX_LOG_ROWS:]
        for e in shown:
            self._add_row(e, False)
        if not shown:
            with self.log_box:
                T("아직 로그가 없습니다." if not self._entries else "이 조건에 맞는 로그가 없습니다.", "div", "empty")

    def _pull_log(self) -> None:
        if not self.current:
            return
        run = self.runs.runs.get(self.current)
        if not run:
            return
        lines, self._seq = run.since(self._seq)
        if not lines:
            return
        for r in self._fresh:
            r.classes(remove="new")
        self._fresh = []
        if not self._entries and self.log_box.default_slot.children:
            self.log_box.clear()
        for line in lines:
            e = parse_line(line, self._entries[-1] if self._entries else None)
            self._entries.append(e)
            if self._visible(e):
                self._add_row(e, True)
        del self._entries[:-5000]

    def tick(self) -> None:
        self._pull_log()
        sig = "|".join(f"{n}:{r.state}:{r.stage}:{r.stage_text}" for n, r in self.runs.runs.items())
        if sig != self._sig:
            self._sig = sig
            if set(self.store.names()) != set(self._items):
                self.refresh_list()
        for n in self._items:
            self._paint_item(n)
        self._update_controls()

    def clear_log(self) -> None:
        """화면 로그 지우기 (로그 파일 run.log 는 그대로). 실행 중이면 이후 줄부터 다시 쌓인다."""
        run = self.runs.runs.get(self.current) if self.current else None
        if run:
            with run.lock:
                run.lines.clear()
        self._entries = []
        self._render_log()

    def open_logs(self) -> None:
        open_path(profile_log_dir(self.current) if self.current else LOGS_DIR)

    async def show_crash(self) -> None:
        d = profile_log_dir(self.current) if self.current else LOGS_DIR
        crashes = sorted(d.glob("*-crash.txt")) if d.exists() else []
        if not crashes:
            ui.notify("오류 보고서가 없습니다")
            return
        text = crashes[-1].read_text(encoding="utf-8", errors="replace")
        with ui.dialog() as dlg, ui.card().classes("sheet w-[900px] max-w-full"):
            T(crashes[-1].name, "b")
            ui.code(text[-20000:], language="text").classes("w-full max-h-[60vh] overflow-auto")
            with E("div").style("display:flex;gap:8px;justify-content:flex-end;width:100%"):
                Btn("파일 위치 열기", "pill", on_click=lambda: open_path(d))
                Btn("닫기", "pill blue", on_click=dlg.close)
        dlg.open()


# ============================================================ 설치·환경 (I1)
class SetupPage:
    def __init__(self, store: ProfileStore, runs: RunManager):
        self.store = store
        self.runs = runs

    def build(self) -> None:
        install_page()
        info = setup_env.os_info()
        with E("div", "mnav m-only"):
            with E("div", "ttl"):
                T("설치·환경")
            Btn("", "iconbtn", icon="power_settings_new", on_click=lambda: confirm_shutdown(self.runs))
        with E("div", "content"):
            with E("header", "bar"):
                with E("div", "l"):
                    with E("span", "appicon").style("margin-right:6px"):
                        ui.icon("confirmation_number")
                    T("런처", "span", "navlink").on("click", lambda: go("/"))
                    T("설치·환경", "span", "navlink on")
                E("div")
                with E("div", "r"):
                    Btn("", "iconbtn", icon="power_settings_new", on_click=lambda: confirm_shutdown(self.runs)).props(
                        "title=런처 종료")
            with E("main", "main"):
                with E("div", "title"):
                    with E("div"):
                        T("설치·환경", "h1")
                        T(f"get_mt_seat v{__version__}", "div", "subt")
                    with E("div", "r"):
                        Btn("런처로 이동", "pill blue", icon_right="arrow_forward", on_click=lambda: go("/"))

                # 표시 순서 (2026-12-08 사용자 요청): 바로가기 → PC 시계 → 이 컴퓨터 → 패키지 업데이트 → 환경 점검 → v1 설정 가져오기
                self._group("바로가기")
                where = {"windows": "바탕화면에 .lnk", "macos": "~/Applications 에 앱",
                         "linux": "앱 메뉴(.desktop)와 바탕화면"}[info["system"]]
                with E("div", "grp"):
                    with E("div", "row has-ic"):
                        with E("span", "tile appimg"):
                            ui.image(icon_data_uri()).props("no-spinner no-transition")
                        with E("div", "name"):
                            T("현재 바로가기", "div")
                            self.shortcut_state = T("확인 중…", "div", "meta").props("data-k=shortcut-state")
                    with E("div", "row action") as b:
                        ui.icon("add_link")
                        self.shortcut_btn = T("바로가기 만들기")
                    b.on("click", self.make_shortcut)
                    b.props("data-k=make-shortcut")
                T(f"{where} 바로가기를 만듭니다 (아이콘: 위 티켓 그림). 다음부터는 바로가기로 런처를 여세요.", "p", "note")
                E("div").style("height:22px")

                # PC 시계 ↔ 멜론 서버 (2026-12-08 사용자 요청 '서버 시간에 맞추기'). 사전 노출 예매하기 버튼은 PC 시계로 열린다
                self._group("PC 시계 (멜론 서버 기준)")
                with E("div", "grp"):
                    with E("div", "row has-ic"):
                        with E("span", "tile").style("background:var(--orange, #ff9500)"):
                            ui.icon("schedule")
                        with E("div", "name"):
                            T("PC 시계와 서버 시계 차이", "div")
                            self.clock_state = T("측정 중…", "div", "meta").props("data-k=clock-state")
                        with E("span", "r"):
                            self.btn_clock_check = T("다시 측정", "span", "link").on("click", self.check_clock)
                    with E("div", "row action") as self.btn_clock_sync:
                        ui.icon("update")
                        T("서버 시간에 맞추기")
                    self.btn_clock_sync.on("click", self.sync_clock)
                    self.btn_clock_sync.props("data-k=clock-sync")
                    # 상시 맞추기 (2026-12-08 사용자 요청): 켜 두면 런처가 켜질 때마다 바로 시작, n분마다 자동 확인·맞춤
                    cs = clock_sync.load_settings(DATA_DIR)
                    with E("div", "row"):
                        with E("div", "name"):
                            T("상시 맞추기", "div")
                            self.clock_agent = T("", "div", "meta").props("data-k=clock-agent").style(
                                "white-space:normal;overflow:visible")
                        E("span", "grow")
                        self.clock_auto = ui.switch(value=cs["clock_auto"]).classes("ios").props("data-k=clock-auto")
                    with E("div", "row editing") as self.clock_iv_row:
                        T("확인 간격", "span", "k")
                        E("span", "grow")
                        self.clock_iv = ui.number(value=cs["clock_interval_min"], min=clock_sync.INTERVAL_RANGE[0],
                                                  max=clock_sync.INTERVAL_RANGE[1], step=1, format="%d", suffix="분마다").props(
                            "borderless dense data-k=clock-interval").classes("narrow wide")
                    self.clock_iv_row.bind_visibility_from(self.clock_auto, "value")
                    self.clock_auto.on_value_change(self._toggle_clock_auto)
                    self.clock_iv.on_value_change(self._clock_interval)
                T("멜론 서버 시간에 PC 시계를 맞춥니다 (오차 약 0.02초). 시간을 바꾸려면 관리자 권한이 필요해 Windows 확인창이 "
                  "뜹니다 → [예]. PC가 빠르면 오픈 전에 눌려 '올바른 접근이 아닙니다'가, 느리면 예매하기가 그만큼 늦게 열립니다.\n"
                  "수동: 필요할 때 [서버 시간에 맞추기]를 누릅니다. 상시: 런처가 켜지면 바로 맞추고 정한 간격마다 다시 확인해 "
                  "어긋나면 맞춥니다 (Windows 자동 동기화가 다시 바꿔도 되돌림). 확인창은 상시를 켤 때·런처를 켤 때 한 번만 뜹니다.",
                  "p", "note").style("white-space:pre-line")
                E("div").style("height:22px")

                self._group("이 컴퓨터")
                with E("div", "grp"):
                    with E("div", "row has-ic"):
                        with E("span", "tile").style("background:var(--blue)"):
                            ui.icon({"windows": "window", "macos": "laptop_mac", "linux": "terminal"}[info["system"]])
                        T(info["label"], "span", "name")
                        T("지원됨", "span", "meta ok")
                    with E("div", "row"):
                        T("데이터 폴더", "span", "k")
                        T(str(DATA_DIR), "span", "v")
                    with E("div", "row"):
                        T("프로그램 폴더", "span", "k")
                        T(str(ROOT), "span", "v")
                E("div").style("height:22px")

                self._group("패키지 업데이트")
                with E("div", "grp"):
                    with E("div", "row action") as self.btn_sync:
                        ui.icon("system_update")
                        T("패키지 업데이트 (uv sync)")
                    self.btn_sync.on("click", self.uv_sync)
                    self.sync_log = T("", "div", "term")
                T("처음 설치는 install 스크립트가 이미 했습니다. 새 버전을 받은 뒤에 누르세요. 실행 중이라 일부 파일을 바꾸지 "
                  "못하면 런처를 종료하고 install 스크립트를 다시 실행하세요.", "p", "note")
                E("div").style("height:22px")

                with E("div", "sec-h").style("cursor:default"):
                    T("환경 점검", "h2")
                    with E("span", "r"):
                        self.btn_check = T("다시 점검", "span", "link").on("click", lambda: self.run_checks(True))
                self.checks = E("div", "grp chk")
                self.summary = T("점검 중…", "p", "note")
                E("div").style("height:22px")

                self._group("v1 설정 가져오기 (선택)")
                with E("div", "grp"):
                    with E("div", "row action") as b:
                        ui.icon("input")
                        T("v1 설정(txt) 가져오기…")
                    b.on("click", self.import_legacy)
                T("예전 버전 data 폴더의 *_data.txt 를 프로필로 옮깁니다. 보조 모드에서 쓰지 않는 v1 값은 프로필의 legacy "
                  "항목에 보존됩니다.", "p", "note")
        with E("nav", "tabbar m-only"):
            with E("span").on("click", lambda: go("/?view=settings")):
                ui.icon("tune")
                T("설정")
            with E("span").on("click", lambda: go("/?view=zones")):
                ui.icon("grid_view")
                T("구역")
            with E("span").on("click", lambda: go("/?view=run")):
                ui.icon("show_chart")
                T("실행")
            with E("span", "on"):
                ui.icon("build")
                T("설치·환경")
        ui.timer(0.1, lambda: self.run_checks(False), once=True)
        ui.timer(0.2, self.refresh_shortcut, once=True)
        ui.timer(0.3, self.check_clock, once=True)
        ui.timer(2.0, self._paint_agent)
        ui.timer(0.1, self._paint_agent, once=True)

    def _paint_agent(self) -> None:
        """상시 맞추기 도우미 상태 (clock_state.json)."""
        on = bool(self.clock_auto.value)
        st = clock_sync.read_state(DATA_DIR)
        alive = clock_sync.pid_alive(st.get("agent_pid"))
        if not on:
            txt, cls = "꺼짐 - 수동으로 [서버 시간에 맞추기]를 누릅니다", "meta"
        elif not alive:
            txt, cls = "켜져 있지만 도우미가 돌고 있지 않음 - 스위치를 껐다 켜세요 (Windows 확인창에서 [예])", "meta no"
        elif st.get("checking") and not st.get("last"):
            txt, cls = "켜짐 · 첫 확인 중…", "meta"
        else:
            res = st.get("result")
            what = {"ok": "맞춤", "near": "바꿀 필요 없음", "dry-run": "시험 모드라 바꾸지 않음",
                    "error": f"측정 실패({st.get('error')})"}.get(res, f"실패({res})")
            off = (st.get("after") or st.get("before") or {}).get("offset")
            now_txt = f" · 지금 {clock_sync.describe(off)}" if off is not None else ""
            nxt = "확인 중…" if st.get("checking") else (f"다음 {fmt_clock(st['next'])}" if st.get("next") else "")
            txt = (f"켜짐 · {st.get('interval_min', '?')}분마다 · 마지막 {fmt_clock(st['last'])} {what}{now_txt} · {nxt}"
                   if st.get("last") else "켜짐")
            cls = "meta ok" if res in ("ok", "near", "dry-run") else "meta no"
        if self.clock_agent.text != txt:
            self.clock_agent.text = txt
            setcls(self.clock_agent, cls)

    def _set_auto_quiet(self, v: bool) -> None:
        self._clock_quiet = True
        try:
            self.clock_auto.value = v
        finally:
            self._clock_quiet = False

    async def _toggle_clock_auto(self, e) -> None:
        if getattr(self, "_clock_quiet", False):
            return
        on = bool(e.value)
        clock_sync.save_settings(DATA_DIR, clock_auto=on)
        if on:
            if sys.platform != "win32" and os.environ.get("GMS_CLOCK_DRYRUN") != "1":
                ui.notify("이 기능은 Windows 에서만 됩니다", type="warning")
                clock_sync.save_settings(DATA_DIR, clock_auto=False)
                self._set_auto_quiet(False)
                return
            self.clock_agent.text = "도우미를 켜는 중… Windows 확인창이 뜨면 [예]를 누르세요"
            r = await ng_run.io_bound(clock_sync.start_agent, DATA_DIR, os.getpid())
            if r in ("ok", "running"):
                ui.notify("상시 맞추기를 켰습니다 - 지금 맞추고 정한 간격마다 다시 확인합니다", type="positive")
            else:
                clock_sync.save_settings(DATA_DIR, clock_auto=False)
                self._set_auto_quiet(False)
                ui.notify("Windows 확인창에서 취소해 켜지 않았습니다" if r == "cancelled" else f"도우미를 켜지 못했습니다 ({r})",
                          type="warning")
        else:
            ui.notify("상시 맞추기를 껐습니다 (도우미는 몇 초 안에 끝남)")
        self._paint_agent()

    def _clock_interval(self, e) -> None:
        try:
            v = int(e.value)
        except (TypeError, ValueError):
            return
        lo, hi = clock_sync.INTERVAL_RANGE
        if lo <= v <= hi:
            clock_sync.save_settings(DATA_DIR, clock_interval_min=v)

    def _show_clock(self, m: Optional[dict], extra: str = "") -> None:
        if not m:
            self.clock_state.text = "측정 실패 (인터넷 연결 확인)" + extra
            setcls(self.clock_state, "meta no")
            return
        off = m["offset"]
        ok = abs(off) < 0.2
        self.clock_state.text = f"{clock_sync.describe(off)} (오차 ±{(m['hi'] - m['lo']) / 2:.2f}초){extra}"
        setcls(self.clock_state, "meta " + ("ok" if ok else "no"))

    async def check_clock(self) -> None:
        self.clock_state.text = "측정 중… (약 8초)"
        setcls(self.clock_state, "meta")
        try:
            m = await ng_run.io_bound(clock_sync.measure)
        except Exception as e:  # noqa: BLE001
            log.info("시계 측정 실패: %s", e)
            m = None
        self._show_clock(m)

    async def sync_clock(self) -> None:
        if sys.platform != "win32":
            ui.notify("이 기능은 Windows 에서만 됩니다. macOS/Linux 는 시스템 설정의 자동 시간 맞추기를 쓰세요", type="warning")
            return
        set_disabled(self.btn_clock_sync, True)
        self.clock_state.text = "맞추는 중… 측정 뒤 Windows 확인창이 뜨면 [예]를 누르세요"
        setcls(self.clock_state, "meta")
        try:
            r = await ng_run.io_bound(clock_sync.sync)
        except Exception as e:  # noqa: BLE001
            log.warning("서버 시간에 맞추기 실패: %s", e)
            r = {"result": f"failed:{e.__class__.__name__}", "before": None, "after": None}
        finally:
            set_disabled(self.btn_clock_sync, False)
        res = r["result"]
        if res == "ok":
            self._show_clock(r["after"], f" · 맞춤 (전: {clock_sync.describe(r['before']['offset'])})")
            ui.notify("PC 시계를 서버 시간에 맞췄습니다", type="positive")
        elif res == "near":
            self._show_clock(r["before"], " · 바꿀 필요 없음")
            ui.notify("이미 서버 시간과 거의 같습니다", type="info")
        elif res == "cancelled":
            self._show_clock(r["before"], " · 취소됨")
            ui.notify("Windows 확인창에서 취소해 바꾸지 않았습니다", type="warning")
        else:
            self._show_clock(r.get("before"), f" · 실패 ({res})")
            ui.notify(f"시계를 바꾸지 못했습니다 ({res})", type="negative")

    async def refresh_shortcut(self) -> None:
        found = await ng_run.io_bound(shortcuts.existing)
        broken = await ng_run.io_bound(shortcuts.stale, found) if found else []
        if broken:
            self.shortcut_state.text = "있지만 깨짐 (실행 파일 이름이 바뀜) - 아래 [바로가기 다시 만들기]를 누르세요 · " +                 ", ".join(str(p) for p in broken)
            setcls(self.shortcut_state, "meta no")
            self.shortcut_btn.text = "바로가기 다시 만들기"
        elif found:
            self.shortcut_state.text = "있음 · " + ", ".join(str(p) for p in found)
            setcls(self.shortcut_state, "meta ok")
            self.shortcut_btn.text = "바로가기 다시 만들기 (아이콘 갱신)"
        else:
            self.shortcut_state.text = "현재 바로가기 없음"
            setcls(self.shortcut_state, "meta no")
            self.shortcut_btn.text = "바로가기 만들기"

    @staticmethod
    def _group(title: str) -> None:
        with E("div", "sec-h").style("cursor:default"):
            T(title, "h2")

    async def run_checks(self, include_driver: bool) -> None:
        self.summary.text = "점검 중…" + (" (ChromeDriver는 처음에 내려받느라 시간이 걸릴 수 있습니다)" if include_driver else "")
        results = await ng_run.io_bound(setup_env.run_all, include_driver)
        self.checks.clear()
        with self.checks:
            for c in results:
                with E("div", "row"):
                    T("✓" if c.ok else "!", "span", "ok" if c.ok else "no").style("width:16px;flex:none")
                    T(c.name, "span", "k")
                    with E("div", "d"):
                        T(c.detail, "span")
                        if c.fix:
                            T(c.fix, "span", "fix")
        bad = [c.name for c in results if not c.ok]
        self.summary.text = "모든 항목이 정상입니다." if not bad else f"확인이 필요한 항목: {', '.join(bad)}"

    async def uv_sync(self) -> None:
        cmd = setup_env.uv_sync_command()
        out = ["$ " + " ".join(cmd)]
        self.sync_log.text = out[0]
        try:
            proc = await asyncio.create_subprocess_exec(*cmd, cwd=str(ROOT), stdout=asyncio.subprocess.PIPE,
                                                        stderr=asyncio.subprocess.STDOUT)
        except OSError as e:
            self.sync_log.text += f"\nuv를 실행할 수 없습니다: {e}. install 스크립트로 uv를 설치하세요."
            return
        assert proc.stdout is not None
        async for raw in proc.stdout:
            out.append(raw.decode("utf-8", errors="replace").rstrip())
            self.sync_log.text = "\n".join(out[-200:])
        code = await proc.wait()
        out.append("완료" if code == 0 else f"실패 (코드 {code}) - 위 메시지를 확인하세요")
        self.sync_log.text = "\n".join(out[-200:])
        if code == 0:
            await self.run_checks(False)

    async def make_shortcut(self) -> None:
        try:
            made = await ng_run.io_bound(shortcuts.create)
        except (OSError, RuntimeError) as e:
            ui.notify(f"바로가기를 만들지 못했습니다: {e}", type="negative", multi_line=True)
            return
        ui.notify("바로가기를 만들었습니다: " + ", ".join(str(p) for p in made), type="positive")
        await self.refresh_shortcut()

    async def import_legacy(self) -> None:
        path = await alert("v1 설정 가져오기", "*_data.txt 가 있는 폴더 경로를 입력하세요.", {"ok": "가져오기", "cancel": "취소"},
                           icon="input", ask="폴더 경로", value=str(LEGACY_DATA_DIR))
        if not path:
            return
        d = Path(path).expanduser()
        if not d.is_dir():
            ui.notify(f"폴더가 없습니다: {d}", type="warning")
            return
        done, failed = migrate_legacy_dir(d, self.store)
        msg = f"가져옴: {', '.join(done) or '없음'}"
        if failed:
            msg += "\n건너뜀/실패: " + ", ".join(failed)
        await alert("가져오기 결과", msg, icon="input")


def register(runs: RunManager, store_factory=ProfileStore) -> None:
    ui.button.default_props("no-caps")

    @ui.page("/")
    def launcher_page(view: str = "settings"):
        ui.page_title("get_mt_seat 예매 보조")
        LauncherPage(store_factory(), runs, view).build()

    @ui.page("/setup")
    def setup_page():
        ui.page_title("설치·환경 - get_mt_seat")
        SetupPage(store_factory(), runs).build()
