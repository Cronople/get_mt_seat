# get_mt_seat — 멜론티켓 예매 보조 프로그램 (v2)

예매 오픈 순간을 놓치지 않도록 **준비와 알림만 해 주는** 보조 프로그램입니다.
예매하기 클릭, 보안문자 입력, 좌석 선택, 결제는 **모두 사용자가 직접** 합니다. Windows · macOS · Linux 지원.

| 프로그램이 하는 일 | 사용자가 하는 일 |
|---|---|
| 크롬 열기 → 공연 페이지 → 공지 팝업 닫기 → 로그인 | 카카오 2차 인증 등 |
| 열린 페이지에서 '예매하기' 버튼이 생기는지 확인 (**새로고침 없음**, 화면 읽기만) | |
| 오픈되면 설정한 날짜 선택 → 🔔 "예매하기를 누르세요" | **예매하기 클릭** |
| 보안문자 창이 뜨면 🔔 | **보안문자 입력** |
| *지금 보이는* 좌석 배치도에 선택 가능한 좌석이 생기면 🔔 (구역을 돌아가며 클릭하지 않음) | **구역·좌석 선택, 다음 단계, 결제** |

알림: 텔레그램 · Slack 웹훅 · Discord 웹훅 (여러 개 동시 사용 가능)

## 설치 (처음 한 번)

아나콘다·Python·CUDA를 따로 설치할 필요가 없습니다 (uv가 Python까지 받아 프로젝트 안에 설치).

| OS | 실행할 파일 | 비고 |
|---|---|---|
| Windows | `windows_install.bat` 더블클릭 | |
| macOS | `mac_install.command` 더블클릭 | 처음 한 번은 **우클릭 → 열기** (인터넷에서 받은 파일 보호 때문) |
| Linux | 터미널에서 `sh linux_install.sh` | |

설치 스크립트는 ① uv 설치(없으면) ② 패키지 설치(`uv sync --project environments`) ③ **설치 화면을 브라우저로 엽니다**.
패키지 목록(`pyproject.toml`·`uv.lock`)과 가상환경(`.venv`)은 `environments/` 폴더에 있습니다.
설치 화면에서: OS 자동 감지 → 환경 점검(크롬·드라이버 등, 문제가 있으면 OS에 맞는 해결 방법 표시) → **바로가기 만들기** → 런처로 이동.

- 크롬이 없어도 동작합니다 (Selenium이 Chrome for Testing을 자동으로 받아 사용). 로그인 유지 등을 위해 일반 크롬 설치를 권장합니다.
- 리눅스의 snap 크롬/크로미움은 Selenium과 잘 맞지 않아 점검에서 경고합니다.

## 실행

바로가기, 또는 `windows_run.bat`(Windows) / `mac_run.command`(macOS) / `sh linux_run.sh`(Linux).
런처가 **브라우저 탭**으로 열립니다. 함께 뜨는 콘솔 창을 닫으면 런처가 종료됩니다.

화면 (Apple 스타일, 라이트·다크는 시스템 설정을 따름 — 시안: `../docs/design/`):
- **왼쪽 프로필 목록**: ＋ 새 프로필, 우클릭(좁은 화면은 ⋯)으로 이름 변경 · 복제 · 삭제. 실행 중이면 **현재 단계(n/5)와 경과 시간** 표시
  - 창이 좁으면(≤860px) 목록은 왼쪽 **☰ 버튼으로 여는 서랍**, 휴대폰 너비(≤700px)는 아래쪽 탭바(설정 · 실행 · 설치·환경)
