"""서버 시간에 맞추기 (app/clock_sync.py) — 측정·옮기기는 가짜로."""
from app import clock_sync
from app import clock_sync as cs


def _m(off, w=0.02):
    return {"offset": off, "lo": off - w, "hi": off + w}


def test_sync_shifts_by_minus_offset_and_remeasures():
    seq = iter([_m(-0.60), _m(0.01)])
    shifted = []
    r = clock_sync.sync(measure_fn=lambda url: next(seq), shift_fn=lambda s: shifted.append(s) or "ok")
    assert shifted == [0.60]   # PC 가 0.6초 느림 → 0.6초 앞당김
    assert r["result"] == "ok" and abs(r["after"]["offset"]) < 0.05


def test_sync_pc_fast_moves_back():
    shifted = []
    clock_sync.sync(measure_fn=lambda url: _m(1.5), shift_fn=lambda s: shifted.append(s) or "ok")
    assert shifted == [-1.5]


def test_sync_near_does_nothing():
    called = []
    r = clock_sync.sync(measure_fn=lambda url: _m(0.03), shift_fn=lambda s: called.append(s) or "ok")
    assert r["result"] == "near" and called == [] and r["after"] is None


def test_sync_cancelled_keeps_before():
    r = clock_sync.sync(measure_fn=lambda url: _m(-0.6), shift_fn=lambda s: "cancelled")
    assert r["result"] == "cancelled" and r["after"] is None


def test_describe():
    assert clock_sync.describe(0.01) == "서버와 거의 같음"
    assert clock_sync.describe(-0.6) == "PC가 서버보다 0.60초 느림"
    assert clock_sync.describe(1.234) == "PC가 서버보다 1.23초 빠름"


def test_settings_default_and_clamp(tmp_path):
    s = cs.load_settings(tmp_path)
    assert s["clock_auto"] is False and s["clock_interval_min"] == 10
    cs.save_settings(tmp_path, clock_auto=True, clock_interval_min=999)
    assert cs.load_settings(tmp_path) == {"clock_auto": True, "clock_interval_min": 180}
    (tmp_path / cs.SETTINGS_FILE).write_text("깨짐", encoding="utf-8")
    assert cs.load_settings(tmp_path)["clock_auto"] is False


def test_agent_loop_checks_every_interval_and_shifts(tmp_path):
    """상시 맞추기: 켜자마자 1번, 그 뒤 간격마다. 어긋나면 맞추고 다시 측정, 가까우면 그대로. 상시를 끄면 끝."""
    cs.save_settings(tmp_path, clock_auto=True, clock_interval_min=5)
    t = {"now": 1000.0}
    offs = iter([0.40, 0.01, 0.02, -0.30, 0.0])     # 1번째: 빠름→맞춤→측정, 2번째: 가까움, 3번째: 느림→맞춤→측정
    shifts, times = [], []

    def measure(url):
        times.append(t["now"])
        o = next(offs)
        return {"offset": o, "lo": o - 0.01, "hi": o + 0.01}

    def sleep(sec):
        t["now"] += sec
        if t["now"] >= 1000 + 3 * 300:      # 세 번 확인한 뒤 사용자가 상시를 끔
            cs.save_settings(tmp_path, clock_auto=False)

    assert cs.agent_loop(tmp_path, None, measure_fn=measure, shift_fn=shifts.append, sleep=sleep, now=lambda: t["now"],
                         poll=30) == 0
    assert shifts == [-0.40, 0.30]
    assert [round(x - 1000) for x in times] == [0, 0, 300, 600, 600]
    st = cs.read_state(tmp_path)
    assert st["checks"] == 3 and st["result"] == "ok" and st["agent_pid"] is None and st["interval_min"] == 5


def test_agent_stops_when_launcher_gone(tmp_path):
    cs.save_settings(tmp_path, clock_auto=True)
    n = {"m": 0}

    def measure(url):
        n["m"] += 1
        return {"offset": 0.0, "lo": 0, "hi": 0}
    assert cs.agent_loop(tmp_path, 999999, measure_fn=measure, shift_fn=lambda s: None, sleep=lambda s: None) == 0
    assert n["m"] == 0                    # 런처 PID 가 없으면 바로 끝


def test_agent_survives_measure_error(tmp_path):
    cs.save_settings(tmp_path, clock_auto=True)

    def measure(url):
        raise OSError("인터넷 끊김")
    cs.agent_loop(tmp_path, None, measure_fn=measure, shift_fn=lambda s: None, sleep=lambda s: None, max_rounds=1)
    st = cs.read_state(tmp_path)
    assert st["result"] == "error" and st["error"] == "OSError"


def test_agent_dry_run_does_not_shift(tmp_path):
    cs.save_settings(tmp_path, clock_auto=True)
    shifts = []
    cs.agent_loop(tmp_path, None, measure_fn=lambda u: {"offset": -0.5, "lo": -0.51, "hi": -0.49}, shift_fn=shifts.append,
                  sleep=lambda s: None, max_rounds=1, dry_run=True)
    assert shifts == [] and cs.read_state(tmp_path)["result"] == "dry-run"
