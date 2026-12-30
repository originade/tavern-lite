from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date as date_cls, datetime
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

import server  # noqa: E402
from tavern_lite.core import _split_frontmatter, _vault  # noqa: E402
from tavern_lite.lorebook import upsert_entry  # noqa: E402
from tavern_lite.scenarios import create_scenario  # noqa: E402
from tavern_lite.sim import (  # noqa: E402
    DEFAULT_OVERRIDE_VISIBILITY,
    DEFAULT_SCHEDULE_VISIBILITY,
    configure_lifesim,
    evaluate_presence_snapshot,
    get_presence_snapshot,
    is_override_active,
    normalize_schedule,
    parse_override_until,
    resolve_npc_location,
    select_weighted_option,
    set_npc_schedule,
    set_schedule_override,
    sim_dir,
    sim_map_path,
    travel_to,
    upsert_location,
)
from tavern_lite.world import update_world_state  # noqa: E402


class TestPureScheduleResolvers(unittest.TestCase):
    def test_weekday_weekend_per_day_and_daily_precedence(self) -> None:
        fm = {
            "type": "npc",
            "name": "Maya Lin",
            "schedule": {
                "default_visibility": "private",
                "daily": [
                    {"hours": "22:00-07:00", "location": "maya-home", "room": "bedroom", "activity": "Sleeping"},
                ],
                "weekday": [
                    {
                        "start": "09:00",
                        "end": "17:00",
                        "location": "harbor-books",
                        "activity": "Working the counter",
                        "visibility": "public_shift",
                    },
                ],
                "friday": [
                    {
                        "hours": "18:00-23:00",
                        "location": "velvet-lounge",
                        "activity": "Friday jazz night",
                        "visibility": "public_shift",
                    },
                ],
                "weekend": [
                    {
                        "hours": "10:00-14:00",
                        "location": "corner-cafe",
                        "activity": "Weekend reading",
                        "visibility": "private",
                    },
                ],
            },
        }

        # Tuesday 10:00 -> weekday shift
        tue_work = resolve_npc_location(fm, scenario_slug="oakwood", npc_slug="maya-lin", current_date="2026-10-13", current_time="10:00")
        self.assertEqual(tue_work["location_id"], "harbor-books")
        self.assertEqual(tue_work["visibility"], "public_shift")
        self.assertEqual(tue_work["source"], "schedule")
        self.assertEqual(tue_work["block_hours"], "09:00-17:00")

        # Friday 10:00 -> falls through Friday evening-only override to weekday shift
        fri_work = resolve_npc_location(fm, scenario_slug="oakwood", npc_slug="maya-lin", current_date="2026-10-16", current_time="10:00")
        self.assertEqual(fri_work["location_id"], "harbor-books")

        # Friday 22:30 -> exact Friday block beats daily 22:00-07:00 sleep
        fri_night = resolve_npc_location(fm, scenario_slug="oakwood", npc_slug="maya-lin", current_date="2026-10-16", current_time="22:30")
        self.assertEqual(fri_night["location_id"], "velvet-lounge")
        self.assertEqual(fri_night["activity"], "Friday jazz night")

        # Saturday 11:00 -> weekend block
        sat_noon = resolve_npc_location(fm, scenario_slug="oakwood", npc_slug="maya-lin", current_date="2026-10-17", current_time="11:00")
        self.assertEqual(sat_noon["location_id"], "corner-cafe")
        self.assertEqual(sat_noon["visibility"], "private")

        # Saturday 03:00 -> post-midnight spillover from daily 22:00-07:00 sleep
        sat_early = resolve_npc_location(fm, scenario_slug="oakwood", npc_slug="maya-lin", current_date="2026-10-17", current_time="03:00")
        self.assertEqual(sat_early["location_id"], "maya-home")
        self.assertEqual(sat_early["room_id"], "bedroom")

        # Boundary: exact end of 09:00-17:00 is exclusive -> 17:00 is unscheduled gap
        tue_gap = resolve_npc_location(fm, scenario_slug="oakwood", npc_slug="maya-lin", current_date="2026-10-13", current_time="17:00")
        self.assertIsNone(tue_gap["location_id"])
        self.assertEqual(tue_gap["source"], "unscheduled")

    def test_overnight_blocks_spillover_and_day_boundaries(self) -> None:
        fm = {
            "type": "npc",
            "name": "Devon Cole",
            "schedule": {
                "friday": [
                    {
                        "hours": "21:00-03:00",
                        "location": "velvet-lounge",
                        "activity": "Bartending late shift",
                        "visibility": "public_shift",
                    }
                ],
                "saturday": [
                    {
                        "hours": "12:00-18:00",
                        "location": "apartment",
                        "room": "bedroom",
                        "activity": "Recovering",
                        "visibility": "household",
                    }
                ],
                "default_location": "apartment",
                "default_room": "living-room",
            },
        }

        # Friday 01:30 -> Thursday had no overnight shift, so default_location applies
        fri_0130 = resolve_npc_location(fm, current_date="2026-10-16", current_time="01:30")
        self.assertEqual(fri_0130["location_id"], "apartment")
        self.assertEqual(fri_0130["room_id"], "living-room")
        self.assertEqual(fri_0130["source"], "schedule_default")

        # Friday 23:45 -> Friday overnight block
        fri_2345 = resolve_npc_location(fm, current_date="2026-10-16", current_time="23:45")
        self.assertEqual(fri_2345["location_id"], "velvet-lounge")
        self.assertEqual(fri_2345["source"], "schedule")

        # Saturday 00:00 and 02:59 -> spillover from Friday 21:00-03:00
        for t in ("00:00", "02:59"):
            sat_spill = resolve_npc_location(fm, current_date="2026-10-17", current_time=t)
            self.assertEqual(sat_spill["location_id"], "velvet-lounge", f"time={t}")
            self.assertEqual(sat_spill["source"], "schedule")

        # Saturday 03:00 -> spillover ended -> default_location
        sat_0300 = resolve_npc_location(fm, current_date="2026-10-17", current_time="03:00")
        self.assertEqual(sat_0300["location_id"], "apartment")
        self.assertEqual(sat_0300["source"], "schedule_default")

    def test_weighted_hangouts_deterministic_same_day_varies_across_days_and_midnight(self) -> None:
        fm = {
            "type": "npc",
            "name": "Sora Park",
            "schedule": {
                "daily": [
                    {
                        "hours": "18:00-22:00",
                        "key": "evening-hangout",
                        "options": [
                            {"location": "corner-cafe", "weight": 50, "activity": "Writing", "visibility": "public_shift"},
                            {"location": "velvet-lounge", "weight": 30, "activity": "Cocktails", "visibility": "private"},
                            {"location": "harbor-pier", "weight": 20, "activity": "Night walk", "visibility": "private"},
                        ],
                    },
                    {
                        "hours": "22:00-02:00",
                        "key": "late-night",
                        "options": [
                            {"location": "velvet-lounge", "weight": 1},
                            {"location": "diner", "weight": 1},
                            {"location": "arcade", "weight": 1},
                            {"location": "rooftop", "weight": 1},
                        ],
                    },
                ]
            },
        }

        # Repeated queries on the same day & different times within the same block are 100% identical
        first = resolve_npc_location(fm, scenario_slug="oakwood", npc_slug="sora-park", current_date="2026-10-13", current_time="18:15")
        self.assertTrue(first["weighted_choice"])
        for t in ("18:15", "19:30", "21:59", "18:00"):
            again = resolve_npc_location(fm, scenario_slug="oakwood", npc_slug="sora-park", current_date="2026-10-13", current_time=t)
            self.assertEqual(again["location_id"], first["location_id"])
            self.assertEqual(again["activity"], first["activity"])

        # Across 40 consecutive days, naturally varies across all 3 spots and respects weight skew
        counts: dict[str, int] = {}
        for day_offset in range(40):
            d = (date_cls(2026, 10, 1) + __import__("datetime").timedelta(days=day_offset)).isoformat()
            res = resolve_npc_location(fm, scenario_slug="oakwood", npc_slug="sora-park", current_date=d, current_time="20:00")
            counts[res["location_id"]] = counts.get(res["location_id"], 0) + 1
        self.assertGreaterEqual(len(counts), 2)
        self.assertIn("corner-cafe", counts)

        # Overnight hangout block keeps the exact same spot across midnight (seeded on block start date!)
        for day_offset in range(15):
            d1 = date_cls(2026, 10, 1) + __import__("datetime").timedelta(days=day_offset)
            d2 = d1 + __import__("datetime").timedelta(days=1)
            before_mid = resolve_npc_location(fm, scenario_slug="oakwood", npc_slug="sora-park", current_date=d1.isoformat(), current_time="23:30")
            after_mid = resolve_npc_location(fm, scenario_slug="oakwood", npc_slug="sora-park", current_date=d2.isoformat(), current_time="01:15")
            self.assertEqual(before_mid["location_id"], after_mid["location_id"], f"midnight mismatch on {d1}")

        # Direct helper determinism check
        opts = [{"location": "a", "weight": 1}, {"location": "b", "weight": 1}]
        pick1 = select_weighted_option(opts, scenario_slug="s", npc_slug="n", seed_date="2026-10-13", block_key="k")
        pick2 = select_weighted_option(opts, scenario_slug="s", npc_slug="n", seed_date="2026-10-13", block_key="k")
        self.assertEqual(pick1, pick2)

    def test_override_until_parsing_and_expiry(self) -> None:
        self.assertTrue(is_override_active(None, current_date="2026-10-13", current_time="12:00"))
        self.assertTrue(is_override_active("2026-10-13 18:00", current_date="2026-10-13", current_time="17:59"))
        self.assertFalse(is_override_active("2026-10-13 18:00", current_date="2026-10-13", current_time="18:00"))
        self.assertFalse(is_override_active("2026-10-13T18:00:00", current_date="2026-10-14", current_time="09:00"))
        self.assertTrue(is_override_active(datetime(2026, 10, 13, 18, 0), current_date="2026-10-13", current_time="17:00"))
        self.assertTrue(is_override_active(date_cls(2026, 10, 13), current_date="2026-10-13", current_time="23:59"))
        self.assertFalse(is_override_active(date_cls(2026, 10, 13), current_date="2026-10-14", current_time="00:00"))
        self.assertTrue(is_override_active("20:00", current_date="2026-10-13", current_time="19:30"))
        self.assertFalse(is_override_active("20:00", current_date="2026-10-13", current_time="20:00"))

        # Anchoring time-only until across midnight
        anchored = parse_override_until("02:00", anchor_date="2026-10-13", anchor_time="23:00")
        self.assertEqual(anchored["formatted"], "2026-10-14 02:00")
        anchored_same = parse_override_until("22:00", anchor_date="2026-10-13", anchor_time="09:00")
        self.assertEqual(anchored_same["formatted"], "2026-10-13 22:00")

        with self.assertRaises(ValueError):
            parse_override_until("not-a-timestamp")


