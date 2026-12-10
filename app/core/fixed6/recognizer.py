"""보안문자(대문자 6글자) 인식 - Fixed6 v2 ONNX 모델

의존성: onnxruntime (GPU 사용 시 onnxruntime-gpu), numpy, opencv-python
torch / mmcv / mmocr 는 필요 없습니다.

기존 mmocr_fixed/inference_word.py 와 같은 함수 이름·인자를 제공합니다.
    inferencer = preload_inferencer("cpu", logLevel)      # 또는 "cuda" / "cuda:0"
    text = inferencing(img, inferencer, logLevel)          # img: cv2 이미지 (BGRA/BGR/GRAY, 원본 그대로)
"""
import json
import os
import time

import cv2
import numpy as np
import onnxruntime as ort

MODEL_DIR = os.path.dirname(os.path.abspath(__file__))
MODEL_PATH = os.path.join(MODEL_DIR, "fixed6.onnx")


def to_gray_on_white(img):
    """BGRA/BGR/GRAY -> 흰 배경 흑백. 투명 영역은 알파 합성으로 흰색 처리 (학습 데이터와 동일)"""
    if img.ndim == 3 and img.shape[2] == 4:
        bgr = img[:, :, :3].astype(np.float32)
        a = img[:, :, 3:4].astype(np.float32) / 255.0
        img = np.clip(bgr * a + 255.0 * (1 - a) + 0.5, 0, 255).astype(np.uint8)
    if img.ndim == 3:
        img = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return img


class CaptchaRecognizer:
    def __init__(self, model_path=MODEL_PATH, providers=None, threads=None):
        with open(os.path.splitext(model_path)[0] + ".json", encoding="utf-8") as f:
            meta = json.load(f)
        self.alphabet = meta["alphabet"]
        self.h, self.w = meta["input"]["height"], meta["input"]["width"]
        so = ort.SessionOptions()
        if threads:
            so.intra_op_num_threads = threads
        self.sess = ort.InferenceSession(model_path, so, providers=providers or ["CPUExecutionProvider"])

    def preprocess(self, img):
        g = to_gray_on_white(img)
        return cv2.resize(g, (self.w, self.h), interpolation=cv2.INTER_AREA).astype(np.float32)[None]

    def predict_batch(self, imgs):
        """[img, ...] -> [(text, mean_score, [char_scores x6]), ...]"""
        probs = self.sess.run(None, {"input": np.stack([self.preprocess(i) for i in imgs])})[0]
        out = []
        for p in probs:
            idx = p.argmax(-1)
            cs = p[np.arange(len(idx)), idx]
            out.append(("".join(self.alphabet[i] for i in idx), float(cs.mean()), [float(v) for v in cs]))
        return out

    def predict(self, img):
        return self.predict_batch([img])[0]


def _providers(device_name):
    if device_name and str(device_name).startswith("cuda"):
        if "CUDAExecutionProvider" in ort.get_available_providers():
            dev = str(device_name).split(":")[1] if ":" in str(device_name) else "0"
            return [("CUDAExecutionProvider", {"device_id": int(dev)}), "CPUExecutionProvider"]
        print("onnxruntime-gpu 가 없어 CPU 로 실행합니다.")
    return ["CPUExecutionProvider"]


def preload_inferencer(device_name="cpu", logLevel=4):
    """모델을 불러오고 한 번 실행해 둠 (첫 호출 지연 제거)"""
    rec = CaptchaRecognizer(providers=_providers(device_name))
    rec.predict(np.full((80, 280), 255, np.uint8))
    if logLevel <= 3:
        print("보안문자 모델 로드:", rec.sess.get_providers()[0])
    return rec


def inferencing(img, inferencer, logLevel=4):
    start_time = time.time()
    text, score, char_scores = inferencer.predict(img)
    if logLevel <= 3:
        print("보안문자 추론 소요 시간 ", time.time() - start_time, " 최저 글자 신뢰도 ", round(min(char_scores), 3))
    return text
