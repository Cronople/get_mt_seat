"""프로필 데이터 모델 (B1-① 프로필당 JSON, B2-① pydantic).

UI와 실행기가 이 모델 하나를 공유한다. 예매 흐름 모듈(app.core)은 기존과 같은
`presetData` dict를 받으므로 `to_preset_dict()`로 변환해 넘긴다 (키·값 형식 동일).

보조 모드(2026-12-04 결정)에서 쓰지 않는 기존 설정(보안문자 방식·자동 결제·구역 순회 등)은
버리지 않고 `legacy` 에 그대로 보존한다. 민감정보는 평문 저장(B3-④)이며 profiles/ 폴더 접근을
현재 사용자로 제한한다 (app.config.store).
"""
from __future__ import annotations

import re
from typing import Annotated, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEMA_VERSION = 1
LOGIN_METHODS = ["멜론", "카카오"]


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


# ---- 알림 채널 (D4-②) ----
class TelegramChannel(_Base):
    type: Literal["telegram"] = "telegram"
    enabled: bool = True
    bot_token: str = ""
    chat_id: str = ""

    @field_validator("bot_token")
    @classmethod
    def _token(cls, v: str) -> str:
        v = v.strip()
        if v and not re.fullmatch(r"\d+:[A-Za-z0-9_-]{20,}", v):
            raise ValueError("텔레그램 봇 토큰 형식이 아닙니다 (예: 123456789:AA...)")
        return v

    @field_validator("chat_id")
    @classmethod
    def _chat(cls, v: str) -> str:
        v = v.strip()
        if v and not re.fullmatch(r"-?\d+|@[A-Za-z0-9_]{5,}", v):
            raise ValueError("chat_id는 숫자(그룹은 -로 시작) 또는 @채널명이어야 합니다")
        return v


class SlackChannel(_Base):
    type: Literal["slack"] = "slack"
    enabled: bool = True
    webhook_url: str = ""

    @field_validator("webhook_url")
    @classmethod
    def _url(cls, v: str) -> str:
        v = v.strip()
        if v and not v.startswith("https://hooks.slack.com/"):
            raise ValueError("Slack 웹훅 주소는 https://hooks.slack.com/ 으로 시작해야 합니다")
        return v


class DiscordChannel(_Base):
    type: Literal["discord"] = "discord"
    enabled: bool = True
    webhook_url: str = ""

    @field_validator("webhook_url")
    @classmethod
    def _url(cls, v: str) -> str:
        v = v.strip()
        if v and not re.match(r"^https://(discord|discordapp)\.com/api/webhooks/", v):
            raise ValueError("Discord 웹훅 주소 형식이 아닙니다")
        return v


class Zone(_Base):
    """선호 구역 (2026-12-04 사용자 결정: [구역] 탭 껍데기 — 아직 실행 흐름에는 쓰이지 않고 기록만 한다).

    3×3 칸 번호 0~8 (0=무대 쪽 왼쪽 … 8=뒤쪽 오른쪽).
    start: 구역 안에서 살펴보기 시작할 위치 (첫 클릭). toward: 시작 칸에서 본 방향 칸 (두 번째 클릭, 선택).
    훑는 순서는 app/zones.py scan_order."""
    # 좌석 등급 (2026-12-08 사용자 결정): 예매창 '좌석등급/잔여석' 목록의 위에서 몇 번째 등급인지 (0=1등급 예: VIP석,
    # 1=2등급 예: 일반석, 2=3등급 예: 시야제한석, 3~ = 직접 입력). 같은 구역 이름이 여러 등급에 있어(실측 214310 '2 층 E 구역')
    # 등급 + 구역명으로 정한다. 등급이 없던 이전 기록은 1등급.
    grade: int = Field(0, ge=0, le=98)
    name: str = Field("", max_length=40)
    start: Optional[int] = Field(None, ge=0, le=8)
    toward: Optional[int] = Field(None, ge=0, le=8)
    exclude: List[int] = Field(default_factory=list, description="제외 칸 (우클릭, 그 위치의 좌석은 건너뜀)")

    @model_validator(mode="before")
    @classmethod
    def _from_cells(cls, data):
        """같은 날 잠시 쓰인 이전 형식 {cells: [...]} → 첫 칸을 시작 칸으로."""
        if isinstance(data, dict) and "cells" in data:
            data = dict(data)
            cells = data.pop("cells") or []
            data.setdefault("start", cells[0] if cells else None)
        return data

    @field_validator("name")
    @classmethod
    def _zname(cls, v: str) -> str:
        return (v or "").strip()

    @field_validator("exclude")
    @classmethod
    def _excl(cls, v: List[int]) -> List[int]:
        if any(not 0 <= c <= 8 for c in v):
            raise ValueError("제외 칸은 0~8 이어야 합니다")
        return sorted(set(v))

    @model_validator(mode="after")
    def _toward(self):
        if self.toward is not None and (self.start is None or self.toward == self.start):
            raise ValueError("방향 칸은 시작 칸을 고른 뒤 다른 칸으로 고르세요")
        if {self.start, self.toward} & set(self.exclude):
            raise ValueError("시작·방향 칸은 제외 칸이 될 수 없습니다")
        return self


