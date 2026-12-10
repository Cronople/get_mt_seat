"""클릭 기록 도구 — 사용자가 '직접' 누를 때 무슨 일이 언제 일어나는지 ms 단위로 남긴다 (2026-12-04 사용자 요청).

예: PC 시계를 일부러 몇 초 앞당긴 창과 정확히 맞춘 창에서 각각 [예매하기]를 한 번 눌러,
    오픈 전 요청이 어떤 안내창을 받고 실제 예매창·대기열까지 몇 초 늦어지는지 비교.

이 도구는 아무것도 누르지 않는다. 페이지에 기록기만 심는다:
  - 클릭(예매하기·날짜·회차 등 버튼/링크) 시각과 대상
  - 안내창(alert/confirm) 문구 — 원래 동작은 그대로 (창은 뜨고 사용자가 닫는다)
  - window.open 으로 여는 주소, 새 창(예매창·대기열) 등장 시각과 주소·제목
  - 대기열(NetFunnel) 화면 요소 등장
  - 오픈 시각(#tciketProcessBox_counterDt), PC-서버 시계 차이(시작·끝)

사용:
  uv run python tools/click_recorder.py "<공연 주소>" [--profile 프로필명] [--label 메모]
  → 크롬이 열리면 평소처럼 직접 진행. 크롬을 닫거나 Ctrl+C 하면 기록을 저장하고 요약을 출력한다.
  기록: <데이터 폴더>/logs/_recorder/<시각>-<label>.json
"""
from __future__ import annotations

import argparse
import email.utils
import json
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

