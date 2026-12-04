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


def build_driver(profile_name: str):
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options

    opts = Options()
    opts.add_experimental_option("detach", True)  # 실행기가 끝나도 크롬 창은 남김 (사용자가 이어서 진행)
    opts.add_argument("--log-level=3")
    # 프로필별 크롬 사용자 폴더로 로그인 상태를 유지한다 (v1의 C:\user_data\<이름> 이 있으면 그것을 계속 사용)
    opts.add_argument(f"user-data-dir={chrome_profile_dir(profile_name)}")
    # F3-①: 설치된 Chrome이 없으면 Selenium Manager가 Chrome for Testing을 내려받아 사용한다
    return webdriver.Chrome(options=opts)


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
        driver = build_driver(profile.name)
        if stop.is_set():
            raise Stopped("중지 요청")
        AssistFlow(driver, profile, n, shots_dir=out_dir, stop=stop).run()
        return 0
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
