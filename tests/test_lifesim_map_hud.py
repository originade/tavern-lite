from __future__ import annotations

import base64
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

from tavern_lite.core import _read_yaml, _vault  # noqa: E402
from tavern_lite.hud import (  # noqa: E402
    _build_dashboard_payload,
    ui_get_map_image,
    ui_load_dashboard,
    ui_travel_to,
    ui_update_features,
)
from tavern_lite.lorebook import upsert_entry  # noqa: E402
from tavern_lite.scenarios import create_scenario  # noqa: E402
from tavern_lite.sessions import (  # noqa: E402
    append_session_turn,
    create_session,
    prepare_turn_packet,
    read_warm_turn,
)
from tavern_lite.sim import (  # noqa: E402
    configure_lifesim,
    register_needs_travel_hook,
    set_npc_schedule,
    sim_dir,
    sim_map_path,
    upsert_location,
)
from tavern_lite.world import update_world_state  # noqa: E402

_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+X2dIAAAAASUVORK5CYII="
)
_TINY_SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><rect width="100" height="100" fill="#223"/></svg>'


class TestLifeSimMapHudAndTravel(unittest.TestCase):
    def setUp(self) -> None:
        register_needs_travel_hook()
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
            start_time="09:00",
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

    def _seed_world_and_cast(self) -> None:
        upsert_location(
            "oakwood",
            location_id="apartment",
            name="Apartment",
            district="Old Town",
            description="Third-floor walk-up above the bakery.",
            open_hours="24/7",
            pin={"x": 0.25, "y": 0.35},
            rooms=[
                {"id": "bedroom", "name": "Bedroom", "backdrop_slug": "apt-bedroom"},
                {"id": "kitchen", "name": "Kitchen", "backdrop_slug": "apt-kitchen"},
            ],
            vault_path=str(self.vault),
        )
        upsert_location(
            "oakwood",
            location_id="harbor-cafe",
            name="Harbor Cafe",
            district="Waterfront",
            description="Warm espresso and salt air.",
            travel_minutes=20,
            open_hours="07:00-18:00",
            backdrop_slug="harbor-cafe-day",
            pin={"x": 0.72, "y": 0.62},
            vault_path=str(self.vault),
        )
        upsert_location(
            "oakwood",
            location_id="night-bar",
            name="Lantern Bar",
            district="Waterfront",
            description="Dim brass lamps and vinyl records.",
            travel_minutes=15,
            open_hours="19:00-02:00",
            pin={"x": 0.80, "y": 0.45},
            vault_path=str(self.vault),
        )

        # PC card (should never appear in here_now)
        upsert_entry(
            "oakwood",
            category="cast",
            slug="alex",
            title="Alex",
            frontmatter={"type": "pc", "status": "active", "name": "Alex"},
            body="The player character.",
            vault_path=str(self.vault),
        )
        # Roommate in Kitchen (same venue, different room at 09:00)
        upsert_entry(
            "oakwood",
            category="cast",
            slug="maya-lin",
            title="Maya Lin",
            frontmatter={"type": "npc", "status": "active", "name": "Maya Lin"},
            body="Roommate and illustrator.",
            vault_path=str(self.vault),
        )
        set_npc_schedule(
            "oakwood",
            "maya-lin",
            schedule={
                "daily": [
                    {
                        "hours": "08:00-11:00",
                        "location": "apartment",
                        "room": "kitchen",
                        "activity": "Making coffee",
                        "visibility": "household",
                    }
                ]
            },
            vault_path=str(self.vault),
        )
        # Public barista at Harbor Cafe (visible offscreen via public_shift)
        upsert_entry(
            "oakwood",
            category="cast",
            slug="devon-hale",
            title="Devon Hale",
            frontmatter={"type": "npc", "status": "active", "name": "Devon Hale"},
            body="Morning barista.",
            vault_path=str(self.vault),
        )
        set_npc_schedule(
            "oakwood",
            "devon-hale",
            schedule={
                "daily": [
                    {
                        "hours": "07:00-15:00",
                        "location": "harbor-cafe",
                        "activity": "Working espresso bar",
                        "visibility": "public_shift",
                    }
                ]
            },
            vault_path=str(self.vault),
        )
        # Private NPC off-screen at Lantern Bar (hidden under Fog of War unless gm_reveal=True)
        upsert_entry(
            "oakwood",
            category="cast",
            slug="sloane-vance",
            title="Sloane Vance",
            frontmatter={"type": "npc", "status": "active", "name": "Sloane Vance"},
            body="Keeps quiet hours.",
            vault_path=str(self.vault),
        )
        set_npc_schedule(
            "oakwood",
            "sloane-vance",
            schedule={
                "daily": [
                    {
                        "hours": "07:00-15:00",
                        "location": "night-bar",
                        "activity": "Counting stock",
                        "visibility": "private",
                    }
                ]
            },
            vault_path=str(self.vault),
        )

    def test_dashboard_sim_gating_subtoggles_and_read_only_isolation(self) -> None:
        # 1. Disabled scenario: NO `sim` key in dashboard and ZERO sim/ files created
        create_scenario(
            slug="classic-rp",
            title="Classic RP",
            premise="No life-sim.",
            preset="living-world",
            vault_path=str(self.vault),
        )
        classic_dir = self.vault / "scenarios" / "classic-rp"
        self.assertFalse(sim_dir(classic_dir).exists())
        dash_classic = _build_dashboard_payload(scenario="classic-rp", vault_path=str(self.vault))
        self.assertNotIn("sim", dash_classic["active"])
        self.assertFalse(sim_dir(classic_dir).exists())

        # 2. Life-Sim enabled with no map.yaml yet: read-only, does NOT create sim/map.yaml
        self.assertFalse(sim_map_path(self.sdir).exists())
        dash_empty = _build_dashboard_payload(scenario="oakwood", vault_path=str(self.vault))
        self.assertIn("sim", dash_empty["active"])
        self.assertTrue(dash_empty["active"]["sim"]["enabled"])
        self.assertIn("map", dash_empty["active"]["sim"])
        self.assertIn("presence", dash_empty["active"]["sim"])
        self.assertFalse(dash_empty["active"]["sim"]["map"]["map_image_available"])
        self.assertFalse(sim_map_path(self.sdir).exists())

        # 3. Seed map & cast, verify map grouping, travel_minutes, open status, and sub-toggle gating
        self._seed_world_and_cast()
        dash = _build_dashboard_payload(scenario="oakwood", vault_path=str(self.vault))
        sim = dash["active"]["sim"]
        self.assertFalse(sim["gm_reveal"])

        m = sim["map"]
        self.assertEqual([g["district"] for g in m["districts_grouped"]], ["Old Town", "Waterfront"])
        self.assertEqual(m["current"]["location_id"], "apartment")
        self.assertEqual(m["current"]["room_id"], "bedroom")
        by_id = {loc["id"]: loc for loc in m["locations"]}
        self.assertTrue(by_id["apartment"]["is_current"])
        self.assertTrue(by_id["harbor-cafe"]["is_open"])
        self.assertEqual(by_id["harbor-cafe"]["effective_travel_minutes"], 20)
        self.assertFalse(by_id["night-bar"]["is_open"])  # 09:00 outside 19:00-02:00
        self.assertEqual(by_id["harbor-cafe"]["pin"], {"x": 0.72, "y": 0.62})

        # Sub-toggle map=False -> sim.map omitted, sim.presence kept
        upd_no_map = ui_update_features(scenario="oakwood", lifesim_config={"map": False}).structured_content
        self.assertIn("sim", upd_no_map)
        self.assertNotIn("map", upd_no_map["sim"])
        self.assertIn("presence", upd_no_map["sim"])

        dash_no_map = _build_dashboard_payload(scenario="oakwood", vault_path=str(self.vault))
        self.assertNotIn("map", dash_no_map["active"]["sim"])
        self.assertIn("presence", dash_no_map["active"]["sim"])

        # Sub-toggle schedules=False -> sim.presence omitted, sim.map restored
        upd_no_sched = ui_update_features(
            scenario="oakwood",
            lifesim_config={"map": True, "schedules": False},
        ).structured_content
        self.assertIn("map", upd_no_sched["sim"])
        self.assertNotIn("presence", upd_no_sched["sim"])

        # Turning lifesim completely off -> ui_update_features returns sim=None
        upd_off = ui_update_features(scenario="oakwood", preset="living-world").structured_content
        self.assertIsNone(upd_off["sim"])

    def test_gm_reveal_fog_of_war_toggle_in_dashboard(self) -> None:
        self._seed_world_and_cast()

        # Default gm_reveal=False: Maya (here_now) and Devon (public_shift) visible; Sloane (private offscreen) hidden
        res_fog = ui_load_dashboard(scenario="oakwood", gm_reveal=False).structured_content
        pres_fog = res_fog["active"]["sim"]["presence"]
        self.assertFalse(pres_fog["gm_reveal"])
        self.assertEqual(pres_fog["pc_location_id"], "apartment")
        self.assertEqual(pres_fog["pc_room_id"], "bedroom")
        self.assertEqual([n["slug"] for n in pres_fog["here_now"]], ["maya-lin"])
        self.assertEqual(pres_fog["here_now"][0]["rel_path"], "cast/maya-lin.md")
        self.assertFalse(pres_fog["here_now"][0]["same_room"])
        self.assertIn("harbor-cafe", pres_fog["by_location"])
        self.assertNotIn("night-bar", pres_fog["by_location"])
        self.assertEqual(pres_fog["hidden_count"], 1)

        # gm_reveal=True: Sloane revealed at night-bar and hidden_count drops to 0
        res_gm = ui_load_dashboard(scenario="oakwood", gm_reveal=True).structured_content
        pres_gm = res_gm["active"]["sim"]["presence"]
        self.assertTrue(res_gm["active"]["sim"]["gm_reveal"])
        self.assertTrue(pres_gm["gm_reveal"])
        self.assertIn("night-bar", pres_gm["by_location"])
        self.assertEqual([n["slug"] for n in pres_gm["by_location"]["night-bar"]["npcs"]], ["sloane-vance"])
        self.assertTrue(pres_gm["by_location"]["night-bar"]["npcs"][0]["fog_hidden"])
        self.assertEqual(pres_gm["hidden_count"], 0)

    def test_ui_travel_to_room_hop_major_venue_closed_force_and_present_cast_sync(self) -> None:
        self._seed_world_and_cast()
        # Add a cached backdrop for Harbor Cafe to verify backdrop_info refreshes on arrival
        bd_dir = self.sdir / "assets" / "backdrops"
        bd_dir.mkdir(parents=True, exist_ok=True)
        (bd_dir / "harbor-cafe-day.png").write_bytes(_TINY_PNG)

        # 1. Room hop: Apartment Bedroom -> Apartment Kitchen (Maya is in Kitchen -> synced to present_cast!)
        hop = ui_travel_to(scenario="oakwood", destination="apartment", room="kitchen").structured_content
        self.assertTrue(hop["ok"])
        self.assertEqual(hop["transition_type"], "room_hop")
        self.assertTrue(hop["stays_warm"])
        self.assertEqual(hop["minutes_elapsed"], 0)
        self.assertTrue(hop["present_cast_synced"])
        self.assertEqual(hop["state"]["present_cast"], ["maya-lin"])
        self.assertEqual(_read_yaml(self.sdir / "state.yaml")["present_cast"], ["maya-lin"])
        self.assertIn("/turn (oakwood)", hop["dispatch_prompt"])
        self.assertIn("Room hop", hop["dispatch_prompt"])
        self.assertIn("Warm continuation", hop["dispatch_prompt"])
        self.assertIn("Maya Lin", hop["dispatch_prompt"])

        # Room hop back to Bedroom (empty room -> present_cast synced to [])
        hop_back = ui_travel_to(scenario="oakwood", destination="apartment", room="bedroom").structured_content
        self.assertTrue(hop_back["ok"])
        self.assertEqual(hop_back["transition_type"], "room_hop")
        self.assertEqual(hop_back["state"]["present_cast"], [])
        self.assertEqual(hop_back["sim"]["map"]["current"]["room_id"], "bedroom")

        # 2. Major venue travel: Apartment -> Harbor Cafe (+20m -> 09:20, Devon present, backdrop resolved, needs ticked)
        trip = ui_travel_to(scenario="oakwood", destination="harbor-cafe").structured_content
        self.assertTrue(trip["ok"])
        self.assertEqual(trip["transition_type"], "major_venue")
        self.assertFalse(trip["stays_warm"])
        self.assertEqual(trip["minutes_elapsed"], 20)
        self.assertEqual(trip["state"]["time"], "09:20")
        self.assertEqual(trip["state"]["location_id"], "harbor-cafe")
        self.assertEqual(trip["state"]["present_cast"], ["devon-hale"])
        self.assertEqual(trip["sim"]["map"]["current"]["location_id"], "harbor-cafe")
        self.assertEqual([n["slug"] for n in trip["sim"]["presence"]["here_now"]], ["devon-hale"])
        self.assertTrue(trip["backdrop_info"]["available"])
        self.assertEqual(trip["backdrop_info"]["file"], "harbor-cafe-day.png")
        self.assertIn("needs", trip)
        self.assertIn("/turn (oakwood)", trip["dispatch_prompt"])
        self.assertIn("Scene transition", trip["dispatch_prompt"])
        self.assertIn("fresh scene arrival", trip["dispatch_prompt"])
        self.assertIn("Devon Hale", trip["dispatch_prompt"])

        # 3. Closed venue refusal (Lantern Bar opens at 19:00, currently 09:20)
        refused = ui_travel_to(scenario="oakwood", destination="night-bar", force=False).structured_content
        self.assertFalse(refused["ok"])
        self.assertEqual(refused["status"], "closed")
        self.assertTrue(refused["closed"])
        self.assertEqual(_read_yaml(self.sdir / "state.yaml")["location_id"], "harbor-cafe")

        # 4. Force override on closed venue (arrives at 09:35, Sloane is there, forced=True)
        forced = ui_travel_to(scenario="oakwood", destination="night-bar", force=True).structured_content
        self.assertTrue(forced["ok"])
        self.assertTrue(forced["forced"])
        self.assertEqual(forced["state"]["location_id"], "night-bar")
        self.assertEqual(forced["state"]["time"], "09:35")
        self.assertEqual(forced["state"]["present_cast"], ["sloane-vance"])
        self.assertIn("after hours", forced["dispatch_prompt"])

        # 5. With schedules disabled, present_cast is NOT touched by travel
        configure_lifesim("oakwood", schedules=False, vault_path=str(self.vault))
        update_world_state("oakwood", present_cast=["manual-npc"], vault_path=str(self.vault))
        no_sched = ui_travel_to(scenario="oakwood", destination="harbor-cafe").structured_content
        self.assertTrue(no_sched["ok"])
        self.assertFalse(no_sched["present_cast_synced"])
        self.assertEqual(no_sched["state"]["present_cast"], ["manual-npc"])
        self.assertNotIn("presence", no_sched["sim"])

    def test_ui_get_map_image_loading_and_security_boundaries(self) -> None:
        self._seed_world_and_cast()

        # No map_image configured -> available=False
        none_res = ui_get_map_image("oakwood").structured_content
        self.assertTrue(none_res["ok"])
        self.assertFalse(none_res["available"])

        # Valid PNG under assets/maps/
        maps_dir = self.sdir / "assets" / "maps"
        maps_dir.mkdir(parents=True, exist_ok=True)
        (maps_dir / "oakwood.png").write_bytes(_TINY_PNG)
        upsert_location("oakwood", location_id="apartment", map_image="assets/maps/oakwood.png", vault_path=str(self.vault))

        dash = _build_dashboard_payload(scenario="oakwood", vault_path=str(self.vault))
        self.assertTrue(dash["active"]["sim"]["map"]["map_image_available"])
        self.assertEqual(dash["active"]["sim"]["map"]["map_image_file"], "assets/maps/oakwood.png")

        png_res = ui_get_map_image("oakwood").structured_content
        self.assertTrue(png_res["available"])
        self.assertEqual(png_res["file"], "assets/maps/oakwood.png")
        self.assertTrue(png_res["data_uri"].startswith("data:image/png;base64,"))

        # Bare filename convenience lookup under assets/maps/
        upsert_location("oakwood", location_id="apartment", map_image="oakwood.png", vault_path=str(self.vault))
        bare_res = ui_get_map_image("oakwood").structured_content
        self.assertTrue(bare_res["available"])
        self.assertEqual(bare_res["file"], "assets/maps/oakwood.png")

        # Valid SVG under sim/
        (self.sdir / "sim" / "floorplan.svg").write_bytes(_TINY_SVG)
        upsert_location("oakwood", location_id="apartment", map_image="sim/floorplan.svg", vault_path=str(self.vault))
        svg_res = ui_get_map_image("oakwood").structured_content
        self.assertTrue(svg_res["available"])
        self.assertTrue(svg_res["data_uri"].startswith("data:image/svg+xml;base64,"))

        # Security: path traversal, absolute path, outside assets/sim, disallowed extension
        outside_img = self.vault / "outside.png"
        outside_img.write_bytes(_TINY_PNG)
        (self.sdir / "root-secret.png").write_bytes(_TINY_PNG)
        (self.sdir / "assets" / "notes.txt").write_text("not an image", encoding="utf-8")

        for unsafe_ref in (
            "../../outside.png",
            "assets/../../../outside.png",
            str(outside_img),
            "root-secret.png",
            "assets/notes.txt",
            "sim/map.yaml",
            "state.yaml",
        ):
            upsert_location("oakwood", location_id="apartment", map_image=unsafe_ref, vault_path=str(self.vault))
            bad = ui_get_map_image("oakwood").structured_content
            self.assertFalse(bad["available"], f"Unsafe map_image should be rejected: {unsafe_ref}")
            d_bad = _build_dashboard_payload(scenario="oakwood", vault_path=str(self.vault))
            self.assertFalse(d_bad["active"]["sim"]["map"]["map_image_available"], f"Dashboard should reject: {unsafe_ref}")

        # Map subtoggle disabled -> unavailable
        upsert_location("oakwood", location_id="apartment", map_image="sim/floorplan.svg", vault_path=str(self.vault))
        configure_lifesim("oakwood", map=False, vault_path=str(self.vault))
        dis = ui_get_map_image("oakwood").structured_content
        self.assertFalse(dis["available"])
        self.assertFalse(dis["enabled"])

    def test_sessions_presence_and_location_injection_and_disabled_isolation(self) -> None:
        self._seed_world_and_cast()
        create_session("oakwood", title="Morning Walk", vault_path=str(self.vault))
        append_session_turn("oakwood", "Opening", "Rain taps the bedroom glass.", vault_path=str(self.vault))

        # Cold packet includes concise sim.location + sim.here_now (without leaking private offscreen NPCs)
        pkt = prepare_turn_packet("oakwood", vault_path=str(self.vault))
        self.assertIn("sim", pkt)
        self.assertEqual(pkt["sim"]["location"]["location_id"], "apartment")
        self.assertEqual(pkt["sim"]["location"]["venue"], "Apartment")
        self.assertEqual(pkt["sim"]["location"]["room_id"], "bedroom")
        self.assertEqual(pkt["sim"]["location"]["room"], "Bedroom")
        self.assertEqual(pkt["sim"]["location"]["district"], "Old Town")
        self.assertTrue(pkt["sim"]["location"]["is_open"])
        self.assertEqual(len(pkt["sim"]["here_now"]), 1)
        self.assertEqual(pkt["sim"]["here_now"][0]["slug"], "maya-lin")
        self.assertEqual(pkt["sim"]["here_now"][0]["room"], "Kitchen")
        self.assertFalse(pkt["sim"]["here_now"][0]["same_room"])
        self.assertEqual(pkt["sim"]["here_now"][0]["activity"], "Making coffee")

        # Warm delta after traveling to Harbor Cafe reflects new location + Devon here_now
        ui_travel_to(scenario="oakwood", destination="harbor-cafe")
        append_session_turn("oakwood", "Player", "I push open the cafe door.", vault_path=str(self.vault))
        warm = read_warm_turn("oakwood", vault_path=str(self.vault))
        self.assertIn("sim", warm)
        self.assertEqual(warm["sim"]["location"]["location_id"], "harbor-cafe")
        self.assertEqual([n["slug"] for n in warm["sim"]["here_now"]], ["devon-hale"])
        self.assertTrue(warm["sim"]["here_now"][0]["same_room"])

        # Sub-toggle isolation: turn map & schedules off -> sim omitted from packets
        configure_lifesim("oakwood", map=False, schedules=False, vault_path=str(self.vault))
        pkt_sub_off = prepare_turn_packet("oakwood", vault_path=str(self.vault))
        self.assertNotIn("sim", pkt_sub_off)
        append_session_turn("oakwood", "Player", "I take a seat.", vault_path=str(self.vault))
        warm_sub_off = read_warm_turn("oakwood", vault_path=str(self.vault))
        self.assertNotIn("sim", warm_sub_off)

        # Disabled scenario: 100% unchanged, no `sim` key, zero `sim/` files created
        create_scenario(
            slug="classic-rp",
            title="Classic RP",
            premise="Traditional RP.",
            preset="living-world",
            vault_path=str(self.vault),
        )
        classic_dir = self.vault / "scenarios" / "classic-rp"
        create_session("classic-rp", title="Session 1", vault_path=str(self.vault))
        append_session_turn("classic-rp", "Player", "I look around the tavern.", vault_path=str(self.vault))
        pkt_classic = prepare_turn_packet("classic-rp", vault_path=str(self.vault))
        self.assertNotIn("sim", pkt_classic)
        append_session_turn("classic-rp", "Player", "I order ale.", vault_path=str(self.vault))
        warm_classic = read_warm_turn("classic-rp", vault_path=str(self.vault))
        self.assertNotIn("sim", warm_classic)
        self.assertFalse(sim_dir(classic_dir).exists())

    def test_ui_html_gating_snapshot_key_and_node_check(self) -> None:
        ui_html = (PLUGIN_ROOT / "ui" / "app.html").read_text(encoding="utf-8")

        # Required DOM elements & boundary placement (#hereNowStrip strictly above #needsStrip inside #sceneBanner)
        self.assertIn('<button class="tab-btn" id="tabMap" data-tab="map" style="display:none;">Map</button>', ui_html)
        self.assertIn('id="panelMap"', ui_html)
        self.assertIn('id="hereNowStrip"', ui_html)

        banner_html = ui_html.split('id="sceneBanner"')[1].split('id="worldEditor"')[0]
        self.assertIn('id="hereNowStrip"', banner_html)
        self.assertIn('id="needsStrip"', banner_html)
        self.assertLess(banner_html.index('id="hereNowStrip"'), banner_html.index('id="needsStrip"'))

        # Required UI tool wiring & controls
        self.assertIn("ui_get_map_image", ui_html)
        self.assertIn("ui_travel_to", ui_html)
        self.assertIn("gm_reveal", ui_html)
        self.assertIn("GM Peek", ui_html)
        self.assertIn("Force Travel", ui_html)
        self.assertIn("Go Here", ui_html)
        self.assertIn("ov.lifesim_config?.modules?.schedules !== false", ui_html)
        self.assertIn("ov.lifesim_config?.modules?.map !== false", ui_html)

        # computeSnapshotKey includes sim map, presence, and gm_reveal
        snap_fn = ui_html.split("function computeSnapshotKey")[1].split("function markAwaitingNarrator")[0]
        self.assertIn("simGmReveal", snap_fn)
        self.assertIn("simMap", snap_fn)
        self.assertIn("simPresence", snap_fn)

        # All <script> blocks pass node --check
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

    def test_fast_hook_import_isolation(self) -> None:
        env = dict(os.environ, TAVERN_HOOK_FAST_IMPORT="1")
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import sys, tavern_lite.sessions, tavern_lite.world; "
                    "assert 'tavern_lite.sim' not in sys.modules "
                    "and 'tavern_lite.sim.world_map' not in sys.modules "
                    "and 'tavern_lite.sim.schedules' not in sys.modules"
                ),
            ],
            cwd=str(PLUGIN_ROOT),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()
