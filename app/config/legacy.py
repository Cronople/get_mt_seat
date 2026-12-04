"""기존 data/<프로필>_data.txt + _sector.txt → Profile 변환 (B2-① 마이그레이션).

기존 파싱 규칙(app/core/preset.py)과 같은 방식으로 읽는다: `key: value` 줄, 구역 파일은 `등급|유형|방향|구역명`.
보조 모드에서 쓰지 않는 값은 Profile.legacy에 원문 그대로 보존한다.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Dict, List, Tuple

from .model import Profile, TelegramChannel
from .store import ProfileStore

log = logging.getLogger(__name__)

_LEGACY_ONLY = ("headlessCheck", "repeat", "alreadySeletedSeatLimit", "device",
                "payment", "bank", "phonenum", "birth")


def _read_kv(path: Path) -> Dict[str, str]:
    cfg: Dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and ":" in line:
            k, v = line.split(":", 1)
            cfg[k.strip()] = v.strip()
    return cfg


def _read_sectors(path: Path) -> List[dict]:
    items = []
    if not path.exists():
        return items
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        parts = line.strip().split("|")
        if len(parts) != 4:
            log.warning("%s:%d 구역 줄 형식이 아니어서 건너뜀: %r", path.name, n, line)
            continue
        grade, area, direction, text = parts
        items.append({"gradeData": grade, "sectorType": area, "directionData": direction, "textData": text})
    return items


def load_legacy_profile(data_dir: Path, profile: str) -> Profile:
    data_dir = Path(data_dir)
    cfg = _read_kv(data_dir / f"{profile}_data.txt")
    sectors = _read_sectors(data_dir / f"{profile}_sector.txt")

    date = cfg.get("date", "")
    notify = []
    if cfg.get("telegramBot"):
        notify.append(TelegramChannel(bot_token=cfg["telegramBot"], chat_id=cfg.get("telegramChannel", "")))

    legacy = {k: cfg.get(k, "") for k in _LEGACY_ONLY}
    legacy["sectorList"] = sectors

    login = cfg.get("loginMethod", "") or "멜론"
    return Profile(
        name=cfg.get("profile") or profile,
        login_method=login if login in ("멜론", "카카오") else "멜론",
        login_id=cfg.get("id", ""),
        login_pw=cfg.get("pw", ""),
        site=cfg.get("site", ""),
        date_index=int(date) if date.strip().isdigit() else None,
        notify=notify,
        legacy=legacy,
    )


def migrate_legacy_dir(data_dir: Path, store: ProfileStore, overwrite: bool = False) -> Tuple[List[str], List[str]]:
    """data_dir 안의 모든 *_data.txt를 변환해 저장. (변환된 이름, 실패 메시지) 반환."""
    done, failed = [], []
    for f in sorted(Path(data_dir).glob("*_data.txt")):
        name = f.name[: -len("_data.txt")]
        try:
            p = load_legacy_profile(f.parent, name)
            if store.exists(p.name) and not overwrite:
                failed.append(f"{name}: 같은 이름의 프로필이 이미 있어 건너뜀")
                continue
            store.save(p)
            done.append(p.name)
        except Exception as e:  # 한 파일 실패가 전체 변환을 막지 않게 한다
            log.warning("기존 프로필 변환 실패 %s", f, exc_info=True)
            failed.append(f"{name}: {e}")
    return done, failed
