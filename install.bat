@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo [1/3] uv 확인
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

echo [2/3] 패키지 설치 (uv sync)
uv sync
if errorlevel 1 goto :fail_sync

echo [3/3] 설치 화면을 브라우저에서 엽니다 (이 창을 닫으면 화면도 종료됩니다)
uv run python -m app setup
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
