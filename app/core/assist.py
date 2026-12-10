"""예매 보조 흐름 (2026-12-04 결정).

프로그램이 하는 일
  1. 공연 페이지 열기 → 공지 팝업 닫기 → 로그인 (기존 ticketPage.login)
  2. 열린 페이지에서 '예매하기' 버튼이 생기는지 확인 (새로고침 없음, 화면 읽기만) → 날짜 선택 → 알림
  3. 사용자가 예매창을 열면: 보안문자 표시 감지 → 알림 / 지금 보이는 좌석 배치도에 선택 가능 좌석이 생기면 → 알림

프로그램이 하지 않는 일 (사용자가 직접)
  예매하기 클릭, 보안문자 입력, 구역·좌석 클릭, 다음 단계·결제. 구역을 돌아가며 클릭해 배치도를 다시 불러오는 일도 하지 않는다.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from selenium.common.exceptions import (
    ElementClickInterceptedException, JavascriptException, NoAlertPresentException, NoSuchElementException, NoSuchFrameException, NoSuchWindowException, TimeoutException,
    UnexpectedAlertPresentException, WebDriverException,
)
from selenium.webdriver.common.by import By

from ..config.model import Profile
from ..diagnostics import save_screenshot
from ..notify import Notifier
from ..paths import captcha_answer_file, captcha_image_file, kakao_confirm_flag
from .. import zones as zones_mod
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
# 배치도 한 번 읽기 (2026-12-08 실측 214310): 선택 가능 좌석 수 + 지금 보이는 구역('현재 보고 계신 구역은 2 층 C 구역입니다.')
# + 사용자가 고른 좌석 수(#txtSelectSeatInfo '선택한 좌석 총 1석이 선택되었습니다.'). 읽기만 한다.
SEAT_INFO_JS = r"""
const c = document.getElementById('ez_canvas');
let n = -1;
if (c) { n = 0; c.querySelectorAll('rect').forEach(r => {
  const f = r.getAttribute('fill'); if (f && f !== '#DDDDDD' && f !== 'none') n++; }); }
let zone = null;
const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
while (w.nextNode()) {
  if (w.currentNode.nodeValue.indexOf('현재 보고 계신 구역') < 0) continue;
  let el = w.currentNode.parentElement;
  while (el && !/입니다/.test(el.textContent)) el = el.parentElement;
  const m = el && el.textContent.replace(/\s+/g, ' ').match(/구역은\s*(.+?)\s*입니다/);
  zone = (m && m[1].trim()) || null;   // 구역을 고르기 전에는 빈 이름
  break;
}
const s = document.getElementById('txtSelectSeatInfo');
const m2 = s && s.textContent.match(/총\s*(\d+)\s*석/);
return {n: n, zone: zone, picked: m2 ? parseInt(m2[1], 10) : 0};
"""
SEAT_FRAME_ID = "oneStopFrame"
# 결제·완료 단계 표시 (2026-12-08 사용자 요청 8단계). 프로그램은 누르지 않고 듣기만 한다:
# 사용자가 [좌석 선택 완료](#nextTicketSelection)를 누르고 배치도(#ez_canvas)가 사라지면 7(결제),
# 예매창 글자에 '예매가 완료되었습니다' 가 보이면 8(완료). 완료 문구는 실측 못 함(결제를 해 볼 수 없음) — 문구가 다르면 8은 안 켜진다.
# 화면을 넘기는 버튼은 setTimeout 으로 눌러 스크립트가 바로 돌아오게 한다 (2026-12-08 실측 214232: 그냥 누르면 크롬드라이버가
# 다음 화면이 다 받아질 때까지 98초 붙잡혀 그동안 아무것도 못 함)
NEXT_CLICK_JS = r"""
const b = document.getElementById('nextTicketSelection');
if (!b) return false;
setTimeout(() => b.click(), 0);
return true;
"""
PAGE_DUMP_JS = r"""
const fr = document.getElementById('oneStopFrame');
let f = null;
try { f = fr && fr.contentDocument; } catch (e) { f = null; }
return {url: location.href, top: document.documentElement.outerHTML,
        furl: f ? f.location.href : null, frame: f ? f.documentElement.outerHTML : null};
"""
# [테스트] 결제 단계 화면 기록 (pay_record): 사용자가 누른 것(예매창·배치도 iframe)을 모으고, 화면이 바뀌었는지 볼 표시(sig)를 돌려준다.
REC_JS = r"""
const W = window;
W.__gmsRec = W.__gmsRec || [];
const desc = el => {
  if (!el || !el.closest) return null;
  const b = el.closest('button, a, label, input, select, li, [onclick]') || el;
  const t = (b.innerText || b.value || '').replace(/\s+/g, ' ').trim().slice(0, 40);
  return b.tagName.toLowerCase() + (b.id ? '#' + b.id : '') + (b.name ? '[name=' + b.name + ']' : '')
    + (b.type ? '[type=' + b.type + ']' : '') + (b.className && typeof b.className === 'string' ? '.' + b.className.trim().split(/\s+/).slice(0, 3).join('.') : '')
    + (t ? ' "' + t + '"' : '');
};
const hook = d => {
  if (!d || d.__gmsRecOn) return;
  d.__gmsRecOn = 1;
  d.addEventListener('click', e => W.__gmsRec.push([Date.now(), 'click', desc(e.target)]), true);
  d.addEventListener('change', e => W.__gmsRec.push([Date.now(), 'change', desc(e.target) + ' = ' + (e.target.type === 'checkbox' || e.target.type === 'radio' ? e.target.checked : e.target.value)]), true);
};
hook(document);
const fr = document.getElementById('oneStopFrame');
let f = null;
try { f = fr && fr.contentDocument; } catch (e) { f = null; }
hook(f);
const vis = el => el && el.offsetParent !== null;
const heads = d => d ? [...d.querySelectorAll('h1, h2, h3, .tit, .title')].filter(vis).map(e => e.innerText.trim()).filter(t => t).slice(0, 6).join(' / ') : '';
const cert = document.getElementById('certification');
const out = W.__gmsRec.splice(0);
return {url: location.href, furl: f ? f.location.href : null, title: heads(f) || heads(document),
        sig: (f ? f.location.href : '') + '|' + heads(f) + '|' + heads(document) + '|' + (vis(cert) ? 'cert' : ''), clicks: out};
"""
# [테스트] 결제 단계 자동 진행 (auto_pay) — 2026-12-08 사용자 기록(214232)의 실제 구조:
#  stepTicket.htm: 등급마다 '기본가'(dt.base_pr) 줄의 매수 select (class selectSeatGrade_<등급>, onchange=sltTicket),
#                  #seatGrade<등급>_tot = 고른 좌석 수, #seatGrade<등급>_sel = 지금 선택 매수 → [다음] #nextPayment
#  stepDelvy.htm : 수령방법 radio delvyTypeCodeDV0003(배송)/DV0004(모바일티켓)/DV0002(현장수령) (비활성은 disabled),
#                  주문자 tel1~3·email, 배송지(#part_delivery_info) delvyName·delvyTel1~3·delvyZipno·delvyAddr,
#                  결제수단 무통장 #groupPayVbank(.on = 펼침) + select[name=bankCode](하나은행 81) + #cashReceiptIssueCode3(미발행),
#                  다른 결제 수단 #groupPayOther(.area_tit 로 펼침) + #rdPay_kakao_money / #rdPay_kakao_card,
#                  숨은 원래 라디오 payMethodCode003 / payMethodCode009_money / _card (disabled = 불가), 전체동의 #chkAgreeAll,
#                  결제하기 #btnFinalPayment
PAY_TICKET_JS = r"""
const out = {sets: []};
const dts = [...document.querySelectorAll('dt.base_pr')];
if (!dts.length) return {err: '기본가 줄을 찾지 못함'};
for (const dt of dts) {
  const dl = dt.closest('dl');
  const sel = dl && dl.querySelector('select');
  if (!sel) continue;
  const g = (sel.className.match(/selectSeatGrade_(\w+)/) || [])[1];
  const tot = g && document.getElementById('seatGrade' + g + '_tot');
  const want = tot ? parseInt(tot.textContent, 10) || 0 : 1;
  const opts = [...sel.options].map(o => parseInt(o.value, 10)).filter(n => !isNaN(n));
  const v = Math.min(want, Math.max(...opts));
  if (parseInt(sel.value, 10) !== v) {
    sel.value = String(v);
    sel.dispatchEvent(new Event('change', {bubbles: true}));
  }
  const now = g && document.getElementById('seatGrade' + g + '_sel');
  const h4 = tot && tot.closest('h4');
  const name = h4 && h4.querySelector('.tit_ticket') ? h4.querySelector('.tit_ticket').textContent.trim() : g;
  out.sets.push({grade: name, want: want, set: v, now: now ? parseInt(now.textContent, 10) : v});
}
return out;
"""
CLICK_ID_JS = r"""
const b = document.getElementById(arguments[0]);
if (!b) return false;
setTimeout(() => b.click(), 0);
return true;
"""
PAY_DELVY_JS = r"""
const $ = id => document.getElementById(id);
const shown = el => !!el && el.style.display !== 'none' && getComputedStyle(el).display !== 'none';
const val = id => (($(id) && $(id).value) || '').trim();
const R = {};
// 수령방법: 배송 > 모바일티켓 > 현장수령 (활성화된 것 중)
const order = ['DV0003', 'DV0004', 'DV0002'];
const can = order.map(c => $('delvyTypeCode' + c)).filter(r => r && !r.disabled);
R.delivery = can.length ? can[0].title : null;
if (can.length && !can[0].checked) can[0].click();
R.deliveryChecked = can.length ? can[0].checked : false;
// 주문자 · 배송지: 비어 있으면 알림만 (채우지 않음)
R.orderer = [];
if ($('tel1') && (!val('tel1') || !val('tel2') || !val('tel3'))) R.orderer.push('연락처');
if ($('email') && !val('email')) R.orderer.push('이메일');
R.address = [];
if (shown($('part_delivery_info'))) {
  if (!val('delvyName')) R.address.push('수령인');
  if ($('delvyTel1') && (!val('delvyTel1') || !val('delvyTel2') || !val('delvyTel3'))) R.address.push('연락처');
  if (!val('delvyZipno') || !val('delvyAddr')) R.address.push('주소');
}
// 결제 수단: 1순위 → 2순위
const open = g => { if (g && !g.classList.contains('on')) { const t = g.querySelector('.area_tit'); t && t.click(); } };
const pick = name => {
  if (name === '무통장 입금') {
    const g = $('groupPayVbank'), r = $('payMethodCode003');
    if (!g || !shown(g) || !r || r.disabled) return false;
    open(g);
    if (!r.checked) r.click();
    const bank = document.querySelector('select[name=bankCode]');
    if (bank) { bank.value = '81'; bank.dispatchEvent(new Event('change', {bubbles: true})); }
    const cash = $('cashReceiptIssueCode3');
    if (cash && !cash.checked) cash.click();
    R.bank = bank ? (bank.options[bank.selectedIndex] || {}).text : null;
    R.cash = cash ? cash.checked : null;
    return r.checked && !!bank && bank.value === '81';
  }
  const key = name === '카카오페이 머니' ? 'money' : 'card';
  const g = $('groupPayOther'), li = $('liPay_kakao_' + key), r = $('payMethodCode009_' + key), ui = $('rdPay_kakao_' + key);
  if (!g || !shown(g) || !li || !shown(li) || !ui || (r && r.disabled)) return false;
  open(g);
  if (!ui.checked) ui.click();
  return r ? r.checked : ui.checked;   // 숨은 원래 라디오가 눌려야 사이트가 그 수단으로 결제
};
R.method = null;
for (const m of arguments[0]) { if (m && m !== '없음' && pick(m)) { R.method = m; break; } }
// 예매자 동의: 전체 동의
const all = $('chkAgreeAll');
if (all && !all.checked) all.click();
R.agree = !!all && all.checked;
R.agreeLeft = [...document.querySelectorAll('input[name=chkAgree]')].filter(c => shown(c.closest('li') || c) && !c.checked).map(c => c.title);
R.final = !!$('btnFinalPayment');
return R;
"""
PAY_JS = r"""
const fr = document.getElementById('oneStopFrame');
let f = null;
try { f = fr && fr.contentDocument; } catch (e) { f = null; }
window.__gmsPay = window.__gmsPay || {next: 0};
if (f && !f.__gmsPay) {
  f.__gmsPay = 1;
  f.addEventListener('click', e => {
    if (e.target.closest && e.target.closest('#nextTicketSelection')) window.__gmsPay.next++; }, true);
}
const txt = (document.body ? document.body.innerText : '') + ' ' + ((f && f.body) ? f.body.innerText : '');
return {next: window.__gmsPay.next, seat: !!(f && f.getElementById('ez_canvas')), furl: f ? f.location.href : '',
        grade: !!(f && f.getElementById('divGradeSummary')), ready: !!(f && f.readyState === 'complete' && f.body),
        done: /예매가\s*(정상적으로\s*)?완료되었습니다/.test(txt)};
