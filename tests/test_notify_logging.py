import logging

import pytest
import requests

from app import notify
from app.config import TelegramChannel
from app.config.model import DiscordChannel, SlackChannel
from app.logging_setup import secret_filter, setup_logging

TOKEN = "123456789:AAbbccddeeffgghhiijjkkllmmnnoopp"


class Resp:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self.ok = status < 400
        self._body = body if body is not None else {"ok": True}
        self.headers = {"content-type": "application/json"}
        self.text = str(self._body)

    def json(self):
        return self._body


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(notify.time, "sleep", lambda s: None)


def test_telegram_posts_form_encoded(monkeypatch):
    calls = []
    monkeypatch.setattr(notify.requests, "post", lambda url, **kw: calls.append((url, kw)) or Resp())
    res = notify.Notifier([TelegramChannel(bot_token=TOKEN, chat_id="-100")]).send("A&B #1 좌석", wait=True)
    assert res[0].ok
    url, kw = calls[0]
    assert url.endswith("/sendMessage") and kw["data"] == {"chat_id": "-100", "text": "A&B #1 좌석"}
    assert kw["timeout"] == notify.TIMEOUT


def test_retry_then_fail_does_not_raise_and_hides_token(monkeypatch):
    n = {"c": 0}

    def post(url, **kw):
        n["c"] += 1
        raise requests.ConnectionError(f"failed {url}")

    monkeypatch.setattr(notify.requests, "post", post)
    res = notify.Notifier([TelegramChannel(bot_token=TOKEN, chat_id="1")]).send("x", wait=True)
    assert n["c"] == notify.RETRIES + 1
    assert not res[0].ok and TOKEN not in res[0].detail


def test_retry_on_5xx_then_success(monkeypatch):
    seq = iter([Resp(502), Resp(200)])
    monkeypatch.setattr(notify.requests, "post", lambda url, **kw: next(seq))
    assert notify.Notifier([SlackChannel(webhook_url="https://hooks.slack.com/x")]).send("x", wait=True)[0].ok


def test_multiple_channels_and_disabled(monkeypatch):
    urls = []
    monkeypatch.setattr(notify.requests, "post", lambda url, **kw: urls.append(url) or Resp())
    chans = [SlackChannel(webhook_url="https://hooks.slack.com/a"),
             DiscordChannel(webhook_url="https://discord.com/api/webhooks/1/x"),
             TelegramChannel(enabled=False, bot_token=TOKEN, chat_id="1")]
    res = notify.Notifier(chans).send("hi", wait=True)
    assert [r.channel for r in res] == ["slack", "discord"] and len(urls) == 2


def test_core_send_message_routes_to_notifier(monkeypatch):
    from app.core.essentialDef import send_message
    sent = []
    n = notify.Notifier([])
    monkeypatch.setattr(n, "send", lambda t, wait=False: sent.append(t))
    notify.set_current(n)
    try:
        send_message({}, "로그인 오류", repeat=2)
    finally:
        notify.set_current(None)
    assert sent == ["로그인 오류", "로그인 오류"]


def test_file_log_masks_secrets_and_printL_levels(tmp_path):
    from app.core.essentialDef import printL
    path = setup_logging(3, tmp_path, "run")  # 콘솔은 WARNING 이상, 파일은 전부
    secret_filter.add("supersecretpw")
    logging.getLogger("x").info("login with supersecretpw")
    printL(2, "debug-level", 1)
    printL(2, "fatal-level", 4)
    for h in logging.getLogger().handlers:
        h.flush()
    text = path.read_text(encoding="utf-8")
    assert "supersecretpw" not in text and "login with ****" in text
    assert "[DEBUG] core: debug-level" in text and "[ERROR] core: fatal-level" in text