RECORDER_BODY = r"""
if (!window.__gmsRec && window.top === window) {
  window.__gmsRec = [];
  window.__gmsRecId = Math.random().toString(36).slice(2);
  // 콘솔에도 남긴다: 클릭 직후 페이지가 넘어가도(로그인 페이지 등) 크롬드라이버 로그 버퍼에는 남는다
  const L = (k, v) => { const e = [Date.now(), k, v]; window.__gmsRec.push(e);
    if (k !== 'txt') { try { console.info('__gms' + JSON.stringify(e)); } catch (x) {} } };
  const desc = el => {
    if (!el) return null;
    const b = el.closest('button, a, li, [onclick]') || el;
    return (b.id ? '#' + b.id + ' ' : '') + (b.className ? '.' + String(b.className).split(' ').slice(0, 2).join('.') + ' ' : '')
           + (b.innerText || '').trim().slice(0, 40);
  };
  document.addEventListener('click', e => L('click', desc(e.target)), true);   // 캡처 단계: 페이지 처리보다 먼저 기록
  const wrap = name => { const orig = window[name]; window[name] = function (msg) { L(name, String(msg).slice(0, 300)); const r = orig.apply(this, arguments); L(name + '_closed', r === undefined ? null : r); return r; }; };
  wrap('alert'); wrap('confirm');
  const wo = window.open;
  window.open = function (url, name) { L('window.open', String(url || '').slice(0, 300) + ' | ' + (name || '')); return wo.apply(this, arguments); };
  const cd = document.getElementById('tciketProcessBox_counterDt');
  L('page', {url: location.href, counterDt: cd ? cd.value : null, visible: document.visibilityState,
             navStart: Math.round(performance.timeOrigin)});   // 이 페이지로 이동이 시작된 시각
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => {
    const c = document.getElementById('tciketProcessBox_counterDt'); L('page_ready', {counterDt: c ? c.value : null}); });
  // 페이지 안 레이어(예매 안내·로그인·대기열 등 모달): 보이게 되거나 사라질 때 기록
  const LAYER_SEL = '[role="dialog"], [class*="layer"], [class*="Layer"], [class*="popup"], [class*="modal"], [id*="layer"], [id*="Layer"], [id*="popup"], [id*="NetFunnel"]';
  const shown = new Map();
  const layerName = el => (el.id ? '#' + el.id : '') + (el.className ? '.' + String(el.className).split(' ').slice(0, 2).join('.') : '');
  const scanLayers = () => {
    const now = new Set();
    document.querySelectorAll(LAYER_SEL).forEach(el => {
      const r = el.getBoundingClientRect();
      const cs = getComputedStyle(el);
      if (r.width < 150 || r.height < 80 || cs.visibility === 'hidden' || cs.display === 'none') return;
      if (el.offsetParent === null && cs.position !== 'fixed') return;
      const outer = el.parentElement && el.parentElement.closest(LAYER_SEL);
      if (outer && shown.has(outer)) return;
      now.add(el);
      if (!shown.has(el)) {
        const h = el.querySelector('h1, h2, h3, h4, strong, .tit, [class*="title"]');
        shown.set(el, 1);
        L('layer', layerName(el) + ' :: ' + ((h && h.innerText) || el.innerText || '').trim().slice(0, 60));
      }
    });
    for (const el of [...shown.keys()]) if (!now.has(el)) { shown.delete(el); L('layer_closed', layerName(el)); }
  };
  let lt = 0;
  new MutationObserver(() => { const n = Date.now(); if (n - lt > 50) { lt = n; setTimeout(scanLayers, 0); } })
    .observe(document.documentElement || document, {subtree: true, childList: true, attributes: true, attributeFilter: ['class', 'style']});
  setTimeout(scanLayers, 0);
  // 오픈 측정용: 카운트다운 문구·날짜 수·[예매하기] 상태 변화 (tools/measure_open.py)
  const txt = () => { const t = document.getElementById('box_tkt_txt'); return t ? (t.className + '|' + (t.textContent || '').trim()) : null; };
  const ndates = () => document.querySelectorAll('#box_list_date .item_date').length;
  const bst = () => { const b = document.getElementById('ticketReservation_Btn'); return b ? (b.getAttribute('data-preopen') || '-') + '|' + (b.disabled ? 'dis' : 'en') : null; };
  let sTxt = txt(), sDates = ndates(), sBtn = bst();
  L('state', {txt: sTxt, dates: sDates, btn: sBtn});
  new MutationObserver(() => {
    const t = txt(), d = ndates(), b = bst();
    if (t !== sTxt) { L('txt', t); sTxt = t; }
    if (d !== sDates) { L('dates', d); sDates = d; }
    if (b !== sBtn) { L('btn', b); sBtn = b; }
  }).observe(document.documentElement || document, {subtree: true, childList: true, attributes: true, characterData: true});
  document.addEventListener('visibilitychange', () => L('visibility', document.visibilityState));
  // 대기열(NetFunnel): 멜론은 #NetFunnel_Skin_Top 레이어(standbyState)로 '내 대기순서'를 보여 주고, 차례가 되면 새 창(예매창)을 띄운다.
  //  템플릿(<script id="Ticket_netfunnel_Template">)은 처음부터 페이지에 있으므로 '보이는 레이어'로 판단한다.
  let qOn = false, qLast = null, qT = 0, qTitle = null;
  const qScan = () => {
    const sk = document.getElementById('NetFunnel_Skin_Top');
    const r = sk && sk.getBoundingClientRect(), cs = sk && getComputedStyle(sk);
    const on = !!sk && r.width > 0 && r.height > 0 && cs.display !== 'none' && cs.visibility !== 'hidden';
    const g = id => { const e = document.getElementById(id); return e ? (e.textContent || '').trim() : null; };
    if (on !== qOn) { qOn = on; L(on ? 'queue_start' : 'queue_end', on ? (g('NetFunnel_Title') || '') : null); }
    if (on) {
      const q = {count: g('NetFunnel_Loading_Popup_Count'), next: g('NetFunnel_Loading_Popup_NextCnt'), timeLeft: g('NetFunnel_Loading_Popup_TimeLeft')};
      const k = JSON.stringify(q), ti = g('NetFunnel_Title'), n = Date.now();
      // 30분 대기열에서도 기록이 쌓이지 않게 순번 변화는 1초에 1번까지 (안내 문구가 바뀌면 바로)
      if (ti !== qTitle) { qTitle = ti; L('queue_title', ti); }
      if (k !== qLast && n - qT >= 1000) { qLast = k; qT = n; L('queue', q); }
    }
  };
  setInterval(qScan, 200);
  // 대기열 시작·끝 시각을 정확히 (200ms 간격 확인만으로는 최대 200ms 늦게 잡힘): 페이지가 바뀌는 순간에도 확인
  new MutationObserver(qScan).observe(document.documentElement || document, {subtree: true, childList: true, attributes: true, attributeFilter: ['class', 'style']});
}
"""
# 이미 가져온 것은 빼고 새 기록만 돌려준다 (arguments: 지난번 기록기 id, 그때까지 가져온 수) — 장시간 기록에서 매번 전체를 옮기지 않게
RECORDER_JS = RECORDER_BODY + """
const __r = window.__gmsRec || [];
const __from = arguments[0] === window.__gmsRecId ? arguments[1] : 0;
return [window.__gmsRecId, __r.slice(__from), __r.length];"""
DRIVER_TIMEOUT = 30   # 웹드라이버 호출 하나가 이 시간(초) 넘게 돌아오지 않으면 오류로 (기본은 무한 대기 — 창 하나가 통째로 멈춤)


