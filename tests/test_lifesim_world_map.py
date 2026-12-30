from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

import server  # noqa: E402
from tavern_lite.core import _vault  # noqa: E402
from tavern_lite.scenarios import create_scenario  # noqa: E402
from tavern_lite.sim import (  # noqa: E402
    DEFAULT_ROOM_HOP_MINUTES,
    DEFAULT_TRAVEL_MINUTES,
    advance_world_clock,
    clear_travel_hooks,
    configure_lifesim,
    get_world_map,
    is_venue_open,
    list_travel_hooks,
    load_world_map,
    register_travel_hook,
    resolve_backdrop_slug,
    sim_dir,
    sim_map_path,
    travel_to,
    unregister_travel_hook,
    upsert_location,
)
from tavern_lite.world import get_world_state, update_world_state  # noqa: E402


class TestOpenHoursAndClockAndBackdrop(unittest.TestCase):
    def test_open_hours_daytime_and_always_open(self) -> None:
        self.assertTrue(is_venue_open({"open_hours": "24/7"}, "03:15"))
        self.assertTrue(is_venue_open({"open_hours": None}, "03:15"))
        self.assertTrue(is_venue_open({"id": "park", "name": "Park"}, "03:15"))
        self.assertTrue(is_venue_open("00:00-24:00", "23:59"))
        self.assertFalse(is_venue_open("closed", "12:00"))
        self.assertFalse(is_venue_open(False, "12:00"))

        cafe = {"id": "cafe", "open_hours": "07:00-22:00"}
        self.assertFalse(is_venue_open(cafe, "06:59"))
        self.assertTrue(is_venue_open(cafe, "07:00"))
        self.assertTrue(is_venue_open(cafe, "14:30"))
        self.assertTrue(is_venue_open(cafe, "21:59"))
        self.assertFalse(is_venue_open(cafe, "22:00"))
        self.assertFalse(is_venue_open(cafe, "23:30"))

        # 12-hour strings & PyYAML sexagesimal integer minutes (7*60 = 420)
        self.assertTrue(is_venue_open("7am-10pm", "7:00 AM"))
        self.assertFalse(is_venue_open("7am-10pm", "10:00 PM"))
        self.assertTrue(is_venue_open({"open": 420, "close": 1320}, "09:00"))

    def test_open_hours_overnight_and_split_shifts(self) -> None:
        bar = {"id": "velvet-lounge", "open_hours": "18:00-02:00"}
        self.assertFalse(is_venue_open(bar, "17:59"))
        self.assertTrue(is_venue_open(bar, "18:00"))
        self.assertTrue(is_venue_open(bar, "23:45"))
        self.assertTrue(is_venue_open(bar, "00:00"))
        self.assertTrue(is_venue_open(bar, "01:59"))
        self.assertFalse(is_venue_open(bar, "02:00"))
        self.assertFalse(is_venue_open(bar, "12:00"))

        bistro = {"open_hours": "08:00-14:00, 17:00-22:00"}
        self.assertTrue(is_venue_open(bistro, "10:00"))
        self.assertFalse(is_venue_open(bistro, "15:30"))
        self.assertTrue(is_venue_open(bistro, "19:00"))

    def test_open_hours_structured_and_per_day_overnight_spillover(self) -> None:
        office = {"open_hours": {"open": "09:00", "close": "17:00", "days": ["weekdays"]}}
        self.assertTrue(is_venue_open(office, "10:00", "Wednesday"))
        self.assertFalse(is_venue_open(office, "10:00", "Saturday"))

        club = {
            "open_hours": {
                "friday": "20:00-03:00",
                "saturday": {"open": "20:00", "close": "03:00"},
                "sunday": "closed",
                "default": "closed",
            }
        }
        # Friday 01:30 -> Thursday was closed, no spillover
        self.assertFalse(is_venue_open(club, "01:30", "Friday"))
        # Friday 22:00 -> open
        self.assertTrue(is_venue_open(club, "22:00", "Friday"))
        # Saturday 01:30 -> spillover from Friday's 20:00-03:00 shift
        self.assertTrue(is_venue_open(club, "01:30", "Saturday"))
        # Sunday 01:30 -> spillover from Saturday's 20:00-03:00 shift
        self.assertTrue(is_venue_open(club, "01:30", "Sunday"))
        # Sunday 03:00 -> closed
        self.assertFalse(is_venue_open(club, "03:00", "Sunday"))
        # Sunday 22:00 -> closed
        self.assertFalse(is_venue_open(club, "22:00", "Sunday"))

    def test_backdrop_resolution_precedence(self) -> None:
        venue_with_bd = {"id": "apartment", "name": "Apartment", "backdrop_slug": "apt-cozy"}
        venue_no_bd = {"id": "apartment", "name": "Apartment", "backdrop_slug": None}
        room_with_bd = {"id": "bedroom", "name": "Bedroom", "backdrop_slug": "sunset-bedroom"}
        room_no_bd = {"id": "bedroom", "name": "Bedroom", "backdrop_slug": None}

        # 1. Room backdrop wins
        self.assertEqual(resolve_backdrop_slug(venue_with_bd, room_with_bd), "sunset-bedroom")
        # 2. Fallback to venue backdrop when room has none
        self.assertEqual(resolve_backdrop_slug(venue_with_bd, room_no_bd), "apt-cozy")
        # 3. Fallback to venue-room slug when neither has backdrop_slug
        self.assertEqual(resolve_backdrop_slug(venue_no_bd, room_no_bd), "apartment-bedroom")
        # Avoid double prefix if room id already begins with venue id
        prefixed_room = {"id": "apartment-kitchen", "name": "Kitchen"}
        self.assertEqual(resolve_backdrop_slug(venue_no_bd, prefixed_room), "apartment-kitchen")
        # 4. Venue only, no backdrop -> venue slug
        self.assertEqual(resolve_backdrop_slug(venue_no_bd), "apartment")

    def test_advance_world_clock_midnight_and_year_rollover(self) -> None:
        # Normal intraday
        r1 = advance_world_clock("2026-10-13", "Tuesday", "09:15", 20)
        self.assertEqual(r1["date"], "2026-10-13")
        self.assertEqual(r1["day_of_week"], "Tuesday")
        self.assertEqual(r1["time"], "09:35")
        self.assertFalse(r1["crossed_midnight"])
        self.assertEqual(r1["days_elapsed"], 0)

        # Midnight crossing
        r2 = advance_world_clock("2026-10-13", "Tuesday", "23:50", 25)
        self.assertEqual(r2["date"], "2026-10-14")
        self.assertEqual(r2["day_of_week"], "Wednesday")
        self.assertEqual(r2["time"], "00:15")
        self.assertTrue(r2["crossed_midnight"])
        self.assertEqual(r2["days_elapsed"], 1)

        # Year-end boundary crossing
        r3 = advance_world_clock("2026-12-31", "Thursday", "23:45", 30)
        self.assertEqual(r3["date"], "2027-01-01")
        self.assertEqual(r3["day_of_week"], "Friday")
        self.assertEqual(r3["time"], "00:15")
        self.assertEqual(r3["days_elapsed"], 1)

        # Exact midnight
        r4 = advance_world_clock("2026-10-13", "Tuesday", "23:45", 15)
        self.assertEqual(r4["date"], "2026-10-14")
        self.assertEqual(r4["day_of_week"], "Wednesday")
        self.assertEqual(r4["time"], "00:00")
        self.assertEqual(r4["days_elapsed"], 1)


