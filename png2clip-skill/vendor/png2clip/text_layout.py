"""Printed-text geometry, colour estimation and editable layout parameters."""

import math
import re
from functools import lru_cache
from dataclasses import asdict, dataclass, field, replace

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont


@dataclass
class TextLine:
    text: str
    bounds: tuple
    tracking_px: float = 0.0
    font_size_px: float | None = None
    colour: tuple | None = None


@dataclass
class TextLayout:
    lines: list
    direction: str
    font_path: str
    font_name: str
    postscript_name: str
    font_category: str
    font_size_px: float
    leading_px: float
    colour: tuple
    background: tuple
    bounds: tuple
    dpi: float = 350.0
    rubies: list = field(default_factory=list)
    tcy: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    @property
    def text(self):
        return "\r\n".join(line.text for line in self.lines)

    def to_dict(self):
        return {**asdict(self), "text": self.text,
                "font_size_pt": self.font_size_px * 72 / self.dpi,
                "leading_percent": self.leading_px / self.font_size_px * 100}


def estimate_ink_colour(image, mask):
    pixels = np.asarray(image.convert("RGB"))
    core = cv2.erode(mask.astype("uint8"), np.ones((3, 3), np.uint8)).astype(bool)
    foreground = pixels[core if core.any() else mask]
    if not len(foreground):
        raise ValueError("文字色を推定できる画素がありません")
    buckets = foreground.astype(np.uint16) // 16
    keys = buckets[:, 0] * 256 + buckets[:, 1] * 16 + buckets[:, 2]
    dominant = np.bincount(keys, minlength=4096).argmax()
    return tuple(int(value) for value in np.median(foreground[keys == dominant], axis=0))


def apply_line_colours(layout, image, mask):
    for line in layout.lines:
        left, top, right, bottom = line.bounds
        section = mask[top:bottom, left:right]
        line.colour = (estimate_ink_colour(image.crop(line.bounds), section)
                       if section.any() else layout.colour)


def ink_mask(image):
    pixels = np.asarray(image.convert("RGB"))
    gray = cv2.cvtColor(pixels, cv2.COLOR_RGB2GRAY)
    threshold, _ = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    edge = np.concatenate((pixels[0], pixels[-1], pixels[:, 0], pixels[:, -1]))
    background = np.median(edge, axis=0)
    light_background = float(np.mean(background)) > threshold
    mask = (gray <= threshold) if light_background else (gray > threshold)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype("uint8"), 8)
    keep = np.zeros(count, dtype=bool)
    for index in range(1, count):
        left, top, width, height, area = stats[index]
        touches = left == 0 or top == 0 or left + width == image.width or top + height == image.height
        if area < 2 or area > image.width * image.height * .45:
            continue
        if touches and (width > image.width * .75 or height > image.height * .85):
            continue
        keep[index] = True
    mask = keep[labels]
    if not mask.any():
        raise ValueError("文字の画素を抽出できませんでした")
    colour = estimate_ink_colour(image, mask)
    return mask, colour, tuple(int(value) for value in background)


def occupied_runs(values, max_gap=0):
    indexes = np.flatnonzero(values)
    if not len(indexes):
        return []
    cuts = np.flatnonzero(np.diff(indexes) > max_gap + 1) + 1
    return [(int(group[0]), int(group[-1]) + 1) for group in np.split(indexes, cuts)]