def server_offset(url: str, n: int = 8):
    """(PC - 서버) 밀리초 범위 — 제품(app.core.assist.server_offset) 그대로."""
    from app.core.assist import server_offset as _so
    lo, hi = _so(url, n)
    return round(lo * 1000), round(hi * 1000)


def build(profile: str | None, headless: bool = False, user_data_dir: str | None = None):
    from selenium import webdriver
    o = webdriver.ChromeOptions()
    o.add_argument("--log-level=3")
    for flag in ("--disable-background-timer-throttling", "--disable-backgrounding-occluded-windows",
                 "--disable-renderer-backgrounding"):
        o.add_argument(flag)
    if headless:
        o.add_argument("--headless=new")
    if user_data_dir:   # 프로필 복사본 (측정 도구: 한 계정으로 여러 창)
        o.add_argument(f"user-data-dir={user_data_dir}")
    elif profile:
        from app.paths import chrome_profile_dir
        o.add_argument(f"user-data-dir={chrome_profile_dir(profile)}")
    o.set_capability("unhandledPromptBehavior", "ignore")
    o.set_capability("goog:loggingPrefs", {"browser": "ALL"})  # 사이트 안내창을 자동으로 닫지 않는다 (사용자가 닫음)
    d = webdriver.Chrome(options=o)
    d.command_executor.client_config.timeout = DRIVER_TIMEOUT
    # 페이지가 열릴 때마다 기록기를 먼저 심는다 (새로고침·이동 직후 클릭도 놓치지 않게)
    d.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument",
                      {"source": "document.addEventListener('DOMContentLoaded', () => {" + RECORDER_BODY + "});"
                                 + RECORDER_BODY.replace("document.documentElement || document", "document")})
    return d


