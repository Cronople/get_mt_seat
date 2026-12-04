import json

import pytest
from pydantic import ValidationError

from app.config import Profile, ProfileError, ProfileStore, TelegramChannel, load_legacy_profile, migrate_legacy_dir

LEGACY_DATA = """profile: myprof
headlessCheck: 0
loginMethod: 카카오
id: user@example.com
pw: p@ss:word
site: https://ticket.melon.com/performance/index.htm?prodId=1
date: 1
repeat: 0.5
alreadySeletedSeatLimit: 3
device: cuda:0
payment: bank
bank: 국민은행
phonenum: 01012345678
birth: 990101
telegramBot: 123456789:AAbbccddeeffgghhiijjkkllmmnnoopp
telegramChannel: -100123
"""
LEGACY_SECTOR = "0|name|ur|VIP석 A구역\n1|order|m|3\n"


@pytest.fixture
def legacy_dir(tmp_path):
    d = tmp_path / "data"
    d.mkdir()
    (d / "myprof_data.txt").write_text(LEGACY_DATA, encoding="utf-8")
    (d / "myprof_sector.txt").write_text(LEGACY_SECTOR, encoding="utf-8")
    return d


def test_legacy_migration_keeps_all_values(legacy_dir):
    p = load_legacy_profile(legacy_dir, "myprof")
    assert p.name == "myprof" and p.login_method == "카카오"
    assert p.login_pw == "p@ss:word"  # ':' 이 값 안에 있어도 첫 ':' 기준으로만 분리
    assert p.date_index == 1
    assert isinstance(p.notify[0], TelegramChannel) and p.notify[0].chat_id == "-100123"
    # 보조 모드에서 안 쓰는 값도 legacy에 그대로
    assert p.legacy["device"] == "cuda:0" and p.legacy["bank"] == "국민은행"
    assert p.legacy["sectorList"][0] == {"gradeData": "0", "sectorType": "name",
                                         "directionData": "ur", "textData": "VIP석 A구역"}


def test_preset_dict_matches_legacy_format(legacy_dir):
    """app.core 모듈이 받는 presetData 형식이 기존 preset.getPreset 결과와 같은지."""
    d = load_legacy_profile(legacy_dir, "myprof").to_preset_dict(log_level=2)
    expect = {k.strip(): v.strip() for k, v in (l.split(":", 1) for l in LEGACY_DATA.strip().splitlines())}
    for k, v in expect.items():
        assert d[k] == v, k
    assert len(d["sectorList"]) == 2 and d["logLevel"] == 2


def test_store_roundtrip_and_migrate(tmp_path, legacy_dir):
    store = ProfileStore(tmp_path / "profiles", restrict=False)
    done, failed = migrate_legacy_dir(legacy_dir, store)
    assert done == ["myprof"] and failed == []
    raw = json.loads((tmp_path / "profiles" / "myprof.json").read_text(encoding="utf-8"))
    assert raw["schema_version"] == 1
    assert store.load("myprof") == load_legacy_profile(legacy_dir, "myprof")
    # 다시 변환하면 덮어쓰지 않음
    done2, failed2 = migrate_legacy_dir(legacy_dir, store)
    assert done2 == [] and "이미 있어" in failed2[0]


def test_store_duplicate_rename_delete(tmp_path):
    store = ProfileStore(tmp_path / "p", restrict=False)
    store.save(Profile(name="a", site="https://x.test/"))
    store.duplicate("a", "b")
    assert store.names() == ["a", "b"] and store.load("b").site == "https://x.test/"
    with pytest.raises(ProfileError):
        store.duplicate("a", "b")
    store.rename("b", "c")
    assert store.names() == ["a", "c"]
    store.delete("c")
    assert store.names() == ["a"]