def text_cover_image(image, layout, text_bounds=None):
    result = np.zeros((image.height, image.width, 4), dtype=np.uint8)
    try:
        mask, _, _ = ink_mask(image)
    except ValueError:
        return Image.fromarray(result)
    regions = [(line.bounds, line.font_size_px or layout.font_size_px) for line in layout.lines]
    if text_bounds:
        # A detection box may take in a balloon outline or a drawn mark; cover only as far as the text goes.
        extent = [limit(line.bounds[axis] for line in layout.lines)
                  for axis, limit in enumerate((min, min, max, max))]
        regions = [((max(bounds[0], extent[0]), max(bounds[1], extent[1]),
                     min(bounds[2], extent[2]), min(bounds[3], extent[3])), layout.font_size_px)
                   for bounds in text_bounds]
    regions.extend((ruby["bounds"], layout.font_size_px / 2) for ruby in layout.rubies)
    for bounds, size in regions:
        radius = max(3, math.ceil(size * .18))
        margin = max(radius * 3, math.ceil(size * .2))
        left, top, right, bottom = bounds
        sample = (max(0, math.floor(left - margin)), max(0, math.floor(top - margin)),
                  min(image.width, math.ceil(right + margin)), min(image.height, math.ceil(bottom + margin)))
        sample_left, sample_top, sample_right, sample_bottom = sample
        if sample_right <= sample_left or sample_bottom <= sample_top:
            continue
        section = mask[sample_top:sample_bottom, sample_left:sample_right]
        selected = np.zeros(section.shape, np.uint8)
        region_left = max(0, math.floor(left) - sample_left)
        region_top = max(0, math.floor(top) - sample_top)
        region_right = min(section.shape[1], math.ceil(right) - sample_left)
        region_bottom = min(section.shape[0], math.ceil(bottom) - sample_top)
        if region_right <= region_left or region_bottom <= region_top:
            continue
        selected[region_top:region_bottom, region_left:region_right] = 1
        kernel = np.ones((radius * 2 + 1, radius * 2 + 1), np.uint8)
        cover = cv2.dilate(selected, kernel).astype(bool)
        count, labels, stats, _ = cv2.connectedComponentsWithStats(section.astype(np.uint8), 8)
        for component in range(1, count):
            component_mask = labels == component
            outside = component_mask & ~cover
            touches_sample_edge = (component_mask[0].any() or component_mask[-1].any()
                                   or component_mask[:, 0].any() or component_mask[:, -1].any())
            beside_text = component_mask[selected == 0].sum() * 2 > stats[component, 4]
            if outside.any() and (touches_sample_edge or beside_text
                                  or max(stats[component, 2:4]) > size * 2):
                protected = cv2.dilate(component_mask.astype(np.uint8), np.ones((3, 3), np.uint8))
                cover &= ~protected.astype(bool)
        nearby_ink = cv2.dilate(section.astype(np.uint8), kernel).astype(bool)
        background_mask = ~nearby_ink
        colour = (estimate_ink_colour(image.crop(sample), background_mask)
                  if background_mask.any() else layout.background)
        target = result[sample_top:sample_bottom, sample_left:sample_right]
        target[cover, :3] = colour
        target[cover, 3] = 255
    return Image.fromarray(result)


def line_boxes(mask, direction):
    vertical = direction == "vertical"
    projection = mask.sum(axis=0 if vertical else 1)
    runs = occupied_runs(projection > 0, max_gap=1)
    if not runs:
        return []
    largest = max(end - start for start, end in runs)
    merged = []
    for start, end in runs:
        if merged and start - merged[-1][1] < largest * .12:
            merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    boxes = []
    for start, end in merged:
        section = mask[:, start:end] if vertical else mask[start:end, :]
        along = np.flatnonzero(section.any(axis=1 if vertical else 0))
        if not len(along):
            continue
        if vertical:
            boxes.append((start, int(along[0]), end, int(along[-1]) + 1))
        else:
            boxes.append((int(along[0]), start, int(along[-1]) + 1, end))
    return list(reversed(boxes)) if vertical else boxes


def line_clusters(mask, bounds, direction):
    """Split one line box into the columns (or rows) of ink it holds.

    A projection cannot separate columns set tightly together, nor text from a
    balloon outline or a mark drawn beside it: such ink only grazes the column,
    so it ends up in a group of its own.  Returns ``(bounds, mask)`` pairs in
    reading order, the mask being local to the given ``bounds``.
    """
    left, top, right, bottom = bounds
    axis = 0 if direction == "vertical" else 1
    count, labels, stats, _ = cv2.connectedComponentsWithStats(
        mask[top:bottom, left:right].astype(np.uint8), 8)

    def on_edge(index):
        x, y, width, height = (int(value) for value in stats[index, :4])
        return (left + x == 0 or top + y == 0 or left + x + width == mask.shape[1]
                or top + y + height == mask.shape[0])

    # Ink cut off by the detection box is usually an outline: it never joins a column of text.
    order = sorted(range(1, count), key=lambda item: (on_edge(item), -int(stats[item, axis + 2])))
    groups = []
    for index in order:
        start, end = int(stats[index, axis]), int(stats[index, axis] + stats[index, axis + 2])
        best = max((group for group in groups if group["edge"] == on_edge(index)),
                   key=lambda group: min(end, group["end"]) - max(start, group["start"]), default=None)
        if best and min(end, best["end"]) - max(start, best["start"]) >= (end - start) * .5:
            best["labels"].append(index)
            best["start"], best["end"] = min(start, best["start"]), max(end, best["end"])
        else:
            groups.append({"labels": [index], "start": start, "end": end, "edge": on_edge(index)})
    groups.sort(key=lambda group: group["start"], reverse=axis == 0)
    result = []
    for group in groups:
        cluster = np.isin(labels, group["labels"])
        rows, columns = np.flatnonzero(cluster.any(axis=1)), np.flatnonzero(cluster.any(axis=0))
        result.append(((left + int(columns[0]), top + int(rows[0]),
                        left + int(columns[-1]) + 1, top + int(rows[-1]) + 1), cluster))
    return result