class Recorder:
    """주 창(공연 페이지)의 기록기를 읽고, 다른 창(예매창·대기열)은 탭 목록으로만 본다.
    창을 전환하지 않는다 — Selenium 창 전환은 그 창을 앞으로 가져와 사용자를 방해한다."""

    def __init__(self, driver, url: str, shots_dir: Path | None = None):
        self.d, self.url = driver, url
        self.shots_dir = shots_dir      # 주요 순간(클릭·레이어·주소 변화) 스크린샷 저장 위치
        self.shot_plan: list = []       # 찍을 예정 시각들 (클릭 뒤 0.5·1·2·5초)
        self.last_shot = 0.0
        self.seen_pages: set = set()
        self.keys: set = set()          # (시각, 종류, 값) — 콘솔 로그와 페이지 기록의 중복 제거
        self.events: list = []        # [ms, 창, 종류, 값]
        self.pulled: dict = {}        # 페이지(기록기 id)별로 이미 가져온 기록 수
        self.targets: dict = {}       # 탭 id → (주소, 제목)
        self.main = None
        self.last_rid = None
        self.alert_open = None        # 지금 떠 있는 안내창 문구 (같은 것은 한 번만 기록)
        self.beat = time.time()       # 마지막으로 poll 을 끝낸 시각 (측정 도구 감시용: 오래 멈추면 그 창이 응답 없음)

    def _ev(self, kind, value, win="-"):
        self.events.append([int(time.time() * 1000), win, kind, value])

    def _targets(self) -> None:
        try:
            infos = self.d.execute_cdp_cmd("Target.getTargets", {})["targetInfos"]
        except Exception:  # noqa: BLE001
            return
        now = {}
        for t in infos:
            if t.get("type") != "page":
                continue
            tid = t["targetId"][-6:]
            now[tid] = (t.get("url", ""), t.get("title", ""))
            if tid not in self.targets:
                self._ev("new_window", {"url": now[tid][0], "title": now[tid][1]}, tid)
            elif self.targets[tid] != now[tid]:
                self._ev("window_change", {"url": now[tid][0], "title": now[tid][1]}, tid)
        for tid, v in self.targets.items():
            if tid not in now:
                self._ev("window_closed", v[0], tid)
        self.targets = now

    def poll(self) -> bool:
        """새 기록을 모은다. 브라우저가 닫혔으면 False."""
        try:
            return self._poll()
        finally:
            self.beat = time.time()

    def _poll(self) -> bool:
        try:
            handles = self.d.window_handles
        except Exception:  # noqa: BLE001
            return False
        if not handles:
            return False
        if self.main is None:
            self.main = handles[0]
        self._targets()
        if self.main not in handles:
            return len(handles) > 0
        try:
            rid, rec, total = self.d.execute_script(RECORDER_JS, self.last_rid, self.pulled.get(self.last_rid, 0))
        except Exception as e:  # noqa: BLE001 — 안내창이 떠 있는 동안에는 읽을 수 없다 (닫히면 이어서 읽음)
            # 안내창은 이 오류에 실린 문구로 한 번만 기록한다. 안내창 여부를 따로 계속 묻지 않는다
            # (2026-12-07 장시간 리허설: 0.05초마다 '안내창 문구 읽기'를 20분 넘게 하면 크롬드라이버가 응답을 멈춤)
            txt = getattr(e, "alert_text", None)
            if txt is not None and txt != self.alert_open:
                self._ev("alert_open", txt)
                self._shot("alert")
            self.alert_open = txt
            return True
        self.alert_open = None
        self.last_rid = rid
        new = [e for e in rec + self._console() if self._fresh(e)]
        new.sort(key=lambda e: e[0])
        for t, k, v in new:
            self.events.append([t, "main", k, v])
        self.pulled[rid] = total
        if rid not in self.seen_pages:
            self.seen_pages.add(rid)
            self._shot("page")
        for t, k, v in new:
            if k == "click":
                now = time.time()
                self.shot_plan = sorted(self.shot_plan + [now + x for x in (0.5, 1.0, 2.0, 5.0)])
            if k in ("click", "layer", "alert", "queue_start", "queue_end"):
                self._shot(k)
        if self.shot_plan and time.time() >= self.shot_plan[0]:
            self.shot_plan.pop(0)
            self._shot("after")
        return True

    def _fresh(self, e) -> bool:
        key = (e[0], e[1], json.dumps(e[2], ensure_ascii=False, sort_keys=True))
        if key in self.keys:
            return False
        self.keys.add(key)
        return True

    def _console(self) -> list:
        """크롬드라이버 콘솔 로그에서 기록기 줄(__gms[...])을 꺼낸다 — 페이지가 넘어가기 직전 기록도 여기 남는다."""
        out = []
        try:
            logs = self.d.get_log("browser")
        except Exception:  # noqa: BLE001
            return out
        for entry in logs:
            msg = entry.get("message", "")
            i = msg.find('"__gms')
            if i < 0:
                continue
            try:
                inner = json.loads(msg[i:msg.rindex('"') + 1])   # 콘솔이 따옴표로 감싸 이스케이프한 문자열
                out.append(json.loads(inner[len("__gms"):]))
            except (ValueError, json.JSONDecodeError):
                continue
        return out

    def _shot(self, tag: str) -> None:
        """창을 전환하지 않고 주 창을 찍는다 (CDP)."""
        if not self.shots_dir or time.time() - self.last_shot < 0.2:
            return
        try:
            import base64
            data = self.d.execute_cdp_cmd("Page.captureScreenshot", {"format": "png"})["data"]
            name = f"{datetime.now():%H%M%S_%f}"[:-3] + f"_{tag}.png"
            (self.shots_dir / name).write_bytes(base64.b64decode(data))
            self._ev("screenshot", name)
            self.last_shot = time.time()
        except Exception:  # noqa: BLE001 — 안내창이 떠 있으면 찍을 수 없다
            pass


