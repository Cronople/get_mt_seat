"""선호 구역의 '좌석을 살펴보는 순서' (2026-12-04 사용자 결정 — [구역] 탭의 설명 미리보기용, 실행에는 아직 안 쓰임).

3×3 칸에서 고른 두 칸으로 구역 안(N×N 좌석 격자)을 훑는 순서를 정한다.
- 시작 칸(첫 클릭): 구역 안에서 출발할 위치. 0=무대 쪽 왼쪽, 1=무대 쪽 가운데 … 8=뒤쪽 오른쪽.
- 방향 칸(두 번째 클릭, 선택): 시작 칸에서 본 방향 (→ ↘ 등).

순서 규칙
- 시작만: 시작점에서 정사각형으로 넓어진다 (체비셰프 거리 → 맨해튼 거리 → 행 → 열).
  좌상단이면 (0,0) (1,0) (0,1) (1,1) (2,0) (0,2) (2,1) (1,2) (2,2) …
- 시작 + 방향: 방향을 따라 한 줄을 다 훑고, 시작점에서 먼 쪽으로 다음 줄로 넘어간다.
  좌상단 + → 이면 (0,0) (1,0) (2,0) … (9,0) (0,1) (1,1) …
  줄 안에서는 시작점 앞쪽(방향 쪽)을 먼저, 뒤쪽은 나중에 본다. 대각선 방향도 같은 규칙(방향 직선과의 거리 = 줄).
- 제외 칸(우클릭, 어두운 빨강): 그 3×3 칸에 해당하는 좌석은 순서에서 빠진다 (건너뜀).
  N×N 을 3등분할 때 10이면 0~3 / 4~6 / 7~9.
좌표는 (x, y) = (열, 행), 칸 번호는 y * N + x.
"""
from __future__ import annotations

import re
from typing import Iterable, List, Optional, Tuple

GRADE_NAMES = ["1등급 (예: VIP석)", "2등급 (예: 일반석)", "3등급 (예: 시야제한석)"]


def grade_label(i: int, short: bool = False) -> str:
    """좌석 등급 번호(0부터) → '1등급 (예: VIP석)' / short: '1등급'."""
    if short or i >= len(GRADE_NAMES):
        return f"{i + 1}등급"
    return GRADE_NAMES[i]


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "").casefold()


def zone_matches(want: str, text: str) -> bool:
    """구역명 맞추기 (2026-12-08 사용자 결정, v1 getSector 처럼 '포함'): 완전 일치가 아니라 포함, 대소문자 구분 없음.
    사이트는 '2 층 C 구역' 처럼 글자 사이에 빈칸을 넣으므로 빈칸도 무시한다 ('2층 c' → '2 층 C 구역' 일치)."""
    w = _norm(want)
    return bool(w) and w in _norm(text)


def _rgb(c) -> Optional[tuple]:
    """'#9176F2' · '#97f' · 'rgb(144, 118, 255)' → (r, g, b). 못 읽으면 None."""
    c = (c or "").strip().lower()
    m = re.fullmatch(r"#([0-9a-f]{6}|[0-9a-f]{3})", c)
    if m:
        h = m.group(1)
        h = "".join(x * 2 for x in h) if len(h) == 3 else h
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    m = re.fullmatch(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(\s*,\s*[\d.]+)?\s*\)", c)
    return tuple(int(m.group(i)) for i in (1, 2, 3)) if m else None


def nearest_color(fill, colors) -> Optional[int]:
    """좌석 색 → 가장 가까운 등급 색의 번호. 등급 색 칩(#9076FF)과 좌석 색(#9176F2)이 똑같지는 않아(실측 214310) 가장 가까운 것으로.
    좌석 색이나 등급 색을 하나도 못 읽으면 None (호출하는 쪽은 거르지 않음)."""
    f = _rgb(fill)
    cs = [(i, _rgb(c)) for i, c in enumerate(colors or [])]
    cs = [(i, c) for i, c in cs if c]
    if not f or not cs:
        return None
    return min(cs, key=lambda ic: sum((a - b) ** 2 for a, b in zip(f, ic[1])))[0]


