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
from ..notify import Notifier
from ..paths import DATA_DIR, LEGACY_DATA_DIR, LOGS_DIR, ROOT, profile_log_dir
from ..procs import DONE, ERROR, IDLE, RUNNING, STOPPING, RunManager

log = logging.getLogger("web.pages")
THEME = (Path(__file__).with_name("theme.css")).read_text(encoding="utf-8")
ORDINALS = ["첫째", "둘째", "셋째", "넷째", "다섯째", "여섯째", "일곱째", "여덟째", "아홉째", "열째",
            "열한째", "열두째", "열셋째", "열넷째", "열다섯째"]
DATE_CUSTOM = -2
DATE_OPTIONS = {0: "첫째 날", 1: "둘째 날", 2: "셋째 날", DATE_CUSTOM: "직접 입력…"}
MELON_HOME = "https://ticket.melon.com/"


def day_label(i: Optional[int]) -> str:
    if i is None:
        return "날짜 직접"
    return f"{ORDINALS[i]} 날" if 0 <= i < len(ORDINALS) else f"{i + 1}번째 날"
STAGE_NAMES = ["접속·로그인", "오픈 감지", "날짜 선택", "예매하기·보안문자", "좌석·결제"]
STAGE_TITLE = {"접속·로그인": "공연 페이지에 접속해 로그인하는 중", "오픈 감지": "예매 오픈을 기다리는 중",
               "날짜 선택": "날짜를 선택하는 중", "예매하기": "크롬에서 예매하기를 누르세요",
               "보안문자": "보안문자를 입력하세요", "좌석·결제": "좌석을 고르고 결제를 진행하세요"}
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
                ask: Optional[str] = None, value: str = "") -> Optional[str]:
    """macOS 알림창. buttons: {키: 글자} — 첫 키가 기본(파랑), 'cancel' 은 회색, 'danger:' 로 시작하는 키는 빨강.
    ask 가 있으면 입력칸을 보여 주고 확인 시 입력값을 돌려준다."""
    buttons = buttons or {"ok": "확인"}
    with ui.dialog() as d, ui.card().classes("alert"):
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
            msg = re.sub(r"^\[단계 (\d)/5\] ", r"단계 \1/5 · ", msg)
        return LogEntry(tm, lv, msg)
    if line.startswith("====="):
        lv = "e" if "오류" in line else "ok"
        return LogEntry(time.strftime("%H:%M:%S"), lv, line.strip("= ").strip())
    return LogEntry("", prev.lv if prev else "i", line)  # traceback 등 이어지는 줄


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
            T("주소를 비워 두면 [사이트 열기]는 멜론티켓 홈으로 갑니다.\n"
              "예매가 열리면 위에서부터 이 순서의 날짜를 선택합니다. 고르지 않으면 첫째 날, 넷째 날부터는 [직접 입력].",
              "p", "note")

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
                    T("자세한 로그로 실행", "span", "name")
                    self.debug_sw = ui.switch().classes("ios")  # 프로필 값이 아님 (이번 화면에서만)
            T("감지는 페이지를 읽기만 하고 클릭하지 않습니다. 자세한 로그는 문제를 찾을 때만 켜세요.", "p", "note")
        self.form_error = T("", "p", "note err")

    # ---------- 구역 (껍데기: 기록만, 실행에는 아직 안 쓰임) ----------
    def _build_zones(self) -> None:
        self._edit_title("z")
        with E("div", "sec-h").style("cursor:default"):
            T("구역 추가", "h2")
        with E("div", "grp"):
            with self._row("row editing"):
                T("구역명", "span", "k")
                self.zone_name = ui.input(placeholder="예: R석 A구역").props("borderless dense data-k=zone-name")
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
            with self._row("row action") as add:
                ui.icon("add_circle_outline")
                T("목록에 추가")
            add.on("click", self.add_zone)
            add.props("data-k=zone-add")
        T("먼저 시작 칸(하늘색)을 고르고, 필요하면 한 칸 더 눌러 방향(남색, 화살표)을 정하세요. 위쪽이 무대입니다.\n"
          "시작 칸을 다시 누르면 모두 지워지고, 방향 칸을 다시 누르면 방향만 지워집니다. 'i'에 올리면 살펴보는 순서가 보입니다.\n"
          "우클릭하면 제외 칸(어두운 빨강)이 되어 그 위치의 좌석은 건너뜁니다. 다시 우클릭하면 해제됩니다.",
          "p", "note")
        E("div").style("height:22px")
        with E("div", "sec-h").style("cursor:default"):
            T("선호 구역 목록", "h2")
            self.zone_count = T("", "span", "peek").style("display:inline")
        self.zone_list = E("div", "grp zlist").props("data-k=zone-list")
        T("위에 있을수록 우선입니다. 아직 실행(감지·알림)에는 쓰이지 않으며, 저장하면 프로필에 함께 기록됩니다.", "p", "note")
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

    def add_zone(self) -> None:
        name = (self.zone_name.value or "").strip()
        if not name:
            ui.notify("구역명을 입력하세요", type="warning")
            return
        if any(z["name"] == name for z in self.zones):
            ui.notify(f"'{name}' 은(는) 이미 목록에 있습니다", type="warning")
            return
        self.zones.append({"name": name, "start": self._pick["start"], "toward": self._pick["toward"],
                           "exclude": list(self._pick["exclude"])})
        self.zone_name.value = ""
        self._pick = {"start": None, "toward": None, "exclude": []}
        self._paint_pick()
        self._render_zones()
        self._changed()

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
                    T(z["name"], "span", "name")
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
                        T("직접" if i >= 3 else "자동", "small", "me" if i >= 3 else "")
                    self.ps.append(p)
            self.cur = T("", "div", "cur")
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
            with E("span", "ic"):
                ui.icon("music_note")
            with E("div", "t"):
                T(name, "b")
                with E("div", "s") as s:
                    dot = T("", "i", "dot live")
                    txt = T(summary)
                    tm = T("", "span", "num")
            with Btn("", "more", icon="more_horiz"):
                self._menu(name, ui.menu())
            self._menu(name, ui.context_menu())
        item.on("click", lambda n=name: self.select(n))
        self._items[name] = {"el": item, "s": s, "dot": dot, "txt": txt, "tm": tm, "summary": summary}
        self._paint_item(name)

    def _menu(self, name: str, menu) -> None:
        with menu:
            ui.menu_item("이름 변경…", on_click=lambda: self.rename_profile(name))
            ui.menu_item("복제", on_click=lambda: self.duplicate_profile(name))
            ui.separator()
            ui.menu_item("삭제…", on_click=lambda: self.delete_profile(name)).classes("del")

    def _stage_info(self, name: str):
        """(종류, 짧은 글, 경과 초) — 종류: run/me/err/None"""
        run = self.runs.runs.get(name)
        if not run or run.state == IDLE:
            return None, None, None
        if run.state in (RUNNING, STOPPING) and run.alive:
            el = time.time() - (run.started_at or time.time())
            if run.state == STOPPING:
                return "run", "중지하는 중", el
            if run.stage:
                kind = "me" if run.stage >= 4 else "run"
                return kind, f"{run.stage}/5 {run.stage_text}" + (" · 직접" if run.stage >= 4 else ""), el
            return "run", "시작하는 중", el
        if run.state == ERROR:
            return "err", "오류로 종료", None
        return None, None, None

    def _paint_item(self, name: str) -> None:
        it = self._items.get(name)
        if not it:
            return
        kind, text, el = self._stage_info(name)
        setcls(it["s"], "s" + (f" {kind}" if kind else ""))
        it["dot"].set_visibility(kind in ("run", "me"))
        it["txt"].text = text or it["summary"]
        it["tm"].text = fmt_elapsed(el) if el is not None else ""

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
            F["open_check_interval"].value = p.open_check_interval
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
            self.zones = [{"name": z.name, "start": z.start, "toward": z.toward, "exclude": list(z.exclude)}
                          for z in p.zones]
            self._render_zones()
            self._peeks()
        finally:
            self._loading = False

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
        self.peek_show.text = f"{site} · {day_label(self._date_index())}"
        on = [n for k, n in (("tg_on", "텔레그램"), ("slack_on", "Slack"), ("discord_on", "Discord")) if F[k].value]
        self.peek_noti.text = (", ".join(on) + " 켬") if on else "꺼짐"
        self.peek_adv.text = (f"감지 {F['open_check_interval'].value}초 · 좌석 {F['seat_watch_interval'].value}초 · "
                              f"알림 간격 {F['seat_notify_cooldown'].value}초")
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
    def _changed(self, *_):
        if not self._loading and self.current:
            self._set_dirty(True)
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
        n_alive = sum(1 for r in self.runs.runs.values() if r.alive)
        for b in (self.seg_badge, self.tab_badge):
            b.text = str(n_alive)
            b.set_visibility(n_alive > 0)
        self._paint_run(run, alive)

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
                DONE: ("종료됨", "중지했습니다", "다시 시작하려면 [시작]을 누르세요. 크롬 창은 그대로 남아 있습니다.", "card idle"),
            }.get(st, ("대기", "시작 전", "시작하면 크롬이 열리고 로그인까지 자동으로 진행됩니다.", "card idle"))
            setcls(self.card, cls)
            setcls(self.st_dot, "dot")
            self.st_k.text, self.st_t.text, self.st_s.text = k, t, s
            self.clock.text = "--:--"
            self.clock_s.text = "아직 시작하지 않음" if st == IDLE else ""
            for p in self.ps:
                setcls(p, "ps")
            self.cur.text = ""
            return
        stage, stext = run.stage, run.stage_text
        me = stage >= 4
        setcls(self.card, "card me" if me else "card")
        setcls(self.st_dot, "dot live")
        if run.state == STOPPING:
            self.st_k.text, self.st_t.text, self.st_s.text = "중지 중", "중지하는 중", "정상 종료를 기다립니다 (3초 뒤 강제 종료)."
        else:
            self.st_k.text = "직접 할 차례" if me else "자동 진행 중"
            self.st_t.text = STAGE_TITLE.get(stext, "시작하는 중" if not stage else stext)
            self.st_s.text = {
                1: "공연 페이지를 열고 공지 팝업을 닫은 뒤 로그인합니다.",
                2: f"새로고침 없이 {p_interval}초마다 화면을 확인합니다.",
                3: "설정한 순서의 날짜를 누릅니다.",
                4: ("보안문자를 입력하면 좌석 배치도를 지켜봅니다." if stext == "보안문자"
                    else "날짜를 선택해 두었습니다. 보안문자 창과 좌석은 계속 지켜봅니다."),
                5: "지금 보이는 배치도에 선택 가능한 좌석이 생기면 알려 드립니다.",
            }.get(stage, "크롬을 여는 중입니다.")
        el = time.time() - (run.started_at or time.time())
        self.clock.text = fmt_elapsed(el)
        self.clock_s.text = f"경과 · {fmt_clock(run.started_at)} 시작" if run.started_at else ""
        for i, p in enumerate(self.ps, start=1):
            setcls(p, "ps" + (" done" if i < stage else " now" if i == stage else ""))
        self.cur.text = f"{stage}/5 · {STAGE_NAMES[stage - 1]}" + (" (직접)" if me else "") if stage else ""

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
            "open_check_interval": F["open_check_interval"], "seat_watch_interval": F["seat_watch_interval"],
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
               self.sec_adv if key in ("open_check_interval", "seat_watch_interval", "seat_notify_cooldown", "memo") else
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

                with E("div", "sec-h").style("cursor:default"):
                    T("환경 점검", "h2")
                    with E("span", "r"):
                        self.btn_check = T("다시 점검", "span", "link").on("click", lambda: self.run_checks(True))
                self.checks = E("div", "grp chk")
                self.summary = T("점검 중…", "p", "note")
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

    async def refresh_shortcut(self) -> None:
        found = await ng_run.io_bound(shortcuts.existing)
        if found:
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
