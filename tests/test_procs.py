"""RunManager: 출력 수집, 정상 종료(F4-①: SIGTERM/CTRL_BREAK → 로그) 와 강제 종료 폴백."""
import sys
import textwrap
import time

from app.procs import DONE, ERROR, RunManager

GRACEFUL = textwrap.dedent("""
    import threading, time, logging, sys
    sys.path.insert(0, {root!r})
    from app.runner import install_stop_signals
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    stop = threading.Event(); install_stop_signals(stop)
    print("ready", flush=True)
    while not stop.is_set():
        time.sleep(0.05)
    print("graceful-exit", flush=True)
""")
STUBBORN = "import time, signal, sys\n" \
           "for n in ('SIGTERM','SIGBREAK','SIGINT'):\n" \
           "    s=getattr(signal,n,None)\n" \
           "    s and signal.signal(s, lambda *a: None)\n" \
           "print('ready', flush=True)\n" \
           "time.sleep(60)\n"


def _wait(pred, t=10):
    end = time.time() + t
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.05)
    return False


def _text(run):
    return "\n".join(run.lines)


def test_graceful_stop(tmp_path):
    from pathlib import Path
    root = str(Path(__file__).resolve().parents[1])
    rm = RunManager()
    run = rm.start("g", cmd=[sys.executable, "-c", GRACEFUL.format(root=root)])
    assert _wait(lambda: "ready" in _text(run))
    t0 = time.time()
    rm.stop("g")
    assert _wait(lambda: not run.alive and run.state == DONE)
    assert time.time() - t0 < 3
    out = _text(run)
    assert "중지 요청을 받았습니다" in out and "graceful-exit" in out and "강제 종료" not in out
    assert "===== 중지됨" in out


def test_force_kill_after_grace():
    rm = RunManager()
    run = rm.start("s", cmd=[sys.executable, "-c", STUBBORN])
    assert _wait(lambda: "ready" in _text(run))
    rm.stop("s", grace=1.0)
    assert _wait(lambda: not run.alive, 8)
    assert "강제 종료" in _text(run) and run.state == DONE


def test_error_exit_and_since_cursor():
    rm = RunManager()
    run = rm.start("e", cmd=[sys.executable, "-c", "print('a'); print('b'); raise SystemExit(3)"])
    assert _wait(lambda: run.state == ERROR)
    lines, seq = run.since(0)
    assert lines[1:3] == ["a", "b"] and "코드 3" in lines[-1]
    assert run.since(seq) == ([], seq)


def test_stage_lines_update_run_state():
    from app.procs import Run
    r = Run("x")
    r.add("13:00:00 [INFO] 준비 완료")
    assert r.stage == 0
    r.add("13:00:01 [INFO] [단계 2/5] 오픈 감지")
    assert (r.stage, r.stage_text) == (2, "오픈 감지") and r.stage_at
    r.add("13:00:09 [INFO] [단계 4/5] 보안문자")
    assert (r.stage, r.stage_text) == (4, "보안문자")


def test_launcher_log_parsing():
    from app.web.pages import parse_line
    e = parse_line("13:00:01 [INFO] [단계 2/5] 오픈 감지", None)
    assert (e.tm, e.lv, e.msg) == ("13:00:01", "ok", "단계 2/5 · 오픈 감지")
    w = parse_line("13:00:02 [WARNING] 날짜 자동 선택 실패", e)
    assert w.lv == "w"
    cont = parse_line("Traceback (most recent call last):", w)
    assert cont.tm == "" and cont.lv == "w"
    end = parse_line("===== 오류로 종료 (코드 1) =====", None)
    assert end.lv == "e" and end.msg.startswith("오류로 종료")
