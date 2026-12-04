"""알림 (D4-② 채널 추상화): Telegram / Slack 웹훅 / Discord 웹훅.

- 요청은 POST + JSON/폼 인코딩 (기존: 토큰·본문을 URL에 그대로 붙인 GET → &, # 등이 깨짐)
- 타임아웃 5초, 실패 시 1회 재시도. 알림 실패는 기록만 하고 본 흐름을 막지 않는다.
- 여러 채널에 동시에 보낸다 (스레드). 토큰은 로그에 남기지 않는다.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Callable, List, Optional, Sequence

import requests

from .config.model import DiscordChannel, SlackChannel, TelegramChannel

log = logging.getLogger(__name__)

TIMEOUT = 5
RETRIES = 1


@dataclass
class SendResult:
    channel: str
    ok: bool
    detail: str = ""


def _post(url: str, *, json=None, data=None) -> requests.Response:
    last: Optional[Exception] = None
    for attempt in range(RETRIES + 1):
        try:
            r = requests.post(url, json=json, data=data, timeout=TIMEOUT)
            if r.status_code < 500 and r.status_code != 429:
                return r
            last = RuntimeError(f"HTTP {r.status_code}")
        except requests.RequestException as e:
            last = e
        if attempt < RETRIES:
            time.sleep(1.0)
    raise last  # type: ignore[misc]


def send_telegram(ch: TelegramChannel, text: str) -> SendResult:
    if not (ch.bot_token and ch.chat_id):
        return SendResult("telegram", False, "토큰 또는 chat_id 없음")
    try:
        r = _post(f"https://api.telegram.org/bot{ch.bot_token}/sendMessage",
                  data={"chat_id": ch.chat_id, "text": text})
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if r.ok and body.get("ok", True):
            return SendResult("telegram", True)
        return SendResult("telegram", False, f"HTTP {r.status_code} {body.get('description', '')}".strip())
    except Exception as e:
        # 예외 문자열에 토큰이 든 URL이 섞일 수 있어 지운다
        return SendResult("telegram", False, str(e).replace(ch.bot_token, "****"))


def send_slack(ch: SlackChannel, text: str) -> SendResult:
    if not ch.webhook_url:
        return SendResult("slack", False, "웹훅 주소 없음")
    try:
        r = _post(ch.webhook_url, json={"text": text})
        return SendResult("slack", r.ok, "" if r.ok else f"HTTP {r.status_code} {r.text[:200]}")
    except Exception as e:
        return SendResult("slack", False, type(e).__name__)


def send_discord(ch: DiscordChannel, text: str) -> SendResult:
    if not ch.webhook_url:
        return SendResult("discord", False, "웹훅 주소 없음")
    try:
        r = _post(ch.webhook_url, json={"content": text[:2000]})
        return SendResult("discord", r.ok, "" if r.ok else f"HTTP {r.status_code} {r.text[:200]}")
    except Exception as e:
        return SendResult("discord", False, type(e).__name__)


_SENDERS = {TelegramChannel: send_telegram, SlackChannel: send_slack, DiscordChannel: send_discord}


class Notifier:
    def __init__(self, channels: Sequence, prefix: str = ""):
        self.channels = [c for c in channels if getattr(c, "enabled", True)]
        self.prefix = prefix

    def send(self, text: str, wait: bool = False) -> List[SendResult]:
        """모든 채널로 전송. wait=False면 백그라운드로 보내고 즉시 반환 (빈 목록)."""
        msg = f"{self.prefix}{text}" if self.prefix else text
        if not self.channels:
            log.info("[알림(채널 없음)] %s", msg)
            return []
        if not wait:
            threading.Thread(target=self._send_all, args=(msg,), daemon=True).start()
            return []
        return self._send_all(msg)

    def _send_all(self, msg: str) -> List[SendResult]:
        results = []
        for ch in self.channels:
            sender: Callable = _SENDERS[type(ch)]
            res = sender(ch, msg)
            results.append(res)
            if res.ok:
                log.info("[알림→%s] %s", res.channel, msg)
            else:
                log.warning("[알림 실패→%s] %s (%s)", res.channel, msg, res.detail)
        return results


# 기존 app.core 모듈의 send_message(presetData, txt, repeat) 호출을 이 Notifier로 연결한다.
_current: Optional[Notifier] = None


def set_current(n: Optional[Notifier]) -> None:
    global _current
    _current = n


def get_current() -> Optional[Notifier]:
    return _current
