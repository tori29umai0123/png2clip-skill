"""Local Hayai OCR and five-category font assignment for printed text."""

import configparser
import json
import os
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np
from PIL import Image

from text_layout import (TextLine, apply_line_colours, apply_tcy, estimate_ink_colour, fit_layout, ink_mask,
                         line_boxes, line_clusters, normalized_ink)


ROOT = Path(__file__).resolve().parent
# Manga dialogue type (antique) and mincho are one category, shown as 明朝 and set in the antique face.
STYLE_ALIASES = {"antique": "mincho"}
FONT_FILES = {
    "mincho": "GenEiAntiqueNv5-M.ttf",
    "gothic": "GenEiMGothic2-Black.ttf",
    "rounded": "MPLUSRounded1c-Regular.ttf",
    "pop": "GenEiPOPle-Bk.ttf",
    "other": "GenEiMGothic2-Regular.ttf",
}


def load_font_config():
    path = ROOT / "fonts.ini"
    if not path.is_file():
        return {}
    parser = configparser.ConfigParser(interpolation=None)
    with path.open(encoding="utf-8-sig") as source:
        parser.read_file(source)
    if not parser.has_section("fonts"):
        raise ValueError(f"{path} に [fonts] セクションがありません")
    values = dict(parser["fonts"])
    if "antique" in values:  # fonts.ini written before the two categories were merged
        values["mincho"] = values.pop("antique")
    unknown = set(values) - FONT_FILES.keys()
    if unknown:
        raise ValueError("fonts.ini の未知の分類: " + ", ".join(sorted(unknown)))
    return {category: value.strip() for category, value in values.items() if value.strip()}


def classify_styles(probabilities, threshold=.45, margin=.1):
    totals = dict.fromkeys(FONT_FILES, 0.0)
    for category, probability in probabilities:
        category = STYLE_ALIASES.get(category, category)
        totals[category if category in totals else "other"] += float(probability)
    ordered = sorted(totals.items(), key=lambda item: item[1], reverse=True)
    winner, confidence = ordered[0]
    uncertain = confidence < threshold or confidence - ordered[1][1] < margin
    return ("other" if uncertain else winner), confidence, uncertain


def resolve_font(category, overrides=None):
    from fontTools.ttLib import TTFont

    category = STYLE_ALIASES.get(category, category)
    overrides = {STYLE_ALIASES.get(key, key): value for key, value in (overrides or {}).items()}
    configured = {**load_font_config(), **(overrides or {})}
    filename = configured.get(category) or FONT_FILES[category]
    path = Path(os.path.expandvars(filename)).expanduser()
    if path.is_absolute() or path.parent != Path("."):
        if not path.is_absolute():
            path = ROOT / path
        candidates = [path]
    else:
        candidates = [ROOT / filename, ROOT / "fonts" / filename,
                      Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/Windows/Fonts" / filename,
                      Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / filename]
        candidates.extend(sorted((ROOT / "models/font-install").rglob(filename)))
    path = next((candidate.resolve() for candidate in candidates if candidate.is_file()), None)
    if path is None:
        raise FileNotFoundError(f"{category} 用の {filename} がありません。フォントを導入するか fonts.ini を変更してください")
    with TTFont(path) as font:
        names = font["name"]
        localized = {entry.nameID: entry.toUnicode() for entry in names.names
                     if entry.langID == 0x411 and entry.nameID in (1, 2, 4)}
        family = localized.get(1) or names.getDebugName(1)
        style = localized.get(2) or names.getDebugName(2)
        display = localized.get(4) or names.getDebugName(4)
        if family and style and display and display not in (family, f"{family} {style}"):
            display = f"{family} {style}"
        postscript = names.getDebugName(6)
    if not display or not postscript:
        raise ValueError(f"フォント名を取得できません: {path}")
    return {"category": category, "path": str(path), "name": display, "postscript": postscript}


