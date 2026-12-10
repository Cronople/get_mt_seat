"""RunManager: 출력 수집, 정상 종료(F4-①: SIGTERM/CTRL_BREAK → 로그) 와 강제 종료 폴백."""
import sys
import textwrap
import time

from app.procs import DONE, ERROR, RUNNING, STOPPING, RunManager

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
    r.add("13:00:01 [INFO] [단계 2/8] 오픈 대기")
    assert (r.stage, r.stage_text) == (2, "오픈 대기") and r.stage_at
    r.add("13:00:09 [INFO] [단계 5/8] 보안문자")
    assert (r.stage, r.stage_text) == (5, "보안문자")


def test_launcher_log_parsing():
    from app.web.pages import parse_line
    e = parse_line("13:00:01 [INFO] [단계 2/8] 오픈 대기", None)
    assert (e.tm, e.lv, e.msg) == ("13:00:01", "ok", "단계 2/8 · 오픈 대기")
    w = parse_line("13:00:02 [WARNING] 날짜 자동 선택 실패", e)
    assert w.lv == "w"
    cont = parse_line("Traceback (most recent call last):", w)
    assert cont.tm == "" and cont.lv == "w"
    end = parse_line("===== 오류로 종료 (코드 1) =====", None)
    assert end.lv == "e" and end.msg.startswith("오류로 종료")


def test_profile_lamp_colors():
    """프로필 표시등 (2026-12-08): 초록 정상 · 노랑 대기 · 주황 직접 · 빨강 중지(크롬 켜짐) · 회색 중지(크롬 꺼짐) · 파랑 완료."""
    from app.web.pages import lamp_of

    class R:
        def __init__(self, stage=0, text="", alive=True, state=RUNNING):
            self.stage, self.stage_text, self.alive, self.state = stage, text, alive, state

    assert lamp_of(R(1, "접속·로그인"), False) == "green"
    assert lamp_of(R(4, "날짜 선택·예매진입"), False) == "green"
    assert lamp_of(R(2, "오픈 대기"), False) == "yellow" and lamp_of(R(3, "입장 대기열"), False) == "yellow"
    assert lamp_of(R(1, "카카오 인증"), False) == "orange"
    assert all(lamp_of(R(n, "x"), False) == "orange" for n in (5, 6, 7))
    assert lamp_of(R(8, "완료"), True) == "blue" and lamp_of(R(8, "완료", alive=False, state=DONE), False) == "blue"
    assert lamp_of(R(6, "좌석 탐색", alive=False, state=DONE), True) == "red"
    assert lamp_of(R(6, "좌석 탐색", alive=False, state=DONE), False) == "gray"
    assert lamp_of(None, True) == "red" and lamp_of(None, False) == "gray"
    assert lamp_of(R(5, "보안문자", state=STOPPING), True) == "red"