def test_store_reports_broken_file(tmp_path):
    store = ProfileStore(tmp_path / "p", restrict=False)
    (tmp_path / "p" / "bad.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(ProfileError, match="읽을 수 없습니다"):
        store.load("bad")
    (tmp_path / "p" / "bad2.json").write_text(json.dumps({"name": "bad2", "site": "ftp://x"}), encoding="utf-8")
    with pytest.raises(ProfileError, match="site"):
        store.load("bad2")


@pytest.mark.parametrize("kwargs", [
    {"name": ""}, {"name": "a/b"}, {"name": "x", "site": "ticket.melon.com"},
    {"name": "x", "open_check_interval": 0.01}, {"name": "x", "seat_watch_interval": 0.1},
    {"name": "x", "notify": [{"type": "telegram", "bot_token": "nope"}]},
    {"name": "x", "notify": [{"type": "slack", "webhook_url": "https://evil.test/"}]},
])
def test_validation_rejects(kwargs):
    with pytest.raises(ValidationError):
        Profile(**kwargs)


def test_zones_saved_with_profile(tmp_path):
    import pytest
    from pydantic import ValidationError
    from app.config import Profile, ProfileStore
    st = ProfileStore(tmp_path, restrict=False)
    p = Profile(name="z", zones=[{"name": " R석 A구역 ", "start": 0, "toward": 1}, {"name": "S석"}])
    st.save(p)
    back = st.load("z")
    assert [(z.name, z.start, z.toward) for z in back.zones] == [("R석 A구역", 0, 1), ("S석", None, None)]
    for bad in ({"name": "x", "start": 9}, {"name": "x", "toward": 1}, {"name": "x", "start": 2, "toward": 2}):
        with pytest.raises(ValidationError):
            Profile(name="z", zones=[bad])
    assert Profile(name="z", zones=[{"name": "old", "cells": [4, 0]}]).zones[0].start == 4  # 이전 형식
    assert Profile(name="old").zones == []  # 예전 프로필(구역 없음)도 그대로 읽힘


def test_zone_scan_order():
    from app.zones import arrow, scan_order
    xy = lambda o: [(i % 10, i // 10) for i in o]
    # 좌상단 시작만: 정사각형으로 넓어짐 (사용자 예시 (0,0),(1,0),(0,1),(1,1) …)
    assert xy(scan_order(0))[:4] == [(0, 0), (1, 0), (0, 1), (1, 1)]
    # 좌상단 + 상단 방향(→): 한 줄씩 (사용자 예시 (0,0),(1,0),(2,0) …)
    o = xy(scan_order(0, 1))
    assert o[:3] == [(0, 0), (1, 0), (2, 0)] and o[9:11] == [(9, 0), (0, 1)]
    assert arrow(0, 1) == "→" and arrow(0, 4) == "↘" and arrow(8, 5) == "↑" and arrow(0, None) == ""
    for s, t in ((0, None), (4, None), (4, 5), (8, 4), (2, 3)):  # 모든 칸을 한 번씩
        assert sorted(scan_order(s, t)) == list(range(100))
    assert scan_order(None) == []


def test_zone_exclude_skips_cells():
    import pytest
    from pydantic import ValidationError
    from app.config import Profile
    from app.zones import excluded_cells, region, scan_order
    assert [region(x, 0) for x in range(10)] == [0, 0, 0, 0, 1, 1, 1, 2, 2, 2]
    skip = set(excluded_cells([1]))           # 위 가운데 칸 = x 4~6, y 0~3
    assert len(skip) == 12 and 4 in skip and 3 not in skip
    o = scan_order(0, 1, exclude=[1])        # 좌상단 + → 인데 위 가운데는 제외
    assert not (set(o) & skip) and len(o) == 88
    assert o[:5] == [0, 1, 2, 3, 7]          # (3,0) 다음은 제외 구간을 건너뛰고 (7,0)
    z = Profile(name="z", zones=[{"name": "A", "start": 0, "toward": 1, "exclude": [8, 2, 2]}]).zones[0]
    assert z.exclude == [2, 8]
    with pytest.raises(ValidationError):
        Profile(name="z", zones=[{"name": "A", "start": 0, "exclude": [0]}])
