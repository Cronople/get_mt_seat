"""프로필 크롬 닫기 (2026-12-07 사용자 요청: 런처에서 실행 세션의 크롬 창을 끌 수 있게).

실행기는 크롬을 detach 로 띄우므로(사용자가 이어서 진행) 실행기가 끝나도 크롬이 남는다. 헤드리스면 보이지도 않는다.
프로필 크롬 폴더(--user-data-dir)가 같은 크롬 본체 프로세스를 찾아 프로세스 트리째 닫는다 →
예매 페이지·예매창(팝업)·헤드리스 창이 함께 꺼진다. 그 크롬을 띄운 chromedriver 도 남아 있으면 닫는다.
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import List

log = logging.getLogger(__name__)
_UDD = re.compile(r'--user-data-dir=(?:"([^"]*)"|(\S+))')
_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _norm(p: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(p.strip().strip('"'))))


def user_data_dir(cmdline: str) -> str | None:
    m = _UDD.search(cmdline or "")
    return (m.group(1) or m.group(2)) if m else None


def _processes() -> List[dict]:
    """[{pid, ppid, name, cmd}] — chrome.exe / chromedriver.exe 만."""
    if sys.platform == "win32":
        ps = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
              "@(Get-CimInstance Win32_Process -Filter \"Name='chrome.exe' or Name='chromedriver.exe'\" | "
              "Select-Object ProcessId,ParentProcessId,Name,CommandLine) | ConvertTo-Json -Compress")
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True,
                             timeout=30, creationflags=_NOWIN).stdout.decode("utf-8", "replace").strip()
        rows = json.loads(out) if out else []
        rows = rows if isinstance(rows, list) else [rows]
        return [{"pid": r["ProcessId"], "ppid": r["ParentProcessId"], "name": (r["Name"] or "").lower(),
                 "cmd": r.get("CommandLine") or ""} for r in rows]
    out = subprocess.run(["ps", "-eo", "pid=,ppid=,args="], capture_output=True, text=True, timeout=30).stdout
    rows = []
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and ("chrome" in parts[2] or "chromedriver" in parts[2]):
            name = "chromedriver" if "chromedriver" in parts[2].split()[0] else "chrome"
            rows.append({"pid": int(parts[0]), "ppid": int(parts[1]), "name": name, "cmd": parts[2]})
    return rows


def find(profile_dir: Path | str) -> List[dict]:
    """그 프로필 폴더로 뜬 크롬 본체(브라우저) 프로세스. 렌더러 등 하위 프로세스(--type=)는 빼고 본체만."""
    want = _norm(str(profile_dir))
    out = []
    for r in _processes():
        if not r["name"].startswith("chrome") or "chromedriver" in r["name"] or "--type=" in r["cmd"]:
            continue
        udd = user_data_dir(r["cmd"])
        if udd and _norm(udd) == want:   # 정확히 같은 폴더만 (이름이 앞부분만 같은 다른 프로필은 건드리지 않음)
            out.append(r)
    return out


def open_profiles(dirs: dict) -> List[str]:
    """{이름: 프로필 폴더} 중 크롬 본체가 떠 있는 이름들 (프로세스 목록은 한 번만 읽음 — 런처가 몇 초마다 부름)."""
    want = {_norm(str(d)): n for n, d in dirs.items()}
    out = []
    for r in _processes():
        if not r["name"].startswith("chrome") or "chromedriver" in r["name"] or "--type=" in r["cmd"]:
            continue
        udd = user_data_dir(r["cmd"])
        n = want.get(_norm(udd)) if udd else None
        if n and n not in out:
            out.append(n)
    return out


def _kill_tree(pid: int) -> None:
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=30,
                       creationflags=_NOWIN)
    else:
        import signal
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass


def _devtools_close(profile_dir: Path | str) -> bool:
    """크롬에 '정상 종료'를 요청한다 (DevTools Browser.close — 사용자가 창을 닫을 때와 같은 종료 과정이라 쿠키 등이 저장된다).
    chromedriver 로 띄운 크롬은 프로필 폴더의 DevToolsActivePort 에 디버깅 포트를 적어 둔다 (헤드리스도 같음)."""
    f = Path(profile_dir) / "DevToolsActivePort"
    try:
        port, path = f.read_text(encoding="utf-8").split()[:2]
        import websocket   # selenium 의존성 (websocket-client)
        ws = websocket.create_connection(f"ws://127.0.0.1:{int(port)}{path}", timeout=3)
        try:
            ws.send(json.dumps({"id": 1, "method": "Browser.close"}))
            ws.recv()
        finally:
            ws.close()
        return True
    except Exception as e:  # noqa: BLE001 — 포트 파일이 없거나 지난 실행의 것이면 다음 방법으로
        log.debug("DevTools 정상 종료 요청 실패: %s", e)
        return False


def close_graceful(profile_dir: Path | str, timeout: float = 10.0) -> tuple:
    """(닫힌 수, 남은 수). 강제 종료 대신 정상 종료 (2026-12-08 사용자 요청: 강제 종료하면 카카오 간편로그인 정보가 저장되지 않음).
    1) DevTools Browser.close  2) 안 되면 창 닫기 요청(taskkill, /F 없음 — 창의 X 와 같음).
    timeout 안에 안 닫히면 남은 수를 돌려준다 → 화면에서 [강제 종료](close) 로."""
    import time
    roots = find(profile_dir)
    if not roots:
        return 0, 0
    drivers = {r["pid"] for r in _processes() if "chromedriver" in r["name"]}
    asked = _devtools_close(profile_dir)
    end = time.monotonic() + timeout
    soft = False
    while time.monotonic() < end:
        time.sleep(0.25)
        if not find(profile_dir):
            break
        if not soft and (not asked or time.monotonic() > end - timeout / 2):
            soft = True
            for r in roots:
                if sys.platform == "win32":
                    subprocess.run(["taskkill", "/PID", str(r["pid"])], capture_output=True, timeout=30,
                                   creationflags=_NOWIN)
                else:
                    import signal
                    try:
                        os.kill(r["pid"], signal.SIGTERM)
                    except OSError:
                        pass
    left = len(find(profile_dir))
    if not left:
        for r in roots:   # 크롬을 띄웠던 chromedriver 는 할 일이 없으니 정리 (프로그램일 뿐 사용자 데이터 없음)
            if r["ppid"] in drivers:
                _kill_tree(r["ppid"])
    log.info("크롬 정상 종료: %s (닫힘 %d, 남음 %d, DevTools %s)", profile_dir, len(roots) - left, left,
             "요청함" if asked else "없음")
    return len(roots) - left, left


def close(profile_dir: Path | str) -> int:
    """강제 종료. 닫은 크롬(본체) 수. 0이면 열린 크롬이 없었다."""
    roots = find(profile_dir)
    if not roots:
        return 0
    drivers = {r["pid"] for r in _processes() if "chromedriver" in r["name"]}
    for r in roots:
        _kill_tree(r["pid"])
        if r["ppid"] in drivers:   # 이 크롬을 띄운 chromedriver 가 남아 있으면 같이
            _kill_tree(r["ppid"])
    log.info("크롬 닫음: %s (%d개)", profile_dir, len(roots))
    return len(roots)
