"""로그 설정 (D1-①): 표준 logging + 콘솔 + 프로필별 회전 파일 로그.

기존 `-l 1~4` 레벨은 그대로 받아 DEBUG/INFO/WARNING/ERROR로 대응시킨다.
런처는 실행기의 stdout을 그대로 보여 주므로 콘솔 형식은 한 줄 한 기록으로 둔다.
"""
from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional

LEGACY_LEVELS = {1: logging.DEBUG, 2: logging.INFO, 3: logging.WARNING, 4: logging.ERROR}
FMT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
CONSOLE_FMT = "%(asctime)s [%(levelname)s] %(message)s"


class _SecretFilter(logging.Filter):
    """로그 문자열에서 등록된 비밀값(비밀번호·토큰 등)을 가린다."""

    def __init__(self):
        super().__init__()
        self.secrets: list[str] = []

    def add(self, *values: str) -> None:
        for v in values:
            if v and len(v) >= 4 and v not in self.secrets:
                self.secrets.append(v)

    def filter(self, record: logging.LogRecord) -> bool:
        if self.secrets:
            msg = record.getMessage()
            masked = msg
            for s in self.secrets:
                masked = masked.replace(s, "****")
            if masked != msg:
                record.msg, record.args = masked, None
        return True


secret_filter = _SecretFilter()


def setup_logging(level: int = 2, log_dir: Optional[Path] = None, name: str = "run") -> Optional[Path]:
    """level: 기존 1~4 값. log_dir이 있으면 <log_dir>/<name>.log 회전 파일(1MB×5)을 남긴다."""
    root = logging.getLogger()
    for h in list(root.handlers):
        root.removeHandler(h)
    root.setLevel(logging.DEBUG)

    console = logging.StreamHandler(sys.stdout)
    console.setLevel(LEGACY_LEVELS.get(level, logging.INFO))
    console.setFormatter(logging.Formatter(CONSOLE_FMT, "%H:%M:%S"))
    console.addFilter(secret_filter)
    root.addHandler(console)

    log_path = None
    if log_dir is not None:
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / f"{name}.log"
        fh = RotatingFileHandler(log_path, maxBytes=1_000_000, backupCount=5, encoding="utf-8")
        fh.setLevel(logging.DEBUG)  # 파일에는 항상 전부 남긴다
        fh.setFormatter(logging.Formatter(FMT))
        fh.addFilter(secret_filter)
        root.addHandler(fh)

    # 외부 라이브러리 소음 줄이기
    for noisy in ("urllib3", "selenium", "WDM"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    return log_path
