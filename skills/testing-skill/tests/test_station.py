"""Behavioral checks using temporary files, loopback sockets and reopened PSDs."""
from base64 import b64encode, b64decode
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
from threading import Thread
import unittest
from zipfile import ZipFile

from PIL import Image
from psd_tools import PSDImage

from artstation import generation, splitting
from artstation.library import Library, ROOT
from artstation.server import Server


def fixture(color="red"):
    source = Image.new("RGBA", (65, 49))
    source.paste(color, (1, 3, 25, 38))
    source.paste((0, 255, 60, 123), (29, 6, 65, 42))
    data = BytesIO()
    source.save(data, "PNG")
    return data.getvalue()


@contextmanager
def running(server):
    with server:
        thread = Thread(target=server.serve_forever, args=(0.03,))
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


class ModelFixture(BaseHTTPRequestHandler):
    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append((self.path, payload))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"images": [b64encode(fixture("blue")).decode()]}).encode())

    def log_message(self, format, *args):
        return


class StationTests(unittest.TestCase):
    def setUp(self):
        owner = Path(os.environ.get("CODEX_PROJECT_CACHE_ROOT", ROOT / "Cache"))
        owner.mkdir(parents=True, exist_ok=True)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=owner, prefix="temp-test-")))
        self.lib = Library(self.root)
        self.assertEqual(self.lib.listing(), [])
        self.style = self.lib.create("UI 画风", "Matte")["id"]

    def test_persistent_ids_and_private_paths(self):
        self.assertEqual(self.lib.database.parent.name, "remote-library")
        first = self.lib.add(self.style, fixture(), "../sample.png")
        self.assertEqual(self.lib.path(first).parent.parent, self.root / "remote-styles")
        self.assertEqual(self.lib.read(first), fixture())
        self.assertTrue(self.lib.add(self.style, fixture(), "copy")["duplicate"])
        self.lib.update(self.style, 2, name="科技画风", comment="Tighter edges", disable=[first["id"]])
        copy = Library(self.root).show(self.style)
        self.assertEqual((copy["id"], copy["name"], copy["revision"]), (self.style, "科技画风", 3))
        self.assertEqual(copy["reviews"][0]["comment"], "Tighter edges")
        self.assertFalse(copy["images"][0]["active"])
        with self.assertRaises(ValueError):
            self.lib.update(self.style, 2, notes="stale")
        other = self.lib.create("科技画风")["id"]
        with self.assertRaises(LookupError):
            self.lib.update(other, 1, enable=[first["id"]])
        self.assertEqual(self.lib.show(other)["images"], [])

    def test_album_name_does_not_define_identity(self):
        name = '月光 / "Pool" <&> 🌙 ' + "a" * 81
        other = self.lib.create(name)["id"]
        self.lib.update(self.style, 1, name=name)
        self.assertNotEqual(self.style, other)
        self.assertEqual([s["name"] for s in self.lib.listing()], [name, name])
        self.assertEqual(self.lib.show(self.style)["notes"], "Matte")
        with self.assertRaises(ValueError):
            self.lib.create("   ")
        with self.assertRaises(ValueError):
            self.lib.update(other, 1, name=" ")

    def test_album_icon_tracks_first_four_active_references(self):
        def covers():
            return next(s["covers"] for s in self.lib.listing() if s["id"] == self.style)

        self.assertEqual(covers(), [])
        other = self.lib.create("UI 画风")["id"]
        self.lib.add(other, fixture(), "other")
        job = generation.prepare(self.lib, self.style, "first")
        self.lib.add(self.style, fixture("pink"), "output", job=job)
        self.assertEqual(covers(), [])
        ids = []
        for color in ("red", "blue", "white", "green", "orange"):
            ids.append(self.lib.add(self.style, fixture(color), color)["id"])
            self.assertEqual(covers(), ids[:4])
        self.lib.update(self.style, 6, disable=[ids[1]])
        self.assertEqual(covers(), [ids[0], *ids[2:]])
        self.lib.update(self.style, 7, enable=[ids[1]])
        self.assertEqual(covers(), ids[:4])

    def test_custom_storage_and_promotion(self):
        config = {name: str(self.root / name) for name in ("cache", "generated", "reference", "splits")}
        library = Library(config=config)
        style = library.create("custom")["id"]
        job = generation.prepare(library, style, "first")
        frame = library.add(style, fixture(), "file", job=job)
        ref = library.promote(frame["id"])
        self.assertEqual(library.path(ref).parent.parent, self.root / "reference")
        self.assertEqual(library.path(frame).parent.parent, self.root / "generated")
        library.path(frame).unlink()
        self.assertFalse(library.show(style)["images"][0]["available"])
        self.assertEqual(library.read(ref), fixture())
        self.assertEqual(library.listing()[0]["total"], 1)

    def test_frozen_job_and_review_conflict(self):
        ref = self.lib.add(self.style, fixture(), "a")
        job = generation.prepare(self.lib, self.style, "Change the hue", edit=ref["id"])
        self.lib.update(self.style, 2, notes="New direction", disable=[ref["id"]])
        recorded = generation.recipe(self.lib, job)
        self.assertEqual(recorded["snapshot"]["notes"], "Matte")
        self.assertEqual(Path(recorded["snapshot"]["references"][0]["path"]).read_bytes(), fixture())
        frame = self.lib.add(self.style, fixture("green"), "revised", job=job)
        with self.assertRaises(ValueError):
            self.lib.promote(frame["id"], replace=True)
        self.assertEqual(self.lib.listing()[0]["total"], 0)
        self.assertEqual(self.lib.add(self.style, fixture("green"), "retry", job=job)["id"], frame["id"])
        self.assertEqual(len(self.lib.show(self.style)["images"]), 2)

    def test_replace_and_restore(self):
        ref = self.lib.add(self.style, fixture(), "a")
        job = generation.prepare(self.lib, self.style, "Repaint", edit=ref["id"])
        frame = self.lib.add(self.style, fixture("orange"), "b", job=job)
        new = self.lib.promote(frame["id"], replace=True)
        self.assertEqual(self.lib.listing()[0]["cover"], new["id"])
        self.assertFalse(self.lib.image(ref["id"])["active"])
        self.lib.update(self.style, 3, enable=[ref["id"]], disable=[new["id"]])
        self.assertEqual(self.lib.listing()[0]["cover"], ref["id"])
        self.assertEqual(self.lib.read(ref), fixture())

    def test_input_guards_and_cancel(self):
        with self.assertRaises(ValueError):
            self.lib.add(self.style, b"broken", "test.png")
        with self.assertRaises(ValueError):
            generation.prepare(self.lib, self.style, "a", "pattern")
        job = generation.prepare(self.lib, self.style, "describe")
        generation.cancel(self.lib, job)
        with self.assertRaises(ValueError):
            self.lib.add(self.style, fixture(), "late", job=job)
        ref = self.lib.add(self.style, fixture(), "good")
        self.lib.path(ref).write_bytes(fixture("black"))
        with self.assertRaises(ValueError):
            splitting.split(self.lib, ref["id"], dict(mode="auto"))
        self.assertFalse(self.lib.roots["splits"].exists())

    def test_simultaneous_imports(self):
        data = fixture()
        with ThreadPoolExecutor(4) as pool:
            futures = [pool.submit(self.lib.add, self.style, data, str(n)) for n in range(6)]
        self.assertEqual(len({future.result()["id"] for future in futures}), 1)
        self.assertEqual(self.lib.listing()[0]["total"], 1)

    def test_pattern_is_derived_from_current_references(self):
        ref = self.lib.add(self.style, fixture(), "ref")
        a = generation.run(self.lib, generation.prepare(self.lib, self.style, "seed", "pattern"))
        self.lib.update(self.style, 2, disable=[ref["id"]])
        self.lib.add(self.style, fixture("yellow"), "second")
        b = generation.run(self.lib, generation.prepare(self.lib, self.style, "seed", "pattern"))
        self.assertNotEqual(a["sha"], b["sha"])
        self.assertEqual((a["width"], a["height"]), (1024, 1024))
        self.assertEqual(self.lib.path(a).parent.parent.name, "temp-generated")

    def test_agent_selection_is_stable_and_scoped_to_the_job(self):
        keys = [self.lib.add(self.style, fixture(color), color)["id"] for color in ("red", "blue", "white", "cyan", "green", "purple", "pink")]
        before = self.lib.listing()

        def snapshot(**kwargs):
            job = generation.prepare(self.lib, self.style, "paint", **kwargs)
            return generation.recipe(self.lib, job)["snapshot"]

        default = snapshot()
        self.assertEqual(default, snapshot())
        self.assertEqual([ref["id"] for ref in default["references"]], keys[:5])
        self.assertEqual([ref["id"] for ref in default["activeReferences"]], keys)
        self.assertEqual([ref["id"] for ref in snapshot(edit=keys[-1])["references"]], [keys[-1], *keys[:4]])
        subset = snapshot(edit=keys[-1], selected=[keys[1], keys[-1]])
        self.assertEqual([ref["id"] for ref in subset["references"]], [keys[-1], keys[1]])
        self.assertEqual(len(snapshot(engine="pattern")["references"]), len(keys))
        other = self.lib.create("another")["id"]
        foreign = self.lib.add(other, fixture(), "other")["id"]
        for invalid in [keys, [], [foreign], [keys[0], keys[0]], [False]]:
            with self.assertRaises(ValueError):
                snapshot(selected=invalid)
        with self.assertRaises(ValueError):
            snapshot(edit=keys[-1], selected=keys[:2])
        self.assertEqual(next(s for s in self.lib.listing() if s["id"] == self.style), before[0])

    def test_local_adapter_contract(self):
        model = ThreadingHTTPServer(("127.0.0.1", 0), ModelFixture)
        model.requests = []
        with running(model) as port:
            library = Library(self.root, {"sd_port": port})
            for expected in ("txt2img", "img2img"):
                job = generation.prepare(library, self.style, "moon", "local")
                result = generation.run(library, job)
                self.assertEqual(library.read(result), fixture("blue"))
                route, payload = model.requests[-1]
                self.assertEqual(route, "/sdapi/v1/" + expected)
                self.assertEqual(payload["prompt"], "moon\nMatte")
                if expected == "txt2img":
                    library.promote(result["id"])
                else:
                    with Image.open(BytesIO(b64decode(payload["init_images"][0]))) as sheet:
                        self.assertEqual(sheet.size, (1024, 1024))
        self.assertEqual(len(model.requests), 2)

    def test_source_canvas_roundtrip(self):
        ref = self.lib.add(self.style, fixture(), "ignored.png")
        specs = [dict(mode="grid", rows=3, columns=4), dict(mode="auto"),
                 dict(mode="manual", regions=[dict(x=0, y=0, w=25, h=41, name="中文图层")])]
        for spec in specs:
            with self.subTest(mode=spec["mode"]):
                result = splitting.split(self.lib, ref["id"], spec)
                path = splitting.archive_path(self.lib, result["id"])
                self.assertEqual(path.parent.name, "temp-splits")
                with ZipFile(path) as archive:
                    self.assertIsNone(archive.testzip())
                    doc = PSDImage.open(BytesIO(archive.read("layers.psd")))
                    listing = json.loads(archive.read("manifest.json"))
                    self.assertEqual(listing["sha"], ref["sha"])
                    self.assertEqual(doc.size, (65, 49))
                    self.assertEqual(len(doc), 12 if spec["mode"] == "grid" else 2)
                    rebuilt = Image.new("RGBA", doc.size)
                    for info, layer in zip(listing["layers"], doc, strict=True):
                        png = Image.open(BytesIO(archive.read(info["file"])))
                        self.assertEqual(png.tobytes(), layer.topil().tobytes())
                        self.assertEqual((info["name"], info["x"], info["y"]), (layer.name, layer.left, layer.top))
                        rebuilt.paste(png, (layer.left, layer.top))
                    self.assertEqual(rebuilt.tobytes(), Image.open(BytesIO(fixture())).tobytes())

    def test_invalid_regions(self):
        source = Image.open(BytesIO(fixture()))
        area = dict(x=1, y=2, w=17, h=19)
        for spec in [dict(mode="grid", rows=0, columns=3), dict(mode="manual", regions=[area, area]),
                     dict(mode="manual", regions=[{**area, "x": 63}])]:
            with self.assertRaises(ValueError):
                splitting.plan(source, spec)

    def test_loopback_api(self):
        with running(Server(self.lib, 0)) as port:
            http = HTTPConnection("127.0.0.1", port, timeout=3)
            self.addCleanup(http.close)
            http.request("GET", "/api/styles")
            config = json.load(http.getresponse())
            self.assertEqual(config["cacheOverride"], str(self.lib.cache))
            self.assertEqual(config["agentLimit"], 5)
            http.request("POST", "/api/create", b"{}", {"X-Studio":"1", "Origin":"https://example.invalid"})
            self.assertEqual(http.getresponse().status, 403)
            http.request("GET", "/api/styles", headers={"Host":"example.invalid"})
            self.assertEqual(http.getresponse().status, 403)
            http.request("GET", "/../../station.py")
            self.assertEqual(http.getresponse().status, 404)
            http.request("POST", "/api/upload/" + self.style, fixture(), {"X-Studio":"1"})
            item = json.load(http.getresponse())
            http.request("GET", "/api/file/" + item["id"])
            self.assertEqual(http.getresponse().read(), fixture())
            http.request("POST", "/api/split/" + item["id"], b'{"mode":"auto"}', {"X-Studio":"1"})
            self.assertEqual(http.getresponse().status, 400)
            http.request("POST", "/api/fromimage/" + item["id"], b"{}", {"X-Studio":"1"})
            result = json.load(http.getresponse())
            http.request("GET", "/api/source/" + result["id"])
            self.assertEqual(http.getresponse().read(), fixture())