class PrintedTextRecognizer:
    def __init__(self, device="auto", font_overrides=None, experimental_ruby=False):
        import torch
        from hayai_ocr import HayaiOcr
        from safetensors.torch import load_file
        from torchvision.models import resnet50

        self.device = "cuda" if device == "auto" and torch.cuda.is_available() else (
            "cpu" if device == "auto" else device)
        if self.device == "cuda" and not torch.cuda.is_available():
            raise RuntimeError("CUDAを利用できません。--text-device cpu を指定してください")
        font_directory = ROOT / "models/yuzumarker-fontdetection"
        self.font_model = resnet50(weights=None)
        self.font_model.fc = torch.nn.Linear(2048, 6162)
        self.font_model.load_state_dict(load_file(str(font_directory / "model.safetensors")))
        self.font_model.to(self.device).eval()
        self.kernels = json.loads((font_directory / "kernels.json").read_text(encoding="utf-8"))
        self.reader = HayaiOcr(pretrained_model_name_or_path=str(ROOT / "models/hayai-ocr-v2.7-supernova"),
                               device=self.device)
        self.font_overrides = font_overrides
        self.experimental_ruby = experimental_ruby
        self.read_cache = {}
        self.last_styles = {}

    def font_prediction(self, image):
        import torch

        pixels = np.asarray(image.convert("RGB").resize((512, 512), Image.Resampling.BICUBIC)).copy()
        tensor = torch.from_numpy(pixels).permute(2, 0, 1).unsqueeze(0).float().to(self.device) / 255
        with torch.inference_mode():
            output = self.font_model(tensor)[0]
            probabilities = output[:6150].softmax(0).cpu().tolist()
            orientation = output[6150:6152].softmax(0).cpu().tolist()
        self.last_styles = {}
        for style, probability in zip(self.kernels, probabilities):
            self.last_styles[style] = self.last_styles.get(style, 0.0) + probability
        category, confidence, uncertain = classify_styles(zip(self.kernels, probabilities))
        return category, "horizontal" if orientation[0] > orientation[1] else "vertical", confidence, uncertain

    def handwritten(self, image):
        """True for hand lettering, which stays artwork instead of becoming editable type."""
        self.font_prediction(image)
        style, probability = max(self.last_styles.items(), key=lambda item: item[1])
        return style == "handwriting" and probability >= .5

    def read_ink(self, ink):
        rows, columns = np.flatnonzero(ink.any(axis=1)), np.flatnonzero(ink.any(axis=0))
        if not len(rows):
            return ""
        bounds = (int(columns[0]), int(rows[0]), int(columns[-1]) + 1, int(rows[-1]) + 1)
        ink = np.ascontiguousarray(ink[bounds[1]:bounds[3], bounds[0]:bounds[2]])
        key = (ink.shape, ink.tobytes())
        if key not in self.read_cache:
            text = self.reader(normalized_ink(ink, (0, 0, ink.shape[1], ink.shape[0]))).strip()
            self.read_cache[key] = "".join(text.replace("\r", "").split("\n"))
        return self.read_cache[key]

    def non_text_ink(self, mask, direction):
        """Ink sharing a line box with text that adds no character to the OCR result.

        Detection boxes often take in a balloon outline or a hand-drawn mark;
        left in, that ink widens the line and inflates the fitted font size.
        """
        def keeps(candidate, text):
            remaining = iter(candidate)
            return bool(candidate) and all(char in remaining for char in text)

        junk = np.zeros_like(mask)
        for left, top, right, bottom in line_boxes(mask, direction):
            clusters = [cluster for _, cluster in line_clusters(mask, (left, top, right, bottom), direction)]
            if len(clusters) < 2:
                continue
            clusters.sort(key=lambda cluster: int(cluster.sum()), reverse=True)
            section = mask[top:bottom, left:right]
            text = self.read_ink(section)
            if not text:
                continue
            if keeps(self.read_ink(clusters[0]), text):
                dropped = clusters[1:]
            else:
                dropped = [cluster for cluster in clusters[1:]
                           if keeps(self.read_ink(section & ~cluster), text)]
            for cluster in dropped:
                junk[top:bottom, left:right] |= cluster
        return junk

    def recognize(self, image, dpi=350):
        category, direction, confidence, uncertain = self.font_prediction(image)
        font = resolve_font(category, self.font_overrides)
        ink, colour, background = ink_mask(image)
        self.read_cache = {}

        def without_ruby(source):
            if not self.experimental_ruby:
                return source.copy(), []
            from validate_hayai_ruby import detect_ruby

            normalized = Image.fromarray(np.where(source, 0, 255).astype("uint8")).convert("RGB")
            regions = detect_ruby(normalized, direction)
            result = source.copy()
            for region in regions:
                left, top, right, bottom = region["box"]
                result[top:bottom, left:right] = False
            return result, regions

        mask, ruby_regions = without_ruby(ink)
        junk = self.non_text_ink(mask, direction)
        if junk.any():
            # Ruby is judged against the body text, so decide it again without the stray ink.
            mask, ruby_regions = without_ruby(ink & ~junk)
            colour = estimate_ink_colour(image, mask) if mask.any() else colour
        lines = []
        for box in line_boxes(mask, direction):
            whole = self.read_ink(mask[box[1]:box[3], box[0]:box[2]])
            parts = [(self.read_ink(cluster), bounds) for bounds, cluster in line_clusters(mask, box, direction)]
            parts = [part for part in parts if part[0]]
            # Glyphs made of separate strokes (ハ, い) also split; trust the split only if it reads the same.
            if len(parts) < 2 or SequenceMatcher(None, "".join(text for text, _ in parts), whole).ratio() < .8:
                parts = [(whole, box)] if whole else []
            lines.extend(TextLine(text, bounds) for text, bounds in parts)
        if not lines:
            raise ValueError("OCRで活字を認識できませんでした")
        layout = fit_layout(lines, direction, font, colour, background, dpi)
        apply_line_colours(layout, image, mask)
        lines = layout.lines
        apply_tcy(layout, mask)
        if uncertain:
            layout.warnings.append(f"書体分類の確信度が低いため標準書体を使用: {confidence:.3f}")
        for region in ruby_regions:
            reading = self.reader(region["image"]).strip().replace("\n", "")
            if not reading:
                continue
            body = region["body_box"]
            line_index = min(range(len(lines)), key=lambda index: sum(
                abs(lines[index].bounds[axis] - body[axis]) for axis in range(4)))
            line = lines[line_index]
            axis = 1 if direction == "vertical" else 0
            extent = line.bounds[axis + 2] - line.bounds[axis]
            start = round((region["box"][axis] - line.bounds[axis]) / extent * len(line.text))
            end = round((region["box"][axis + 2] - line.bounds[axis]) / extent * len(line.text))
            start = max(0, min(start, len(line.text) - 1))
            end = max(start + 1, min(end, len(line.text)))
            offset = sum(len(previous.text) + 2 for previous in lines[:line_index])
            layout.rubies.append({"start": offset + start, "length": end - start,
                                  "text": reading, "bounds": region["box"]})
        if ruby_regions:
            layout.warnings.append("ルビの読みと親文字範囲は実験的推定です。編集前に確認してください")
        return layout
