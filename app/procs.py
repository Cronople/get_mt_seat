"""실행기 프로세스 관리 (A3-① · F4-①).

- 프로필마다 `python -m app run <프로필>` 을 자식 프로세스로 띄우고, 출력 줄을 버퍼에 모은다 (UI가 주기적으로 가져감).
- 중지: 정상 종료 신호(POSIX SIGTERM / Windows CTRL_BREAK) → STOP_GRACE 초 안에 안 끝나면 강제 종료.
  Windows에서 CTRL_BREAK를 보내려면 자식이 새 프로세스 그룹이어야 한다.
"""
from __future__ import annotations

import logging
import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

from .paths import ROOT

log = logging.getLogger(__name__)
STOP_GRACE = 3.0
MAX_LINES = 5000

STAGE_RE = re.compile(r"\[단계 (\d+)/\d+\] (.+?)\s*$")  # app/core/assist.py AssistFlow.stage 가 남기는 줄

IDLE, RUNNING, STOPPING, DONE, ERROR = "idle", "running", "stopping", "done", "error"
STATE_TEXT = {IDLE: "대기", RUNNING: "실행 중", STOPPING: "중지 중", DONE: "종료됨", ERROR: "오류로 종료"}


@dataclass
class Run:
    name: str
    proc: Optional[subprocess.Popen] = None
    state: str = IDLE
    lines: deque = field(default_factory=lambda: deque(maxlen=MAX_LINES))
    seq: int = 0                # 지금까지 들어온 줄 수 (UI가 어디까지 읽었는지 비교용)
    returncode: Optional[int] = None
    stop_requested: bool = False
    started_at: Optional[float] = None   # time.time()
    stage: int = 0                       # 0: 아직 없음, 1~8: 진행 단계 (app/core/assist.py STAGES)
    stage_text: str = ""
    stage_at: Optional[float] = None
    lock: threading.Lock = field(default_factory=threading.Lock)

    def add(self, line: str) -> None:
        m = STAGE_RE.search(line)
        if m:
            self.stage, self.stage_text, self.stage_at = int(m.group(1)), m.group(2), time.time()
        with self.lock:
            self.lines.append(line)
            self.seq += 1

    def since(self, seq: int) -> tuple[List[str], int]:
        """seq 이후 새 줄과 현재 seq. 버퍼에서 밀려난 줄은 건너뛴다."""
        with self.lock:
            new = self.seq - seq
            if new <= 0:
                return [], self.seq
            new = min(new, len(self.lines))
            return list(self.lines)[-new:], self.seq

    @property
    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None


class RunManager:
    def __init__(self, python: str = sys.executable, cwd=ROOT, extra_env: Optional[dict] = None):
        self.python = python
        self.cwd = str(cwd)
        self.extra_env = extra_env or {}
        self.runs: Dict[str, Run] = {}

    def get(self, name: str) -> Run:
        return self.runs.setdefault(name, Run(name))

    def any_alive(self) -> bool:
        return any(r.alive for r in self.runs.values())

    def command(self, name: str, log_level: int) -> List[str]:
        return [self.python, "-m", "app", "run", name, "-l", str(log_level)]

    def start(self, name: str, log_level: int = 2, cmd: Optional[Sequence[str]] = None) -> Run:
        run = self.get(name)
        if run.alive:
            raise RuntimeError(f"'{name}' 은(는) 이미 실행 중입니다")
        env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8", **self.extra_env}
        kw = {}
        if sys.platform == "win32":
            # CTRL_BREAK는 같은 콘솔을 공유하는 프로세스 그룹에만 전달되므로 CREATE_NO_WINDOW는 쓰지 않는다
            kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kw["start_new_session"] = True
        run.proc = subprocess.Popen(
            list(cmd or self.command(name, log_level)), cwd=self.cwd, env=env,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **kw,
        )
        run.state, run.returncode, run.stop_requested = RUNNING, None, False
        run.started_at, run.stage, run.stage_text, run.stage_at = time.time(), 0, "", None
        run.add(f"===== 시작: {name} =====")
        threading.Thread(target=self._pump, args=(run, run.proc), daemon=True).start()
        return run

    def _pump(self, run: Run, proc: subprocess.Popen) -> None:
        assert proc.stdout is not None
        for raw in iter(proc.stdout.readline, b""):
            run.add(raw.decode("utf-8", errors="replace").rstrip("\r\n"))
        proc.stdout.close()
        code = proc.wait()
        run.returncode = code
        if run.stop_requested:
            run.state = DONE
            run.add("===== 중지됨 (크롬 창은 열린 채로 남아 있습니다 - [시작]하면 지금 화면에서 이어서 진행, "
                    "[크롬 닫기]로 닫을 수 있음) =====")
        elif code == 0:
            run.state = DONE
            run.add("===== 종료 =====")
        else:
            run.state = ERROR
            run.add(f"===== 오류로 종료 (코드 {code}). '최근 오류 보고서'로 원인을 확인하세요 =====")

    def stop(self, name: str, grace: float = STOP_GRACE) -> None:
        """정상 종료를 요청하고, grace 초 뒤에도 살아 있으면 강제 종료 (백그라운드)."""
        run = self.get(name)
        if not run.alive:
            return
        run.stop_requested = True
        run.state = STOPPING
        proc = run.proc
        try:
            if sys.platform == "win32":
                proc.send_signal(signal.CTRL_BREAK_EVENT)
            else:
                proc.terminate()
        except OSError as e:
            log.warning("종료 신호 전송 실패: %s", e)

        def force():
            deadline = time.monotonic() + grace
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    return
                time.sleep(0.1)
            if proc.poll() is None:
                run.add(f"(정상 종료가 {grace:.0f}초 안에 끝나지 않아 강제 종료합니다)")
                proc.kill()

        threading.Thread(target=force, daemon=True).start()

    def stop_all(self, wait: float = STOP_GRACE + 1) -> None:
        for name, run in self.runs.items():
            if run.alive:
                self.stop(name)
        deadline = time.monotonic() + wait
        while self.any_alive() and time.monotonic() < deadline:
            time.sleep(0.1)
