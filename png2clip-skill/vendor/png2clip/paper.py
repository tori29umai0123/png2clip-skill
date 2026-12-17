"""Infer the exposed paper color from image areas outside panel frames."""

import numpy as np
from PIL import Image, ImageDraw


def analyze(image, panels):
    preview = image.convert("RGBA")
    preview.thumbnail((384, 384))
    alpha = np.asarray(preview.getchannel("A"))
    flattened = Image.new("RGBA", preview.size, "white")
    flattened.alpha_composite(preview)
    preview = flattened.convert("RGB")
    width, height = preview.size
    mask = Image.new("L", (width, height), 255)
    draw = ImageDraw.Draw(mask)
    scale_x = width / image.width
    scale_y = height / image.height
    for panel in panels:
        polygons = panel.get("polygons") or [[
            (panel["x"], panel["y"]),
            (panel["x"] + panel["width"], panel["y"]),
            (panel["x"] + panel["width"], panel["y"] + panel["height"]),
            (panel["x"], panel["y"] + panel["height"]),
        ]]
        for polygon in polygons:
            draw.polygon([(x * scale_x, y * scale_y) for x, y in polygon], fill=0)
    exposed = np.asarray(mask) > 0
    if exposed.sum() < width * height * .005:
        exposed = np.zeros((height, width), dtype=bool)
        edge_x = max(1, width // 30)
        edge_y = max(1, height // 30)
        exposed[:edge_y, :] = True
        exposed[-edge_y:, :] = True
        exposed[:, :edge_x] = True
        exposed[:, -edge_x:] = True
    if np.mean(alpha[exposed] < 128) > .5:
        return {"kind": "white"}
    rgb = np.asarray(preview, dtype=np.float32)
    luminance = rgb @ np.array([.2126, .7152, .0722], dtype=np.float32)
    best = None
    for axis in (0, 1):
        length = height if axis == 0 else width
        values = []
        positions = []
        for index in range(16):
            start, end = round(index * length / 16), round((index + 1) * length / 16)
            section = (luminance[start:end, :], exposed[start:end, :]) if axis == 0 else (
                luminance[:, start:end], exposed[:, start:end])
            if section[1].sum() >= max(8, section[1].size * .015):
                values.append(float(np.median(section[0][section[1]])))
                positions.append((index + .5) / 16)
        if len(values) < 4:
            continue
        positions = np.asarray(positions)
        values = np.asarray(values)
        slope = np.polyfit(positions, values, 1)[0]
        correlation = abs(np.corrcoef(positions, values)[0, 1]) if values.std() > 1 else 0
        if abs(slope) < 90 or correlation < .75 or abs(values[-1] - values[0]) < 80:
            continue
        low, high = np.percentile(values, [10, 90])
        if low > 85 or high < 170:
            continue
        increasing = slope > 0
        normalized = (values - low) / max(1, high - low)
        if not increasing:
            normalized = 1 - normalized
        start_candidates = positions[normalized >= .1]
        end_candidates = positions[normalized >= .9]
        start = float(start_candidates[0]) if len(start_candidates) else 0
        end = float(end_candidates[0]) if len(end_candidates) else 1
        if end <= start:
            end = min(1, start + 1 / 16)
        candidate = {"kind": "gradient", "axis": "vertical" if axis == 0 else "horizontal",
                     "start": round(start, 3), "end": round(end, 3),
                     "from": "#000000" if increasing else "#ffffff",
                     "to": "#ffffff" if increasing else "#000000",
                     "stops": [[round(float(position), 3), round(float(value))]
                               for position, value in zip(positions, values)]}
        if best is None or correlation > best[0]:
            best = correlation, candidate
    if best:
        return best[1]
    median = float(np.median(luminance[exposed]))
    if float(np.std(luminance[exposed])) > 70:
        return {"kind": "white"}
    return {"kind": "black" if median < 128 else "white"}


def make_paper(size, style):
    if style["kind"] != "gradient":
        return Image.new("RGBA", size, style["color"] if style["kind"] == "manual" else style["kind"])
    width, height = size
    length = height if style["axis"] == "vertical" else width
    start = int(style["start"] * length)
    end = max(start + 1, int(style["end"] * length))
    first = tuple(bytes.fromhex(style["from"][1:]))
    last = tuple(bytes.fromhex(style["to"][1:]))
    stops = style.get("stops", [])
    stop_positions = [item[0] for item in stops]
    stop_levels = [item[1] for item in stops]
    strip = Image.new("RGBA", (1, length) if style["axis"] == "vertical" else (length, 1))
    pixels = strip.load()
    for index in range(length):
        if stops:
            level = round(float(np.interp(index / max(1, length - 1), stop_positions, stop_levels)))
            color = (level, level, level, 255)
        else:
            blend = min(1, max(0, (index - start) / (end - start)))
            color = tuple(round(a * (1 - blend) + b * blend) for a, b in zip(first, last)) + (255,)
        if style["axis"] == "vertical":
            pixels[0, index] = color
        else:
            pixels[index, 0] = color
    return strip.resize(size)
