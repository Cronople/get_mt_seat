"""실행 진입점: `python -m app run <프로필> [-l 1~4]`.

런처(A3-①)가 이 명령을 subprocess로 실행하고 stdout을 화면에 보여 준다.
종료 코드: 0 정상 종료(중지/브라우저 닫힘), 1 오류, 2 설정 오류.
"""
from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading

from . import notify
from .config import ProfileError, ProfileStore
from .diagnostics import install_excepthook, save_screenshot, write_crash_report
from .logging_setup import secret_filter, setup_logging
from .paths import chrome_profile_dir, profile_log_dir

log = logging.getLogger("runner")


def install_stop_signals(stop: threading.Event) -> None:
    """F4-①: 런처의 정상 종료 요청(SIGTERM / Windows CTRL_BREAK)과 Ctrl+C를 받아 stop 을 세운다.
    흐름은 다음 대기 지점에서 Stopped 로 빠져나가며 '중지됨'을 기록한다."""

    def handler(signum, _frame):
        if not stop.is_set():
            log.info("중지 요청을 받았습니다 (%s)", signal.Signals(signum).name)
        stop.set()

    for name in ("SIGTERM", "SIGINT", "SIGBREAK"):
        sig = getattr(signal, name, None)
        if sig is not None:
            try:
                signal.signal(sig, handler)
            except (ValueError, OSError):  # 메인 스레드가 아니거나 지원하지 않는 신호
                pass


def chrome_options(user_data_dir: str, headless: bool = False):
    """제품 크롬 설정 (e2e 하네스도 이것을 그대로 쓴다)."""
    from selenium.webdriver.chrome.options import Options

    opts = Options()
    opts.add_experimental_option("detach", True)  # 실행기가 끝나도 크롬 창은 남김 (사용자가 이어서 진행)
    opts.add_argument("--log-level=3")
    # 창을 뒤로 보내거나 가려도 페이지의 카운트다운·타이머가 느려지지 않게 (크롬은 숨은 창의 타이머를 늦춘다)
    for flag in ("--disable-background-timer-throttling", "--disable-backgrounding-occluded-windows",
                 "--disable-renderer-backgrounding"):
        opts.add_argument(flag)
    opts.add_argument(f"user-data-dir={user_data_dir}")
    if headless:   # 화면 없이 (프로필 고급 '헤드리스로 실행' — 테스트용, 2026-12-07 사용자 요청)
        opts.add_argument("--headless=new")
        opts.add_argument("--window-size=1280,900")
    # 사이트 안내창(alert)은 사용자가 보고 닫는다. 기본값(dismiss and notify)이면 프로그램이 화면을 읽는 순간
    # 안내창이 저절로 닫히고 보조 흐름이 오류로 멈춘다 (2026-12-07 가상 케이스 '오픈 전 클릭')
    opts.set_capability("unhandledPromptBehavior", "ignore")
    # 페이지 본문(DOMContentLoaded)까지만 기다린다. 기본(normal)은 광고·추적 스크립트까지 다 받아야 다음 명령이 돌아
    # 결제 화면 넘어갈 때 98초 멈췄다 (2026-12-08 실측 214232). 요소는 각 단계에서 따로 기다린다
    opts.page_load_strategy = "eager"
    return opts


class ReattachError(RuntimeError):
    """이 프로필 크롬이 열려 있지만 다시 붙을 수 없음."""


