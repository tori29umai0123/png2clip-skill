import importlib.util
import json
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
    def test_speech_mask_follows_outline_instead_of_rough_ellipse(self):
        source = Image.new("RGBA", (64, 64), (240, 180, 80, 255))
        ImageDraw.Draw(source).ellipse((10, 10, 53, 53), fill="white", outline="black", width=2)
        region = {"kind": "ellipse", "points": [6, 6, 57, 57],
                  "text_box": [20, 20, 44, 44]}
        mask = MODULE.speech_region_mask(source, region)
        self.assertEqual(mask.getpixel((8, 8)), 0)
        self.assertEqual(mask.getpixel((32, 32)), 255)
        self.assertEqual(mask.getpixel((10, 32)), 255)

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
            MODULE.build(type("Args", (), {"output": destination})())
            report = json.loads((destination / "build.json").read_text(encoding="utf-8"))
            self.assertEqual(report["omitted_layers"], [f"panel_01 {name}" for name in MODULE.LAYERS[:3][::-1]])
            self.assertEqual(report["element_counts"]["panel_01"]["4_BACKGROUND"], 1)
            from clip_write import ClipFile

            clip = ClipFile(destination / "page.clip")
            try:
                names = [row[0] for row in clip.db.execute("SELECT LayerName FROM Layer")]
                self.assertIn("4_BACKGROUND", names)
                self.assertNotIn("1_SPEECH_BALLOONS", names)
                self.assertNotIn("2_FOREGROUND", names)
                self.assertNotIn("3_CHARACTERS", names)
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
                                     "margin": 2, "sensitivity": 20})()
            MODULE.prepare(args)
            with Image.open(destination / "panel_01" / "reference.png") as reference:
                self.assertEqual(reference.size, (12, 9))
            manifest = json.loads((destination / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["panels"][0]["bounds"], [0, 0, 12, 9])
            self.assertEqual(Path(manifest["source"]), destination / "source.png")
            self.assertTrue((destination / "source.png").is_file())
            inventory = json.loads((destination / "inventory.json").read_text(encoding="utf-8"))
            self.assertFalse(inventory["panels"]["panel_01"]["reviewed"])

    def test_web_prepare_fits_page_without_padding_or_upscaling(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = base / "source.png"
            Image.new("RGBA", (200, 100), "white").save(source)
            panels = base / "panels.json"
            panels.write_text(json.dumps([{"x": 20, "y": 10, "width": 100, "height": 50}]),
                              encoding="utf-8")
            destination = base / "output"
            args = type("Args", (), {"input": source, "output": destination, "panels": panels,
                                     "margin": 10, "sensitivity": 20, "mode": "web",
                                     "web_max_width": 100, "web_max_height": 100})()
            MODULE.prepare(args)
            manifest = json.loads((destination / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["size"], [100, 50])
            self.assertEqual(manifest["dpi"], 72)
            self.assertEqual(manifest["panels"][0]["panel"]["x"], 10)
            self.assertEqual(manifest["panels"][0]["bounds"], [5, 0, 65, 35])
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
                ).fetchone(), (100, 50, 72))
            finally:
                clip.close()
            page, scale, offset_x, offset_y, dpi = MODULE.page_layout(
                Image.new("RGBA", (20, 10)), "web", "B5-mono", 100, 100)
            self.assertEqual((page.size, scale, offset_x, offset_y, dpi),
                             ((20, 10), 1.0, 0, 0, 72))

    def test_manuscript_layout_uses_trim_area_and_bleed(self):
        page, scale, offset_x, offset_y, dpi = MODULE.page_layout(
            Image.new("RGBA", (20, 40), "black"), "manuscript", "A6-color", 1080, 1920)
        self.assertEqual(page.size, (round(115 * 350 / 25.4), round(158 * 350 / 25.4)))
        self.assertEqual(dpi, 350)
        self.assertGreater(offset_x, 0)
        self.assertGreater(offset_y, 0)
        self.assertEqual(page.getpixel((0, 0)), (255, 255, 255, 255))
        self.assertEqual(page.getpixel((offset_x, offset_y)), (0, 0, 0, 255))
        panel = MODULE.transform_panel({"x": 0, "y": 0, "width": 20, "height": 40,
                                        "polygons": [[[0, 0], [20, 0], [20, 40], [0, 40]]]},
                                       scale, offset_x, offset_y, page.size)
        self.assertEqual((panel["x"], panel["y"]), (offset_x, offset_y))
        self.assertEqual(MODULE.PRINT_PRESETS["B5-mono"][3], 600)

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
