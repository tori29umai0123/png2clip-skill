import importlib.util
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw


SCRIPT = Path(__file__).resolve().parents[1] / "png2clip-skill" / "scripts" / "png2clip.py"
SPEC = importlib.util.spec_from_file_location("png2clip_skill_script", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def write_inventory(destination, records, present_layers):
    panels = {}
    for record in records:
        folder = record["folder"]
        panels[folder] = {"reviewed": True, "elements": {
            layer_name: [layer_name] if layer_name in present_layers[folder] else []
            for layer_name in MODULE.LAYERS}}
    (destination / "inventory.json").write_text(json.dumps({"panels": panels}), encoding="utf-8")


class LayerAssemblyTests(unittest.TestCase):
    def test_writer_modules_and_template_are_bundled(self):
        MODULE.source_modules()
        for module_name in ("clip_build", "clip_encode", "clip_validate", "clip_write", "clip_text"):
            self.assertEqual(Path(importlib.util.find_spec(module_name).origin).resolve().parent,
                             MODULE.BUNDLED_ROOT)
        self.assertTrue(MODULE.CLIP_TEMPLATE.is_file())

    def test_prepare_requires_codex_panel_coordinates(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "source.png"
            Image.new("RGBA", (20, 10), "white").save(source)
            args = type("Args", (), {"input": source, "output": Path(temporary) / "output",
                                     "panels": None})()
            with self.assertRaisesRegex(ValueError, "--panels"):
                MODULE.prepare(args)

    def test_editable_text_requires_codex_specification(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary)
            (destination / "speech_shapes.json").write_text(
                json.dumps({"panel_01": [{"text_box": [0, 0, 10, 10]}]}), encoding="utf-8")
            manifest = {"panels": [{"folder": "panel_01", "bounds": [0, 0, 10, 10]}]}
            MODULE.source_modules()
            with self.assertRaisesRegex(FileNotFoundError, "codex_text.json"):
                MODULE.recognize_text(destination, manifest)

    def test_codex_ruby_is_attached_to_native_text_layout(self):
        MODULE.source_modules()
        specification = {"direction": "vertical", "font_category": "mincho",
                         "font_size_px": 24,
                         "lines": [{"text": "異民族", "bounds": [30, 20, 60, 100]}],
                         "rubies": [{"start": 0, "length": 2, "text": "バルバロイ",
                                     "bounds": [61, 20, 72, 70]}]}
        layout = MODULE.codex_text_layout(specification, [20, 10, 80, 110], 72,
                                          "panel_01_01")
        self.assertEqual(layout.rubies, [{"start": 0, "length": 2,
                                         "text": "バルバロイ", "bounds": (41, 10, 52, 60)}])
        from clip_text import build_text_attributes
        self.assertIn(b"\x13\x00\x00\x00", build_text_attributes(layout)[0])

    def test_codex_ruby_rejects_invalid_base_range(self):
        MODULE.source_modules()
        specification = {"direction": "vertical", "font_category": "mincho",
                         "lines": [{"text": "異民族", "bounds": [30, 20, 60, 100]}],
                         "rubies": [{"start": 2, "length": 2, "text": "バルバロイ",
                                     "bounds": [61, 20, 72, 70]}]}
        with self.assertRaisesRegex(ValueError, "Invalid Codex ruby"):
            MODULE.codex_text_layout(specification, [20, 10, 80, 110], 72,
                                     "panel_01_01")

    def test_vertical_punctuation_uses_supported_upright_glyphs(self):
        MODULE.source_modules()
        specification = {"direction": "vertical", "font_category": "mincho",
                         "font_size_px": 32,
                         "lines": [{"text": "あ。ー…、", "bounds": [10, 10, 44, 170]}]}
        layout = MODULE.codex_text_layout(specification, [0, 0, 60, 180], 72,
                                          "panel_01_01")
        self.assertEqual(layout.lines[0].text, "あ︒ー︙︑")
        from text_layout import render_layout
        cache, origin = render_layout(layout)
        page = Image.new("RGBA", (80, 200))
        page.alpha_composite(cache, origin)
        punctuation = page.getchannel("A").crop((10, 43, 44, 74)).getbbox()
        self.assertIsNotNone(punctuation)
        self.assertGreaterEqual(punctuation[0], 13)
        specification["direction"] = "horizontal"
        horizontal = MODULE.codex_text_layout(specification, [0, 0, 60, 180], 72,
                                               "panel_01_01")
        self.assertEqual(horizontal.lines[0].text, "あ。ー…、")

    def test_vertical_long_mark_preview_is_upright_and_text_remains_editable(self):
        MODULE.source_modules()
        specification = {"direction": "vertical", "font_category": "mincho",
                         "font_size_px": 80,
                         "lines": [{"text": "ー", "bounds": [10, 10, 90, 90]}]}
        layout = MODULE.codex_text_layout(specification, [0, 0, 100, 100], 72,
                                          "panel_01_01")
        from text_layout import render_layout
        rendered, _ = render_layout(layout)
        self.assertGreater(rendered.height, rendered.width)
        self.assertEqual(layout.text, "ー")
        from clip_text import build_text_attributes
        self.assertTrue(build_text_attributes(layout)[0])

    def test_speech_mask_follows_outline_instead_of_rough_ellipse(self):
        source = Image.new("RGBA", (64, 64), (240, 180, 80, 255))
        ImageDraw.Draw(source).ellipse((10, 10, 53, 53), fill="white", outline="black", width=2)
        region = {"kind": "ellipse", "points": [6, 6, 57, 57],
                  "text_box": [20, 20, 44, 44]}
        mask = MODULE.speech_region_mask(source, region)
        self.assertEqual(mask.getpixel((8, 8)), 0)
        self.assertEqual(mask.getpixel((32, 32)), 255)
        self.assertEqual(mask.getpixel((10, 32)), 255)

    def test_speech_mask_discards_background_inside_coarse_rectangle(self):
        source = Image.new("RGBA", (100, 100), (70, 70, 70, 255))
        ImageDraw.Draw(source).ellipse((30, 20, 70, 80), fill="white", outline="black", width=3)
        region = {"kind": "rectangle", "points": [0, 0, 95, 95],
                  "text_box": [42, 35, 58, 65]}
        mask = MODULE.speech_region_mask(source, region)
        self.assertEqual(mask.getpixel((5, 5)), 0)
        self.assertEqual(mask.getpixel((50, 50)), 255)
        self.assertEqual(mask.getpixel((30, 50)), 255)

    def test_speech_mask_never_uses_coarse_shape_when_interior_is_missing(self):
        source = Image.new("RGBA", (40, 40), "black")
        region = {"kind": "rectangle", "points": [5, 5, 35, 35],
                  "text_box": [10, 10, 30, 30]}
        with self.assertRaisesRegex(ValueError, "Speech interior was not found"):
            MODULE.speech_region_mask(source, region)

    def test_handwritten_balloon_keeps_its_fill_without_ocr(self):
        source = Image.new("RGBA", (64, 64), (240, 180, 80, 255))
        ImageDraw.Draw(source).ellipse((10, 10, 53, 53), fill="white", outline="black", width=2)
        region = {"kind": "ellipse", "points": [6, 6, 57, 57],
                  "text_box": [20, 20, 44, 44], "ocr": False}
        mask = MODULE.speech_region_mask(source, region)
        self.assertEqual(mask.getpixel((32, 32)), 255)
        self.assertEqual(mask.getpixel((8, 8)), 0)

    def test_alpha_cleanup_removes_only_low_opacity_fringe(self):
        image = Image.new("RGBA", (3, 1))
        image.putdata([(0, 0, 0, 16), (0, 0, 0, 128), (0, 0, 0, 255)])
        cleaned = MODULE.tighten_alpha(image)
        self.assertEqual(list(cleaned.getchannel("A").getdata()), [0, 128, 255])
        self.assertEqual(list(MODULE.tighten_alpha(cleaned).getchannel("A").getdata()),
                         [0, 128, 255])

    def test_frame_is_uniform_black_and_never_copies_source_pixels(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary)
            source = destination / "source.png"
            Image.new("RGBA", (30, 20), (240, 120, 70, 255)).save(source)
            records = []
            for number, (left, width) in enumerate(((1, 8), (12, 16)), 1):
                folder = destination / f"panel_{number:02d}"
                folder.mkdir()
                Image.new("RGBA", (width, 12), "white").save(folder / "4_BACKGROUND.png")
                records.append({"folder": folder.name, "bounds": [left, 2, left + width, 14],
                                "panel": {"x": left, "y": 2, "width": width, "height": 12,
                                          "polygons": [[[left, 2], [left + width, 2],
                                                        [left + width, 14], [left, 14]]]}})
            manifest = {"source": str(source), "size": [30, 20], "panels": records}
            groups, _, _, _, _ = MODULE.assemble(destination, manifest)
            for record, (_, _, _, frame) in zip(records, groups):
                self.assertEqual(set(frame.getdata()), {(0, 0, 0, 0), (0, 0, 0, 255)},
                                 record["folder"])
                self.assertEqual(frame.getpixel((record["panel"]["x"], 2)), (0, 0, 0, 255))

    def test_unapproved_exterior_pixels_do_not_escape_panel(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary)
            source = destination / "source.png"
            Image.new("RGBA", (10, 10), "white").save(source)
            folder = destination / "panel_01"
            folder.mkdir()
            Image.new("RGBA", (10, 10), "white").save(folder / "4_BACKGROUND.png")
            character = Image.new("RGBA", (10, 10))
            ImageDraw.Draw(character).rectangle((3, 3, 7, 6), fill="black")
            character.save(folder / "3_CHARACTERS.png")
            manifest = {"source": str(source), "size": [10, 10], "panels": [{
                "folder": "panel_01", "bounds": [0, 0, 10, 10],
                "panel": {"polygons": [[[0, 0], [4, 0], [4, 9], [0, 9]]]}}]}
            groups, overflow, preview, _, _ = MODULE.assemble(destination, manifest)
            self.assertEqual(overflow, [])
            self.assertEqual(preview.getpixel((7, 4)), (255, 255, 255, 255))
            self.assertEqual(preview.getpixel((3, 4)), (0, 0, 0, 255))
            self.assertEqual(groups[0][1].getpixel((7, 4)), 0)
            character_layer = dict(groups[0][2])["3_CHARACTERS"]
            self.assertEqual(character_layer.getpixel((7, 4))[3], 0)

    def test_layer_page_previews_include_only_masked_layers_and_approved_overflow(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary)
            size = (6, 4)
            background = Image.new("RGBA", size)
            background.putpixel((0, 0), (20, 30, 40, 255))
            character = Image.new("RGBA", size)
            character.putpixel((1, 1), (100, 110, 120, 255))
            speech = Image.new("RGBA", size)
            speech.putpixel((2, 2), (240, 240, 240, 255))
            handwriting = Image.new("RGBA", size)
            handwriting.putpixel((3, 2), (10, 20, 30, 255))
            symbol = Image.new("RGBA", size)
            symbol.putpixel((4, 2), (40, 50, 60, 255))
            overflow_character = Image.new("RGBA", size)
            overflow_character.putpixel((5, 1), (130, 140, 150, 255))
            groups = [("panel_01", Image.new("L", size),
                       [("4_BACKGROUND", background), ("3_CHARACTERS", character),
                        ("1_SPEECH_BALLOONS", speech), ("1_SYMBOL", symbol),
                        ("1_HANDWRITING", handwriting)], Image.new("RGBA", size, "black"))]
            saved = MODULE.save_layer_pages(destination, size, groups,
                                            [("panel_01 3_CHARACTERS", overflow_character)])
            self.assertEqual(saved, ["handwriting_page.png", "symbol_page.png", "speech_page.png",
                                     "characters_page.png", "background_page.png"])
            with Image.open(destination / "handwriting_page.png") as page:
                self.assertEqual(page.getpixel((3, 2)), (10, 20, 30, 255))
                self.assertEqual(page.getpixel((4, 2))[3], 0)
            with Image.open(destination / "symbol_page.png") as page:
                self.assertEqual(page.getpixel((4, 2)), (40, 50, 60, 255))
                self.assertEqual(page.getpixel((3, 2))[3], 0)
            with Image.open(destination / "speech_page.png") as page:
                self.assertEqual(page.getpixel((2, 2)), (240, 240, 240, 255))
                self.assertEqual(page.getpixel((0, 0))[3], 0)
                self.assertEqual(page.getpixel((5, 1))[3], 0)
                self.assertEqual(page.getpixel((3, 2))[3], 0)
            with Image.open(destination / "characters_page.png") as page:
                self.assertEqual(page.size, size)
                self.assertEqual(page.getpixel((1, 1)), (100, 110, 120, 255))
                self.assertEqual(page.getpixel((5, 1)), (130, 140, 150, 255))
                self.assertEqual(page.getpixel((0, 0))[3], 0)
            with Image.open(destination / "background_page.png") as page:
                self.assertEqual(page.getpixel((0, 0)), (20, 30, 40, 255))
                self.assertEqual(page.getpixel((1, 1))[3], 0)

    def test_build_omits_layers_that_do_not_exist(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary)
            source = destination / "source.png"
            Image.new("RGBA", (8, 8), "white").save(source)
            folder = destination / "panel_01"
            folder.mkdir()
            Image.new("RGBA", (8, 8), "white").save(folder / "4_BACKGROUND.png")
            manifest = {"source": str(source), "size": [8, 8],
                        "panels": [{"folder": "panel_01", "bounds": [0, 0, 8, 8],
                                    "panel": {"polygons": [[[0, 0], [8, 0], [8, 8], [0, 8]]]}}]}
            (destination / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            write_inventory(destination, manifest["panels"], {"panel_01": {"4_BACKGROUND"}})
            Image.new("RGBA", (8, 8), "black").save(destination / "handwriting_page.png")
            MODULE.build(type("Args", (), {"output": destination})())
            report = json.loads((destination / "build.json").read_text(encoding="utf-8"))
            self.assertEqual(report["omitted_layers"], [f"panel_01 {name}" for name in MODULE.LAYERS[:-1][::-1]])
            self.assertEqual(report["element_counts"]["panel_01"]["4_BACKGROUND"], 1)
            self.assertEqual(report["layer_previews"], ["background_page.png"])
            for filename in ("handwriting_page.png", "symbol_page.png", "speech_page.png",
                             "characters_page.png"):
                self.assertFalse((destination / filename).exists())
            with Image.open(destination / "background_page.png") as page:
                self.assertEqual(page.getpixel((4, 4)), (255, 255, 255, 255))
            from clip_write import ClipFile

            clip = ClipFile(destination / "page.clip")
            try:
                names = [row[0] for row in clip.db.execute("SELECT LayerName FROM Layer")]
                self.assertIn("4_BACKGROUND", names)
                self.assertNotIn("1_SPEECH_BALLOONS", names)
                self.assertNotIn("2_FOREGROUND", names)
                self.assertNotIn("3_CHARACTERS", names)
                self.assertNotIn("1_HANDWRITING", names)
                self.assertNotIn("1_SYMBOL", names)
            finally:
                clip.close()

    def test_legacy_inventory_without_handwriting_and_symbols_still_loads(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary)
            inventory = {"panels": {"panel_01": {"reviewed": True, "elements": {
                "1_SPEECH_BALLOONS": [], "2_FOREGROUND": [],
                "3_CHARACTERS": [], "4_BACKGROUND": ["scene"]}}}}
            (destination / "inventory.json").write_text(json.dumps(inventory), encoding="utf-8")
            counts = MODULE.load_inventory(destination, {"panels": [{"folder": "panel_01"}]})
            self.assertEqual(counts["panel_01"]["1_HANDWRITING"], 0)
            self.assertEqual(counts["panel_01"]["1_SYMBOL"], 0)

    def test_handwriting_and_symbols_build_as_raster_without_text(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary)
            source = destination / "source.png"
            Image.new("RGBA", (12, 10), "white").save(source)
            folder = destination / "panel_01"
            folder.mkdir()
            Image.new("RGBA", (12, 10), "white").save(folder / "4_BACKGROUND.png")
            for layer_name, position in (("1_HANDWRITING", (2, 3)), ("1_SYMBOL", (8, 3))):
                image = Image.new("RGBA", (12, 10))
                image.putpixel(position, (0, 0, 0, 255))
                image.save(folder / f"{layer_name}.png")
            record = {"folder": "panel_01", "bounds": [0, 0, 12, 10],
                      "panel": {"polygons": [[[0, 0], [12, 0], [12, 10], [0, 10]]]}}
            manifest = {"source": str(source), "size": [12, 10], "panels": [record]}
            (destination / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            write_inventory(destination, [record], {"panel_01": {
                "1_HANDWRITING", "1_SYMBOL", "4_BACKGROUND"}})
            MODULE.build(type("Args", (), {"output": destination})())
            report = json.loads((destination / "build.json").read_text(encoding="utf-8"))
            self.assertEqual(report["editable_text_layers"], 0)
            self.assertEqual(report["layer_previews"],
                             ["handwriting_page.png", "symbol_page.png", "background_page.png"])
            with Image.open(destination / "handwriting_page.png") as page:
                self.assertEqual(page.getpixel((2, 3)), (0, 0, 0, 255))
                self.assertEqual(page.getpixel((8, 3))[3], 0)
            with Image.open(destination / "symbol_page.png") as page:
                self.assertEqual(page.getpixel((8, 3)), (0, 0, 0, 255))
            from clip_write import ClipFile

            clip = ClipFile(destination / "page.clip")
            try:
                names = [row[0] for row in clip.db.execute("SELECT LayerName FROM Layer")]
                self.assertIn("1_HANDWRITING", names)
                self.assertIn("1_SYMBOL", names)
            finally:
                clip.close()

    def test_import_layer_resizes_only_when_requested(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary)
            (destination / "panel_01").mkdir()
            manifest = {"panels": [{"bounds": [0, 0, 12, 9], "folder": "panel_01"}]}
            (destination / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            write_inventory(destination, manifest["panels"], {"panel_01": {"2_FOREGROUND"}})
            generated = destination / "generated.png"
            generated_image = Image.new("RGBA", (24, 18))
            ImageDraw.Draw(generated_image).point((12, 9), fill="black")
            generated_image.save(generated)
            args = type("Args", (), {"output": destination, "panel": 1, "layer": "2_FOREGROUND",
                                     "image": generated, "resize": False, "replace": False})()
            with self.assertRaises(ValueError):
                MODULE.import_layer(args)
            args.resize = True
            MODULE.import_layer(args)
            with Image.open(destination / "panel_01" / "2_FOREGROUND.png") as imported:
                self.assertEqual(imported.size, (12, 9))

    def test_prepare_with_manual_panels_writes_reference_and_manifest(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = base / "source.png"
            Image.new("RGBA", (20, 10), "white").save(source)
            panel_file = base / "panels.json"
            panel_file.write_text(json.dumps([{"x": 2, "y": 1, "width": 8, "height": 6}]), encoding="utf-8")
            destination = base / "output"
            args = type("Args", (), {"input": source, "output": destination, "panels": panel_file,
                                     "margin": 2})()
            MODULE.prepare(args)
            with Image.open(destination / "panel_01" / "reference.png") as reference:
                self.assertEqual(reference.size, (12, 9))
            manifest = json.loads((destination / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["panels"][0]["bounds"], [0, 0, 12, 9])
            self.assertEqual(Path(manifest["source"]), destination / "source.png")
            self.assertTrue((destination / "source.png").is_file())
            inventory = json.loads((destination / "inventory.json").read_text(encoding="utf-8"))
            self.assertFalse(inventory["panels"]["panel_01"]["reviewed"])

    def test_web_prepare_crops_to_panels_with_five_pixel_padding(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = base / "source.png"
            Image.new("RGBA", (200, 100), "white").save(source)
            panels = base / "panels.json"
            panels.write_text(json.dumps([{"x": 20, "y": 10, "width": 100, "height": 50}]),
                              encoding="utf-8")
            destination = base / "output"
            args = type("Args", (), {"input": source, "output": destination, "panels": panels,
                                     "margin": 10, "mode": "web",
                                     "web_max_width": 100, "web_max_height": 100})()
            MODULE.prepare(args)
            manifest = json.loads((destination / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["size"], [100, 55])
            self.assertEqual(manifest["dpi"], 72)
            self.assertEqual(manifest["content_bounds"], [20, 10, 120, 60])
            self.assertEqual(manifest["panels"][0]["panel"]["x"], 5)
            self.assertEqual(manifest["panels"][0]["bounds"], [0, 0, 100, 55])
            with Image.open(destination / "source_original.png") as preserved:
                self.assertEqual(preserved.size, (200, 100))
            write_inventory(destination, manifest["panels"], {"panel_01": {"4_BACKGROUND"}})
            with Image.open(destination / "panel_01" / "reference.png") as reference:
                reference.save(destination / "panel_01" / "4_BACKGROUND.png")
            MODULE.build(type("Args", (), {"output": destination})())
            from clip_write import ClipFile

            clip = ClipFile(destination / "page.clip")
            try:
                self.assertEqual(clip.db.execute(
                    "SELECT CanvasWidth, CanvasHeight, CanvasResolution FROM Canvas"
                ).fetchone(), (100, 55, 72))
            finally:
                clip.close()
            page, scale, offset_x, offset_y, dpi = MODULE.page_layout(
                Image.new("RGBA", (20, 10)), "web", "B5-mono", 100, 100)
            self.assertEqual((page.size, scale, offset_x, offset_y, dpi),
                             ((30, 20), 1.0, 5, 5, 72))

    def test_web_content_bounds_include_protruding_art(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = base / "source.png"
            Image.new("RGBA", (200, 100), "white").save(source)
            panels = base / "panels.json"
            panels.write_text(json.dumps([{"x": 20, "y": 10, "width": 100, "height": 50}]),
                              encoding="utf-8")
            destination = base / "output"
            args = type("Args", (), {"input": source, "output": destination, "panels": panels,
                                     "margin": 10, "mode": "web",
                                     "content_bounds": [0, 5, 130, 70],
                                     "web_max_width": 200, "web_max_height": 100})()
            MODULE.prepare(args)
            manifest = json.loads((destination / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["content_bounds"], [0, 5, 130, 70])
            self.assertEqual(manifest["size"], [140, 75])
            self.assertEqual(manifest["panels"][0]["panel"]["x"], 25)
            self.assertEqual(manifest["panels"][0]["panel"]["y"], 10)

    def test_web_uses_union_of_all_panels(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = base / "source.png"
            Image.new("RGBA", (200, 120), "white").save(source)
            panels = base / "panels.json"
            panels.write_text(json.dumps([
                {"x": 20, "y": 10, "width": 40, "height": 30},
                {"x": 100, "y": 60, "width": 40, "height": 30},
            ]), encoding="utf-8")
            destination = base / "output"
            args = type("Args", (), {"input": source, "output": destination, "panels": panels,
                                     "margin": 0, "mode": "web"})()
            MODULE.prepare(args)
            manifest = json.loads((destination / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["content_bounds"], [20, 10, 140, 90])
            self.assertEqual(manifest["size"], [130, 90])
            self.assertEqual([record["panel"]["x"] for record in manifest["panels"]], [5, 85])

    def test_manuscript_prepare_centers_panel_bounds_not_original_margins(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = base / "source.png"
            Image.new("RGBA", (200, 100), "white").save(source)
            panels = base / "panels.json"
            panels.write_text(json.dumps([{"x": 20, "y": 10, "width": 100, "height": 50}]),
                              encoding="utf-8")
            destination = base / "output"
            args = type("Args", (), {"input": source, "output": destination, "panels": panels,
                                     "margin": 0, "mode": "manuscript",
                                     "preset": "A6-color"})()
            MODULE.prepare(args)
            manifest = json.loads((destination / "manifest.json").read_text(encoding="utf-8"))
            panel = manifest["panels"][0]["panel"]
            self.assertEqual(manifest["content_bounds"], [20, 10, 120, 60])
            self.assertEqual(panel["width"], round(100 * manifest["scale"]))
            self.assertAlmostEqual(panel["x"] + panel["width"] / 2,
                                   manifest["size"][0] / 2, delta=1)
            self.assertAlmostEqual(panel["y"] + panel["height"] / 2,
                                   manifest["size"][1] / 2, delta=1)

    def test_paper_color_auto_detects_black_and_gradient(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            panels = base / "panels.json"
            panels.write_text(json.dumps([{"x": 20, "y": 20, "width": 60, "height": 60}]),
                              encoding="utf-8")
            for name in ("black", "gradient"):
                source = base / f"{name}.png"
                image = Image.new("RGBA", (100, 100), "black")
                if name == "gradient":
                    for position in range(100):
                        ImageDraw.Draw(image).line((0, position, 99, position),
                                                    fill=(position * 255 // 99,) * 3 + (255,))
                ImageDraw.Draw(image).rectangle((20, 20, 79, 79), fill="white")
                image.save(source)
                destination = base / name
                args = type("Args", (), {"input": source, "output": destination, "panels": panels,
                                         "margin": 0, "mode": "web"})()
                MODULE.prepare(args)
                manifest = json.loads((destination / "manifest.json").read_text(encoding="utf-8"))
                self.assertEqual(manifest["paper_style"]["kind"], name)
                with Image.open(destination / "source.png") as prepared:
                    self.assertEqual(prepared.getpixel((0, 0))[3], 255)
                    from paper import make_paper

                    paper = make_paper(tuple(manifest["size"]), manifest["paper_style"])
                    self.assertEqual(prepared.getpixel((0, 0)), paper.getpixel((0, 0)))
                    if name == "black":
                        self.assertEqual(prepared.getpixel((0, 0)), (0, 0, 0, 255))
                    else:
                        self.assertLess(prepared.getpixel((0, 0))[0],
                                        prepared.getpixel((0, prepared.height - 1))[0])

    def test_original_mode_retains_full_input_size(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = base / "source.png"
            Image.new("RGBA", (200, 100), "black").save(source)
            panels = base / "panels.json"
            panels.write_text(json.dumps([{"x": 20, "y": 10, "width": 100, "height": 50}]),
                              encoding="utf-8")
            destination = base / "output"
            args = type("Args", (), {"input": source, "output": destination, "panels": panels,
                                     "margin": 0})()
            MODULE.prepare(args)
            manifest = json.loads((destination / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["size"], [200, 100])
            self.assertEqual(manifest["panels"][0]["panel"]["x"], 20)

    def test_manual_paper_color_is_used_in_preview(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = base / "source.png"
            Image.new("RGBA", (40, 30), "white").save(source)
            panels = base / "panels.json"
            panels.write_text(json.dumps([{"x": 10, "y": 5, "width": 20, "height": 20}]),
                              encoding="utf-8")
            destination = base / "output"
            args = type("Args", (), {"input": source, "output": destination, "panels": panels,
                                     "margin": 0, "mode": "web",
                                     "paper_color": "#445566"})()
            MODULE.prepare(args)
            manifest = json.loads((destination / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["paper_style"], {"kind": "manual", "color": "#445566"})
            write_inventory(destination, manifest["panels"], {"panel_01": {"4_BACKGROUND"}})
            with Image.open(destination / "panel_01" / "reference.png") as reference:
                reference.save(destination / "panel_01" / "4_BACKGROUND.png")
            MODULE.build(type("Args", (), {"output": destination})())
            with Image.open(destination / "preview.png") as preview:
                self.assertEqual(preview.getpixel((0, 0)), (68, 85, 102, 255))

    def test_transparent_outer_page_uses_white_paper_and_tight_web_bounds(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = base / "source.png"
            image = Image.new("RGBA", (100, 80), (0, 0, 0, 0))
            ImageDraw.Draw(image).rectangle((20, 10, 79, 69), fill="white", outline="black")
            image.save(source)
            panels = base / "panels.json"
            panels.write_text(json.dumps([{"x": 20, "y": 10, "width": 60, "height": 60}]),
                              encoding="utf-8")
            destination = base / "output"
            args = type("Args", (), {"input": source, "output": destination, "panels": panels,
                                     "margin": 0, "mode": "web"})()
            MODULE.prepare(args)
            manifest = json.loads((destination / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["paper_style"]["kind"], "white")
            self.assertEqual(manifest["size"], [70, 70])
            self.assertEqual(manifest["panels"][0]["panel"]["x"], 5)
            self.assertEqual(manifest["panels"][0]["panel"]["y"], 5)
            with Image.open(destination / "source.png") as prepared:
                self.assertEqual(prepared.getpixel((0, 0)), (255, 255, 255, 255))
                self.assertEqual(prepared.getpixel((4, 35)), (255, 255, 255, 255))
                self.assertEqual(prepared.getpixel((5, 35)), (0, 0, 0, 255))

    def test_opaque_outer_page_is_analyzed_even_if_panel_is_transparent(self):
        MODULE.source_modules()
        from paper import analyze

        panel = {"x": 20, "y": 20, "width": 60, "height": 60}
        image = Image.new("RGBA", (100, 100), "black")
        ImageDraw.Draw(image).rectangle((20, 20, 79, 79), fill=(0, 0, 0, 0))
        self.assertEqual(analyze(image, [panel]), {"kind": "black"})
        ImageDraw.Draw(image).rectangle((0, 0, 4, 99), fill=(0, 0, 0, 0))
        self.assertEqual(analyze(image, [panel]), {"kind": "black"})

    def test_manuscript_layout_uses_paper_and_inner_border(self):
        page, scale, offset_x, offset_y, dpi = MODULE.page_layout(
            Image.new("RGBA", (20, 40), "black"), "manuscript", "A6-color", 1080, 1920)
        geometry = MODULE.manuscript_geometry("A6-color")
        self.assertEqual(page.size, (round(128 * 350 / 25.4), round(182 * 350 / 25.4)))
        self.assertEqual(dpi, 350)
        self.assertGreater(offset_x, 0)
        self.assertGreater(offset_y, 0)
        self.assertEqual(page.getpixel((0, 0)), (255, 255, 255, 255))
        self.assertEqual(page.getpixel((offset_x, offset_y)), (0, 0, 0, 255))
        panel = MODULE.transform_panel({"x": 0, "y": 0, "width": 20, "height": 40,
                                        "polygons": [[[0, 0], [20, 0], [20, 40], [0, 40]]]},
                                       scale, offset_x, offset_y, page.size)
        self.assertEqual((panel["x"], panel["y"]), (offset_x, offset_y))
        self.assertGreaterEqual(panel["x"], geometry["inner"][0] - 1)
        self.assertGreaterEqual(panel["y"], geometry["inner"][1] - 1)
        self.assertLessEqual(panel["x"] + panel["width"], geometry["inner"][2] + 1)
        self.assertLessEqual(panel["y"] + panel["height"], geometry["inner"][3] + 1)
        self.assertEqual(MODULE.PRINT_PRESETS["B5-mono"][3], 600)

    def test_b5_manuscript_geometry_and_marks(self):
        geometry = MODULE.manuscript_geometry("B5-mono")
        self.assertEqual(geometry["paper_mm"], [210, 297])
        self.assertEqual(geometry["trim_mm"], [182, 257])
        self.assertEqual(geometry["bleed_mm"], 5)
        self.assertEqual(geometry["inner_mm"], [149, 219])
        self.assertEqual(geometry["canvas"], [round(210 * 600 / 25.4), round(297 * 600 / 25.4)])
        self.assertTrue(all(geometry["bleed"][index] < geometry["trim"][index] < geometry["inner"][index]
                            for index in (0, 1)))
        self.assertTrue(all(geometry["inner"][index] < geometry["trim"][index] < geometry["bleed"][index]
                            for index in (2, 3)))
        guides = dict(MODULE.manuscript_guide_layers(geometry))
        self.assertEqual(len(guides), 4)
        marks = guides["トンボ / Crop Marks"]
        self.assertGreater(marks.getchannel("A").getbbox()[2], geometry["bleed"][2])

    def test_native_manuscript_guides_match_reference_clip(self):
        geometry = MODULE.manuscript_geometry("B5-mono")
        with sqlite3.connect(":memory:") as database:
            database.execute("CREATE TABLE Canvas (CanvasUnit INTEGER, CanvasWidth REAL, "
                             "CanvasHeight REAL)")
            database.execute("INSERT INTO Canvas VALUES (0, 4961, 7016)")
            MODULE.set_native_manuscript_guides(database, geometry)
            self.assertEqual(database.execute(
                "SELECT CanvasUnit, CanvasWidth, CanvasHeight, CropFrameUnitKind, "
                "CropFrameWidth, CropFrameHeight, CropFrameDitch, "
                "CropFrameInnerWidth, CropFrameInnerHeight, CropFrameDesignationType, "
                "CropFrameShow FROM Canvas").fetchone(),
                (2, 210, 297, 2, 182, 257, 5, 149, 219, 1, 1))

    def test_manuscript_presets_keep_paper_trim_and_inner_independent(self):
        expected = {
            "A5-mono": ([182, 257], [148, 210], [121, 179]),
            "B5-mono": ([210, 297], [182, 257], [149, 219]),
            "commercial-3mm": ([257, 364], [220, 310], [180, 270]),
        }
        for preset, (paper, trim, inner) in expected.items():
            with self.subTest(preset=preset):
                geometry = MODULE.manuscript_geometry(preset)
                self.assertEqual(geometry["paper_mm"], paper)
                self.assertEqual(geometry["trim_mm"], trim)
                self.assertEqual(geometry["inner_mm"], inner)
        customized = MODULE.manuscript_geometry(
            "B5-mono", paper_size_mm=[230, 320], trim_size_mm=[190, 270],
            inner_size_mm=[155, 230], bleed_mm=3)
        self.assertEqual(customized["paper_mm"], [230, 320])
        self.assertEqual(customized["trim_mm"], [190, 270])
        self.assertEqual(customized["inner_mm"], [155, 230])
        self.assertEqual(customized["bleed_mm"], 3)

    def test_manuscript_panel_union_fits_inner_even_with_overflow(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = base / "source.png"
            Image.new("RGBA", (400, 800), "white").save(source)
            panels = base / "panels.json"
            panels.write_text(json.dumps([
                {"x": 80, "y": 80, "width": 240, "height": 250},
                {"x": 80, "y": 380, "width": 240, "height": 250},
            ]), encoding="utf-8")
            destination = base / "output"
            args = type("Args", (), {"input": source, "output": destination,
                                     "panels": panels, "margin": 0, "mode": "manuscript",
                                     "preset": "B5-mono", "content_bounds": [70, 40, 330, 670]})()
            MODULE.prepare(args)
            manifest = json.loads((destination / "manifest.json").read_text(encoding="utf-8"))
            inner = manifest["manuscript"]["inner"]
            for record in manifest["panels"]:
                panel = record["panel"]
                self.assertGreaterEqual(panel["x"], inner[0] - 1)
                self.assertGreaterEqual(panel["y"], inner[1] - 1)
                self.assertLessEqual(panel["x"] + panel["width"], inner[2] + 1)
                self.assertLessEqual(panel["y"] + panel["height"], inner[3] + 1)

    def test_manuscript_rejects_paper_without_bleed_and_marks(self):
        with self.assertRaisesRegex(ValueError, "Paper must leave room"):
            MODULE.manuscript_geometry("B5-mono", paper_size_mm=[190, 265])

    def test_overflow_is_above_panel_folders_and_clip_is_valid(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary)
            source = destination / "source.png"
            Image.new("RGBA", (20, 10), "white").save(source)
            records = []
            for number, x in ((1, 0), (2, 10)):
                folder = destination / f"panel_{number:02d}"
                folder.mkdir()
                records.append({"folder": folder.name, "bounds": [x, 0, x + 10, 10],
                                "panel": {"x": x, "y": 0, "width": 10, "height": 10,
                                          "polygons": [[[x, 0], [x + 10, 0], [x + 10, 10], [x, 10]]]}})
                for layer_name in MODULE.LAYERS:
                    image = Image.new("RGBA", (10, 10))
                    if layer_name == "4_BACKGROUND":
                        ImageDraw.Draw(image).rectangle((0, 0, 9, 9), fill="white")
                    else:
                        ImageDraw.Draw(image).point((2, 2), fill="black")
                    image.save(folder / f"{layer_name}.png")
            records[0]["bounds"] = [0, 0, 12, 10]
            for layer_name in MODULE.LAYERS:
                current = Image.open(destination / "panel_01" / f"{layer_name}.png")
                expanded = Image.new("RGBA", (12, 10))
                expanded.paste(current, (0, 0))
                if layer_name == "1_SPEECH_BALLOONS":
                    ImageDraw.Draw(expanded).rectangle((8, 3, 11, 6), fill="black")
                expanded.save(destination / "panel_01" / f"{layer_name}.png")
            manifest = {"source": str(source), "size": [20, 10], "panels": records}
            (destination / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            (destination / "overflow_regions.json").write_text(json.dumps({
                "panel_01": {"1_SPEECH_BALLOONS": [
                    {"kind": "rectangle", "points": [10, 3, 11, 6]}]}}), encoding="utf-8")
            write_inventory(destination, records, {record["folder"]: set(MODULE.LAYERS) for record in records})
            MODULE.build(type("Args", (), {"output": destination})())
            report = json.loads((destination / "build.json").read_text(encoding="utf-8"))
            self.assertEqual(report["overflow_layers"], ["panel_01 1_SPEECH_BALLOONS"])
            self.assertEqual(Image.open(destination / "preview.png").getpixel((11, 4)), (0, 0, 0, 255))
            self.assertTrue((destination / "panel_01" / "panel_mask.png").is_file())
            self.assertTrue((destination / "page.clip").is_file())
            from clip_write import ClipFile

            clip = ClipFile(destination / "page.clip")
            try:
                root = clip.db.execute("SELECT CanvasRootFolder FROM Canvas").fetchone()[0]
                layer = clip.db.execute("SELECT LayerFirstChildIndex FROM Layer WHERE MainId=?", (root,)).fetchone()[0]
                names = []
                while layer:
                    name, layer = clip.db.execute(
                        "SELECT LayerName, LayerNextIndex FROM Layer WHERE MainId=?", (layer,)
                    ).fetchone()
                    names.append(name)
                self.assertGreater(names.index("panel_01 1_SPEECH_BALLOONS"), names.index("panel_01"))
                self.assertGreater(names.index("panel_01 1_SPEECH_BALLOONS"), names.index("panel_02"))
                self.assertEqual(clip.db.execute(
                    "SELECT COUNT(*) FROM Layer WHERE LayerName='PANEL_MASK' AND LayerClip=0"
                ).fetchone()[0], 2)
                self.assertEqual(clip.db.execute(
                    "SELECT COUNT(*) FROM Layer WHERE LayerFolder&1!=0 AND LayerLayerMaskMipmap!=0"
                ).fetchone()[0], 0)
                self.assertTrue(all(row[0] == 1 for row in clip.db.execute(
                    "SELECT LayerClip FROM Layer WHERE LayerName='1_SPEECH_BALLOONS'")))
                self.assertEqual(clip.db.execute(
                    "SELECT COUNT(*) FROM Layer WHERE LayerName LIKE '% FRAME' AND LayerClip=0"
                ).fetchone()[0], 2)
            finally:
                clip.close()


if __name__ == "__main__":
    unittest.main()
