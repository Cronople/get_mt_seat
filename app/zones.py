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

from typing import Iterable, List, Optional, Tuple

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
