@echo off
chcp 65001 >nul
cd /d "%~dp0"
where uv >nul 2>nul
if errorlevel 1 (
    echo uv가 없습니다. 먼저 windows_install.bat 을 실행하세요.
    pause
    exit /b 1
)
echo 런처가 브라우저에서 열립니다. 이 창을 닫으면 런처가 종료됩니다.
uv run --project environments python -m app
if errorlevel 1 pause
