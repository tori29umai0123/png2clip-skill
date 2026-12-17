"""Prepare manga panels and assemble transparent layers into a CLIP document."""

import argparse
import json
import math
import sys
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageStat


OPTIONAL_LAYERS = ("1_HANDWRITING", "1_SYMBOL")
LAYERS = (*OPTIONAL_LAYERS, "1_SPEECH_BALLOONS", "2_FOREGROUND", "3_CHARACTERS", "4_BACKGROUND")
SUFFIXES = {".png", ".webp", ".jpg", ".jpeg"}
BUNDLED_ROOT = Path(__file__).resolve().parents[1] / "vendor" / "png2clip"
CLIP_TEMPLATE = Path(__file__).resolve().parents[1] / "assets" / "emptyimage.clip"
PAPER_SIZES = {"A4": (210, 297), "A5": (148, 210), "A6": (105, 148),
               "B4": (257, 364), "B5": (182, 257), "B6": (128, 182)}
PRINT_PRESETS = {f"{size}-{colour}": (*dimensions, 5, 350 if colour == "color" else 600)
                 for size, dimensions in PAPER_SIZES.items() for colour in ("color", "mono")}
PRINT_PRESETS.update({"commercial-5mm": (220, 310, 5, 600),
                      "commercial-3mm": (220, 310, 3, 600)})
MANUSCRIPT_PAPER = {"A4": (257, 364), "A5": (182, 257), "A6": (128, 182),
                    "B4": (297, 420), "B5": (210, 297), "B6": (148, 210),
                    "commercial": (257, 364)}
MANUSCRIPT_INNER = {"A4": (172, 253), "A5": (121, 179), "A6": (86, 126),
                    "B4": (210, 310), "B5": (149, 219), "B6": (105, 155),
                    "commercial": (180, 270)}


def manuscript_geometry(preset, inner_size_mm=None, paper_size_mm=None,
                        trim_size_mm=None, bleed_mm=None):
    default_trim_width, default_trim_height, default_bleed, dpi = PRINT_PRESETS[preset]
    paper_key = preset.split("-")[0]
    paper_width, paper_height = paper_size_mm or MANUSCRIPT_PAPER[paper_key]
    trim_width, trim_height = trim_size_mm or (default_trim_width, default_trim_height)
    inner_width, inner_height = inner_size_mm or MANUSCRIPT_INNER[paper_key]
    bleed = default_bleed if bleed_mm is None else bleed_mm
    if (not all(math.isfinite(value) for value in (paper_width, paper_height,
                                                  trim_width, trim_height,
                                                  inner_width, inner_height, bleed))
            or bleed <= 0
            or not 0 < inner_width <= trim_width or not 0 < inner_height <= trim_height
            or paper_width < trim_width + 2 * (bleed + 3)
            or paper_height < trim_height + 2 * (bleed + 3)):
        raise ValueError("Paper must leave room for bleed and crop marks; inner frame must fit inside trim")
    canvas = (round(paper_width * dpi / 25.4), round(paper_height * dpi / 25.4))

    def centered_rect(width, height):
        pixel_width = round(width * dpi / 25.4)
        pixel_height = round(height * dpi / 25.4)
        left = (canvas[0] - pixel_width) // 2
        top = (canvas[1] - pixel_height) // 2
        return [left, top, left + pixel_width, top + pixel_height]

    return {"dpi": dpi, "canvas": list(canvas),
            "paper_mm": [paper_width, paper_height],
            "trim_mm": [trim_width, trim_height], "bleed_mm": bleed,
            "inner_mm": [inner_width, inner_height],
            "trim": centered_rect(trim_width, trim_height),
            "bleed": centered_rect(trim_width + 2 * bleed, trim_height + 2 * bleed),
            "inner": centered_rect(inner_width, inner_height)}


def source_modules():
    if not CLIP_TEMPLATE.is_file():
        raise FileNotFoundError(f"CLIP template not found: {CLIP_TEMPLATE}")
    required = tuple(BUNDLED_ROOT / name for name in
                     ("clip_build.py", "clip_encode.py", "clip_validate.py", "clip_write.py",
                      "clip_text.py", "text_attributes_v1.json"))
    missing = [path for path in required if not path.is_file()]
    if missing:
        raise FileNotFoundError(
            "CLIP writer files are missing: " +
            ", ".join(str(path.relative_to(BUNDLED_ROOT)) for path in missing)
        )
    if str(BUNDLED_ROOT) not in sys.path:
        sys.path.insert(0, str(BUNDLED_ROOT))


def normalize_panel(panel, size):
    width, height = size
    left = int(panel["x"])
    top = int(panel["y"])
    right = left + int(panel["width"])
    bottom = top + int(panel["height"])
    if not (0 <= left < right <= width and 0 <= top < bottom <= height):
        raise ValueError(f"Invalid panel bounds: {panel}")
    polygons = panel.get("polygons") or [[(left, top), (right, top), (right, bottom), (left, bottom)]]
    for polygon in polygons:
        if len(polygon) < 3 or any(len(point) != 2 or not all(math.isfinite(value) for value in point)
                                   or not (0 <= point[0] <= width and 0 <= point[1] <= height)
                                   for point in polygon):
            raise ValueError(f"Invalid panel polygon: {polygon}")
    return {"x": left, "y": top, "width": right - left, "height": bottom - top,
            "polygons": polygons}


def transform_paper_style(style, input_size, output_size, scale, offset_x, offset_y):
    if style["kind"] != "gradient":
        return style
    axis = 1 if style["axis"] == "vertical" else 0
    original_length = max(1, input_size[axis] - 1)
    output_length = max(1, output_size[axis] - 1)
    offset = offset_y if axis else offset_x
    position = lambda value: (value * original_length * scale + offset) / output_length
    transformed = dict(style)
    transformed["start"] = position(style["start"])
    transformed["end"] = position(style["end"])
    transformed["stops"] = [[position(item[0]), item[1]] for item in style.get("stops", [])]
    return transformed


