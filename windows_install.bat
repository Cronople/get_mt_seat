@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
rem 패키지 목록(pyproject.toml·uv.lock)과 가상환경(.venv)은 environments 폴더에 있다 (2026-12-08)

echo [1/4] uv 확인
where uv >nul 2>nul
if errorlevel 1 (
    echo   uv가 없어 설치합니다...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
    if errorlevel 1 goto :fail_uv
    set "PATH=%USERPROFILE%\.local\bin;%PATH%"
    where uv >nul 2>nul
    if errorlevel 1 goto :fail_uv
)
uv --version

echo [2/4] 패키지 설치 (uv sync)
uv sync --project environments
if errorlevel 1 goto :fail_sync

echo [3/4] 설치 확인 (패키지를 실제로 불러와 봄)
uv run --project environments python -m app.setup_env --imports
if errorlevel 1 (
    echo   일부 패키지 파일이 빠져 있어 캐시 없이 다시 설치합니다 ^(몇 분 걸림^)...
    uv sync --project environments --reinstall --no-cache
    if errorlevel 1 goto :fail_sync
    uv run --project environments python -m app.setup_env --imports
    if errorlevel 1 goto :fail_verify
)

echo [4/4] 설치 화면을 브라우저에서 엽니다 (이 창을 닫으면 화면도 종료됩니다)
uv run --project environments python -m app setup
if errorlevel 1 pause
exit /b 0

:fail_uv
echo.
echo [실패] uv 설치에 실패했습니다. 인터넷 연결을 확인하거나 https://docs.astral.sh/uv/ 의 설치 방법을 따르세요.
pause
exit /b 1

:fail_sync
echo.
echo [실패] 패키지 설치(uv sync)에 실패했습니다. 위 오류 메시지를 확인하세요.
pause
exit /b 1

:fail_verify
echo.
echo [실패] 다시 설치해도 위 패키지를 불러오지 못했습니다. 백신이 설치 파일을 막는지 확인하고,
echo        environments\.venv 폴더를 지운 뒤 다시 실행하세요.
pause
exit /b 1
