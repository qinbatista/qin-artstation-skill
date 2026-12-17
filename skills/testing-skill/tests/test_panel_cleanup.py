"""Verify permanent panel deletion against a disposable library."""
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import station
from artstation import exchange, generation, layers, panels, toolkit
from artstation.library import Library, ROOT
from artstation.panel_cleanup import delete_panel
from artstation.server import Server
from test_panels import Renderer
from test_station import fixture, running


class PanelCleanupTests(unittest.TestCase):
    def setUp(self):
        cache = Path(os.environ.get("CODEX_PROJECT_CACHE_ROOT", ROOT / "Cache"))
        cache.mkdir(exist_ok=True, parents=True)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="temp-delete-", dir=cache)))
        self.lib = Library(self.root)
        self.key = panels.add(self.lib, fixture(), "同名.png")["id"]

    def confirm(self, key):
        row = next(p for p in panels.listing(self.lib) if p["id"] == key)
        return dict(confirm=True, sourceSha256=row["sha"], revision=row["revision"], state=row["state"])

    def render(self):
        panels.process(self.lib, self.key, panels.claim(self.lib, self.key), Renderer())
        return panels.get(self.lib, self.key, paths=True)

    def test_http_removes_one_panel_including_removed_layers_handoff_and_private_archives(self):
        other = panels.add(self.lib, fixture(), "同名.png")["id"]
        panel = self.render()
        stamp = dict(sourceSha256=panel["sha"], revision=0)
        added = layers.add_png(self.lib, panel, stamp, "extra", fixture("blue"))
        layers.save(self.lib, panels.get(self.lib, self.key), dict(stamp, revision=1, remove=added["id"]))
        handoff = toolkit.handoff(self.lib, self.key)
        paths = [Path(panel["path"]), Path(handoff["path"]), self.lib.roots["panels"] / self.key,
                 self.lib.roots["splits"] / self.key, Path(exchange.collection(self.lib, [self.key])["path"])]
        for _ in range(2):
            args = station.parser().parse_args(["--cache", str(self.root), "panel-export", self.key])
            paths.append(Path(station.main(args)["path"]))
        self.assertTrue(all(p.exists() for p in paths))
        shared = Path(exchange.collection(self.lib, [self.key, other])["path"])
        unrelated = shared.with_name(self.key + "-123456abcdef.zip")
        unrelated.write_bytes(b"unrelated")
        body = self.confirm(self.key)
        with running(Server(self.lib, 0)) as port:
            http = HTTPConnection("127.0.0.1", port, timeout=5)
            self.addCleanup(http.close)

            def post(data, status, headers=None):
                http.request("POST", "/api/deletepanel/" + self.key, json.dumps(data),
                             {"X-Studio": "1"} if headers is None else headers)
                response = http.getresponse()
                result = json.loads(response.read())
                self.assertEqual(response.status, status, result)
                return result

            post(body, 403, {})
            for bad in ({}, dict(body, confirm=1), dict(body, revision=0), dict(body, state="draft"),
                        dict(body, sourceSha256="0"*64), dict(body, path=str(shared))):
                post(bad, 400)
            self.assertTrue(all(p.exists() for p in paths))
            self.assertEqual(post(body, 200), {"id": self.key})
            post(body, 400)
        self.assertFalse(any(p.exists() for p in paths))
        self.assertFalse(list(self.root.rglob(".delete-*")))
        self.assertEqual(unrelated.read_bytes(), b"unrelated")
        exchange.verify(shared)
        reopened = Library(self.root)
        self.assertEqual([p["id"] for p in panels.listing(reopened)], [other])
        self.assertEqual(panels.source_bytes(reopened, panels.get(reopened, other)), fixture())
        with reopened.connect() as db:
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_preserves_gallery_bytes_and_job_and_allows_a_new_split(self):
        style = self.lib.create("style", "")["id"]
        ref = self.lib.add(style, fixture(), "a.png")
        job = generation.prepare(self.lib, style, "paint")
        output = generation.finish(self.lib, job, fixture("blue"), "out.png")
        before = generation.history(self.lib, job)
        for item in (ref, output):
            key = panels.from_image(self.lib, item["id"])["id"]
            data = self.lib.read(item)
            delete_panel(self.lib, key, self.confirm(key))
            self.assertEqual(self.lib.read(item), data)
            self.assertNotEqual(panels.from_image(self.lib, item["id"])["id"], key)
        self.assertEqual(generation.history(self.lib, job), before)

    def test_late_preview_and_exports_cannot_recreate_deleted_panel_files(self):
        self.render()
        raw = toolkit.photoshop(self.lib, self.key)
        key = panels.add(self.lib, raw, "document.psd")["id"]
        panel = panels.get(self.lib, key, paths=True)
        channels = {p["layerId"]: p for p in panel["parts"]}
        delete_panel(self.lib, key, self.confirm(key))
        with self.assertRaises(LookupError):
            layers.restore_channels(self.lib, panel, raw, channels)
        self.assertFalse(Path(panel["path"]).exists())
        self.assertFalse((self.lib.roots["splits"] / key).exists())

        ready = toolkit.resources(self.lib, self.key)
        delete_panel(self.lib, self.key, self.confirm(self.key))
        with patch.object(toolkit, "resources", return_value=ready):
            with self.assertRaises(LookupError):
                toolkit.handoff(self.lib, self.key)
            args = station.parser().parse_args(["--cache", str(self.root), "panel-export", self.key])
            with self.assertRaises(LookupError):
                station.main(args)
        self.assertFalse(list(self.lib.roots["splits"].iterdir()))

    def test_cannot_publish_a_plan_after_its_source_panel_disappeared(self):
        part = self.render()["parts"][0]
        other = panels.add(self.lib, fixture("blue"), "second.png")["id"]
        panel = panels.get(self.lib, other)
        link = dict(Renderer().analyze(None, None)[0], assetId=part["id"], assetSha256=part["sha"])
        rows = panels._plan_rows(self.lib, panel, [link])
        delete_panel(self.lib, self.key, self.confirm(self.key))
        with self.assertRaisesRegex(ValueError, "共享素材"):
            panels._publish_layout(self.lib, panel, {}, rows)
        self.assertEqual(panels.get(self.lib, other), panel)

    def test_shared_native_survives_commit_failure_and_nested_layout_restore(self):
        panel = self.render()
        base, button, _ = Renderer().analyze(None, None)
        keys = [panels.add(self.lib, fixture(color), "同名.png")["id"] for color in ("blue", "orange")]
        for key in keys:
            stamp = dict(sourceSha256=panels.get(self.lib, key)["sha"])
            for i, spec in enumerate((base, button, button)):
                part = panel["parts"][int(i > 0)]
                link = dict(spec, assetId=part["id"], assetSha256=part["sha"])
                panels.rebuild(self.lib, key, dict(stamp, revision=i, parts=[link]))
        original = Path(panel["parts"][1]["path"])
        with self.lib.connect(True) as db:
            db.execute("CREATE TABLE fail (id TEXT REFERENCES ui_panels DEFERRABLE INITIALLY DEFERRED)")
            db.execute("CREATE TRIGGER abort AFTER DELETE ON ui_panels BEGIN INSERT INTO fail VALUES (old.id); END")
        with self.assertRaises(sqlite3.IntegrityError):
            delete_panel(self.lib, self.key, self.confirm(self.key))
        self.assertEqual(panels.get(self.lib, self.key, paths=True), panel)
        self.assertEqual(original.read_bytes(), Renderer().assets[1])
        self.assertFalse(list(self.root.rglob(".delete-*")))
        with self.lib.connect(True) as db:
            db.execute("DROP TRIGGER abort")
        delete_panel(self.lib, self.key, self.confirm(self.key))
        self.assertFalse(original.parent.exists())
        for key in keys:
            for rev in (3, 2, 1):
                current = panels.get(self.lib, key, paths=True)
                self.assertTrue(current["parts"][0]["available"])
                data = panels.asset_bytes(self.lib, current["parts"][0]["id"])
                self.assertEqual(data, Renderer().assets[int(rev > 1)])
                if rev > 1:
                    panels.rebuild(self.lib, key, dict(sourceSha256=current["sha"], revision=current["revision"], restore=True))
            delete_panel(self.lib, key, self.confirm(key))
        self.assertFalse(list(self.root.rglob("*.png")))

    def test_rejects_running_changed_and_linked_sources_but_allows_missing_files(self):
        request = self.confirm(self.key)
        token = panels.claim(self.lib, self.key)
        with self.assertRaisesRegex(ValueError, "正在拆图"):
            delete_panel(self.lib, self.key, request)
        panels.pause(self.lib, self.key)
        panels.process(self.lib, self.key, token, Renderer())
        with self.assertRaisesRegex(ValueError, "更新"):
            delete_panel(self.lib, self.key, request)
        request = self.confirm(self.key)
        path = Path(panels.get(self.lib, self.key, paths=True)["path"])
        path.write_bytes(fixture("blue"))
        with self.assertRaisesRegex(ValueError, "改变"):
            delete_panel(self.lib, self.key, request)
        other = self.root / "other.png"
        path.rename(other)
        path.symlink_to(other)
        with self.assertRaises(ValueError):
            delete_panel(self.lib, self.key, request)
        path.unlink()
        delete_panel(self.lib, self.key, request)
        self.assertEqual(other.read_bytes(), fixture("blue"))
        self.assertEqual(panels.listing(self.lib), [])
