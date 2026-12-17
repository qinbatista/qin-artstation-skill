"""UI decomposition tests use a deterministic renderer and a disposable library."""
from http.client import HTTPConnection
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
from threading import Barrier, Event
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from PIL import Image
from psd_tools import PSDImage

import station
from artstation import exchange, layers, panels, replay, reviews, toolkit
from artstation.codex_panel import Codex, align_repeats, find_cli, generated_bytes
from artstation.library import Library, ROOT
from artstation.server import Server
from test_station import fixture, running


def component(color):
    image = Image.new("RGBA", (180, 90))
    image.paste(color, (20, 15, 160, 75))
    image.putpixel((0, 0), (100, 120, 140, 1))
    stream = BytesIO()
    image.save(stream, "PNG")
    return stream.getvalue()


class Renderer:
    executable = "fixture"

    def __init__(self):
        self.calls = []
        self.assets = [component("orange"), component("purple")]

    def analyze(self, data, panel):
        self.calls.append(("plan", data))
        return [
            dict(name="底层", role="panel", x=-4, y=1, w=70, h=30, description="orange"),
            dict(name="按钮", role="button", x=14, y=9, w=35, h=20, description="purple"),
            dict(name="文字", role="label", x=15, y=11, w=28, h=10, text='A & "B" <甲>', color="#ffd155", description="caption"),
        ]

    def generate(self, data, panel, part):
        self.calls.append((part["name"], data))
        return self.assets[part["order"]]


