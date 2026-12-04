"""경로 (F1-①: OS 표준 사용자 데이터 위치).

- ROOT      : 프로그램(저장소) 폴더. uv 프로젝트 위치. 읽기 전용이어도 된다.
- DATA_DIR  : 사용자 데이터. Windows %LOCALAPPDATA%\\get_mt_seat, macOS ~/Library/Application Support/get_mt_seat,
              Linux ~/.local/share/get_mt_seat. 환경변수 GMS_DATA 로 바꿀 수 있다(테스트·휴대용).
  ├ profiles/<이름>.json
  ├ logs/<이름>/run.log, *-crash.txt, *-error.png
  └ chrome/<이름>/        크롬 프로필(로그인 유지)
v1이 쓰던 C:\\user_data\\<이름> 크롬 프로필이 있으면 로그인 상태를 잃지 않도록 그것을 계속 쓴다.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from platformdirs import user_data_dir

APP_NAME = "get_mt_seat"
ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("GMS_DATA") or user_data_dir(APP_NAME, appauthor=False, roaming=False))
PROFILES_DIR = DATA_DIR / "profiles"
LOGS_DIR = DATA_DIR / "logs"
CHROME_DIR = DATA_DIR / "chrome"
SERVER_FILE = DATA_DIR / "server.json"  # 실행 중인 런처 주소 (중복 실행 시 기존 창 열기)
LEGACY_DATA_DIR = ROOT / "data"           # v1 설정 txt 위치
LEGACY_CHROME_DIR = Path("C:/user_data")  # v1 크롬 프로필 위치 (Windows)


def safe_name(name: str) -> str:
    """파일 이름으로 쓸 수 없는 문자를 '_'로 바꾼다."""
    bad = '<>:"/\\|?*'
    out = "".join("_" if (c in bad or ord(c) < 32) else c for c in name).strip(" .")
    return out or "_"


def profile_log_dir(profile: str) -> Path:
    return LOGS_DIR / safe_name(profile)


def chrome_profile_dir(profile: str) -> Path:
    legacy = LEGACY_CHROME_DIR / safe_name(profile)
    if sys.platform == "win32" and legacy.is_dir() and "GMS_DATA" not in os.environ:
        return legacy
    return CHROME_DIR / safe_name(profile)