def attach_existing(profile_name: str):
    """중지 뒤 남은 이 프로필 크롬에 다시 붙는다 (2026-12-08 사용자 요청 '중지 후 이어서 시작').
    프로그램이 띄운 크롬은 프로필 폴더 DevToolsActivePort 에 디버깅 포트를 남긴다 → debuggerAddress 로 붙으면 창·로그인·예매창이 그대로.
    돌려줌: 드라이버 / None(남은 크롬 없음). 크롬은 있는데 붙을 수 없으면(직접 띄운 크롬 등) ReattachError."""
    import urllib.request

    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options

    from . import chrome_proc

    pdir = chrome_profile_dir(profile_name)
    if not chrome_proc.find(pdir):
        return None
    try:
        port = (pdir / "DevToolsActivePort").read_text(encoding="utf-8").split()[0]
        urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=3).read()   # 포트가 살아 있는지 먼저
    except (OSError, IndexError, ValueError) as e:
        raise ReattachError("이 프로필 크롬이 열려 있지만 다시 연결할 수 없습니다 (프로그램 밖에서 연 크롬일 수 있음) - "
                           "런처 [크롬 닫기] 후 다시 시작하세요") from e
    opts = Options()
    opts.add_experimental_option("debuggerAddress", f"127.0.0.1:{port}")
    opts.set_capability("unhandledPromptBehavior", "ignore")   # chrome_options 와 같게 (안내창은 사용자가 닫음)
    opts.page_load_strategy = "eager"
    return webdriver.Chrome(options=opts)


def build_driver(profile_name: str, headless: bool = False):
    from selenium import webdriver

    # 프로필별 크롬 사용자 폴더로 로그인 상태를 유지한다 (v1의 C:\user_data\<이름> 이 있으면 그것을 계속 사용)
    # F3-①: 설치된 Chrome이 없으면 Selenium Manager가 Chrome for Testing을 내려받아 사용한다
    return webdriver.Chrome(options=chrome_options(str(chrome_profile_dir(profile_name)), headless))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app run", description="예매 보조 실행")
    ap.add_argument("profile")
    ap.add_argument("-l", "--log", type=int, default=2, choices=[1, 2, 3, 4],
                    help="콘솔 로그 레벨 1: 전부 2: 주요 3: 경고 4: 오류 (파일에는 항상 전부)")
    args = ap.parse_args(argv)

    out_dir = profile_log_dir(args.profile)
    log_file = setup_logging(args.log, out_dir, "run")
    install_excepthook(out_dir, log_file)

    try:
        profile = ProfileStore().load(args.profile)
    except ProfileError as e:
        log.error("%s", e)
        return 2
    secret_filter.add(profile.login_pw, *[getattr(c, "bot_token", "") for c in profile.notify],
                      *[getattr(c, "webhook_url", "") for c in profile.notify])

    n = notify.Notifier(profile.active_channels())
    notify.set_current(n)
    log.info("시작: 프로필=%s, 알림 채널=%s, 로그=%s", profile.name,
             ",".join(type(c).__name__.replace("Channel", "") for c in n.channels) or "없음", log_file)

    from .core.assist import AssistFlow, Stopped

    stop = threading.Event()
    install_stop_signals(stop)
    driver = None
    try:
        driver = attach_existing(profile.name)
        resumed = driver is not None
        if resumed:
            log.info("남은 크롬에 다시 연결했습니다 - 지금 화면에서 이어서 진행")
        else:
            driver = build_driver(profile.name, profile.headless)
        if profile.headless and not resumed:
            log.info("헤드리스로 실행 (크롬 창이 보이지 않음 - 고급 설정)")
        if stop.is_set():
            raise Stopped("중지 요청")
        AssistFlow(driver, profile, n, shots_dir=out_dir, stop=stop, resumed=resumed).run()
        return 0
    except ReattachError as e:
        log.error("%s", e)
        n.send(f"[{profile.name}] {e}", wait=True)
        return 1
    except Stopped as e:
        log.info("중지됨: %s (크롬 창은 열린 채로 남습니다)", e)
        return 0
    except KeyboardInterrupt:
        log.info("사용자 중지 (Ctrl+C)")
        return 0
    except Exception as e:
        if stop.is_set():  # 중지 신호로 드라이버가 먼저 끊긴 경우는 오류가 아니다
            log.info("중지됨 (%s)", e.__class__.__name__)
            return 0
        log.error("오류로 보조를 중단합니다: %s", e, exc_info=True)
        shot = save_screenshot(driver, out_dir, "error")
        report = write_crash_report(out_dir, e, log_file)
        log.error("오류 보고서: %s%s", report, f", 스크린샷: {shot}" if shot else "")
        n.send(f"[{profile.name}] 오류로 보조 중단: {e.__class__.__name__} - 브라우저에서 직접 진행하세요", wait=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
