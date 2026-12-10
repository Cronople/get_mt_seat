import urllib.request

import cv2 as cv
import numpy as np

from .fixed6.recognizer import inferencing, preload_inferencer  # noqa: F401  (preload_inferencer 재노출)


def recognizing(link, recog_model, logLevel):
    img = url_to_image(link)
    text = inferencing(img, recog_model, logLevel)

    return text


def url_to_image(url, timeout=10):
    # 원본 그대로 반환 (투명 배경 처리 / 리사이즈는 모델 전처리에서 수행).
    # v1(SAR) 때의 정사각형 패딩은 새 모델에 맞지 않으므로 하지 않음.
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        image = np.asarray(bytearray(resp.read()), dtype='uint8')
    image = cv.imdecode(image, cv.IMREAD_UNCHANGED)
    if image is None:
        raise ValueError(f"이미지를 디코딩할 수 없습니다: {url}")

    return image
