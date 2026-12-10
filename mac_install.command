#!/bin/sh
# get_mt_seat 설치 (macOS): Finder에서 더블클릭 (처음 한 번은 우클릭 → 열기).
# uv 설치(없으면) → 패키지 설치(environments 폴더) → 설치 확인 → 설치 화면(브라우저) 열기
set -e
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
if ! command -v uv >/dev/null 2>&1; then
  echo "[1/4] uv 설치"
  if command -v curl >/dev/null 2>&1; then curl -LsSf https://astral.sh/uv/install.sh | sh
  elif command -v wget >/dev/null 2>&1; then wget -qO- https://astral.sh/uv/install.sh | sh
  else echo "[실패] curl 또는 wget이 필요합니다."; exit 1; fi
  export PATH="$HOME/.local/bin:$PATH"
fi
uv --version
echo "[2/4] 패키지 설치 (uv sync)"
uv sync --project environments
echo "[3/4] 설치 확인 (패키지를 실제로 불러와 봄)"
if ! uv run --project environments python -m app.setup_env --imports; then
  echo "  일부 패키지 파일이 빠져 있어 캐시 없이 다시 설치합니다 (몇 분 걸림)..."
  uv sync --project environments --reinstall --no-cache
  if ! uv run --project environments python -m app.setup_env --imports; then
    echo "[실패] 다시 설치해도 위 패키지를 불러오지 못했습니다. environments/.venv 를 지운 뒤 다시 실행하세요."; exit 1
  fi
fi
echo "[4/4] 설치 화면을 브라우저에서 엽니다 (이 창을 닫으면 화면도 종료됩니다)"
exec uv run --project environments python -m app setup
