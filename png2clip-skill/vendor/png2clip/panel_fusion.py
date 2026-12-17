"""Conservative fusion of Koharu panel masks and RT-DETR frame boxes."""

import math

from panel_detection import Panel, reading_order
from panel_geometry import panel_from_polygons


def _box(panel):
    return panel.x, panel.y, panel.x + panel.width, panel.y + panel.height


def _area(box):
    return max(0, box[2] - box[0]) * max(0, box[3] - box[1])


def _intersection(first, second):
    return max(0, min(first[2], second[2]) - max(first[0], second[0])) * max(
        0, min(first[3], second[3]) - max(first[1], second[1]))


def _iou(first, second):
    overlap = _intersection(first, second)
    return overlap / max(1, _area(first) + _area(second) - overlap)


def _rectangle(panel):
    if not panel.polygons or len(panel.polygons) != 1 or len(panel.polygons[0]) != 4:
        return False
    polygon = panel.polygons[0]
    return (len({round(point[0], 2) for point in polygon}) == 2 and
            len({round(point[1], 2) for point in polygon}) == 2)


def _nearly_rectangular(panel):
    if not panel.polygons or len(panel.polygons) != 1:
        return False
    polygon = panel.polygons[0]
    if len(polygon) > 16:
        return False
    signed_area = sum(first[0] * second[1] - second[0] * first[1]
                      for first, second in zip(polygon, polygon[1:] + polygon[:1]))
    if abs(signed_area) / 2 < _area(_box(panel)) * .8:
        return False
    for first, second in zip(polygon, polygon[1:] + polygon[:1]):
        horizontal = abs(second[0] - first[0])
        vertical = abs(second[1] - first[1])
        if (horizontal > panel.width * .03 and vertical > panel.height * .03 and
                horizontal + vertical > min(panel.width, panel.height) * .35):
            return False
    return True


def _supported_diagonal(panel, image):
    if image is None or not panel.polygons or len(panel.polygons) != 1:
        return None
    import cv2
    import numpy as np

    polygon = panel.polygons[0]
    left, top, right, bottom = _box(panel)
    crop = image.crop((max(0, left - 4), max(0, top - 4),
                       min(image.width, right + 4), min(image.height, bottom + 4)))
    scale = min(1, 1024 / max(crop.size))
    if scale < 1:
        crop = crop.resize((max(1, round(crop.width * scale)),
                            max(1, round(crop.height * scale))))
    edges = cv2.Canny(np.asarray(crop.convert("L")), 60, 150)
    edges = cv2.dilate(edges, np.ones((5, 5), np.uint8))
    origin_x, origin_y = max(0, left - 4), max(0, top - 4)
    best = None
    for first, second in zip(polygon, polygon[1:] + polygon[:1]):
        delta_x, delta_y = second[0] - first[0], second[1] - first[1]
        if (abs(delta_x) < panel.width * .08 or abs(delta_y) < panel.height * .08 or
                math.hypot(delta_x, delta_y) < min(panel.width, panel.height) * .35):
            continue
        count = max(20, min(200, round(math.hypot(delta_x, delta_y) * scale)))
        supported = 0
        for step in range(1, count):
            fraction = step / count
            x = round((first[0] + delta_x * fraction - origin_x) * scale)
            y = round((first[1] + delta_y * fraction - origin_y) * scale)
            if 0 <= x < edges.shape[1] and 0 <= y < edges.shape[0] and edges[y, x]:
                supported += 1
        coverage = supported / (count - 1)
        if coverage >= .6:
            score = math.hypot(delta_x, delta_y) * coverage
            if best is None or score > best[0]:
                best = (score, first, second)
    return (best[1], best[2]) if best else None


