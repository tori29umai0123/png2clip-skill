"""Resolve configured fonts for editable CLIP text layers."""

import configparser
import os
from pathlib import Path


ROOT = Path(__file__).resolve().parent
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
    if "antique" in values:
        values["mincho"] = values.pop("antique")
    unknown = set(values) - FONT_FILES.keys()
    if unknown:
        raise ValueError("fonts.ini の未知の分類: " + ", ".join(sorted(unknown)))
    return {category: value.strip() for category, value in values.items() if value.strip()}


def resolve_font(category, overrides=None):
    from fontTools.ttLib import TTFont

    category = STYLE_ALIASES.get(category, category)
    overrides = {STYLE_ALIASES.get(key, key): value for key, value in (overrides or {}).items()}
    configured = {**load_font_config(), **overrides}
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
