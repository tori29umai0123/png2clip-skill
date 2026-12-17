"""Write single-object native CSP text layers using measured version-1 attributes."""

import json
import struct
import uuid
from pathlib import Path

from clip_write import add_layer, as_str


SEED = Path(__file__).resolve().parents[1] / "templates/text_attributes_v1.json"


def utf16_length(text):
    return len(text.encode("utf-16le")) // 2


def pack_runs(runs, style=False):
    return struct.pack("<I", len(runs)) + b"".join(
        struct.pack("<III", start, length, len(value) + (8 if style else 0)) + value
        for start, length, value in runs)


def serialize_attributes(attributes):
    return b"".join(struct.pack("<II", tag, len(value)) + value for tag, value in attributes.items())


def build_text_attributes(layout, frame=None):
    """Serialize the text attributes; ``frame`` is ``text_layout.native_frame(layout)``.

    No object cache is referenced (tag 50 = 0): CLIP STUDIO PAINT then renders the
    text with its own engine when the file is opened, so the first display equals
    what editing the text produces.  Font size and line pitch are snapped to whole
    pixels because CSP derives the frame from the rounded values.
    """
    if frame is None:
        from text_layout import native_frame

        frame = native_frame(layout)
    em, pitch = frame["em"], frame["pitch"]
    attributes = {tag: bytes.fromhex(value) for tag, value in
                  json.loads(SEED.read_text(encoding="utf-8"))["attributes"]}
    text = layout.text
    length = utf16_length(text)
    if not length:
        raise ValueError("空の本文は出力できません")
    for tag in tuple(attributes):
        if tag < 31 or tag == 65:
            attributes[tag] = b""
    attributes[11] = pack_runs([(0, length, bytes(18))], style=True)
    attributes[26] = pack_runs([(0, length, struct.pack("<dd", 100, 100))])
    attributes[12] = pack_runs([(0, length, struct.pack("<H", 0))])
    attributes[13] = pack_runs([(0, length, struct.pack(
        "<Hdd", 1, 0, pitch / em * 100))])
    tracking = []
    offset = 0
    for line in layout.lines:
        count = utf16_length(line.text)
        tracking.append((offset, count, struct.pack("<d", line.tracking_px * 72 / layout.dpi)))
        offset += count + 2
    attributes[14] = pack_runs(tracking)
    for tag in (29, 65):
        attributes[tag] = pack_runs([(0, length, struct.pack("<H", 1))])
    attributes[30] = pack_runs([(0, length, bytes(4))])
    attributes[18] = pack_runs([(0, length, bytes(2))])
    attributes[28] = pack_runs([
        (utf16_length(text[:item["start"]]), utf16_length(text[item["start"]:item["start"] + item["length"]]),
         struct.pack("<H", 1)) for item in layout.tcy]) if layout.tcy else b""
    ruby_runs = []
    for ruby in layout.rubies:
        reading = ruby["text"].encode("utf-16le")
        font = layout.font_name.encode("utf-16le")
        payload = struct.pack("<HHhIHH", 4, 50, -300, 0, len(reading) // 2, len(font) // 2) + reading + font
        start = ruby["start"]
        ruby_runs.append((utf16_length(text[:start]), utf16_length(text[start:start + ruby["length"]]), payload))
    attributes[19] = pack_runs(ruby_runs) if ruby_runs else b""
    attributes[31] = layout.font_name.encode("utf-8")
    attributes[32] = struct.pack("<I", max(1, round(em * 72 / layout.dpi * 100)))
    # Measured: 0x10 = vertical, 0 = horizontal (the seed is a vertical sample).
    attributes[33] = struct.pack("<I", 0x10 if layout.direction == "vertical" else 0)
    attributes[34] = struct.pack("<3I", *(int(value) * 0x01010101 for value in layout.colour))
    attributes[35] = struct.pack("<I", int(layout.direction == "vertical"))
    attributes[44] = struct.pack("<I", round(layout.dpi / 72 * 1000))
    attributes[39] = bytes(8)
    attributes[50] = struct.pack("<I", 0)
    left, top, right, bottom = frame["bounds"]
    attributes[42] = struct.pack("<4i", left, top, right, bottom)
    attributes[63] = struct.pack("<2i", right - left, bottom - top)
    x0, y0, x1, y1 = frame["quad"]
    attributes[64] = struct.pack("<8i", *(value * 100 for value in (x0, y0, x1, y0, x1, y1, x0, y1)))
    attributes[72] = struct.pack("<2i", *frame["anchor"])
    display = layout.font_name.encode("utf-8")
    postscript = layout.postscript_name.encode("utf-8")
    attributes[57] = struct.pack("<HH", 1, len(display)) + display + struct.pack("<H", len(postscript)) + postscript
    additional = {}
    for tag, value in attributes.items():
        if tag < 31 or tag == 65:
            if not value:
                additional[tag] = b""
            else:
                count = struct.unpack_from("<I", value)[0]
                entry = b"\x00\x00\x01" + bytes(11) if tag == 11 else struct.pack("<I", 0 if tag == 28 else 1)
                additional[tag] = struct.pack("<I", count) + (struct.pack("<I", len(entry)) + entry) * count
        else:
            additional[tag] = b"" if tag == 57 else value
    serialized = serialize_attributes(additional)
    return serialize_attributes(attributes), struct.pack("<I", len(serialized)) + serialized


def add_text_layer(clip, template_layer, name, layout, parent=None, after=None):
    from text_layout import render_layout

    columns = {row[1] for row in clip.db.execute("PRAGMA table_info(Layer)")}
    types = {"MaterialContentType": "INTEGER", "TextLayerType": "INTEGER",
             "TextLayerString": "BLOB", "TextLayerAttributes": "BLOB",
             "TextLayerStringArray": "BLOB", "TextLayerAttributesArray": "BLOB",
             "TextLayerAddAttributesV01": "BLOB", "TextLayerAttributesVersion": "INTEGER",
             "TextLayerVersion": "INTEGER", "TextLayerNameAutoChangeEnabled": "INTEGER"}
    for column, storage in types.items():
        if column not in columns:
            clip.db.execute(f'ALTER TABLE Layer ADD COLUMN "{column}" {storage} DEFAULT NULL')
    cache, origin = render_layout(layout)
    layer_id = add_layer(clip, template_layer, name, parent=parent, after=after, overrides={
        "LayerType": 0, "LayerFolder": 0, "LayerOffsetX": 0, "LayerOffsetY": 0,
        "DrawToRenderOffscreenType": 40, "DrawToRenderMipmapType": 40,
        "MoveOffsetAndExpandType": 50, "MaterialContentType": 110,
        "TextLayerType": 0, "TextLayerString": layout.text.encode("utf-8"),
        "TextLayerAttributesVersion": 1, "TextLayerNameAutoChangeEnabled": 0,
        "TextLayerStringArray": None, "TextLayerAttributesArray": None,
    })
    # The Pillow image is only used by the caller for CanvasPreview.  The layer keeps
    # no text-object Offscreen, which makes CSP draw the text itself on open.
    attributes, additional = build_text_attributes(layout)
    clip.db.execute("UPDATE Layer SET TextLayerAttributes=?,TextLayerAddAttributesV01=? WHERE MainId=?",
                    (attributes, additional, layer_id))
    empty_identifier = clip.db.execute(
        "SELECT o.BlockData FROM Layer l JOIN Mipmap m ON l.LayerRenderMipmap=m.MainId "
        "JOIN MipmapInfo mi ON m.BaseMipmapInfo=mi.MainId JOIN Offscreen o ON mi.Offscreen=o.MainId "
        "WHERE l.MainId=?", (layer_id,)).fetchone()[0]
    clip.externals = [(identifier, payload) for identifier, payload in clip.externals
                      if as_str(identifier) != as_str(empty_identifier)]
    if len(clip.head_body) != 40:
        raise ValueError("未対応のCLIPヘッダーです")
    clip.head_body = clip.head_body[:24] + uuid.uuid4().bytes
    return layer_id, cache, origin