def _straighten_diagonal(frame, edge):
    left, top, right, bottom = frame["box"]
    first, second = edge
    delta_x, delta_y = second[0] - first[0], second[1] - first[1]
    width, height = right - left, bottom - top
    if abs(delta_x) >= width * .5 and abs(delta_x) > abs(delta_y):
        left_y = first[1] + (left - first[0]) * delta_y / delta_x
        right_y = first[1] + (right - first[0]) * delta_y / delta_x
        if (left_y + right_y) / 2 < (top + bottom) / 2:
            if min(left_y, right_y) < top - height * .1 or max(left_y, right_y) > bottom - 10:
                return None
            polygon = [(left, left_y), (right, right_y), (right, bottom), (left, bottom)]
        else:
            if min(left_y, right_y) < top + 10 or max(left_y, right_y) > bottom + height * .1:
                return None
            polygon = [(left, top), (right, top), (right, right_y), (left, left_y)]
    elif abs(delta_y) >= height * .5 and abs(delta_y) > abs(delta_x):
        top_x = first[0] + (top - first[1]) * delta_x / delta_y
        bottom_x = first[0] + (bottom - first[1]) * delta_x / delta_y
        if (top_x + bottom_x) / 2 < (left + right) / 2:
            if min(top_x, bottom_x) < left - width * .1 or max(top_x, bottom_x) > right - 10:
                return None
            polygon = [(top_x, top), (right, top), (right, bottom), (bottom_x, bottom)]
        else:
            if min(top_x, bottom_x) < left + 10 or max(top_x, bottom_x) > right + width * .1:
                return None
            polygon = [(left, top), (top_x, top), (bottom_x, bottom), (left, bottom)]
    else:
        return None
    return Panel(**panel_from_polygons([[(round(x, 2), round(y, 2)) for x, y in polygon]]))


def _refine(panel, frame, image=None):
    original = _box(panel)
    target = frame["box"]
    if frame["confidence"] < .75 or _iou(original, target) < .45:
        return panel
    if not (_rectangle(panel) or _nearly_rectangular(panel)):
        if len(panel.polygons or []) != 1:
            return panel
        diagonal = _supported_diagonal(panel, image)
        if diagonal is not None:
            return _straighten_diagonal(frame, diagonal) or panel
        polygon = panel.polygons[0]
        area = abs(sum(first[0] * second[1] - second[0] * first[1]
                       for first, second in zip(polygon, polygon[1:] + polygon[:1]))) / 2
        if image is None or area < _area(original) * .55:
            return panel
    dimensions = (panel.width, panel.height, panel.width, panel.height)
    if any(abs(source - desired) > dimension * .25
           for source, desired, dimension in zip(original, target, dimensions)):
        return panel
    left, top, right, bottom = (round(source * .2 + desired * .8, 2)
                                for source, desired in zip(original, target))
    if right - left < 10 or bottom - top < 10:
        return panel
    polygon = [(left, top), (right, top), (right, bottom), (left, bottom)]
    return Panel(**panel_from_polygons([polygon]))


def fuse(panels, frames, image_size, image=None):
    frames = sorted(frames, key=lambda frame: frame["confidence"], reverse=True)
    unique_frames = []
    for frame in frames:
        if not any(_iou(frame["box"], kept["box"]) > .8 for kept in unique_frames):
            unique_frames.append(frame)
    matches = sorted(((_iou(_box(panel), frame["box"]), panel_index, frame_index)
                      for panel_index, panel in enumerate(panels)
                      for frame_index, frame in enumerate(unique_frames)), reverse=True)
    used_panels = set()
    used_frames = set()
    refined = list(panels)
    for overlap, panel_index, frame_index in matches:
        if overlap < .35 or panel_index in used_panels or frame_index in used_frames:
            continue
        used_panels.add(panel_index)
        used_frames.add(frame_index)
        refined[panel_index] = _refine(panels[panel_index], unique_frames[frame_index], image)
    accepted = []
    for index, panel in enumerate(refined):
        bounds = _box(panel)
        if index not in used_panels and any(
            _intersection(bounds, frame["box"]) / max(1, _area(bounds)) > .8 and
            _area(bounds) < _area(frame["box"]) * .45
            for frame_index, frame in enumerate(unique_frames)
            if frame_index in used_frames and frame["confidence"] >= .75
        ):
            continue
        accepted.append(panel)
    page_area = image_size[0] * image_size[1]
    for index, frame in enumerate(unique_frames):
        if index in used_frames or frame["confidence"] < .8 or _area(frame["box"]) < page_area * .01:
            continue
        bounds = frame["box"]
        if any(_intersection(bounds, _box(panel)) / max(1, min(_area(bounds), _area(_box(panel)))) > .55
               for panel in accepted):
            continue
        left, top, right, bottom = bounds
        polygon = [[(left, top), (right, top), (right, bottom), (left, bottom)]]
        accepted.append(Panel(**panel_from_polygons(polygon)))
    return reading_order(accepted[:100])
