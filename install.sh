#!/bin/sh
# get_mt_seat 설치 (Linux · macOS 공용). 하는 일: uv 설치(없으면) → 패키지 설치 → 설치 화면(브라우저) 열기
set -e
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
if ! command -v uv >/dev/null 2>&1; then
  echo "[1/3] uv 설치"
  if command -v curl >/dev/null 2>&1; then curl -LsSf https://astral.sh/uv/install.sh | sh
  elif command -v wget >/dev/null 2>&1; then wget -qO- https://astral.sh/uv/install.sh | sh
  else echo "[실패] curl 또는 wget이 필요합니다."; exit 1; fi
  export PATH="$HOME/.local/bin:$PATH"
fi
uv --version
echo "[2/3] 패키지 설치 (uv sync)"
uv sync
echo "[3/3] 설치 화면을 브라우저에서 엽니다 (이 창을 닫으면 화면도 종료됩니다)"
exec uv run python -m app setup
