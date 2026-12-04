import sys
from pathlib import Path

import pytest

from app import setup_env, shortcuts


def test_os_info_and_checks():
    info = setup_env.os_info()
    assert info["system"] in ("windows", "macos", "linux") and info["label"]
    names = [c.name for c in setup_env.run_all(include_driver=False)]
    assert names[:2] == ["운영체제", "Python"] and "Chrome" in names


@pytest.mark.parametrize("info,expect", [
    ({"system": "linux", "distro": "ubuntu", "distro_like": "debian"}, "apt install"),
    ({"system": "linux", "distro": "fedora", "distro_like": ""}, "dnf install"),
    ({"system": "macos"}, "brew install"),
    ({"system": "windows"}, "Chrome for Testing"),
])
def test_chrome_hint_per_os(info, expect):
    assert expect in setup_env.chrome_install_hint(info)


def test_posix_shortcut_contents(tmp_path):
    root = Path("/opt/get mt seat")
    entry = shortcuts.linux_desktop_entry(Path("/home/u/a b/$x/launch.sh"))
    exec_line = next(l for l in entry.splitlines() if l.startswith("Exec="))
    assert exec_line.startswith('Exec="') and r"\$x" in exec_line  # 규격대로 큰따옴표 + $ 이스케이프
    assert "python -m app" in shortcuts.launch_script(root) and "get mt seat" in shortcuts.launch_script(root)
    files = shortcuts.mac_bundle_files(root)
    assert "<key>CFBundleExecutable</key><string>get_mt_seat</string>" in files["Contents/Info.plist"]
    assert files["Contents/MacOS/get_mt_seat"].startswith("#!/bin/sh")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 바로가기(.lnk)")
def test_windows_shortcut_created(tmp_path):
    made = shortcuts.create(target_dir=tmp_path)
    assert made[0].suffix == ".lnk" and made[0].stat().st_size > 0


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX 바로가기")
def test_posix_shortcut_created(tmp_path):
    made = shortcuts.create(target_dir=tmp_path)
    assert made and made[0].exists()


def test_shortcut_icons_and_existing(tmp_path):
    from app import shortcuts
    for p in shortcuts.ICON.values():
        assert p.exists(), p
    entry = shortcuts.linux_desktop_entry(tmp_path / "launch.sh", shortcuts.ICON["linux"])
    assert f"Icon={shortcuts.ICON['linux']}" in entry
    assert "CFBundleIconFile" in shortcuts.mac_bundle_files(tmp_path)["Contents/Info.plist"]
    assert shortcuts.existing(tmp_path) == []
