from __future__ import annotations

import os
import re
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
from tavern_lite.core import _read_yaml, _vault  # noqa: E402
from tavern_lite.hud import (  # noqa: E402
    _build_dashboard_payload,
    ui_perform_recovery_action,
    ui_update_features,
)
from tavern_lite.scenarios import create_scenario  # noqa: E402
from tavern_lite.sessions import (  # noqa: E402
    append_session_turn,
    create_session,
    prepare_turn_packet,
    read_warm_turn,
)
from tavern_lite.sim import (  # noqa: E402
    DEFAULT_CRITICAL_THRESHOLD,
    DEFAULT_LOW_THRESHOLD,
    DEFAULT_MIN_TICK_MINUTES,
    DEFAULT_NEED_TRACKS,
    DEFAULT_RECOVERY_ACTIONS,
    adjust_needs,
    clamp_need,
    configure_lifesim,
    format_low_need_cues,
    get_needs,
    load_needs,
    perform_recovery_action,
    register_needs_travel_hook,
    resolve_need_status,
    sim_dir,
    sim_needs_path,
    tick_needs_for_minutes,
    tick_needs_for_shift,
    travel_to,
    upsert_location,
)
from tavern_lite.world import get_world_state, update_world_state  # noqa: E402


class TestNeedsHelpersAndBoundaries(unittest.TestCase):
    def test_clamp_and_status_boundaries(self) -> None:
        self.assertEqual(clamp_need(-12), 0)
        self.assertEqual(clamp_need(0), 0)
        self.assertEqual(clamp_need(45.5), 46)
        self.assertEqual(clamp_need(150), 100)
        with self.assertRaises(ValueError):
            clamp_need(True)
        with self.assertRaises(ValueError):
            clamp_need("50")  # type: ignore[arg-type]

        # Default thresholds: low=30, critical=15
        self.assertEqual(resolve_need_status(100), "ok")
        self.assertEqual(resolve_need_status(30), "ok")
        self.assertEqual(resolve_need_status(29), "low")
        self.assertEqual(resolve_need_status(15), "low")
        self.assertEqual(resolve_need_status(14), "critical")
        self.assertEqual(resolve_need_status(0), "critical")

        # Custom thresholds
        self.assertEqual(resolve_need_status(39, low_threshold=40, critical_threshold=20), "low")
        self.assertEqual(resolve_need_status(19, low_threshold=40, critical_threshold=20), "critical")
        self.assertEqual(resolve_need_status(40, low_threshold=40, critical_threshold=20), "ok")

        self.assertEqual(len(DEFAULT_NEED_TRACKS), 3)
        self.assertEqual(DEFAULT_LOW_THRESHOLD, 30)
        self.assertEqual(DEFAULT_CRITICAL_THRESHOLD, 15)
        self.assertEqual(DEFAULT_MIN_TICK_MINUTES, 10)
        for act in ("sleep", "nap", "eat", "meal", "snack", "coffee", "relax", "shower"):
            self.assertIn(act, DEFAULT_RECOVERY_ACTIONS)


