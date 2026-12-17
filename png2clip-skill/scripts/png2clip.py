"""Prepare manga panels and assemble four transparent layers into a CLIP document."""

import argparse
import json
import math
import os
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageStat


LAYERS = ("1_SPEECH_BALLOONS", "2_FOREGROUND", "3_CHARACTERS", "4_BACKGROUND")
SUFFIXES = {".png", ".webp", ".jpg", ".jpeg"}
BUNDLED_ROOT = Path(__file__).resolve().parents[1] / "vendor" / "png2clip"
PAPER_SIZES = {"A4": (210, 297), "A5": (148, 210), "A6": (105, 148),
               "B4": (257, 364), "B5": (182, 257), "B6": (128, 182)}
PRINT_PRESETS = {f"{size}-{colour}": (*dimensions, 5, 350 if colour == "color" else 600)
                 for size, dimensions in PAPER_SIZES.items() for colour in ("color", "mono")}
PRINT_PRESETS.update({"commercial-5mm": (220, 310, 5, 600),
                      "commercial-3mm": (220, 310, 3, 600)})


def source_modules():
    if not (BUNDLED_ROOT / "clipparse" / "samples" / "emptyimage.clip").is_file():
        raise FileNotFoundError(f"Bundled PNG2CLIP/clipparse not found: {BUNDLED_ROOT}")
    for path in (BUNDLED_ROOT, BUNDLED_ROOT / "clipparse" / "tools"):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))


def detect_panels(image, sensitivity):
    from panel_detection import reading_order

    panels = []
    failures = []
    try:
        from koharu_detection import detect_with_objects
        panels, _ = detect_with_objects(image, sensitivity)
    except Exception as error:
        failures.append(f"Koharu: {error}")
    try:
        from panel_fusion import fuse
        from rtdetr_detection import detect_with_objects
        other, _ = detect_with_objects(image, sensitivity)
        panels = fuse(panels, other, image.size, image)
    except Exception as error:
        failures.append(f"RT-DETR: {error}")
    if not panels:
        raise RuntimeError("No panels detected; use --panels. " + " / ".join(failures))
    return [panel.as_dict() for panel in reading_order(panels)], failures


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


def page_layout(image, mode, preset, web_max_width, web_max_height):
    if mode == "original":
        return image, 1.0, 0, 0, 350
    if mode == "web":
        scale = min(1.0, web_max_width / image.width, web_max_height / image.height)
        size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
        return image.resize(size, Image.Resampling.LANCZOS), scale, 0, 0, 72
    millimetre_width, millimetre_height, bleed, dpi = PRINT_PRESETS[preset]
    size = (round((millimetre_width + 2 * bleed) * dpi / 25.4),
            round((millimetre_height + 2 * bleed) * dpi / 25.4))
    safe_size = (round(millimetre_width * dpi / 25.4),
                 round(millimetre_height * dpi / 25.4))
    scale = min(safe_size[0] / image.width, safe_size[1] / image.height)
    resized = image.resize((max(1, round(image.width * scale)),
                            max(1, round(image.height * scale))), Image.Resampling.LANCZOS)
    offset_x = (size[0] - resized.width) // 2
    offset_y = (size[1] - resized.height) // 2
    page = Image.new("RGBA", size, "white")
    page.alpha_composite(resized, (offset_x, offset_y))
    return page, scale, offset_x, offset_y, dpi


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
    if web_max_width < 1 or web_max_height < 1:
        raise ValueError("Web maximum dimensions must be positive")
    if args.panels:
        raw_panels = json.loads(args.panels.read_text(encoding="utf-8"))
        if isinstance(raw_panels, dict):
            raw_panels = raw_panels["panels"]
        from_source = False
        failures = []
    else:
        source_modules()
        raw_panels, failures = detect_panels(original, args.sensitivity)
        from_source = True
    if not raw_panels:
        raise ValueError("No panels supplied")
    source_panels = [normalize_panel(panel, original.size) for panel in raw_panels]
    image, scale, offset_x, offset_y, dpi = page_layout(
        original, mode, preset, web_max_width, web_max_height)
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
                "preset": preset if mode == "manuscript" else None, "dpi": dpi,
                "scale": scale, "offset": [offset_x, offset_y],
                "margin": margin, "panels": records,
                "detection_warnings": failures if from_source else []}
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
    if region.get("ocr") is False:
        refined = (grayscale < 225) & rough_crop
        refined = cv2.dilate(refined.astype("uint8"), np.ones((3, 3), "uint8"))
    else:
        text_box = region.get("text_box")
        if not text_box:
            return rough
        candidates = (grayscale > 180).astype("uint8")
        _, labels, stats, _ = cv2.connectedComponentsWithStats(candidates, 8)
        center_x = (text_box[0] + text_box[2]) // 2 - left
        center_y = (text_box[1] + text_box[3]) // 2 - top
        if not (0 <= center_x < candidates.shape[1] and 0 <= center_y < candidates.shape[0]):
            return rough
        label = labels[center_y, center_x]
        if label == 0 or not .2 * rough_crop.sum() <= stats[label, cv2.CC_STAT_AREA] <= 1.2 * rough_crop.sum():
            return rough
        refined = cv2.dilate((labels == label).astype("uint8"), np.ones((5, 5), "uint8"))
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
        if not isinstance(elements, dict) or set(elements) != set(LAYERS):
            raise ValueError(f"Invalid inventory layers: {folder}")
        for layer_name, items in elements.items():
            if not isinstance(items, list) or any(not isinstance(item, str) or not item.strip()
                                                  for item in items):
                raise ValueError(f"Invalid inventory elements: {folder} {layer_name}")
        if not any(elements.values()):
            raise ValueError(f"Panel has no identified elements: {folder}")
        counts[folder] = {layer_name: len(items) for layer_name, items in elements.items()}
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


