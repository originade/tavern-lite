from __future__ import annotations

import base64
import math
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

import server  # noqa: E402
from tavern_lite.core import _vault  # noqa: E402
from tavern_lite.hud import (  # noqa: E402
    _build_dashboard_payload,
    ui_get_map_image,
    ui_quick_add_map_entry,
    ui_update_map_pins,
)
from tavern_lite.scenarios import create_scenario  # noqa: E402
from tavern_lite.sim import (  # noqa: E402
    configure_lifesim,
    load_world_map,
    sim_dir,
    sim_map_path,
    update_map_pins,
    upsert_location,
)

_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+X2dIAAAAASUVORK5CYII="
)
_TINY_SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><rect width="100" height="100" fill="#182132"/></svg>'


class TestLifeSimVisualMapAndPinEditor(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self._tmp.name) / "vault"
        self._prev_env = os.environ.get("TAVERN_VAULT_PATH")
        os.environ["TAVERN_VAULT_PATH"] = str(self.vault)
        _vault()

        create_scenario(
            slug="oakwood",
            title="Oakwood",
            premise="A grounded coastal town.",
            preset="life-sim",
            start_date="2026-10-13",
            day_of_week="Tuesday",
            start_time="10:00",
            location="Apartment — Bedroom",
            vault_path=str(self.vault),
        )
        self.sdir = self.vault / "scenarios" / "oakwood"

    def tearDown(self) -> None:
        if self._prev_env is None:
            os.environ.pop("TAVERN_VAULT_PATH", None)
        else:
            os.environ["TAVERN_VAULT_PATH"] = self._prev_env
        self._tmp.cleanup()

    def _seed_venues(self) -> None:
        upsert_location(
            "oakwood",
            location_id="apartment",
            name="Apartment",
            district="Old Town",
            description="Third-floor walk-up above the bakery.",
            open_hours="24/7",
            pin={"x": 0.25, "y": 0.35},
            local_map_image="assets/maps/venues/apartment.png",
            rooms=[
                {
                    "id": "bedroom",
                    "name": "Bedroom",
                    "pin": {"x": 0.28, "y": 0.42},
                    "rect": {"x": 0.1, "y": 0.15, "w": 0.35, "h": 0.4},
                },
                {
                    "id": "kitchen",
                    "name": "Kitchen",
                    "pin": {"x": 0.7, "y": 0.45},
                    "rect": {"x": 0.5, "y": 0.15, "w": 0.4, "h": 0.4},
                },
            ],
            vault_path=str(self.vault),
        )
        upsert_location(
            "oakwood",
            location_id="harbor-cafe",
            name="Harbor Cafe",
            district="Waterfront",
            description="Warm espresso and salt air.",
            travel_minutes=15,
            open_hours="07:00-18:00",
            pin={"x": 0.72, "y": 0.62},
            vault_path=str(self.vault),
        )

    def test_local_map_image_and_room_pin_rect_normalization_and_preservation(self) -> None:
        self._seed_venues()
        wm = load_world_map(self.sdir)
        apt = next(loc for loc in wm["locations"] if loc["id"] == "apartment")
        self.assertEqual(apt["local_map_image"], "assets/maps/venues/apartment.png")
        bed = next(r for r in apt["rooms"] if r["id"] == "bedroom")
        self.assertEqual(bed["pin"], {"x": 0.28, "y": 0.42})
        self.assertEqual(bed["rect"], {"x": 0.1, "y": 0.15, "w": 0.35, "h": 0.4})

        # Partial update preserves local_map_image and room rect/pin unless explicitly changed
        upd = upsert_location(
            "oakwood",
            location_id="apartment",
            description="Sunny third-floor flat.",
            rooms=[
                {"id": "bedroom", "description": "Queen bed by the window."},
                {
                    "id": "balcony",
                    "name": "Balcony",
                    # Out-of-bounds rect clamps safely into [0, 1]
                    "rect": {"x": 0.85, "y": -0.2, "w": 0.4, "h": 1.3},
                },
            ],
            vault_path=str(self.vault),
        )
        apt2 = upd["location"]
        self.assertEqual(apt2["local_map_image"], "assets/maps/venues/apartment.png")
        bed2 = next(r for r in apt2["rooms"] if r["id"] == "bedroom")
        self.assertEqual(bed2["pin"], {"x": 0.28, "y": 0.42})
        self.assertEqual(bed2["rect"], {"x": 0.1, "y": 0.15, "w": 0.35, "h": 0.4})
        self.assertEqual(bed2["description"], "Queen bed by the window.")

        bal = next(r for r in apt2["rooms"] if r["id"] == "balcony")
        self.assertAlmostEqual(bal["rect"]["x"], 0.85)
        self.assertAlmostEqual(bal["rect"]["y"], 0.0)
        self.assertAlmostEqual(bal["rect"]["w"], 0.15)
        self.assertAlmostEqual(bal["rect"]["h"], 1.0)

        # Invalid rect inputs (NaN, non-positive w/h, bool) rejected cleanly
        for bad_rect in (
            {"x": float("nan"), "y": 0.1, "w": 0.2, "h": 0.2},
            {"x": 0.1, "y": 0.1, "w": 0.0, "h": 0.2},
            {"x": 0.1, "y": 0.1, "w": 0.2, "h": -0.1},
            {"x": True, "y": 0.1, "w": 0.2, "h": 0.2},
        ):
            with self.assertRaises(ValueError):
                upsert_location(
                    "oakwood",
                    location_id="apartment",
                    rooms=[{"id": "bad", "name": "Bad", "rect": bad_rect}],
                    vault_path=str(self.vault),
                )

    def test_ui_get_map_image_world_local_auto_discovery_and_traversal_rejection(self) -> None:
        self._seed_venues()

        # Auto-discover assets/maps/world.png when map_image is unset
        maps_dir = self.sdir / "assets" / "maps"
        venues_dir = maps_dir / "venues"
        venues_dir.mkdir(parents=True, exist_ok=True)
        (maps_dir / "world.png").write_bytes(_TINY_PNG)
        (venues_dir / "apartment.png").write_bytes(_TINY_PNG)
        (venues_dir / "harbor-cafe.svg").write_bytes(_TINY_SVG)

        dash = _build_dashboard_payload(scenario="oakwood", vault_path=str(self.vault))
        smap = dash["active"]["sim"]["map"]
        self.assertTrue(smap["map_image_available"])
        self.assertEqual(smap["map_image_file"], "assets/maps/world.png")
        self.assertIsInstance(smap["map_image_mtime"], int)

        by_id = {loc["id"]: loc for loc in smap["locations"]}
        self.assertTrue(by_id["apartment"]["local_map_image_available"])
        self.assertEqual(by_id["apartment"]["local_map_image_file"], "assets/maps/venues/apartment.png")
        self.assertIsInstance(by_id["apartment"]["local_map_image_mtime"], int)
        # Harbor Cafe had no explicit local_map_image -> auto-discovered via assets/maps/venues/<venue_id>.svg
        self.assertTrue(by_id["harbor-cafe"]["local_map_image_available"])
        self.assertEqual(by_id["harbor-cafe"]["local_map_image_file"], "assets/maps/venues/harbor-cafe.svg")

        # Backward-compatible overworld fetch (venue_id omitted)
        world_res = ui_get_map_image("oakwood").structured_content
        self.assertTrue(world_res["ok"])
        self.assertTrue(world_res["available"])
        self.assertEqual(world_res["file"], "assets/maps/world.png")
        self.assertTrue(world_res["data_uri"].startswith("data:image/png;base64,"))

        # Per-venue local floorplan fetch
        apt_res = ui_get_map_image("oakwood", venue_id="apartment").structured_content
        self.assertTrue(apt_res["available"])
        self.assertEqual(apt_res["venue_id"], "apartment")
        self.assertEqual(apt_res["file"], "assets/maps/venues/apartment.png")
        self.assertTrue(apt_res["data_uri"].startswith("data:image/png;base64,"))

        cafe_res = ui_get_map_image("oakwood", venue_id="harbor-cafe").structured_content
        self.assertTrue(cafe_res["available"])
        self.assertEqual(cafe_res["venue_id"], "harbor-cafe")
        self.assertTrue(cafe_res["data_uri"].startswith("data:image/svg+xml;base64,"))

        # Path traversal rejection on both venue_id and explicit local_map_image
        outside = self.vault / "secret.png"
        outside.write_bytes(_TINY_PNG)
        for bad_vid in ("../../secret", "../world", "venues/apartment", "unknown-venue", "bad\\slash"):
            bad_res = ui_get_map_image("oakwood", venue_id=bad_vid).structured_content
            self.assertFalse(bad_res["available"], f"Should reject venue_id={bad_vid!r}")

        for unsafe_local in ("../../secret.png", str(outside), "state.yaml", "assets/../../../secret.png"):
            upsert_location(
                "oakwood",
                location_id="apartment",
                local_map_image=unsafe_local,
                vault_path=str(self.vault),
            )
            bad_loc = ui_get_map_image("oakwood", venue_id="apartment").structured_content
            self.assertFalse(bad_loc["available"], f"Should reject local_map_image={unsafe_local!r}")
            dash_bad = _build_dashboard_payload(scenario="oakwood", vault_path=str(self.vault))
            apt_bad = next(l for l in dash_bad["active"]["sim"]["map"]["locations"] if l["id"] == "apartment")
            self.assertFalse(apt_bad["local_map_image_available"])

    def test_update_map_pins_valid_saves_and_atomic_validation(self) -> None:
        self._seed_venues()

        # Valid venue pin save via HUD tool
        v_res = ui_update_map_pins(
            scenario="oakwood",
            venue_pins={"apartment": {"x": 0.41234, "y": 0.58766}},
        ).structured_content
        self.assertTrue(v_res["ok"])
        self.assertEqual(v_res["updated_venues"], ["apartment"])
        apt_loc = next(l for l in v_res["sim"]["map"]["locations"] if l["id"] == "apartment")
        self.assertEqual(apt_loc["pin"], {"x": 0.4123, "y": 0.5877})

        # Valid room pin save via HUD tool
        r_res = ui_update_map_pins(
            scenario="oakwood",
            venue_id="apartment",
            room_pins={"bedroom": {"x": 0.33, "y": 0.66}, "kitchen": {"x": 0.77, "y": 0.22}},
        ).structured_content
        self.assertTrue(r_res["ok"])
        self.assertEqual(r_res["venue_id"], "apartment")
        self.assertEqual(sorted(r_res["updated_rooms"]), ["bedroom", "kitchen"])
        apt_after = next(l for l in r_res["sim"]["map"]["locations"] if l["id"] == "apartment")
        rooms_by_id = {r["id"]: r for r in apt_after["rooms"]}
        self.assertEqual(rooms_by_id["bedroom"]["pin"], {"x": 0.33, "y": 0.66})
        self.assertEqual(rooms_by_id["kitchen"]["pin"], {"x": 0.77, "y": 0.22})

        # Atomic validation: invalid second entry must not mutate first entry
        with self.assertRaises(ValueError):
            update_map_pins(
                self.sdir,
                venue_pins={
                    "apartment": {"x": 0.99, "y": 0.99},
                    "harbor-cafe": {"x": 1.25, "y": 0.5},
                },
            )
        # Ensure apartment pin was NOT modified by failed batch
        wm_check = load_world_map(self.sdir)
        apt_unchanged = next(l for l in wm_check["locations"] if l["id"] == "apartment")
        self.assertEqual(apt_unchanged["pin"], {"x": 0.4123, "y": 0.5877})

        # Reject NaN, Inf, negative, unknown venue, unknown room, missing venue_id
        for bad_kwargs in (
            {"venue_pins": {"apartment": {"x": math.nan, "y": 0.5}}},
            {"venue_pins": {"apartment": {"x": math.inf, "y": 0.5}}},
            {"venue_pins": {"apartment": {"x": -0.01, "y": 0.5}}},
            {"venue_pins": {"no-such-venue": {"x": 0.5, "y": 0.5}}},
            {"room_pins": {"bedroom": {"x": 0.5, "y": 0.5}}},
            {"venue_id": "no-such-venue", "room_pins": {"bedroom": {"x": 0.5, "y": 0.5}}},
            {"venue_id": "apartment", "room_pins": {"no-such-room": {"x": 0.5, "y": 0.5}}},
            {"venue_id": "apartment", "room_pins": {"bedroom": {"x": 0.5, "y": 1.5}}},
        ):
            with self.assertRaises(ValueError):
                update_map_pins(self.sdir, **bad_kwargs)

    def test_ui_quick_add_map_entry_venue_and_room(self) -> None:
        self._seed_venues()

        # Quick-add a new venue at clicked (x, y)
        v_add = ui_quick_add_map_entry(
            scenario="oakwood",
            name="Corner Bookshop",
            district="Old Town",
            pin_x=0.44,
            pin_y=0.29,
            open_hours="09:00-20:00",
            description="Used paperbacks and cedar shelves.",
        ).structured_content
        self.assertTrue(v_add["ok"])
        self.assertEqual(v_add["kind"], "venue")
        self.assertEqual(v_add["location"]["id"], "corner-bookshop")
        self.assertEqual(v_add["location"]["pin"], {"x": 0.44, "y": 0.29})
        self.assertEqual(v_add["location"]["district"], "Old Town")
        self.assertTrue(any(l["id"] == "corner-bookshop" for l in v_add["sim"]["map"]["locations"]))

        # Quick-add a new room inside an existing venue
        r_add = ui_quick_add_map_entry(
            scenario="oakwood",
            name="Reading Nook",
            venue_id="corner-bookshop",
            pin_x=0.62,
            pin_y=0.38,
            description="Armchair beside the bay window.",
        ).structured_content
        self.assertTrue(r_add["ok"])
        self.assertEqual(r_add["kind"], "room")
        self.assertEqual(r_add["venue_id"], "corner-bookshop")
        self.assertEqual(r_add["room"]["id"], "reading-nook")
        self.assertEqual(r_add["room"]["pin"], {"x": 0.62, "y": 0.38})
        shop = next(l for l in r_add["sim"]["map"]["locations"] if l["id"] == "corner-bookshop")
        self.assertEqual([r["id"] for r in shop["rooms"]], ["reading-nook"])

        # Validation errors
        with self.assertRaises(ValueError):
            ui_quick_add_map_entry(scenario="oakwood", name="   ")
        with self.assertRaises(ValueError):
            ui_quick_add_map_entry(scenario="oakwood", name="Bad Coords", pin_x=0.5)
        with self.assertRaises(ValueError):
            ui_quick_add_map_entry(scenario="oakwood", name="Bad Range", pin_x=1.4, pin_y=0.2)
        with self.assertRaises(ValueError):
            ui_quick_add_map_entry(scenario="oakwood", name="Ghost Room", venue_id="missing-venue")

    def test_read_only_isolation_and_fast_hook_import(self) -> None:
        # 1. Non-Life-Sim scenario: strictly zero sim/ files created and map editor tools rejected
        create_scenario(
            slug="classic-rp",
            title="Classic RP",
            premise="Traditional non-Life-Sim scenario.",
            preset="living-world",
            vault_path=str(self.vault),
        )
        classic_dir = self.vault / "scenarios" / "classic-rp"
        self.assertFalse(sim_dir(classic_dir).exists())
        dash_classic = _build_dashboard_payload(scenario="classic-rp", vault_path=str(self.vault))
        self.assertNotIn("sim", dash_classic["active"])
        self.assertFalse(sim_dir(classic_dir).exists())
        with self.assertRaises(ValueError):
            ui_quick_add_map_entry(scenario="classic-rp", name="Inn", pin_x=0.5, pin_y=0.5)
        self.assertFalse(sim_dir(classic_dir).exists())

        # 2. Life-Sim scenario with map=False: read-only, map tools disabled
        configure_lifesim("oakwood", map=False, vault_path=str(self.vault))
        self.assertFalse(sim_map_path(self.sdir).exists())
        dash_no_map = _build_dashboard_payload(scenario="oakwood", vault_path=str(self.vault))
        self.assertNotIn("map", dash_no_map["active"]["sim"])
        self.assertFalse(sim_map_path(self.sdir).exists())
        img_disabled = ui_get_map_image("oakwood", venue_id="apartment").structured_content
        self.assertFalse(img_disabled["enabled"])
        self.assertFalse(img_disabled["available"])
        with self.assertRaises(ValueError):
            ui_update_map_pins(scenario="oakwood", venue_pins={"apartment": {"x": 0.2, "y": 0.3}})

        # 3. Server re-export & TAVERN_HOOK_FAST_IMPORT=1 isolation
        self.assertTrue(callable(server.update_map_pins))
        env = dict(os.environ, TAVERN_HOOK_FAST_IMPORT="1")
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import sys, tavern_lite.sessions, tavern_lite.world; "
                    "assert 'tavern_lite.sim' not in sys.modules "
                    "and 'tavern_lite.sim.world_map' not in sys.modules"
                ),
            ],
            cwd=str(PLUGIN_ROOT),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_ui_html_compact_hud_two_tier_map_docs_and_node_check(self) -> None:
        ui_html = (PLUGIN_ROOT / "ui" / "app.html").read_text(encoding="utf-8")

        # Compact 2-row solid HUD & clean .header-tabs for sibling merge
        self.assertIn('class="header-tabs drawer-triggers"', ui_html)
        self.assertIn('id="tabStory"', ui_html)
        self.assertIn('id="btnSceneMenu"', ui_html)
        self.assertIn('id="sceneMenuPopover"', ui_html)
        self.assertIn("--solid-bg:", ui_html)
        self.assertIn("--solid-card:", ui_html)

        # 2-tier visual map, SVG blueprint, pin-drop editor, and art prompt triggers
        for marker in (
            "ui_update_map_pins",
            "ui_quick_add_map_entry",
            "venue_id",
            "Local Map",
            "City Map",
            "Edit Pins",
            "Done Pins",
            "renderLocalBlueprintSvg",
            "renderCityFallbackSvg",
            "getMapTimeOfDayTheme",
            "map-inspector",
            "map-quickadd-pop",
            "map-list-drawer",
            "mapZoomCtl",
            "btnMapZoomIn",
            "btnMapZoomOut",
            "btnMapZoomFit",
            "applyMapCamera",
            "zoomMapCameraAt",
        ):
            self.assertIn(marker, ui_html, f"Missing expected UI marker: {marker}")

        # Verify docs/skills updated with modular Life-Sim guide & cross-platform visual installer
        lifesim_doc = (PLUGIN_ROOT / "docs" / "life-sim.md").read_text(encoding="utf-8")
        portrait_skill = (PLUGIN_ROOT / "skills" / "portrait" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("Edit Pins", lifesim_doc)
        self.assertIn("✨ City Map", lifesim_doc)
        self.assertIn("✨ Local Map", lifesim_doc)
        self.assertIn("install_visual_asset", portrait_skill)
        self.assertIn("city_map", portrait_skill)
        self.assertIn("local_map", portrait_skill)
        self.assertNotIn("sips -s format png", portrait_skill)

        # Verify JS syntax of every <script> block via node --check
        scripts = re.findall(r"<script[^>]*>(.*?)</script>", ui_html, flags=re.S)
        self.assertGreaterEqual(len(scripts), 1)
        for idx, code in enumerate(scripts):
            with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tmp_js:
                tmp_js.write(code)
                js_path = Path(tmp_js.name)
            try:
                proc = subprocess.run(
                    ["node", "--check", str(js_path)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, f"Script #{idx} failed node --check: {proc.stderr}")
            finally:
                js_path.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
