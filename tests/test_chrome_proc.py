from app import chrome_proc


def test_user_data_dir_quoted_and_plain():
    assert chrome_proc.user_data_dir(r'chrome.exe --user-data-dir="C:\x\카카오 로그인 테스트2" --flag') == r"C:\x\카카오 로그인 테스트2"
    assert chrome_proc.user_data_dir("chrome --user-data-dir=/tmp/a --x") == "/tmp/a"
    assert chrome_proc.user_data_dir("chrome --type=renderer") is None


def test_find_exact_dir_only(monkeypatch, tmp_path):
    a, b = tmp_path / "p", tmp_path / "p-2"
    rows = [
        {"pid": 1, "ppid": 9, "name": "chrome.exe", "cmd": f'chrome.exe --user-data-dir="{a}"'},
        {"pid": 2, "ppid": 1, "name": "chrome.exe", "cmd": f'chrome.exe --type=renderer --user-data-dir="{a}"'},
        {"pid": 3, "ppid": 9, "name": "chrome.exe", "cmd": f'chrome.exe --user-data-dir="{b}"'},
        {"pid": 9, "ppid": 0, "name": "chromedriver.exe", "cmd": "chromedriver.exe --port=1"},
    ]
    monkeypatch.setattr(chrome_proc, "_processes", lambda: rows)
    assert [r["pid"] for r in chrome_proc.find(a)] == [1]
    killed = []
    monkeypatch.setattr(chrome_proc, "_kill_tree", killed.append)
    assert chrome_proc.close(a) == 1
    assert killed == [1, 9]   # 크롬 본체 + 그 크롬을 띄운 chromedriver


def test_close_graceful_uses_devtools_then_cleans_driver(monkeypatch, tmp_path):
    a = tmp_path / "p"
    alive = {"v": True}
    rows = lambda: ([{"pid": 1, "ppid": 9, "name": "chrome.exe", "cmd": f'chrome.exe --user-data-dir="{a}"'}] if alive["v"] else []) + [
        {"pid": 9, "ppid": 0, "name": "chromedriver.exe", "cmd": "chromedriver.exe"}]
    monkeypatch.setattr(chrome_proc, "_processes", rows)

    def dt(_):
        alive["v"] = False   # 정상 종료 요청 → 크롬이 스스로 닫힘
        return True
    monkeypatch.setattr(chrome_proc, "_devtools_close", dt)
    killed = []
    monkeypatch.setattr(chrome_proc, "_kill_tree", killed.append)
    assert chrome_proc.close_graceful(a, timeout=2) == (1, 0)
    assert killed == [9]   # 크롬은 강제 종료하지 않고, 남은 chromedriver 만 정리


def test_close_graceful_reports_left_when_not_closing(monkeypatch, tmp_path):
    a = tmp_path / "p"
    monkeypatch.setattr(chrome_proc, "_processes", lambda: [
        {"pid": 1, "ppid": 0, "name": "chrome.exe", "cmd": f'chrome.exe --user-data-dir="{a}"'}])
    monkeypatch.setattr(chrome_proc, "_devtools_close", lambda _: False)
    monkeypatch.setattr(chrome_proc.subprocess, "run", lambda *a, **k: None)   # 창 닫기 요청도 무시되는 크롬
    killed = []
    monkeypatch.setattr(chrome_proc, "_kill_tree", killed.append)
    assert chrome_proc.close_graceful(a, timeout=1) == (0, 1)
    assert killed == []   # 강제 종료는 사용자가 [강제 종료]를 눌러야