class TestLifeSimNeedsEngine(unittest.TestCase):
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
            location="Apartment",
            vault_path=str(self.vault),
        )
        self.sdir = self.vault / "scenarios" / "oakwood"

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
            open_hours="24/7",
            rooms=[
                {"id": "bedroom", "name": "Bedroom"},
                {"id": "kitchen", "name": "Kitchen"},
            ],
            vault_path=str(self.vault),
        )
        upsert_location(
            "oakwood",
            location_id="harbor-cafe",
            name="Harbor Cafe",
            travel_minutes=30,
            open_hours="07:00-22:00",
            vault_path=str(self.vault),
        )

    def test_get_needs_defaults_and_read_only_guarantee(self) -> None:
        self.assertFalse(sim_needs_path(self.sdir).exists())
        res = get_needs("oakwood", vault_path=str(self.vault))
        self.assertTrue(res["ok"])
        self.assertTrue(res["enabled"])
        self.assertTrue(res["lifesim_enabled"])
        self.assertFalse(res["exists"])
        self.assertIsNone(res["needs_path"])
        self.assertFalse(sim_needs_path(self.sdir).exists())

        ids = [t["id"] for t in res["tracks"]]
        self.assertEqual(ids, ["energy", "mood", "hunger"])
        for t in res["tracks"]:
            self.assertEqual(t["status"], "ok")
        self.assertFalse(res["has_low_needs"])
        self.assertEqual(res["low_cues"], [])
        self.assertGreaterEqual(len(res["recovery_actions"]), 8)

    def test_adjust_needs_custom_tracks_thresholds_and_hand_authored_yaml(self) -> None:
        # Customize existing track, add custom track, set/delta values, and tune min_tick_minutes
        adj = adjust_needs(
            "oakwood",
            configure_tracks={
                "energy": {"label": "Stamina", "decay_per_hour": 10.0, "low_threshold": 35, "critical_threshold": 15},
                "hygiene": {
                    "label": "Hygiene",
                    "value": 60,
                    "low_threshold": 25,
                    "critical_threshold": 10,
                    "decay_per_hour": 3.0,
                    "low_cue": "Overdue for a shower.",
                },
            },
            set_values={"mood": 50},
            deltas={"energy": -55, "hygiene": -40},
            reason="long hike",
            vault_path=str(self.vault),
            min_tick_minutes=15,
            configure_recovery_actions={
                "shower": {"label": "Hot Shower", "minutes": 20, "deltas": {"hygiene": 60, "mood": 12, "energy": 10}},
                "sauna": {"label": "Sauna", "minutes": 30, "deltas": {"mood": 25, "hygiene": 30, "energy": -5}},
            },
        )
        self.assertTrue(adj["ok"])
        self.assertTrue(sim_needs_path(self.sdir).exists())
        self.assertEqual(adj["min_tick_minutes"], 15)
        self.assertEqual(adj["tracks_by_id"]["energy"]["label"], "Stamina")
        self.assertEqual(adj["after"]["energy"], 25)  # 80 - 55
        self.assertEqual(adj["tracks_by_id"]["energy"]["status"], "low")  # < 35
        self.assertEqual(adj["after"]["mood"], 50)
        self.assertEqual(adj["after"]["hygiene"], 20)  # 60 - 40
        self.assertEqual(adj["tracks_by_id"]["hygiene"]["status"], "low")  # < 25
        self.assertTrue(any("Stamina (25/100)" in c for c in adj["low_cues"]))
        self.assertTrue(any("Hygiene (20/100): Overdue for a shower." in c for c in adj["low_cues"]))

        # Remove a track cleanly
        rem = adjust_needs(
            "oakwood",
            configure_tracks={"hunger": None},
            vault_path=str(self.vault),
        )
        self.assertEqual([t["id"] for t in rem["tracks"]], ["energy", "mood", "hygiene"])

        # Unknown track in deltas/set_values raises ValueError
        with self.assertRaises(ValueError):
            adjust_needs("oakwood", deltas={"hunger": -5}, vault_path=str(self.vault))

        # Cannot remove all tracks
        with self.assertRaises(ValueError):
            adjust_needs(
                "oakwood",
                configure_tracks={"energy": None, "mood": None, "hygiene": None},
                vault_path=str(self.vault),
            )

        # Hand-authored dict-style sim/needs.yaml with extra metadata preserved
        raw_yaml = {
            "version": 1,
            "min_tick_minutes": 10,
            "custom_note": "authored-by-gm",
            "tracks": {
                "focus": {"label": "Focus", "value": 90, "decay_per_hour": 12.0},
                "composure": {"label": "Composure", "value": 70, "decay_per_hour": 4.0},
            },
        }
        sim_needs_path(self.sdir).write_text(yaml.safe_dump(raw_yaml, sort_keys=False), encoding="utf-8")
        loaded = load_needs(self.sdir)
        self.assertEqual(loaded["custom_note"], "authored-by-gm")
        self.assertEqual([t["id"] for t in loaded["tracks"]], ["focus", "composure"])

        tick = tick_needs_for_minutes(self.sdir, 60, reason="study")
        self.assertEqual(tick["after"]["focus"], 78)
        self.assertEqual(tick["after"]["composure"], 66)
        persisted = yaml.safe_load(sim_needs_path(self.sdir).read_text(encoding="utf-8"))
        self.assertEqual(persisted["custom_note"], "authored-by-gm")

    def test_coarse_time_block_tick_and_shift_helper(self) -> None:
        # Sub-threshold tick (2 minutes < 10 min) skips cleanly and does NOT create sim/needs.yaml
        tiny = tick_needs_for_minutes(self.sdir, 2, reason="tiny_step", source="test")
        self.assertTrue(tiny["ok"])
        self.assertTrue(tiny["skipped"])
        self.assertEqual(tiny["skip_reason"], "below_min_tick_minutes")
        self.assertFalse(tiny["changed"])
        self.assertFalse(sim_needs_path(self.sdir).exists())

        # Meaningful 60-minute block decays Energy (-6), Mood (-2), Hunger (-8)
        hr = tick_needs_for_minutes(self.sdir, 60, reason="errands", source="test")
        self.assertFalse(hr["skipped"])
        self.assertTrue(hr["changed"])
        self.assertEqual(hr["before"], {"energy": 80, "mood": 75, "hunger": 80})
        self.assertEqual(hr["after"], {"energy": 74, "mood": 73, "hunger": 72})
        self.assertEqual(hr["deltas"], {"energy": -6, "mood": -2, "hunger": -8})
        self.assertTrue(sim_needs_path(self.sdir).exists())

        # force=True allows ticking below min_tick_minutes (5m * 6/hr = 0.5 -> 1; 5m * 8/hr = 0.67 -> 1)
        forced = tick_needs_for_minutes(self.sdir, 5, reason="forced_sprint", force=True)
        self.assertFalse(forced["skipped"])
        self.assertEqual(forced["deltas"]["energy"], -1)
        self.assertEqual(forced["deltas"]["hunger"], -1)

        # Work shift helper: 240m (4h) + energy_cost=12 + mood_delta=-5 + hunger_delta=-4
        # Base 4h decay: energy -24, mood -8, hunger -32
        # Extra: energy -12 (total -36), mood -5 (total -13), hunger -4 (total -36)
        shift = tick_needs_for_shift(
            self.sdir,
            240,
            energy_cost=12,
            mood_delta=-5,
            hunger_delta=-4,
            shift_name="barista",
        )
        self.assertFalse(shift["skipped"])
        self.assertEqual(shift["source"], "work_shift")
        self.assertEqual(shift["reason"], "work_shift:barista")
        self.assertEqual(shift["deltas"], {"energy": -36, "mood": -13, "hunger": -36})
        self.assertEqual(shift["after"]["energy"], 37)  # 73 - 36
        self.assertEqual(shift["after"]["mood"], 60)    # 73 - 13
        self.assertEqual(shift["after"]["hunger"], 35)  # 71 - 36

        # Clamping at 0 on extreme shift
        extreme = tick_needs_for_shift(self.sdir, 600, energy_cost=50, shift_name="double")
        self.assertEqual(extreme["after"]["energy"], 0)
        self.assertEqual(extreme["after"]["hunger"], 0)
        self.assertTrue(any("[CRITICAL] Energy (0/100)" in c for c in extreme["low_cues"]))
        self.assertTrue(any("[CRITICAL] Hunger (0/100)" in c for c in extreme["low_cues"]))

    def test_travel_to_hook_integration_and_subtoggle_isolation(self) -> None:
        self._seed_map()

        # 0-minute room hop within Apartment should NOT tick needs or create sim/needs.yaml
        hop = travel_to("oakwood", "apartment", room="kitchen", vault_path=str(self.vault))
        self.assertTrue(hop["ok"])
        self.assertEqual(hop["transition_type"], "room_hop")
        self.assertEqual(hop["minutes_elapsed"], 0)
        self.assertEqual(hop["hook_results"], [])
        self.assertFalse(sim_needs_path(self.sdir).exists())

        # 30-minute major venue travel to Harbor Cafe automatically ticks needs (-3 energy, -1 mood, -4 hunger)
        trip = travel_to("oakwood", "harbor-cafe", vault_path=str(self.vault))
        self.assertTrue(trip["ok"])
        self.assertEqual(trip["minutes_elapsed"], 30)
        self.assertEqual(len(trip["hook_results"]), 1)
        needs_res = trip["hook_results"][0]["result"]
        self.assertEqual(needs_res["minutes"], 30)
        self.assertEqual(needs_res["deltas"], {"energy": -3, "mood": -1, "hunger": -4})
        self.assertEqual(needs_res["after"], {"energy": 77, "mood": 74, "hunger": 76})
        self.assertTrue(sim_needs_path(self.sdir).exists())

        # When sim.needs is disabled, travel hook no-ops with zero file creation/mutation
        sim_needs_path(self.sdir).unlink()
        configure_lifesim("oakwood", needs=False, vault_path=str(self.vault))
        trip_back = travel_to("oakwood", "apartment", minutes_override=45, vault_path=str(self.vault))
        self.assertTrue(trip_back["ok"])
        self.assertEqual(trip_back["hook_results"], [])
        self.assertFalse(sim_needs_path(self.sdir).exists())

    def test_update_world_state_forward_clock_and_date_hook(self) -> None:
        # Weather-only update does not tick or create sim/needs.yaml
        st_w = update_world_state("oakwood", weather="overcast", vault_path=str(self.vault))
        self.assertNotIn("needs_tick", st_w)
        self.assertFalse(sim_needs_path(self.sdir).exists())

        # Tiny +3 min time update (09:00 -> 09:03) is below 10m threshold -> skipped, no file created
        st_tiny = update_world_state("oakwood", time="09:03", vault_path=str(self.vault))
        self.assertNotIn("needs_tick", st_tiny)
        self.assertFalse(sim_needs_path(self.sdir).exists())

        # Forward 2h advance (09:03 -> 11:03 = 120m): energy -12, mood -4, hunger -16
        st_fwd = update_world_state("oakwood", time="11:03", vault_path=str(self.vault))
        self.assertIn("needs_tick", st_fwd)
        self.assertEqual(st_fwd["needs_tick"]["minutes"], 120)
        self.assertEqual(st_fwd["needs_tick"]["deltas"], {"energy": -12, "mood": -4, "hunger": -16})
        self.assertEqual(st_fwd["needs_tick"]["after"], {"energy": 68, "mood": 71, "hunger": 64})
        # Transient needs_tick must NOT pollute state.yaml on disk
        self.assertNotIn("needs_tick", _read_yaml(self.sdir / "state.yaml"))

        # Backward time edit (11:03 -> 10:00) must NOT tick
        st_back = update_world_state("oakwood", time="10:00", vault_path=str(self.vault))
        self.assertNotIn("needs_tick", st_back)
        self.assertEqual(get_needs("oakwood", vault_path=str(self.vault))["tracks_by_id"]["energy"]["value"], 68)

        # Overnight date + time advance (2026-10-13 22:00 -> 2026-10-14 01:00 = 180m = 3h)
        update_world_state("oakwood", time="22:00", vault_path=str(self.vault))  # 12h forward
        adjust_needs("oakwood", set_values={"energy": 80, "mood": 80, "hunger": 80}, vault_path=str(self.vault))
        st_over = update_world_state(
            "oakwood",
            date="2026-10-14",
            day_of_week="Wednesday",
            time="01:00",
            vault_path=str(self.vault),
        )
        self.assertIn("needs_tick", st_over)
        self.assertEqual(st_over["needs_tick"]["minutes"], 180)
        self.assertEqual(st_over["needs_tick"]["deltas"], {"energy": -18, "mood": -6, "hunger": -24})

    def test_perform_recovery_action_and_midnight_rollover(self) -> None:
        # Drain all needs into low/critical first
        adjust_needs(
            "oakwood",
            set_values={"energy": 12, "mood": 22, "hunger": 18},
            vault_path=str(self.vault),
        )
        # Eat (+45 hunger, +6 mood, +5 energy, +30m -> 09:30)
        eat_res = perform_recovery_action("oakwood", "eat", vault_path=str(self.vault))
        self.assertTrue(eat_res["ok"])
        self.assertEqual(eat_res["action"], "eat")
        self.assertEqual(eat_res["minutes_elapsed"], 30)
        self.assertEqual(eat_res["clock"]["time"], "09:30")
        self.assertFalse(eat_res["crossed_midnight"])
        self.assertEqual(eat_res["after"]["hunger"], 63)
        self.assertEqual(eat_res["after"]["mood"], 28)
        self.assertEqual(eat_res["after"]["energy"], 17)

        # Relax with custom_deltas & minutes_override & advance_clock=False
        rel_res = perform_recovery_action(
            "oakwood",
            "relax",
            minutes_override=25,
            custom_deltas={"mood": 40},
            vault_path=str(self.vault),
            advance_clock=False,
        )
        self.assertEqual(rel_res["minutes_elapsed"], 0)
        self.assertEqual(rel_res["clock"]["time"], "09:30")
        self.assertEqual(rel_res["after"]["mood"], 68)

        # Overnight sleep at 23:00 (+480m -> 07:00 next day, Wednesday 2026-10-14)
        update_world_state("oakwood", time="23:00", vault_path=str(self.vault))
        adjust_needs("oakwood", set_values={"energy": 15, "mood": 60, "hunger": 70}, vault_path=str(self.vault))
        slp = perform_recovery_action("oakwood", "sleep", vault_path=str(self.vault))
        self.assertTrue(slp["ok"])
        self.assertTrue(slp["crossed_midnight"])
        self.assertEqual(slp["days_elapsed"], 1)
        self.assertEqual(slp["minutes_elapsed"], 480)
        self.assertEqual(slp["clock"], {"date": "2026-10-14", "day_of_week": "Wednesday", "time": "07:00"})
        self.assertEqual(slp["after"]["energy"], 90)
        self.assertEqual(slp["after"]["mood"], 75)
        self.assertEqual(slp["after"]["hunger"], 55)
        self.assertEqual(slp["low_cues"], [])

        disk_st = get_world_state("oakwood", vault_path=str(self.vault))
        self.assertEqual(disk_st["date"], "2026-10-14")
        self.assertEqual(disk_st["day_of_week"], "Wednesday")
        self.assertEqual(disk_st["time"], "07:00")

        # Unknown recovery action raises ValueError
        with self.assertRaises(ValueError):
            perform_recovery_action("oakwood", "teleport", vault_path=str(self.vault))

    def test_low_need_cues_in_prepare_turn_packet_and_read_warm_turn(self) -> None:
        create_session("oakwood", title="Day One", vault_path=str(self.vault))
        append_session_turn("oakwood", "Opening", "Morning light hits the counter.", vault_path=str(self.vault))

        # All healthy -> NO low_need_cues in cold or warm packets, and zero sim/needs.yaml created
        pkt_ok = prepare_turn_packet("oakwood", vault_path=str(self.vault))
        self.assertNotIn("low_need_cues", pkt_ok)
        self.assertFalse(sim_needs_path(self.sdir).exists())

        append_session_turn("oakwood", "Player", "I stretch and check my phone.", vault_path=str(self.vault))
        warm_ok = read_warm_turn("oakwood", vault_path=str(self.vault))
        self.assertNotIn("low_need_cues", warm_ok)

        # Drop energy to critical (10) and hunger to low (22) -> cues injected in BOTH cold & warm packets
        adjust_needs("oakwood", set_values={"energy": 10, "hunger": 22}, vault_path=str(self.vault))
        cues = format_low_need_cues(self.sdir)
        self.assertEqual(len(cues), 2)
        self.assertTrue(cues[0].startswith("[CRITICAL] Energy (10/100):"))
        self.assertTrue(cues[1].startswith("[LOW] Hunger (22/100):"))

        pkt_low = prepare_turn_packet("oakwood", vault_path=str(self.vault))
        self.assertEqual(pkt_low["low_need_cues"], cues)

        append_session_turn("oakwood", "Player", "I head out the door.", vault_path=str(self.vault))
        warm_low = read_warm_turn("oakwood", vault_path=str(self.vault))
        self.assertEqual(warm_low["low_need_cues"], cues)

        # Recover both -> cues disappear completely again
        perform_recovery_action("oakwood", "sleep", vault_path=str(self.vault))
        perform_recovery_action("oakwood", "meal", vault_path=str(self.vault))
        append_session_turn("oakwood", "Player", "Feeling much better now.", vault_path=str(self.vault))
        warm_rec = read_warm_turn("oakwood", vault_path=str(self.vault))
        self.assertNotIn("low_need_cues", warm_rec)

        # If sim.needs is disabled while values are low -> cues hidden
        adjust_needs("oakwood", set_values={"energy": 5}, vault_path=str(self.vault))
        configure_lifesim("oakwood", needs=False, vault_path=str(self.vault))
        self.assertEqual(format_low_need_cues(self.sdir), [])
        pkt_off = prepare_turn_packet("oakwood", vault_path=str(self.vault))
        self.assertNotIn("low_need_cues", pkt_off)
        append_session_turn("oakwood", "Player", "Walking downtown.", vault_path=str(self.vault))
        warm_off = read_warm_turn("oakwood", vault_path=str(self.vault))
        self.assertNotIn("low_need_cues", warm_off)

    def test_disabled_feature_zero_file_isolation(self) -> None:
        create_scenario(
            slug="classic-rp",
            title="Classic RP",
            premise="No life-sim here.",
            preset="living-world",
            start_date="2026-10-13",
            day_of_week="Tuesday",
            start_time="09:00",
            vault_path=str(self.vault),
        )
        classic_dir = self.vault / "scenarios" / "classic-rp"
        self.assertFalse(sim_dir(classic_dir).exists())

        # get_needs, format_low_need_cues, tick_needs_for_minutes, update_world_state, dashboard all leave sim/ untouched
        gn = get_needs("classic-rp", vault_path=str(self.vault))
        self.assertFalse(gn["enabled"])
        self.assertFalse(gn["lifesim_enabled"])
        self.assertEqual(gn["tracks"], [])
        self.assertEqual(format_low_need_cues(classic_dir), [])

        tk = tick_needs_for_minutes(classic_dir, 120, reason="walk")
        self.assertTrue(tk["skipped"])
        self.assertFalse(tk["enabled"])

        st = update_world_state("classic-rp", time="14:00", vault_path=str(self.vault))
        self.assertNotIn("needs_tick", st)

        dash = _build_dashboard_payload(scenario="classic-rp", vault_path=str(self.vault))
        self.assertNotIn("needs", dash["active"])

        with self.assertRaises(ValueError):
            adjust_needs("classic-rp", deltas={"energy": -10}, vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            perform_recovery_action("classic-rp", "eat", vault_path=str(self.vault))

        self.assertFalse(sim_dir(classic_dir).exists())

        # Scenario with lifesim ON but sim.needs OFF
        configure_lifesim("oakwood", needs=False, vault_path=str(self.vault))
        self.assertFalse(sim_needs_path(self.sdir).exists())
        gn_off = get_needs("oakwood", vault_path=str(self.vault))
        self.assertFalse(gn_off["enabled"])
        self.assertTrue(gn_off["lifesim_enabled"])
        dash_off = _build_dashboard_payload(scenario="oakwood", vault_path=str(self.vault))
        self.assertNotIn("needs", dash_off["active"])
        with self.assertRaises(ValueError):
            adjust_needs("oakwood", deltas={"energy": -5}, vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            perform_recovery_action("oakwood", "nap", vault_path=str(self.vault))
        self.assertFalse(sim_needs_path(self.sdir).exists())

    def test_hud_payload_ui_recovery_ui_gating_and_node_check(self) -> None:
        # Dashboard includes `needs` when lifesim & sim.needs enabled, WITHOUT creating sim/needs.yaml
        dash = _build_dashboard_payload(scenario="oakwood", vault_path=str(self.vault))
        self.assertIn("needs", dash["active"])
        self.assertTrue(dash["active"]["needs"]["enabled"])
        self.assertEqual([t["id"] for t in dash["active"]["needs"]["tracks"]], ["energy", "mood", "hunger"])
        self.assertFalse(sim_needs_path(self.sdir).exists())

        # Toggle needs off via ui_update_features -> res["needs"] is None
        r_off = ui_update_features(scenario="oakwood", lifesim_config={"needs": False})
        self.assertIsNone(r_off.structured_content["needs"])
        r_on = ui_update_features(scenario="oakwood", lifesim_config={"needs": True})
        self.assertTrue(r_on.structured_content["needs"]["enabled"])
        self.assertFalse(sim_needs_path(self.sdir).exists())

        # Quick recovery click via app-only tool ui_perform_recovery_action
        adjust_needs("oakwood", set_values={"energy": 40, "hunger": 20}, vault_path=str(self.vault))
        ui_res = ui_perform_recovery_action(scenario="oakwood", action="eat")
        sc = ui_res.structured_content
        self.assertTrue(sc["ok"])
        self.assertEqual(sc["action"], "eat")
        self.assertEqual(sc["state"]["time"], "09:30")
        self.assertEqual(sc["needs"]["tracks_by_id"]["hunger"]["value"], 65)
        self.assertEqual(sc["needs"]["tracks_by_id"]["hunger"]["status"], "ok")

        # Verify ui/app.html gating, quick recovery actions, snapshot key, and JS syntax via node --check
        ui_html = (PLUGIN_ROOT / "ui" / "app.html").read_text(encoding="utf-8")
        self.assertIn('id="needsStrip" class="needs-strip" style="display:none;"', ui_html)
        self.assertIn("ov.lifesim_config?.modules?.needs !== false", ui_html)
        self.assertIn("ui_perform_recovery_action", ui_html)
        self.assertIn("['eat', 'nap', 'sleep', 'relax']", ui_html)
        snap_fn = ui_html.split("function computeSnapshotKey")[1].split("function markAwaitingNarrator")[0]
        self.assertIn("active.needs?.tracks", snap_fn)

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

    def test_server_reexports_and_fast_hook_import_isolation(self) -> None:
        self.assertTrue(callable(server.get_needs))
        self.assertTrue(callable(server.adjust_needs))
        self.assertTrue(callable(server.perform_recovery_action))

        env = dict(os.environ, TAVERN_HOOK_FAST_IMPORT="1")
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import sys, tavern_lite.sessions, tavern_lite.world; "
                    "assert 'tavern_lite.sim' not in sys.modules "
                    "and 'tavern_lite.sim.needs' not in sys.modules"
                ),
            ],
            cwd=str(PLUGIN_ROOT),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_multiday_world_clock_skip_normalizes_instead_of_starving(self) -> None:
        adjust_needs(
            "oakwood",
            set_values={"energy": 20, "mood": 88, "hunger": 15},
            vault_path=str(self.vault),
        )
        st = update_world_state(
            "oakwood",
            date="2026-10-18",
            day_of_week="Sunday",
            time="09:00",
            vault_path=str(self.vault),
        )
        self.assertIn("needs_tick", st)
        self.assertEqual(st["needs_tick"]["mode"], "multiday_baseline")
        self.assertEqual(st["needs_tick"]["after"], {"energy": 80, "mood": 88, "hunger": 80})
        self.assertEqual(st["needs_tick"]["low_cues"], [])
        reloaded = get_needs("oakwood", vault_path=str(self.vault))
        self.assertEqual(reloaded["tracks_by_id"]["energy"]["value"], 80)
        self.assertEqual(reloaded["tracks_by_id"]["mood"]["value"], 88)
        self.assertEqual(reloaded["tracks_by_id"]["hunger"]["value"], 80)
        self.assertFalse(reloaded["has_low_needs"])


if __name__ == "__main__":
    unittest.main()
