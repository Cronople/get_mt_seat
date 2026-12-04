"""get_mt_seat 런처·실행기 패키지.

- app.config   : 프로필 모델(JSON) · 저장소 · 기존 txt 마이그레이션
- app.notify   : 알림 채널 (Telegram / Slack / Discord / Windows 토스트)
- app.logging_setup, app.diagnostics : 로그·크래시 보존
- app.runner   : `python -m app run <프로필>` 실행 진입점
- app.ui       : `python -m app` 런처
- app.setup_env: 환경 점검·설치
- app.core     : 기존 예매 흐름 모듈 (이동만 함, 로직 변경 없음)
"""

__version__ = "2.0.0.dev0"
