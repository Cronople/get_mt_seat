"""환경 점검 (I1 설치 화면의 백엔드 · `python -m app.setup_env` 콘솔 점검).

OS·CPU 감지 → Python·패키지·uv → 브라우저(Chrome / 없으면 Chrome for Testing) → ChromeDriver → 데이터 폴더.
OCR(fixed6)은 제품 흐름에서 쓰지 않으므로 GPU 감지는 하지 않는다 (2026-12-04 결정).
"""
from __future__ import annotations

import importlib
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional

from .paths import DATA_DIR, ENV_DIR, PROFILES_DIR, ROOT

REQUIRED = ["selenium", "nicegui", "pydantic", "requests", "platformdirs"]
# 설치 확인 (2026-12-08: 다른 PC에서 bidict·numpy 파일 일부가 빠진 채 설치돼 런처·보안문자 표시가 실패) — 실제로 불러와 본다.
# 하위 모듈까지 불러와야 빠진 파일이 드러난다 (numpy 는 numpy._utils, socketio 는 bidict 등)
IMPORT_CHECK = ["selenium.webdriver", "nicegui", "socketio", "bidict", "pydantic", "requests", "platformdirs",
                "numpy", "cv2", "onnxruntime"]
MIN_PY = (3, 10)


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    fix: str = ""


def _ver(mod) -> str:
    return getattr(mod, "__version__", None) or "?"


def linux_distro() -> dict:
    try:
        rows = Path("/etc/os-release").read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    out = {}
    for r in rows:
        if "=" in r:
            k, v = r.split("=", 1)
            out[k] = v.strip().strip('"')
    return out


def os_info() -> dict:
    """설치 화면 상단에 보여 줄 OS 정보와 OS별 안내 키."""
    system = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")
    info = {"system": system, "machine": platform.machine(), "release": platform.release(),
            "label": f"{platform.system()} {platform.release()} ({platform.machine()})"}
    if system == "macos":
        info["label"] = f"macOS {platform.mac_ver()[0]} ({platform.machine()})"
    elif system == "linux":
        d = linux_distro()
        info["distro"] = d.get("ID", "")
        info["distro_like"] = d.get("ID_LIKE", "")
        info["label"] = f"{d.get('PRETTY_NAME', 'Linux')} ({platform.machine()})"
    return info


def chrome_install_hint(info: Optional[dict] = None) -> str:
    info = info or os_info()
    s = info["system"]
    if s == "windows":
        return "https://www.google.com/chrome/ 에서 설치 (설치하지 않으면 Chrome for Testing을 자동으로 받아 사용)"
    if s == "macos":
        return "https://www.google.com/chrome/ 에서 설치, 또는 `brew install --cask google-chrome`"
    ids = f"{info.get('distro', '')} {info.get('distro_like', '')}"
    if any(x in ids for x in ("debian", "ubuntu")):
        return ("wget https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb && "
                "sudo apt install ./google-chrome-stable_current_amd64.deb")
    if any(x in ids for x in ("fedora", "rhel", "centos")):
        return "sudo dnf install https://dl.google.com/linux/direct/google-chrome-stable_current_x86_64.rpm"
    return "https://www.google.com/chrome/ (설치하지 않으면 Chrome for Testing을 자동으로 받아 사용)"


def check_os() -> Check:
    info = os_info()
    ok = info["system"] in ("windows", "macos", "linux")
    note = ""
    if info["system"] == "linux" and info["machine"] not in ("x86_64", "AMD64"):
        note = "Google Chrome은 x86_64 리눅스만 제공됩니다. ARM에서는 Chrome for Testing·Chromium을 확인하세요"
    return Check("운영체제", ok, info["label"], note)


def check_python() -> Check:
    v = sys.version_info
    ok = (v.major, v.minor) >= MIN_PY
    return Check("Python", ok, f"{v.major}.{v.minor}.{v.micro} ({sys.executable})",
                 "" if ok else f"Python {MIN_PY[0]}.{MIN_PY[1]} 이상이 필요합니다. install 스크립트로 설치하세요")


def check_packages() -> List[Check]:
    out = []
    for name in REQUIRED + [n for n in ("numpy", "cv2", "onnxruntime") if n not in REQUIRED]:
        try:
            mod = importlib.import_module(name)
            out.append(Check(f"패키지 {name}", True, _ver(mod)))
        except Exception as e:  # noqa: BLE001 — 빠진 파일 등
            out.append(Check(f"패키지 {name}", False, str(e), "[패키지 업데이트] 버튼(uv sync)을 누르세요. 그래도 같으면 런처를 닫고 "
                                                               "install 스크립트를 다시 실행하세요 (깨진 설치를 캐시 없이 다시 설치)"))
    return out


