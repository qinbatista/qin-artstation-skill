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
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from threading import Thread
import unittest
from zipfile import ZipFile

from PIL import Image
from psd_tools import PSDImage

from artstation import catalog, gallery, generation, panels, splitting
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

    def test_upgrade_preserves_records_and_rejects_future_or_conflicting_schema(self):
        job = self.lib.execute("generate", self.style, {"prompt": "frozen"})
        with self.lib.connect(True) as db:
            expected = catalog.definitions(db)
            for table in ("projection", "private_inputs", "job_rounds", "style_prompts"):
                db.execute("DROP TABLE " + table)
            db.execute("PRAGMA user_version=0")
        for _ in range(2):
            reopened = Library(self.root)
            self.assertEqual(reopened.execute("recipe", job["id"]), job)
            with reopened.connect() as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], catalog.SCHEMA_VERSION)
                self.assertEqual(catalog.definitions(db), expected)
                self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
        with self.lib.connect(True) as db:
            db.execute("PRAGMA user_version=9999")
        with self.assertRaises(ValueError):
            Library(self.root)
        with self.lib.connect(True) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 9999)
            db.execute("PRAGMA user_version=0")
            db.execute("DROP TABLE projection")
            db.execute("CREATE TABLE projection(unrelated TEXT)")
        with self.assertRaises(ValueError):
            Library(self.root)
        with self.lib.connect() as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT prompt FROM jobs").fetchone()[0], "frozen")

    def test_collection_roundtrip_excludes_history_and_keeps_local_links(self):
        image = self.lib.add(self.style, fixture(), "approved.png")
        batch = self.lib.execute("style-inputs", self.style)
        self.lib.execute("style-prompt", self.style, dict(revision=2, basis=batch["basis"], text="fine lines"))
        self.lib.update(self.style, 3, comment="private review")
        job = self.lib.execute("generate", self.style, {"prompt": "private task"})
        self.lib.execute("finish", job["id"], dict(name="out", data=fixture("green"), used_prepared=True,
                                                  check="private check", check_prompt="private verification"))
        record = self.lib.execute("job", job["id"])
        with self.lib.connect(True) as db:
            db.execute("INSERT INTO splits VALUES('link',?,1,0)", (image["id"],))
            albums = catalog.collections(db)
            self.assertEqual(albums[0]["stylePrompt"], {"basis": batch["basis"], "text": "fine lines"})
            self.assertEqual([r["id"] for r in albums[0]["references"]], [image["id"]])
            self.assertNotIn("private", json.dumps(albums))
            catalog.restore(db, albums)
            self.assertEqual(catalog.collections(db), albums)
            self.assertEqual(db.execute("SELECT image FROM splits").fetchone()[0], image["id"])
        self.assertEqual(Library(self.root).execute("job", job["id"]), record)
        other = Library(self.root / "second")
        with other.connect(True) as db:
            catalog.restore(db, albums)
            self.assertEqual(catalog.collections(db), albums)
        self.assertEqual(other.show(self.style)["jobs"], [])
        self.assertEqual(other.show(self.style)["reviews"], [])

    def test_manifest_alone_runs_in_a_clean_directory(self):
        destination = self.root / "portable"
        manifest = json.loads((ROOT / "artstation/portable.json").read_text())
        for name in manifest:
            target = destination / name
            target.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(ROOT / name, target)
        program = """
import argparse, json, sys
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
from artstation import commands, catalog
from artstation.library import Library
assert Path(commands.__file__).resolve().is_relative_to(Path.cwd())
parser = argparse.ArgumentParser()
commands.register(parser.add_subparsers(dest='action', required=True))
def run(*args):
    values = vars(parser.parse_args(args))
    return commands.run(Library(), values.pop('action'), values)
assert run('gallery')['styles'] == []
key = run('create', 'UI', '--notes', 'ink')['id']
assert run('style', key)['notes'] == 'ink'
job = run('generate', key, 'one')
assert run('recipe', job['id'])['nextPrompt'] == job['nextPrompt']
print(json.dumps(run('list')))
"""
        output = subprocess.check_output([sys.executable, "-I", "-B", "-c", program], cwd=destination)
        self.assertEqual(json.loads(output)[0]["name"], "UI")
        self.assertTrue((destination / "Cache/remote-library/library.sqlite3").is_file())

    def test_analysis_uses_all_originals_and_freezes_only_a_current_style(self):
        ids = [self.lib.add(self.style, fixture(color), color)["id"]
               for color in ("red", "green", "blue", "cyan", "yellow", "black", "white")]
        self.lib.update(self.style, 8, disable=ids[-1:])
        batch = generation.agent_job(self.lib, self.style, "one-off", selected=ids[:1],
                                     source=("only-edit.png", fixture("purple")))
        self.assertEqual(batch["status"], "needsStylePrompt")
        self.assertEqual([r["id"] for r in batch["references"]], ids[:-1])
        self.assertTrue(all(Path(r["path"]).is_file() for r in batch["references"]))
        self.assertNotIn("one-off", str(batch))
        self.assertEqual(self.lib.show(self.style)["jobs"], [])
        self.assertEqual(list(self.lib.roots["reference"].rglob("inputs/*.png")), [])
        with self.assertRaises(ValueError):
            self.lib.set_style_prompt(self.style, 9, "0" * 64, "wrong originals")
        self.lib.set_style_prompt(self.style, 9, batch["basis"], "Layered planes")
        job = generation.agent_job(self.lib, self.style, "one-off", selected=ids[:1])
        self.assertEqual(len(job["snapshot"]["references"]), 1)
        self.assertEqual(job["snapshot"]["stylePrompt"]["count"], 6)
        self.assertIn("Layered planes", job["nextPrompt"])
        self.assertIn("Matte", job["nextPrompt"])
        self.lib.update(self.style, 10, name="New name")
        self.assertTrue(self.lib.show(self.style)["stylePrompt"]["current"])
        self.lib.update(self.style, 11, enable=ids[-1:])
        self.assertFalse(self.lib.show(self.style)["stylePrompt"]["current"])
        updated = generation.agent_job(self.lib, self.style, "new")
        self.assertEqual(updated["status"], "needsStylePrompt")
        with self.assertRaises(ValueError):
            self.lib.set_style_prompt(self.style, 9, batch["basis"], "stale")
        self.lib.set_style_prompt(self.style, 12, updated["basis"], "Other")
        self.assertEqual(generation.recipe(Library(self.root), job["id"])["snapshot"], job["snapshot"])

    def test_ordered_retry_rounds_bind_prompts_checks_and_candidates(self):
        job = generation.agent_job(self.lib, self.style, "a tree")
        key = job["id"]
        details = dict(number=1, used_prepared=True, check_prompt="Count leaves?", check="Two missing",
                       next_prompt="  more leaves\n")
        generation.retry(self.lib, key, fixture("red"), **details)
        with self.assertRaises(ValueError):
            generation.retry(self.lib, key, fixture("red"), **details)
        with self.assertRaises(ValueError):
            generation.finish(self.lib, key, fixture("green"), "out", used_prepared=True, number=1, check="stale")
        self.assertEqual(generation.recipe(self.lib, key)["nextPrompt"], "  more leaves\n")
        generation.retry(self.lib, key, fixture("blue"), number=2, sent_prompt="  changed\n", check="dark",
                         check_prompt="Check contrast", next_prompt="lighter")
        self.assertEqual(self.lib.results(self.style), [])
        generation.finish(self.lib, key, fixture("green"), "out", number=3, used_prepared=True,
                          check_prompt="Verify contrast", check="Correct")
        reopened = Library(self.root)
        record = generation.recipe(reopened, key)
        rounds = record["rounds"]
        self.assertEqual([r["sentPrompt"] for r in rounds], [job["nextPrompt"], "  changed\n", "lighter"])
        self.assertEqual([r["verdict"] for r in rounds], ["retry", "retry", "accepted"])
        self.assertEqual([r["checkPrompt"] for r in rounds], ["Count leaves?", "Check contrast", "Verify contrast"])
        self.assertEqual(Path(rounds[0]["path"]).read_bytes(), fixture("red"))
        self.assertEqual(rounds[-1]["sha"], record["output"]["sha"])
        self.assertEqual(len(reopened.results(self.style)), 1)
        self.assertNotIn(str(self.root), json.dumps(gallery.query(reopened, "job", key)))
        reopened.delete_result(record["result"], key)
        self.assertEqual(generation.history(reopened, key)["rounds"][1]["feedback"], "dark")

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

    def test_same_original_restores_missing_bytes_without_changing_the_collection(self):
        image = self.lib.add(self.style, fixture(), "first.png")
        batch = self.lib.execute("style-inputs", self.style)
        saved = self.lib.set_style_prompt(self.style, batch["revision"], batch["basis"], "ink")
        self.lib.path(image).unlink()
        reopened = Library(self.root)
        receipt = reopened.add(self.style, fixture(), "other.png")
        self.assertTrue(receipt["duplicate"])
        self.assertEqual((receipt["id"], receipt["name"]), (image["id"], "first.png"))
        self.assertEqual(reopened.read(receipt), fixture())
        style = reopened.show(self.style)
        self.assertEqual(style["revision"], saved["revision"])
        self.assertTrue(style["stylePrompt"]["current"])
        self.assertEqual(len(style["images"]), 1)
        reopened.update(self.style, style["revision"], disable=[image["id"]])
        reopened.path(image).unlink()
        restored = reopened.add(self.style, fixture(), "enable.png")
        self.assertFalse(restored["duplicate"])
        self.assertEqual(reopened.show(self.style)["revision"], style["revision"] + 2)

    def test_cli_resolves_collection_and_panel_ids_with_duplicate_names(self):
        def lookup(command, key):
            args = [sys.executable, "-B", str(ROOT / "station.py"), "--cache", str(self.root), command, key]
            return json.loads(subprocess.check_output(args, cwd=self.root))

        style = self.lib.create("UI 画风", "Glossy")["id"]
        record = lookup("show", style)
        self.assertEqual((record["id"], record["notes"]), (style, "Glossy"))
        panels.add(self.lib, fixture(), "UI.png")
        panel = panels.add(self.lib, fixture("blue"), "UI.png")["id"]
        record = lookup("panel", panel)
        self.assertEqual(record["id"], panel)
        self.assertEqual(Path(record["path"]).read_bytes(), fixture("blue"))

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

    def test_gallery_separates_same_named_styles_and_loads_history_on_demand(self):
        other = self.lib.create("UI 画风", "Glossy")["id"]
        ref = self.lib.add(self.style, fixture(), "first")
        second = self.lib.add(other, fixture("blue"), "second")
        first_job = generation.prepare(self.lib, self.style, "garden")
        second_job = generation.prepare(self.lib, other, "river")
        output = self.lib.add(other, fixture("green"), "render", job=second_job)
        self.lib.update(other, 2, notes="Soft", comment="Softer edges")
        reopened = Library(self.root)
        with running(Server(reopened, 0)) as port:
            http = HTTPConnection("127.0.0.1", port, timeout=3)
            self.addCleanup(http.close)
            http.request("GET", "/api/gallery")
            panels = json.load(http.getresponse())["styles"]
            self.assertEqual([s["id"] for s in panels], [self.style, other])
            self.assertEqual([s["latest"] for s in panels], [None, output["id"]])
            self.assertEqual([s["reviewed"] for s in panels], [False, True])
            self.assertEqual([s["notes"] for s in panels], ["Matte", "Soft"])
            for panel, image in zip(panels, [ref, second], strict=True):
                self.assertEqual([i["id"] for i in panel["references"]], [image["id"]])
                self.assertNotIn("jobs", panel)
                self.assertNotIn("images", panel)
            http.request("GET", "/api/style/" + other)
            result = json.load(http.getresponse())
            self.assertEqual([j["prompt"] for j in result["jobs"]], ["river"])
        self.assertEqual(generation.recipe(reopened, second_job)["snapshot"]["notes"], "Glossy")
        self.assertEqual(generation.recipe(reopened, first_job)["snapshot"]["notes"], "Matte")
        new = reopened.add(self.style, fixture("pink"), "new", job=first_job)
        self.assertEqual([s["latest"] for s in reopened.gallery()], [new["id"], output["id"]])

    def test_delete_collection_checks_revision_and_keeps_bound_sources(self):
        target = self.lib.create("UI 画风")["id"]
        last = self.lib.create("UI 画风")["id"]
        ref = self.lib.add(target, fixture(), "reference.png")
        job = generation.prepare(self.lib, target, "garden")
        with running(Server(self.lib, 0)) as port:
            http = HTTPConnection("127.0.0.1", port, timeout=3)
            self.addCleanup(http.close)

            def post(action, body):
                http.request("POST", "/api/" + action, json.dumps(body), {"X-Studio": "1"})
                response = http.getresponse()
                return response.status, json.load(response)

            status, panel = post("fromimage/" + ref["id"], {})
            self.assertEqual(status, 200)
            self.assertEqual(post("delete/" + last, {"revision": True})[0], 400)
            for stale in (1, None):
                self.assertEqual(post("delete/" + target, {"revision": stale})[0], 400)
            self.assertEqual(len(self.lib.gallery()), 3)
            self.assertEqual(post("delete/" + target, {"revision": 2}), (200, {"id": target}))
            self.assertEqual(post("delete/" + target, {"revision": 2})[0], 400)
            http.request("GET", "/api/source/" + panel["id"])
            self.assertEqual(http.getresponse().read(), fixture())

        reopened = Library(self.root)
        self.assertEqual([s["id"] for s in reopened.gallery()], [self.style, last])
        self.assertEqual([s["id"] for s in reopened.listing()], [last, self.style])
        with self.assertRaises(LookupError):
            reopened.show(target)
        with self.assertRaises(LookupError):
            reopened.update(target, 2, name="stale")
        with self.assertRaises(LookupError):
            reopened.add(target, fixture("green"), "new.png")
        with self.assertRaises(LookupError):
            generation.prepare(reopened, target, "new")
        output = reopened.add(target, fixture("blue"), "result.png", job=job)
        self.assertEqual(generation.recipe(reopened, job)["result"], output["id"])
        self.assertEqual([s["id"] for s in reopened.gallery()], [self.style, last])

    def test_album_icon_tracks_first_active_reference(self):
        def cover():
            return next(s["cover"] for s in self.lib.listing() if s["id"] == self.style)

        self.assertIsNone(cover())
        other = self.lib.create("UI 画风")["id"]
        self.lib.add(other, fixture(), "other")
        job = generation.prepare(self.lib, self.style, "first")
        self.lib.add(self.style, fixture("pink"), "output", job=job)
        self.assertIsNone(cover())
        ids = []
        for color in ("red", "blue", "white", "green", "orange"):
            ids.append(self.lib.add(self.style, fixture(color), color)["id"])
            self.assertEqual(cover(), ids[0])
        self.lib.update(self.style, 6, disable=[ids[0]])
        self.assertEqual(cover(), ids[1])
        self.lib.update(self.style, 7, enable=[ids[0]])
        self.assertEqual(cover(), ids[0])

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

    def test_review_alone_does_not_invalidate_a_revision(self):
        ref = self.lib.add(self.style, fixture(), "original")
        job = generation.prepare(self.lib, self.style, "Update colors", edit=ref["id"])
        generation.finish(self.lib, job, fixture("green"), "revised")
        review = self.lib.update(self.style, 2, comment="Checked the colors")
        self.assertEqual(review["revision"], 2)
        reopened = Library(self.root)
        self.assertEqual(reopened.show(self.style)["reviews"][0]["comment"], "Checked the colors")
        self.assertTrue(generation.history(reopened, job)["canReplace"])
        with self.assertRaises(ValueError):
            reopened.update(self.style, 1, comment="Stale")

    def test_frozen_job_and_review_conflict(self):
        ref = self.lib.add(self.style, fixture(), "a")
        job = generation.prepare(self.lib, self.style, "Change the hue", edit=ref["id"])
        self.lib.update(self.style, 2, notes="New direction", disable=[ref["id"]])
        recorded = generation.recipe(self.lib, job)
        self.assertEqual(recorded["snapshot"]["notes"], "Matte")
        self.assertEqual(Path(recorded["snapshot"]["references"][0]["path"]).read_bytes(), fixture())
        frame = self.lib.add(self.style, fixture("green"), "revised", job=job)
        self.assertFalse(generation.history(self.lib, job)["canReplace"])
        with self.assertRaises(ValueError):
            self.lib.promote(frame["id"], replace=True)
        self.assertEqual(self.lib.listing()[0]["total"], 0)
        self.assertEqual(self.lib.add(self.style, fixture("green"), "retry", job=job)["id"], frame["id"])
        self.assertEqual(len(self.lib.show(self.style)["images"]), 2)

    def test_replace_and_restore(self):
        ref = self.lib.add(self.style, fixture(), "a")
        job = generation.prepare(self.lib, self.style, "Repaint", edit=ref["id"])
        frame = self.lib.add(self.style, fixture("orange"), "b", job=job)
        self.assertTrue(generation.history(self.lib, job)["canReplace"])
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
        record = generation.history(self.lib, self.lib.results(self.style)[0]["job"])
        self.assertEqual(record["steps"][-2]["prompt"], "seedMatte")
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
                record = generation.history(library, job)
                self.assertEqual(record["snapshot"]["prompts"]["final"], payload["prompt"])
                self.assertEqual(record["steps"][-2]["prompt"], payload["prompt"])
                if expected == "txt2img":
                    library.promote(result["id"])
                else:
                    with Image.open(BytesIO(b64decode(payload["init_images"][0]))) as sheet:
                        self.assertEqual(sheet.size, (1024, 1024))
        self.assertEqual(len(model.requests), 2)

    def test_source_is_scoped_and_handoff_survives_reopen(self):
        colors = ["red", "blue", "white", "cyan", "green", "purple"]
        refs = [self.lib.add(self.style, fixture(color), color)["id"] for color in colors]
        before = self.lib.gallery()
        source = ("edit.png", fixture("blue"))
        job = generation.prepare(self.lib, self.style, "Preserve 0.5 and 70", source=source, request="Improve this")
        handoff = generation.recipe(self.lib, job)["snapshot"]
        inputs = handoff["references"]
        self.assertEqual([item["id"] for item in inputs], [job, refs[0], *refs[2:5]])
        self.assertEqual(Path(inputs[0]["path"]).read_bytes(), source[1])
        self.assertNotIn("edit", handoff)
        self.assertEqual(self.lib.gallery(), before)
        self.assertEqual(self.lib.results(self.style), [])
        self.assertEqual(len(self.lib.show(self.style)["images"]), len(refs))
        prompts = handoff["prompts"]
        self.assertEqual(prompts["request"], "Improve this")
        self.assertIn("图1", prompts["common"])
        self.assertIn("图2起", prompts["common"])
        self.assertEqual(prompts["final"], prompts["common"] + "\n画风备注：Matte\n本次要求：Preserve 0.5 and 70")
        self.lib.update(self.style, before[0]["revision"], notes="New", disable=[refs[0]])
        generation.step(self.lib, job, "试稿", "检查数字", "earlier <prompt>")
        image = generation.finish(self.lib, job, fixture("gold"), "out.png", used_prepared=True, check="Checked numbers")
        retry = generation.finish(self.lib, job, fixture("gold"), "again.png", sent_prompt="other")
        self.assertEqual(retry["id"], image["id"])
        reopened = Library(self.root)
        record = generation.history(reopened, job)
        self.assertEqual(record["snapshot"]["prompts"], prompts)
        self.assertEqual([event.get("prompt") for event in record["steps"] if event.get("prompt")], ["earlier <prompt>", prompts["final"]])
        self.assertEqual(record["steps"][-2]["detail"], "Checked numbers")
        self.assertEqual(record["output"]["sha"], image["sha"])
        with self.assertRaises(ValueError):
            reopened.promote(image["id"], replace=True)
        self.assertEqual(reopened.read(reopened.image(refs[1])), source[1])

    def test_invalid_source_and_late_result_leave_no_partial_record(self):
        source = ("input.png", fixture())
        for options in ({"selected":["bogus"]}, {"request":" "}, {"edit":"invalid"}, {"engine":"pattern"}):
            with self.assertRaises(ValueError):
                generation.prepare(self.lib, self.style, "paint", source=source, **options)
        with self.assertRaises(ValueError):
            generation.prepare(self.lib, self.style, "paint", source=("bad", b"bad image"))
        self.assertEqual(list(self.lib.roots["reference"].rglob("*.png")), [])
        self.assertEqual(self.lib.show(self.style)["jobs"], [])
        job = generation.prepare(self.lib, self.style, "sky", source=source)
        handoff = generation.recipe(self.lib, job)["snapshot"]
        self.assertNotIn("图2", handoff["prompts"]["common"])
        path = Path(handoff["references"][0]["path"])
        path.write_bytes(fixture("green"))
        with self.assertRaises(ValueError):
            generation.finish(self.lib, job, fixture("blue"), "tamper.png", used_prepared=True)
        path.write_bytes(source[1])
        generation.cancel(self.lib, job)
        with self.assertRaises(ValueError):
            generation.finish(self.lib, job, fixture("blue"), "late.png", used_prepared=True)
        self.assertEqual(self.lib.results(self.style), [])
        self.assertEqual(generation.history(self.lib, job)["steps"][-1]["name"], "取消任务")

    def test_external_source_reserves_a_slot_and_rolls_back_bad_steps(self):
        refs = [self.lib.add(self.style, fixture(color), color)["id"] for color in ["red", "blue", "cyan", "gold", "purple"]]
        source = ("original.png", fixture("white"))
        with self.assertRaises(ValueError):
            generation.prepare(self.lib, self.style, "polish", source=source, selected=refs)
        job = generation.prepare(self.lib, self.style, "polish", source=source, selected=refs[::-1][:2])
        inputs = generation.history(self.lib, job)["snapshot"]["references"]
        self.assertEqual([i["id"] for i in inputs], [job, refs[-1], refs[-2]])
        with self.assertRaises(ValueError):
            generation.finish(self.lib, job, fixture(), "output.png", sent_prompt=" " * 16001 + "a")
        self.assertEqual(generation.history(self.lib, job)["state"], "pending")
        self.assertEqual(list(self.lib.roots["generated"].rglob("*.png")), [])
        self.assertEqual(self.lib.results(self.style), [])

    def test_history_is_lazy_path_free_and_survives_missing_files(self):
        ref = self.lib.add(self.style, fixture(), "ref.png")
        job = generation.prepare(self.lib, self.style, "paint", edit=ref["id"])
        sent = "  new prompt\n</p><script>data</script>\n"
        output = generation.finish(self.lib, job, fixture("blue"), "file.png", sent_prompt=sent)
        self.lib.path(ref).unlink()
        self.lib.path(output).unlink()
        with running(Server(self.lib, 0)) as port:
            http = HTTPConnection("127.0.0.1", port, timeout=3)
            self.addCleanup(http.close)
            http.request("GET", "/api/results/" + self.style)
            results = json.load(http.getresponse())
            self.assertEqual([item["job"] for item in results], [job])
            self.assertFalse(results[0]["available"])
            self.assertNotIn("prompt", json.dumps(results))
            http.request("GET", "/api/job/" + job)
            record = json.load(http.getresponse())
            self.assertNotIn(str(self.root), json.dumps(record))
            self.assertEqual(record["steps"][-2]["prompt"], sent)
            self.assertNotEqual(record["snapshot"]["prompts"]["final"], sent)
            self.assertFalse(record["output"]["available"])

    def test_job_versions_match_exact_edit_input_in_one_collection(self):
        ref = self.lib.add(self.style, fixture(), "ref.png")
        first = generation.prepare(self.lib, self.style, "first", edit=ref["id"])
        generation.step(self.lib, first, "attempt", "review", "intermediate")
        output = generation.finish(self.lib, first, fixture("pink"), "first.png", sent_prompt="final")
        source = ("copy.png", fixture())
        second = generation.prepare(self.lib, self.style, "second", source=source)
        generation.finish(self.lib, second, fixture("blue"), "second.png")
        other = self.lib.create("UI 画风")["id"]
        for style, original in [(self.style, None), (self.style, ("copy.png", fixture("green"))), (other, source)]:
            job = generation.prepare(self.lib, style, "unrelated", source=original)
            generation.finish(self.lib, job, fixture("orange"), "other.png")
        record = gallery.query(self.lib, "job", first)
        self.assertEqual([v["id"] for v in record["versions"]], [first, second])
        self.assertEqual([s["prompt"] for s in record["steps"] if s["prompt"]], ["intermediate", "final"])
        self.assertEqual(gallery.query(self.lib, "job", second)["versions"], record["versions"])
        self.lib.delete_result(output["id"], first)
        self.assertEqual([v["id"] for v in gallery.query(self.lib, "job", second)["versions"]], [second])
        self.assertFalse(gallery.query(self.lib, "job", first)["output"]["available"])
        self.lib.delete(self.style, 2)
        with self.assertRaises(LookupError):
            self.lib.delete_result(generation.history(self.lib, second)["result"], second)
        self.assertTrue(gallery.query(self.lib, "job", second)["output"]["available"])

    def test_delete_generated_file_keeps_inputs_promoted_copy_panel_and_prompts(self):
        ref = self.lib.add(self.style, fixture(), "ref.png")
        job = generation.prepare(self.lib, self.style, "paint", source=("source.png", fixture("orange")))
        output = generation.finish(self.lib, job, fixture("blue"), "out.png", sent_prompt="exact")
        image = output["id"]
        saved = self.lib.promote(image)
        panel = panels.from_image(self.lib, image)["id"]
        latest_job = generation.prepare(self.lib, self.style, "later")
        latest = generation.finish(self.lib, latest_job, fixture("pink"), "out.png")
        with running(Server(self.lib, 0)) as port:
            http = HTTPConnection("127.0.0.1", port, timeout=3)
            self.addCleanup(http.close)

            def delete(key, body, status):
                http.request("POST", "/api/deleteresult/" + key, json.dumps(body), {"X-Studio": "1"})
                response = http.getresponse()
                self.assertEqual(response.status, status)
                return json.load(response)

            request = {"job": job, "confirm": True}
            delete(image, {"job": job, "confirm": 1}, 400)
            delete(ref["id"], request, 400)
            delete(latest["id"], request, 400)
            self.assertEqual(self.lib.read(output), fixture("blue"))
            self.assertEqual(delete(image, request, 200), {"id": image})
            delete(image, request, 400)
            http.request("GET", "/api/source/" + panel)
            self.assertEqual(http.getresponse().read(), fixture("blue"))
            http.request("GET", "/api/file/" + image)
            response = http.getresponse()
            self.assertEqual(response.status, 404)
            response.read()
        reopened = Library(self.root)
        self.assertEqual(reopened.read(saved), fixture("blue"))
        self.assertEqual(reopened.read(ref), fixture())
        self.assertEqual(generation.preview_input(reopened, job, job), fixture("orange"))
        self.assertEqual([r["id"] for r in reopened.results(self.style)], [latest["id"]])
        self.assertEqual(reopened.gallery()[0]["resultCount"], 1)
        record = generation.history(reopened, job)
        self.assertFalse(record["output"]["available"])
        self.assertEqual(record["steps"][-2]["prompt"], "exact")
        with self.assertRaises(LookupError):
            panels.add(reopened, fixture("blue"), "stale.png", image)
        gallery.change(reopened, "deleteresult", latest["id"], {"job": latest_job, "confirm": True})
        self.assertIsNone(reopened.gallery()[0]["latest"])
        self.assertEqual(reopened.results(self.style), [])

    def test_delete_rejects_changed_files_busy_panels_and_overwrites(self):
        job = generation.prepare(self.lib, self.style, "paint")
        output = generation.finish(self.lib, job, fixture(), "out.png")
        image = output["id"]
        panel = panels.from_image(self.lib, image)["id"]
        self.lib.path(output).write_bytes(fixture("blue"))
        with self.assertRaises(ValueError):
            self.lib.delete_result(image, job)
        self.assertEqual(self.lib.path(output).read_bytes(), fixture("blue"))
        self.lib.path(output).write_bytes(fixture())
        with self.lib.connect(True) as db:
            db.execute("UPDATE ui_panels SET state='generating' WHERE id=?", (panel,))
        with self.assertRaises(ValueError):
            self.lib.delete_result(image, job)
        with self.lib.connect(True) as db:
            db.execute("UPDATE ui_panels SET state='ready' WHERE id=?", (panel,))
        target = self.lib.roots["panels"] / f"{panel}.png"
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(fixture("green"))
        with self.assertRaises(FileExistsError):
            self.lib.delete_result(image, job)
        self.assertEqual(target.read_bytes(), fixture("green"))
        self.assertEqual(self.lib.read(output), fixture())
        self.assertEqual(panels.get(self.lib, panel)["image"], image)
        self.assertEqual(self.lib.results(self.style)[0]["id"], image)

    def test_failed_delete_commit_restores_generated_bytes_and_panel_link(self):
        job = generation.prepare(self.lib, self.style, "paint")
        output = generation.finish(self.lib, job, fixture(), "out.png")
        image = output["id"]
        key = panels.from_image(self.lib, image)["id"]
        with self.lib.connect(True) as db:
            # Fail at commit after the file operations, not at the UPDATE statement.
            db.execute("CREATE TABLE commit_check (id TEXT REFERENCES images DEFERRABLE INITIALLY DEFERRED)")
            db.execute("CREATE TRIGGER fail_delete AFTER UPDATE OF active ON images BEGIN INSERT INTO commit_check VALUES ('missing'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.lib.delete_result(image, job)
        self.assertEqual(self.lib.read(output), fixture())
        self.assertEqual(panels.get(self.lib, key)["image"], image)
        self.assertFalse((self.lib.roots["panels"] / f"{key}.png").exists())
        self.assertEqual(self.lib.results(self.style)[0]["id"], image)

    def test_history_compares_the_exact_submitted_image(self):
        target = self.lib.add(self.style, fixture("orange"), "before.png")
        style = self.lib.add(self.style, fixture("blue"), "palette.png")
        unused = self.lib.add(self.style, fixture("purple"), "unused.png")
        edit = generation.prepare(self.lib, self.style, "edit", edit=target["id"], selected=[style["id"], target["id"]])
        external = generation.prepare(self.lib, self.style, "external", source=("input.png", fixture("yellow")))
        for job in (edit, external):
            generation.finish(self.lib, job, fixture("black"), "after.png", used_prepared=True)
        self.lib.update(self.style, 4, disable=[target["id"], style["id"]])
        self.lib.add(self.style, fixture("pink"), "new.png")
        with running(Server(self.lib, 0)) as port:
            http = HTTPConnection("127.0.0.1", port, timeout=3)
            self.addCleanup(http.close)
            http.request("GET", "/api/results/" + self.style)
            new, old = json.load(http.getresponse())
            self.assertEqual(new["target"], external)
            self.assertEqual(old["target"], target["id"])
            self.assertEqual(old["inputs"], [target["id"], style["id"]])
            self.assertNotIn("path", new)
            self.assertNotIn("snapshot", new)

            def preview(key, image, status=200):
                http.request("GET", f"/api/input/{key}?image={image}")
                response = http.getresponse()
                self.assertEqual(response.status, status)
                return response.read()

            for item, color in [(new, "yellow"), (old, "orange")]:
                data = preview(item["job"], item["target"])
                self.assertEqual(Image.open(BytesIO(data)).tobytes(), Image.open(BytesIO(fixture(color))).tobytes())
            preview(edit, unused["id"], 400)
            preview(edit, external, 400)
            self.lib.path(target).write_bytes(fixture("gray"))
            preview(edit, target["id"], 400)
            self.lib.path(target).unlink()
            preview(edit, target["id"], 404)
            self.assertTrue(preview(edit, style["id"]))
            self.assertTrue(generation.history(self.lib, edit)["output"]["available"])

    def test_style_only_comparison_keeps_selection_and_text_has_no_input(self):
        text = generation.prepare(self.lib, self.style, "text")
        generation.finish(self.lib, text, fixture(), "out.png")
        refs = [self.lib.add(self.style, fixture(color), color)["id"] for color in ("red", "blue", "green")]
        selected = generation.prepare(self.lib, self.style, "reference", selected=refs[::-2])
        generation.finish(self.lib, selected, fixture(), "out.png")
        reference, plain = self.lib.results(self.style)
        self.assertEqual(reference["inputs"], refs[::-2])
        self.assertIsNone(reference["target"])
        self.assertEqual(plain["inputs"], [])
        self.assertIsNone(plain["target"])

    def test_legacy_job_and_unconfirmed_handoff(self):
        job = generation.prepare(self.lib, self.style, "archive")
        self.assertNotIn("图1", generation.recipe(self.lib, job)["snapshot"]["prompts"]["common"])
        result = generation.finish(self.lib, job, fixture(), "old.png")
        self.assertNotIn("render", [s["kind"] for s in generation.history(self.lib, job)["steps"]])
        with self.lib.connect(True) as db:
            db.execute("UPDATE jobs SET snapshot=json_remove(snapshot,'$.prompts') WHERE id=?", (job,))
            db.execute("DROP TABLE job_steps")
        reopened = Library(self.root)
        generation.step(reopened, job, "复核", "已核对")
        record = generation.history(reopened, job)
        self.assertEqual(record["result"], result["id"])
        self.assertEqual([s["kind"] for s in record["steps"]], ["legacy", "legacy", "note"])
        self.assertEqual(record["prompt"], "archive")
        self.assertNotIn("prompts", record["snapshot"])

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

    def test_workspace_routes_share_one_page(self):
        with running(Server(self.lib, 0)) as port:
            http = HTTPConnection("127.0.0.1", port, timeout=3)
            self.addCleanup(http.close)

            def get(path):
                http.request("GET", path)
                response = http.getresponse()
                self.assertEqual(response.status, 200)
                return response.read()

            page = get("/")
            self.assertEqual(get("/panels"), page)
            self.assertEqual(page.count(b"<nav "), 1)
            for path in ("/app.js", "/gallery.js", "/common.js", "/panels.js", "/app.css", "/panels.css"):
                self.assertTrue(get(path))

    def test_thumbnail_burst_can_queue_before_the_server_accepts(self):
        image = self.lib.add(self.style, fixture(), "grid.png")
        server = self.enterContext(Server(self.lib, 0))
        server.timeout = 2
        clients = []
        for _ in range(12):
            client = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
            self.addCleanup(client.close)
            client.request("GET", "/api/thumb/" + image["id"])
            clients.append(client)
        for _ in clients:
            server.handle_request()
        for client in clients:
            response = client.getresponse()
            self.assertEqual(response.status, 200)
            self.assertTrue(response.read().startswith(b"\x89PNG"))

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