def recognize_text(destination, manifest):
    shapes_path = destination / "speech_shapes.json"
    if not shapes_path.is_file():
        return {}, []
    shapes = json.loads(shapes_path.read_text(encoding="utf-8"))
    if not any(region.get("ocr") is not False for regions in shapes.values() for region in regions):
        return {}, []
    os.environ["HF_HOME"] = str(destination / ".hf-cache")
    from text_layout import TextLine, fit_layout, translate_layout, unify_text_layout
    from text_recognition import PrintedTextRecognizer

    corrections_path = destination / "text_corrections.json"
    corrections = (json.loads(corrections_path.read_text(encoding="utf-8"))
                   if corrections_path.is_file() else {})
    os.environ["PNG2CLIP_SIGLIP_CONFIG"] = str(
        BUNDLED_ROOT / "models" / "hayai-ocr-v2.7-supernova" / "siglip2_config.json")
    recognizer = PrintedTextRecognizer()
    clean_page = destination / "speech_clean_page.png"
    if not clean_page.is_file():
        raise FileNotFoundError("speech_clean_page.png is required for editable text; create it with image editing")
    with Image.open(manifest["source"]) as opened:
        original = opened.convert("RGB")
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
            crop = original.crop(box)
            layout = recognizer.recognize(crop, manifest.get("dpi", 350))
            key = f"{folder_name}_{number:02d}"
            replacement = corrections.get(key)
            if isinstance(replacement, dict):
                font = {"path": layout.font_path, "name": layout.font_name,
                        "postscript": layout.postscript_name, "category": layout.font_category}
                lines = [TextLine(item["text"], tuple(value - (box[0] if index % 2 == 0 else box[1])
                                                for index, value in enumerate(item["bounds"])))
                         for item in replacement["lines"]]
                layout = fit_layout(lines, layout.direction, font, layout.colour, layout.background,
                                    manifest.get("dpi", 350))
            elif replacement is not None:
                lines = replacement if isinstance(replacement, list) else [replacement]
                if len(lines) != len(layout.lines) or any(not isinstance(line, str) or not line for line in lines):
                    raise ValueError(f"Text correction must match OCR line count: {key}")
                for line, replacement_text in zip(layout.lines, lines):
                    line.text = replacement_text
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
        if not isinstance(panel_regions, dict) or set(panel_regions) - set(LAYERS[0:3]):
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
    composite = Image.new("RGBA", size, "white")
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

    template = BUNDLED_ROOT / "clipparse" / "samples" / "emptyimage.clip"
    clip = ClipFile(template)
    target = destination / "page.clip"
    try:
        root = clip.db.execute("SELECT CanvasRootFolder FROM Canvas").fetchone()[0]
        resize_canvas(clip.db, *manifest["size"], dpi=manifest.get("dpi", 350))
        clip.externals = []
        paper = Image.new("RGBA", tuple(manifest["size"]), "white")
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
        delete_layer(clip, 4)
        delete_layer(clip, 3)
        set_canvas_preview(clip.db, np.asarray(composite).copy())
        clip.save(target)
    finally:
        clip.close()
    problems = validate(target, verbose=False)
    if problems:
        target.unlink(missing_ok=True)
        raise RuntimeError("Invalid CLIP: " + "; ".join(problems))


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
    composite.save(destination / "preview.png")
    with Image.open(manifest["source"]) as opened:
        difference = ImageChops.difference(composite.convert("RGB"), opened.convert("RGB"))
    error = sum(ImageStat.Stat(difference).mean) / 3
    report = {"panel_count": len(groups), "element_counts": counts,
              "overflow_layers": [name for name, _ in overflow],
              "omitted_layers": omitted_layers,
              "mean_rgb_error": round(error, 3), "clip": "page.clip", "preview": "preview.png"}
    report["editable_text_layers"] = len(ocr_reports)
    (destination / "build.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


def check_fonts():
    source_modules()
    from text_recognition import FONT_FILES, resolve_font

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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check-fonts")
    prep = commands.add_parser("prepare")
    prep.add_argument("input", type=Path)
    prep.add_argument("output", type=Path)
    prep.add_argument("--panels", type=Path)
    prep.add_argument("--margin", type=int, default=48)
    prep.add_argument("--sensitivity", type=int, default=20)
    prep.add_argument("--mode", choices=("original", "web", "manuscript"), default="original")
    prep.add_argument("--preset", choices=tuple(PRINT_PRESETS), default="B5-mono")
    prep.add_argument("--web-max-width", type=int, default=1080)
    prep.add_argument("--web-max-height", type=int, default=1920)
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
        if args.margin < 0 or not 0 <= args.sensitivity <= 100:
            parser.error("Margin must be nonnegative and sensitivity must be 0..100")
        prepare(args)
    elif args.command == "check-fonts":
        check_fonts()
    elif args.command == "import-layer":
        import_layer(args)
    elif args.command == "extract-speech":
        extract_speech(args)
    else:
        build(args)


if __name__ == "__main__":
    main()
