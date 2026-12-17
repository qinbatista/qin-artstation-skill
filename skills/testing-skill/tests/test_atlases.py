"""Full-state planning and local, content-addressed PSD handoff."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

import station
from artstation import atlas_split, atlases, panels
from artstation.library import Library, ROOT
from test_panels import Renderer
from test_station import fixture


def add(library, name, color):
    return panels.add(library, fixture(color), name + ".png")["id"]


def bind(library, key, **edits):
    with library.connect() as db:
        expected = atlases.group(db, key)
    return atlases.change(library, key, dict(expected=expected, **edits))


def state(key, popup=False):
    shell = dict(name="弹窗", role="panel", family="dialog", x=0, y=1, w=63, h=27, description="frame")
    button = dict(name="确认", role="button", family="ok", x=17 if popup else 1, y=16, w=28, h=12, description="ok")
    return dict(id=key, scope="popup" if popup else "screen",
                parts=[shell, button] if popup else [button, dict(button, name="返回", x=35)])


class AtlasTests(unittest.TestCase):
    def setUp(self):
        cache = Path(os.environ.get("CODEX_PROJECT_CACHE_ROOT", ROOT / "Cache"))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="temp-atlas-", dir=cache)))
        self.lib = Library(self.root)
        self.a = add(self.lib, "主界面", "red")
        self.b = add(self.lib, "弹窗", "blue")
        self.group = bind(self.lib, self.a, add=[self.b], scope="popup")
        self.render = Renderer()
        self.render.execute = Mock(return_value=dict(states=[state(self.a), state(self.b, True)]))
        self.render.generate = Mock(side_effect=lambda data, panel, part: self.render.assets[part["role"] == "button"])

    def command(self, *args):
        return station.main(station.parser().parse_args(["--cache", str(self.root), *args]))

    def test_joint_plan_deduplicates_before_generation_and_replays_each_psd(self):
        overview = atlas_split.run(self.lib, self.b, self.render)
        self.render.execute.assert_called_once()
        call = self.render.execute.call_args
        self.assertEqual(call.args[0], fixture("red"))
        self.assertEqual(call.kwargs["additional"], [(fixture("blue"), "png")])
        self.assertEqual(self.render.generate.call_count, 2)
        self.assertEqual(overview["materialCount"], 2)
        self.assertEqual([item["bounds"][0] for item in overview["materials"][0]["uses"]], [1, 35, 17])
        self.assertEqual(self.command("panel-atlas", self.a), overview)
        self.assertEqual(self.command("panel-atlas", overview["id"]), overview)
        archive = self.command("atlas-pack", overview["id"])
        result = self.command("panel-replay", archive["path"])
        self.assertEqual((result["materials"], result["instances"]), (2, 4))
        self.assertTrue(all(member["psdBytesIdentical"] for member in result["replay"]))
        self.command("panel-atlas", self.b, "--detach")
        self.assertEqual(atlases.describe(self.lib, self.b)["materialCount"], 2)
        self.assertTrue(all("atlas" not in p for p in panels.listing(self.lib)))

    def test_new_state_uses_known_asset_without_another_render(self):
        item = atlas_split.run(self.lib, self.a, self.render)["materials"][0]
        c = add(self.lib, "变化", "pink")
        self.command("panel-atlas", self.a, c)
        extra = state(c)
        extra["parts"] = [dict(extra["parts"][0], family="existing:" + item["id"])]
        self.render.execute.return_value = dict(states=[extra])
        result = atlas_split.run(self.lib, c, self.render)
        self.assertEqual(self.render.generate.call_count, 2)
        self.assertEqual(len(result["materials"][0]["uses"]), 4)

    def test_plan_is_checked_as_a_whole(self):
        recipe = atlas_split.plan(self.lib, self.a, self.render)
        panel = recipe["states"][1]["parts"][0]
        for override in (dict(role="background"), dict(family="existing:missing"), dict(family="ok")):
            original = panel.copy()
            panel.update(override)
            with self.assertRaises(ValueError):
                atlas_split.run(self.lib, self.a, self.render, recipe)
            panel.update(original)
        bind(self.lib, self.b, scope="screen")
        with self.assertRaisesRegex(ValueError, "已改变"):
            atlas_split.run(self.lib, self.a, self.render, recipe)
        with self.assertRaisesRegex(ValueError, "变化"):
            atlases.change(self.lib, self.b, dict(expected=self.group, detach=True))
        with self.assertRaisesRegex(ValueError, "atlas-run"):
            panels.claim(self.lib, self.a)
        self.render.generate.assert_not_called()

    def test_resume_keeps_completed_native(self):
        self.render.generate.side_effect = [self.render.assets[1], ValueError("offline"), self.render.assets[0]]
        with self.assertRaisesRegex(ValueError, "offline"):
            atlas_split.run(self.lib, self.a, self.render, workers=1)
        result = atlas_split.run(self.lib, self.b, self.render, workers=1, resume=True)
        self.assertEqual(self.render.generate.call_count, 3)
        self.assertEqual(result["materialCount"], 2)
        self.render.execute.assert_called_once()

    def test_deleting_first_member_keeps_shared_pixels_and_surviving_panel(self):
        from artstation.panel_cleanup import delete_panel
        atlas_split.run(self.lib, self.a, self.render)
        owner = panels.get(self.lib, self.a)
        delete_panel(self.lib, self.a, dict(confirm=True, state="ready", sourceSha256=owner["sha"], revision=owner["revision"]))
        remaining = panels.get(self.lib, self.b)
        self.assertEqual(panels.asset_bytes(self.lib, remaining["parts"][1]["id"]), self.render.assets[1])
        self.assertEqual(atlases.describe(self.lib, self.b)["materialCount"], 2)
        self.assertNotIn("atlas", panels.listing(self.lib)[0])