class PanelTests(unittest.TestCase):
    def setUp(self):
        cache = Path(os.environ.get("CODEX_PROJECT_CACHE_ROOT", ROOT / "Cache"))
        cache.mkdir(exist_ok=True, parents=True)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="temp-panel-test-", dir=cache)))
        self.lib = Library(self.root)
        self.data = fixture()
        self.renderer = Renderer()
        self.key = panels.add(self.lib, self.data, "商店.png")["id"]

    def execute(self, resume=False):
        panels.process(self.lib, self.key, panels.claim(self.lib, self.key, resume), self.renderer, workers=1)

    def test_game_split_survives_temp_cleanup_and_keeps_the_actual_prompts(self):
        command = station.parser().parse_args(["--cache", str(self.root), "panel-run", self.key, "--workers", "1"])
        proposal = self.renderer.analyze(self.data, None)
        with patch.object(Codex, "execute", side_effect=[proposal, *self.renderer.assets]) as called:
            result = station.main(command)
        self.assertEqual(result["state"], "ready")
        self.assertEqual(Path(result["parts"][0]["path"]).parent.parent, self.lib.roots["panels"])
        saved = reviews.history(Library(self.root), self.key)
        self.assertEqual(saved["source"]["sha"], sha256(self.data).hexdigest())
        self.assertEqual([step["data"]["prompt"] for step in reversed(saved["steps"]) if "prompt" in step["data"]],
                         [call.args[2] for call in called.call_args_list])
        self.assertEqual(saved["steps"][0]["data"]["parts"][0]["sha"], result["parts"][0]["sha"])
        self.assertNotIn(str(self.root), json.dumps(saved))
        with running(Server(self.lib, 0)) as port:
            http = HTTPConnection("127.0.0.1", port, timeout=5)
            self.addCleanup(http.close)
            http.request("GET", "/api/panelhistory/" + self.key)
            self.assertEqual(json.load(http.getresponse()), saved)
        with self.assertRaises(ValueError):
            reviews.note(self.lib, self.key, dict(sourceSha256="0"*64, title="错误原图"))
        self.assertEqual(reviews.history(self.lib, self.key), saved)

    def test_failed_analysis_keeps_prompt_without_untrusted_file_fields(self):
        cmd = station.parser().parse_args(["--cache", str(self.root), "panel-plan", self.key])
        before = panels.get(self.lib, self.key)
        with patch.object(Codex, "execute", return_value=[dict(nativePng="private.png")]) as execute:
            with self.assertRaisesRegex(ValueError, "字段"):
                station.main(cmd)
        step, = reviews.history(self.lib, self.key)["steps"]
        self.assertEqual(step["title"], "整图识别未通过")
        self.assertEqual(step["data"], dict(sourceSha256=before["sha"], prompt=execute.call_args.args[2]))
        self.assertEqual(panels.get(self.lib, self.key), before)

    def test_migrate_generated_game_with_original_ids_history_and_no_external_dependency(self):
        self.execute()
        old = panels.get(self.lib, self.key)
        legacy = self.lib.roots["splits"] / self.key
        legacy.parent.mkdir(parents=True, exist_ok=True)
        (self.lib.materials / self.key).rename(legacy)
        self.assertEqual(panels.asset_bytes(self.lib, old["parts"][0]["id"]), self.renderer.assets[0])
        hub = Library(self.root / "shared")
        for expected in (True, False):
            result = reviews.import_panel(hub, self.root, self.key, "游戏 · 画面.png")
            self.assertIs(result["imported"], expected)
        moved = panels.get(hub, self.key)
        self.assertEqual(moved, dict(old, name="游戏 · 画面.png"))
        self.assertEqual(reviews.history(hub, self.key)["steps"][1:], reviews.history(self.lib, self.key)["steps"])
        self.assertEqual(panels.source_bytes(hub, moved), self.data)
        for file in legacy.iterdir():
            file.unlink()
        for part, data in zip(moved["parts"], self.renderer.assets):
            self.assertEqual(panels.asset_bytes(hub, part["id"]), data)

    def test_legacy_import_rejects_changed_texture_and_rolls_back_partial_copy(self):
        self.execute()
        hub = Library(self.root / "shared")
        old = panels.get(self.lib, self.key, paths=True)
        Path(old["parts"][1]["path"]).write_bytes(component("black"))
        with self.assertRaises(ValueError):
            reviews.import_panel(hub, self.root, self.key)
        self.assertEqual(panels.listing(hub), [])
        self.assertFalse(list(hub.materials.rglob("*.png")))
        with self.assertRaises(ValueError):
            reviews.import_panel(hub, self.root, "../not-an-id")

    def test_assembly_reveals_rows_without_reordering_the_psd(self):
        def part(key, x, y, w=30, h=30, role='icon', **extra):
            return dict(id=key, x=x, y=y, w=w, h=h, role=role, available=True, opacity=255) | extra

        parts = [part("footer", 0, 140), part("board", 0, 35, 140, 100, "panel"),
                 part("right", 65, 48), part("left", 10, 53), part("title", 0, 10, 120, 20),
                 part("badge", 60, 6, 16, 12), part("bottom", 55, 95),
                 part("back", 0, 0, 150, 180, "background"), part("empty", 0, 0, opacity=0),
                 part("pending", 0, 0, available=False), part("text", 5, 150, 15, 8, "label", available=False)]
        panel = dict(document=False, compositeOnly=False, parts=parts)
        before = json.dumps(panel)
        self.assertEqual(layers.assembly_order(panel),
                         ["back", "title", "badge", "board", "left", "right", "bottom", "footer", "text"])
        self.assertEqual(json.dumps(panel), before)
        self.assertEqual(layers.assembly_order(dict(panel, compositeOnly=True)), [])

    def test_assembly_uses_painted_bounds_for_document_layers(self):
        parts = [dict(id=name, role="illustration", available=True, opacity=255, x=0, y=0, w=100, h=100,
                      alpha=box) for name, box in [("low", [8, 80, 26, 98]), ("clear", None),
                                                  ("high", [60, 2, 90, 26])]]
        panel = dict(document=True, compositeOnly=False, parts=parts)
        self.assertEqual(layers.assembly_order(panel), ["high", "low"])

    def test_layer_preview_matches_the_downloaded_psd_including_text(self):
        self.execute()
        with running(Server(self.lib, 0)) as port:
            http = HTTPConnection("127.0.0.1", port, timeout=5)
            self.addCleanup(http.close)

            def get(action, key):
                http.request("GET", f"/api/{action}/{key}")
                response = http.getresponse()
                self.assertEqual(response.status, 200)
                return response.read()

            panel = json.loads(get("panel", self.key))
            document = PSDImage.open(BytesIO(get("psd", self.key)))
            self.assertEqual(panel["assemblyOrder"], [part["id"] for part in panel["parts"]])
            self.assertEqual(get("source", self.key), self.data)
            for i, part in enumerate(panel["parts"], 1):
                with Image.open(BytesIO(get("previewlayer", part["id"]))) as preview:
                    pixels = document[i].topil().convert("RGBA")
                    self.assertEqual(preview.size, pixels.size)
                    self.assertEqual(preview.convert("RGBA").tobytes(), pixels.tobytes())
            self.assertEqual(get("part", panel["parts"][0]["id"]), self.renderer.assets[0])

    def test_panel_thumbnails_use_verified_sources_without_loading_layers(self):
        raw = BytesIO()
        Image.new("RGB", (640, 320), "teal").save(raw, "PNG")
        style = self.lib.create("示例", "")["id"]
        ref = self.lib.add(style, raw.getvalue(), "商店.png")
        linked = panels.from_image(self.lib, ref["id"])["id"]
        self.execute()
        document = panels.add(self.lib, toolkit.photoshop(self.lib, self.key), "商店.psd")["id"]
        channel = Path(panels.get(self.lib, document, paths=True)["parts"][0]["path"])
        channel.unlink()
        with running(Server(self.lib, 0)) as port:
            http = HTTPConnection("127.0.0.1", port, timeout=5)
            self.addCleanup(http.close)

            def thumb(key, status=200):
                http.request("GET", "/api/panelthumb/" + key)
                response = http.getresponse()
                self.assertEqual(response.status, status)
                data = response.read()
                if status == 200:
                    self.assertEqual(response.getheader("Content-Type"), "image/png")
                    return Image.open(BytesIO(data)).convert("RGBA")

            preview = thumb(linked)
            self.assertEqual(preview.size, (144, 72))
            self.assertEqual(preview.getpixel((0, 0)), (0, 128, 128, 255))
            self.assertEqual(self.lib.read(ref), raw.getvalue())
            self.assertEqual(thumb(self.key).tobytes(), thumb(document).tobytes())
            self.assertFalse(channel.exists())
            self.lib.path(ref).write_bytes(fixture())
            thumb(linked, 400)

    def test_asset_thumbnail_uses_native_proportions_and_keeps_the_png(self):
        self.execute()
        panel = panels.get(self.lib, self.key)
        original = BytesIO()
        image = Image.new("RGBA", (512, 256))
        image.paste("teal", (16, 16, 496, 240))
        image.save(original, "PNG")
        request = dict(sourceSha256=panel["sha"], revision=panel["revision"])
        key = layers.add_png(self.lib, panel, request, "素材", original.getvalue())["id"]
        with running(Server(self.lib, 0)) as port:
            http = HTTPConnection("127.0.0.1", port, timeout=5)
            self.addCleanup(http.close)
            http.request("GET", "/api/partthumb/" + key)
            response = http.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(response.getheader("Content-Type"), "image/png")
            with Image.open(BytesIO(response.read())) as thumb:
                self.assertEqual(thumb.size, (256, 128))
                self.assertEqual(thumb.getpixel((0, 0))[3], 0)
                self.assertEqual(thumb.getpixel((128, 64)), (0, 128, 128, 255))
            http.request("GET", "/api/part/" + key)
            self.assertEqual(http.getresponse().read(), original.getvalue())
            http.request("GET", "/api/partthumb/" + panel["parts"][-1]["id"])
            self.assertEqual(http.getresponse().status, 400)

    def test_same_name_screens_keep_their_own_components(self):
        other = panels.add(self.lib, fixture("blue"), "商店.png")["id"]
        self.execute()
        reopened = Library(self.root)
        self.assertEqual({p["id"]: (p["state"], p["total"]) for p in panels.listing(reopened)},
                         {self.key: ("ready", 3), other: ("draft", 0)})
        first = panels.get(reopened, self.key)
        second = panels.get(reopened, other)
        self.assertEqual(len(first["parts"]), 3)
        self.assertEqual(second["parts"], [])
        self.assertEqual(panels.source_bytes(reopened, second), fixture("blue"))
        self.assertEqual(panels.source_bytes(reopened, first), self.data)

    def test_native_art_and_placement(self):
        self.execute()
        panel = panels.get(Library(self.root), self.key, paths=True)
        self.assertEqual(Path(panel["path"]).parent.name, "remote-panels")
        self.assertEqual(Path(panel["path"]).read_bytes(), self.data)
        self.assertEqual(self.renderer.calls, [(name, self.data) for name in ("plan", "底层", "按钮")])
        base, button, label = panel["parts"]
        self.assertEqual(base["native"], [180, 90])
        self.assertEqual(base["alpha"], [20, 15, 160, 75])
        self.assertEqual(base["frame"], dict(x=-14, y=-7, w=90, h=45))
        self.assertEqual(button["frame"], dict(x=9, y=4, w=45, h=30))
        self.assertEqual(Path(button["path"]).parent.parent.name, "remote-panels")
        self.assertNotIn("path", label)
        with ZipFile(BytesIO(toolkit.bundle(self.lib, self.key))) as archive:
            self.assertIsNone(archive.testzip())
            manifest = json.loads(archive.read("manifest.json"))
            self.assertNotIn(str(self.root), str(manifest))
            self.assertEqual(manifest["source"]["sha"], panel["sha"])
            styles = archive.read("Panel.uss").decode()
            uxml = ET.fromstring(archive.read("Panel.uxml"))
            document = PSDImage.open(BytesIO(archive.read("Panel.psd")))
            self.assertEqual(document.size, (65, 49))
            self.assertEqual([layer.name for layer in document], ["原图", "底层.png", "按钮.png", "文字"])
            self.assertEqual(document[1].left, -14)
            self.assertEqual(archive.read("Panel.psd"), toolkit.photoshop(self.lib, self.key))
            self.assertEqual(uxml[0].attrib["src"], "Panel.uss")
            self.assertEqual(uxml[1][2].attrib["text"], label["text"])
            self.assertTrue(uxml[1][1].tag.endswith("}Button"))
            self.assertIn("#ffd155", styles)
            self.assertIn("left: 9px; top: 4px; width: 45px; height: 30px", styles)
            for entry, node in zip(manifest["parts"], uxml[1], strict=True):
                self.assertEqual(node.attrib["name"], entry["element"])
                if entry["role"] == "label":
                    self.assertNotIn("file", entry)
                else:
                    self.assertIn(entry["file"], styles)
                    self.assertEqual(archive.read(entry["file"]), self.renderer.assets[entry["order"]])

    def test_photoshop_draft_and_completed_layers(self):
        draft = PSDImage.open(BytesIO(toolkit.photoshop(self.lib, self.key)))
        self.assertEqual([layer.name for layer in draft], ["原图"])
        self.assertTrue(draft[0].visible)
        self.assertEqual(self.renderer.calls, [])
        self.execute()
        document = PSDImage.open(BytesIO(toolkit.photoshop(self.lib, self.key)))
        self.assertEqual(document.size, (65, 49))
        self.assertEqual([layer.name for layer in document], ["原图", "底层.png", "按钮.png", "文字"])
        self.assertEqual([layer.visible for layer in document], [False, True, True, True])
        self.assertEqual(document[0].topil().convert("RGBA").tobytes(), Image.open(BytesIO(self.data)).tobytes())
        self.assertEqual(document[1].bbox, (-14, -7, 76, 38))
        self.assertEqual(document[2].bbox, (9, 4, 54, 34))
        self.assertEqual(document[2].topil().getpixel((22, 15)), (128, 0, 128, 255))
        self.assertIsNotNone(document[3].topil().getchannel("A").getbbox())

    def test_layer_filenames_are_unique_and_portable(self):
        used = set()
        self.assertEqual([panels.png_filename(s, used) for s in ("a/b", "A:B.PNG", "CON", "...", "按钮")],
                         ["a_b.png", "A_B-2.png", "_CON.png", "Layer.png", "按钮.png"])

    def test_missing_art_preserves_the_layer_and_source(self):
        self.execute()
        panel = panels.get(self.lib, self.key, paths=True)
        Path(panel["parts"][1]["path"]).unlink()
        parts = panels.get(self.lib, self.key)["parts"]
        self.assertEqual(parts[0]["byteSize"], len(self.renderer.assets[0]))
        self.assertNotIn("byteSize", parts[1])
        self.assertNotIn("byteSize", parts[2])
        document = PSDImage.open(BytesIO(toolkit.photoshop(self.lib, self.key)))
        self.assertEqual(document[2].name, "[文件缺失] 按钮.png")
        self.assertEqual(document[2].bbox, (9, 4, 54, 34))
        self.assertIsNone(document[2].topil().getchannel("A").getbbox())
        self.assertEqual([layer.visible for layer in document], [True, False, False, False])
        with self.assertRaisesRegex(ValueError, "缺少组件"):
            toolkit.resources(self.lib, self.key)

    def test_game_handoff_matches_zip_and_protects_user_edits(self):
        self.execute()
        handoff = toolkit.handoff(self.lib, self.key)
        self.assertEqual(handoff, toolkit.handoff(self.lib, self.key))
        folder = Path(handoff["path"])
        self.assertEqual(Path(handoff["source"]).read_bytes(), self.data)
        self.assertEqual(folder.parent.parent.name, "temp-splits")
        with ZipFile(BytesIO(toolkit.bundle(self.lib, self.key))) as archive:
            for name in archive.namelist():
                self.assertEqual((folder / name).read_bytes(), archive.read(name))
        edited = folder / "Panel.uss"
        edited.write_text("edited by user")
        with self.assertRaisesRegex(ValueError, "已被修改"):
            toolkit.handoff(self.lib, self.key)
        self.assertEqual(edited.read_text(), "edited by user")

    def test_pause_resume_and_stale_claim(self):
        token = panels.claim(self.lib, self.key)
        with self.assertRaises(ValueError):
            panels.claim(self.lib, self.key)
        draw = self.renderer.generate

        def pause_after_first(*args):
            panels.pause(self.lib, self.key)
            return draw(*args)

        with patch.object(self.renderer, "generate", pause_after_first):
            panels.process(self.lib, self.key, token, self.renderer, workers=1)
        saved = panels.get(self.lib, self.key)
        self.assertEqual(saved["state"], "paused")
        self.assertTrue(saved["parts"][0]["available"])
        self.assertEqual(layers.assembly_order(saved), [saved["parts"][i]["id"] for i in (0, 2)])
        with self.assertRaisesRegex(ValueError, "尚未生成"):
            toolkit.preview_layer(self.lib, saved["parts"][1]["id"])
        draft = PSDImage.open(BytesIO(toolkit.photoshop(self.lib, self.key)))
        self.assertEqual([layer.name for layer in draft], ["原图", "底层.png", "[待生成] 按钮.png", "文字"])
        self.assertEqual([layer.visible for layer in draft], [True, False, False, False])
        self.assertEqual(draft[2].bbox, (14, 9, 49, 29))
        self.assertIsNone(draft[2].topil().getchannel("A").getbbox())
        with self.assertRaises(ValueError):
            toolkit.bundle(self.lib, self.key)
        with self.assertRaises(ValueError):
            self.execute()
        self.execute(True)
        self.assertEqual(panels.get(self.lib, self.key)["state"], "ready")
        self.assertEqual([call[0] for call in self.renderer.calls], ["plan", "底层", "按钮"])
        with self.assertRaises(ValueError):
            self.execute(True)

    def test_failure_keeps_completed_work_and_checks_hashes(self):
        original = self.renderer.assets[1]
        self.renderer.assets[1] = self.data
        with self.assertRaisesRegex(ValueError, "独立生成"):
            self.execute()
        self.assertEqual(panels.get(self.lib, self.key)["state"], "failed")
        self.renderer.assets[1] = original
        self.execute(True)
        self.assertEqual([item[0] for item in self.renderer.calls], ["plan", "底层", "按钮", "按钮"])
        complete = panels.get(self.lib, self.key, paths=True)
        Path(complete["parts"][0]["path"]).write_bytes(fixture())
        with self.assertRaisesRegex(ValueError, "内容已改变"):
            toolkit.photoshop(self.lib, self.key)
        with self.assertRaisesRegex(ValueError, "内容已改变"):
            toolkit.bundle(self.lib, self.key)
        Path(complete["path"]).write_bytes(original)
        with self.assertRaisesRegex(ValueError, "原图内容已改变"):
            panels.source_bytes(self.lib, complete)

    def test_invalid_plans_and_opaque_controls(self):
        panel = panels.get(self.lib, self.key)
        sample = self.renderer.analyze(self.data, panel)[0]
        for invalid in ([], [sample] * 65, [{**sample, "w": 0}], [{**sample, "role": "unknown"}], [{**sample, "x": 99}]):
            with self.assertRaises(ValueError):
                panels.validate_plan(invalid, 65, 49)
        data = BytesIO()
        Image.new("RGB", (99, 52)).save(data, "PNG")
        with self.assertRaisesRegex(ValueError, "透明背景"):
            panels.art_info(data.getvalue(), sample, panel)

    def test_instance_budget_counts_art_separately_from_labels_and_reuse(self):
        button, label = self.renderer.analyze(self.data, None)[1:]
        copy = dict(button, name="实例", reuseOf=button["name"])
        plan = [button, label] + [copy] * 254
        self.assertEqual(len(panels.validate_plan(plan, 65, 49)), 256)
        with self.assertRaisesRegex(ValueError, "256"):
            panels.validate_plan(plan + [label], 65, 49)
        with self.assertRaisesRegex(ValueError, "64"):
            panels.validate_plan([button] * 65, 65, 49)
        groups = [dict(copy, groupPath=[str(i)] * 8) for i in range(114)]
        with self.assertRaisesRegex(ValueError, "图层"):
            panels.validate_plan([button, *groups], 65, 49)

    def test_scaled_instances_share_one_texture_through_export(self):
        button = self.renderer.analyze(self.data, None)[1]
        repeat = dict(button, name="小按钮", reuseOf=button["name"], x=3, w=17, h=10)
        with self.assertRaisesRegex(ValueError, "宽高比"):
            panels.validate_plan([button, dict(repeat, w=35)], 65, 49)
        plan = dict(sourceSha256=panels.get(self.lib, self.key)["sha"], parts=[button, repeat])
        self.renderer.calls.clear()
        panels.process(self.lib, self.key, panels.claim(self.lib, self.key), self.renderer, plan=plan)
        self.assertEqual(len(self.renderer.calls), 1)
        first, second = panels.get(self.lib, self.key, paths=True)["parts"]
        self.assertEqual(first["path"], second["path"])
        self.assertNotEqual(first["frame"]["w"], second["frame"]["w"])
        self.assertEqual(panels.asset_bytes(self.lib, second["id"]), self.renderer.assets[0])
        manifest, files = toolkit.resources(self.lib, self.key)
        paths = [path for path in files if path.startswith("Images/")]
        self.assertEqual(len(paths), 1)
        self.assertEqual([p["file"] for p in manifest["parts"]], paths * 2)
        self.assertEqual(files["Panel.uss"].count(paths[0].encode()), 2)
        nodes = json.loads(files["layout.json"])["components"]
        self.assertEqual([n["url"] for n in nodes], paths * 2)
        self.assertEqual(nodes[1]["reuseOf"], nodes[0]["id"])
        self.assertEqual(len(PSDImage.open(BytesIO(files["Panel.psd"]))), 3)

    def test_reuse_board_art_in_hud_and_a_second_screen(self):
        base, button, _ = self.renderer.analyze(self.data, None)
        symbol = dict(button, role="illustration", name="转轴图案", anchor="board")
        badge = dict(symbol, name="提示图标", role="icon", anchor="bottom", reuseOf=symbol["name"],
                     x=2, y=36, w=17, h=10)
        with self.assertRaisesRegex(ValueError, "锚点"):
            panels.validate_plan([symbol, dict(badge, anchor="scene")], 65, 49)
        plan = dict(sourceSha256=panels.get(self.lib, self.key)["sha"], parts=[symbol, badge])
        panels.process(self.lib, self.key, panels.claim(self.lib, self.key), self.renderer, plan=plan)
        owner, small = panels.get(self.lib, self.key, paths=True)["parts"]
        self.assertEqual(owner["path"], small["path"])
        self.assertNotEqual(owner["frame"], small["frame"])
        key = panels.add(self.lib, fixture("blue"), "second.png")["id"]
        shared = dict(symbol, assetId=owner["id"], assetSha256=owner["sha"])
        second = dict(sourceSha256=panels.get(self.lib, key)["sha"], parts=[shared, base, badge])
        self.renderer.calls.clear()
        panels.process(self.lib, key, panels.claim(self.lib, key), self.renderer, plan=second)
        self.assertEqual([name for name, _ in self.renderer.calls], [base["name"]])
        parts = panels.get(self.lib, key, paths=True)["parts"]
        self.assertEqual([parts[i]["path"] for i in [0, 2]], [owner["path"]] * 2)
        _, files = toolkit.resources(self.lib, key)
        nodes = json.loads(files["layout.json"])["components"]
        self.assertEqual([node["anchor"] for node in nodes], ["board", "parent", "bottom"])
        self.assertEqual(nodes[-1]["url"], nodes[0]["url"])
        self.assertNotEqual(nodes[-1]["controlId"], nodes[0]["controlId"])

    def test_offline_rebuild_checks_identity_and_restores_exact_previous_layout(self):
        self.execute()
        before = panels.get(self.lib, self.key, paths=True)
        base, button, label = self.renderer.analyze(self.data, None)
        original = before["parts"][1]
        plate = dict(button, x=22, anchor="bottom-right", assetId=original["id"], assetSha256=original["sha"])
        stamp = dict(sourceSha256=before["sha"], revision=0)
        request = dict(stamp, parts=[plate, label])
        for invalid in (dict(request, sourceSha256="0"*64), dict(request, parts=[base]),
                        dict(request, parts=[dict(plate, assetSha256="0"*64)]),
                        dict(request, parts=[dict(plate, role="background")]), dict(stamp, restore=True)):
            with self.assertRaises(ValueError):
                panels.rebuild(self.lib, self.key, invalid)
        self.assertEqual(before, panels.get(self.lib, self.key, paths=True))
        command = self.root / "rebuild.json"
        command.write_text(json.dumps(request))
        args = station.parser().parse_args(["--cache", str(self.root), "panel-rebuild", self.key, str(command)])
        self.assertEqual(station.main(args)["revision"], 1)
        with self.assertRaisesRegex(ValueError, "更新"):
            station.main(args)
        rebuilt = panels.get(self.lib, self.key, paths=True)
        self.assertEqual(len(rebuilt["parts"]), 2)
        self.assertEqual(rebuilt["parts"][0]["path"], original["path"])
        self.assertEqual(rebuilt["parts"][0]["x"], 22)
        self.assertEqual(panels.asset_bytes(self.lib, rebuilt["parts"][0]["id"]), self.renderer.assets[1])
        panels.rebuild(self.lib, self.key, dict(stamp, revision=1, restore=True))
        self.assertEqual(panels.get(self.lib, self.key, paths=True), dict(before, revision=2))

    def test_plan_only_keeps_original_answer_and_does_not_start_generation(self):
        self.execute()
        before = panels.get(self.lib, self.key)
        _, button, label = self.renderer.analyze(self.data, before)
        plate = dict(button, w=60, h=60)
        small = dict(button, name="副钮", w=35, h=33, reuseOf=plate["name"])
        caption = dict(label, name="第二处", reuseOf=label["name"])
        raw = [plate, small, label, caption]
        record = self.root / "review.json"
        cmd = station.parser().parse_args(["--cache", str(self.root), "panel-plan", self.key, "--record", str(record)])
        with patch.object(Codex, "execute", return_value=raw) as execute:
            plan = station.main(cmd)
            with self.assertRaises(FileExistsError):
                station.main(cmd)
        execute.assert_called_once()
        self.assertEqual(execute.call_args.args[0], self.data)
        self.assertTrue(execute.call_args.args[-1])
        self.assertEqual(plan["sourceSha256"], before["sha"])
        trace = json.loads(record.read_bytes())
        self.assertEqual(trace["prompt"], execute.call_args.args[2])
        self.assertEqual(trace["proposed"], raw)
        self.assertEqual(trace["parts"], plan["parts"])
        self.assertEqual(plan["parts"][1], dict(small, x=small["x"]+1, w=33))
        self.assertEqual(plan["parts"][-1], dict(caption, reuseOf=""))
        self.assertEqual(panels.get(self.lib, self.key), before)
        with self.assertRaises(ValueError):
            panels.validate_plan(raw, 65, 49)

    def test_analysis_rejects_bad_aliases_and_model_specified_files(self):
        _, button, label = self.renderer.analyze(self.data, None)
        original = dict(button, name="原件", w=45, h=45)
        copy = dict(original, name="副本", reuseOf="原件")
        for plan in ([original, dict(copy, w=40)], [original, dict(copy, h=6, w=8)],
                     [original, original, copy], [label, dict(label, name="其他", text="不同", reuseOf="文字")],
                     [original, dict(copy, role="icon")]):
            with self.assertRaises(ValueError):
                panels.validate_plan(align_repeats(plan), 65, 49)
        for field in ("assetId", "nativePng"):
            with patch.object(Codex, "execute", return_value=[dict(original, **{field: "other"})]):
                with self.assertRaisesRegex(ValueError, "字段"):
                    Codex(self.root).analyze(self.data, panels.get(self.lib, self.key))

    def test_offline_replay_checks_repositioned_layers_without_touching_the_catalog(self):
        self.execute()
        baseline = panels.get(self.lib, self.key)
        layers.save(self.lib, baseline, dict(revision=0, sourceSha256=baseline["sha"],
                                             move=dict(id=baseline["parts"][1]["id"], x=18, y=9)))
        other = panels.add(self.lib, fixture("pink"), "second.png")["id"]
        panels.process(self.lib, other, panels.claim(self.lib, other), Renderer())
        archive = Path(exchange.collection(self.lib, [self.key, other])["path"])
        cmd = station.parser().parse_args(["--cache", str(self.root), "panel-replay", str(archive)])
        before = panels.listing(self.lib)
        with patch.object(Codex, "execute", side_effect=AssertionError("must be offline")):
            proof = station.main(cmd)
            self.assertEqual(proof, station.main(cmd))
        self.assertEqual(proof["materials"], 2)
        self.assertEqual(proof["instances"], 4)
        self.assertEqual(proof["byteSize"], sum(map(len, self.renderer.assets)))
        self.assertEqual([item["labels"] for item in proof["replay"]], [1, 1])
        self.assertTrue(all(item["psdBytesIdentical"] for item in proof["replay"]))
        with patch.object(toolkit, "document_bytes", return_value=toolkit.photoshop(self.lib, other)):
            with self.assertRaisesRegex(ValueError, "像素"):
                station.main(cmd)
        self.assertEqual(panels.listing(self.lib), before)
        self.assertFalse(list(self.root.glob("temp-replay-*")))

    def test_replay_rejects_incomplete_archive(self):
        archive = Path(exchange.collection(self.lib, [self.key])["path"])
        with self.assertRaisesRegex(ValueError, "完整"):
            replay.check(self.lib, archive)
        self.assertEqual(panels.get(self.lib, self.key)["state"], "draft")

    def test_offline_compound_button_keeps_field_plate_chip_and_label_together(self):
        panel = panels.get(self.lib, self.key)
        field, plate, caption = self.renderer.analyze(self.data, panel)
        parts = [dict(field, x=12, y=10, w=32, h=20), dict(plate, x=3, w=21),
                 dict(plate, name="筹码", role="icon", x=8, y=14, w=10, h=10), caption]
        request = dict(sourceSha256=panel["sha"], revision=0, parts=parts)
        for part in parts:
            part.update(groupPath=["金额选择"], anchor="bottom-left" if part["role"] == "button" else "parent")
        for part, color in zip(parts[:-1], ("green", "brown", "yellow"), strict=True):
            data = component(color)
            part.update(nativePng=color+".png", nativeSha256=sha256(data).hexdigest())
            (self.root / part["nativePng"]).write_bytes(data)
        panels.rebuild(self.lib, self.key, request, folder=self.root)
        ready = panels.get(self.lib, self.key)
        self.assertEqual(ready["state"], "ready")
        self.assertEqual({p["controlId"] for p in ready["parts"]}, {ready["parts"][0]["parentId"]})
        layers.save(self.lib, ready, dict(sourceSha256=ready["sha"], revision=1,
                                          move=dict(id=ready["parts"][0]["id"], x=14, y=11)))
        moved = panels.get(self.lib, self.key)["parts"]
        self.assertEqual([p.get("offset") for p in moved], [[2, 1]] * 4)

    def test_button_plates_share_bytes_but_move_only_with_their_own_icons(self):
        self.execute()
        initial = panels.get(self.lib, self.key)
        raw = [component(color) for color in ("brown", "white", "gold")]

        def png(i):
            name = f"{i}.png"
            (self.root / name).write_bytes(raw[i])
            return dict(nativePng=name, nativeSha256=sha256(raw[i]).hexdigest())

        plate = dict(name="底座", role="button", description="plate", groupPath=["设置"], x=2, y=3, w=20, h=20)
        glyph = dict(name="齿轮", role="icon", description="glyph", groupPath=["设置"], x=7, y=8, w=10, h=10)
        plan = [dict(plate, **png(0)), dict(glyph, **png(1)),
                dict(plate, groupPath=["加速"], name="加速底座", x=30, reuseOf="底座"),
                dict(glyph, groupPath=["加速"], name="闪电", x=35, **png(2))]
        request = dict(sourceSha256=initial["sha"], revision=0, parts=plan)
        command = self.root / "buttons.json"
        command.write_text(json.dumps(request))
        station.main(station.parser().parse_args(["--cache", str(self.root), "panel-rebuild", self.key, str(command)]))
        panel = panels.get(self.lib, self.key, paths=True)
        a, gear, b, bolt = panel["parts"]
        self.assertEqual(a["path"], b["path"])
        self.assertEqual([a["controlId"], b["controlId"]], [gear["controlId"], bolt["controlId"]])
        self.assertNotEqual(a["controlId"], b["controlId"])
        self.assertEqual([p["byteSize"] for p in panel["parts"]], [len(raw[i]) for i in (0, 1, 0, 2)])
        self.assertEqual([panels.asset_bytes(self.lib, p["id"]) for p in panel["parts"]], [raw[i] for i in (0, 1, 0, 2)])
        _, files = toolkit.resources(self.lib, self.key)
        self.assertEqual(sum(len(v) for k, v in files.items() if k.startswith("Images/")), sum(map(len, raw)))
        archive = Path(exchange.collection(self.lib, [self.key])["path"])
        result = replay.check(self.lib, archive)
        self.assertEqual((result["materials"], result["instances"]), (3, 4))
        layers.save(self.lib, panel, dict(sourceSha256=initial["sha"], revision=1, move=dict(id=bolt["id"], x=38, y=10)))
        moved = panels.get(self.lib, self.key)["parts"]
        self.assertEqual([(p["x"], p["y"]) for p in moved], [(2, 3), (7, 8), (33, 5), (38, 10)])
        panels.rebuild(self.lib, self.key, dict(sourceSha256=initial["sha"], revision=2, restore=True))
        self.assertEqual(panels.get(self.lib, self.key), dict(initial, revision=3))

    def test_native_rebuild_is_local_source_checked_and_atomic(self):
        self.execute()
        before = panels.get(self.lib, self.key)
        folder = self.lib.materials / self.key
        entries = set(folder.iterdir())
        data = component("blue")
        (self.root / "base.png").write_bytes(data)
        plate = dict(self.renderer.analyze(self.data, None)[1], nativePng="base.png", nativeSha256=sha256(data).hexdigest())
        request = dict(sourceSha256=before["sha"], revision=0, parts=[plate])
        with self.assertRaises(ValueError):
            panels.rebuild(self.lib, self.key, request)
        with self.assertRaises(ValueError):
            panels.rebuild(self.lib, self.key, request, folder=self.root.parent)
        for change in [dict(nativeSha256="0"*64), dict(nativePng="../base.png"), dict(assetId="other"),
                       dict(reuseOf=plate["name"]), dict(role="label", text="A")]:
            broken = dict(request, parts=[plate, dict(plate, name="其他", **change)])
            with self.assertRaises(ValueError):
                panels.rebuild(self.lib, self.key, broken, folder=self.root)
            self.assertEqual(set(folder.iterdir()), entries)
            self.assertEqual(before, panels.get(self.lib, self.key))

    def test_background_is_reversible_and_preserves_controls_and_reuse(self):
        base, button, label = self.renderer.analyze(self.data, None)
        scene = dict(base, role="background", x=0, y=0, w=65, h=49)
        plate = dict(base, name="固定空盘", anchor="scene", x=6, y=8, w=48, h=24)
        repeat = dict(button, name="另一位置", x=28, reuseOf=button["name"])
        icon = dict(plate, name="浮标", role="icon", anchor="bottom")
        bar = dict(plate, name="信息衬底", anchor="bottom", y=39, h=9)
        plan = dict(sourceSha256=panels.get(self.lib, self.key)["sha"],
                    parts=[scene, plate, button, label, repeat, icon, bar])
        bg = BytesIO()
        Image.new("RGBA", (65, 49), "navy").save(bg, "PNG")
        self.renderer.assets = [bg.getvalue(), component("green"), component("orange"), None, None,
                                component("pink"), component("black")]
        panels.process(self.lib, self.key, panels.claim(self.lib, self.key), self.renderer, plan=plan)
        panel = panels.get(self.lib, self.key)
        ids = [p["id"] for p in panel["parts"]]
        request = dict(sourceSha256=panel["sha"], revision=0)
        for selection in ([0], [0, 0], [1, 5], [0, 2], [0, 3], [0, 4], [0, 5], [0, 6]):
            with self.subTest(selection=selection), self.assertRaises(ValueError):
                layers.save(self.lib, panel, dict(request, background=[ids[i] for i in selection]))
        edit = dict(request, background=ids[:2])
        change = layers.save(self.lib, panel, edit)
        with self.assertRaisesRegex(ValueError, "更新"):
            layers.save(self.lib, panel, edit)
        current = panels.get(self.lib, self.key)
        self.assertEqual(current["revision"], 1)
        self.assertEqual(panels.listing(self.lib)[0]["total"], 6)
        self.assertEqual([p["id"] for p in current["parts"]], [change["id"], *ids[2:]])
        self.assertEqual(current["parts"][3]["reuseOf"], 2)
        self.assertEqual(layers.assembly_order(current)[0], change["id"])
        self.assertEqual(current["parts"][0]["composedFrom"], ids[:2])
        with Image.open(BytesIO(panels.asset_bytes(self.lib, change["id"]))) as image:
            self.assertEqual(image.size, (65, 49))
            self.assertEqual(image.getpixel((0, 0)), (0, 0, 128, 255))
            self.assertEqual(image.getpixel((30, 20)), (0, 128, 0, 255))
        manifest, files = toolkit.resources(self.lib, self.key)
        self.assertEqual(len([n for n in files if n.startswith("Images/")]), 4)
        self.assertEqual(manifest["parts"][3]["file"], manifest["parts"][1]["file"])
        self.assertEqual(panels.source_bytes(self.lib, current), self.data)
        for i in (0, 1):
            self.assertEqual(panels.asset_bytes(self.lib, ids[i]), self.renderer.assets[i])
        layers.add_png(self.lib, current, dict(request, revision=1), "新增", component("red"))
        layers.save(self.lib, panels.get(self.lib, self.key), dict(request, revision=2, background=[]))
        restored = panels.get(self.lib, self.key)
        self.assertEqual(restored["parts"][:-1], panel["parts"])
        self.assertTrue(restored["parts"][-1]["addition"])
        self.assertEqual(panels.listing(self.lib)[0]["total"], 8)

    def test_cli_checks_plan_before_claiming_or_requesting_generation(self):
        plan = self.root / "plan.json"
        args = station.parser().parse_args(["--cache", str(self.root), "panel-run", self.key, "--plan", str(plan)])
        self.assertEqual(args.workers, 3)
        panel = panels.get(self.lib, self.key, paths=True)
        spec = dict(sourceSha256=panel["sha"], parts=Renderer().analyze(self.data, None))
        with patch("artstation.codex_panel.Codex", return_value=self.renderer):
            for invalid in (None, [], dict(spec, extra=1), dict(spec, sourceSha256="0"*64), dict(spec, parts=[])):
                plan.write_text(json.dumps(invalid))
                with self.assertRaises(ValueError):
                    station.main(args)
            plan.write_text(json.dumps(spec))
            Path(panel["path"]).write_bytes(fixture("purple"))
            with self.assertRaisesRegex(ValueError, "原图内容已改变"):
                station.main(args)
            self.assertEqual(panels.get(self.lib, self.key)["state"], "draft")
            self.assertFalse(self.renderer.calls)
            Path(panel["path"]).write_bytes(self.data)
            original = self.renderer.assets[1]
            self.renderer.assets[1] = self.data
            with self.assertRaisesRegex(ValueError, "独立生成"):
                station.main(args)
            self.assertCountEqual(self.renderer.calls, [(name, self.data) for name in ("底层", "按钮")])
            args.resume = True
            with self.assertRaisesRegex(ValueError, "不能覆盖"):
                station.main(args)
            self.assertEqual(panels.get(self.lib, self.key)["state"], "failed")
            args.plan = None
            self.renderer.assets[1] = original
            self.assertEqual(station.main(args)["state"], "ready")
            self.assertEqual(self.renderer.calls[2:], [("按钮", self.data)])

    def parallel_plan(self):
        base, button, label = Renderer().analyze(self.data, None)
        copy = dict(button, name="副本", x=20, reuseOf=button["name"])
        other = dict(button, name="末项", x=25)
        return dict(sourceSha256=panels.get(self.lib, self.key)["sha"], parts=[base, button, label, copy, other])

    def test_parallel_render_commits_immediately_and_preserves_paint_order(self):
        released = Event()
        observed = []

        def generate(data, panel, part):
            self.assertEqual(data, self.data)
            if part["order"] == 0:
                self.assertTrue(released.wait(4))
            if part["order"] == 4:
                saved = panels.get(self.lib, self.key)
                observed.extend(p["order"] for p in saved["parts"] if p.get("available"))
                released.set()
            return self.renderer.assets[part["order"] % 2]

        plan = self.parallel_plan()
        with patch.object(self.renderer, "generate", side_effect=generate) as draw:
            panels.process(self.lib, self.key, panels.claim(self.lib, self.key), self.renderer, workers=2, plan=plan)
        self.assertEqual(observed, [1, 3])
        self.assertEqual(draw.call_count, 3)
        result = panels.get(self.lib, self.key)
        self.assertEqual(result["state"], "ready")
        self.assertEqual([p["name"] for p in result["parts"]], [p["name"] for p in plan["parts"]])
        button, copy = (result["parts"][i] for i in (1, 3))
        self.assertEqual(button["sha"], copy["sha"])
        self.assertNotEqual(button["frame"], copy["frame"])

    def test_parallel_pause_and_failure_drain_started_work_only(self):
        for state in ("paused", "failed"):
            with self.subTest(state=state):
                key = panels.add(self.lib, self.data, "parallel.png")["id"]
                arrived = Barrier(2, timeout=4)
                release = Event()
                save = panels.save_art

                def generate(data, panel, part):
                    arrived.wait()
                    if part["order"] == 1:
                        self.assertTrue(release.wait(4))
                    return self.renderer.assets[part["order"]]

                def complete(library, panel, part, data, token):
                    if part["order"] == 0:
                        if state == "paused":
                            panels.pause(self.lib, key)
                        release.set()
                        if state == "failed":
                            raise ValueError("测试失败")
                    self.assertEqual(panels.get(self.lib, key)["state"], "generating")
                    save(library, panel, part, data, token)

                token = panels.claim(self.lib, key)
                with patch.object(self.renderer, "generate", side_effect=generate) as draw, patch.object(panels, "save_art", complete):
                    if state == "failed":
                        with self.assertRaisesRegex(ValueError, "测试失败"):
                            panels.process(self.lib, key, token, self.renderer, workers=2, plan=self.parallel_plan())
                    else:
                        panels.process(self.lib, key, token, self.renderer, workers=2, plan=self.parallel_plan())
                self.assertEqual(draw.call_count, 2)
                partial = panels.get(self.lib, key)
                self.assertEqual(partial["state"], state)
                self.assertEqual([p["order"] for p in partial["parts"] if p.get("available")], [1, 3] if state == "failed" else [0, 1, 3])
                with patch.object(self.renderer, "generate", return_value=self.renderer.assets[0]) as draw:
                    panels.process(self.lib, key, panels.claim(self.lib, key, True), self.renderer, workers=2)
                self.assertCountEqual([call.args[2]["order"] for call in draw.call_args_list], [0, 4] if state == "failed" else [4])
                self.assertEqual(panels.get(self.lib, key)["state"], "ready")

    def test_library_link_and_custom_locations(self):
        lib = Library(config={"cache": self.root, "panels": self.root / "sources", "splits": self.root / "output"})
        key = panels.add(lib, self.data, "demo")["id"]
        panels.process(lib, key, panels.claim(lib, key), self.renderer)
        actual = panels.get(lib, key, paths=True)
        self.assertEqual(Path(actual["path"]).parent, lib.roots["panels"])
        self.assertEqual(Path(actual["parts"][0]["path"]).parent.parent, lib.roots["splits"])
        style = lib.create("Art")["id"]
        image = lib.add(style, self.data, "demo")
        first = panels.from_image(lib, image["id"])
        self.assertEqual(first, panels.from_image(lib, image["id"]))
        panel = panels.get(lib, first["id"], paths=True)
        self.assertEqual(panel["path"], str(lib.path(image)))

    def test_codex_output_is_scoped_to_the_current_thread(self):
        thread = "12345678-1234-1234-1234-123456789abc"
        path = self.root / "generated_images" / thread
        path.mkdir(parents=True)
        events = [{"type": "thread.started", "thread_id": thread}]
        (path / "part.png").write_bytes(self.data)
        self.assertEqual(generated_bytes(events, self.root), self.data)
        (path / "extra.png").write_bytes(self.data)
        for invalid in (events, [], [{"type": "thread.started", "thread_id": "../../other"}]):
            with self.assertRaises(ValueError):
                generated_bytes(invalid, self.root)
        panel = panels.get(self.lib, self.key)
        codex = Codex(self.root)
        plan = self.renderer.analyze(self.data, panel)
        with patch.object(codex, "execute", return_value=[dict(role="background"), *plan]):
            self.assertEqual(codex.analyze(self.data, panel), plan)
        with patch.object(codex, "execute", return_value=self.data) as execute:
            codex.generate(self.data, panel, panels.validate_plan(plan, 65, 49)[0])
            self.assertIn("Never crop", execute.call_args.args[2])

    def test_cli_is_found_outside_the_codex_shell(self):
        bundled = self.root / "codex"
        with patch("artstation.codex_panel.APP_CLI", bundled), patch("shutil.which", return_value=None) as which:
            self.assertIsNone(find_cli())
            bundled.touch()
            self.assertEqual(find_cli(), str(bundled))
            which.return_value = "/path/codex"
            self.assertEqual(find_cli(), "/path/codex")

    def test_start_requires_explicit_consent(self):
        server = Server(self.lib, 0)
        server.renderer = self.renderer
        with running(server) as port:
            http = HTTPConnection("127.0.0.1", port, timeout=4)
            self.addCleanup(http.close)

            def submit(url, data, status=200):
                http.request("POST", "/api/" + url, data, {"X-Studio": "1"})
                response = http.getresponse()
                self.assertEqual(response.status, status)
                return json.load(response)

            key = submit("panel?name=panel.png", self.data)["id"]
            submit("startpanel/" + key, b"{}", 400)
            self.assertEqual(self.renderer.calls, [])
            submit("startpanel/" + key, b'{"sendToCodex":true}')
            server.panel_worker.submit(lambda: None).result(timeout=4)
            submit("startpanel/" + key, b'{"sendToCodex":true}', 400)
            http.request("GET", "/api/panel/" + key)
            state = json.load(http.getresponse())
            self.assertEqual(state["state"], "ready")
            self.assertNotIn(str(self.root), str(state))
            http.request("GET", "/api/part/" + state["parts"][0]["id"])
            self.assertEqual(http.getresponse().read(), self.renderer.assets[0])
            http.request("GET", "/api/psd/" + key)
            response = http.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(response.getheader("Content-Type"), "image/vnd.adobe.photoshop")
            self.assertIn(".psd", response.getheader("Content-Disposition"))
            data = response.read()
            self.assertEqual(data[:4], b"8BPS")
            document = PSDImage.open(BytesIO(data))
            self.assertEqual(document[1].name, state["parts"][0]["filename"])
            http.request("GET", "/api/toolkit/" + key)
            with ZipFile(BytesIO(http.getresponse().read())) as archive:
                self.assertIn("Panel.uxml", archive.namelist())
