"""좌석 등급 + 구역명 맞추기 (app/zones.py, Zone 모델)."""
# ---- 좌석 등급 + 구역명 맞추기 (2026-12-08) ----
from app import zones as _z
from app.config.model import Zone


def test_zone_name_contains_case_and_space_insensitive():
    site = "2 층 C 구역"   # 실측 214310 li 글자
    assert _z.zone_matches("2 층 C 구역", site)
    assert _z.zone_matches("2층 c", site)          # 일부 + 소문자 + 빈칸 없이
    assert _z.zone_matches("c구역", site)
    assert _z.zone_matches("floor 층 f1", "Floor 층 F1 구역")
    assert not _z.zone_matches("2층 D", site)
    assert not _z.zone_matches("", site) and not _z.zone_matches("   ", site)


def test_grade_labels():
    assert _z.grade_label(0) == "1등급 (예: VIP석)"
    assert _z.grade_label(2, True) == "3등급"
    assert _z.grade_label(5) == "6등급"


def test_zone_grade_default_and_old_records():
    assert Zone(name="R석").grade == 0                 # 등급이 없던 이전 기록 → 1등급
    assert Zone.model_validate({"name": "S석", "start": 1}).grade == 0
    assert Zone(grade=3, name="A").grade == 3


def test_seat_order_follows_start_and_exclude():
    pts = [(0, 0), (9, 0), (0, 9), (9, 9), (5, 5)]          # 위쪽이 무대
    seats = [{"i": i, "cx": x, "cy": y} for i, (x, y) in enumerate(pts)]
    box = (0, 0, 9, 9)
    order = lambda **kw: [s["i"] for s in _z.seat_order(seats, box, **kw)]
    assert order(start=8)[0] == 3                             # 뒤쪽 오른쪽부터
    assert order(start=0)[0] == 0                             # 무대 쪽 왼쪽부터
    assert order(start=None) == [0, 1, 4, 2, 3]               # 시작 칸 없음: 무대 쪽 줄부터 왼→오
    assert 0 not in order(start=0, exclude=[0])               # 제외 칸의 좌석은 빠짐
    assert order(start=4, exclude=list(range(9))) == []


def test_pick_zone_other_grade_and_exact_first():
    # 2026-12-08 실측 214232: '1등급 · 5구역' 저장, 5 구역은 다른 등급 → 그 등급에서 찾음
    c = [(0, "2 구역"), (0, "3 구역"), (0, "15 구역"), (1, "5 구역"), (1, "4 구역")]
    assert _z.pick_zone("5구역", 0, c) == (1, "5 구역", "exact")      # '15 구역'(고른 등급, 포함)보다 완전 일치
    assert _z.pick_zone("15구역", 0, c) == (0, "15 구역", "exact")
    assert _z.pick_zone("4", 0, c) == (1, "4 구역", "prefix")
    assert _z.pick_zone("층 c", 0, [(0, "12 층 C 구역"), (1, "2 층 C 구역")]) == (0, "12 층 C 구역", "contains")
    assert _z.pick_zone("2층 c", 0, [(0, "12 층 C 구역"), (1, "2 층 C 구역")]) == (1, "2 층 C 구역", "prefix")
    assert _z.pick_zone("구역", 1, c) == (1, "5 구역", "contains")     # 같은 단계끼리는 고른 등급 먼저
    assert _z.pick_zone("2 구역", 5, c) == (0, "2 구역", "exact")      # 등급 번호가 범위 밖이어도
    assert _z.pick_zone("9구역", 0, c) is None and _z.pick_zone(" ", 0, c) is None


def test_nearest_color_grade_of_seat():
    chips = ["rgb(190, 168, 134)", "rgb(144, 118, 255)", None]   # 실측 214310 VIP석 #BEA886 · 일반석 #9076FF, 색 없는 등급
    assert _z.nearest_color("#9176F2", chips) == 1                # 좌석 색은 칩과 조금 다름
    assert _z.nearest_color("#BEA886", chips) == 0
    assert _z.nearest_color("#bea886", ["#BEA886", "#97f"]) == 0
    assert _z.nearest_color("#9176F2", [None, None]) is None and _z.nearest_color("none", chips) is None


def test_seat_groups_count_and_adjacent():
    # 한 줄 x=0,10,20,(30 없음),40,50 / 다음 줄 x=0,10  — 간격 10
    seats = [{"i": i, "cx": x, "cy": y} for i, (x, y) in enumerate([(0, 0), (10, 0), (20, 0), (40, 0), (50, 0), (0, 10), (10, 10)])]
    order = list(seats)                               # 선호 순서 = 그대로
    assert _z.seat_groups(order, 1, False) == [order[:1]]
    assert _z.seat_groups(order, 2, False) == [order[:2]]             # 연석 아님: 선호 순서 앞 2석
    g = _z.seat_groups(order, 2, True)
    assert [[s["i"] for s in x] for x in g][:3] == [[0, 1], [1, 2], [3, 4]]
    g3 = _z.seat_groups(order, 3, True)
    assert [[s["i"] for s in x] for x in g3] == [[0, 1, 2]]           # 30 이 비어 40·50 은 3연석이 안 됨
    # 선호가 뒷줄이면 뒷줄 묶음이 먼저
    order2 = [seats[6], seats[5]] + seats[:5]
    assert [s["i"] for s in _z.seat_groups(order2, 2, True)[0]] == [5, 6]
    assert _z.seat_groups([], 2, True) == []