class TestWorldMapAndTravelEngine(unittest.TestCase):
    def setUp(self) -> None:
        clear_travel_hooks()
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
            location="Apartment",
            vault_path=str(self.vault),
        )
        self.sdir = self.vault / "scenarios" / "oakwood"

    def tearDown(self) -> None:
        clear_travel_hooks()
        if self._prev_env is None:
            os.environ.pop("TAVERN_VAULT_PATH", None)
        else:
            os.environ["TAVERN_VAULT_PATH"] = self._prev_env
        self._tmp.cleanup()

    def _seed_town_map(self) -> None:
        upsert_location(
            "oakwood",
            location_id="apartment",
            name="Apartment",
            district="Harbor Heights",
            description="Third-floor walk-up overlooking the marina.",
            travel_minutes=10,
            open_hours="24/7",
            backdrop_slug="harbor-apt",
            pin={"x": 0.25, "y": 0.4},
            tags=["home", "residential"],
            map_image="assets/maps/oakwood-town.png",
            rooms=[
                {
                    "id": "bedroom",
                    "name": "Bedroom",
                    "description": "Unmade queen bed and morning light.",
                    "backdrop_slug": "apt-bedroom-morning",
                    "pin": {"x": 0.24, "y": 0.39},
                    "tags": ["private", "sleep"],
                },
                {
                    "id": "kitchen",
                    "name": "Kitchen",
                    "description": "Compact galley kitchen with a drip coffeemaker.",
                    "tags": ["food"],
                },
                {
                    "id": "living-room",
                    "name": "Living Room",
                    "description": "Worn couch facing the balcony.",
                },
            ],
            vault_path=str(self.vault),
        )
        upsert_location(
            "oakwood",
            name="Corner Cafe",
            district="Downtown",
            description="Warm espresso bar and bakery.",
            travel_minutes=12,
            open_hours="07:00-22:00",
            backdrop_slug="corner-cafe",
            pin={"x": 0.55, "y": 0.62},
            tags=["coffee", "food"],
            vault_path=str(self.vault),
        )
        upsert_location(
            "oakwood",
            name="Velvet Lounge",
            district="Old Pier",
            description="Dimly lit late-night cocktail bar.",
            travel_minutes=20,
            open_hours="18:00-02:00",
            pin={"x": 0.82, "y": 0.78},
            tags=["bar", "nightlife"],
            vault_path=str(self.vault),
        )

    def test_upsert_location_create_update_merge_and_validation(self) -> None:
        self._seed_town_map()
        mpath = sim_map_path(self.sdir)
        self.assertTrue(mpath.exists())

        # Partial update preserves untouched fields and merges rooms
        upd = upsert_location(
            "oakwood",
            location_id="apartment",
            description="Updated apartment description.",
            rooms=[
                {"id": "kitchen", "backdrop_slug": "apt-kitchen-warm"},
                {"id": "balcony", "name": "Balcony", "tags": ["outdoors"]},
            ],
            vault_path=str(self.vault),
        )
        self.assertEqual(upd["action"], "updated")
        apt = upd["location"]
        self.assertEqual(apt["name"], "Apartment")
        self.assertEqual(apt["district"], "Harbor Heights")
        self.assertEqual(apt["description"], "Updated apartment description.")
        self.assertEqual(apt["pin"], {"x": 0.25, "y": 0.4})
        room_ids = [r["id"] for r in apt["rooms"]]
        self.assertEqual(room_ids, ["bedroom", "kitchen", "living-room", "balcony"])
        kitchen = next(r for r in apt["rooms"] if r["id"] == "kitchen")
        self.assertEqual(kitchen["backdrop_slug"], "apt-kitchen-warm")
        self.assertEqual(kitchen["description"], "Compact galley kitchen with a drip coffeemaker.")

        # Replace rooms when merge_rooms=False
        rep = upsert_location(
            "oakwood",
            location_id="apartment",
            rooms=[{"id": "studio", "name": "Main Studio"}],
            merge_rooms=False,
            vault_path=str(self.vault),
        )
        self.assertEqual([r["id"] for r in rep["location"]["rooms"]], ["studio"])

        # Validation errors
        with self.assertRaises(ValueError):
            upsert_location("oakwood", name="Bad Pin", pin={"x": 1.5, "y": 0.5}, vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            upsert_location("oakwood", name="Bad Pin 2", pin={"x": -0.1, "y": 0.5}, vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            upsert_location("oakwood", name="Bad Time", travel_minutes=-5, vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            upsert_location("oakwood", name="Bad Hours", open_hours="99:00-25:00", vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            upsert_location("oakwood", vault_path=str(self.vault))

    def test_get_world_map_read_only_and_open_status(self) -> None:
        # Before any upsert, get_world_map must NOT create sim/map.yaml
        mpath = sim_map_path(self.sdir)
        self.assertFalse(mpath.exists())
        empty = get_world_map("oakwood", vault_path=str(self.vault))
        self.assertTrue(empty["enabled"])
        self.assertFalse(empty["exists"])
        self.assertIsNone(empty["map_path"])
        self.assertEqual(empty["locations"], [])
        self.assertFalse(mpath.exists())

        self._seed_town_map()
        wm = get_world_map("oakwood", include_open_status=True, vault_path=str(self.vault))
        self.assertTrue(wm["exists"])
        self.assertEqual(wm["map_image"], "assets/maps/oakwood-town.png")
        self.assertEqual(wm["districts"], ["Harbor Heights", "Downtown", "Old Pier"])
        self.assertEqual(wm["current"]["location_id"], "apartment")
        self.assertTrue(wm["current"]["mapped"])

        by_id = {loc["id"]: loc for loc in wm["locations"]}
        self.assertTrue(by_id["apartment"]["is_open"])
        self.assertTrue(by_id["apartment"]["is_current"])
        self.assertTrue(by_id["corner-cafe"]["is_open"])  # 09:00 within 07:00-22:00
        self.assertFalse(by_id["velvet-lounge"]["is_open"])  # 09:00 outside 18:00-02:00

        # Room backdrop resolution annotated
        apt_rooms = {r["id"]: r for r in by_id["apartment"]["rooms"]}
        self.assertEqual(apt_rooms["bedroom"]["backdrop_slug_resolved"], "apt-bedroom-morning")
        self.assertEqual(apt_rooms["kitchen"]["backdrop_slug_resolved"], "harbor-apt")

    def test_room_hop_vs_major_venue_travel(self) -> None:
        self._seed_town_map()

        # Starting at Apartment (09:00): hop into Bedroom -> room_hop, 0 minutes, stays_warm=True
        hop1 = travel_to("oakwood", "apartment", room="bedroom", vault_path=str(self.vault))
        self.assertTrue(hop1["ok"])
        self.assertEqual(hop1["transition_type"], "room_hop")
        self.assertTrue(hop1["stays_warm"])
        self.assertEqual(hop1["minutes_elapsed"], DEFAULT_ROOM_HOP_MINUTES)
        self.assertEqual(hop1["clock"]["time"], "09:00")
        self.assertEqual(hop1["location"], "Apartment — Bedroom")
        self.assertEqual(hop1["location_id"], "apartment")
        self.assertEqual(hop1["room"], "Bedroom")
        self.assertEqual(hop1["room_id"], "bedroom")
        self.assertEqual(hop1["backdrop_slug"], "apt-bedroom-morning")

        # Shorthand room hop inside same venue ("kitchen")
        hop2 = travel_to("oakwood", "kitchen", vault_path=str(self.vault))
        self.assertTrue(hop2["ok"])
        self.assertEqual(hop2["transition_type"], "room_hop")
        self.assertEqual(hop2["minutes_elapsed"], 0)
        self.assertEqual(hop2["location"], "Apartment — Kitchen")
        self.assertEqual(hop2["room_id"], "kitchen")
        self.assertEqual(hop2["backdrop_slug"], "harbor-apt")  # fallback to venue backdrop_slug

        # Major venue travel to Corner Cafe -> advances 12 minutes
        trip = travel_to("oakwood", "corner-cafe", vault_path=str(self.vault))
        self.assertTrue(trip["ok"])
        self.assertEqual(trip["transition_type"], "major_venue")
        self.assertFalse(trip["stays_warm"])
        self.assertEqual(trip["minutes_elapsed"], 12)
        self.assertEqual(trip["clock"]["time"], "09:12")
        self.assertEqual(trip["location"], "Corner Cafe")
        self.assertEqual(trip["location_id"], "corner-cafe")
        self.assertIsNone(trip["room"])
        self.assertIsNone(trip["room_id"])
        self.assertEqual(trip["backdrop_slug"], "corner-cafe")

        # Verify state.yaml persisted cleanly
        st = get_world_state("oakwood", vault_path=str(self.vault))
        self.assertEqual(st["time"], "09:12")
        self.assertEqual(st["location"], "Corner Cafe")
        self.assertEqual(st["location_id"], "corner-cafe")
        self.assertIsNone(st["room_id"])

        # Compound destination shorthand ("apartment/living-room") from Corner Cafe -> major_venue
        back = travel_to("oakwood", "apartment/living-room", vault_path=str(self.vault))
        self.assertTrue(back["ok"])
        self.assertEqual(back["transition_type"], "major_venue")
        self.assertEqual(back["minutes_elapsed"], 10)
        self.assertEqual(back["clock"]["time"], "09:22")
        self.assertEqual(back["location"], "Apartment — Living Room")
        self.assertEqual(back["room_id"], "living-room")

        # Override minutes works on both room_hop and major_venue
        ov = travel_to("oakwood", "bedroom", minutes_override=5, vault_path=str(self.vault))
        self.assertEqual(ov["transition_type"], "room_hop")
        self.assertEqual(ov["minutes_elapsed"], 5)
        self.assertEqual(ov["clock"]["time"], "09:27")

    def test_closed_venue_refusal_and_force_override(self) -> None:
        self._seed_town_map()
        seen_events: list[dict] = []
        register_travel_hook(lambda ev: seen_events.append(ev))

        # At 09:00, Velvet Lounge (18:00-02:00) is closed
        refused = travel_to("oakwood", "velvet-lounge", vault_path=str(self.vault))
        self.assertFalse(refused["ok"])
        self.assertEqual(refused["status"], "closed")
        self.assertTrue(refused["closed"])
        self.assertFalse(refused["forced"])
        self.assertEqual(refused["minutes_elapsed"], 0)
        self.assertEqual(len(seen_events), 0)

        # state.yaml must remain unchanged
        st = get_world_state("oakwood", vault_path=str(self.vault))
        self.assertEqual(st["time"], "09:00")
        self.assertEqual(st["location"], "Apartment")

        # With force=True, travel succeeds and invokes hooks
        forced = travel_to("oakwood", "velvet-lounge", force=True, vault_path=str(self.vault))
        self.assertTrue(forced["ok"])
        self.assertEqual(forced["status"], "arrived")
        self.assertTrue(forced["closed"])
        self.assertTrue(forced["forced"])
        self.assertEqual(forced["minutes_elapsed"], 20)
        self.assertEqual(forced["clock"]["time"], "09:20")
        self.assertEqual(forced["backdrop_slug"], "velvet-lounge")
        self.assertEqual(len(seen_events), 1)
        self.assertTrue(seen_events[0]["forced"])

    def test_midnight_rollover_during_travel(self) -> None:
        self._seed_town_map()
        update_world_state(
            "oakwood",
            date="2026-10-13",
            day_of_week="Tuesday",
            time="23:50",
            vault_path=str(self.vault),
        )

        # Velvet Lounge is open at 23:50 (18:00-02:00); 20 min travel rolls past midnight
        res = travel_to("oakwood", "velvet-lounge", vault_path=str(self.vault))
        self.assertTrue(res["ok"])
        self.assertTrue(res["crossed_midnight"])
        self.assertEqual(res["days_elapsed"], 1)
        self.assertEqual(res["clock"]["date"], "2026-10-14")
        self.assertEqual(res["clock"]["day_of_week"], "Wednesday")
        self.assertEqual(res["clock"]["time"], "00:10")

        st = get_world_state("oakwood", vault_path=str(self.vault))
        self.assertEqual(st["date"], "2026-10-14")
        self.assertEqual(st["day_of_week"], "Wednesday")
        self.assertEqual(st["time"], "00:10")

    def test_travel_hooks_registry_and_error_isolation(self) -> None:
        self._seed_town_map()
        log: list[str] = []

        @register_travel_hook
        def needs_tick(event: dict) -> dict:
            log.append(f"needs:{event['transition_type']}:{event['minutes_elapsed']}")
            return {"energy_delta": -event["minutes_elapsed"]}

        def broken_hook(event: dict) -> None:
            raise RuntimeError("simulated hook failure")

        def economy_tick(event: dict) -> dict:
            log.append(f"econ:{event['to_venue_id']}")
            return {"transit_fee": 2}

        # Idempotent registration
        register_travel_hook(needs_tick)
        register_travel_hook(broken_hook)
        register_travel_hook(economy_tick)
        self.assertEqual(len(list_travel_hooks()), 3)

        with self.assertRaises(TypeError):
            register_travel_hook("not-callable")  # type: ignore[arg-type]

        res = travel_to("oakwood", "corner-cafe", vault_path=str(self.vault))
        self.assertTrue(res["ok"])
        self.assertEqual(log, ["needs:major_venue:12", "econ:corner-cafe"])
        self.assertEqual(len(res["hook_results"]), 2)
        self.assertEqual(res["hook_results"][0]["hook"], "needs_tick")
        self.assertEqual(res["hook_results"][0]["result"], {"energy_delta": -12})
        self.assertEqual(len(res["hook_errors"]), 1)
        self.assertEqual(res["hook_errors"][0]["hook"], "broken_hook")
        self.assertIn("simulated hook failure", res["hook_errors"][0]["error"])

        # Unregister works
        self.assertTrue(unregister_travel_hook(broken_hook))
        self.assertFalse(unregister_travel_hook(broken_hook))
        self.assertEqual(len(list_travel_hooks()), 2)

    def test_hand_authored_venues_alias_and_default_travel_minutes(self) -> None:
        # Hand-authored map.yaml using `venues` mapping + custom extra keys
        mpath = sim_map_path(self.sdir)
        mpath.parent.mkdir(parents=True, exist_ok=True)
        mpath.write_text(
            yaml.safe_dump(
                {
                    "version": 1,
                    "default_travel_minutes": 18,
                    "custom_meta": {"author": "gm"},
                    "venues": {
                        "library": {
                            "name": "Public Library",
                            "district": "Civic",
                            "open_hours": "08:00-20:00",
                            "rooms": ["reading-room", "archives"],
                        }
                    },
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )
        loaded = load_world_map(self.sdir)
        self.assertEqual(loaded["default_travel_minutes"], 18)
        self.assertEqual(loaded["custom_meta"], {"author": "gm"})
        self.assertEqual(loaded["locations"][0]["id"], "library")
        self.assertEqual([r["id"] for r in loaded["locations"][0]["rooms"]], ["reading-room", "archives"])

        res = travel_to("oakwood", "library", room="archives", vault_path=str(self.vault))
        self.assertTrue(res["ok"])
        self.assertEqual(res["minutes_elapsed"], 18)
        self.assertEqual(res["backdrop_slug"], "library-archives")

    def test_edge_cases_unknown_dest_ambiguous_room_stale_id_and_room_hours(self) -> None:
        self._seed_town_map()
        # Add a second venue with a room also named "kitchen" plus a VIP room with its own hours
        upsert_location(
            "oakwood",
            location_id="corner-cafe",
            rooms=[
                {"id": "kitchen", "name": "Kitchen"},
                {"id": "vip-loft", "name": "VIP Loft", "open_hours": "18:00-22:00"},
            ],
            vault_path=str(self.vault),
        )

        # Unknown destination and unknown room
        with self.assertRaises(ValueError):
            travel_to("oakwood", "nonexistent-spot", vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            travel_to("oakwood", "apartment", room="secret-vault", vault_path=str(self.vault))

        # Manual update_world_state moves player to an unmapped location -> stale location_id is ignored
        travel_to("oakwood", "apartment", room="bedroom", vault_path=str(self.vault))
        update_world_state("oakwood", location="Misty Pier", vault_path=str(self.vault))
        wm = get_world_map("oakwood", vault_path=str(self.vault))
        self.assertFalse(wm["current"]["mapped"])

        # From unmapped location, "kitchen" is ambiguous across apartment & corner-cafe
        with self.assertRaises(ValueError):
            travel_to("oakwood", "kitchen", vault_path=str(self.vault))

        # Entering Corner Cafe at 09:00 succeeds, then hopping to VIP Loft (18:00-22:00) is refused
        enter = travel_to("oakwood", "corner-cafe", vault_path=str(self.vault))
        self.assertTrue(enter["ok"])
        self.assertEqual(enter["transition_type"], "major_venue")
        vip_closed = travel_to("oakwood", "vip-loft", vault_path=str(self.vault))
        self.assertFalse(vip_closed["ok"])
        self.assertEqual(vip_closed["status"], "closed")

        # After venue closes (23:00), hopping to kitchen while ALREADY inside Corner Cafe still works
        update_world_state("oakwood", time="23:00", vault_path=str(self.vault))
        after_hours_hop = travel_to("oakwood", "kitchen", vault_path=str(self.vault))
        self.assertTrue(after_hours_hop["ok"])
        self.assertEqual(after_hours_hop["transition_type"], "room_hop")
        self.assertEqual(after_hours_hop["location_id"], "corner-cafe")
        self.assertEqual(after_hours_hop["room_id"], "kitchen")

    def test_disabled_lifesim_and_disabled_map_subtoggle_isolation(self) -> None:
        # 1. Scenario with lifesim completely disabled
        create_scenario(
            slug="classic-rp",
            title="Classic RP",
            premise="No life-sim here.",
            preset="living-world",
            vault_path=str(self.vault),
        )
        classic_dir = self.vault / "scenarios" / "classic-rp"
        self.assertFalse(sim_dir(classic_dir).exists())

        wm = get_world_map("classic-rp", vault_path=str(self.vault))
        self.assertFalse(wm["enabled"])
        self.assertFalse(wm["lifesim_enabled"])
        self.assertEqual(wm["locations"], [])
        self.assertFalse(sim_dir(classic_dir).exists())

        with self.assertRaises(ValueError):
            upsert_location("classic-rp", name="Cafe", vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            travel_to("classic-rp", "cafe", vault_path=str(self.vault))
        self.assertFalse(sim_dir(classic_dir).exists())

        # 2. Scenario with lifesim enabled, but `map` sub-toggle disabled
        configure_lifesim("oakwood", map=False, vault_path=str(self.vault))
        wm_off = get_world_map("oakwood", vault_path=str(self.vault))
        self.assertFalse(wm_off["enabled"])
        self.assertTrue(wm_off["lifesim_enabled"])
        self.assertFalse(sim_map_path(self.sdir).exists())

        with self.assertRaises(ValueError):
            upsert_location("oakwood", name="Park", vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            travel_to("oakwood", "park", vault_path=str(self.vault))
        self.assertFalse(sim_map_path(self.sdir).exists())

    def test_server_reexports_and_fast_hook_import_isolation(self) -> None:
        self.assertTrue(callable(server.upsert_location))
        self.assertTrue(callable(server.get_world_map))
        self.assertTrue(callable(server.travel_to))
        self.assertEqual(DEFAULT_TRAVEL_MINUTES, 15)

        env = dict(os.environ, TAVERN_HOOK_FAST_IMPORT="1")
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys, tavern_lite.sessions; assert 'tavern_lite.sim' not in sys.modules and 'tavern_lite.sim.world_map' not in sys.modules",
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