"""

# [테스트] 구역·좌석 자동 선택 (2026-12-08 사용자 결정 — [구역] 탭 적용). 실측 214310 구조: 등급 행 tr#gd…(누르면 td 에 .open,
# 다음 행에 구역 목록) → 구역 li(span.area_tit, 누르면 사이트 selectedBlock) → #ez_canvas 좌석 rect(보라 = 선택 가능).
# [좌석 선택 완료](#nextTicketSelection)는 어디에서도 누르지 않는다.
GRADE_EXPAND_JS = r"""
const rows = [...document.querySelectorAll('#divGradeSummary tr[id^="gd"]')];
const tr = rows[arguments[0]];
if (!tr) return {ok: false, grades: rows.map(r => (r.querySelector('.seat_name') || r).textContent.trim())};
const name = (tr.querySelector('.seat_name') || tr).textContent.trim();
if (!tr.querySelector('.open')) tr.click();
return {ok: true, grade: name};
"""
# 등급별 구역 목록 (펼쳐서 채워진 것만). 구역 이름은 li 안 span.area_tit (없으면 li 글자에서 끝의 'N석' 을 뗌 —
# 214232 처럼 남은 좌석 수를 붙여 보여 주는 공연이 있다: '2 구역 0석').
ZONE_LIST_JS = r"""
const tit = l => ((l.querySelector('.area_tit') || l).textContent || '').replace(/\s*\d+\s*석\s*$/, '').replace(/\s+/g, ' ').trim();
return [...document.querySelectorAll('#divGradeSummary tr[id^="gd"]')].map(tr => {
  const box = tr.nextElementSibling;
  const lis = box && !/^gd/.test(box.id || '') ? [...box.querySelectorAll('li')] : [];
  const em = tr.querySelector('em.seat_color') || tr.querySelector('.seat_color');   // 등급 색 (배치도 좌석 색과 거의 같음)
  return {name: (tr.querySelector('.seat_name') || tr).textContent.trim(), open: !!tr.querySelector('.open'),
          color: em ? getComputedStyle(em).backgroundColor : null, items: lis.map(tit).filter(t => t)};
});
"""
ZONE_CLICK_JS = r"""
const norm = s => (s || '').replace(/\s+/g, '').toLowerCase();
const tit = l => ((l.querySelector('.area_tit') || l).textContent || '').replace(/\s*\d+\s*석\s*$/, '');
const tr = [...document.querySelectorAll('#divGradeSummary tr[id^="gd"]')][arguments[0]];
const box = tr && tr.nextElementSibling;
const li = box ? [...box.querySelectorAll('li')].find(l => norm(tit(l)) === norm(arguments[1])) : null;
if (li) li.click();
return !!li;
"""
SEAT_LIST_JS = r"""
const c = document.getElementById('ez_canvas');
if (!c) return null;
let x0 = 1e18, y0 = 1e18, x1 = -1e18, y1 = -1e18;
const seats = [], all = [], rows = {};
c.querySelectorAll('rect').forEach((r, i) => {
  const f = r.getAttribute('fill');
  if (!f || f === 'none') return;
  const cx = +r.getAttribute('x') + (+r.getAttribute('width') || 0) / 2, cy = +r.getAttribute('y') + (+r.getAttribute('height') || 0) / 2;
  x0 = Math.min(x0, cx); y0 = Math.min(y0, cy); x1 = Math.max(x1, cx); y1 = Math.max(y1, cy);
  if (f !== '#DDDDDD') seats.push({i: i, cx: cx, cy: cy, fill: f});
  if (arguments[0]) all.push({i: i, cx: cx, cy: cy});
  (rows[cy.toFixed(1)] = rows[cy.toFixed(1)] || []).push(cx);
});
// 같은 줄 이웃 좌석 간격(가장 작은 가로 간격) — 연석 판단용 (회색 좌석 포함 전체로)
let pitch = 0;
Object.values(rows).forEach(xs => { xs.sort((a, b) => a - b);
  for (let k = 1; k < xs.length; k++) { const d = xs[k] - xs[k - 1]; if (d > 0.5 && (!pitch || d < pitch)) pitch = d; } });
return {seats: seats, box: [x0, y0, x1, y1], pitch: pitch, all: all};
"""
SEAT_PICK_JS = r"""
const r = document.getElementById('ez_canvas').querySelectorAll('rect')[arguments[0]];
if (!r) return false;
r.dispatchEvent(new MouseEvent('click', {bubbles: true}));
return true;
"""
AUTO_NEXT_MAX = 6       # [좌석 선택 완료] 자동 클릭 최대 횟수 (보안문자 재요구·좌석 다시 고르기 포함)
# 예매창 안내창 문구 처리 (2026-12-08 사용자 관측): 확인만 하면 되는 것 / 좌석을 다시 골라야 하는 것
ALERT_OK = ("좌석등급과 가격",)
ALERT_TAKEN = ("다른 고객님이 결제 중인 좌석", "이미 선택된 좌석", "이미 판매된 좌석", "선택할 수 없는 좌석")
AUTO_SEAT_TRIES = 3     # 한 구역에서 '이미 선택된 좌석' 등으로 실패하면 다음 좌석을 몇 번까지
CAPTCHA_LATER_ID = "btn_later"   # 보안문자 창의 '좌석 먼저 확인하고 나중에 입력하기' (멜론이 제공하는 링크)
CAPTCHA_ID = "certification"
CAPTCHA_IMG_ID = "captchaImg"
CAPTCHA_RELOAD_ID = "btnReload"
CAPTCHA_ERR_SETTLE_MS = 1000   # 사용자가 [입력완료]를 누른 뒤 이만큼 지나서도 오답 문구가 보이면 오답으로 본다
# [테스트] 보안문자 오답 감지 (2026-12-08 실측 214071): 오답이면 #errorMessage '문자를 정확히 입력해 주세요' 가 보이고
# 이미지는 그대로. [새로고침]을 눌러도 문구는 계속 보인다 → 문구만으로는 '새 오답'을 알 수 없어, 사용자의 제출
# ([입력완료] 클릭·입력칸 Enter)을 세어 '제출 뒤 문구가 보임' 일 때만 한 번 새로고침한다. 페이지를 읽고 듣기만 함.
CAPTCHA_SUBMIT_JS = """
if (!window.__gmsCap) {
  window.__gmsCap = {n: 0, at: 0};
  const mark = () => { window.__gmsCap.n++; window.__gmsCap.at = Date.now(); };
  document.addEventListener('click', e => { if (e.target.closest && e.target.closest('#btnComplete')) mark(); }, true);
  document.addEventListener('keydown', e => {
    if (e.key === 'Enter' && e.target && e.target.id === 'label-for-captcha') mark(); }, true);
}
const em = document.getElementById('errorMessage');
const shown = !!(em && em.offsetParent !== null && (em.textContent || '').trim());
return {n: window.__gmsCap.n, ago: window.__gmsCap.at ? Date.now() - window.__gmsCap.at : null,
        err: shown ? em.textContent.trim() : null};
"""
# [테스트] 보안문자 표시: 보이는 보안문자 이미지를 그대로(투명 배경 포함) data URL 로. 멜론은 data URL,
# 아니면 같은 출처 이미지를 canvas 로 옮김 (다시 받지 않음 — 받을 때마다 글자가 바뀔 수 있다). 안 되면 'shot'(요소 캡처).
CAPTCHA_IMG_JS = """
const im = document.getElementById('captchaImg');
if (!im || !im.complete || !im.naturalWidth) return null;
const s = im.currentSrc || im.src || '';
if (s.startsWith('data:')) return s;
try {
  const c = document.createElement('canvas'); c.width = im.naturalWidth; c.height = im.naturalHeight;
  c.getContext('2d').drawImage(im, 0, 0); return c.toDataURL('image/png');
} catch (e) { return 'shot'; }
"""
HEARTBEAT_SEC = 60
QUEUE_LOST_SEC = 5      # 대기열 레이어가 사라진 뒤 이 시간 안에 예매창이 안 열리면 알림 (그 뒤에도 계속 지켜봄)
QUEUE_STALL_SEC = 60    # 대기 순번이 이 시간 동안 그대로면 기록
CLOCK_WARN_SEC = 0.2    # PC-서버 시계 차이 알림 기준 (2026-12-07: 2초 → 0.5초, 12-08: 측정이 ±0.02초로 정밀해져 0.2초)
CLOCK_SAMPLES = 6       # 서버 Date 헤더를 받는 횟수 (약 1.1초 간격 → 범위가 0.2초 안팎으로 좁혀짐)
RESERVE_RETRY_MAX = 30   # [테스트] 예매하기 자동 클릭: 안내창 뒤 다시 누르는 최대 횟수
# 다시 눌러야 하는 안내창: 회차가 아직 안 골라져 예매 요청 자체가 안 나간 경우뿐 ("공연 날짜와 시간을 선택해주세요.").
# 그 밖의 안내·확인창(예: 2026-12-07 18시 실측 — 예매하기를 누르면 공연 소개 확인창 → 확인하면 바로 예매창)은
# 확인만 누르고 예매창을 기다린다. 다시 누르면 예매창이 한 번 더 열려 처음부터 시작될 수 있다.
RETRY_ALERT_RE = re.compile(r"날짜|시간|회차|선택해")
SESSION_CHECK_SEC = 10   # D: 페이지 이탈·로그인 풀림 확인 간격 (화면 읽기만, 서버 요청 없음)

# 공연 페이지 상태 (2026-12-04 실제 페이지 확인):
# - 오픈 1시간 전부터 '사전 노출': 날짜 목록과 [예매하기](data-preopen="Y")가 미리 그려지지만, 오픈 시각 전에는 눌러도 안내 팝업만 뜬다.
#   이 버튼은 PC 시계가 오픈 시각(#tciketProcessBox_counterDt, KST yyyyMMddHHmmss)을 지나면 동작한다.
# - 사전 노출이 없는 상품은 오픈 시각에 예매 영역을 다시 불러와 버튼이 새로 생긴다.
# → '오픈' = 버튼이 보이고 비활성이 아니며, 사전 노출 버튼이면 오픈 시각이 지났을 때 (C)
STATE_FN = r"""
function __gmsState() {
  const btn = document.getElementById('ticketReservation_Btn');
  const cd = document.getElementById('tciketProcessBox_counterDt');
  let openAt = null;
  if (cd && /^\d{14}$/.test(cd.value || '')) {
    const v = cd.value;
    openAt = Date.UTC(+v.slice(0, 4), +v.slice(4, 6) - 1, +v.slice(6, 8), +v.slice(8, 10) - 9, +v.slice(10, 12), +v.slice(12, 14));
  }
  const vis = el => {   // 고정 위치 레이어는 offsetParent 가 없으므로 크기·스타일로 판단
    if (!el) return false;
    const r = el.getBoundingClientRect(), cs = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && cs.display !== 'none' && cs.visibility !== 'hidden';
  };
  const enabled = vis(btn) && !btn.disabled && !btn.classList.contains('disabled') && btn.getAttribute('aria-disabled') !== 'true';
  const preopen = !!btn && btn.getAttribute('data-preopen') === 'Y';
  const txt = document.getElementById('box_tkt_txt');
  const cleared = !txt || (!txt.classList.contains('txt_left') && !(txt.textContent || '').trim());
  const now = Date.now();
  const open = enabled && (!preopen || (openAt !== null ? now >= openAt : cleared));
  const dates = document.querySelectorAll('#box_list_date .item_date').length;
  const login = document.getElementById('global_top_ticketLogin_Button') || document.querySelector('a.btn_g_login');
  // '예매 안내' 레이어(#noticeAlert): 페이지를 열 때 뜨며, 열려 있으면 어두운 배경이 [예매하기]를 가린다 (2026-12-04 실측)
  const notice = vis(document.getElementById('noticeAlert'));
  return {open: open, btn: !!btn, enabled: enabled, preopen: preopen, dates: dates, openAt: openAt, now: now,
          loggedOut: vis(login), notice: notice, url: location.href};
}
"""
STATE_JS = STATE_FN + "\nreturn __gmsState();"
# 대기열(NetFunnel): 인기 공연은 [예매하기] 뒤 공연 페이지 위에 '내 대기순서' 레이어가 뜨고, 차례가 되면 예매창(새 창)이 열린다.
# v1(main.py 120~128)은 새 창이 생길 때까지 단순 대기만 했다. 여기서는 대기 중임을 알고 순번을 기록한다 (읽기만).
QUEUE_JS = r"""
const sk = document.getElementById('NetFunnel_Skin_Top');
if (!sk) return {on: false, __gmsQueue: 1};
const r = sk.getBoundingClientRect(), cs = getComputedStyle(sk);
const g = id => { const e = document.getElementById(id); return e ? (e.textContent || '').trim() : null; };
return {on: r.width > 0 && r.height > 0 && cs.display !== 'none' && cs.visibility !== 'hidden',
        count: g('NetFunnel_Loading_Popup_Count'), timeLeft: g('NetFunnel_Loading_Popup_TimeLeft'),
        title: g('NetFunnel_Title'), __gmsQueue: 1};
