"""프로필 저장소: profiles/<이름>.json (B1-①).

- 쓰기는 임시 파일에 쓴 뒤 교체해, 저장 도중 꺼져도 파일이 깨지지 않게 한다.
- B3-④: 민감정보는 평문이므로 profiles/ 폴더 권한을 현재 사용자 전용으로 제한한다 (Windows: icacls).
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import List

from pydantic import ValidationError

from ..paths import PROFILES_DIR, safe_name
from .model import Profile

log = logging.getLogger(__name__)


class ProfileError(Exception):
    """프로필을 읽거나 쓸 수 없을 때. 메시지는 사용자에게 그대로 보여 줄 수 있는 문장이다."""


def format_validation_error(e: ValidationError) -> str:
    lines = []
    for err in e.errors():
        loc = ".".join(str(p) for p in err.get("loc", ()) if p != "__root__")
        msg = err.get("msg", "").removeprefix("Value error, ")
        lines.append(f"{loc}: {msg}" if loc else msg)
    return "\n".join(lines)


def restrict_to_current_user(path: Path) -> bool:
    """폴더를 현재 사용자만 접근하게 한다. 실패해도 동작은 계속한다 (경고만)."""
    try:
        if sys.platform == "win32":
            user = os.environ.get("USERNAME")
            if not user:
                return False
            r = subprocess.run(
                ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:(OI)(CI)F"],
                capture_output=True, text=True, timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if r.returncode != 0:
                log.warning("profiles 폴더 권한 제한 실패: %s", (r.stdout + r.stderr).strip())
                return False
        else:
            os.chmod(path, 0o700)
        return True
    except (OSError, subprocess.SubprocessError) as e:
        log.warning("profiles 폴더 권한 제한 실패: %s", e)
        return False


class ProfileStore:
    def __init__(self, root: Path = PROFILES_DIR, restrict: bool = True):
        self.root = Path(root)
        created = not self.root.exists()
        self.root.mkdir(parents=True, exist_ok=True)
        if created and restrict:
            restrict_to_current_user(self.root)

    def path_for(self, name: str) -> Path:
        return self.root / f"{safe_name(name)}.json"

    def names(self) -> List[str]:
        return sorted(p.stem for p in self.root.glob("*.json"))

    def exists(self, name: str) -> bool:
        return self.path_for(name).exists()

    def load(self, name: str) -> Profile:
        path = self.path_for(name)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise ProfileError(f"프로필 '{name}'이(가) 없습니다 ({path})") from None
        except (OSError, json.JSONDecodeError) as e:
            raise ProfileError(f"프로필 파일을 읽을 수 없습니다: {path}\n{e}") from e
        try:
            return Profile.model_validate(raw)
        except ValidationError as e:
            raise ProfileError(f"프로필 '{name}' 내용이 올바르지 않습니다:\n{format_validation_error(e)}") from e

    def save(self, profile: Profile) -> Path:
        path = self.path_for(profile.name)
        data = profile.model_dump_json(indent=2)
        fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=self.root)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(data)
            os.replace(tmp, path)
        except OSError as e:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise ProfileError(f"프로필을 저장할 수 없습니다: {path}\n{e}") from e
        log.info("프로필 저장: %s", path)
        return path

    def delete(self, name: str) -> None:
        try:
            self.path_for(name).unlink()
        except FileNotFoundError:
            pass
        except OSError as e:
            raise ProfileError(f"프로필을 삭제할 수 없습니다: {e}") from e

    def duplicate(self, name: str, new_name: str) -> Profile:
        if self.exists(new_name):
            raise ProfileError(f"'{new_name}' 프로필이 이미 있습니다")
        p = self.load(name).model_copy(update={"name": new_name})
        p = Profile.model_validate(p.model_dump())  # 새 이름 검증
        self.save(p)
        return p

    def rename(self, name: str, new_name: str) -> Profile:
        p = self.duplicate(name, new_name)
        self.delete(name)
        return p