- 상단 **[설정 | 구역 | 실행]** 전환
  - **설정**: 계정(보기 → [편집]을 누르면 버튼이 사라지고 [저장]하면 다시 나타남) · 공연(주소, [사이트 열기] — 주소가 없으면 멜론티켓 홈, 날짜 — 첫째·둘째·셋째 날 또는 직접 입력, 고르지 않으면 첫째 날) · 알림(텔레그램·Slack·Discord 스위치, 켜면 입력칸, 테스트 알림) · 고급(감지 간격, 메모, 자세한 로그). `Ctrl+S`(맥 `⌘S`) 저장, 잘못 입력하면 칸 아래 빨간 글씨
  - **구역** (기록용 — 아직 실행에는 쓰이지 않음): 구역명 + 3×3 선호 위치(위쪽이 무대 — 첫 클릭 시작 칸(하늘색), 두 번째 클릭 방향 칸(남색·화살표), 우클릭 제외 칸(어두운 빨강, 그 위치 좌석은 건너뜀))를 [목록에 추가], 순서 바꾸기·삭제. 'i'에 올리면 10×10 좌석을 살펴보는 순서 미리보기(`app/zones.py`). 프로필에 `zones` 로 저장
  - 로그인 방식은 고른 쪽만 색으로 표시 (멜론 초록 · 카카오 노랑)
  - 저장하지 않은 채 다른 프로필·화면으로 가려 하면 이동을 막고 [저장] 버튼이 흔들리며 위에 **[저장하고 이동]**이 뜹니다 (버리려면 [되돌리기])
  - **실행**: [시작]/[중지], 상태 카드(지금 할 일 · 경과 시간 · 5단계 진행 막대 — 직접 할 차례면 주황), 로그(**최신이 위**, 모두/경고·오류/오류 필터), 로그 폴더 · 오류 보고서
  - 중지하면 정상 종료를 요청하고(로그에 "중지됨"), 3초 안에 끝나지 않으면 강제 종료합니다. **크롬 창은 남습니다**
- **설치·환경**: 다시 점검, 패키지 업데이트, 바로가기(지금 있는지 표시 · 티켓 아이콘), v1 설정(txt) 가져오기
- **⏻ 종료**: 확인 후 런처를 끄고 **열린 런처 탭을 모두 닫습니다** (브라우저가 막으면 "이 탭은 닫아도 됩니다" 화면)
- 런처를 다시 실행하면 이미 떠 있는 런처를 엽니다 (중복 실행 안 됨). 화면 탭도 없고 실행 중인 감시도 없으면 15분 뒤 자동 종료합니다.

### 런처 보안

프로필에 비밀번호·토큰이 있으므로 런처는 **이 PC(127.0.0.1)에서만** 열리고, 실행할 때마다 새 접속 토큰을 만듭니다.
토큰 없이 접속하거나, 다른 웹사이트에서 보낸 요청(Origin)·다른 호스트 이름(Host)은 거부됩니다.

## 파일 위치

사용자 데이터는 OS 표준 위치에 저장됩니다 (프로그램 폴더는 읽기 전용이어도 됨).

| OS | 데이터 폴더 |
|---|---|
| Windows | `%LOCALAPPDATA%\get_mt_seat` |
| macOS | `~/Library/Application Support/get_mt_seat` |
| Linux | `~/.local/share/get_mt_seat` |

| 하위 경로 | 내용 |
|---|---|
| `profiles/<이름>.json` | 프로필. **비밀번호·토큰이 평문** — 폴더 접근은 현재 사용자로 제한 (Windows icacls / 그 외 700) |
| `logs/<이름>/run.log` | 실행 로그 (1MB × 5개 회전). 비밀번호·토큰은 `****`로 가림 |
| `logs/<이름>/*-crash.txt`, `*-error.png` | 오류 보고서(traceback + 마지막 로그 200줄), 오류 시 브라우저 스크린샷 |
| `chrome/<이름>/` | 크롬 프로필 (로그인 유지). Windows에서 v1의 `C:\user_data\<이름>` 이 있으면 그것을 계속 사용 |

## 명령줄

프로그램 폴더에서 (`--project environments` 대신 환경변수 `UV_PROJECT=environments` 를 써도 됨):

```
uv sync --project environments       # 패키지 설치·업데이트
uv run --project environments python -m app                 # 런처 (브라우저)
uv run --project environments python -m app setup           # 설치·환경 화면
uv run --project environments python -m app run <프로필> -l 2   # 런처 없이 실행 (로그 레벨 1~4)
uv run --project environments python -m app migrate         # 프로그램 폴더의 data/*.txt(v1) → 프로필 JSON
uv run --project environments python -m app.setup_env       # 콘솔 환경 점검
uv run --project environments pytest   # 단위 테스트 (설정: pytest.ini)
uv run --project environments python tests/e2e/run_e2e.py [이름 일부] [-j 4]  # 실제 크롬 + 가짜 공연 페이지로 보조 흐름 확인 (기본 4개씩 동시, 약 3분)
uv run --project environments python tests/e2e/run_web_e2e.py   # 웹 런처를 실제 크롬으로 조작해 전체 흐름 확인
```