def summarize(events: list) -> list[str]:
    f = lambda ms: datetime.fromtimestamp(ms / 1000).strftime("%H:%M:%S.%f")[:-3]
    out = []
    first_click = next((e for e in events if e[2] == "click" and "ticketReservation" in str(e[3])), None)
    for t, win, kind, val in sorted(events, key=lambda e: e[0]):
        if kind in ("click", "alert", "confirm", "alert_closed", "confirm_closed", "window.open", "new_window",
                    "window_change", "window_closed", "queue_start", "queue", "queue_title", "queue_end", "alert_open", "page", "page_ready", "layer",
                    "layer_closed",
                    "screenshot"):
            rel = f" (+{(t - first_click[0]) / 1000:.3f}s)" if first_click and t >= first_click[0] else ""
            out.append(f"{f(t)}{rel} [{win}] {kind}: {str(val)[:120]}")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="사용자 클릭 기록 도구 (아무것도 누르지 않음)")
    ap.add_argument("url")
    ap.add_argument("--profile", help="런처 프로필명 (그 프로필의 크롬 로그인 상태 사용)")
    ap.add_argument("--label", default="", help="기록 파일 이름에 붙일 메모 (예: 시계+5초)")
    ap.add_argument("--no-offset", action="store_true", help="PC-서버 시계 차이 측정 생략")
    ap.add_argument("--headless", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--seconds", type=float, default=0, help=argparse.SUPPRESS)  # 시험용: 이 시간 뒤 자동 종료
    a = ap.parse_args(argv)

    from app.paths import LOGS_DIR
    out_dir = LOGS_DIR / "_recorder"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{datetime.now():%Y%m%d-%H%M%S}{('-' + a.label) if a.label else ''}.json"
    shots = out.with_suffix("")
    shots.mkdir(parents=True, exist_ok=True)
    meta = {"url": a.url, "label": a.label, "started": datetime.now().isoformat(timespec="milliseconds")}
    if not a.no_offset:
        meta["offset_ms_start"] = server_offset(a.url)
        print(f"PC-서버 시계 차이: {meta['offset_ms_start'][0]:+d} ~ {meta['offset_ms_start'][1]:+d} ms (+면 PC가 빠름)")
    d = build(a.profile, a.headless)
    rec = Recorder(d, a.url, shots)
    d.get(a.url)
    print("크롬에서 평소처럼 직접 진행하세요. 끝나면 크롬을 닫거나 Ctrl+C. (이 도구는 아무것도 누르지 않습니다)")
    end = time.time() + a.seconds if a.seconds else None
    try:
        while rec.poll() and (end is None or time.time() < end):
            time.sleep(0.05)
    except KeyboardInterrupt:
        pass
    finally:
        if not a.no_offset:
            try:
                meta["offset_ms_end"] = server_offset(a.url, 4)
            except Exception:  # noqa: BLE001
                pass
        out.write_text(json.dumps({"meta": meta, "events": rec.events}, ensure_ascii=False, indent=1), encoding="utf-8")
        try:
            d.quit()
        except Exception:  # noqa: BLE001
            pass
    print("\n".join(summarize(rec.events)))
    print(f"\n기록 저장: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
