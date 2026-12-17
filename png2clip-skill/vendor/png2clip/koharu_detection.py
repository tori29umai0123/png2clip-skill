"""Turn Koharu Layout HighRes panel instance masks into editable polygons."""

import warnings
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image

from panel_geometry import panel_from_polygons


MODEL_DIR = Path(__file__).parent / "models" / "koharu-layout-highres"
INPUT_SIZE = 1920
PANEL_CLASS = 3


@lru_cache(maxsize=1)
def load_model():
    import torch
    weights = MODEL_DIR / "model.safetensors"
    if not weights.is_file():
        raise FileNotFoundError(f"モデルがありません: {weights}")
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA対応のPyTorchが必要です。現在はCPU版のためGPU解析できません")
    from rfdetr import RFDETRSeg2XLarge
    from rfdetr.config import PretrainWeightsCompatibilityWarning
    from safetensors.torch import load_file
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", PretrainWeightsCompatibilityWarning)
        model = RFDETRSeg2XLarge(pretrain_weights=None, resolution=INPUT_SIZE,
                                 num_select=160, num_classes=4)
    model.model.model.load_state_dict(load_file(str(weights), device="cpu"), strict=True)
    model.model.class_names = ["text", "onomatopoeia", "bubble", "panel"]
    model.model.device = torch.device("cuda")
    return model