def normalized_ink(mask, bounds, padding=8):
    left, top, right, bottom = bounds
    pixels = np.where(mask[top:bottom, left:right], 0, 255).astype("uint8")
    return Image.fromarray(cv2.copyMakeBorder(pixels, padding, padding, padding, padding,
                                             cv2.BORDER_CONSTANT, value=255)).convert("RGB")


def fit_font_size(lines, font_path, direction):
    dimensions = []
    reference = ImageFont.truetype(font_path, 100)
    for line in lines:
        text = line.text.strip()
        if not text:
            continue
        left, top, right, bottom = line.bounds
        glyphs = [reference.getbbox(char) for char in text if not char.isspace()]
        if direction == "vertical":
            expected = max(box[2] - box[0] for box in glyphs)
            observed = right - left
        else:
            expected = max(box[3] for box in glyphs) - min(box[1] for box in glyphs)
            observed = bottom - top
        if expected:
            dimensions.append(observed * 100 / expected)
    if not dimensions:
        raise ValueError("文字サイズを推定できませんでした")
    sizes = np.array(dimensions)
    return float(np.clip(np.median(sizes), 4, 512))


def fit_layout(lines, direction, font, colour, background, dpi=350):
    if direction not in ("vertical", "horizontal") or not math.isfinite(dpi) or dpi <= 0:
        raise ValueError("書字方向または解像度が不正です")
    # The OCR spells a leader as ASCII full stops, which vertical text would set as three cells.
    lines = [replace(line, text=line.text.translate(str.maketrans("!?", "！？")).replace("...", "…")
                     if direction == "vertical" else line.text) for line in lines]
    metrics = _glyph_metrics(font["path"]) if direction == "vertical" else None
    for line in lines:
        size = fit_font_size([line], font["path"], direction)
        raster_font = ImageFont.truetype(font["path"], max(1, round(size)))
        if direction == "horizontal":
            observed = line.bounds[2] - line.bounds[0]
            bbox = raster_font.getbbox(line.text)
            natural = bbox[2] - bbox[0]
            if natural > observed:
                size = max(4, math.floor(size * observed / natural))
                raster_font = ImageFont.truetype(font["path"], round(size))
        line.font_size_px = size
        if len(line.text) < 2:
            continue
        left, top, right, bottom = line.bounds
        if direction == "vertical":
            first = raster_font.getbbox(line.text[0])
            last = raster_font.getbbox(line.text[-1])
            natural = (len(line.text) - 1) * size + last[3] - first[1]
            # Leaders, long vowel marks and brackets sit elsewhere in their vertical forms.
            ends = [metrics.bearings(char) if metrics else None for char in (line.text[0], line.text[-1])]
            if all(ends):
                natural = (len(line.text) - 1 + ends[1][3] + ends[1][5] - ends[0][3]) * size
            observed = bottom - top
        else:
            bbox = raster_font.getbbox(line.text)
            natural = bbox[2] - bbox[0]
            observed = right - left
        line.tracking_px = float(np.clip((observed - natural) / (len(line.text) - 1),
                                         0, size * 2))
    size = float(np.median([line.font_size_px for line in lines]))
    axis = 0 if direction == "vertical" else 1
    centers = [(line.bounds[axis] + line.bounds[axis + 2]) / 2 for line in lines]
    leading = float(np.median(np.abs(np.diff(centers)))) if len(centers) > 1 else size * 1.3
    bounds = (min(line.bounds[0] for line in lines), min(line.bounds[1] for line in lines),
              max(line.bounds[2] for line in lines), max(line.bounds[3] for line in lines))
    layout = TextLayout(lines, direction, font["path"], font["name"], font["postscript"],
                        font["category"], size, leading, colour, background, bounds, dpi)
    if len(centers) > 2 and np.std(np.abs(np.diff(centers))) > size * .15:
        layout.warnings.append("行間が不均一なため、編集用行間には中央値を使用します")
    return layout