환경변수: `GMS_DATA`(데이터 폴더 변경) · `GMS_NO_BROWSER=1`(브라우저 자동 열기 끔) · `GMS_PORT` · `GMS_IDLE_EXIT`(초)

CI: `.github/workflows/ci.yml` — Windows · macOS · Ubuntu에서 점검·테스트·e2e (리눅스는 xvfb).

## 코드 구조

```
app/
  __main__.py      진입점 (런처 / setup / run / migrate)
  web/             웹 UI (NiceGUI): server.py 서버·수명 관리, security.py 접근 검사, pages.py 런처·설치 화면, theme.css 스타일
  procs.py         실행기 프로세스 관리 (출력 수집, 정상 종료 → 강제 종료)
  runner.py        실행기: 프로필 로드 → 로그·알림 → 크롬 → 보조 흐름 (종료 신호 처리)
  config/          프로필 모델(pydantic) · JSON 저장소 · v1 txt 변환
  notify.py        알림 채널 (POST, 타임아웃·재시도, 실패해도 흐름 유지)
  logging_setup.py 로그 (콘솔 + 회전 파일, 비밀값 가림)
  diagnostics.py   오류 보고서 · 스크린샷 · excepthook
  setup_env.py     OS 감지·환경 점검·OS별 안내
  shortcuts.py     바로가기 (Windows .lnk / macOS .app / Linux .desktop)
  paths.py         OS 표준 데이터 위치
  core/
    assist.py      ★ 예매 보조 흐름
    ticketPage.py  로그인·날짜 선택 (v1 코드)
    essentialDef.py 공통 함수 (printL·send_message 는 logging·notify 로 연결)
    flow.py, ticketSearch.py, ticketPay.py, preset.py
                   [비활성화] v1 자동 예매 기능 — 원본 보존, 주석 처리, import 하지 않음
    recognize_word.py, fixed6/
                   [비활성화] 보안문자 OCR (ONNX) — 제품 흐름에서 쓰지 않음, 테스트 단계에서만 검증
                   (tests/test_ocr_fixed6.py · 샘플 tests/ocr_samples/ · tools/check_ocr.py)
legacy_ui/, legacy_setup/   v1 설정 화면(QML)·conda 설치 스크립트 (보존용)
tests/             단위 테스트 · e2e (가짜 공연 사이트)
windows_* / mac_* / linux_*   OS별 install·run 스크립트 (.bat · .command · .sh)
environments/      pyproject.toml · uv.lock · .venv (패키지 목록과 가상환경)
pytest.ini         테스트 설정
```

## v1에서 바뀐 점

- 기능: 자동 예매 → 예매 보조. 보안문자 OCR, 예매하기 자동 클릭, 구역 순회·좌석 자동 클릭, 자동 결제, headless 실행은 **주석 처리로 비활성화**(코드는 보존)
- 설정 창 2개(QML) + `_run.bat` → 브라우저 런처 하나 (Windows·macOS·Linux 공통)
- `data/*_data.txt` + `*_sector.txt` → 프로필 JSON 하나 (가져오기 지원, 안 쓰는 v1 값은 `legacy` 항목에 보존)
- conda 환경 4개 + bat 6개 → uv 환경 1개 + OS별 install 스크립트 + 설치 화면
- `print`/`printL` → `logging` (파일 로그), 맨몸 `except:` → 구체적 예외 + 로그
- 텔레그램 GET(토큰·본문을 URL에 그대로) → 알림 모듈(POST·인코딩·타임아웃·재시도·다채널)

## 아이콘

`app/assets/icon.ico` (+ 변환한 `icon.png`·`icon.icns`): 사용자가 제공한 "cinema ticket" 아이콘 (파일명 `free-icon-cinema-ticket-17557483`, Flaticon 무료 아이콘으로 보임).
Flaticon 무료 라이선스는 출처 표기가 필요할 수 있으니 배포 전에 원 라이선스를 확인하세요.
