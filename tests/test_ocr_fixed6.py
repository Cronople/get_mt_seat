"""[비활성] 보안문자 OCR(app/core/fixed6) 검증 — 테스트 단계에서만 (2026-12-07 사용자 결정).

제품 흐름은 OCR 을 import 하지 않는다. 의존성(onnxruntime·opencv·numpy)은 기본 설치(uv sync)에 포함.
실제 보안문자 샘플: tests/ocr_samples/ (파일 이름 = 정답). 다른 폴더는 tools/check_ocr.py <이미지 폴더> 로 확인.
"""
import re
from pathlib import Path

import pytest

import cv2
import numpy as np

from app.core import recognize_word

ROOT = Path(__file__).resolve().parents[1]
SIX_UPPER = re.compile(r"^[A-Z]{6}$")
SAMPLES = Path(__file__).resolve().parent / "ocr_samples"


@pytest.fixture(scope="module")
def model():
    return recognize_word.preload_inferencer("cpu", 4)


def _captcha_like(text="ABCDEF", alpha=True):
    """흰 배경이 투명(BGRA)인 글자 이미지 — 멜론 captchaImg 와 같은 형태."""
    img = np.zeros((80, 280, 4 if alpha else 3), np.uint8)
    if not alpha:
        img[:] = 255
    cv2.putText(img, text, (10, 60), cv2.FONT_HERSHEY_SIMPLEX, 2, (0, 0, 0, 255)[: img.shape[2]], 4)
    return img


def test_product_code_does_not_import_ocr():
    """제품 흐름에서 OCR 을 불러오는 곳은 assist 의 [테스트] 보안문자 표시(함수 안, 토글 켰을 때만) 하나뿐 (비활성 v1 ticketSearch 제외)."""
    hits = []
    for p in (ROOT / "app").rglob("*.py"):
        rel = p.relative_to(ROOT).as_posix()
        if rel.startswith("app/core/fixed6/") or rel in ("app/core/recognize_word.py", "app/core/ticketSearch.py"):
            continue
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            s = line.strip()
            if s.startswith("#"):
                continue
            if re.search(r"\b(import|from)\b.*\b(recognize_word|fixed6|mmocr_fixed)\b", s):
                hits.append((rel, line))
    assert [(r, ln.strip()) for r, ln in hits] == [
        ("app/core/assist.py", "from . import recognize_word   # 토글을 켰을 때만 불러옴 (평소 실행에는 OCR 이 안 올라옴)")]
    assert hits[0][1].startswith("        ")   # 모듈 맨 위가 아니라 함수 안


def test_importing_app_does_not_load_ocr():
    """앱을 불러오기만 해서는 OCR(onnxruntime) 이 올라오지 않는다 (토글을 켠 실행에서만)."""
    import subprocess
    import sys
    code = ("import sys, app.core.assist, app.runner, app.web.pages; "
            "print(any(m == 'onnxruntime' or m.endswith('recognize_word') for m in sys.modules))")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert out.stdout.strip().splitlines()[-1:] == ["False"], out.stderr[-500:]


def test_preload_and_output_shape(model):
    assert model.sess.get_providers()[0] == "CPUExecutionProvider"
    text = recognize_word.inferencing(_captcha_like(), model, 4)
    assert SIX_UPPER.match(text), text


def test_transparent_background_is_white(model):
    """투명 배경(BGRA) 과 흰 배경(BGR) 이 같은 전처리 결과가 되어야 한다 (학습 데이터와 동일)."""
    a = model.preprocess(_captcha_like(alpha=True))
    b = model.preprocess(_captcha_like(alpha=False))
    assert a.shape == (1, model.h, model.w)
    assert np.abs(a - b).max() <= 1


def test_recognizing_from_url(model, tmp_path):
    """제품 호출부(ticketSearch.solvingCaptcha)와 같은 경로: captchaImg src(URL) → recognizing."""
    p = tmp_path / "cap.png"
    cv2.imwrite(str(p), _captcha_like())
    text = recognize_word.recognizing(p.as_uri(), model, 4)
    assert SIX_UPPER.match(text), text


def test_bad_image_raises(tmp_path):
    p = tmp_path / "bad.png"
    p.write_bytes(b"not an image")
    with pytest.raises(ValueError):
        recognize_word.url_to_image(p.as_uri())


def test_real_captcha_samples(model):
    """실제 멜론 보안문자 샘플(사용자 제공 6장, 2026-12-07 기준 6/6). 파일 이름 = 정답, 제품 경로(URL→recognizing) 그대로."""
    files = sorted(SAMPLES.glob("*.png"))
    assert len(files) >= 6
    wrong = {p.stem: recognize_word.recognizing(p.as_uri(), model, 4) for p in files}
    wrong = {k: v for k, v in wrong.items() if v != k}
    assert wrong == {}