def detect_tcy(layout, mask):
    if layout.direction != "vertical":
        return []
    result = []
    offset = 0
    for line in layout.lines:
        left, top, right, bottom = line.bounds
        runs = occupied_runs(mask[top:bottom, left:right].any(axis=1), max_gap=1)
        matches = {match.start(): len(match.group()) for match in re.finditer(
            r"(?<![0-9０-９!?！？])[0-9０-９!?！？]{2,4}(?![0-9０-９!?！？])", line.text)}
        wide = []
        for start, end in runs:
            section = mask[top + start:top + end, left:right]
            occupied = np.flatnonzero(section.any(axis=0))
            wide.append(bool(len(occupied) and occupied[-1] - occupied[0] + 1 >= (end - start) * .8))

        @lru_cache(None)
        def align(character, cell):
            if character == len(line.text):
                return ((),) if cell == len(runs) else ()
            if cell >= len(runs):
                return ()
            options = list(align(character + 1, cell + 1))
            count = matches.get(character)
            if count and wide[cell]:
                options.extend(((character, count),) + tail for tail in align(character + count, cell + 1))
            return tuple(options[:2])

        if matches and len(line.text) < 256:
            options = align(0, 0)
            if len(options) == 1:
                result.extend({"start": offset + start, "length": count} for start, count in options[0])
        offset += len(line.text) + 2
    return result


def apply_tcy(layout, mask):
    layout.tcy = detect_tcy(layout, mask)
    if not layout.tcy:
        return
    offset = 0
    for line in layout.lines:
        size = line.font_size_px or layout.font_size_px
        font = ImageFont.truetype(layout.font_path, max(1, round(size)))
        groups = [group for group in layout.tcy if offset <= group["start"] < offset + len(line.text)]
        cells = len(line.text) - sum(group["length"] - 1 for group in groups)
        if groups and cells > 1:
            first = font.getbbox(line.text[0])
            last = font.getbbox(line.text[-1])
            natural = (cells - 1) * size + last[3] - first[1]
            line.tracking_px = float(np.clip((line.bounds[3] - line.bounds[1] - natural) / (cells - 1),
                                             0, size * 2))
        offset += len(line.text) + 2


def split_text_layout(layout):
    sizes = [line.font_size_px or layout.font_size_px for line in layout.lines]
    colours = [line.colour if line.colour is not None else layout.colour for line in layout.lines]
    if len({(round(size), tuple(colour)) for size, colour in zip(sizes, colours)}) <= 1:
        return [replace(layout, font_size_px=sizes[0], colour=colours[0])]
    result = []
    offset = 0
    for line, size, colour in zip(layout.lines, sizes, colours):
        end = offset + len(line.text)
        def local_ranges(items):
            return [{**item, "start": item["start"] - offset} for item in items
                    if offset <= item["start"] and item["start"] + item["length"] <= end]
        result.append(replace(layout, lines=[replace(line)], font_size_px=size, colour=colour,
                              leading_px=size * 1.3, bounds=line.bounds,
                              rubies=local_ranges(layout.rubies), tcy=local_ranges(layout.tcy),
                              warnings=list(layout.warnings)))
        offset = end + 2
    return result