def find_chrome() -> Optional[Path]:
    cands = []
    if sys.platform == "win32":
        for env in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            base = os.environ.get(env)
            if base:
                cands.append(Path(base) / "Google/Chrome/Application/chrome.exe")
    elif sys.platform == "darwin":
        cands.append(Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"))
    else:
        for n in ("google-chrome", "google-chrome-stable", "chromium"):
            p = shutil.which(n)
            if p:
                cands.append(Path(p))
    return next((p for p in cands if p.exists()), None)


def check_chrome() -> Check:
    p = find_chrome()
    if p and "/snap/" in str(Path(p).resolve()).replace("\\", "/"):
        return Check("Chrome", False, f"{p} (snap 패키지)",
                     "snap 크롬/크로미움은 Selenium과 잘 맞지 않습니다. " + chrome_install_hint())
    if p:
        return Check("Chrome", True, str(p))
    # F3-①: 없어도 실행은 가능 (Selenium Manager가 Chrome for Testing을 받음) → 경고 수준
    return Check("Chrome", True, "설치된 크롬 없음 → 실행 시 Chrome for Testing 자동 사용",
                 "일반 크롬을 원하면: " + chrome_install_hint())


def check_chromedriver(timeout: int = 60) -> Check:
    """selenium-manager로 크롬 드라이버를 찾거나 받는다 (처음 한 번은 다운로드)."""
    try:
        from selenium.webdriver.common.selenium_manager import SeleniumManager
        paths = SeleniumManager().binary_paths(["--browser", "chrome"])
        drv = paths.get("driver_path", "")
        browser = paths.get("browser_path", "")
        detail = drv or "경로 없음"
        if browser and find_chrome() is None:
            detail += f" / 브라우저: {browser}"
        return Check("ChromeDriver", bool(drv), detail,
                     "" if drv else "인터넷 연결을 확인하고 다시 점검하세요")
    except Exception as e:  # selenium-manager는 다양한 예외를 던진다
        return Check("ChromeDriver", False, f"{type(e).__name__}: {e}"[:300],
                     "인터넷 연결·크롬 설치를 확인하고 다시 점검하세요")


def check_profiles_dir() -> Check:
    try:
        from .config.store import ProfileStore
        ProfileStore()  # 처음 만들 때 현재 사용자 전용 권한으로 제한
        probe = PROFILES_DIR / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return Check("데이터 폴더", True, str(DATA_DIR))
    except OSError as e:
        return Check("데이터 폴더", False, str(e), "폴더 권한을 확인하세요")


def find_uv() -> Optional[str]:
    """uv 실행 파일 위치. `uv run` 으로 실행되면 UV 환경변수에 경로가 들어 있다.
    windows_install.bat 이 막 설치한 경우 PATH가 아직 갱신되지 않았을 수 있어 기본 설치 위치도 본다."""
    cands = [os.environ.get("UV"), shutil.which("uv")]
    home = Path.home()
    cands += [str(home / ".local/bin" / n) for n in ("uv.exe", "uv")]
    cands += [str(home / ".cargo/bin" / n) for n in ("uv.exe", "uv")]
    return next((c for c in cands if c and Path(c).is_file()), None)


def check_uv() -> Check:
    p = find_uv()
    if not p:
        return Check("uv", False, "PATH에서 uv를 찾지 못함", "install 스크립트(windows_install.bat / mac_install.command / linux_install.sh)를 실행하면 uv를 설치합니다")
    try:
        r = subprocess.run([p, "--version"], capture_output=True, text=True, timeout=10,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return Check("uv", r.returncode == 0, r.stdout.strip() or r.stderr.strip())
    except (OSError, subprocess.SubprocessError) as e:
        return Check("uv", False, str(e))


def run_all(include_driver: bool = True, progress: Optional[Callable[[Check], None]] = None) -> List[Check]:
    steps: List[Callable[[], object]] = [check_os, check_python, check_packages, check_uv, check_chrome,
                                         check_profiles_dir]
    if include_driver:
        steps.append(check_chromedriver)
    results: List[Check] = []
    for step in steps:
        r = step()
        for c in (r if isinstance(r, list) else [r]):
            results.append(c)
            if progress:
                progress(c)
    return results


def uv_sync_command() -> List[str]:
    """[설치/업데이트] 버튼이 실행할 명령. 런처 실행 중에도 패키지를 갱신할 수 있게 --inexact 사용."""
    return [find_uv() or "uv", "sync", "--inexact", "--project", str(ENV_DIR)]


def check_imports(names=IMPORT_CHECK) -> List[str]:
    """설치된 패키지를 실제로 불러와 본다. 실패한 '모듈: 오류' 목록 (비었으면 정상)."""
    bad = []
    for name in names:
        try:
            importlib.import_module(name)
        except Exception as e:  # noqa: BLE001 — 빠진 파일·DLL 등 무엇이든 '깨진 설치'
            bad.append(f"{name}: {e.__class__.__name__}: {e}")
    return bad


if __name__ == "__main__" and sys.argv[1:] == ["--imports"]:   # 설치 스크립트가 부름: 깨졌으면 종료 코드 1
    broken = check_imports()
    for b in broken:
        print("[깨짐] " + b)
    print("설치 확인: " + ("정상" if not broken else f"{len(broken)}개 패키지를 불러오지 못함"))
    sys.exit(1 if broken else 0)

if __name__ == "__main__":
    bad = 0
    for c in run_all(progress=lambda c: print(("[OK]  " if c.ok else "[실패]") + f" {c.name}: {c.detail}"
                                               + (f"\n       → {c.fix}" if c.fix else ""))):
        bad += not c.ok
    sys.exit(1 if bad else 0)
