"""[비활성] 보안문자 OCR(app/core/fixed6) 정확도 확인 — 테스트 단계 전용 (제품 흐름에서는 쓰지 않음).

정답은 파일 이름에서: 이름에 대문자 6글자 묶음이 있으면 그것 (예: ABCDEF.png, ABCDEF_01.png).
정답이 없는 이미지는 읽은 결과와 신뢰도만 보여 준다.
제품 코드(app/core/recognize_word.py)를 그대로 쓴다: url_to_image → inferencing / 신뢰도는 같은 모델의 predict.

    uv run python tools/check_ocr.py <이미지 폴더> [--min-score 0.6] [--device cpu]
    (예: tests/ocr_samples)

--min-score: 최저 글자 신뢰도가 이보다 낮으면 '새로고침 대상'으로 센다 (오답 제출을 얼마나 줄이는지 볼 때).
"""
from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.core import recognize_word  # noqa: E402

LABEL = re.compile(r"(?<![A-Z])[A-Z]{6}(?![A-Z])")
EXTS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--min-score", type=float, default=0.0)
    ap.add_argument("--device", default="cpu")
    a = ap.parse_args()
    files = sorted(p for p in Path(a.folder).iterdir() if p.suffix.lower() in EXTS)
    if not files:
        print("이미지가 없습니다:", a.folder)
        return 1
    model = recognize_word.preload_inferencer(a.device, 4)
    n = ok = skip = skip_wrong = labeled = 0
    times = []
    for p in files:
        img = recognize_word.url_to_image(p.resolve().as_uri())
        t0 = time.perf_counter()
        text, _, cs = model.predict(img)
        times.append(time.perf_counter() - t0)
        low = min(cs)
        m = LABEL.search(p.stem)
        want = m.group(0) if m else None
        mark = "  "
        n += 1
        if want:
            labeled += 1
            right = text == want
            ok += right
            mark = "O " if right else "X "
        if low < a.min_score:
            skip += 1
            skip_wrong += bool(want and text != want)
            mark += "(새로고침) "
        print(f"{mark}{p.name}: {text}  최저 신뢰도 {low:.3f}" + (f"  정답 {want}" if want and text != want else ""))
    print(f"\n이미지 {n}장 · 평균 추론 {1000 * sum(times) / len(times):.1f}ms")
    if labeled:
        print(f"정확도 {ok}/{labeled} = {100 * ok / labeled:.1f}%")
    if a.min_score:
        print(f"최저 신뢰도 < {a.min_score}: {skip}장 새로고침 (그중 오답이었던 것 {skip_wrong}장)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