"""
# B: 페이지 안에서 DOM 변화(MutationObserver)와 오픈 시각 타이머로 기다렸다가 바로 돌려준다 (최대 1초씩 끊어서 중지 요청 확인)
WAIT_STATE_JS = STATE_FN + r"""
const cb = arguments[arguments.length - 1];
const needDates = arguments[0];
const wantNotice = arguments[1];
const hit = x => x.open || (wantNotice && x.notice) || (needDates && x.dates > 0);
let s0 = __gmsState();
if (hit(s0)) { cb(s0); return; }
var obs = null, t = null, fin = false;
const done = x => { if (fin) return; fin = true; if (obs) obs.disconnect(); clearTimeout(t); cb(x); };
obs = new MutationObserver(() => { const x = __gmsState(); if (hit(x)) done(x); });
obs.observe(document.documentElement, {subtree: true, childList: true, attributes: true, characterData: true});
let wait = 1000;
if (s0.openAt !== null && s0.openAt > s0.now) wait = Math.min(1000, s0.openAt - s0.now);
t = setTimeout(() => done(__gmsState()), Math.max(0, wait));
"""

# 회차 선택 확인 (2026-12-07 실제 페이지 코드 performanceController.js 확인):
#  [예매하기]는 '.item_time.on'(고른 회차)이 없으면 "공연 날짜와 시간을 선택해주세요." 안내창만 띄운다. 날짜를 누르면 회차 목록을 서버에서
#  받아 그리고, 회차가 1개면 자동으로 고른다(평소 30~170ms 실측, 오픈 순간엔 더 걸릴 수 있음). 날짜를 바꾼 직후엔 이전 날짜의 회차가
#  잠깐 남아 있을 수 있으므로 '방금 누른 날짜(data-perfday)의 회차'가 골라졌는지 본다 — 다른 날짜로 예매되지 않게.
#  회차가 여러 개면 사이트가 고르지 않는다 → 프로필 time_index(0 = 첫째 회차)가 있으면 그 회차 버튼(li.item_time > button, v1과 같은 구조)을
#  누르고 '.on'이 붙을 때까지 본다. time_index 가 없고 회차가 여러 개면 기다리지 않고 바로 돌려준다(multi) — 2026-12-07 사용자 요청.
TIME_READY_JS = r"""
const cb = arguments[arguments.length - 1];
const perfDay = arguments[0], waitMs = arguments[1], timeIdx = arguments[2];
const t0 = performance.now();
let clicked = null;
const state = () => {
  const items = [...document.querySelectorAll('#list_time .item_time')].filter(t => !perfDay || t.getAttribute('data-perfday') === perfDay);
  const x = {times: items.length, __gmsTime: 1};
  if (timeIdx >= 0) {
    const el = items[timeIdx];
    if (!el) { x.ok = false; x.missing = items.length > 0; return x; }
    x.label = (el.innerText || '').trim().slice(0, 30);
    x.ok = el.classList.contains('on');
    if (!x.ok && clicked !== el) { clicked = el; x.clicked = true; (el.querySelector('button') || el).click(); }
    return x;
  }
  const on = document.querySelector('.item_time.on');
  x.ok = !!on && (!perfDay || on.getAttribute('data-perfday') === perfDay);
  x.multi = !x.ok && items.length > 1;   // 여러 개인데 아무것도 안 골라짐 — 사이트가 고르지 않는다
  if (x.ok) x.label = (on.innerText || '').trim().slice(0, 30);
  return x;
};
const fin = x => x.ok || x.multi || x.missing;
const s0 = state();
if (fin(s0)) { s0.ms = 0; cb(s0); return; }
var obs = null, h = null, did = !!s0.clicked;
obs = new MutationObserver(() => { const x = state(); did = did || !!x.clicked; if (fin(x)) { obs.disconnect(); clearTimeout(h); x.ms = performance.now() - t0; x.clicked = did; cb(x); } });
obs.observe(document.documentElement, {subtree: true, childList: true, attributes: true, attributeFilter: ['class']});
h = setTimeout(() => { obs.disconnect(); const x = state(); x.ms = performance.now() - t0; x.clicked = did || !!x.clicked; cb(x); }, waitMs);
"""
PERFDAY_JS = "const d = document.querySelectorAll('#box_list_date .item_date')[arguments[0]]; return d ? d.getAttribute('data-perfday') : null; /*__gmsPerfDay*/"
TIME_READY_SEC = 5   # 회차 선택을 기다리는 최대 시간 (그 뒤엔 확인 못 한 채 알림)

# 진행 단계 (런처가 로그의 "[단계 n/8] 이름" 줄을 읽어 화면에 표시한다 — app/procs.py STAGE_RE).
# 2026-12-08 사용자 결정 8단계: 접속·로그인 - 오픈 대기 - 입장 대기열 - 날짜 선택·예매진입 - 보안문자 - 좌석 탐색 - 결제 - 완료.
# 실제 멜론 흐름에서 대기열은 예매하기를 누른 뒤에 나온다 → 4(예매진입) 다음에 3(입장 대기열)이 켜질 수 있다.
STAGES = {1: "접속·로그인", 2: "오픈 대기", 3: "입장 대기열", 4: "날짜 선택·예매진입", 5: "보안문자", 6: "좌석 탐색",
          7: "결제", 8: "완료"}
STAGE_N = len(STAGES)


def server_offset(url: str, n: int = CLOCK_SAMPLES) -> tuple:
    """(PC - 서버) 초의 범위 (lo, hi). 서버 Date 헤더는 1초 단위라 여러 번 받아 좁힌다 (측정 도구도 이것을 쓴다)."""
    # 2026-12-08: 둘째 요청부터는 '서버 초가 바뀌는 순간'(지금 추정의 가운데)에 도착하도록 보내 범위를 매번 반으로 줄인다
    # (예전: 1.13초 간격 → 8번에 약 0.4초 폭. 지금: 왕복 시간 수준까지). 범위 계산 자체는 그대로라 어떤 순서로 보내도 맞다.
    import email.utils
    import math
    import requests
    lo, hi = -1e9, 1e9
    rtt = None
    with requests.Session() as s:   # 연결을 다시 써서 왕복 시간을 짧고 고르게
        for k in range(n):
            if k:
                mid = (lo + hi) / 2
                now = time.time()
                boundary = math.ceil(now - mid + 0.25)          # 다음 서버 초 경계 (서버 시각)
                time.sleep(max(0.0, boundary + mid - (rtt or 0.05) / 2 - time.time()))
            t0 = time.time()
            r = s.head(url, timeout=5, headers={"User-Agent": "Mozilla/5.0"}, allow_redirects=True)
            t1 = time.time()
            rtt = (t1 - t0) if rtt is None else min(rtt, t1 - t0)
            srv = email.utils.parsedate_to_datetime(r.headers["Date"]).timestamp()
            lo, hi = max(lo, t0 - (srv + 1)), min(hi, t1 - srv)
    return lo, hi


class Stopped(Exception):
    """사용자가 중지했거나 브라우저가 닫혔을 때."""


@dataclass
class WatchState:
    captcha_visible: bool = False
    seats: int = -1          # -1: 배치도 없음
    last_seat_notice: float = -1e9
    seat_stage: bool = False  # 6단계(좌석 탐색) 표시를 이미 했는지
    pay: int = 0              # 7: 사용자가 [좌석 선택 완료]를 눌러 결제로 넘어감, 8: 완료 문구가 보임
    next_done: bool = False   # [테스트] 좌석 선택 완료 자동 클릭: 이 예매창에서 이미 눌렀는지
    my_seats: Optional[list] = None     # [테스트] 자동으로 고른 좌석 (중심 좌표)
    alert_told: Optional[str] = None    # 모르는 안내창을 이미 알렸는지
    relay_key: Optional[str] = None     # 런처로 내보낸 보안문자 그림(+오답 문구)
    avoid: Optional[set] = None         # '다른 고객님이 결제 중인 좌석' 이라 다시 고를 때 뺄 좌석 (중심 좌표)
    next_tries: int = 0       # 누른 횟수 ('나중에 입력' 이면 결제 전 보안문자를 지난 뒤 한 번 더 눌러야 함 — 2026-12-08 사용자)
    ticket_tries: int = 0     # [테스트] 결제 자동: 가격 화면 처리 횟수
    delvy_done: bool = False  # [테스트] 결제 자동: 배송/결제 화면 처리했는지
    final_done: bool = False  # [테스트] 결제하기를 눌렀는지
    rec_sig: Optional[str] = None       # [테스트] 결제 화면 기록: 마지막으로 저장한 화면 표시
    rec_n: int = 0
    rec_clicks: Optional[list] = None
    rec_alert: Optional[str] = None
    pay_shown: bool = False   # 지금 단계 표시가 pay 단계인지 (결제 전 보안문자가 끼면 다시 표시)
    resumed: bool = False     # 이어서 시작: 이미 결제 화면이면 ([좌석 선택 완료] 클릭을 못 들었으니) 화면으로 판단
    captcha_key: Optional[str] = None   # [테스트] 보안문자 표시: 마지막으로 읽은 이미지 (새로고침되면 다시 읽음)
    captcha_submits: int = 0            # [테스트] 보안문자 표시: 처리한 사용자 제출 수 (오답 → 새로고침 1번씩)
    later_done: bool = False            # [테스트] 보안문자 나중에 입력: 이 예매창에서 이미 눌렀는지 (1번만 — 결제 전엔 직접 입력)
    later_pending: bool = False         # 눌러서 보안문자 창이 닫히는 중 (닫혀도 '통과'가 아님)
    zone: Optional[str] = None          # 지금 보이는 구역
    picked: int = 0                     # 사용자가 고른 좌석 수
    auto_idx: int = 0                   # [테스트] 구역 자동: 다음에 볼 구역 (목록 순서대로 돎)
    auto_done: bool = False             # [테스트] 구역 자동: 이미 1석 골랐음 (다시 고르지 않음)
    auto_told: Optional[set] = None     # 같은 안내(구역 없음 등)를 한 번만
    auto_where: Optional[dict] = None   # [구역] 탭 항목 번호 → (등급 번호, 사이트 구역 이름, 등급 이름) 한 번 찾으면 그대로


@dataclass
class SessionState:
    """D: 대기 중 페이지 이탈·로그인 풀림 알림을 한 번씩만 보내기 위한 상태."""
    left_page: bool = False
    logged_out: bool = False


class AssistFlow:
    def __init__(self, driver, profile: Profile, notifier: Notifier, shots_dir: Optional[Path] = None,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
                 stop: Optional[threading.Event] = None, clock_check: bool = True, preselect: bool = True,
                 resumed: bool = False):
        self.d = driver
        self.p = profile
        self.n = notifier
        self.shots_dir = shots_dir
        self.sleep = sleep
        self.clock = clock
        self.stop = stop or threading.Event()
        self.preset = profile.to_preset_dict()
        self.main_handle: Optional[str] = None
        self.date_msg: Optional[str] = None    # 날짜 선택 결과 (사전 노출 때 미리 고르면 여기에 남음)
        self.session = SessionState()
        self.open_state: Optional[dict] = None
        self.clock_check = clock_check
        self.pre_time: Optional[dict] = None   # 사전 노출 때 회차 확인 결과
        self.preselect = preselect   # 사전 노출 때 날짜를 미리 고른다 (측정 도구가 '미리 안 고름' 조건을 만들 때만 False)
        self.notice_fails = 0   # 예매 안내 레이어 닫기 실패 횟수 (3번 넘으면 더 시도하지 않음)
        self.perf_day: Optional[str] = None   # 고른 날짜의 data-perfday (회차 선택 확인용)
        self._ocr = None   # [테스트] 보안문자 표시용 모델 (captcha_display 일 때만 불러옴)
        self.resumed = resumed   # 중지 뒤 남은 크롬에 다시 붙어 이어서 시작 (2026-12-08, app/runner.attach_existing)
        self._ocr_lock = threading.Lock()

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

    def _on_alert(self, notify: bool, err: Optional[Exception] = None) -> Optional[str]:
        """사이트 안내창(alert)을 기록하고 확인을 눌러 닫은 뒤 하던 일을 이어 간다.
        안내창은 예매 전 단계(오픈 전 클릭, 대기열 안내 등)에서 뜨므로 자동으로 닫는다 (2026-12-07 사용자: "안내 창 발생 시
        누르고 다시 필요 시퀀스로 진행 — 예매 진행이 아닌 예매 전 행동이기에 자동화 필요"). 예매창(좌석·결제) 안에서는 쓰지 않는다.
        크롬은 unhandledPromptBehavior=ignore: 기본값이면 화면을 읽는 순간 안내창이 저절로 닫히며 문구도 못 남기고 흐름이 멈췄다."""
        txt = getattr(err, "alert_text", None)   # 오류에 실린 문구를 먼저 쓴다 (안내창 문구를 따로 묻는 호출을 줄임)
        if txt is None:
            try:
                txt = self.d.switch_to.alert.text
            except (NoAlertPresentException, WebDriverException):
                txt = None
        if txt is not None:
            log.info("사이트 안내창 표시: %s - 확인을 눌러 닫음", txt)
            if notify:
                self.n.send(f"[{self.p.name}] 사이트 안내창 '{txt}' - 확인을 눌러 닫았습니다")
        try:
            self.d.switch_to.alert.accept()
        except (NoAlertPresentException, WebDriverException) as e:
            log.debug("안내창 닫기 실패/없음: %s", e.__class__.__name__)
        return txt

    @staticmethod
    def stage(n: int, text: Optional[str] = None) -> None:
        log.info("[단계 %d/%d] %s", n, STAGE_N, text or STAGES[n])

    def _wait(self, sec: float) -> None:
        self._check_stop()
        self.sleep(sec)

    # ---------- 1. 준비 ----------
    def open_site(self) -> None:
        if not self.p.site:
            raise ValueError("공연 페이지 주소(site)가 비어 있습니다. 런처에서 입력하세요.")
        prod = re.search(r"prodId=(\d+)", self.p.site)
        if self.resumed and prod and f"prodId={prod.group(1)}" in (self.d.current_url or ""):
            log.info("이어서 시작: 공연 페이지가 열려 있어 다시 열지 않음")
        else:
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
            flag = kakao_confirm_flag(self.p.name)
            flag.unlink(missing_ok=True)   # 지난 실행에서 남은 신호는 버린다
            login(self.d, self.preset, confirm=self._kakao_confirmed)
            self.d.switch_to.window(self.main_handle)
            if self.p.site.split("#")[0] not in self.d.current_url:  # 로그인 뒤 다른 곳에 머물면 공연 페이지로
                self.d.get(self.p.site)
        else:
            log.info("로그인 정보가 없어 자동 로그인을 건너뜀 (브라우저에서 직접 로그인)")
        if self.clock_check:   # 몇 초 걸리므로 흐름을 막지 않게 따로 (알림만)
            threading.Thread(target=self.check_clock, name="clock-check", daemon=True).start()
        if self.p.captcha_display:   # 보안문자가 뜨기 전에 모델을 미리 불러 둔다
            threading.Thread(target=self._ocr_model, name="ocr-load", daemon=True).start()
        self.n.send(f"[{self.p.name}] 준비 완료 - 예매 오픈을 기다립니다")
        log.info("준비 완료, 예매 오픈 대기")

    def _kakao_confirmed(self) -> bool:
        """런처 실행 화면의 [카카오 인증 완료]가 눌렸는지 (신호 파일이 있으면 지우고 True)."""
        flag = kakao_confirm_flag(self.p.name)
        if not flag.exists():
            return False
        try:
            flag.unlink()
        except OSError:
            pass
        log.info("런처에서 '카카오 인증 완료' 받음")
        return True

    # ---------- 2. 오픈 감지 ----------
    def check_clock(self) -> Optional[float]:
        """PC 시계와 멜론 서버 시계 차이(초, +면 PC가 빠름). 사전 노출 버튼은 PC 시계로 열리므로 어긋나면 알린다.
        2026-12-07: PC를 앞당겨 오픈 전에 누르면 '올바른 접근이 아닙니다'(사용자 실험), 늦으면 그만큼 늦게 열림(실측 1.6초)
        → 서버에 최대한 맞추도록 CLOCK_WARN_SEC(0.5초) 이상이면 알린다. Date 헤더(1초 단위)를 여러 번 받아 범위를 좁힌다."""
        try:
            lo, hi = server_offset(self.p.site, CLOCK_SAMPLES)
        except Exception as e:  # noqa: BLE001 — 확인 실패해도 흐름은 계속
            log.debug("서버 시각 확인 실패: %s", e.__class__.__name__)
            return None
        diff = (lo + hi) / 2
        log.info("PC 시계와 서버 시계 차이: %+.2f초 (범위 %+.2f~%+.2f)", diff, lo, hi)
        if lo >= CLOCK_WARN_SEC or hi <= -CLOCK_WARN_SEC:   # 범위 전체가 0.5초 밖일 때만 (측정 오차로 잘못 알리지 않게)
            self.n.send(f"[{self.p.name}] PC 시계가 서버보다 약 {abs(diff):.1f}초 {'빠릅니다' if diff > 0 else '느립니다'} - "
                        "런처 [설치·환경] > PC 시계 > [서버 시간에 맞추기]를 눌러 주세요"
                        + (" (빠르면 오픈 전에 눌려 '올바른 접근이 아닙니다'가 뜰 수 있음)" if diff > 0
                           else " (늦으면 예매하기가 그만큼 늦게 열림)"))
        return diff

    def _read_state(self, observe: bool) -> Optional[dict]:
        try:
            if observe:
                return self.d.execute_async_script(WAIT_STATE_JS, self.date_msg is None, self.notice_fails < 3)
            return self.d.execute_script(STATE_JS)
        except UnexpectedAlertPresentException as e:   # 예: 오픈 전에 예매하기를 눌러 '오픈 전입니다' 안내창 (PC 시계가 빠를 때)
            self._on_alert(notify=False, err=e)
            return None
        except (TimeoutException, JavascriptException) as e:
            log.debug("페이지 상태 읽기 실패(일시): %s", e.__class__.__name__)
            return None
        except NoSuchWindowException as e:
            raise Stopped("브라우저 창이 닫힘") from e

    def close_notice(self) -> bool:
        """'예매 안내' 레이어를 닫는다 (v1부터 하던 공지 팝업 닫기와 같은 동작). 닫았으면 True."""
        for by, value in ((By.ID, "noticeAlert_layerpopup_close"), (By.ID, "noticeAlert_layerpopup_cookie")):
            try:
                for el in self.d.find_elements(by, value):
                    if el.is_displayed():
                        el.click()
                        log.info("예매 안내 레이어 닫음 (예매하기 버튼을 가리고 있었음)")
                        return True
            except WebDriverException as e:
                log.debug("예매 안내 레이어 닫기 실패: %s", e.__class__.__name__)
        return False

    def _session_check(self, st: dict) -> None:
        """D: 공연 페이지를 벗어났거나 로그인이 풀렸으면 한 번 알리고, 돌아오면 다시 알릴 수 있게 한다."""
        prod = re.search(r"prodId=(\d+)", self.p.site or "")
        off = bool(prod) and f"prodId={prod.group(1)}" not in (st.get("url") or "")
        if off and not self.session.left_page:
            self.n.send(f"[{self.p.name}] 공연 페이지를 벗어났습니다 - 오픈 감지를 하려면 공연 페이지로 돌아가세요")
            log.warning("공연 페이지를 벗어남: %s", st.get("url"))
        elif not off and self.session.left_page:
            log.info("공연 페이지로 돌아옴")
        self.session.left_page = off
        out = bool(self.p.login_id) and bool(st.get("loggedOut")) and not off
        if out and not self.session.logged_out:
            self.n.send(f"[{self.p.name}] 로그인이 풀린 것 같습니다 - 브라우저에서 다시 로그인하세요")
            log.warning("로그인 풀림 감지 (상단에 로그인 버튼이 보임)")
        elif not out and self.session.logged_out:
            log.info("로그인 상태로 돌아옴")
        self.session.logged_out = out

    def wait_open(self) -> dict:
        """예매하기를 실제로 누를 수 있게 될 때까지 기다린다 (C). 날짜가 먼저 보이면(사전 노출) 미리 골라 둔다 (A)."""
        self.stage(2)
        observe = self.p.open_watch == "즉시"
        try:
            self.d.set_script_timeout(5)
        except (AttributeError, WebDriverException):
            pass
        last_beat = last_check = self.clock()
        log.info("오픈 감지 방식: %s", "즉시(페이지 변화·오픈 시각 타이머)" if observe else f"{self.p.open_check_interval}초 간격")
        while True:
            self._check_stop()
            st = self._read_state(observe)
            if st:
                try:
                    if st.get("notice") and self.notice_fails < 3:  # 예매하기를 가리는 안내 레이어는 알림 전에 닫아 둔다 (A)
                        if self.close_notice():
                            self._wait(0.2)
                            continue
                        self.notice_fails += 1
                    if st.get("open"):
                        self.open_state = st
                        lag = (st["now"] - st["openAt"]) if st.get("openAt") else None
                        log.info("예매하기 누를 수 있음 (오픈)" + (f" - 오픈 시각 대비 {lag:+.0f}ms (PC 시계)" if lag is not None else ""))
                        return st
                    if st.get("dates") and self.date_msg is None and self.preselect:
                        log.info("날짜 목록이 오픈 전에 보임 (사전 노출) - 미리 선택")
                        self.date_msg = self.select_date()
                        if self.p.date_index is not None and "실패" not in self.date_msg:
                            self.pre_time = self.wait_time_ready()   # 회차도 미리 (지정 회차를 누르거나, 여러 개인지 미리 안다)
                            self.date_msg += self._time_text(self.pre_time)
                            if self.pre_time.get("multi") or self.pre_time.get("missing"):
                                self.n.send(f"[{self.p.name}] 사전 노출 확인: {self._time_warn(self.pre_time)} 예매하기를 누르세요")
                        log.info("%s - 오픈되면 바로 알립니다", self.date_msg)
                except UnexpectedAlertPresentException:
                    # 사용자가 오픈 전에 예매하기를 눌러 '오픈 전' 안내창이 뜬 경우 등: 날짜 선택·레이어 닫기가 막힌다.
                    # 안내창은 사용자가 닫고, 닫히면 다음 반복에서 이어서 한다 (2026-12-07 가상 케이스 '오픈 전 클릭')
                    self._on_alert(notify=False)
                    self._wait(self.p.open_check_interval)
                    continue
                if self.clock() - last_check >= SESSION_CHECK_SEC:
                    self._session_check(st)
                    last_check = self.clock()
            if self.clock() - last_beat >= HEARTBEAT_SEC:
                log.info("[대기] 예매 오픈 대기 중...")
                last_beat = self.clock()
            # 즉시 방식은 브라우저 안에서 최대 1초씩 기다렸다 돌아오므로 따로 쉬지 않는다
            self._wait(0 if observe and st is not None else self.p.open_check_interval)

    def select_date(self) -> str:
        if self.p.date_index is None:
            return "날짜는 직접 선택하세요"
        try:
            try:
                selectDate(self.d, str(self.p.date_index))
            except ElementClickInterceptedException:
                if not self.close_notice():   # 안내 레이어가 가리고 있었으면 닫고 한 번 더
                    raise
                selectDate(self.d, str(self.p.date_index))
        except (TimeoutException, NoSuchElementException, IndexError, ValueError, ElementClickInterceptedException) as e:
            log.warning("날짜 자동 선택 실패: %s", e, exc_info=True)
            return "날짜 자동 선택 실패 - 직접 선택하세요"
        try:
            self.perf_day = self.d.execute_script(PERFDAY_JS, self.p.date_index)
        except WebDriverException:
            self.perf_day = None
        # 회차 선택은 알림 직전에 wait_time_ready 로 확인한다 (회차가 안 골라진 채 누르면 안내창만 뜬다)
        return f"{self.p.date_index + 1}번째 날짜 선택 완료"

    def _time_text(self, tr: dict) -> str:
        """날짜 선택 문구 뒤에 붙일 회차 (지정 회차를 골랐을 때만)."""
        if self.p.time_index is not None and tr.get("ok"):
            return f" · {self.p.time_index + 1}번째 회차" + (f"({tr['label']})" if tr.get("label") else "")
        return ""

    def _time_warn(self, tr: dict) -> str:
        if tr.get("missing"):
            return f"회차가 {tr.get('times')}개뿐이라 {self.p.time_index + 1}번째 회차가 없음 - 회차를 직접 고른 뒤"
        if tr.get("multi"):
            return f"회차가 {tr.get('times')}개 - 프로필 '회차'를 정하거나 회차를 직접 고른 뒤"
        return "회차 선택을 확인하지 못함"

    def wait_time_ready(self, timeout: float = None) -> dict:
        """방금 고른 날짜의 회차가 골라질 때까지 (페이지 변화에 바로 반응, 최대 TIME_READY_SEC). {ok, ms, times}"""
        timeout = TIME_READY_SEC if timeout is None else timeout
        t0, last = self.clock(), {"ok": False, "times": 0}
        while True:
            left = timeout - (self.clock() - t0)
            try:
                ti = -1 if self.p.time_index is None else self.p.time_index
                r = self.d.execute_async_script(TIME_READY_JS, self.perf_day, int(max(0, min(left, 3)) * 1000), ti)
                if isinstance(r, dict):
                    last = r
            except UnexpectedAlertPresentException as e:
                self._on_alert(notify=False, err=e)
            except (TimeoutException, JavascriptException, WebDriverException) as e:
                log.debug("회차 확인 읽기 실패: %s", e.__class__.__name__)
            if last.get("ok") or last.get("multi") or last.get("missing") or self.clock() - t0 >= timeout:
                last["wait_ms"] = round((self.clock() - t0) * 1000)
                return last
            self._wait(0.05)

    # ---------- 3. 예매창 감시 ----------
    def _queue(self) -> Optional[dict]:
        """대기열 레이어 상태. 읽을 수 없으면(안내창·페이지 전환 중) None — 판단을 미룬다."""
        try:
            q = self.d.execute_script(QUEUE_JS)
        except UnexpectedAlertPresentException as e:
            self._on_alert(notify=True, err=e)
            return None
        except WebDriverException:
            return None
        return q if isinstance(q, dict) else None

    def wait_booking_window(self) -> str:
        """사용자가 [예매하기]를 눌러 예매창(새 창)이 열릴 때까지. 그 사이 대기열 레이어가 보이면 순번을 기록한다.
        인기 공연은 대기열이 30분가량 이어질 수 있다 (2026-12-07 사용자). 가상 케이스: tests/e2e/site/preopen.html 주석."""
        last_beat = last_q = self.clock()
        q_on = False                 # 지금 레이어가 보이는지
        q_since = None               # 이번 대기 시작 시각
        lost_at, lost_told = None, False
        last_count, count_since, stall_told, last_title = None, self.clock(), False, None
        while True:
            self._check_stop()
            others = [h for h in self.d.window_handles if h != self.main_handle]
            if others:
                if q_since is not None:
                    late = f", 대기열이 끝나고 {self.clock() - lost_at:.0f}초 뒤" if lost_at is not None else ""
                    log.info("대기열 통과 - 예매창 열림 (대기 %.0f초%s)", self.clock() - q_since, late)
                return others[-1]
            if self.clock() - last_q >= 1.0:
                last_q = self.clock()
                q = self._queue()
                on = bool(q and q.get("on"))
                if q_on or on:
                    log.debug("대기열 읽기: %s", q)
                if on:
                    cnt, now = q.get("count"), self.clock()
                    if not q_on:
                        if q_since is None:
                            q_since = now
                            self.stage(3)
                            log.info("대기열 진입 - 내 대기순서 %s번째, 예상 %s", cnt, q.get("timeLeft") or "-")
                        else:
                            log.info("대기열 레이어 다시 보임 - 내 대기순서 %s번째", cnt)
                        q_on, lost_at, lost_told, last_beat = True, None, False, now
                        count_since, stall_told = now, False
                    elif cnt != last_count:
                        count_since, stall_told = now, False
                        if now - last_beat >= 5:
                            log.info("[대기열] 내 대기순서 %s번째, 예상 %s", cnt, q.get("timeLeft") or "-")
                            last_beat = now
                    elif not stall_told and now - count_since >= QUEUE_STALL_SEC:
                        stall_told = True
                        log.info("[대기열] 순번이 %.0f초째 그대로 (%s번째) - 레이어는 그대로 둡니다", now - count_since, cnt)
                    title = q.get("title")
                    if last_title is not None and title != last_title:
                        log.info("[대기열] 안내 문구 바뀜: %s", title)
                    last_title, last_count = title, cnt
                elif q is not None and q_on:       # 레이어가 사라짐 — 곧 예매창이 열리는지 본다
                    q_on, lost_at = False, self.clock()
                    log.info("대기열 레이어 사라짐 - 예매창을 기다림")
                if lost_at is not None and not q_on and not lost_told and self.clock() - lost_at >= QUEUE_LOST_SEC:
                    # 계속 지켜본다. 예매하기를 다시 누르면 대기열이 처음부터 시작되므로 권하지 않는다
                    # (2026-12-07 사용자: "보통 안 뜨는 경우가 없고, 다시 예매하기를 누르면 처음부터 다시 시작이라 위험")
                    lost_told = True
                    log.warning("대기열이 끝났는데 %d초째 예매창이 열리지 않음 - 계속 지켜봄", QUEUE_LOST_SEC)
                    self.n.send(f"[{self.p.name}] 대기열이 끝났는데 예매창이 아직 열리지 않았습니다 - 계속 지켜봅니다 "
                                "(예매하기를 다시 누르면 대기열이 처음부터 시작될 수 있습니다)")
                if lost_at is not None and not q_on and lost_told and self.clock() - last_beat >= 30:
                    log.info("[대기] 대기열이 끝난 지 %.0f초 - 예매창을 계속 기다리는 중", self.clock() - lost_at)
                    last_beat = self.clock()
            if not q_on and self.clock() - last_beat >= HEARTBEAT_SEC:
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

    def _ocr_model(self):
        """[테스트] 보안문자 표시용 OCR 모델 (app/core/recognize_word → fixed6). 처음 한 번만 불러온다."""
        with self._ocr_lock:
            if self._ocr is None:
                from . import recognize_word   # 토글을 켰을 때만 불러옴 (평소 실행에는 OCR 이 안 올라옴)
                t0 = time.perf_counter()
                self._ocr = (recognize_word, recognize_word.preload_inferencer("cpu", 4))
                log.info("[테스트] 보안문자 표시: 모델 준비 (%.1f초)", time.perf_counter() - t0)
            return self._ocr

    def show_captcha(self, st: WatchState) -> Optional[str]:
        """[테스트] 지금 보이는 보안문자를 읽어 로그에만 남긴다. 입력·제출은 하지 않는다 (사용자가 직접)."""
        data = self.d.execute_script(CAPTCHA_IMG_JS)
        if not data:
            return None
        if data == "shot":
            data = "data:image/png;base64," + self.d.find_element(By.ID, CAPTCHA_IMG_ID).screenshot_as_base64
        key = f"{len(data)}:{hash(data)}"
        if key == st.captcha_key:
            return None
        st.captcha_key = key
        try:
            rw, model = self._ocr_model()
            t0 = time.perf_counter()
            text = rw.recognizing(data, model, 4)
        except Exception as e:  # noqa: BLE001 — 표시 기능이라 실패해도 감시는 계속
            log.warning("[테스트] 보안문자 읽기 실패: %s: %s", e.__class__.__name__, e)
            return None
        log.info("[테스트] 보안문자 표시: %s (%.0fms) - 입력은 직접 하세요", text, (time.perf_counter() - t0) * 1000)
        return text

    def relay_captcha(self, st: WatchState) -> None:
        """런처 [실행] 화면의 보안문자 입력 카드와 주고받기 (2026-12-08 사용자 요청: '사용자의 작업이니 런처에서 입력·확인 허용').
        보안문자 그림(과 오답 문구)을 파일로 내보내고, 사용자가 런처에 입력한 글자가 오면 크롬 입력칸에 넣고 [입력완료]를 누른다.
        글자는 사용자가 읽고 쓴 것만 쓴다 (OCR 결과를 채우거나 보내지 않음)."""
        ans = captcha_answer_file(self.p.name)
        if ans.exists():
            try:
                text = ans.read_text(encoding="utf-8").strip()
                ans.unlink()
            except OSError:
                text = ""
            if text == "__reload__":
                try:
                    self.d.find_element(By.ID, CAPTCHA_RELOAD_ID).click()
                    log.info("런처에서 보안문자 [새로고침] 요청 → 누름")
                except WebDriverException as e:
                    log.warning("보안문자 새로고침을 누르지 못함: %s", e.__class__.__name__)
            elif text:
                try:
                    box = self.d.find_element(By.ID, "label-for-captcha")
                    box.clear()
                    box.send_keys(text)
                    self.d.find_element(By.ID, "btnComplete").click()
                    log.info("런처에서 받은 보안문자(%d자)를 입력하고 [입력완료]를 누름", len(text))
                except WebDriverException as e:
                    log.warning("런처 보안문자를 넣지 못함: %s", e.__class__.__name__)
        try:
            data = self.d.execute_script(CAPTCHA_IMG_JS)
            if data == "shot":
                data = "data:image/png;base64," + self.d.find_element(By.ID, CAPTCHA_IMG_ID).screenshot_as_base64
            err = (self.d.execute_script(CAPTCHA_SUBMIT_JS) or {}).get("err")
        except WebDriverException:
            return
        if not data:
            return
        key = f"{len(data)}:{hash(data)}|{err or ''}"
        if key == st.relay_key:
            return
        st.relay_key = key
        f = captcha_image_file(self.p.name)
        try:
            f.parent.mkdir(parents=True, exist_ok=True)
            tmp = f.with_suffix(".tmp")
            tmp.write_text(json.dumps({"key": key, "img": data, "err": err, "at": time.time()}), encoding="utf-8")
            os.replace(tmp, f)
        except OSError as e:
            log.debug("보안문자 그림 내보내기 실패: %s", e)

    def _clear_relay(self, st: WatchState) -> None:
        st.relay_key = None
        try:
            captcha_image_file(self.p.name).unlink(missing_ok=True)
            captcha_answer_file(self.p.name).unlink(missing_ok=True)   # 지난 입력이 다음 보안문자에 쓰이지 않게
        except OSError:
            pass

    def recheck_captcha(self, st: WatchState) -> bool:
        """[테스트] 사용자가 제출했는데 오답 문구가 보이면 [새로고침]을 눌러 새 이미지를 읽어 로그에 남긴다.
        입력·제출은 하지 않는다. 새로고침했으면 True."""
        r = self.d.execute_script(CAPTCHA_SUBMIT_JS) or {}
        n = int(r.get("n") or 0)
        if n < st.captcha_submits:   # 예매창 페이지가 다시 열려 세던 값이 처음부터
            st.captcha_submits = n
        if n <= st.captcha_submits or r.get("ago") is None or r["ago"] < CAPTCHA_ERR_SETTLE_MS:
            return False
        st.captcha_submits = n
        if not r.get("err"):
            return False   # 제출했는데 문구 없음 (통과 중이거나 다른 안내)
        log.info("[테스트] 보안문자 오답 문구 확인 ('%s') → 새로고침을 눌러 새 이미지를 읽음", r["err"])
        try:
            self.d.find_element(By.ID, CAPTCHA_RELOAD_ID).click()
        except WebDriverException as e:
            log.warning("[테스트] 보안문자 새로고침을 누르지 못함: %s", e.__class__.__name__)
            return False
        t_end = self.clock() + 3.0
        while self.clock() < t_end:
            self._wait(0.2)
            if self.show_captcha(st) is not None:
                return True
        log.warning("[테스트] 보안문자 새로고침 뒤 3초 안에 새 이미지가 보이지 않음")
        return True

    def _seat_info(self) -> dict:
        """{'n': 선택 가능 좌석 수(-1: 배치도 없음), 'zone': 지금 보이는 구역, 'picked': 사용자가 고른 좌석 수}."""
        try:
            self.d.switch_to.frame(SEAT_FRAME_ID)
        except (NoSuchFrameException, NoSuchElementException):
            return {"n": -1, "zone": None, "picked": 0}
        try:
            r = self.d.execute_script(SEAT_INFO_JS)
        finally:
            self._to_top()
        if not isinstance(r, dict):
            return {"n": int(r) if r is not None else -1, "zone": None, "picked": 0}
        return {"n": int(r.get("n", -1)), "zone": r.get("zone"), "picked": int(r.get("picked") or 0)}

    def _seat_count(self) -> int:
        return self._seat_info()["n"]

    def _auto_once(self, st: WatchState, key: str, msg: str, *args) -> None:
        st.auto_told = st.auto_told or set()
        if key in st.auto_told:
            log.debug(msg, *args)
        else:
            st.auto_told.add(key)
            log.info(msg, *args)

    def _to_top(self) -> None:
        """예매창 본문으로 돌아오기. 안내창이 떠 있으면 크롬드라이버가 오류를 내므로 무시한다 (2026-12-08: 확인창이 뜬 채
        이 오류로 매번 멈춰 안내창 처리까지 가지 못했음) — 안내창은 handle_alert 가 처리."""
        try:
            self.d.switch_to.default_content()
        except UnexpectedAlertPresentException:
            pass

    def _alert_text(self) -> Optional[str]:
        try:
            a = self.d.switch_to.alert
            t = a.text
            a.accept()
            return t
        except (NoAlertPresentException, WebDriverException):
            return None

    def _zone_lists(self, z) -> list:
        """(배치도 iframe 안) 모든 좌석 등급을 펼쳐 등급별 구역 이름을 모은다. 목록은 늦게 채워지므로 최대 3초 기다림
        (고른 등급에서 완전 일치가 보이면 바로). 고른 등급을 먼저 펼친다."""
        rows = self.d.execute_script(ZONE_LIST_JS) or []
        order = ([z.grade] if z.grade < len(rows) else []) + [i for i in range(len(rows)) if i != z.grade]
        for i in order:
            self.d.execute_script(GRADE_EXPAND_JS, i)
        t_end = self.clock() + 3.0
        while True:
            rows = self.d.execute_script(ZONE_LIST_JS) or []
            mine = rows[z.grade]["items"] if z.grade < len(rows) else []
            if (rows and all(r["items"] for r in rows)) or any(zones_mod._norm(t) == zones_mod._norm(z.name) for t in mine):
                return rows
            if self.clock() >= t_end:
                return rows
            self._wait(0.15)

    def auto_pick(self, st: WatchState) -> bool:
        """[테스트] [구역] 탭 목록의 다음 구역 하나를 열어, 선호 위치 순서로 선택 가능 좌석 1석을 누른다.
        좌석이 없으면 다음 번에 다음 구역(목록을 돌며, 다시 열면 배치도가 새로 읽힌다). [좌석 선택 완료]는 누르지 않는다. 골랐으면 True."""
        zones = list(self.p.zones)
        if not zones:
            self._auto_once(st, "nozone", "[테스트] 구역 자동 선택: [구역] 탭 목록이 비어 있어 하지 않음")
            return False
        zi = st.auto_idx % len(zones)
        z = zones[zi]
        tag = f"{zones_mod.grade_label(z.grade, True)} · {z.name or '구역 없음'}"
        st.auto_where = st.auto_where if st.auto_where is not None else {}
        # 예매창이 막 열려 배치도 iframe 이 아직 없으면 여기서 예외 → 차례를 넘기지 않음 (2026-12-08: 넘기던 탓에
        # 목록 1번을 건너뛰고 2번부터 열었음)
        self.d.switch_to.frame(SEAT_FRAME_ID)
        st.auto_idx += 1
        try:
            if not z.name:
                # 구역 없는 예매창 (구역 목록 없이 바로 좌석 배치도, 2026-12-08 사용자 요청): 지금 배치도에서
                # 그 등급 색 좌석만 선호 위치 순서로
                rows = self.d.execute_script(ZONE_LIST_JS) or []
                g, name = z.grade, "지금 배치도"
                gname = rows[g]["name"] if g < len(rows) else zones_mod.grade_label(g, True)
                colors = [r.get("color") for r in rows] if g < len(rows) else []
            else:
                where = st.auto_where.get(zi)
                if where is None:
                    lists = self._zone_lists(z)
                    if not lists:
                        self._auto_once(st, "nogrades", "[테스트] 구역 자동: 좌석 등급 목록이 아직 없음")
                        return False
                    m = zones_mod.pick_zone(z.name, z.grade, [(g, t) for g, gr in enumerate(lists) for t in gr["items"]])
                    if not m:
                        self._auto_once(st, f"zone{zi}", "[테스트] 구역 자동: %s - 어느 등급 목록에도 없음 (%s)", tag,
                                        " / ".join(f"{gr['name']}: {', '.join(gr['items']) or '목록 없음'}" for gr in lists))
                        return False
                    g, tit, _how = m
                    gname = lists[g]["name"]
                    if g != z.grade:
                        log.info("[테스트] 구역 자동: %s - %s 목록에 없어 %d등급(%s)에서 찾음: %s", tag,
                                 lists[z.grade]["name"] if z.grade < len(lists) else zones_mod.grade_label(z.grade, True),
                                 g + 1, gname, tit)
                    where = st.auto_where[zi] = (g, tit, gname, [r.get("color") for r in lists])
                g, name, gname, colors = where
                clicked = False
                t_end = self.clock() + 3.0
                while self.clock() < t_end:   # 그 등급을 펼치고(접혀 있으면) 목록이 채워지면 구역을 누름
                    self.d.execute_script(GRADE_EXPAND_JS, g)
                    if self.d.execute_script(ZONE_CLICK_JS, g, name):
                        clicked = True
                        break
                    self._wait(0.15)
                if not clicked:
                    self._auto_once(st, f"click{zi}", "[테스트] 구역 자동: %s - %s 목록에서 %s 을 누르지 못함", tag, gname, name)
                    st.auto_where.pop(zi, None)   # 다음 차례에 등급 목록부터 다시 찾음
                    return False
                t_end = self.clock() + 4.0
                info = None
                while self.clock() < t_end:   # 배치도가 그 구역으로 바뀔 때까지
                    self._wait(0.2)
                    info = self.d.execute_script(SEAT_INFO_JS) or {}
                    if info.get("zone") and zones_mod.zone_matches(info["zone"], name) and int(info.get("n", -1)) >= 0:
                        break
            lst = self.d.execute_script(SEAT_LIST_JS) or {"seats": [], "box": [0, 0, 1, 1]}
            # 한 구역 배치도에 여러 등급 좌석이 같이 보인다(214232 5 구역: R 보라 + S 분홍) → 좌석 색이 가장 가까운
            # 등급 색인 좌석만 (등급 색을 못 읽으면 전부)
            mine = [x for x in lst["seats"] if zones_mod.nearest_color(x.get("fill"), colors) in (g, None)]
            other = len(lst["seats"]) - len(mine)
            order = zones_mod.seat_order(mine, tuple(lst["box"]), z.start, z.toward, z.exclude)
            log.info("[테스트] 구역 자동: %s → %s (%s) - 선택 가능 %d석%s, 선호 위치 안 %d석", tag, name, gname,
                     len(mine), f" (다른 등급 {other}석 제외)" if other else "", len(order))
            order = [x for x in order if (x["cx"], x["cy"]) not in (st.avoid or set())]   # 다른 고객이 결제 중이던 좌석은 빼고
            want = max(1, self.p.seat_count)
            adjacent = want >= 2 and self.p.adjacent
            picked_seats = self._pick_seats(st, order, want, adjacent, lst.get("pitch"))
            if picked_seats:
                st.auto_done = True
                st.my_seats = [(x["cx"], x["cy"]) for x in picked_seats]
                x0, y0, x1, y1 = lst["box"]
                s = picked_seats[0]
                px = round(100 * (s["cx"] - x0) / max(x1 - x0, 1e-9))
                py = round(100 * (s["cy"] - y0) / max(y1 - y0, 1e-9))
                n = len(picked_seats)
                log.info("[테스트] 좌석 자동 선택: %s 에서 %d석 골랐음%s (구역 안 위치: 왼쪽에서 %d%% · 무대에서 %d%%) - %s",
                         name, n, " (연석)" if adjacent else "", px, py, self._next_hint())
                self.n.send(f"[{self.p.name}] [테스트] {name} 좌석 {n}석을 골랐습니다{' (연석)' if adjacent else ''} - "
                            f"{self._next_hint()}")
                return True
            if order and adjacent:
                self._auto_once(st, f"adj{zi}", "[테스트] 구역 자동: %s - %d연석을 고르지 못함 (선택 가능 %d석)", tag, want, len(order))
            return False
        finally:
            self._to_top()

    def captcha_later(self, st: WatchState) -> bool:
        """[테스트] 보안문자 창의 '좌석 먼저 확인하고 나중에 입력하기'를 1번 누른다 (보안문자를 채우거나 제출하지 않음 —
        멜론이 제공하는 길로 배치도를 먼저 본다. 결제로 넘어갈 때 나오는 보안문자는 사용자가 직접)."""
        if st.later_done:
            return False
        st.later_done = True
        try:
            self.d.find_element(By.ID, CAPTCHA_LATER_ID).click()
        except WebDriverException as e:
            log.warning("[테스트] 보안문자 '나중에 입력'을 누르지 못함: %s", e.__class__.__name__)
            return False
        st.later_pending = True
        log.info("[테스트] 보안문자 '나중에 입력' 누름 - 좌석 화면으로 (결제 전 보안문자는 직접 입력)")
        return True

    def _click_seat(self, s: dict) -> Optional[str]:
        """(배치도 iframe 안) 좌석 하나 클릭. 사이트 안내창이 뜨면 문구(닫음), 아니면 None."""
        try:
            self.d.execute_script(SEAT_PICK_JS, s["i"])
        except UnexpectedAlertPresentException:
            pass   # 누르자마자 안내창 (이미 선택된 좌석 등) → 아래에서 읽고 닫음
        self._wait(0.3)
        return self._alert_text()

    def _picked_now(self) -> int:
        return int((self.d.execute_script(SEAT_INFO_JS) or {}).get("picked") or 0)

    def _pick_seats(self, st: WatchState, order: list, want: int, adjacent: bool, pitch) -> list:
        """want 석을 고른다 (2026-12-08 사용자 요청 좌석 수·연석). 고른 좌석 목록, 못 고르면 [] (누른 좌석은 다시 눌러 풀어 둠).
        연석: 묶음(zones.seat_groups)마다 차례로 눌러 보고, 하나라도 안 되면 그 묶음을 풀고 다음 묶음.
        연석 아님: 선호 순서대로 누르며 안 되는 좌석은 건너뜀."""
        if adjacent:
            groups = zones_mod.seat_groups(order, want, True, pitch)[:AUTO_SEAT_TRIES * 2]
            for grp in groups:
                got = []
                for s in grp:
                    alert = self._click_seat(s)
                    if alert:
                        log.info("[테스트] 좌석 자동: 사이트 안내 '%s' - 이 연석 묶음은 건너뜀", alert)
                        break
                    got.append(s)
                if len(got) == want and self._picked_now() >= want:
                    return got
                for s in got:   # 묶음이 깨지면 누른 좌석을 다시 눌러 풀기
                    self._click_seat(s)
            return []
        got = []
        for s in order[:want + AUTO_SEAT_TRIES]:
            alert = self._click_seat(s)
            if alert:
                log.info("[테스트] 좌석 자동: 사이트 안내 '%s' - 다음 좌석", alert)
                if "최대" in alert or "매수" in alert:   # 한 번에 고를 수 있는 매수를 넘음
                    break
                continue
            got.append(s)
            if len(got) >= want:
                break
        if got and self._picked_now() >= min(want, len(got)):
            if len(got) < want:
                log.warning("[테스트] 좌석 자동: %d석 중 %d석만 고름", want, len(got))
            return got
        return []

    def _next_hint(self) -> str:
        return "[테스트] [좌석 선택 완료]를 자동으로 누릅니다" if self.p.auto_next else "[좌석 선택 완료]는 직접 누르세요"

    def auto_next(self, st: WatchState, picked: int) -> None:
        """[테스트] 고른 좌석이 있으면 [좌석 선택 완료]를 1번 누른다 (2026-12-08 사용자 요청 '결제 단계 테스트').
        보안문자는 채우거나 제출하지 않는다 — 결제 전에 보안문자가 나오면 사용자가 직접."""
        st.next_done = True
        st.next_tries += 1
        self.d.switch_to.frame(SEAT_FRAME_ID)
        try:
            ok = self.d.execute_script(NEXT_CLICK_JS)
        except UnexpectedAlertPresentException:
            ok = True
        finally:
            self._to_top()
        if not ok:
            log.warning("[테스트] [좌석 선택 완료] 버튼을 찾지 못함")
            return
        log.info("[테스트] [좌석 선택 완료] 자동 클릭 (%d석, %d번째)", picked, st.next_tries)
        self.n.send(f"[{self.p.name}] [테스트] [좌석 선택 완료]를 눌렀습니다 ({picked}석) - 보안문자가 나오면 직접 입력하세요")
        # 누른 뒤 사이트 안내창(확인창)은 조금 늦게 뜰 수 있다 — 여기서 기다리지 않고 다음 읽기(poll_booking_window 첫머리
        # handle_alert)에서 문구대로 처리 (기다리는 동안 보안문자 재요구 등을 놓치지 않게)
        self._wait(0.2)
        if self._peek_alert() is not None:
            self.handle_alert(st)

    def _peek_alert(self) -> Optional[str]:
        """떠 있는 안내창 문구 (닫지 않음)."""
        try:
            return self.d.switch_to.alert.text or ""
        except (NoAlertPresentException, WebDriverException):
            return None

    def handle_alert(self, st: WatchState) -> bool:
        """[테스트 자동 진행 중] 예매창 안내창을 문구대로 처리 (2026-12-08 사용자: '알림창 내용을 보고 넘기도록').
        - 확인만 하면 되는 문구(ALERT_OK): 확인을 누르고 계속
        - 좌석을 뺏긴 문구(ALERT_TAKEN, 예: '다른 고객님이 결제 중인 좌석입니다.'): 확인 → 고른 좌석을 풀고 그 좌석을 빼고 다시 고름
        - 모르는 문구: 누르지 않고 한 번 알림 (사용자가 보고 닫음). 처리했으면 True."""
        text = self._peek_alert()
        if text is None:
            return False
        if any(k in text for k in ALERT_OK):
            self._alert_text()
            self._to_top()   # 안내창 때문에 못 돌아온 본문으로
            log.info("[테스트] 사이트 확인창 '%s' → 확인", text)
            return True
        if any(k in text for k in ALERT_TAKEN):
            self._alert_text()
            self._to_top()
            log.info("[테스트] 사이트 안내 '%s' → 그 좌석을 빼고 다시 고름", text)
            self.n.send(f"[{self.p.name}] [테스트] '{text}' - 다른 좌석을 다시 고릅니다" if self.p.auto_seat
                        else f"[{self.p.name}] '{text}' - 다른 좌석을 직접 고르세요")
            # 실측 214232 두 계정 (2026-12-08): 확인을 누르면 사이트가 배치도를 다시 그려 그 좌석은 회색, 선택은 0석,
            # 등급 목록은 접힘 → 같은 구역을 다시 열어 남은 좌석에서 고르면 [좌석 선택 완료]가 됨 (가격 화면까지 확인)
            st.avoid = (st.avoid or set()) | set(st.my_seats or [])
            if self.p.auto_seat:
                self._release_seats(st)   # 실제로는 이미 풀려 있음 (선택이 남는 사이트를 위해 남겨 둠)
                st.auto_done, st.next_done = False, False
                st.auto_idx = max(0, st.auto_idx - 1)   # 다음 구역이 아니라 같은 구역부터 다시
            return True
        if text != st.alert_told:
            st.alert_told = text
            log.warning("[테스트] 모르는 안내창 '%s' - 누르지 않음 (직접 확인하세요)", text)
            self.n.send(f"[{self.p.name}] 예매창 안내창: '{text}' - 직접 확인하세요")
        return False

    def _release_seats(self, st: WatchState) -> None:
        """자동으로 골랐던 좌석이 아직 선택돼 있으면 다시 눌러 푼다 (좌표로 찾음 — 배치도를 다시 그렸을 수 있어서)."""
        if not st.my_seats:
            return
        try:
            self.d.switch_to.frame(SEAT_FRAME_ID)
            if self._picked_now() > 0:
                lst = self.d.execute_script(SEAT_LIST_JS, True) or {}
                by_pos = {(round(x["cx"], 1), round(x["cy"], 1)): x for x in lst.get("all", [])}
                for cx, cy in st.my_seats:
                    s = by_pos.get((round(cx, 1), round(cy, 1)))
                    if s:
                        self._click_seat(s)
                log.info("[테스트] 고른 좌석 풀기 → 지금 선택 %d석", self._picked_now())
        except WebDriverException as e:
            log.debug("좌석 풀기 실패: %s", e.__class__.__name__)
        finally:
            self._to_top()
        st.my_seats = None

    def _dump_html(self, path: str) -> None:
        """예매창과 배치도 iframe 의 HTML 을 한 파일로 (결제 화면 기록용)."""
        html = self.d.execute_script(PAGE_DUMP_JS) or {}
        parts = [f"<!-- 예매창 {html.get('url')} -->", html.get("top") or "",
                 f"<!-- oneStopFrame {html.get('furl')} -->", html.get("frame") or ""]
        Path(path).write_text("\n".join(parts), encoding="utf-8")

    def _pay_snapshot(self, tag: str) -> None:
        """결제·완료 화면 기록 (테스트 토글을 켰을 때만): 스크린샷 + 예매창·배치도 iframe 의 HTML → 로그 폴더.
        실제 결제 화면 구조를 보고 단계 감지를 맞추기 위함. 개인정보가 들어갈 수 있어 로그 폴더에만 남긴다."""
        if not (self.p.auto_next and self.shots_dir):
            return
        stamp = time.strftime("%Y%m%d-%H%M%S")
        try:
            base = Path(self.shots_dir) / f"{tag}-{stamp}"
            self.d.save_screenshot(str(base) + ".png")
            self._dump_html(str(base) + ".html")
            log.info("[테스트] %s 화면 저장: %s.png / .html", "결제" if tag == "pay" else "완료", base)
        except (OSError, WebDriverException) as e:
            log.debug("결제 화면 저장 실패: %s", e.__class__.__name__)

    def _paid(self, st: WatchState) -> bool:
        """결제(7)·완료(8) 단계 감지 — 듣기만 함. 결제로 넘어갔으면 True (좌석 감시는 하지 않음)."""
        try:
            r = self.d.execute_script(PAY_JS) or {}
        except WebDriverException:
            return st.pay >= 7
        if r.get("done") and st.pay < 8:
            st.pay, st.pay_shown = 8, False
            self._pay_snapshot("done")
            self.n.send(f"[{self.p.name}] 예매 완료 문구가 보입니다 - 예매 내역을 확인하세요")
        elif int(r.get("next") or 0) > 0 and not r.get("seat") and st.pay < 7:
            st.pay, st.pay_shown = 7, False
            log.info("[좌석 선택 완료]를 누름 - 결제 단계 (가격·할인·결제는 직접)")
            self._pay_snapshot("pay")
        elif st.resumed and st.pay < 7 and r.get("ready") and not r.get("seat") and not r.get("grade"):
            st.pay, st.pay_shown = 7, False   # 이어서 시작했더니 이미 배치도·등급 목록이 없는 화면 = 결제 단계
            log.info("이어서 시작: 좌석 배치도가 없는 화면 - 결제 단계로 봄")
        st.resumed = False   # 첫 읽기에서만 화면으로 판단
        if st.pay >= 7 and not st.pay_shown:
            st.pay_shown = True
            self.stage(st.pay)
        if st.pay == 7 and self.p.auto_pay:
            try:
                self.pay_steps(st, r.get("furl") or "")
            except UnexpectedAlertPresentException:
                t = self._alert_text()
                log.info("[테스트] 결제 자동: 사이트 안내 '%s'", t)
        return st.pay >= 7

    def _frame_js(self, js: str, *args):
        self.d.switch_to.frame(SEAT_FRAME_ID)
        try:
            return self.d.execute_script(js, *args)
        finally:
            self._to_top()

    def pay_steps(self, st: WatchState, furl: str) -> None:
        """[테스트] 결제 단계 자동 진행 (2026-12-08 사용자 요청 시퀀스, 실제 화면 기록 214232 기준).
        가격선택: 등급마다 기본가에 고른 좌석 수만큼 → [다음]. 배송/결제: 수령 방법(배송 > 모바일티켓 > 현장수령, 활성화된 것) →
        주문자·배송지 비었으면 알림 → 결제 수단 1·2순위(무통장: 하나은행·현금영수증 미발행 / 카카오페이: 다른 결제 수단 펼친 뒤) →
        전체 동의 → 결제하기는 auto_pay_final 을 켰을 때만. 보안문자는 다루지 않는다."""
        if "stepTicket" in furl and st.ticket_tries < 3:
            st.ticket_tries += 1
            r = self._frame_js(PAY_TICKET_JS) or {}
            if r.get("err"):
                log.warning("[테스트] 결제 자동: 가격 화면 - %s", r["err"])
                return
            self._wait(0.4)
            r2 = self._frame_js(PAY_TICKET_JS) or {}   # 바꾼 뒤 사이트가 '선택 매수'를 반영했는지
            sets = r2.get("sets") or r.get("sets") or []
            desc = ", ".join(f"{s.get('grade')} 기본가 {s.get('set')}매" for s in sets)
            if sets and all(s.get("now") == s.get("want") for s in sets):
                log.info("[테스트] 결제 자동: 가격 - %s → [다음]", desc)
                self._frame_js(CLICK_ID_JS, "nextPayment")
                self._wait(0.3)
                t = self._alert_text()
                if t:
                    log.info("[테스트] 결제 자동: [다음] 뒤 사이트 안내 '%s'", t)
            else:
                log.warning("[테스트] 결제 자동: 가격 - 매수가 맞지 않음 (%s)", sets)
            return
        if "stepDelvy" in furl and not st.delvy_done:
            st.delvy_done = True
            prefs = [self.p.pay_method_1, self.p.pay_method_2]
            r = self._frame_js(PAY_DELVY_JS, prefs) or {}
            self._wait(0.3)
            t = self._alert_text()
            log.info("[테스트] 결제 자동: 수령 방법 %s · 결제 수단 %s%s · 전체 동의 %s%s",
                     r.get("delivery") or "없음", r.get("method") or "고르지 못함",
                     f" ({r.get('bank')} · 현금영수증 미발행 {'예' if r.get('cash') else '아니오'})" if r.get("method") == "무통장 입금" else "",
                     "예" if r.get("agree") else "아니오", f" - 사이트 안내 '{t}'" if t else "")
            problems = []
            if r.get("orderer"):
                problems.append("주문자 정보 비어 있음: " + ", ".join(r["orderer"]))
            if r.get("address"):
                problems.append("배송지 정보 비어 있음: " + ", ".join(r["address"]))
            if not r.get("delivery"):
                problems.append("고를 수 있는 수령 방법 없음")
            if not r.get("method"):
                problems.append(f"결제 수단 {' / '.join(m for m in prefs if m != '없음')} 을(를) 고르지 못함")
            if not r.get("agree") or r.get("agreeLeft"):
                problems.append("동의 안 된 항목: " + ", ".join(r.get("agreeLeft") or ["전체 동의"]))
            for pr in problems:
                log.warning("[테스트] 결제 자동: %s", pr)
            if problems:
                self.n.send(f"[{self.p.name}] 결제 화면 확인 필요 - " + " / ".join(problems) + " (직접 입력 후 결제하기를 누르세요)")
                return
            if self.p.auto_pay_final and not st.final_done:
                st.final_done = True
                self._frame_js(CLICK_ID_JS, "btnFinalPayment")
                self._wait(0.3)
                t = self._alert_text()
                log.info("[테스트] 결제하기 자동 클릭 (%s)%s", r.get("method"), f" - 사이트 안내 '{t}'" if t else "")
                self.n.send(f"[{self.p.name}] [테스트] 결제하기를 눌렀습니다 ({r.get('method')}) - 이어지는 결제·입금 안내는 직접 확인하세요")
            else:
                log.info("[테스트] 결제 자동: 결제하기 직전까지 진행 - 결제하기는 직접 누르세요")
                self.n.send(f"[{self.p.name}] 결제하기 직전입니다 ({r.get('method')}, {r.get('delivery')}) - 확인 후 결제하기를 직접 누르세요")

    def record_pay(self, st: WatchState) -> bool:
        """[테스트] 결제 단계 화면 기록 (2026-12-08 사용자 요청 '결제 시퀀스' — 실제 화면 구조 수집). 누르지 않는다.
        안내창이 떠 있으면 문구만 읽어 기록하고(닫지 않음 — 사용자가 닫음) True(이번 읽기는 여기까지)."""
        try:
            text = self.d.switch_to.alert.text
        except (NoAlertPresentException, WebDriverException):
            text = None
        if text:
            if text != st.rec_alert:
                st.rec_alert = text
                log.info("[테스트] 기록: 안내창 '%s'", text)
                st.rec_clicks = (st.rec_clicks or []) + [[int(time.time() * 1000), "alert", text]]
            return True
        st.rec_alert = None
        r = self.d.execute_script(REC_JS) or {}
        st.rec_clicks = (st.rec_clicks or []) + list(r.get("clicks") or [])
        if r.get("clicks") and self.shots_dir:
            # 화면이 안 바뀐 채 끝나도 남도록 바로 이어 씀 (2026-12-08: 마지막 결제 화면의 클릭이 저장되지 않았음)
            try:
                folder = Path(self.shots_dir) / "pay_record"
                folder.mkdir(parents=True, exist_ok=True)
                with open(folder / "events.jsonl", "a", encoding="utf-8") as fp:
                    for e in r["clicks"]:
                        fp.write(json.dumps(e + [(r.get("furl") or r.get("url") or "").split("?")[0]], ensure_ascii=False) + "\n")
            except OSError:
                pass
        if r.get("sig") == st.rec_sig or not self.shots_dir:
            return False
        st.rec_sig = r.get("sig")
        st.rec_n += 1
        folder = Path(self.shots_dir) / "pay_record"
        folder.mkdir(parents=True, exist_ok=True)
        base = folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{st.rec_n:02d}"
        try:
            self.d.save_screenshot(str(base) + ".png")
            self._dump_html(str(base) + ".html")
            wins = []
            cur = self.d.current_window_handle
            for h in self.d.window_handles:
                if h != cur:
                    try:
                        self.d.switch_to.window(h)
                        wins.append(self.d.current_url)
                    except WebDriverException:
                        pass
            self.d.switch_to.window(cur)
            Path(str(base) + ".json").write_text(json.dumps(
                {"n": st.rec_n, "url": r.get("url"), "frame_url": r.get("furl"), "title": r.get("title"),
                 "other_windows": wins, "events_before": st.rec_clicks}, ensure_ascii=False, indent=1), encoding="utf-8")
        except (OSError, WebDriverException) as e:
            log.debug("결제 화면 기록 실패: %s", e.__class__.__name__)
        log.info("[테스트] 기록 %d: %s (%s)", st.rec_n, r.get("title") or "-", (r.get("furl") or r.get("url") or "").split("?")[0])
        st.rec_clicks = []
        return False

    def poll_booking_window(self, st: WatchState) -> None:
        """예매창 한 번 읽기 → 상태 변화가 있으면 알림."""
        self._to_top()
        if (self.p.auto_next or self.p.auto_pay) and self._peek_alert() is not None:
            self.handle_alert(st)
            if self._peek_alert() is not None:   # 모르는 안내창은 사용자가 닫을 때까지 그대로
                return
        if self.p.pay_record and self.record_pay(st):
            return
        cap = self._captcha_visible()
        if cap and not st.captcha_visible:
            self.n.send(f"[{self.p.name}] 보안문자 입력이 필요합니다")
            log.info("보안문자 표시 감지")
            self.stage(5)
            st.seat_stage = False
            st.pay_shown = False
            if self.p.auto_next and st.next_done and st.pay < 7 and st.next_tries < AUTO_NEXT_MAX:
                # [좌석 선택 완료]를 누른 뒤 보안문자를 요구하면(나중에 입력 뒤, 또는 시간이 지나 다시 요구) 보안문자가 풀린 뒤
                # 좌석 화면 그대로라 한 번 더 눌러야 함 (2026-12-08 사용자 — 몇 번이든)
                st.next_done = False
        elif st.captcha_visible and not cap:
            self._clear_relay(st)
            if st.later_pending:
                log.info("보안문자 창 닫힘 ('나중에 입력' - 아직 입력 안 함)")
            else:
                log.info("보안문자 통과 확인")
            st.later_pending = False
        st.captcha_visible = cap
        if cap:
            self.relay_captcha(st)
            if self.p.captcha_display:
                self.show_captcha(st)
                self.recheck_captcha(st)
            if self.p.captcha_later and not st.later_done:
                self.captcha_later(st)
            return
        st.captcha_key = None
        if self._paid(st):
            return
        if not st.seat_stage:
            self.stage(6)
            st.seat_stage = True

        info = self._seat_info()
        seats, zone = info["n"], info["zone"]
        now = self.clock()
        new_zone = zone is not None and zone != st.zone
        if new_zone:
            log.info("구역 확인: %s - 선택 가능 %d석", zone, max(seats, 0))
        if (seats > 0 and not self.p.auto_seat   # 자동 선택 중에는 구역을 돌 때마다 알리지 않음 (고르면 따로 알림)
                and (st.seats <= 0 or new_zone) and (new_zone or now - st.last_seat_notice >= self.p.seat_notify_cooldown)):
            where = f"{zone}: " if zone else "지금 보이는 배치도에 "
            self.n.send(f"[{self.p.name}] {where}선택 가능한 좌석 {seats}석 - 직접 선택하세요")
            log.info("선택 가능 좌석 %d석 감지%s", seats, f" ({zone})" if zone else "")
            st.last_seat_notice = now
        elif seats != st.seats:
            log.debug("좌석 수 변화: %s → %s", st.seats, seats)
        if info["picked"] != st.picked:
            if info["picked"]:
                log.info("좌석 %d석 선택됨%s - %s", info["picked"], f" ({zone})" if zone else "", self._next_hint())
            else:
                log.info("고른 좌석이 없어짐")
            st.picked = info["picked"]
        st.seats, st.zone = seats, zone if zone is not None else st.zone
        if self.p.auto_seat and not st.auto_done and info["picked"] == 0:
            try:
                self.auto_pick(st)
            except UnexpectedAlertPresentException:
                self._alert_text()
        elif self.p.auto_next and info["picked"] > 0 and not st.next_done:
            self.auto_next(st, info["picked"])

    def watch_booking_window(self, handle: str, resumed: bool = False) -> None:
        self.d.switch_to.window(handle)
        log.info("예매창 감시 시작 (읽기만 함)")
        st = WatchState(resumed=resumed)
        self._clear_relay(st)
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
    def resume(self) -> Optional[str]:
        """남은 크롬에 다시 붙었을 때 창을 살핀다. 공연 페이지(prodId 가 같은 창)를 본 창으로 정하고,
        예매창(다른 창)이 열려 있으면 그 핸들 — 예매창 감시부터 이어감 (보안문자 5 / 좌석 6 / 결제 7 은 화면을 보고 정함).
        없으면 None — 공연 페이지에서 로그인 확인 → 오픈 감지 → 날짜 선택·예매진입 (이미 오픈이면 바로)."""
        prod = re.search(r"prodId=(\d+)", self.p.site or "")
        handles = list(self.d.window_handles)
        main = None
        for h in handles:
            try:
                self.d.switch_to.window(h)
                url = self.d.current_url or ""
            except WebDriverException:
                continue
            if prod and f"prodId={prod.group(1)}" in url and "onestop" not in url.lower():
                main = h
                break
        self.main_handle = main or handles[0]
        self.d.switch_to.window(self.main_handle)
        others = [h for h in handles if h != self.main_handle]
        if others:
            log.info("이어서 시작: 남은 크롬에 연결 - 예매창이 열려 있어 예매창 감시부터 (창 %d개)", len(handles))
            self.n.send(f"[{self.p.name}] 이어서 시작 - 열려 있는 예매창부터 지켜봅니다")
            return others[-1]
        log.info("이어서 시작: 남은 크롬에 연결 - 예매창이 없어 공연 페이지에서 오픈 감지·날짜 선택부터")
        return None

    def run(self) -> None:
        handle = self.resume() if self.resumed else None
        if handle:
            if self.p.captcha_display:
                threading.Thread(target=self._ocr_model, name="ocr-load", daemon=True).start()
            while True:
                self.watch_booking_window(handle, resumed=True)
                self.stage(4)
                handle = self.wait_booking_window()
        self.prepare()
        self.wait_open()
        self.stage(4)
        pre_selected, tr = self.date_msg is not None, None
        while self.date_msg is None:  # 사전 노출이 없던 상품: 지금 고른다
            try:
                self.date_msg = self.select_date()
            except UnexpectedAlertPresentException:
                self._on_alert(notify=False)
                self._wait(self.p.open_check_interval)
        time_note = ""
        if self.p.date_index is not None and "실패" not in (self.date_msg or ""):
            tr = self.wait_time_ready()
            if tr.get("ok"):
                log.info("회차 선택 확인 (기다린 시간 %sms%s)", tr.get("wait_ms"), f", {tr['label']}" if tr.get("label") else "")
                if not pre_selected:
                    self.date_msg += self._time_text(tr)
            else:
                time_note = " · " + self._time_warn(tr)
                log.warning("%s (회차 %s개, %sms)", self._time_warn(tr), tr.get("times"), tr.get("wait_ms"))
        if self.p.test_click_reserve and tr and (tr.get("multi") or tr.get("missing")):
            # 회차가 안 골라진 게 확실하면 누르지 않는다 (누르면 '날짜와 시간을 선택' 안내창만 반복 — 2026-12-07)
            log.info("[테스트] 회차가 골라지지 않아 예매하기 자동 클릭을 하지 않음")
            self.n.send(f"[{self.p.name}] 예매 오픈! {self.date_msg}{time_note} - 예매하기를 직접 누르세요 ([테스트] 자동 클릭 안 함)")
        elif self.p.test_click_reserve:
            # 클릭을 먼저 하고 알림은 뒤에 (알림 전송이 네트워크를 기다리면 클릭이 그만큼 늦는다 — 2026-12-07 리허설에서 확인)
            r = self.click_reserve()
            detect = (self.open_state or {}).get("now")
            if detect and r.get("first_click_ms"):
                log.info("[테스트] 오픈 감지→첫 클릭 %dms (회차 확인 %sms, %s)", r["first_click_ms"] - detect,
                         tr.get("wait_ms") if tr else "-", "미리 고름" if pre_selected else "오픈 뒤 고름")
            self.n.send(f"[{self.p.name}] 예매 오픈! {self.date_msg}{time_note} - [테스트] 예매하기를 자동으로 눌렀습니다 "
                        f"({r.get('tries')}번 클릭, 안내창 {r.get('alerts')}번, 반응: {r.get('reaction')})")
        else:
            self.n.send(f"[{self.p.name}] 예매 오픈! {self.date_msg}{time_note} - 예매하기를 직접 누르세요")
        first = True
        while True:  # 사용자가 예매창을 닫고 다시 열 수 있으므로 반복
            if not first:
                self.stage(4)
            first = False
            handle = self.wait_booking_window()
            self.watch_booking_window(handle)

    def click_reserve(self) -> dict:
        """[테스트] 예매하기를 누른다 (프로필 test_click_reserve 가 켜졌을 때만).
        누른 뒤 안내창(예: 회차가 아직 안 정해져 '공연 날짜와 시간을 선택해주세요.')이 뜨면 확인을 누르고 다시 누른다 —
        사용자가 빨리 눌렀을 때의 반응을 시험하려는 것 (2026-12-07 사용자). 대기열·예매창이 나오거나 1.5초간 아무 반응이 없으면
        더 누르지 않는다 (대기열에 들어간 뒤 다시 누르면 처음부터라서).
        돌려주는 값 (측정 도구가 기록): {ok, tries, alerts, reaction, first_click_ms(시각), ms(첫 클릭→반응)}"""
        t0, tries, alerts, first = self.clock(), 0, 0, None
        res = lambda ok, reaction: {"ok": ok, "tries": tries, "alerts": alerts, "reaction": reaction, "first_click_ms": first,
                                    "ms": round((self.clock() - t0) * 1000)}
        while tries < RESERVE_RETRY_MAX:
            self._check_stop()
            tries += 1
            try:
                self.d.find_element(By.ID, "ticketReservation_Btn").click()
                if first is None:
                    first = int(time.time() * 1000)
                log.info("[테스트] 예매하기 자동 클릭 (%d번째)", tries)
            except ElementClickInterceptedException:
                if not self.close_notice():
                    log.warning("[테스트] 예매하기가 가려져 있음 - 다시 시도")
                self._wait(0.3)
                continue
            except UnexpectedAlertPresentException as e:
                self._on_alert(notify=True, err=e)
                self._wait(0.3)
                continue
            except (NoSuchElementException, WebDriverException) as e:
                log.warning("[테스트] 예매하기 자동 클릭 실패: %s (직접 누르세요)", e.__class__.__name__)
                return res(False, "실패")
            reaction, end = None, self.clock() + 1.5
            while self.clock() < end and reaction is None:
                if [h for h in self.d.window_handles if h != self.main_handle]:
                    reaction = "예매창"
                    break
                try:
                    q = self.d.execute_script(QUEUE_JS)
                    if isinstance(q, dict) and q.get("on"):
                        reaction = "대기열"
                except UnexpectedAlertPresentException as e:
                    reaction = e
                except WebDriverException:
                    pass
                if reaction is None:
                    self._wait(0.1)
            if isinstance(reaction, str):
                log.info("[테스트] 예매하기 %d번째 클릭에 반응: %s (첫 클릭부터 %.1f초)", tries, reaction, self.clock() - t0)
                return res(True, reaction)
            if reaction is None:
                log.info("[테스트] 예매하기 뒤 1.5초간 반응이 보이지 않음 - 더 누르지 않고 지켜봄")
                return res(True, "반응 없음")
            txt = self._on_alert(notify=alerts == 0, err=reaction)   # 확인을 누르고 (알림은 처음 한 번만)
            alerts += 1
            if txt is not None and not RETRY_ALERT_RE.search(txt):
                # 확인창을 닫으면 사이트가 예매창을 연다 → 다시 누르지 않고 반응만 기다린다
                r = self._await_reaction(3.0)
                log.info("[테스트] 안내창 확인 뒤 반응: %s (다시 누르지 않음, 첫 클릭부터 %.1f초)", r or "없음", self.clock() - t0)
                return res(True, r or "반응 없음")
            log.info("[테스트] 안내창을 닫고 예매하기를 다시 누름")
            self._wait(0.3)
        log.warning("[테스트] 예매하기 %d번 눌러도 안내창만 떠서 멈춤 - 직접 확인하세요", tries)
        return res(False, "안내창만")

    def _await_reaction(self, sec: float) -> Optional[str]:
        """예매창(새 창)이나 대기열이 나타날 때까지 최대 sec초. 안내창이 또 뜨면 확인을 누르고 계속 기다린다."""
        end = self.clock() + sec
        while self.clock() < end:
            try:
                if [h for h in self.d.window_handles if h != self.main_handle]:
                    return "예매창"
                q = self.d.execute_script(QUEUE_JS)
                if isinstance(q, dict) and q.get("on"):
                    return "대기열"
            except UnexpectedAlertPresentException as e:
                self._on_alert(notify=False, err=e)
            except WebDriverException:
                pass
            self._wait(0.1)
        return None

    def screenshot(self, tag: str = "error") -> Optional[Path]:
        if self.shots_dir is None:
            return None
        return save_screenshot(self.d, self.shots_dir, tag)
