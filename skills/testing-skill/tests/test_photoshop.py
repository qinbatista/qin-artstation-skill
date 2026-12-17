"""Photoshop slot identity, local layout revisions and source-bound exchange."""
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from PIL import Image
from psd_tools import PSDImage
from psd_tools.api.layers import Group, PixelLayer

from artstation import exchange, layers, panels, photoshop as ps, toolkit
from artstation.library import Library, ROOT
from test_panels import Renderer, fixture


def authored():
    doc = PSDImage.frompil(Image.new("RGBA", (65, 49)))
    group = Group.new(doc)
    group.name = "窗口"
    nested = Group.new(group)
    nested.name = "按钮组"
    for i in range(2):
        item = PixelLayer.frompil(Image.new("RGBA", (12, 7), (0, 100, 255, 220)), nested, left=3+i*17, top=9)
        item.name = "按钮"
        item.opacity = 183
        item.visible = i == 0
    return ps.write(doc)


class DocumentTests(unittest.TestCase):
    def setUp(self):
        root = Path(os.environ.get("CODEX_PROJECT_CACHE_ROOT", ROOT / "Cache"))
        root.mkdir(parents=True, exist_ok=True)
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="temp-layers-", dir=root)))
        self.lib = Library(self.tmp)

    def test_authored_passthrough_and_move(self):
        raw = authored()
        key = panels.add(self.lib, raw, "UI.psd")["id"]
        panel = panels.get(self.lib, key)
        self.assertEqual(toolkit.photoshop(self.lib, key), raw)
        self.assertEqual([r["id"] for r in panel["tree"]], ["layer-1","layer-1-1","layer-1-1-1","layer-1-1-2"])
        a, b = panel["parts"]
        self.assertEqual([a["filename"], b["filename"]], ["按钮.png", "按钮-2.png"])
        self.assertFalse(b["visible"])
        self.assertEqual(a["opacity"], 183)
        self.assertEqual([n["id"] for n in exchange.composition(panel)["components"]],
                         ["layer-1", "layer-1-1", "layer-1-1-1"])
        change = dict(sourceSha256=panel["sha"], revision=0, move=dict(id=a["id"], x=8, y=11))
        layers.save(self.lib, panel, change)
        with self.assertRaises(ValueError):
            layers.save(self.lib, panel, change)
        reopened = Library(self.tmp)
        current = panels.get(reopened, key)
        self.assertEqual(current["revision"], 1)
        self.assertEqual(panels.source_bytes(reopened, current), raw)
        baseline = ps.inventory(raw, panel["sha"])
        edited = ps.inventory(toolkit.photoshop(reopened, key), panel["sha"])
        self.assertEqual(edited["layers"][-1], baseline["layers"][-1])
        self.assertEqual(edited["layers"][-2]["bounds"], dict(x=8, y=11, width=12, height=7))
        self.assertEqual(edited["layers"][-2]["pixelSha256"], baseline["layers"][-2]["pixelSha256"])

    def test_psb_recovers_missing_channels_from_verified_original(self):
        doc = ps.open_document(authored())
        doc._record.header.version = 2
        raw = ps.write(doc)
        key = panels.add(self.lib, raw, "界面.psb")["id"]
        panel = panels.get(self.lib, key, paths=True)
        self.assertEqual(panel["ext"], "psb")
        items = {Path(p["path"]):p["sha"] for p in panel["parts"]}
        for path in items:
            path.unlink()
        reopened = Library(self.tmp)
        restored = panels.get(reopened, key, paths=True)["parts"]
        self.assertTrue(all(p["available"] and p["byteSize"] == Path(p["path"]).stat().st_size for p in restored))
        self.assertEqual({path: ps.digest(path.read_bytes()) for path in items}, items)
        self.assertEqual(toolkit.photoshop(reopened, key), raw)
        layers.save(reopened, panel, dict(revision=0, sourceSha256=panel["sha"],
                                          move=dict(id=panel["parts"][0]["id"], x=5, y=6)))
        with ZipFile(exchange.collection(reopened, [key])["path"]) as archive:
            member = json.loads(archive.read("collection.json"))["members"][0]
            self.assertTrue(member["file"].endswith(".psb"))
            self.assertEqual(archive.read(member["file"])[:6], b"8BPS\x00\x02")
            self.assertEqual(json.loads(archive.read(member["layers"]))["layers"][2]["bounds"]["x"], 5)

    def test_control_offsets_move_the_whole_button_without_drift(self):
        document = ps.open_document(authored())
        document[0][0][1].visible = True
        key = panels.add(self.lib, ps.write(document), "controls.psd")["id"]
        panel = panels.get(self.lib, key)
        a, b = panel["parts"]
        self.assertEqual(a["controlId"], b["controlId"])
        self.assertEqual(a["controlId"], "layer-1-1")
        def apply(**edit):
            current = panels.get(self.lib, key)
            layers.save(self.lib, current, dict(edit, sourceSha256=current["sha"], revision=current["revision"]))
            return panels.get(self.lib, key)
        shifted = apply(move=dict(id=a["id"], x=6, y=17))
        self.assertEqual(layers.control_offsets(shifted), {"layer-1-1": [3, 8]})
        for _ in range(2):
            repeated = apply(offsets={"layer-1-1": [2, 1]})
            self.assertEqual([(p["x"], p["y"]) for p in repeated["parts"]], [(5,10), (22,10)])
        with self.assertRaises(ValueError):
            apply(offsets={"layer-1-1": [40, 0]})
        apply(offsets={})
        self.assertEqual(toolkit.photoshop(self.lib, key), ps.write(document))

    def test_added_original_is_retained_and_removal_restores_authored_bytes(self):
        raw = authored()
        key = panels.add(self.lib, raw, "UI.psd")["id"]
        original = panels.get(self.lib, key)
        request = dict(sourceSha256=original["sha"], revision=0)
        png = ps.png(Image.new("RGBA", (90, 13), (255, 120, 0, 160)))
        change = layers.add_png(self.lib, original, request, "新增", png, center=(11, 48))
        with self.assertRaises(ValueError):
            layers.add_png(self.lib, original, request, "过期", png)
        panel = panels.get(Library(self.tmp), key, paths=True)
        part = panel["parts"][-1]
        self.assertTrue(part["addition"])
        self.assertEqual(Path(part["path"]).read_bytes(), png)
        self.assertEqual(part["native"], [90, 13])
        self.assertEqual(part["frame"], {"x":0, "y":40, "w":65, "h":9})
        updated = ps.inventory(toolkit.photoshop(self.lib, key), original["sha"])
        self.assertEqual(updated["layers"][:-1], ps.inventory(raw, original["sha"])["layers"])
        self.assertEqual(updated["layers"][-1]["name"], "新增")
        self.assertEqual(exchange.collection(self.lib, [key])["instances"], 2)
        with self.assertRaises(ValueError):
            layers.save(self.lib, panel, dict(request, revision=1, remove=panel["parts"][0]["id"]))
        layers.save(self.lib, panel, dict(request, revision=1, remove=change["id"]))
        self.assertEqual(toolkit.photoshop(self.lib, key), raw)
        self.assertEqual(Path(part["path"]).read_bytes(), png)

    def test_patch_binds_every_unchanged_layer(self):
        raw = authored()
        before = ps.inventory(raw, ps.digest(raw))
        added = ps.png(Image.new("RGBA", (9, 9), "red"))
        (self.tmp / "new.png").write_bytes(added)
        spec = {k:before[k] for k in ("sourceSha256", "layoutContentSha256")}
        spec["targets"] = [dict(operation="replace", layerId="layer-1-1-1", nativePng="new.png", nativeSha256=ps.digest(added)),
                           dict(operation="add", name="新层", bounds=[1,2,15,15], nativePng="new.png", nativeSha256=ps.digest(added))]
        path = self.tmp/"changes.json"
        path.write_bytes(ps.canonical(spec))
        updated, result = ps.patch_document(raw, ps.digest(raw), path)
        self.assertEqual(result["changed"], ["layer-1-1-1", "layer-2"])
        after = ps.inventory(updated, ps.digest(raw))
        self.assertEqual(before["layers"][3], after["layers"][3])
        self.assertNotEqual(before["layers"][2]["pixelSha256"], after["layers"][2]["pixelSha256"])
        with self.assertRaises(ValueError):
            ps.patch_document(updated, ps.digest(raw), path)
        spec["targets"][0]["nativePng"] = "../new.png"
        path.write_bytes(ps.canonical(spec))
        with self.assertRaises(ValueError):
            ps.patch_document(raw, ps.digest(raw), path)

    def test_contiguous_groups_reuse_and_multi_member_pack(self):
        keys = []
        for _ in range(2):
            key = panels.add(self.lib, fixture(), "UI.png")["id"]
            keys.append(key)
            renderer = Renderer()
            base, button, label = renderer.analyze(None, None)
            renderer.analyze = lambda *_: [base, dict(button, groupPath=["操作", "主要"]),
                dict(button, name="第二个", groupPath=["操作", "次要"], x=25, reuseOf=button["name"]),
                dict(label, groupPath=["操作", "次要"])]
            panels.process(self.lib, key, panels.claim(self.lib, key), renderer)
            self.assertEqual(len(renderer.calls), 3)
            panel = panels.get(self.lib, key)
            self.assertEqual(panel["parts"][1]["sha"], panel["parts"][2]["sha"])
            self.assertNotEqual(panel["parts"][1]["frame"], panel["parts"][2]["frame"])
            doc = ps.open_document(toolkit.photoshop(self.lib, key))
            self.assertEqual(doc[2].name, "操作")
            self.assertEqual(doc[2][1][0].name, "第二个.png")
            package = ZipFile(BytesIO(toolkit.bundle(self.lib, key)))
            self.assertIn('name="group-layer-3-2"', package.read("Panel.uxml").decode())
            self.assertEqual(json.loads(package.read("layout.json"))["components"][-1]["kind"], "runtime_text")
            self.assertEqual(json.loads(package.read("layers.json"))["documentSha256"], ps.digest(package.read("Panel.psd")))
        result = exchange.collection(self.lib, keys)
        self.assertEqual((result["members"],result["materials"],result["instances"]), (2,2,6))
        with ZipFile(result["path"]) as archive, ZipFile(self.tmp/"changed.zip","w") as changed:
            collection = json.loads(archive.read("collection.json"))
            self.assertEqual(collection["uniqueOriginalCount"], 1)
            self.assertEqual([m["memberId"] for m in collection["members"]], keys)
            for name in archive.namelist():
                changed.writestr(name, b"changed" if name.startswith("materials/") else archive.read(name))
        with self.assertRaises(ValueError):
            exchange.verify(self.tmp/"changed.zip")

    def test_draft_collection_and_rejected_plan(self):
        key = panels.add(self.lib, fixture(), "源.png")["id"]
        self.assertEqual(exchange.collection(self.lib, [key])["coverage"], {"source_only": 1})
        component = Renderer().analyze(None,None)[1]
        for part in [dict(component, reuseOf="unknown"), dict(component,groupPath=["x"]*9)]:
            with self.assertRaises(ValueError):
                panels.validate_plan([part], 65, 49)
        with self.assertRaises(ValueError):
            panels.add(self.lib, b"8BPS" + bytes(64), "bad.psd")
