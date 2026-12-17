"""RT-DETRv4-X Manga109-s v2 boxes from the local ONNX model."""

from functools import lru_cache
from pathlib import Path
import os

import numpy as np
from PIL import Image


MODEL_PATH = Path(__file__).parent / "models" / "rtdetrv4-x-manga109s_v2" / "model.onnx"
INPUT_SIZE = 1280
FRAME_CLASS = 2
_dll_directories = []


@lru_cache(maxsize=1)
def load_session():
    if not MODEL_PATH.is_file():
        raise FileNotFoundError(f"RT-DETRv4-X v2モデルがありません: {MODEL_PATH}")
    import onnxruntime as ort
    import torch

    if "CUDAExecutionProvider" not in ort.get_available_providers():
        raise RuntimeError("RT-DETRv4-X v2にはCUDA対応ONNX Runtimeが必要です")
    if os.name == "nt":
        _dll_directories.append(os.add_dll_directory(str(Path(torch.__file__).parent / "lib")))
    ort.preload_dlls()
    options = ort.SessionOptions()
    options.log_severity_level = 3
    session = ort.InferenceSession(str(MODEL_PATH), options, providers=["CUDAExecutionProvider"])
    if "CUDAExecutionProvider" not in session.get_providers():
        raise RuntimeError("RT-DETRv4-X v2のCUDA実行を開始できませんでした")
    return session


def detect(image: Image.Image, sensitivity: int = 20):
    return detect_with_objects(image, sensitivity)[0]


def detect_with_objects(image: Image.Image, sensitivity: int = 20, include_panels: bool = True):
    session = load_session()
    opaque = Image.new("RGB", image.size, "white")
    opaque.paste(image.convert("RGB"), mask=image.getchannel("A") if image.mode == "RGBA" else None)
    resized = opaque.resize((INPUT_SIZE, INPUT_SIZE), Image.Resampling.BILINEAR)
    array = np.asarray(resized, dtype=np.float32).transpose(2, 0, 1)[None] / 255.0
    original_size = np.asarray([[image.width, image.height]], dtype=np.int64)
    labels, boxes, scores = session.run(None, {"images": array, "orig_target_sizes": original_size})
    threshold = max(.3, .55 - sensitivity * .0025)
    frames = []
    objects = []
    for label, box, score in zip(labels[0], boxes[0], scores[0]):
        if float(score) < threshold:
            continue
        left, top, right, bottom = (float(value) for value in box)
        left, right = max(0, left), min(image.width, right)
        top, bottom = max(0, top), min(image.height, bottom)
        if right - left >= 10 and bottom - top >= 10:
            bounds = (left, top, right, bottom)
            if int(label) == FRAME_CLASS and include_panels:
                frames.append({"box": bounds, "confidence": float(score)})
            elif int(label) in (0, 1, 3):
                objects.append({"type": {0: "body", 1: "text", 3: "face"}[int(label)],
                                "source": "RT-DETRv4-X v2", "confidence": float(score),
                                "polygons": [[(left, top), (right, top),
                                              (right, bottom), (left, bottom)]]})
    return frames, objects
