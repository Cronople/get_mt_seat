"""PC 시계 상시 맞추기 점검 (2026-12-08): 런처를 켜자마자 도우미가 시작되고, 런처가 끝나면 도우미도 끝난다.
GMS_CLOCK_DRYRUN=1 — 관리자 확인창 없이 띄우고 시계는 바꾸지 않음 (측정은 실제 멜론).

    uv run python tests/e2e/run_clock_agent.py
"""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from app import clock_sync as cs  # noqa: E402

data = tempfile.mkdtemp(prefix="gms-clock-")
cs.save_settings(data, clock_auto=True, clock_interval_min=2)
env = {**os.environ, "GMS_DATA": data, "GMS_NO_BROWSER": "1", "GMS_CLOCK_DRYRUN": "1", "PYTHONIOENCODING": "utf-8"}
srv = subprocess.Popen([sys.executable, "-m", "app"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
results = {}
try:
    t0 = time.time()
    st = {}
    while time.time() - t0 < 40:
        st = cs.read_state(data)
        if st.get("last"):
            break
        time.sleep(0.5)
    results[f"런처 켜자마자 도우미 시작·첫 확인 ({time.time() - t0:.0f}초)"] = bool(st.get("last")) and cs.pid_alive(st.get("agent_pid"))
    results["다음 확인 = 마지막 + 2분"] = abs((st.get("next") or 0) - (st.get("last") or 0) - 120) < 1
    print("STATE:", st)
    pid = st.get("agent_pid")
    srv.terminate()
    srv.wait(15)
    t0 = time.time()
    while cs.pid_alive(pid) and time.time() - t0 < 15:
        time.sleep(0.5)
    results["런처가 끝나면 도우미도 끝"] = not cs.pid_alive(pid)
finally:
    if srv.poll() is None:
        srv.kill()
for k, v in results.items():
    print(("PASS " if v else "FAIL ") + k)
sys.exit(0 if results and all(results.values()) else 1)
