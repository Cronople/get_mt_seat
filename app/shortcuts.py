"""바탕화면·앱 메뉴 바로가기 만들기 (I1 설치 화면에서 사용).

- Windows : 바탕화면에 .lnk (대상: windows_run.bat)
- macOS   : ~/Applications/get_mt_seat.app (실행 스크립트를 감싼 최소 앱 번들)
- Linux   : ~/.local/share/applications/get_mt_seat.desktop (+ 바탕화면 폴더가 있으면 복사)
"""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

from .paths import APP_NAME, DATA_DIR, ROOT

TITLE = "get_mt_seat 예매 보조"
ASSETS = ROOT / "app" / "assets"
ICON = {"win32": ASSETS / "icon.ico", "darwin": ASSETS / "icon.icns", "linux": ASSETS / "icon.png"}


def _uv() -> str:
    from .setup_env import find_uv
    return find_uv() or "uv"


def launch_shell_command(root: Path = ROOT) -> str:
    """POSIX 바로가기가 실행할 명령."""
    return f"cd {shlex.quote(str(root))} && exec {shlex.quote(_uv())} run --project environments python -m app"


def mac_bundle_files(root: Path = ROOT) -> dict:
    info = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>{TITLE}</string>
  <key>CFBundleIdentifier</key><string>local.{APP_NAME}</string>
  <key>CFBundleExecutable</key><string>{APP_NAME}</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleVersion</key><string>2</string>
  <key>CFBundleIconFile</key><string>icon</string>
</dict></plist>
"""
    return {"Contents/Info.plist": info, f"Contents/MacOS/{APP_NAME}": launch_script(root)}


def launch_script(root: Path = ROOT) -> str:
    return f"#!/bin/sh\n{launch_shell_command(root)}\n"


def _desktop_quote(path: str) -> str:
    """freedesktop Desktop Entry 규격의 Exec 인용: 큰따옴표만 인정하고 \\ " ` $ 를 이스케이프한다."""
    for ch in ("\\", '"', "`", "$"):
        path = path.replace(ch, "\\" + ch)
    return f'"{path}"'


def linux_desktop_entry(script_path: Path, icon: Optional[Path] = None) -> str:
    return (
        "[Desktop Entry]\nType=Application\n"
        f"Name={TITLE}\nComment=멜론티켓 예매 보조 (접속·오픈 감지·알림)\n"
        f"Exec={_desktop_quote(str(script_path))}\n"
        + (f"Icon={icon}\n" if icon else "")
        + "Terminal=false\nCategories=Utility;\n"
    )


def _platform() -> str:
    return "win32" if sys.platform == "win32" else "darwin" if sys.platform == "darwin" else "linux"


def expected_paths(target_dir: Optional[Path] = None) -> List[Path]:
    """현재 OS에서 create()가 만드는 바로가기 위치 (있는지 확인용)."""
    plat = _platform()
    if plat == "win32":
        desk = target_dir or windows_desktop_dir()
        return [Path(desk) / f"{TITLE}.lnk"] if desk else []
    if plat == "darwin":
        return [Path(target_dir or (Path.home() / "Applications")) / f"{APP_NAME}.app"]
    return [Path(target_dir or (Path.home() / ".local/share/applications")) / f"{APP_NAME}.desktop"]


def existing(target_dir: Optional[Path] = None) -> List[Path]:
    return [p for p in expected_paths(target_dir) if p.exists()]


def stale(paths: List[Path]) -> List[Path]:
    """대상 파일이 없는 Windows 바로가기 (2026-12-08: run.bat → windows_run.bat 로 이름이 바뀌어 예전 바로가기가 깨짐)."""
    out = []
    for p in paths:
        if sys.platform != "win32" or p.suffix != ".lnk":
            continue
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-Command",
                                f"(New-Object -ComObject WScript.Shell).CreateShortcut('{str(p).replace(chr(39), chr(39) * 2)}').TargetPath"],
                               capture_output=True, text=True, timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            t = r.stdout.strip()
            if t and not Path(t).exists():
                out.append(p)
        except (OSError, subprocess.SubprocessError):
            pass
    return out


def windows_desktop_dir() -> Optional[Path]:
    """OneDrive로 옮겨진 바탕화면도 찾도록 셸에 묻는다."""
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
                           capture_output=True, text=True, timeout=15,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        p = r.stdout.strip()
        return Path(p) if p else None
    except (OSError, subprocess.SubprocessError):
        return None


def create(target_dir: Optional[Path] = None, root: Path = ROOT) -> List[Path]:
    """현재 OS에 맞는 바로가기를 만들고 만든 경로 목록을 돌려준다. 실패하면 OSError/RuntimeError."""
    made: List[Path] = []
    if sys.platform == "win32":
        desk = target_dir or windows_desktop_dir()
        if not desk:
            raise RuntimeError("바탕화면 위치를 찾지 못했습니다")
        lnk = Path(desk) / f"{TITLE}.lnk"
        ps = (
            "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:GMS_LNK);"
            "$s.TargetPath=$env:GMS_TARGET;$s.WorkingDirectory=$env:GMS_WD;"
            "$s.WindowStyle=7;$s.Description='get_mt_seat';"
            "if ($env:GMS_ICON) { $s.IconLocation=$env:GMS_ICON + ',0' };$s.Save()"
        )
        icon = ICON["win32"]
        env = {**os.environ, "GMS_LNK": str(lnk), "GMS_TARGET": str(root / "windows_run.bat"), "GMS_WD": str(root),
               "GMS_ICON": str(icon) if icon.exists() else ""}
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], env=env, capture_output=True,
                           text=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode != 0 or not lnk.exists():
            raise RuntimeError(f"바로가기 생성 실패: {(r.stderr or r.stdout).strip()[:300]}")
        made.append(lnk)
    elif sys.platform == "darwin":
        apps = target_dir or (Path.home() / "Applications")
        bundle = Path(apps) / f"{APP_NAME}.app"
        if bundle.exists():
            shutil.rmtree(bundle)
        for rel, text in mac_bundle_files(root).items():
            p = bundle / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        (bundle / f"Contents/MacOS/{APP_NAME}").chmod(0o755)
        if ICON["darwin"].exists():
            (bundle / "Contents/Resources").mkdir(parents=True, exist_ok=True)
            shutil.copy2(ICON["darwin"], bundle / "Contents/Resources/icon.icns")
        made.append(bundle)
    else:
        apps = Path(target_dir or (Path.home() / ".local/share/applications"))
        apps.mkdir(parents=True, exist_ok=True)
        script = (Path(target_dir) if target_dir else DATA_DIR) / "launch.sh"
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text(launch_script(root), encoding="utf-8")
        script.chmod(0o755)
        entry = apps / f"{APP_NAME}.desktop"
        entry.write_text(linux_desktop_entry(script, ICON["linux"] if ICON["linux"].exists() else None),
                         encoding="utf-8")
        entry.chmod(0o755)
        made.append(entry)
        desk = Path.home() / "Desktop"
        if target_dir is None and desk.is_dir():
            copy = desk / entry.name
            shutil.copy2(entry, copy)
            copy.chmod(0o755)
            try:  # GNOME에서 "신뢰함" 표시 (없으면 무시)
                subprocess.run(["gio", "set", str(copy), "metadata::trusted", "true"], capture_output=True, timeout=10)
            except (OSError, subprocess.SubprocessError):
                pass
            made.append(copy)
    return made