def pick_zone(want: str, grade: int, cands) -> Optional[tuple]:
    """예매창 구역 목록에서 [구역] 탭 항목 하나 고르기. cands: (등급 번호, 구역 이름) 목록 (모든 등급을 펼친 결과).
    순서: 완전 일치 → 앞부분 일치 → 포함, 각각 고른 등급 먼저 → 다른 등급 (빈칸·대소문자 무시).
    - 다른 등급까지 보는 이유 (2026-12-08 실측 214232): '1등급 · 5구역' 으로 저장했지만 5 구역은 1등급(SR)이 아닌 등급에 있어
      펼치기만 하고 멈췄다. 등급을 잘못 골라도 구역 이름이 있으면 찾는다 (고른 등급이 우선).
    - 완전·앞부분 일치가 먼저인 이유: '5구역'·'2층 c' 가 '15 구역'·'12 층 C 구역' 에 포함돼 엉뚱한 구역으로 가지 않게.
    돌려줌: (등급 번호, 구역 이름, 'exact'|'prefix'|'contains') 또는 None."""
    w = _norm(want)
    if not w:
        return None
    cands = list(cands)
    mine = [c for c in cands if c[0] == grade]
    other = [c for c in cands if c[0] != grade]
    for how, ok in (("exact", lambda t: _norm(t) == w), ("prefix", lambda t: _norm(t).startswith(w)),
                    ("contains", lambda t: w in _norm(t))):
        for g, t in mine + other:
            if ok(t):
                return g, t, how
    return None

ARROWS = {(1, 0): "→", (-1, 0): "←", (0, -1): "↑", (0, 1): "↓",
          (1, 1): "↘", (-1, 1): "↙", (1, -1): "↗", (-1, -1): "↖"}


def cell_xy(cell: int) -> Tuple[int, int]:
    """3×3 칸 번호 → (열, 행)."""
    return cell % 3, cell // 3


def _sign(v: float) -> int:
    return (v > 0) - (v < 0)


def direction(start: int, toward: int) -> Tuple[int, int]:
    (sx, sy), (tx, ty) = cell_xy(start), cell_xy(toward)
    return _sign(tx - sx), _sign(ty - sy)


def arrow(start: Optional[int], toward: Optional[int]) -> str:
    if start is None or toward is None or start == toward:
        return ""
    return ARROWS[direction(start, toward)]