def page_layout(image, mode, preset, web_max_width, web_max_height, content_bounds=None,
                paper_style=None, panel_bounds=None, manuscript=None):
    if mode == "original":
        return image, 1.0, 0, 0, 350
    source_modules()
    from paper import make_paper

    left, top, right, bottom = content_bounds or (0, 0, image.width, image.height)
    content = image.crop((left, top, right, bottom))
    if mode == "web":
        padding = 5
        scale = min(1.0, (web_max_width - 2 * padding) / content.width,
                    (web_max_height - 2 * padding) / content.height)
        resized = content.resize((max(1, round(content.width * scale)),
                                  max(1, round(content.height * scale))), Image.Resampling.LANCZOS)
        size = (resized.width + 2 * padding, resized.height + 2 * padding)
        offset_x = padding - round(left * scale)
        offset_y = padding - round(top * scale)
        style = transform_paper_style(paper_style or {"kind": "white"}, image.size, size,
                                      scale, offset_x, offset_y)
        page = make_paper(size, style)
        page.alpha_composite(resized, (padding, padding))
        return page, scale, offset_x, offset_y, 72
    geometry = manuscript or manuscript_geometry(preset)
    size = tuple(geometry["canvas"])
    inner_left, inner_top, inner_right, inner_bottom = geometry["inner"]
    panel_left, panel_top, panel_right, panel_bottom = panel_bounds or (left, top, right, bottom)
    scale = min((inner_right - inner_left) / (panel_right - panel_left),
                (inner_bottom - inner_top) / (panel_bottom - panel_top))
    resized = content.resize((max(1, round(content.width * scale)),
                              max(1, round(content.height * scale))), Image.Resampling.LANCZOS)
    placement_x = inner_left + ((inner_right - inner_left) - round((panel_right - panel_left) * scale)) // 2
    placement_y = inner_top + ((inner_bottom - inner_top) - round((panel_bottom - panel_top) * scale)) // 2
    placement_x -= round((panel_left - left) * scale)
    placement_y -= round((panel_top - top) * scale)
    if placement_x < 0 or placement_y < 0 or placement_x + resized.width > size[0] or placement_y + resized.height > size[1]:
        raise ValueError("Content extends beyond manuscript paper; adjust --content-bounds or paper size")
    offset_x = placement_x - round(left * scale)
    offset_y = placement_y - round(top * scale)
    style = transform_paper_style(paper_style or {"kind": "white"}, image.size, size,
                                  scale, offset_x, offset_y)
    page = make_paper(size, style)
    page.alpha_composite(resized, (placement_x, placement_y))
    return page, scale, offset_x, offset_y, geometry["dpi"]


def transform_panel(panel, scale, offset_x, offset_y, size):
    left = offset_x + round(panel["x"] * scale)
    top = offset_y + round(panel["y"] * scale)
    right = offset_x + round((panel["x"] + panel["width"]) * scale)
    bottom = offset_y + round((panel["y"] + panel["height"]) * scale)
    transformed = {"x": left, "y": top, "width": right - left, "height": bottom - top,
                   "polygons": [[[offset_x + x * scale, offset_y + y * scale]
                                 for x, y in polygon] for polygon in panel["polygons"]]}
    return normalize_panel(transformed, size)