NotifyChannel = Annotated[Union[TelegramChannel, SlackChannel, DiscordChannel], Field(discriminator="type")]


class Profile(_Base):
    schema_version: int = SCHEMA_VERSION
    name: str = Field(..., description="프로필명 (크롬 user-data-dir 이름으로도 쓰임)")

    # 계정
    login_method: Literal["멜론", "카카오"] = "멜론"
    login_id: str = ""
    login_pw: str = ""

    # 공연
    site: str = Field("", description="공연 상세 페이지 URL")
    date_index: Optional[int] = Field(0, ge=0, description="0 = 첫 날짜(기본). None = 날짜 선택 안 함(직접 선택, v1 호환)")
    # 2026-12-07 사용자: 회차가 여러 개면 사이트가 고르지 않아 예매하기가 '날짜와 시간을 선택' 안내창만 띄운다
    time_index: Optional[int] = Field(None, ge=0, description="회차: None = 자동(회차가 1개면 사이트가 고름) / 0 = 첫째 회차 …")

    # 좌석 수 (2026-12-08 사용자 요청): 미선택 = 1석. 2석 이상이면 연석(가로로 붙은 좌석) 여부. 자동 좌석 선택·가격(기본가 매수)에 씀
    seat_count: int = Field(1, ge=1, le=8, description="고를 좌석 수")
    adjacent: bool = Field(False, description="연석 (같은 줄에 가로로 붙은 좌석, 2석 이상일 때)")

    # 감시
    open_check_interval: float = Field(0.2, ge=0.1, le=5, description="예매 오픈 감지 간격(초, 페이지 읽기만)")
    open_watch: Literal["즉시", "간격"] = Field("즉시", description="즉시: 페이지 변화·오픈 시각 타이머로 바로 감지 / 간격: open_check_interval 마다 확인")
    # 테스트 전용 (2026-12-07 사용자 요청): 오픈을 감지하면 [예매하기]를 프로그램이 1번 누른다. 평소에는 사용자가 직접 누른다.
    test_click_reserve: bool = Field(False, description="테스트: 오픈 감지 시 예매하기 자동 클릭 (1번)")
    # 테스트 전용 (2026-12-08 사용자 요청): 예매창 보안문자를 OCR(recognize_word)로 읽어 로그에만 표시. 입력·제출은 하지 않는다.
    captcha_display: bool = Field(False, description="테스트: 보안문자를 읽어 로그에 표시 (입력은 직접)")
    # 테스트 전용 (2026-12-08 사용자 요청): 보안문자 창의 '좌석 먼저 확인하고 나중에 입력하기'를 눌러 구역·좌석 단계를 시험.
    # 보안문자를 채우거나 제출하지 않는다 (12/4 결정 유지 — 2026-12-08 자동 채우기·제출 요청은 거절).
    captcha_later: bool = Field(False, description="테스트: 보안문자 '나중에 입력'을 눌러 좌석 화면으로 (결제 전 입력은 직접)")
    # 테스트 전용 (2026-12-08 사용자 결정 — 12/4 '구역·좌석 클릭 없음'을 바꿈): [구역] 탭 목록대로 등급 → 구역 → 선호 위치 순서로
    # 선택 가능 좌석 1석을 누른다. [좌석 선택 완료]는 누르지 않는다.
    auto_seat: bool = Field(False, description="테스트: [구역] 탭대로 구역·좌석 자동 선택 (좌석 선택 완료는 직접)")
    # 2026-12-08 사용자 요청 '결제 단계 테스트': 고른 좌석이 있으면 [좌석 선택 완료]를 1번 누름. 보안문자 자동 입력·제출은
    # 하지 않는다 (부정예매 방지 장치 — 결제 전 보안문자도 사용자가 직접)
    auto_next: bool = Field(False, description="테스트: 좌석 선택 완료 자동 클릭 (고른 좌석이 있으면 1번)")
    # 테스트 전용 (2026-12-08 사용자 요청 '결제 시퀀스'): 결제 단계 화면이 바뀔 때마다 스크린샷·구조·사용자 클릭·안내창 문구를
    # 로그 폴더에 기록 (사용자가 직접 진행할 때 실제 화면 구조를 모으기 위함 — 누르지 않음)
    pay_record: bool = Field(False, description="테스트: 결제 단계 화면 기록 (누르지 않음)")
    # 테스트 전용 (2026-12-08 사용자 요청 '결제 시퀀스'): 가격(기본가, 고른 매수) → 다음 → 수령 방법(배송>모바일>현장) →
    # 주문자·배송지 확인(비면 알림) → 결제 수단 1·2순위 → 전체 동의. 결제하기는 auto_pay_final 을 따로 켰을 때만 (실제 주문이 생김)
    auto_pay: bool = Field(False, description="테스트: 결제 단계 자동 진행 (결제하기 직전까지)")
    auto_pay_final: bool = Field(False, description="테스트: 결제하기 자동 클릭 (실제 주문이 생김)")
    # 결제 수단 우선순위 (2026-12-08 사용자 요청): 1순위가 안 되면 2순위. 결제 시퀀스에서 씀
    pay_method_1: Literal["무통장 입금", "카카오페이 머니", "카카오페이 카드"] = Field("무통장 입금", description="결제 수단 1순위")
    pay_method_2: Literal["없음", "무통장 입금", "카카오페이 머니", "카카오페이 카드"] = Field("카카오페이 머니", description="결제 수단 2순위")
    headless: bool = Field(False, description="크롬을 화면 없이 실행 (테스트용 — 보안문자·좌석은 직접 볼 수 없음)")
    seat_watch_interval: float = Field(1.0, ge=0.5, le=30, description="좌석 표시 감지 간격(초, 읽기만)")
    seat_notify_cooldown: int = Field(30, ge=5, le=600, description="좌석 알림 최소 간격(초)")

    memo: str = Field("", description="선호 구역·좌석·결제 메모 (표시용)")
    zones: List[Zone] = Field(default_factory=list, description="선호 구역 목록 (위가 우선, [테스트] 구역·좌석 자동 선택에서 씀)")
    notify: List[NotifyChannel] = Field(default_factory=list)

    # 보조 모드에서 쓰지 않는 기존 설정 원본 (주석 처리된 기능용으로 보존)
    legacy: Dict[str, object] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("프로필명을 입력하세요")
        if re.search(r'[<>:"/\\|?*]', v) or v.endswith("."):
            raise ValueError('프로필명에 < > : " / \\ | ? * 와 끝의 . 은 쓸 수 없습니다')
        return v

    @field_validator("site")
    @classmethod
    def _site(cls, v: str) -> str:
        v = (v or "").strip()
        if v and not re.match(r"^https?://", v):
            raise ValueError("공연 페이지 주소는 http(s):// 로 시작해야 합니다")
        return v

    def active_channels(self):
        return [c for c in self.notify if c.enabled]

    # ---- 예매 흐름 모듈(app.core)로 넘길 기존 형식 ----
    def to_preset_dict(self, log_level: int = 2) -> dict:
        tg = next((c for c in self.notify if isinstance(c, TelegramChannel) and c.enabled), None)
        d = {
            "profile": self.name,
            "headlessCheck": "0",
            "loginMethod": self.login_method,
            "id": self.login_id,
            "pw": self.login_pw,
            "site": self.site,
            "date": "" if self.date_index is None else str(self.date_index),
            "telegramBot": tg.bot_token if tg else "",
            "telegramChannel": tg.chat_id if tg else "",
            "logLevel": log_level,
        }
        # 비활성 기능이 참조하던 키는 legacy 원본 값으로 채워 둔다 (형식 유지)
        for k in ("repeat", "alreadySeletedSeatLimit", "device", "payment", "bank", "phonenum", "birth"):
            d[k] = str(self.legacy.get(k, ""))
        d["sectorList"] = list(self.legacy.get("sectorList", []))
        return d