def region(x: int, y: int, n: int = 10) -> int:
    """N×N 좌표가 속한 3×3 칸 번호."""
    return min(2, y * 3 // n) * 3 + min(2, x * 3 // n)


def excluded_cells(exclude: Iterable[int], n: int = 10) -> List[int]:
    ex = set(exclude or ())
    return [y * n + x for y in range(n) for x in range(n) if region(x, y, n) in ex]


def origin(start: int, n: int = 10) -> Tuple[float, float]:
    """3×3 칸 → N×N 격자의 출발점 (가장자리 칸은 모서리·변, 가운데는 정중앙)."""
    cx, cy = cell_xy(start)
    pos = (0.0, (n - 1) / 2, float(n - 1))
    return pos[cx], pos[cy]


def scan_order(start: Optional[int], toward: Optional[int] = None, n: int = 10,
               exclude: Iterable[int] = ()) -> List[int]:
    """N×N 격자 칸 번호를 훑는 순서대로 (제외 칸은 빠짐). 시작 칸이 없으면 빈 목록."""
    if start is None:
        return []
    ox, oy = origin(start, n)
    ex = set(exclude or ())
    cells = [(x, y) for y in range(n) for x in range(n) if region(x, y, n) not in ex]
    if toward is None or toward == start:
        def key(c):
            dx, dy = abs(c[0] - ox), abs(c[1] - oy)
            return (max(dx, dy), dx + dy, dy, dx, c[1], c[0])
    else:
        ux, uy = direction(start, toward)
        norm = (ux * ux + uy * uy) ** 0.5
        ux, uy = ux / norm, uy / norm

        def key(c):
            rx, ry = c[0] - ox, c[1] - oy
            along = rx * ux + ry * uy                 # 방향으로 얼마나 나아갔나
            cross = rx * -uy + ry * ux
            lane = round(abs(cross), 6)               # 방향 직선에서 떨어진 정도 = 몇 번째 줄
            side = _sign(round(cross, 6))             # 같은 거리의 줄이 양쪽에 있으면 한 줄씩 (가운데 시작 등)
            behind = along < -1e-9                    # 시작점 뒤쪽은 그 줄의 마지막에
            return (lane, side, behind, abs(along), c[1], c[0])
    return [y * n + x for x, y in sorted(cells, key=key)]


def seat_order(seats: List[dict], box: Tuple[float, float, float, float], start: Optional[int],
               toward: Optional[int] = None, exclude: Iterable[int] = (), n: int = 10) -> List[dict]:
    """실제 배치도 좌석을 [구역] 탭 선호 위치 순서로 (2026-12-08: 구역 기능 적용).
    seats: 선택 가능 좌석 [{'i', 'cx', 'cy'}] (좌석 중심 좌표, 위쪽이 무대). box: 그 구역 전체 좌석(회색 포함)의 (x0, y0, x1, y1).
    구역 전체를 N×N 격자로 보고 각 좌석을 가장 가까운 칸에 놓은 뒤 scan_order 순서로 정렬한다. 제외 칸의 좌석은 빠진다.
    시작 칸이 없으면 무대에 가까운 줄부터 왼쪽→오른쪽."""
    x0, y0, x1, y1 = box
    w, h = max(x1 - x0, 1e-9), max(y1 - y0, 1e-9)
    ex = set(exclude or ())
    rank = {c: k for k, c in enumerate(scan_order(start, toward, n, ex))} if start is not None else None
    ox, oy = origin(start, n) if start is not None else (0.0, 0.0)
    out = []
    for s in seats:
        gx, gy = (s["cx"] - x0) / w * (n - 1), (s["cy"] - y0) / h * (n - 1)
        x, y = min(n - 1, max(0, round(gx))), min(n - 1, max(0, round(gy)))
        if region(x, y, n) in ex:
            continue
        if rank is None:
            key = (s["cy"], s["cx"])
        else:
            key = (rank.get(y * n + x, 10 ** 6), abs(gx - ox) + abs(gy - oy), s["cy"], s["cx"])
        out.append((key, s))
    return [s for _, s in sorted(out, key=lambda t: t[0])]


def seat_groups(order: List[dict], count: int, adjacent: bool, pitch: Optional[float] = None) -> List[List[dict]]:
    """고를 좌석 묶음 후보 (선호 순서). order: seat_order 결과 [{'i','cx','cy'}].
    - 연석 아님: 선호 순서대로 count 석 하나 (실패한 좌석은 고르는 쪽에서 건너뛰며 채움)
    - 연석(2026-12-08 사용자 결정 '가로로 연속된 좌석'): 같은 줄(cy 가 같음)에서 이웃 좌석 간격이 pitch(한 칸)인
      count 석 묶음들. 묶음 순서는 묶음 안 좌석 중 가장 선호되는 좌석의 순위 → 같으면 왼쪽부터.
    pitch: 같은 줄 이웃 좌석 중심 간격 (배치도 전체 좌석에서 가장 작은 가로 간격). 없으면 order 에서 추정."""
    if count <= 1 or not adjacent:
        return [order[:max(count, 1)]] if order else []
    rank = {s["i"]: k for k, s in enumerate(order)}
    if not pitch:
        dx = sorted(abs(a["cx"] - b["cx"]) for a in order for b in order
                    if a is not b and abs(a["cy"] - b["cy"]) < 1e-6 and abs(a["cx"] - b["cx"]) > 1e-6)
        pitch = dx[0] if dx else 0
    if not pitch:
        return []
    rows = {}
    for s in order:
        rows.setdefault(round(s["cy"], 1), []).append(s)
    groups = []
    for row in rows.values():
        row.sort(key=lambda s: s["cx"])
        run = [row[0]]
        runs = []
        for a, b in zip(row, row[1:]):
            if abs((b["cx"] - a["cx"]) - pitch) <= pitch * 0.25:
                run.append(b)
            else:
                runs.append(run)
                run = [b]
        runs.append(run)
        for r in runs:
            for k in range(len(r) - count + 1):
                groups.append(r[k:k + count])
    groups.sort(key=lambda g: (min(rank[s["i"]] for s in g), g[0]["cx"]))
    return groups