class TestSchedulesToolsAndFogOfWar(unittest.TestCase):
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
            location="Apartment",
            vault_path=str(self.vault),
        )
        self.sdir = self.vault / "scenarios" / "oakwood"

        # Seed cast: PC, 3 active NPCs, plus inactive/archived/deceased NPCs
        upsert_entry(
            scenario="oakwood",
            category="cast",
            slug="alex-pc",
            title="Alex Mercer",
            body="# Alex Mercer\nThe PC.",
            frontmatter={"type": "pc", "name": "Alex Mercer"},
            vault_path=str(self.vault),
        )
        upsert_entry(
            scenario="oakwood",
            category="cast",
            slug="maya-lin",
            title="Maya Lin",
            body="# Maya Lin\n\n## Overview\nRuns the Corner Cafe morning shift.",
            frontmatter={"type": "npc", "name": "Maya Lin", "aliases": ["Maya"]},
            gm_secrets="Secretly planning to open a second branch.",
            vault_path=str(self.vault),
        )
        upsert_entry(
            scenario="oakwood",
            category="cast",
            slug="riley-chen",
            title="Riley Chen",
            body="# Riley Chen\n\n## Overview\nAlex's roommate.",
            frontmatter={"type": "npc", "name": "Riley Chen"},
            gm_secrets="Borrowed Alex's spare key without asking.",
            vault_path=str(self.vault),
        )
        upsert_entry(
            scenario="oakwood",
            category="cast",
            slug="lena-vance",
            title="Lena Vance",
            body="# Lena Vance\n\n## Overview\nPrivate investigator keeping a low profile.",
            frontmatter={"type": "npc", "name": "Lena Vance"},
            gm_secrets="Investigating the harbor smuggling ring.",
            vault_path=str(self.vault),
        )
        upsert_entry(
            scenario="oakwood",
            category="cast",
            slug="old-captain",
            title="Old Captain",
            body="# Old Captain\nNo longer around.",
            frontmatter={"type": "npc", "name": "Old Captain", "status": "deceased", "location": "Apartment"},
            vault_path=str(self.vault),
        )
        upsert_entry(
            scenario="oakwood",
            category="cast",
            slug="archived-friend",
            title="Archived Friend",
            body="# Archived Friend\nMoved away.",
            frontmatter={"type": "npc", "name": "Archived Friend", "status": "archived", "location": "Apartment"},
            vault_path=str(self.vault),
        )
        upsert_entry(
            scenario="oakwood",
            category="cast",
            slug="inactive-neighbor",
            title="Inactive Neighbor",
            body="# Inactive Neighbor\nOut of town.",
            frontmatter={"type": "npc", "name": "Inactive Neighbor", "status": "inactive", "location": "Apartment"},
            vault_path=str(self.vault),
        )

    def tearDown(self) -> None:
        if self._prev_env is None:
            os.environ.pop("TAVERN_VAULT_PATH", None)
        else:
            os.environ["TAVERN_VAULT_PATH"] = self._prev_env
        self._tmp.cleanup()

    def _seed_map(self) -> None:
        upsert_location(
            "oakwood",
            location_id="apartment",
            name="Apartment",
            district="Harbor Heights",
            open_hours="24/7",
            rooms=[
                {"id": "bedroom", "name": "Bedroom"},
                {"id": "kitchen", "name": "Kitchen"},
                {"id": "living-room", "name": "Living Room"},
            ],
            vault_path=str(self.vault),
        )
        upsert_location(
            "oakwood",
            location_id="corner-cafe",
            name="Corner Cafe",
            district="Downtown",
            open_hours="07:00-22:00",
            vault_path=str(self.vault),
        )
        upsert_location(
            "oakwood",
            location_id="velvet-lounge",
            name="Velvet Lounge",
            district="Old Pier",
            open_hours="18:00-02:00",
            rooms=[
                {"id": "main-bar", "name": "Main Bar"},
                {"id": "back-office", "name": "Back Office"},
            ],
            vault_path=str(self.vault),
        )

    def test_set_schedule_and_override_preserve_body_and_gm_secrets(self) -> None:
        maya_path = self.sdir / "cast" / "maya-lin.md"
        _, body_before = _split_frontmatter(maya_path.read_text(encoding="utf-8"))

        # Must NOT create sim/map.yaml when setting schedules or querying presence
        self.assertFalse(sim_map_path(self.sdir).exists())

        r_sched = set_npc_schedule(
            scenario="oakwood",
            character="Maya",  # resolved by alias
            schedule={
                "weekday": [
                    {
                        "hours": "08:00-16:00",
                        "location": "Corner Cafe",
                        "activity": "Barista shift",
                        "visibility": "public_shift",
                    }
                ],
                "weekend": [
                    {
                        "hours": "10:00-14:00",
                        "location": "Velvet Lounge",
                        "room": "Main Bar",
                        "activity": "Brunch",
                        "visibility": "private",
                    }
                ],
            },
            default_visibility="private",
            vault_path=str(self.vault),
        )
        self.assertTrue(r_sched["ok"])
        self.assertEqual(r_sched["action"], "saved")
        self.assertEqual(r_sched["character"], "maya-lin")
        self.assertFalse(sim_map_path(self.sdir).exists())

        fm1, body1 = _split_frontmatter(maya_path.read_text(encoding="utf-8"))
        self.assertEqual(body1.strip(), body_before.strip())
        self.assertIn("## GM Secrets", body1)
        self.assertIn("Secretly planning to open a second branch.", body1)
        self.assertIn("schedule", fm1)

        # Set narrative override
        r_ov = set_schedule_override(
            scenario="oakwood",
            character="maya-lin",
            location="Velvet Lounge",
            room="Back Office",
            until="2026-10-13 13:00",
            reason="Meeting Alex to look over lease papers",
            vault_path=str(self.vault),
        )
        self.assertTrue(r_ov["ok"])
        self.assertEqual(r_ov["action"], "set")
        self.assertEqual(r_ov["override"]["until"], "2026-10-13 13:00")
        self.assertEqual(r_ov["override"]["visibility"], DEFAULT_OVERRIDE_VISIBILITY)

        fm2, body2 = _split_frontmatter(maya_path.read_text(encoding="utf-8"))
        self.assertEqual(body2.strip(), body_before.strip())
        self.assertIn("## GM Secrets", body2)
        self.assertEqual(fm2["override_location"], "Velvet Lounge")
        self.assertEqual(fm2["override_room"], "Back Office")
        self.assertEqual(fm2["override_until"], "2026-10-13 13:00")

        # Snapshot at 11:00 -> override beats baseline shift
        snap_active = get_presence_snapshot("oakwood", time="11:00", vault_path=str(self.vault))
        maya_active = next(n for n in snap_active["npcs"] if n["slug"] == "maya-lin")
        self.assertTrue(maya_active["override_active"])
        self.assertEqual(maya_active["location_id"], "velvet-lounge")
        self.assertEqual(maya_active["room_id"], "back-office")
        self.assertEqual(maya_active["source"], "override")

        # Snapshot at 13:00 -> override expired, automatically falls back to Corner Cafe shift
        snap_exp = get_presence_snapshot("oakwood", time="13:00", vault_path=str(self.vault))
        maya_exp = next(n for n in snap_exp["npcs"] if n["slug"] == "maya-lin")
        self.assertFalse(maya_exp["override_active"])
        self.assertEqual(maya_exp["location_id"], "corner-cafe")
        self.assertEqual(maya_exp["source"], "schedule")

        # Clear override via clear=True
        r_clr = set_schedule_override("oakwood", "maya-lin", clear=True, vault_path=str(self.vault))
        self.assertEqual(r_clr["action"], "cleared")
        fm3, body3 = _split_frontmatter(maya_path.read_text(encoding="utf-8"))
        self.assertNotIn("override_location", fm3)
        self.assertNotIn("override_until", fm3)
        self.assertEqual(body3.strip(), body_before.strip())

        # Set and clear via location=None
        set_schedule_override("oakwood", "maya-lin", location="Apartment", vault_path=str(self.vault))
        r_clr2 = set_schedule_override("oakwood", "maya-lin", location=None, vault_path=str(self.vault))
        self.assertEqual(r_clr2["action"], "cleared")
        fm4, _ = _split_frontmatter(maya_path.read_text(encoding="utf-8"))
        self.assertNotIn("override_location", fm4)

        # Snapshot still never created sim/map.yaml
        self.assertFalse(sim_map_path(self.sdir).exists())

    def test_realistic_fog_of_war_here_now_rooms_and_gm_reveal(self) -> None:
        self._seed_map()

        # Move PC to Apartment — Kitchen at Tuesday 10:00
        travel_to("oakwood", "apartment", room="kitchen", vault_path=str(self.vault))

        # Maya: public_shift off-screen at Corner Cafe
        set_npc_schedule(
            "oakwood",
            "maya-lin",
            {
                "weekday": [
                    {
                        "hours": "08:00-16:00",
                        "location": "corner-cafe",
                        "activity": "Espresso counter",
                        "visibility": "public_shift",
                    }
                ]
            },
            vault_path=str(self.vault),
        )

        # Riley (roommate): household visibility, at Apartment — Bedroom at 10:00, Apartment — Kitchen at 11:00
        set_npc_schedule(
            "oakwood",
            "riley-chen",
            {
                "weekday": [
                    {
                        "hours": "08:00-11:00",
                        "location": "apartment",
                        "room": "bedroom",
                        "activity": "Sleeping in",
                        "visibility": "household",
                    },
                    {
                        "hours": "11:00-13:00",
                        "location": "apartment",
                        "room": "kitchen",
                        "activity": "Making coffee",
                        "visibility": "household",
                    },
                    {
                        "hours": "14:00-18:00",
                        "location": "corner-cafe",
                        "activity": "Remote work",
                        "visibility": "household",
                    },
                ]
            },
            vault_path=str(self.vault),
        )

        # Lena: private off-screen at Velvet Lounge — Back Office
        set_npc_schedule(
            "oakwood",
            "lena-vance",
            {
                "daily": [
                    {
                        "hours": "09:00-17:00",
                        "location": "velvet-lounge",
                        "room": "back-office",
                        "activity": "Reviewing case files",
                        "visibility": "private",
                    }
                ]
            },
            vault_path=str(self.vault),
        )

        # 1. At 10:00, PC in Apartment — Kitchen, gm_reveal=False:
        snap = get_presence_snapshot("oakwood", gm_reveal=False, vault_path=str(self.vault))
        self.assertTrue(snap["ok"])
        self.assertTrue(snap["enabled"])
        self.assertFalse(snap["gm_reveal"])
        self.assertEqual(snap["pc_location_id"], "apartment")
        self.assertEqual(snap["pc_room_id"], "kitchen")
        self.assertEqual(snap["total_active_npcs"], 3)  # excludes PC and deceased/archived/inactive

        # here_now has Riley (at Apartment, different room -> same_room=False)
        self.assertEqual([n["slug"] for n in snap["here_now"]], ["riley-chen"])
        self.assertFalse(snap["here_now"][0]["same_room"])
        self.assertEqual(snap["here_now"][0]["room_id"], "bedroom")

        # Off-screen visible: Maya (public_shift at corner-cafe), NOT Lena (private at velvet-lounge)
        visible_slugs = {n["slug"] for n in snap["npcs"]}
        self.assertEqual(visible_slugs, {"riley-chen", "maya-lin"})
        self.assertIn("apartment", snap["by_location"])
        self.assertIn("corner-cafe", snap["by_location"])
        self.assertNotIn("velvet-lounge", snap["by_location"])
        self.assertEqual(snap["hidden_count"], 1)

        # 2. Same clock with gm_reveal=True -> full truth including Lena at velvet-lounge
        gm_snap = get_presence_snapshot("oakwood", gm_reveal=True, vault_path=str(self.vault))
        self.assertTrue(gm_snap["gm_reveal"])
        self.assertEqual({n["slug"] for n in gm_snap["npcs"]}, {"riley-chen", "maya-lin", "lena-vance"})
        self.assertIn("velvet-lounge", gm_snap["by_location"])
        lena_gm = next(n for n in gm_snap["npcs"] if n["slug"] == "lena-vance")
        self.assertTrue(lena_gm["fog_hidden"])
        self.assertEqual(lena_gm["room_id"], "back-office")
        self.assertEqual(gm_snap["hidden_count"], 0)

        # 3. At 11:00 -> Riley enters Kitchen -> same_room=True
        snap_11 = get_presence_snapshot("oakwood", time="11:00", vault_path=str(self.vault))
        self.assertEqual([n["slug"] for n in snap_11["here_now"]], ["riley-chen"])
        self.assertTrue(snap_11["here_now"][0]["same_room"])

        # 4. At 14:00 -> Riley is off-screen at Corner Cafe with visibility=household -> still known off-screen
        snap_14 = get_presence_snapshot("oakwood", time="14:00", vault_path=str(self.vault))
        self.assertEqual(snap_14["here_now"], [])
        cafe_slugs = {n["slug"] for n in snap_14["by_location"]["corner-cafe"]["npcs"]}
        self.assertEqual(cafe_slugs, {"maya-lin", "riley-chen"})

        # 5. Private NPC becomes visible in here_now when PC physically visits their venue!
        travel_to("oakwood", "velvet-lounge", room="main-bar", force=True, vault_path=str(self.vault))
        snap_vl = get_presence_snapshot("oakwood", gm_reveal=False, vault_path=str(self.vault))
        self.assertEqual([n["slug"] for n in snap_vl["here_now"]], ["lena-vance"])
        self.assertFalse(snap_vl["here_now"][0]["same_room"])  # PC in main-bar, Lena in back-office
        self.assertEqual(snap_vl["hidden_count"], 0)

        # Hop to back-office -> same_room becomes True
        travel_to("oakwood", "back-office", vault_path=str(self.vault))
        snap_bo = get_presence_snapshot("oakwood", gm_reveal=False, vault_path=str(self.vault))
        self.assertTrue(snap_bo["here_now"][0]["same_room"])

        # 6. Private narrative override off-screen stays hidden unless gm_reveal=True; known override is visible
        travel_to("oakwood", "apartment", room="kitchen", vault_path=str(self.vault))
        set_schedule_override(
            "oakwood",
            "maya-lin",
            location="velvet-lounge",
            until="2026-10-13 15:00",
            reason="Secret tip-off",
            visibility="private",
            vault_path=str(self.vault),
        )
        snap_sec = get_presence_snapshot("oakwood", time="12:00", gm_reveal=False, vault_path=str(self.vault))
        self.assertNotIn("maya-lin", {n["slug"] for n in snap_sec["npcs"]})
        self.assertEqual(snap_sec["hidden_count"], 2)  # both Maya (private override) & Lena (private schedule)

        # Switch Maya's override to a planned meetup (visibility omitted -> "known")
        set_schedule_override(
            "oakwood",
            "maya-lin",
            location="velvet-lounge",
            until="2026-10-13 15:00",
            reason="Planned meetup with Alex",
            vault_path=str(self.vault),
        )
        snap_meetup = get_presence_snapshot("oakwood", time="12:00", gm_reveal=False, vault_path=str(self.vault))
        self.assertIn("maya-lin", {n["slug"] for n in snap_meetup["npcs"]})
        self.assertIn("velvet-lounge", snap_meetup["by_location"])
        # Lena is STILL hidden at velvet-lounge even though Maya is visible there!
        vl_slugs = [n["slug"] for n in snap_meetup["by_location"]["velvet-lounge"]["npcs"]]
        self.assertEqual(vl_slugs, ["maya-lin"])
        self.assertEqual(snap_meetup["hidden_count"], 1)

    def test_date_override_infers_day_of_week_and_validation_errors(self) -> None:
        set_npc_schedule(
            "oakwood",
            "maya-lin",
            {
                "weekday": [{"hours": "09:00-17:00", "location": "corner-cafe", "visibility": "public_shift"}],
                "weekend": [{"hours": "09:00-17:00", "location": "harbor-pier", "visibility": "public_shift"}],
            },
            vault_path=str(self.vault),
        )
        # state.yaml is Tuesday 2026-10-13; passing Saturday 2026-10-17 without day_of_week must resolve Saturday!
        sat = get_presence_snapshot("oakwood", date="2026-10-17", time="11:00", vault_path=str(self.vault))
        self.assertEqual(sat["clock"]["day_of_week"], "Saturday")
        maya_sat = next(n for n in sat["npcs"] if n["slug"] == "maya-lin")
        self.assertEqual(maya_sat["location_id"], "harbor-pier")

        # Pure helper evaluate_presence_snapshot matches MCP tool output
        direct = evaluate_presence_snapshot(self.sdir, date="2026-10-17", time="11:00")
        self.assertEqual(direct, sat)

        # Validation checks
        with self.assertRaises(ValueError):
            set_npc_schedule("oakwood", "alex-pc", {"daily": [{"hours": "09:00-17:00", "location": "cafe"}]}, vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            set_schedule_override("oakwood", "alex-pc", location="cafe", vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            set_npc_schedule("oakwood", "maya-lin", {"funday": [{"hours": "09:00-17:00", "location": "cafe"}]}, vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            set_npc_schedule("oakwood", "maya-lin", {"daily": [{"hours": "99:00-25:00", "location": "cafe"}]}, vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            set_npc_schedule("oakwood", "maya-lin", {"daily": [{"hours": "09:00-17:00", "location": "cafe", "visibility": "bogus"}]}, vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            set_npc_schedule("oakwood", "maya-lin", {"daily": [{"hours": "09:00-17:00", "options": [{"location": "cafe", "weight": 0}]}]}, vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            set_schedule_override("oakwood", "maya-lin", location="cafe", visibility="bogus", vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            set_schedule_override("oakwood", "maya-lin", location="cafe", until="invalid-time", vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            normalize_schedule({"daily": [{"hours": "09:00-17:00"}]})  # missing location & options

    def test_map_id_reconciliation_flat_schedule_and_legacy_fallback(self) -> None:
        # Venue whose id differs from its display name
        upsert_location(
            "oakwood",
            location_id="cafe-hq",
            name="Corner Cafe",
            open_hours="07:00-22:00",
            rooms=[{"id": "patio-north", "name": "North Patio"}],
            vault_path=str(self.vault),
        )
        update_world_state(
            "oakwood",
            location="Corner Cafe — North Patio",
            time="10:30",
            vault_path=str(self.vault),
        )

        # Flat list shorthand + PyYAML sexagesimal int start/end (540=09:00, 1020=17:00)
        set_npc_schedule(
            "oakwood",
            "maya-lin",
            [{"start": 540, "end": 1020, "location": "cafe-hq", "room": "patio-north", "visibility": "public_shift"}],
            vault_path=str(self.vault),
        )

        # Legacy NPC with no schedule: falls back to frontmatter location
        upsert_entry(
            scenario="oakwood",
            category="cast",
            slug="legacy-npc",
            title="Legacy NPC",
            body="# Legacy NPC\nAlways at the cafe.",
            frontmatter={"type": "npc", "name": "Legacy NPC", "location": "Corner Cafe"},
            vault_path=str(self.vault),
        )

        snap = get_presence_snapshot("oakwood", gm_reveal=False, vault_path=str(self.vault))
        self.assertEqual(snap["pc_location_id"], "cafe-hq")
        self.assertEqual(snap["pc_room_id"], "patio-north")

        here_by_slug = {n["slug"]: n for n in snap["here_now"]}
        self.assertIn("maya-lin", here_by_slug)
        self.assertTrue(here_by_slug["maya-lin"]["same_room"])
        self.assertEqual(here_by_slug["maya-lin"]["location"], "Corner Cafe")
        self.assertEqual(here_by_slug["maya-lin"]["room"], "North Patio")
        self.assertTrue(here_by_slug["maya-lin"]["mapped"])

        self.assertIn("legacy-npc", here_by_slug)
        self.assertEqual(here_by_slug["legacy-npc"]["source"], "frontmatter")
        self.assertFalse(here_by_slug["legacy-npc"]["same_room"])  # PC has room, legacy NPC has room=None

        # Clearing schedule via schedule=None removes schedule frontmatter cleanly
        clr = set_npc_schedule("oakwood", "maya-lin", None, vault_path=str(self.vault))
        self.assertEqual(clr["action"], "cleared")
        fm_after, _ = _split_frontmatter((self.sdir / "cast" / "maya-lin.md").read_text(encoding="utf-8"))
        self.assertNotIn("schedule", fm_after)

    def test_disabled_lifesim_and_schedules_subtoggle_isolation(self) -> None:
        # 1. Scenario without lifesim
        create_scenario(
            slug="classic-rp",
            title="Classic RP",
            premise="No life-sim here.",
            preset="living-world",
            vault_path=str(self.vault),
        )
        upsert_entry(
            scenario="classic-rp",
            category="cast",
            slug="elena",
            title="Elena",
            body="# Elena\nA neighbor.",
            frontmatter={"type": "npc", "name": "Elena", "location": "Square"},
            vault_path=str(self.vault),
        )
        classic_dir = self.vault / "scenarios" / "classic-rp"
        self.assertFalse(sim_dir(classic_dir).exists())

        snap_off = get_presence_snapshot("classic-rp", vault_path=str(self.vault))
        self.assertTrue(snap_off["ok"])
        self.assertFalse(snap_off["enabled"])
        self.assertFalse(snap_off["lifesim_enabled"])
        self.assertEqual(snap_off["here_now"], [])
        self.assertEqual(snap_off["npcs"], [])
        self.assertEqual(snap_off["by_location"], {})
        self.assertFalse(sim_dir(classic_dir).exists())

        with self.assertRaises(ValueError):
            set_npc_schedule("classic-rp", "elena", {"daily": [{"hours": "09:00-17:00", "location": "Square"}]}, vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            set_schedule_override("classic-rp", "elena", location="Square", vault_path=str(self.vault))
        self.assertFalse(sim_dir(classic_dir).exists())

        # 2. Life-Sim enabled, but `schedules` sub-toggle disabled
        configure_lifesim("oakwood", schedules=False, vault_path=str(self.vault))
        snap_sub_off = get_presence_snapshot("oakwood", vault_path=str(self.vault))
        self.assertFalse(snap_sub_off["enabled"])
        self.assertTrue(snap_sub_off["lifesim_enabled"])
        self.assertEqual(snap_sub_off["npcs"], [])
        self.assertFalse(sim_map_path(self.sdir).exists())

        with self.assertRaises(ValueError):
            set_npc_schedule("oakwood", "maya-lin", {"daily": [{"hours": "09:00-17:00", "location": "Cafe"}]}, vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            set_schedule_override("oakwood", "maya-lin", location="Cafe", vault_path=str(self.vault))

    def test_server_reexports_and_fast_hook_import_isolation(self) -> None:
        self.assertTrue(callable(server.set_npc_schedule))
        self.assertTrue(callable(server.set_schedule_override))
        self.assertTrue(callable(server.get_presence_snapshot))
        self.assertEqual(DEFAULT_SCHEDULE_VISIBILITY, "private")

        env = dict(os.environ, TAVERN_HOOK_FAST_IMPORT="1")
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import sys, tavern_lite.sessions, tavern_lite.world, tavern_lite.continuity; "
                    "assert 'tavern_lite.sim' not in sys.modules and 'tavern_lite.sim.schedules' not in sys.modules"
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