def prepare(args):
    source = args.input.resolve()
    destination = args.output.resolve()
    if source.suffix.lower() not in SUFFIXES or not source.is_file():
        raise ValueError(f"Unsupported image: {source}")
    if destination.exists() and any(destination.iterdir()):
        raise FileExistsError(f"Output directory is not empty: {destination}")
    with Image.open(source) as opened:
        original = opened.convert("RGBA")
    mode = getattr(args, "mode", "original")
    preset = getattr(args, "preset", "B5-mono")
    web_max_width = getattr(args, "web_max_width", 1080)
    web_max_height = getattr(args, "web_max_height", 1920)
    if mode not in ("original", "web", "manuscript") or (mode == "manuscript" and preset not in PRINT_PRESETS):
        raise ValueError("Invalid page mode or manuscript preset")
    if web_max_width <= 10 or web_max_height <= 10:
        raise ValueError("Web maximum dimensions must exceed the 5-pixel padding on each side")
    if not args.panels:
        raise ValueError("Codex panel coordinates are required: prepare ... --panels panels.json")
    raw_panels = json.loads(args.panels.read_text(encoding="utf-8"))
    if isinstance(raw_panels, dict):
        raw_panels = raw_panels["panels"]
    if not raw_panels:
        raise ValueError("No panels supplied")
    source_panels = [normalize_panel(panel, original.size) for panel in raw_panels]
    source_modules()
    from paper import analyze

    paper_color = getattr(args, "paper_color", "auto")
    if paper_color == "auto":
        paper_style = analyze(original, source_panels)
    elif paper_color in ("white", "black"):
        paper_style = {"kind": paper_color}
    elif len(paper_color) == 7 and paper_color.startswith("#") and all(
            character in "0123456789abcdefABCDEF" for character in paper_color[1:]):
        paper_style = {"kind": "manual", "color": paper_color}
    else:
        raise ValueError(f"Invalid paper color: {paper_color}")
    panel_bounds = (min(panel["x"] for panel in source_panels),
                    min(panel["y"] for panel in source_panels),
                    max(panel["x"] + panel["width"] for panel in source_panels),
                    max(panel["y"] + panel["height"] for panel in source_panels))
    content_bounds = panel_bounds
    extra_bounds = getattr(args, "content_bounds", None)
    if extra_bounds is not None:
        left, top, right, bottom = extra_bounds
        if not (0 <= left < right <= original.width and 0 <= top < bottom <= original.height):
            raise ValueError(f"Invalid content bounds: {extra_bounds}")
        content_bounds = (min(content_bounds[0], left), min(content_bounds[1], top),
                          max(content_bounds[2], right), max(content_bounds[3], bottom))
    manuscript = (manuscript_geometry(preset, getattr(args, "inner_size_mm", None),
                                      getattr(args, "paper_size_mm", None),
                                      getattr(args, "trim_size_mm", None),
                                      getattr(args, "bleed_mm", None))
                  if mode == "manuscript" else None)
    image, scale, offset_x, offset_y, dpi = page_layout(
        original, mode, preset, web_max_width, web_max_height, content_bounds, paper_style,
        panel_bounds, manuscript)
    if mode != "original":
        paper_style = transform_paper_style(paper_style, original.size, image.size,
                                            scale, offset_x, offset_y)
    panels = [transform_panel(panel, scale, offset_x, offset_y, image.size)
              for panel in source_panels]
    destination.mkdir(parents=True, exist_ok=True)
    if mode != "original":
        original.save(destination / "source_original.png")
    image.save(destination / "source.png")
    margin = round(args.margin * scale)
    records = []
    for number, panel in enumerate(panels, 1):
        bounds = (max(0, panel["x"] - margin), max(0, panel["y"] - margin),
                  min(image.width, panel["x"] + panel["width"] + margin),
                  min(image.height, panel["y"] + panel["height"] + margin))
        folder = destination / f"panel_{number:02d}"
        folder.mkdir()
        image.crop(bounds).save(folder / "reference.png")
        records.append({"number": number, "folder": folder.name, "bounds": bounds,
                        "panel": panel})
    manifest = {"source": str((destination / "source.png").resolve()), "size": list(image.size),
                "input_size": list(original.size), "mode": mode,
                "content_bounds": list(content_bounds),
                "paper_style": paper_style,
                "preset": preset if mode == "manuscript" else None, "dpi": dpi,
                "scale": scale, "offset": [offset_x, offset_y],
                "margin": margin, "panels": records,
                "detection_warnings": []}
    if manuscript:
        manifest["manuscript"] = manuscript
    (destination / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    inventory = {"panels": {record["folder"]: {"reviewed": False,
                                               "elements": {layer: [] for layer in LAYERS}}
                            for record in records}}
    (destination / "inventory.json").write_text(
        json.dumps(inventory, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Prepared {len(records)} panels in {destination}")


def panel_mask(size, polygons):
    mask = Image.new("L", size)
    drawer = ImageDraw.Draw(mask)
    for polygon in polygons:
        drawer.polygon([tuple(point) for point in polygon], fill=255)
    return mask


def manuscript_guide_layers(geometry):
    size = tuple(geometry["canvas"])
    width = max(1, round(geometry["dpi"] / 300))
    for name, key, colour in (("裁ち落とし線 / Bleed Line", "bleed", (0, 170, 200, 255)),
                              ("仕上がり線 / Trim Line", "trim", (220, 60, 120, 255)),
                              ("基本枠 / Inner Border", "inner", (40, 120, 225, 255))):
        layer = Image.new("RGBA", size)
        left, top, right, bottom = geometry[key]
        ImageDraw.Draw(layer).rectangle((left, top, right - 1, bottom - 1),
                                        outline=colour, width=width)
        yield name, layer
    layer = Image.new("RGBA", size)
    draw = ImageDraw.Draw(layer)
    trim = geometry["trim"]
    bleed = geometry["bleed"]
    margin = max(1, round(2 * geometry["dpi"] / 25.4))
    gap = max(1, round(geometry["dpi"] / 25.4))
    for position in (trim[1], bleed[1], trim[3] - 1, bleed[3] - 1):
        draw.line((margin, position, bleed[0] - gap, position), fill="black", width=width)
        draw.line((bleed[2] + gap, position, size[0] - margin, position),
                  fill="black", width=width)
    for position in (trim[0], bleed[0], trim[2] - 1, bleed[2] - 1):
        draw.line((position, margin, position, bleed[1] - gap), fill="black", width=width)
        draw.line((position, bleed[3] + gap, position, size[1] - margin),
                  fill="black", width=width)
    yield "トンボ / Crop Marks", layer


def set_native_manuscript_guides(db, geometry):
    crop_fields = {
        "CropFrameOptionFlag": ("INTEGER", 0),
        "CropFrameUnitKind": ("INTEGER", 2),
        "CropFrameWidth": ("REAL", geometry["trim_mm"][0]),
        "CropFrameHeight": ("REAL", geometry["trim_mm"][1]),
        "CropFrameDitch": ("REAL", geometry["bleed_mm"]),
        "CropFrameInnerWidth": ("REAL", geometry["inner_mm"][0]),
        "CropFrameInnerHeight": ("REAL", geometry["inner_mm"][1]),
        "CropFrameInnerOffsetX": ("REAL", 0),
        "CropFrameInnerOffsetY": ("REAL", 0),
        "CropFrameMergeDitch": ("REAL", 0),
        "CropFrameCropOffsetX": ("REAL", 0),
        "CropFrameCropOffsetY": ("REAL", 0),
        "CropFrameSafeMarginLeft": ("REAL", 0),
        "CropFrameSafeMarginTop": ("REAL", 0),
        "CropFrameSafeMarginRight": ("REAL", 0),
        "CropFrameSafeMarginBottom": ("REAL", 0),
        "CropFrameInnerOffsetBasePosition": ("INTEGER", 32759),
        "CropFrameDesignationType": ("INTEGER", 1),
        "CropFrameShow": ("INTEGER", 1),
        "SafeFrameShow": ("INTEGER", 0),
    }
    columns = {row[1] for row in db.execute("PRAGMA table_info(Canvas)")}
    for name, (kind, _) in crop_fields.items():
        if name not in columns:
            db.execute(f"ALTER TABLE Canvas ADD COLUMN {name} {kind} DEFAULT NULL")
    values = {name: value for name, (_, value) in crop_fields.items()}
    values.update(CanvasUnit=2, CanvasWidth=geometry["paper_mm"][0],
                  CanvasHeight=geometry["paper_mm"][1])
    db.execute("UPDATE Canvas SET " + ", ".join(f"{name}=?" for name in values),
               tuple(values.values()))


def shape_mask(size, regions):
    mask = Image.new("L", size)
    drawer = ImageDraw.Draw(mask)
    for region in regions:
        kind = region["kind"]
        points = region["points"]
        if kind == "rectangle":
            drawer.rectangle(points, fill=255)
        elif kind == "ellipse":
            drawer.ellipse(points, fill=255)
        elif kind == "polygon":
            drawer.polygon(points, fill=255)
        else:
            raise ValueError(f"Unknown mask shape: {kind}")
    return mask


def tighten_alpha(image, cutoff=32):
    alpha = image.getchannel("A")
    refined = alpha.point(lambda value: 0 if value <= cutoff else value)
    result = image.copy()
    result.putalpha(refined)
    return result


def speech_region_mask(source, region):
    import cv2
    import numpy as np

    rough = shape_mask(source.size, [region])
    bounds = rough.getbbox()
    if not bounds:
        return rough
    left = max(0, bounds[0] - 4)
    top = max(0, bounds[1] - 4)
    right = min(source.width, bounds[2] + 4)
    bottom = min(source.height, bounds[3] + 4)
    grayscale = np.asarray(source.convert("L").crop((left, top, right, bottom)))
    rough_crop = np.asarray(rough.crop((left, top, right, bottom))) > 0
    if region.get("ocr") is False and not region.get("text_box"):
        refined = (grayscale < 225) & rough_crop
        refined = cv2.dilate(refined.astype("uint8"), np.ones((3, 3), "uint8"))
    else:
        text_box = region.get("text_box")
        if not text_box:
            raise ValueError("Speech region needs text_box to find its interior")
        candidates = (grayscale > 180).astype("uint8")
        _, labels, stats, _ = cv2.connectedComponentsWithStats(candidates, 8)
        center_x = (text_box[0] + text_box[2]) // 2 - left
        center_y = (text_box[1] + text_box[3]) // 2 - top
        if not (0 <= center_x < candidates.shape[1] and 0 <= center_y < candidates.shape[0]):
            raise ValueError("Speech text_box is outside the image")
        label = labels[center_y, center_x]
        if label == 0 or stats[label, cv2.CC_STAT_AREA] < 16:
            raise ValueError("Speech interior was not found; refine text_box or provide a corrected mask")
        selected = ((labels == label) & rough_crop).astype("uint8")
        refined = cv2.dilate(selected, np.ones((9, 9), "uint8")) & rough_crop.astype("uint8")
    result = Image.new("L", source.size)
    result.paste(Image.fromarray(refined * 255), (left, top))
    return result


def read_layer(path, expected_size):
    if not path.is_file():
        raise FileNotFoundError(path)
    with Image.open(path) as opened:
        if opened.mode != "RGBA" or opened.size != expected_size:
            raise ValueError(f"Layer must be RGBA {expected_size}: {path} ({opened.mode}, {opened.size})")
        if path.stem != "4_BACKGROUND" and opened.getchannel("A").getextrema()[0] != 0:
            raise ValueError(f"Layer has no transparent pixels: {path}")
        if opened.getchannel("A").getextrema()[1] == 0:
            raise ValueError(f"Layer is entirely transparent: {path}")
        image = opened.copy() if path.stem == "4_BACKGROUND" else tighten_alpha(opened)
        if image.getchannel("A").getextrema()[1] == 0:
            raise ValueError(f"Layer has no visible pixels after alpha cleanup: {path}")
        return image


def load_inventory(destination, manifest):
    inventory = json.loads((destination / "inventory.json").read_text(encoding="utf-8"))
    panels = inventory.get("panels")
    expected_folders = {record["folder"] for record in manifest["panels"]}
    if not isinstance(panels, dict) or set(panels) != expected_folders:
        raise ValueError("Inventory panels do not match manifest")
    counts = {}
    for folder, entry in panels.items():
        if entry.get("reviewed") is not True:
            raise ValueError(f"Panel has not been reviewed: {folder}")
        elements = entry.get("elements")
        if (not isinstance(elements, dict) or set(elements) - set(LAYERS)
                or set(LAYERS) - set(OPTIONAL_LAYERS) - set(elements)):
            raise ValueError(f"Invalid inventory layers: {folder}")
        for layer_name, items in elements.items():
            if not isinstance(items, list) or any(not isinstance(item, str) or not item.strip()
                                                  for item in items):
                raise ValueError(f"Invalid inventory elements: {folder} {layer_name}")
        if not any(elements.values()):
            raise ValueError(f"Panel has no identified elements: {folder}")
        counts[folder] = {layer_name: len(elements.get(layer_name, [])) for layer_name in LAYERS}
    return counts


def import_layer(args):
    destination = args.output.resolve()
    manifest = json.loads((destination / "manifest.json").read_text(encoding="utf-8"))
    if not 1 <= args.panel <= len(manifest["panels"]):
        raise ValueError(f"Unknown panel: {args.panel}")
    if args.layer not in LAYERS:
        raise ValueError(f"Unknown layer: {args.layer}")
    record = manifest["panels"][args.panel - 1]
    counts = load_inventory(destination, manifest)
    if counts[record["folder"]][args.layer] == 0:
        raise ValueError(f"No elements identified for {record['folder']} {args.layer}")
    left, top, right, bottom = record["bounds"]
    expected_size = (right - left, bottom - top)
    target = destination / record["folder"] / f"{args.layer}.png"
    if target.exists() and not args.replace:
        raise FileExistsError(f"Layer already exists; use --replace: {target}")
    with Image.open(args.image) as opened:
        if opened.mode == "RGB" and args.layer == "4_BACKGROUND":
            image = opened.convert("RGBA")
        elif opened.mode != "RGBA":
            raise ValueError(f"Generated layer must have an alpha channel: {args.image}")
        else:
            image = opened.copy()
    if image.size != expected_size:
        if not args.resize:
            raise ValueError(f"Expected {expected_size}, got {image.size}; use --resize after visual inspection")
        source_ratio = image.width / image.height
        expected_ratio = expected_size[0] / expected_size[1]
        if abs(source_ratio / expected_ratio - 1) > .02:
            raise ValueError(f"Aspect ratio differs by more than 2%: {image.size} vs {expected_size}")
        image = image.resize(expected_size, Image.Resampling.LANCZOS)
    if args.layer != "4_BACKGROUND" and image.getchannel("A").getextrema()[0] != 0:
        raise ValueError("Generated layer is fully opaque; transparency is required")
    if args.layer != "4_BACKGROUND":
        image = tighten_alpha(image)
        if image.getchannel("A").getextrema()[1] == 0:
            raise ValueError(f"Generated layer has no visible pixels after alpha cleanup: {args.image}")
    image.save(target)
    print(f"Imported {target}")


def extract_speech(args):
    destination = args.output.resolve()
    manifest = json.loads((destination / "manifest.json").read_text(encoding="utf-8"))
    counts = load_inventory(destination, manifest)
    shapes = json.loads(args.shapes.read_text(encoding="utf-8"))
    with Image.open(args.clean_page or manifest["source"]) as opened:
        source = opened.convert("RGBA")
    for record in manifest["panels"]:
        folder_name = record["folder"]
        target = destination / folder_name / "1_SPEECH_BALLOONS.png"
        if target.exists() and not args.replace:
            raise FileExistsError(f"Layer already exists; use --replace: {target}")
        regions = shapes.get(folder_name, [])
        if len(regions) != counts[folder_name]["1_SPEECH_BALLOONS"]:
            raise ValueError(f"Speech shapes and inventory count disagree: {folder_name}")
        if not regions:
            continue
        mask = Image.new("L", source.size)
        for region in regions:
            mask = ImageChops.lighter(mask, speech_region_mask(source, region))
        left, top, right, bottom = record["bounds"]
        extracted = source.crop((left, top, right, bottom))
        extracted.putalpha(ImageChops.multiply(extracted.getchannel("A"),
                                               mask.crop((left, top, right, bottom))))
        extracted.save(target)
        print(f"Extracted {target}")


VERTICAL_FORMS = {"…": "︙", "‥": "︰", "。": "︒", "、": "︑",
                  "〜": "︴", "～": "︴"}


@lru_cache(maxsize=16)
def font_codepoints(path):
    from fontTools.ttLib import TTFont

    with TTFont(path, lazy=True) as font:
        return frozenset(font.getBestCmap() or {})


def vertical_presentation(text, font_path):
    supported = font_codepoints(font_path)
    return "".join(VERTICAL_FORMS.get(character, character)
                   if ord(VERTICAL_FORMS.get(character, character)) in supported else character
                   for character in text)


def codex_text_layout(item, box, dpi, key):
    from text_layout import TextLine, fit_layout
    from fonts import FONT_FILES, resolve_font

    if not isinstance(item, dict) or item.get("direction") not in ("vertical", "horizontal"):
        raise ValueError(f"Invalid Codex text direction: {key}")
    if not isinstance(item.get("font_category"), str) or item["font_category"] not in FONT_FILES:
        raise ValueError(f"Invalid Codex font_category: {key}")
    lines_data = item.get("lines")
    if not isinstance(lines_data, list) or not lines_data:
        raise ValueError(f"Missing Codex text lines: {key}")
    font = resolve_font(item["font_category"])
    lines = []
    for line in lines_data:
        if not isinstance(line, dict) or not isinstance(line.get("text"), str) or not line["text"]:
            raise ValueError(f"Invalid Codex text line: {key}")
        bounds = line.get("bounds")
        if (not isinstance(bounds, list) or len(bounds) != 4
                or not all(isinstance(value, (int, float)) for value in bounds)
                or not (box[0] <= bounds[0] < bounds[2] <= box[2]
                        and box[1] <= bounds[1] < bounds[3] <= box[3])):
            raise ValueError(f"Invalid Codex text bounds: {key}")
        content = (vertical_presentation(line["text"], font["path"])
                   if item["direction"] == "vertical" else line["text"])
        lines.append(TextLine(content, tuple(
            value - (box[0] if index % 2 == 0 else box[1])
            for index, value in enumerate(bounds))))
    colours = []
    for name, default in (("colour", [0, 0, 0]), ("background", [255, 255, 255])):
        colour = item.get(name, default)
        if (not isinstance(colour, list) or len(colour) != 3
                or not all(isinstance(value, int) and 0 <= value <= 255 for value in colour)):
            raise ValueError(f"Invalid Codex {name}: {key}")
        colours.append(tuple(colour))
    layout = fit_layout(lines, item["direction"], font, *colours, dpi)
    requested_size = item.get("font_size_px")
    if requested_size is not None:
        if (not isinstance(requested_size, (int, float)) or not math.isfinite(requested_size)
                or not 4 <= requested_size <= 512):
            raise ValueError(f"Invalid Codex font_size_px: {key}")
        layout.font_size_px = float(requested_size)
        for line in layout.lines:
            line.font_size_px = float(requested_size)
            line.tracking_px = 0.0
    rubies = item.get("rubies", [])
    if not isinstance(rubies, list):
        raise ValueError(f"Invalid Codex rubies: {key}")
    body = layout.text
    for ruby in rubies:
        if not isinstance(ruby, dict):
            raise ValueError(f"Invalid Codex ruby: {key}")
        start, length, reading, bounds = (ruby.get(name) for name in
                                          ("start", "length", "text", "bounds"))
        if (not isinstance(start, int) or isinstance(start, bool)
                or not isinstance(length, int) or isinstance(length, bool)
                or start < 0 or length < 1 or start + length > len(body)
                or "\r" in body[start:start + length] or "\n" in body[start:start + length]
                or not isinstance(reading, str) or not reading
                or not isinstance(bounds, list) or len(bounds) != 4
                or not all(isinstance(value, (int, float)) and math.isfinite(value)
                           for value in bounds)
                or not (box[0] <= bounds[0] < bounds[2] <= box[2]
                        and box[1] <= bounds[1] < bounds[3] <= box[3])):
            raise ValueError(f"Invalid Codex ruby: {key}")
        if item["direction"] == "vertical":
            reading = vertical_presentation(reading, font["path"])
        layout.rubies.append({"start": start, "length": length, "text": reading,
                             "bounds": tuple(value - (box[0] if index % 2 == 0 else box[1])
                                             for index, value in enumerate(bounds))})
    return layout


def recognize_text(destination, manifest):
    shapes_path = destination / "speech_shapes.json"
    if not shapes_path.is_file():
        return {}, []
    shapes = json.loads(shapes_path.read_text(encoding="utf-8"))
    if not any(region.get("ocr") is not False for regions in shapes.values() for region in regions):
        return {}, []
    from text_layout import translate_layout, unify_text_layout

    manual_path = destination / "codex_text.json"
    if not manual_path.is_file():
        raise FileNotFoundError(f"Codex text specification not found: {manual_path}")
    manual = json.loads(manual_path.read_text(encoding="utf-8"))
    if not isinstance(manual, dict):
        raise ValueError("codex_text.json must be an object keyed by speech region")
    expected = {f"{record['folder']}_{number:02d}"
                for record in manifest["panels"]
                for number, region in enumerate(shapes.get(record["folder"], []), 1)
                if region.get("ocr") is not False}
    if set(manual) != expected:
        raise ValueError(f"codex_text.json region mismatch: missing={sorted(expected - set(manual))}, "
                         f"extra={sorted(set(manual) - expected)}")
    clean_page = destination / "speech_clean_page.png"
    if not clean_page.is_file():
        raise FileNotFoundError("speech_clean_page.png is required for editable text; create it with image editing")
    layouts = {}
    reports = []
    for record in manifest["panels"]:
        folder_name = record["folder"]
        regions = shapes.get(folder_name, [])
        if not regions:
            continue
        left, top, right, bottom = record["bounds"]
        panel_layouts = []
        for number, region in enumerate(regions, 1):
            if region.get("ocr") is False:
                continue
            box = region.get("text_box")
            if not box or not (left <= box[0] < box[2] <= right and top <= box[1] < box[3] <= bottom):
                raise ValueError(f"Invalid text_box: {folder_name} {number}")
            key = f"{folder_name}_{number:02d}"
            layout = codex_text_layout(manual[key], box, manifest.get("dpi", 350), key)
            layout = unify_text_layout(translate_layout(layout, box[0], box[1]))
            panel_layouts.append((key, layout))
            reports.append({"region": key, "text_box": box, **layout.to_dict()})
        if panel_layouts:
            layouts[folder_name] = panel_layouts
    (destination / "ocr.json").write_text(json.dumps(reports, ensure_ascii=False, indent=2), encoding="utf-8")
    return layouts, reports


def assemble(destination, manifest):
    size = tuple(manifest["size"])
    with Image.open(manifest["source"]) as opened:
        original = opened.convert("RGBA")
    if original.size != size:
        raise ValueError("Source size changed after prepare")
    panel_groups = []
    overflow_by_panel = []
    omitted_layers = []
    frame_width = max(1, round(min(size) / 220))
    overflow_path = destination / "overflow_regions.json"
    overflow_regions = (json.loads(overflow_path.read_text(encoding="utf-8"))
                        if overflow_path.is_file() else {})
    folders = {record["folder"] for record in manifest["panels"]}
    if not isinstance(overflow_regions, dict) or set(overflow_regions) - folders:
        raise ValueError("Unknown panel in overflow_regions.json")
    for record in manifest["panels"]:
        left, top, right, bottom = record["bounds"]
        expected_size = (right - left, bottom - top)
        folder = destination / record["folder"]
        mask = panel_mask(size, record["panel"]["polygons"])
        mask.save(folder / "panel_mask.png")
        panel_regions = overflow_regions.get(record["folder"], {})
        if not isinstance(panel_regions, dict) or set(panel_regions) - set(LAYERS[:-1]):
            raise ValueError(f"Invalid overflow layers: {record['folder']}")
        members = []
        panel_overflow = []
        frame = Image.new("RGBA", size)
        panel = record["panel"]
        if all(key in panel for key in ("x", "y", "width", "height")):
            ImageDraw.Draw(frame).rectangle((panel["x"], panel["y"],
                                             panel["x"] + panel["width"] - 1,
                                             panel["y"] + panel["height"] - 1),
                                            outline="black", width=frame_width)
        for layer_name in reversed(LAYERS):
            layer_path = folder / f"{layer_name}.png"
            if not layer_path.is_file():
                omitted_layers.append(f"{record['folder']} {layer_name}")
                continue
            cropped = read_layer(layer_path, expected_size)
            canvas = Image.new("RGBA", size)
            canvas.paste(cropped, (left, top))
            alpha = canvas.getchannel("A")
            interior = canvas.copy()
            interior.putalpha(ImageChops.multiply(alpha, mask))
            if interior.getchannel("A").getbbox():
                members.append((layer_name, interior))
            if layer_name != "4_BACKGROUND":
                allowed = panel_regions.get(layer_name, [])
                if not isinstance(allowed, list):
                    raise ValueError(f"Invalid overflow regions: {record['folder']} {layer_name}")
                if allowed:
                    exterior_mask = ImageChops.multiply(
                        ImageChops.invert(mask), shape_mask(size, allowed))
                    outside = canvas.copy()
                    outside.putalpha(ImageChops.multiply(alpha, exterior_mask))
                    if outside.getchannel("A").getbbox():
                        panel_overflow.append((f"{record['folder']} {layer_name}", outside))
        panel_groups.append((record["folder"], mask, members, frame))
        overflow_by_panel.append(panel_overflow)
        if not members and not panel_overflow:
            raise ValueError(f"Panel has no layers: {folder}")
    overflow = [layer for panel_layers in reversed(overflow_by_panel) for layer in panel_layers]
    source_modules()
    from paper import make_paper

    composite = (make_paper(size, manifest["paper_style"]) if "paper_style" in manifest
                 else Image.new("RGBA", size, original.getpixel((0, 0))))
    for _, mask, members, _ in reversed(panel_groups):
        panel_composite = Image.new("RGBA", size)
        for _, layer in members:
            panel_composite.alpha_composite(layer)
        panel_composite.putalpha(ImageChops.multiply(panel_composite.getchannel("A"), mask))
        composite.alpha_composite(panel_composite)
    for _, layer in overflow:
        composite.alpha_composite(layer)
    difference = ImageChops.difference(composite.convert("RGB"), original.convert("RGB"))
    error = sum(ImageStat.Stat(difference).mean) / 3
    return panel_groups, overflow, composite, error, omitted_layers


def export_clip(destination, manifest, panel_groups, overflow, composite, text_layouts=None):
    import numpy as np
    from clip_build import resize_canvas, set_canvas_preview
    from clip_validate import validate
    from clip_write import ClipFile, add_layer, delete_layer
    if text_layouts:
        from clip_text import add_text_layer
        from text_layout import render_layout

    clip = ClipFile(CLIP_TEMPLATE)
    target = destination / "page.clip"
    try:
        root = clip.db.execute("SELECT CanvasRootFolder FROM Canvas").fetchone()[0]
        resize_canvas(clip.db, *manifest["size"], dpi=manifest.get("dpi", 350))
        clip.externals = []
        from paper import make_paper

        paper = (make_paper(tuple(manifest["size"]), manifest["paper_style"])
                 if "paper_style" in manifest else Image.new("RGBA", tuple(manifest["size"]),
                                                              composite.getpixel((0, 0))))
        add_layer(clip, 3, "用紙", np.asarray(paper).copy(), parent=root, after=0)
        with Image.open(manifest["source"]) as opened:
            source_pixels = np.asarray(opened.convert("RGBA")).copy()
        add_layer(clip, 3, "元画像（非表示）", source_pixels,
                  parent=root, overrides={"LayerVisibility": 0})
        overflow_text = []
        for folder_name, mask, members, _ in reversed(panel_groups):
            folder = add_layer(clip, 3, folder_name, None, parent=root,
                               overrides={"LayerFolder": 1, "LayerType": 0})
            mask_pixels = Image.new("RGBA", tuple(manifest["size"]), "white")
            mask_pixels.putalpha(mask)
            add_layer(clip, 3, "PANEL_MASK", np.asarray(mask_pixels).copy(), parent=folder,
                      overrides={"LayerClip": 0})
            for layer_name, layer in members:
                add_layer(clip, 3, layer_name, np.asarray(layer).copy(), parent=folder,
                          overrides={"LayerClip": 1})
                if layer_name == "1_SPEECH_BALLOONS":
                    for name, layout in (text_layouts or {}).get(folder_name, []):
                        text_bounds = Image.new("L", tuple(manifest["size"]))
                        ImageDraw.Draw(text_bounds).rectangle(layout.bounds, fill=255)
                        if ImageChops.subtract(text_bounds, mask).getbbox():
                            overflow_text.append((name, layout))
                        else:
                            text_layer, _, _ = add_text_layer(clip, 3, name, layout, parent=folder)
                            clip.db.execute("UPDATE Layer SET LayerClip=1 WHERE MainId=?", (text_layer,))
        for layer_name, layer in overflow:
            add_layer(clip, 3, layer_name, np.asarray(layer).copy(), parent=root)
        for name, layout in overflow_text:
            add_text_layer(clip, 3, name, layout, parent=root)
        panel_masks = {folder_name: mask for folder_name, mask, _, _ in panel_groups}
        overflow_text_names = {name for name, _ in overflow_text}
        for folder_name, panel_layouts in (text_layouts or {}).items():
            for name, layout in panel_layouts:
                cache, origin = render_layout(layout)
                overlay = Image.new("RGBA", composite.size)
                overlay.paste(cache, origin)
                if name not in overflow_text_names:
                    overlay.putalpha(ImageChops.multiply(overlay.getchannel("A"),
                                                          panel_masks[folder_name]))
                composite.alpha_composite(overlay)
        for folder_name, _, _, frame in reversed(panel_groups):
            if frame.getchannel("A").getbbox():
                add_layer(clip, 3, f"{folder_name} FRAME", np.asarray(frame).copy(), parent=root,
                          overrides={"LayerClip": 0})
                composite.alpha_composite(frame)
        if manifest.get("manuscript"):
            guide_preview = composite.copy()
            for name, guide in manuscript_guide_layers(manifest["manuscript"]):
                guide_preview.alpha_composite(guide)
            guide_preview.save(destination / "guides.png")
        delete_layer(clip, 4)
        delete_layer(clip, 3)
        set_canvas_preview(clip.db, np.asarray(composite).copy())
        if manifest.get("manuscript"):
            set_native_manuscript_guides(clip.db, manifest["manuscript"])
        clip.save(target)
    finally:
        clip.close()
    problems = validate(target, verbose=False)
    if problems:
        target.unlink(missing_ok=True)
        raise RuntimeError("Invalid CLIP: " + "; ".join(problems))


def save_layer_pages(destination, size, panel_groups, overflow):
    saved = []
    for layer_name, filename in (("1_HANDWRITING", "handwriting_page.png"),
                                 ("1_SYMBOL", "symbol_page.png"),
                                 ("1_SPEECH_BALLOONS", "speech_page.png"),
                                 ("3_CHARACTERS", "characters_page.png"),
                                 ("4_BACKGROUND", "background_page.png")):
        page = Image.new("RGBA", size)
        for _, _, members, _ in reversed(panel_groups):
            for member_name, layer in members:
                if member_name == layer_name:
                    page.alpha_composite(layer)
        for name, layer in overflow:
            if name.endswith(f" {layer_name}"):
                page.alpha_composite(layer)
        target = destination / filename
        if page.getchannel("A").getbbox():
            page.save(target)
            saved.append(filename)
        else:
            target.unlink(missing_ok=True)
    return saved


def build(args):
    destination = args.output.resolve()
    manifest = json.loads((destination / "manifest.json").read_text(encoding="utf-8"))
    counts = load_inventory(destination, manifest)
    for record in manifest["panels"]:
        folder = destination / record["folder"]
        for layer_name in LAYERS:
            exists = (folder / f"{layer_name}.png").is_file()
            expected = counts[record["folder"]][layer_name] > 0
            if exists != expected:
                raise ValueError(f"Inventory and layer file disagree: {folder / (layer_name + '.png')}")
    source_modules()
    text_layouts, ocr_reports = recognize_text(destination, manifest)
    groups, overflow, composite, _, omitted_layers = assemble(destination, manifest)
    export_clip(destination, manifest, groups, overflow, composite, text_layouts)
    layer_previews = save_layer_pages(destination, tuple(manifest["size"]), groups, overflow)
    composite.save(destination / "preview.png")
    with Image.open(manifest["source"]) as opened:
        difference = ImageChops.difference(composite.convert("RGB"), opened.convert("RGB"))
    error = sum(ImageStat.Stat(difference).mean) / 3
    report = {"panel_count": len(groups), "text_source": "codex", "element_counts": counts,
              "overflow_layers": [name for name, _ in overflow],
              "omitted_layers": omitted_layers,
              "mean_rgb_error": round(error, 3), "clip": "page.clip", "preview": "preview.png",
              "layer_previews": layer_previews}
    report["editable_text_layers"] = len(ocr_reports)
    if manifest.get("manuscript"):
        report["manuscript"] = manifest["manuscript"]
    (destination / "build.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


def check_fonts():
    if str(BUNDLED_ROOT) not in sys.path:
        sys.path.insert(0, str(BUNDLED_ROOT))
    from fonts import FONT_FILES, resolve_font

    missing = []
    for category in FONT_FILES:
        try:
            font = resolve_font(category)
        except FileNotFoundError as error:
            print(f"{category}: 未検出 ({error})")
            missing.append(category)
        else:
            print(f"{category}: {font['name']} ({font['path']})")
    if missing:
        print("不足したフォントをインストールするか、vendor/png2clip/fonts.ini の [fonts] に既存フォントのファイル名・絶対パスを指定してください。")
        raise SystemExit(1)


def check_deps():
    source_modules()
    print(f"CLIP writer: {BUNDLED_ROOT}")
    print(f"CLIP template: {CLIP_TEMPLATE}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check-fonts")
    commands.add_parser("check-deps")
    prep = commands.add_parser("prepare")
    prep.add_argument("input", type=Path)
    prep.add_argument("output", type=Path)
    prep.add_argument("--panels", type=Path, required=True)
    prep.add_argument("--margin", type=int, default=48)
    prep.add_argument("--mode", choices=("original", "web", "manuscript"), default="original")
    prep.add_argument("--preset", choices=tuple(PRINT_PRESETS), default="B5-mono")
    prep.add_argument("--inner-size-mm", nargs=2, type=float, metavar=("WIDTH", "HEIGHT"))
    prep.add_argument("--paper-size-mm", nargs=2, type=float, metavar=("WIDTH", "HEIGHT"))
    prep.add_argument("--trim-size-mm", nargs=2, type=float, metavar=("WIDTH", "HEIGHT"))
    prep.add_argument("--bleed-mm", type=float)
    prep.add_argument("--web-max-width", type=int, default=1080)
    prep.add_argument("--web-max-height", type=int, default=1920)
    prep.add_argument("--content-bounds", nargs=4, type=int, metavar=("LEFT", "TOP", "RIGHT", "BOTTOM"))
    prep.add_argument("--paper-color", default="auto", metavar="auto|white|black|#RRGGBB")
    built = commands.add_parser("build")
    built.add_argument("output", type=Path)
    imported = commands.add_parser("import-layer")
    imported.add_argument("output", type=Path)
    imported.add_argument("panel", type=int)
    imported.add_argument("layer", choices=LAYERS)
    imported.add_argument("image", type=Path)
    imported.add_argument("--resize", action="store_true")
    imported.add_argument("--replace", action="store_true")
    speech = commands.add_parser("extract-speech")
    speech.add_argument("output", type=Path)
    speech.add_argument("shapes", type=Path)
    speech.add_argument("--replace", action="store_true")
    speech.add_argument("--clean-page", type=Path)
    args = parser.parse_args()
    if args.command == "prepare":
        if args.margin < 0:
            parser.error("Margin must be nonnegative")
        prepare(args)
    elif args.command == "check-fonts":
        check_fonts()
    elif args.command == "check-deps":
        check_deps()
    elif args.command == "import-layer":
        import_layer(args)
    elif args.command == "extract-speech":
        extract_speech(args)
    else:
        build(args)


if __name__ == "__main__":
    main()
