#!/bin/sh
# get_mt_seat 런처 실행 (Linux). 브라우저에서 런처가 열린다.
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
if ! command -v uv >/dev/null 2>&1; then echo "uv가 없습니다. 먼저 sh linux_install.sh 를 실행하세요."; exit 1; fi
exec uv run --project environments python -m app
