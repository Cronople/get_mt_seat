"""크래시 보존·진단 (D3-②): traceback 파일 + 브라우저 스크린샷.

파일 이름은 YYYYMMDD-HHMMSS 형식 (기존 time.ctime() 이름은 ':' 때문에 Windows에서 저장 실패).
"""
from __future__ import annotations

import logging
import sys
import threading
import traceback
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

log = logging.getLogger(__name__)


def stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def save_screenshot(driver, out_dir: Path, tag: str = "error") -> Optional[Path]:
    """드라이버 화면을 저장. 드라이버가 이미 죽었으면 None (그 사실만 기록)."""
    if driver is None:
        return None
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"{stamp()}-{tag}.png"
        if driver.save_screenshot(str(path)):
            log.info("스크린샷 저장: %s", path)
            return path
        log.warning("스크린샷 저장 실패 (드라이버가 False 반환)")
    except Exception as e:  # 진단 실패가 원래 오류를 덮으면 안 된다
        log.warning("스크린샷 저장 실패: %s", e)
    return None


def write_crash_report(out_dir: Path, exc: BaseException, log_file: Optional[Path] = None,
                       tail_lines: int = 200) -> Optional[Path]:
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"{stamp()}-crash.txt"
        parts = ["".join(traceback.format_exception(type(exc), exc, exc.__traceback__))]
        if log_file and log_file.exists():
            lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()[-tail_lines:]
            parts.append(f"\n----- 마지막 로그 {len(lines)}줄 ({log_file.name}) -----\n" + "\n".join(lines))
        path.write_text("\n".join(parts), encoding="utf-8")
        return path
    except OSError as e:
        log.error("크래시 보고서 저장 실패: %s", e)
        return None


def install_excepthook(out_dir: Path, log_file: Optional[Path] = None,
                       on_crash: Optional[Callable[[BaseException, Optional[Path]], None]] = None) -> None:
    """처리되지 않은 예외(메인·스레드)를 기록하고 보고서를 남긴다."""

    def handle(exc_type, exc, tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        exc = exc.with_traceback(tb)
        log.critical("처리되지 않은 오류", exc_info=(exc_type, exc, tb))
        report = write_crash_report(out_dir, exc, log_file)
        if report:
            log.critical("오류 보고서: %s", report)
        if on_crash:
            try:
                on_crash(exc, report)
            except Exception:
                log.exception("on_crash 처리 중 오류")

    sys.excepthook = handle
    threading.excepthook = lambda a: handle(a.exc_type, a.exc_value, a.exc_traceback)
