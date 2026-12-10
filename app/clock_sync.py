"""PC 시계를 멜론 서버 시간에 맞춘다 (2026-12-08 사용자 요청 '서버 시간에 맞추기 - 관리자 권한').

- 차이 측정: 멜론 응답의 Date 헤더(1초 단위)를 여러 번 받아 범위를 좁힌다 (core.assist.server_offset 그대로).
- 맞추기: Windows SetSystemTime. 시스템 시간 변경은 관리자 권한이 필요하므로, 런처가 관리자가 아니면 이 파일을
  관리자 권한으로 한 번 실행한다 (Windows 사용자 계정 컨트롤 확인창이 뜬다 → [예]). 넘기는 값은 '얼마나 옮길지'(초)라
  확인창을 늦게 눌러도 결과가 같다.
- PC 시계를 서버보다 빠르게 두지 않는다 (2026-12-07 사용자 실험: 빠르면 오픈 전 '올바른 접근이 아닙니다'). 가운데 값으로 맞춘다.
- Windows 자동 시간 동기화가 나중에 다시 바꿀 수 있다 → 실행 전에 [확인]으로 차이를 다시 본다.

관리자 쪽 실행:  python -m app.clock_sync --shift <초>   (PC 시계를 <초>만큼 앞당김(+)/늦춤(-))

상시 맞추기 (2026-12-08 사용자 요청 '상시 서버 시간 맞추기 or 수동 토글, 상시는 켜자마자 n분에 한 번'):
- 설정: 데이터 폴더 app_settings.json {clock_auto, clock_interval_min}. 상시면 런처가 켜질 때 '시계 도우미'를 띄운다.
- 시계 도우미: python -m app.clock_sync --agent --data <데이터 폴더> --parent <런처 PID>
  간격마다 측정 → 어긋나면(NEAR_SEC 이상) 맞춤 → 다시 측정 → clock_state.json 에 기록. 런처가 관리자가 아니면 도우미를
  관리자 권한으로 한 번만 띄운다 (확인창은 켤 때 1번 — 간격마다 뜨지 않게). 상시를 끄거나 런처가 끝나면 도우미도 끝난다.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import logging
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger(__name__)
MELON_URL = "https://ticket.melon.com/main/index.htm"
SAMPLES = 8          # 측정 횟수 (약 1.1초 간격 → 8~9초)
NEAR_SEC = 0.05      # 이보다 가까우면 바꾸지 않음
ROOT = Path(__file__).resolve().parents[1]


def measure(url: str = MELON_URL, n: int = SAMPLES) -> dict:
    """{'offset': PC-서버 초(가운데 값), 'lo', 'hi'} — +면 PC가 빠름."""
    from .core.assist import server_offset
    lo, hi = server_offset(url, n)
    return {"offset": (lo + hi) / 2, "lo": lo, "hi": hi}


def describe(offset: float) -> str:
    if abs(offset) < NEAR_SEC:
        return "서버와 거의 같음"
    return f"PC가 서버보다 {abs(offset):.2f}초 {'빠름' if offset > 0 else '느림'}"


def is_admin() -> bool:
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


class _SYSTEMTIME(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint16) for n in ("wYear", "wMonth", "wDayOfWeek", "wDay", "wHour", "wMinute",
                                                "wSecond", "wMilliseconds")]


def shift_clock(sec: float) -> None:
    """PC 시계를 sec 초만큼 옮긴다 (관리자 권한 필요). 실패하면 OSError."""
    t = datetime.fromtimestamp(time.time() + sec, tz=timezone.utc)
    st = _SYSTEMTIME(t.year, t.month, (t.isoweekday() % 7), t.day, t.hour, t.minute, t.second, t.microsecond // 1000)
    if not ctypes.windll.kernel32.SetSystemTime(ctypes.byref(st)):
        raise OSError(ctypes.GetLastError(), "SetSystemTime 실패 (관리자 권한 필요)")


class _SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint32), ("fMask", ctypes.c_ulong), ("hwnd", ctypes.c_void_p),
                ("lpVerb", ctypes.c_wchar_p), ("lpFile", ctypes.c_wchar_p), ("lpParameters", ctypes.c_wchar_p),
                ("lpDirectory", ctypes.c_wchar_p), ("nShow", ctypes.c_int), ("hInstApp", ctypes.c_void_p),
                ("lpIDList", ctypes.c_void_p), ("lpClass", ctypes.c_wchar_p), ("hkeyClass", ctypes.c_void_p),
                ("dwHotKey", ctypes.c_uint32), ("hIcon", ctypes.c_void_p), ("hProcess", ctypes.c_void_p)]


def shift_elevated(sec: float, timeout: float = 120.0) -> str:
    """관리자 권한으로 shift_clock 실행 (사용자 계정 컨트롤 확인창). 'ok' / 'cancelled' / 'failed:<코드>'."""
    info = _SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x40   # SEE_MASK_NOCLOSEPROCESS
    info.lpVerb = "runas"
    info.lpFile = sys.executable
    info.lpParameters = f'-m app.clock_sync --shift {sec:.4f}'
    info.lpDirectory = str(ROOT)
    info.nShow = 0      # 창 숨김
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info)):
        err = ctypes.GetLastError()
        return "cancelled" if err == 1223 else f"failed:{err}"   # 1223: 사용자가 [아니요]
    k32 = ctypes.windll.kernel32
    k32.WaitForSingleObject(ctypes.c_void_p(info.hProcess), int(timeout * 1000))
    code = ctypes.c_ulong(1)
    k32.GetExitCodeProcess(ctypes.c_void_p(info.hProcess), ctypes.byref(code))
    k32.CloseHandle(ctypes.c_void_p(info.hProcess))
    return "ok" if code.value == 0 else f"failed:{code.value}"


def sync(url: str = MELON_URL, measure_fn=measure, shift_fn=None) -> dict:
    """측정 → 차이가 있으면 맞춤 → 다시 측정. {'before', 'after', 'result'}.
    result: 'near'(이미 가까움) / 'ok' / 'cancelled' / 'failed:…' / 'unsupported'."""
    before = measure_fn(url)
    out = {"before": before, "after": None, "result": "near"}
    if abs(before["offset"]) < NEAR_SEC:
        return out
    if sys.platform != "win32" and shift_fn is None:
        out["result"] = "unsupported"
        return out
    sec = -before["offset"]   # PC-서버가 +면 PC를 그만큼 늦춘다
    if shift_fn is not None:
        out["result"] = shift_fn(sec)
    elif is_admin():
        try:
            shift_clock(sec)
            out["result"] = "ok"
        except OSError as e:
            out["result"] = f"failed:{e.args[0]}"
    else:
        out["result"] = shift_elevated(sec)
    log.info("서버 시간에 맞추기: %s → %s", describe(before["offset"]), out["result"])
    if out["result"] == "ok":
        out["after"] = measure_fn(url)
        log.info("맞춘 뒤: %s (범위 %+.2f~%+.2f)", describe(out["after"]["offset"]), out["after"]["lo"], out["after"]["hi"])
    return out


# ---------------------------------------------------------------- 상시 맞추기
INTERVAL_DEFAULT = 10      # 분
INTERVAL_RANGE = (1, 180)
SETTINGS_FILE = "app_settings.json"
STATE_FILE = "clock_state.json"


def load_settings(data_dir) -> dict:
    """{'clock_auto': bool, 'clock_interval_min': int} (없거나 깨졌으면 기본: 수동, 10분)."""
    d = {}
    try:
        d = json.loads((Path(data_dir) / SETTINGS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    try:
        iv = int(d.get("clock_interval_min", INTERVAL_DEFAULT))
    except (TypeError, ValueError):
        iv = INTERVAL_DEFAULT
    return {**d, "clock_auto": bool(d.get("clock_auto", False)),
            "clock_interval_min": max(INTERVAL_RANGE[0], min(INTERVAL_RANGE[1], iv))}


def save_settings(data_dir, **kw) -> dict:
    s = {**load_settings(data_dir), **kw}
    p = Path(data_dir) / SETTINGS_FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)
    return s


def read_state(data_dir) -> dict:
    try:
        return json.loads((Path(data_dir) / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_state(data_dir, st: dict) -> None:
    p = Path(data_dir) / STATE_FILE
    tmp = p.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)


def pid_alive(pid) -> bool:
    if not pid:
        return False
    if sys.platform == "win32":
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x00100000 | 0x1000, False, int(pid))   # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            return k32.WaitForSingleObject(ctypes.c_void_p(h), 0) == 0x102   # WAIT_TIMEOUT = 아직 살아 있음
        finally:
            k32.CloseHandle(ctypes.c_void_p(h))
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def agent_running(data_dir) -> bool:
    return pid_alive(read_state(data_dir).get("agent_pid"))


def agent_loop(data_dir, parent_pid, url: str = MELON_URL, measure_fn=measure, shift_fn=shift_clock,
               sleep=time.sleep, now=time.time, poll: float = 2.0, max_rounds=None, dry_run: bool = False) -> int:
    """시계 도우미 본체. 상시가 꺼지거나 런처(parent_pid)가 끝나면 0. max_rounds: 시험용(측정 횟수)."""
    st = {"agent_pid": os.getpid(), "admin": is_admin(), "started": now(), "checks": 0}
    _write_state(data_dir, st)
    rounds = 0

    def keep() -> bool:
        return load_settings(data_dir)["clock_auto"] and (parent_pid is None or pid_alive(parent_pid))

    while keep():
        st.update(checking=True)
        _write_state(data_dir, st)
        try:
            before = measure_fn(url)
            res, after = "near", None
            if abs(before["offset"]) >= NEAR_SEC and dry_run:
                res = "dry-run"   # 시험 모드: 바꿀 차이는 있지만 바꾸지 않음
            elif abs(before["offset"]) >= NEAR_SEC:
                try:
                    shift_fn(-before["offset"])
                    res = "ok"
                    after = measure_fn(url)
                except OSError as e:
                    res = f"failed:{e.args[0] if e.args else e}"
            st.update(last=now(), before=before, after=after, result=res, error=None)
        except Exception as e:  # noqa: BLE001 — 인터넷 끊김 등: 다음 간격에 다시
            st.update(last=now(), result="error", error=f"{e.__class__.__name__}")
        st["checks"] += 1
        rounds += 1
        interval = load_settings(data_dir)["clock_interval_min"] * 60
        st.update(checking=False, next=st["last"] + interval, interval_min=interval // 60)
        _write_state(data_dir, st)
        if max_rounds is not None and rounds >= max_rounds:
            break
        while keep():   # 다음 확인까지 기다림 (간격을 바꾸면 바로 반영, 상시를 끄면 바로 끝)
            interval = load_settings(data_dir)["clock_interval_min"] * 60
            if now() >= st["last"] + interval:
                break
            if interval // 60 != st.get("interval_min"):
                st.update(next=st["last"] + interval, interval_min=interval // 60)
                _write_state(data_dir, st)
            sleep(poll)
    st.update(agent_pid=None, stopped=now(), checking=False)
    _write_state(data_dir, st)
    return 0


def start_agent(data_dir, parent_pid: int) -> str:
    """시계 도우미를 띄운다 (이미 떠 있으면 'running'). 관리자면 그냥, 아니면 관리자 권한으로 (확인창 1번).
    'ok' / 'running' / 'cancelled' / 'failed:…' / 'unsupported'.
    GMS_CLOCK_DRYRUN=1 이면 권한 없이 띄우고 시계는 바꾸지 않는다 (화면 시험용)."""
    if agent_running(data_dir):
        return "running"
    dry = os.environ.get("GMS_CLOCK_DRYRUN") == "1"
    args = ["-m", "app.clock_sync", "--agent", "--data", str(data_dir), "--parent", str(parent_pid)] + (["--dry-run"] if dry else [])
    if sys.platform != "win32" and not dry:
        return "unsupported"
    if dry or is_admin():
        subprocess.Popen([sys.executable, *args], cwd=str(ROOT), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return "ok"
    info = _SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.lpVerb = "runas"
    info.lpFile = sys.executable
    info.lpParameters = subprocess.list2cmdline(args)
    info.lpDirectory = str(ROOT)
    info.nShow = 0
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info)):
        err = ctypes.GetLastError()
        return "cancelled" if err == 1223 else f"failed:{err}"
    return "ok"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--shift", type=float, help="PC 시계를 옮길 초 (+ 앞당김 / - 늦춤)")
    ap.add_argument("--agent", action="store_true", help="상시 맞추기 도우미 (간격마다 측정·맞춤)")
    ap.add_argument("--data", help="데이터 폴더 (설정·상태 파일)")
    ap.add_argument("--parent", type=int, help="런처 PID (끝나면 도우미도 끝)")
    ap.add_argument("--dry-run", action="store_true", help="시계를 바꾸지 않음 (시험용)")
    a = ap.parse_args(argv)
    if a.agent:
        return agent_loop(a.data, a.parent, dry_run=a.dry_run)
    if a.shift is None:
        ap.error("--shift 또는 --agent")
    try:
        shift_clock(a.shift)
    except OSError as e:
        return int(e.args[0]) if isinstance(e.args[0], int) and e.args[0] else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
