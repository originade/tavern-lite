"""Tests for inline turn POV scene image storage, HUD payload, and UI tools."""

from __future__ import annotations

import base64
import tempfile
import unittest
from pathlib import Path

from tavern_lite import core, hud
from tavern_lite.scenarios import create_scenario
from tavern_lite.sessions import append_session_turn, create_session


# Minimal valid 1x1 transparent PNG bytes
_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)


class TestTurnPovImages(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self._tmp.name)
        self._orig_vault_fn = core._vault
        core._vault = lambda vault_path=None: self.vault
        hud._vault = lambda vault_path=None: self.vault
        create_scenario(slug="pov-test", title="POV Test", premise="Testing POV images", vault_path=str(self.vault))
        create_session(scenario="pov-test", title="Session 1", vault_path=str(self.vault))
        append_session_turn(scenario="pov-test", role="Opening", content="Patio sunlight.", vault_path=str(self.vault))
        self.sdir = self.vault / "scenarios" / "pov-test"

    def tearDown(self) -> None:
        core._vault = self._orig_vault_fn
        hud._vault = self._orig_vault_fn
        self._tmp.cleanup()

    def test_list_and_fetch_turn_image_and_dashboard_payload(self) -> None:
        scenes_dir = self.sdir / "assets" / "scenes"
        scenes_dir.mkdir(parents=True, exist_ok=True)
        img_path = scenes_dir / "session-01-t1.png"
        img_path.write_bytes(_TINY_PNG)
        # Unrelated session image should not leak into session-01
        (scenes_dir / "session-02-t1.png").write_bytes(_TINY_PNG)

        listed = hud._list_turn_images(self.sdir, "session-01")
        self.assertEqual(list(listed.keys()), ["1"])
        self.assertEqual(listed["1"]["file"], "session-01-t1.png")

        payload = hud._build_dashboard_payload(scenario="pov-test")
        turn_images = payload["active"]["turn_images"]
        self.assertIn("1", turn_images)
        self.assertEqual(turn_images["1"]["file"], "session-01-t1.png")

        res = hud.ui_get_turn_image(scenario="pov-test", file="session-01-t1.png")
        sc = res.structured_content
        self.assertTrue(sc["available"])
        self.assertTrue(sc["data_uri"].startswith("data:image/png;base64,"))

        # Path traversal must be rejected
        bad = hud.ui_get_turn_image(scenario="pov-test", file="../state.yaml")
        self.assertFalse(bad.structured_content["available"])

        # Delete removes the file cleanly
        del_res = hud.ui_delete_turn_image(scenario="pov-test", file="session-01-t1.png")
        self.assertTrue(del_res.structured_content["deleted"])
        self.assertFalse(img_path.exists())

    def test_install_visual_asset_cross_platform_and_extension_cleanup(self) -> None:
        src_jpg = self.vault / "generated_take.jpg"
        src_png = self.vault / "generated_take.png"
        src_jpg.write_bytes(_TINY_PNG)
        src_png.write_bytes(_TINY_PNG)

        # Install .jpg portrait, then overwrite slot with .png -> stale .jpg must be removed
        r1 = hud.install_visual_asset(
            scenario="pov-test",
            source_path=str(src_jpg),
            kind="portrait",
            target_slug="Marcus Cole",
            vault_path=str(self.vault),
        )
        self.assertEqual(r1["rel_path"], "assets/portraits/marcus-cole.jpg")
        self.assertTrue((self.sdir / "assets" / "portraits" / "marcus-cole.jpg").is_file())

        r2 = hud.install_visual_asset(
            scenario="pov-test",
            source_path=str(src_png),
            kind="portrait",
            target_slug="Marcus Cole",
            vault_path=str(self.vault),
        )
        self.assertEqual(r2["rel_path"], "assets/portraits/marcus-cole.png")
        self.assertFalse((self.sdir / "assets" / "portraits" / "marcus-cole.jpg").exists())
        self.assertTrue((self.sdir / "assets" / "portraits" / "marcus-cole.png").is_file())

        # Install inline turn scene illustration
        rs = hud.install_visual_asset(
            scenario="pov-test",
            source_path=str(src_jpg),
            kind="scene",
            turn=1,
            vault_path=str(self.vault),
        )
        self.assertEqual(rs["rel_path"], "assets/scenes/session-01-t1.jpg")
        listed = hud._list_turn_images(self.sdir, "session-01")
        self.assertEqual(listed["1"]["file"], "session-01-t1.jpg")

    def test_hud_html_includes_pov_snap_markers(self) -> None:
        html = (core.PLUGIN_ROOT / "ui" / "app.html").read_text(encoding="utf-8")
        self.assertIn("act-pov-snap", html)
        self.assertIn("ui_get_turn_image", html)
        self.assertIn("ui_delete_turn_image", html)
        self.assertIn("POV_SNAP:", html)
        self.assertIn("turn-cg-frame", html)


if __name__ == "__main__":
    unittest.main()