def unify_text_layout(layout):
    if not layout.lines:
        raise ValueError("文字行がありません")
    sizes = [line.font_size_px or layout.font_size_px for line in layout.lines]
    size = float(np.median(sizes))
    axis = 0 if layout.direction == "vertical" else 1
    centers = [(line.bounds[axis] + line.bounds[axis + 2]) / 2 for line in layout.lines]
    leading = float(np.median(np.abs(np.diff(centers)))) if len(centers) > 1 else size * 1.3
    leading = max(leading, size * 1.05)
    offset = 0
    measured = []
    for line, old_size in zip(layout.lines, sizes):
        groups = [item for item in layout.tcy if offset <= item["start"] < offset + len(line.text)]
        cells = len(line.text) - sum(item["length"] - 1 for item in groups)
        bounds = line.bounds
        extent = bounds[3] - bounds[1] if layout.direction == "vertical" else bounds[2] - bounds[0]
        natural = extent - line.tracking_px * max(0, cells - 1)
        tracking = max(0, (extent - natural * size / old_size) / (cells - 1)) if cells > 1 else 0
        measured.append((cells, natural, tracking))
        offset += len(line.text) + 2
    # One letter spacing for the whole block (the lower median, so one misread line cannot
    # skew it): a short line is not stretched to match its neighbours, it simply ends earlier.
    spacings = sorted(item[2] for item in measured if item[0] > 1)
    tracking = spacings[(len(spacings) - 1) // 2] if spacings else 0
    lines = []
    for index, (line, old_size) in enumerate(zip(layout.lines, sizes)):
        cells, natural, _ = measured[index]
        left, top, right, bottom = line.bounds
        if layout.direction == "vertical":
            right = round(layout.bounds[2] - index * leading)
            left = right - round(size)
            top = layout.bounds[1]
            bottom = top + round(natural * size / old_size + tracking * max(0, cells - 1))
        else:
            left = layout.bounds[0]
            top = round(layout.bounds[1] + index * leading)
            right = left + round(natural * size / old_size + tracking * max(0, cells - 1))
            bottom = top + round(size)
        lines.append(replace(line, bounds=(left, top, right, bottom), font_size_px=size,
                             tracking_px=tracking, colour=layout.colour))
    bounds = (min(line.bounds[0] for line in lines), min(line.bounds[1] for line in lines),
              max(line.bounds[2] for line in lines), max(line.bounds[3] for line in lines))
    return replace(layout, lines=lines, font_size_px=size, leading_px=leading, bounds=bounds)


def render_layout(layout):
    font = ImageFont.truetype(layout.font_path, max(1, round(layout.font_size_px)))
    left, top, right, bottom = layout.bounds
    padding = max(8, math.ceil(layout.font_size_px))
    canvas = Image.new("RGBA", (right - left + padding * 2, bottom - top + padding * 2))
    draw = ImageDraw.Draw(canvas)
    offset = 0
    for line in layout.lines:
        size = line.font_size_px or layout.font_size_px
        font = ImageFont.truetype(layout.font_path, max(1, round(size)))
        colour = line.colour if line.colour is not None else layout.colour
        cursor = 0.0
        first_bbox = font.getbbox(line.text[0]) if line.text else (0, 0, 0, 0)
        index = 0
        while index < len(line.text):
            group = next((item for item in layout.tcy if item["start"] == offset + index), None)
            length = group["length"] if group else 1
            text = line.text[index:index + length]
            glyph = font.getbbox(text)
            if layout.direction == "vertical":
                position = (line.bounds[0] - left + padding - glyph[0],
                            line.bounds[1] - top + padding + cursor - first_bbox[1])
                if group:
                    glyph_image = Image.new("RGBA", (max(1, glyph[2] - glyph[0]),
                                                     max(1, glyph[3] - glyph[1])))
                    ImageDraw.Draw(glyph_image).text((-glyph[0], -glyph[1]), text, font=font,
                                                    fill=(*colour, 255))
                    glyph_image = glyph_image.resize((min(glyph_image.width, round(size)),
                                                      glyph_image.height), Image.Resampling.LANCZOS)
                    canvas.alpha_composite(glyph_image, (round(position[0]),
                                                         round(position[1] + first_bbox[1])))
                elif text == "ー":
                    mark = Image.new("RGBA", (max(1, glyph[2] - glyph[0]),
                                               max(1, glyph[3] - glyph[1])))
                    ImageDraw.Draw(mark).text((-glyph[0], -glyph[1]), text, font=font,
                                              fill=(*colour, 255))
                    mark = mark.transpose(Image.Transpose.ROTATE_90)
                    cell_left = line.bounds[0] - left + padding
                    cell_top = line.bounds[1] - top + padding + cursor
                    canvas.alpha_composite(mark, (round(cell_left + (size - mark.width) / 2),
                                                  round(cell_top + (size - mark.height) / 2)))
                else:
                    draw.text(position, text, font=font, fill=(*colour, 255))
                cell_size = size * .5 if len(text) == 1 and text in "・！？、。" else size
                cursor += cell_size + line.tracking_px
            else:
                position = (line.bounds[0] - left + padding + cursor - first_bbox[0],
                            line.bounds[1] - top + padding - first_bbox[1])
                draw.text(position, text, font=font, fill=(*colour, 255))
                cursor += font.getlength(text) + line.tracking_px
            index += length
        offset += len(line.text) + 2
    ruby_font = ImageFont.truetype(layout.font_path, max(1, round(layout.font_size_px / 2)))
    for ruby in layout.rubies:
        ruby_left, ruby_top, ruby_right, ruby_bottom = ruby["bounds"]
        for index, character in enumerate(ruby["text"]):
            glyph = ruby_font.getbbox(character)
            if layout.direction == "vertical":
                position = (ruby_left - left + padding - glyph[0],
                            ruby_top - top + padding + index * (ruby_bottom - ruby_top) / len(ruby["text"]) - glyph[1])
            else:
                position = (ruby_left - left + padding + index * (ruby_right - ruby_left) / len(ruby["text"]) - glyph[0],
                            ruby_top - top + padding - glyph[1])
            if layout.direction == "vertical" and character == "ー":
                mark = Image.new("RGBA", (max(1, glyph[2] - glyph[0]),
                                               max(1, glyph[3] - glyph[1])))
                ImageDraw.Draw(mark).text((-glyph[0], -glyph[1]), character, font=ruby_font,
                                          fill=(*layout.colour, 255))
                mark = mark.transpose(Image.Transpose.ROTATE_90)
                cell_left = ruby_left - left + padding
                cell_top = ruby_top - top + padding + index * (ruby_bottom - ruby_top) / len(ruby["text"])
                canvas.alpha_composite(mark, (round(cell_left + (ruby_font.size - mark.width) / 2),
                                              round(cell_top + (ruby_font.size - mark.height) / 2)))
            else:
                draw.text(position, character, font=ruby_font, fill=(*layout.colour, 255))
    crop = canvas.getbbox()
    if crop is None:
        raise ValueError("描画できる文字がありません")
    origin = (left - padding + crop[0], top - padding + crop[1])
    return canvas.crop(crop), origin


SQUEEZED_PUNCTUATION = frozenset("、。，．・：；！？!?「」『』（）()〔〕［］｛｝〈〉《》【】…‥ー〜")


class _GlyphMetrics:
    """Glyph bearings in em units, read straight from the font file."""

    def __init__(self, path):
        from fontTools.ttLib import TTFont

        self.font = TTFont(path, fontNumber=0, lazy=True)
        self.units = self.font["head"].unitsPerEm
        self.cmap = self.font.getBestCmap() or {}
        self.glyphs = self.font.getGlyphSet()
        self.vmtx = self.font["vmtx"] if "vmtx" in self.font else None
        hhea = self.font["hhea"]
        self.ascent = hhea.ascent / self.units if hhea.ascent - hhea.descent == self.units else .88
        self.vertical = {}
        if "GSUB" in self.font:
            table = self.font["GSUB"].table
            for record in (table.FeatureList.FeatureRecord if table.FeatureList else ()):
                if record.FeatureTag in ("vert", "vrt2"):
                    for index in record.Feature.LookupListIndex:
                        for subtable in table.LookupList.Lookup[index].SubTable:
                            mapping = getattr(getattr(subtable, "ExtSubTable", subtable), "mapping", None)
                            if isinstance(mapping, dict):
                                self.vertical.update(mapping)
        self.cache = {}

    def _bounds(self, name):
        from fontTools.pens.boundsPen import BoundsPen

        pen = BoundsPen(self.glyphs)
        self.glyphs[name].draw(pen)
        return pen.bounds

    def bearings(self, character):
        """Return left, top, column-right, column-top bearings, advance and column ink height, or None."""
        if character not in self.cache:
            result = None
            name = self.cmap.get(ord(character))
            bounds = self._bounds(name) if name else None
            if bounds:
                upright = self.vertical.get(name, name)
                column = self._bounds(upright) or bounds
                width = self.glyphs[upright].width
                top = (self.vmtx[upright][1] / self.units if self.vmtx is not None
                       else self.ascent - column[3] / self.units)
                result = (bounds[0] / self.units, self.ascent - bounds[3] / self.units,
                          ((self.units - width) / 2 + width - column[2]) / self.units, top,
                          self.glyphs[name].width / self.units, (column[3] - column[1]) / self.units)
            self.cache[character] = result
        return self.cache[character]


@lru_cache(maxsize=16)
def _glyph_metrics(path):
    try:
        return _GlyphMetrics(path)
    except Exception:
        return None


def native_frame(layout):
    """Predict the frame CLIP STUDIO PAINT gives this text when it renders it itself.

    CSP draws a text layer without an object cache at the top-left of the stored
    bounds and clips it to their size; on editing it keeps the right/top edge
    (vertical) or left/top edge (horizontal).  The cross-line extent therefore has
    to match CSP exactly, while the extent along the lines is only an upper bound.
    """
    em = max(1, math.floor(layout.font_size_px + .5))
    pitch = max(1, math.floor(layout.leading_px + .5))
    lines = [line for line in layout.lines if line.text]
    if not lines:
        raise ValueError("文字行がありません")
    metrics = _glyph_metrics(layout.font_path)

    def bearing(characters, index):
        characters = [char for char in characters if not char.isspace()]
        plain = [char for char in characters if char not in SQUEEZED_PUNCTUATION] or characters
        values = [found[index] for found in (metrics.bearings(char) for char in plain) if found] if metrics else []
        return min(values) * em if values else 0.0

    extent = (len(layout.lines) - 1) * pitch + em

    def ruby_overhang(index):
        # Measured on two vertical samples: the frame grows to the ruby ink plus one pixel.
        # Rubies are written at 50 % of the body size.  Horizontal text is an untested analogue.
        if not layout.rubies:
            return 0
        characters = "".join(ruby["text"] for ruby in layout.rubies)
        return math.ceil(em * .5 - bearing(characters, index) * .5) + 1

    if layout.direction == "vertical":
        length = 0.0
        offset = 0
        for line in layout.lines:
            groups = [item for item in layout.tcy if offset <= item["start"] < offset + len(line.text)]
            cells = len(line.text) - sum(item["length"] - 1 for item in groups)
            length = max(length, cells * em + max(0, cells - 1) * max(0.0, line.tracking_px))
            offset += len(line.text) + 2
        height = math.ceil(length) + 4 + (em if layout.rubies else 0)
        margin = max(ruby_overhang(2), 1 if len(layout.lines) > 1 else 0)
        anchor = math.floor(lines[0].bounds[2] + bearing(lines[0].text, 2) + .5)
        top = math.floor(min(line.bounds[1] for line in lines) - bearing([line.text[0] for line in lines], 3) + .5)
        return {"em": em, "pitch": pitch,
                "bounds": (anchor - extent, top, anchor + margin, top + height),
                "quad": (-extent, 0, margin, height), "anchor": (extent, 0)}
    width = 0.0
    for line in layout.lines:
        advances = [found[4] if found else 1.0 for found in
                    ((metrics.bearings(char) if metrics else None) for char in line.text)]
        width = max(width, sum(advances) * em + len(line.text) * max(0.0, line.tracking_px))
    width = math.ceil(width) + math.ceil(em * .25) + 2
    ruby = ruby_overhang(1)
    height = extent + math.ceil(em * .25) + 2 + ruby
    left = math.floor(min(line.bounds[0] for line in lines) - bearing([line.text[0] for line in lines], 0) + .5)
    top = math.floor(lines[0].bounds[1] - bearing(lines[0].text, 1) + .5) - ruby
    return {"em": em, "pitch": pitch, "bounds": (left, top, left + width, top + height),
            "quad": (0, 0, width, height), "anchor": (0, 0)}


def translate_layout(layout, offset_x, offset_y):
    def shifted(bounds):
        return (bounds[0] + offset_x, bounds[1] + offset_y,
                bounds[2] + offset_x, bounds[3] + offset_y)

    return replace(layout, bounds=shifted(layout.bounds),
                   lines=[replace(line, bounds=shifted(line.bounds)) for line in layout.lines],
                   rubies=[{**ruby, "bounds": shifted(ruby["bounds"])} for ruby in layout.rubies])
