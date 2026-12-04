# ocr/ — [비활성화] v1 보안문자 OCR (보존용)

2026-12-04 예매 보조 모드로 전환하면서 사용을 멈춘 v1 보안문자 판독 코드를 원본 그대로 모아 둔 폴더입니다.
보조 프로그램(`app/`)은 이 폴더를 import 하지 않으며, 설치(`uv sync`)에도 OCR 의존성(torch/mmcv/mmocr)은 포함되지 않습니다.

| 파일 | 원래 위치 |
|---|---|
| `mmocr_fixed/` | `buildfolder/mmocr_fixed/` |
| `recognize_word.py` | `buildfolder/recognize_word.py` |

- 코드 내용은 바꾸지 않았습니다 (import 줄과 비활성화 머리말만 v2 정리 과정에서 추가됨). 내부의 `buildfolder/...` 경로도 원본 그대로입니다.
- 학습 가중치(`mmocr_fixed/save/`)는 git에 포함되지 않습니다.
- 결정 기록: settle_in `docs/DECISIONS.md` "방향 전환: 자동 예매 → 예매 보조 프로그램"