def _straight_rectangle(binary):
    rows, columns = np.where(binary)
    if len(rows) < 16:
        return None
    top, bottom = int(rows.min()), int(rows.max())
    left, right = int(columns.min()), int(columns.max())
    width, height = right - left + 1, bottom - top + 1
    if min(width, height) < 10:
        return None
    sample_rows = np.arange(top + height // 10, bottom - height // 10 + 1)
    sample_columns = np.arange(left + width // 10, right - width // 10 + 1)
    row_mask = binary[sample_rows]
    column_mask = binary[:, sample_columns]
    if not row_mask.any(axis=1).all() or not column_mask.any(axis=0).all():
        return None
    edges = (np.argmax(row_mask, axis=1),
             binary.shape[1] - 1 - np.argmax(row_mask[:, ::-1], axis=1),
             np.argmax(column_mask, axis=0),
             binary.shape[0] - 1 - np.argmax(column_mask[::-1], axis=0))
    def dominant_edge(edge, dimension):
        radius = max(1, round(dimension * .005))
        counts = np.bincount(edge)
        support = np.convolve(counts, np.ones(2 * radius + 1, dtype=int), mode="same")
        position = int(np.argmax(support))
        if support[position] < len(edge) * .5:
            return None
        return int(np.median(edge[np.abs(edge - position) <= radius]))

    estimates = [dominant_edge(edge, dimension) for edge, dimension in
                 zip(edges, (width, width, height, height))]
    if any(estimate is None for estimate in estimates):
        return None
    rect_left, rect_right, rect_top, rect_bottom = estimates
    if rect_right <= rect_left or rect_bottom <= rect_top:
        return None
    interior = binary[rect_top:rect_bottom + 1, rect_left:rect_right + 1]
    if interior.mean() < .85:
        return None
    return [(rect_left, rect_top), (rect_right, rect_top),
            (rect_right, rect_bottom), (rect_left, rect_bottom)]


def _frame_rectangle(binary, grayscale, fallback):
    import cv2

    rows, columns = np.where(binary)
    top, bottom = int(rows.min()), int(rows.max())
    left, right = int(columns.min()), int(columns.max())
    width, height = right - left + 1, bottom - top + 1
    if min(width, height) < 40:
        return fallback
    middle_rows = np.arange(top + height // 10, bottom - height // 10 + 1)
    middle_columns = np.arange(left + width // 10, right - width // 10 + 1)
    row_mask = binary[middle_rows]
    column_mask = binary[:, middle_columns]
    outlines = ((np.argmax(row_mask, axis=1), middle_rows, width),
                (binary.shape[1] - 1 - np.argmax(row_mask[:, ::-1], axis=1), middle_rows, width),
                (np.argmax(column_mask, axis=0), middle_columns, height),
                (binary.shape[0] - 1 - np.argmax(column_mask[::-1], axis=0), middle_columns, height))
    for edge, coordinates, dimension in outlines:
        if np.ptp(edge) < dimension * .04:
            continue
        correlation = np.corrcoef(edge, coordinates)[0, 1]
        if abs(correlation) > .9:
            return fallback
    margin = max(4, round(min(width, height) * .04))
    crop_left, crop_top = max(0, left - margin), max(0, top - margin)
    crop_right = min(grayscale.shape[1], right + margin + 1)
    crop_bottom = min(grayscale.shape[0], bottom + margin + 1)
    edges = cv2.Canny(grayscale[crop_top:crop_bottom, crop_left:crop_right], 60, 150)
    segments = cv2.HoughLinesP(edges, 1, np.pi / 720, 18,
                               minLineLength=max(16, round(min(width, height) * .12)),
                               maxLineGap=max(8, round(min(width, height) * .1)))
    if segments is None:
        return fallback
    lines = []
    for x1, y1, x2, y2 in segments.reshape(-1, 4):
        x1, x2 = x1 + crop_left, x2 + crop_left
        y1, y2 = y1 + crop_top, y2 + crop_top
        if abs(x2 - x1) <= max(2, abs(y2 - y1) * .015):
            lines.append(("vertical", (x1 + x2) // 2, min(y1, y2), max(y1, y2)))
        elif abs(y2 - y1) <= max(2, abs(x2 - x1) * .015):
            lines.append(("horizontal", (y1 + y2) // 2, min(x1, x2), max(x1, x2)))

    def boundary(axis, reference, low, high, span_low, span_high, dimension):
        tolerance = max(2, round(dimension * .004))
        matching = [(position, start, end) for direction, position, start, end in lines
                    if direction == axis and low <= position <= high]
        candidates = []
        for position in {item[0] for item in matching}:
            intervals = sorted((max(start, span_low), min(end, span_high))
                               for coordinate, start, end in matching
                               if abs(coordinate - position) <= tolerance
                               and end > span_low and start < span_high)
            covered = 0
            last_end = span_low
            for start, end in intervals:
                covered += max(0, end - max(start, last_end))
                last_end = max(last_end, end)
            coverage = covered / max(1, span_high - span_low)
            if coverage >= .25:
                distance = abs(position - reference) / max(1, dimension)
                candidates.append((coverage - distance * 1.5, position, coverage))
        if not candidates:
            return None
        _, position, coverage = max(candidates)
        return int(position), coverage

    reference = fallback or [(left, top), (right, top), (right, bottom), (left, bottom)]
    positions = (reference[0][0], reference[1][0], reference[0][1], reference[2][1])
    candidates = (
        boundary("vertical", positions[0], left - margin, left + width * .25,
                 top, bottom, width),
        boundary("vertical", positions[1], right - width * .25, right + margin,
                 top, bottom, width),
        boundary("horizontal", positions[2], top - margin, top + height * .25,
                 left, right, height),
        boundary("horizontal", positions[3], bottom - height * .25, bottom + margin,
                 left, right, height),
    )
    strong = sum(candidate is not None and candidate[1] >= .45 for candidate in candidates)
    candidates = tuple(candidate if candidate is not None and
                       (candidate[1] >= .45 or strong >= 3) else None
                       for candidate in candidates)
    if fallback is not None and strong < 2:
        candidates = tuple(candidate if candidate is not None and
                           abs(candidate[0] - original) <= dimension * .03 else None
                           for candidate, original, dimension in
                           zip(candidates, positions, (width, width, height, height)))
    if fallback is None and sum(candidate is not None for candidate in candidates) < 3:
        return None
    rect_left, rect_right, rect_top, rect_bottom = (candidate[0] if candidate is not None else original
                                                    for candidate, original in zip(candidates, positions))
    if rect_right <= rect_left or rect_bottom <= rect_top:
        return fallback
    interior = binary[rect_top:rect_bottom + 1, rect_left:rect_right + 1]
    if interior.size == 0 or interior.mean() < .7 or interior.sum() < binary.sum() * .7:
        return fallback
    return [(rect_left, rect_top), (rect_right, rect_top),
            (rect_right, rect_bottom), (rect_left, rect_bottom)]


def mask_polygon(mask, scale, image_size, grayscale=None):
    import cv2

    binary = np.asarray(mask, dtype=np.uint8)
    if binary.ndim != 2 or not binary.any():
        return None
    rectangle = _straight_rectangle(binary.astype(bool))
    if grayscale is not None:
        if grayscale.shape != binary.shape:
            grayscale = cv2.resize(grayscale, (binary.shape[1], binary.shape[0]))
        rectangle = _frame_rectangle(binary.astype(bool), grayscale, rectangle)
    rows, columns = np.where(binary)
    footprint = min(np.ptp(rows) + 1, np.ptp(columns) + 1)
    kernel_size = max(3, min(31, round(footprint * .01) | 1))
    kernel = np.ones((kernel_size, kernel_size), np.uint8)
    binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, kernel)
    binary = cv2.morphologyEx(binary, cv2.MORPH_OPEN, kernel)
    contours, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    contour = max(contours, key=cv2.contourArea)
    if cv2.contourArea(contour) < 16:
        return None
    perimeter = cv2.arcLength(contour, True)
    for tolerance in (0.004, 0.008, 0.016, 0.032, 0.064):
        simplified = cv2.approxPolyDP(contour, max(1, perimeter * tolerance), True)
        if len(simplified) <= 16:
            break
    points = rectangle or [(int(point[0][0]), int(point[0][1])) for point in simplified]
    width, height = image_size
    factor_x = INPUT_SIZE / binary.shape[1] / scale
    factor_y = INPUT_SIZE / binary.shape[0] / scale
    polygon = [(min(width, max(0, round(float(x) * factor_x, 2))),
                min(height, max(0, round(float(y) * factor_y, 2)))) for x, y in points]
    return polygon if len(polygon) >= 3 else None


def detect(image: Image.Image, sensitivity: int = 20):
    return detect_with_objects(image, sensitivity)[0]


def detect_with_objects(image: Image.Image, sensitivity: int = 20, include_panels: bool = True):
    model = load_model()
    scale = min(INPUT_SIZE / image.width, INPUT_SIZE / image.height)
    scaled_size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    opaque = Image.new("RGB", image.size, "white")
    opaque.paste(image.convert("RGB"), mask=image.getchannel("A") if image.mode == "RGBA" else None)
    square = Image.new("RGB", (INPUT_SIZE, INPUT_SIZE), "white")
    square.paste(opaque.resize(scaled_size, Image.Resampling.LANCZOS), (0, 0))
    grayscale = np.asarray(square.convert("L"))
    threshold = max(0.1, min(0.8, 0.6 - sensitivity * 0.004))
    detections = model.predict(square, threshold=threshold, shape=(INPUT_SIZE, INPUT_SIZE),
                               include_source_image=False)
    panels = []
    objects = []
    masks = detections.mask
    for index, class_id in enumerate(detections.class_id):
        class_id = int(class_id)
        if class_id not in (0, 1, 2, PANEL_CLASS):
            continue
        if class_id == PANEL_CLASS and not include_panels:
            continue
        if class_id != PANEL_CLASS:
            left, top, right, bottom = (float(value) / scale
                                        for value in detections.xyxy[index])
            polygon = [(max(0, left), max(0, top)),
                       (min(image.width, right), max(0, top)),
                       (min(image.width, right), min(image.height, bottom)),
                       (max(0, left), min(image.height, bottom))]
            objects.append({"type": ("text", "sfx", "bubble")[class_id],
                            "source": "Koharu", "confidence": float(detections.confidence[index]),
                            "polygons": [polygon]})
            continue
        polygon = mask_polygon(masks[index], scale, image.size, grayscale) if masks is not None else None
        if polygon is None:
            left, top, right, bottom = detections.xyxy[index]
            polygon = [(max(0, left / scale), max(0, top / scale)),
                       (min(image.width, right / scale), max(0, top / scale)),
                       (min(image.width, right / scale), min(image.height, bottom / scale)),
                       (max(0, left / scale), min(image.height, bottom / scale))]
        panel = panel_from_polygons([polygon])
        if panel["width"] < 10 or panel["height"] < 10:
            continue
        panels.append((panel, float(detections.confidence[index])))
    panels.sort(key=lambda item: item[1], reverse=True)
    unique = []
    for panel, _ in panels:
        if any(_overlap(panel, kept) > 0.85 for kept in unique):
            continue
        unique.append(panel)
    from panel_detection import Panel, reading_order
    ordered = reading_order([Panel(**panel) for panel in unique[:100]])
    return ordered, objects


def _overlap(first, second):
    left = max(first["x"], second["x"])
    top = max(first["y"], second["y"])
    right = min(first["x"] + first["width"], second["x"] + second["width"])
    bottom = min(first["y"] + first["height"], second["y"] + second["height"])
    intersection = max(0, right - left) * max(0, bottom - top)
    area_first = first["width"] * first["height"]
    area_second = second["width"] * second["height"]
    return intersection / max(1, area_first + area_second - intersection)
