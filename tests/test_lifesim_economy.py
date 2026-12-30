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
    ui_pay_bill,
    ui_update_features,
    ui_work_shift,
)
from tavern_lite.lorebook import upsert_entry  # noqa: E402
from tavern_lite.scenarios import create_scenario  # noqa: E402
from tavern_lite.sim import (  # noqa: E402
    DEFAULT_MAX_TRANSACTIONS,
    add_bill,
    add_job,
    adjust_cash,
    advance_due_date,
    configure_lifesim,
    evaluate_overdue_bills,
    format_money,
    get_economy_state,
    get_needs,
    load_economy,
    normalize_money,
    pay_bill,
    register_economy_travel_hook,
    set_npc_schedule,
    sim_dir,
    sim_economy_path,
    travel_to,
    upsert_location,
    work_shift,
)
from tavern_lite.world import get_world_state, update_world_state  # noqa: E402


class TestEconomyHelpers(unittest.TestCase):
    def test_money_normalization_and_formatting(self) -> None:
        self.assertEqual(normalize_money(100), 100)
        self.assertIsInstance(normalize_money(100.0), int)
        self.assertEqual(normalize_money(100.0), 100)
        self.assertEqual(normalize_money(12.345), 12.35)
        self.assertEqual(normalize_money(-0.0), 0)
        self.assertIsInstance(normalize_money(-0.0), int)
        self.assertEqual(format_money(120), "$120")
        self.assertEqual(format_money(12.5), "$12.50")
        self.assertEqual(format_money(-45.5, "€"), "-€45.50")
        self.assertEqual(format_money(0), "$0")

        with self.assertRaises(ValueError):
            normalize_money(True)
        with self.assertRaises(ValueError):
            normalize_money("50")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            normalize_money(float("nan"))

    def test_advance_due_date_recurrences_and_month_end_clamping(self) -> None:
        # Weekly & biweekly
        self.assertEqual(advance_due_date("2026-10-13", "weekly"), "2026-10-20")
        self.assertEqual(advance_due_date("2026-10-13", "biweekly"), "2026-10-27")
        self.assertEqual(advance_due_date("2026-10-13", "once"), "2026-10-13")

        # Monthly with month-end clamping (non-leap & leap years + Dec -> Jan)
        self.assertEqual(advance_due_date("2026-01-31", "monthly"), "2026-02-28")
        self.assertEqual(advance_due_date("2028-01-31", "monthly"), "2028-02-29")
        self.assertEqual(advance_due_date("2026-03-31", "monthly"), "2026-04-30")
        self.assertEqual(advance_due_date("2026-12-31", "monthly"), "2027-01-31")
        self.assertEqual(advance_due_date("2026-10-01", "monthly"), "2026-11-01")

        with self.assertRaises(ValueError):
            advance_due_date("2026-10-01", "yearly")
        with self.assertRaises(ValueError):
            advance_due_date("not-a-date", "monthly")


class TestLifeSimEconomyEngine(unittest.TestCase):
    def setUp(self) -> None:
        register_economy_travel_hook()
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self._tmp.name) / "vault"
        self._prev_env = os.environ.get("TAVERN_VAULT_PATH")
        os.environ["TAVERN_VAULT_PATH"] = str(self.vault)
        _vault()

        create_scenario(
            slug="oakwood",
            title="Oakwood",
            premise="A coastal town with bills to pay.",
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

    def _seed_map_and_coworker(self) -> None:
        upsert_location(
            "oakwood",
            location_id="apartment",
            name="Apartment",
            open_hours="24/7",
            vault_path=str(self.vault),
        )
        upsert_location(
            "oakwood",
            location_id="harbor-cafe",
            name="Harbor Cafe",
            travel_minutes=20,
            open_hours="07:00-22:00",
            rooms=[{"id": "counter", "name": "Counter"}],
            vault_path=str(self.vault),
        )
        upsert_entry(
            scenario="oakwood",
            category="cast",
            slug="maya-lin",
            title="Maya Lin",
            body="Warm-hearted shift lead at Harbor Cafe.",
            frontmatter={"type": "npc", "status": "active", "name": "Maya Lin"},
            vault_path=str(self.vault),
        )
        set_npc_schedule(
            "oakwood",
            "maya-lin",
            schedule={
                "daily": [
                    {
                        "hours": "08:00-17:00",
                        "location": "harbor-cafe",
                        "room": "counter",
                        "activity": "pulling espresso shots",
                        "visibility": "public_shift",
                    }
                ]
            },
            vault_path=str(self.vault),
        )

    def test_get_economy_state_read_only_and_hand_authored_yaml(self) -> None:
        self.assertFalse(sim_economy_path(self.sdir).exists())
        st = get_economy_state("oakwood", vault_path=str(self.vault))
        self.assertTrue(st["ok"])
        self.assertTrue(st["enabled"])
        self.assertFalse(st["exists"])
        self.assertIsNone(st["economy_path"])
        self.assertEqual(st["currency"], "$")
        self.assertEqual(st["cash"], 0)
        self.assertEqual(st["bills"], [])
        self.assertIsNone(st["next_bill"])
        self.assertEqual(st["overdue_bills"], [])
        self.assertEqual(st["jobs"], [])
        self.assertEqual(st["transactions"], [])
        self.assertFalse(sim_economy_path(self.sdir).exists())

        # Hand-authored dict-style sim/economy.yaml preserves extra metadata
        raw_yaml = {
            "version": 1,
            "currency": "£",
            "cash": 250.5,
            "custom_note": "gm-authored",
            "bills": {
                "flat-rent": {"name": "Flat Rent", "amount": 600, "due_date": "2026-10-20", "recurrence": "monthly"},
            },
            "jobs": {
                "bookshop": {"title": "Bookshop Clerk", "pay": 75, "minutes": 180},
            },
        }
        sim_economy_path(self.sdir).parent.mkdir(parents=True, exist_ok=True)
        sim_economy_path(self.sdir).write_text(yaml.safe_dump(raw_yaml, sort_keys=False), encoding="utf-8")
        loaded = load_economy(self.sdir)
        self.assertEqual(loaded["custom_note"], "gm-authored")
        self.assertEqual(loaded["currency"], "£")
        self.assertEqual(loaded["cash"], 250.5)
        self.assertEqual(loaded["bills"][0]["id"], "flat-rent")
        self.assertEqual(loaded["jobs"][0]["id"], "bookshop")

        # Adjusting cash preserves extra root metadata
        adjust_cash("oakwood", 10, reason="tip jar", category="tip", vault_path=str(self.vault))
        persisted = yaml.safe_load(sim_economy_path(self.sdir).read_text(encoding="utf-8"))
        self.assertEqual(persisted["custom_note"], "gm-authored")
        self.assertEqual(persisted["cash"], 260.5)

    def test_adjust_cash_and_bounded_transaction_ledger(self) -> None:
        r1 = adjust_cash("oakwood", 100, reason="starting cash", category="starting", vault_path=str(self.vault))
        self.assertTrue(r1["ok"])
        self.assertEqual(r1["old_cash"], 0)
        self.assertEqual(r1["cash"], 100)
        self.assertEqual(r1["transaction"]["balance_after"], 100)
        self.assertEqual(r1["transaction"]["date"], "2026-10-13")
        self.assertEqual(r1["transaction"]["time"], "09:00")

        # allow_negative=False blocks overdraft
        with self.assertRaises(ValueError):
            adjust_cash("oakwood", -150, reason="splurge", allow_negative=False, vault_path=str(self.vault))
        self.assertEqual(get_economy_state("oakwood", vault_path=str(self.vault))["cash"], 100)

        # allow_negative=True permits overdraft
        r2 = adjust_cash("oakwood", -125.5, reason="car tow", category="emergency", allow_negative=True, vault_path=str(self.vault))
        self.assertEqual(r2["cash"], -25.5)
        self.assertEqual(r2["cash_formatted"], "-$25.50")

        # Ledger stays bounded to DEFAULT_MAX_TRANSACTIONS (100)
        for i in range(105):
            adjust_cash("oakwood", 1, reason=f"tx-{i}", category="misc", vault_path=str(self.vault))
        disk_econ = load_economy(self.sdir)
        self.assertEqual(len(disk_econ["transactions"]), DEFAULT_MAX_TRANSACTIONS)
        self.assertEqual(disk_econ["transactions"][-1]["memo"], "tx-104")
        self.assertEqual(disk_econ["transactions"][0]["memo"], "tx-5")

    def test_bills_recurring_onetime_month_end_and_payment(self) -> None:
        adjust_cash("oakwood", 1200, reason="savings", category="starting", vault_path=str(self.vault))

        b_rent = add_bill(
            "oakwood",
            name="Rent",
            amount=850,
            due_date="2026-01-31",
            recurrence="monthly",
            overdue_clock="Eviction Warning",
            clock_segments=4,
            vault_path=str(self.vault),
        )
        self.assertEqual(b_rent["action"], "created")
        self.assertEqual(b_rent["bill"]["id"], "rent")
        self.assertEqual(b_rent["bill"]["overdue_clock"], "Eviction Warning")

        b_gym = add_bill(
            "oakwood",
            name="Gym Dues",
            amount=40,
            due_date="2026-10-15",
            recurrence="weekly",
            vault_path=str(self.vault),
        )
        self.assertEqual(b_gym["bill"]["status"], "upcoming")

        b_fine = add_bill(
            "oakwood",
            name="Parking Ticket",
            amount=60,
            due_date="2026-10-13",
            recurrence="once",
            vault_path=str(self.vault),
        )
        self.assertEqual(b_fine["bill"]["status"], "due")

        # Pay monthly bill -> advances Jan 31 to Feb 28 (month-end clamping!)
        p_rent = pay_bill("oakwood", "rent", vault_path=str(self.vault))
        self.assertTrue(p_rent["ok"])
        self.assertEqual(p_rent["previous_due_date"], "2026-01-31")
        self.assertEqual(p_rent["next_due_date"], "2026-02-28")
        self.assertEqual(p_rent["cash"], 350)
        self.assertEqual(p_rent["transaction"]["amount"], -850)
        self.assertEqual(p_rent["transaction"]["category"], "bill")

        # Pay weekly bill -> advances +7 days
        p_gym = pay_bill("oakwood", "gym-dues", vault_path=str(self.vault))
        self.assertEqual(p_gym["next_due_date"], "2026-10-22")
        self.assertEqual(p_gym["bill"]["status"], "upcoming")
        self.assertEqual(p_gym["cash"], 310)

        # Pay one-time bill -> marked paid; cannot pay a second time
        p_fine = pay_bill("oakwood", "parking-ticket", vault_path=str(self.vault))
        self.assertEqual(p_fine["bill"]["status"], "paid")
        self.assertIsNone(p_fine["next_due_date"])
        self.assertEqual(p_fine["cash"], 250)
        with self.assertRaises(ValueError):
            pay_bill("oakwood", "parking-ticket", vault_path=str(self.vault))

        # Insufficient cash rejected unless allow_negative=True
        add_bill("oakwood", name="Big Repair", amount=500, due_date="2026-10-16", recurrence="once", vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            pay_bill("oakwood", "big-repair", allow_negative=False, vault_path=str(self.vault))
        p_neg = pay_bill("oakwood", "big-repair", allow_negative=True, vault_path=str(self.vault))
        self.assertEqual(p_neg["cash"], -250)

    def test_overdue_clock_ticking_idempotency_world_and_travel_hooks(self) -> None:
        self._seed_map_and_coworker()
        adjust_cash("oakwood", 1000, reason="bank", vault_path=str(self.vault))
        add_bill(
            "oakwood",
            name="Rent",
            amount=800,
            due_date="2026-10-14",
            recurrence="monthly",
            overdue_clock="Landlord Patience",
            clock_segments=4,
            vault_path=str(self.vault),
        )

        # Advancing to due date (2026-10-14) marks bill `due` with ZERO clock ticks
        st_due = update_world_state(
            "oakwood",
            date="2026-10-14",
            day_of_week="Wednesday",
            time="09:00",
            vault_path=str(self.vault),
        )
        self.assertIn("economy_bills", st_due)
        self.assertEqual(len(st_due["economy_bills"]["due_bills"]), 1)
        self.assertEqual(st_due["economy_bills"]["clocks_ticked"], [])
        self.assertEqual(get_world_state("oakwood", vault_path=str(self.vault)).get("clocks", []), [])
        self.assertNotIn("economy_bills", _read_yaml(self.sdir / "state.yaml"))

        # Advancing 1 day past due (2026-10-15) marks `overdue` and ticks consequence clock 1/4
        st_od = update_world_state(
            "oakwood",
            date="2026-10-15",
            day_of_week="Thursday",
            time="23:50",
            vault_path=str(self.vault),
        )
        self.assertEqual(len(st_od["economy_bills"]["clocks_ticked"]), 1)
        self.assertEqual(st_od["economy_bills"]["clocks_ticked"][0]["filled"], 1)
        clocks = get_world_state("oakwood", vault_path=str(self.vault))["clocks"]
        self.assertEqual(clocks[0], {"name": "Landlord Patience", "filled": 1, "segments": 4})

        # Repeated same-day call to evaluate_overdue_bills MUST be strictly idempotent (no double-tick!)
        dup = evaluate_overdue_bills(self.sdir, "2026-10-15")
        self.assertEqual(dup["clocks_ticked"], [])
        self.assertEqual(get_world_state("oakwood", vault_path=str(self.vault))["clocks"][0]["filled"], 1)

        # Midnight rollover via travel_to (23:50 + 20m -> 2026-10-16 00:10) ticks clock to 2/4!
        trip = travel_to("oakwood", "harbor-cafe", force=True, vault_path=str(self.vault))
        self.assertTrue(trip["ok"])
        self.assertTrue(trip["crossed_midnight"])
        self.assertEqual(trip["clock"]["date"], "2026-10-16")
        self.assertEqual(get_world_state("oakwood", vault_path=str(self.vault))["clocks"][0]["filled"], 2)

        # Paying the overdue bill resets status, advances due_date, and clears the overdue consequence clock
        paid = pay_bill("oakwood", "rent", vault_path=str(self.vault))
        self.assertEqual(paid["next_due_date"], "2026-11-14")
        self.assertEqual(paid["bill"]["status"], "upcoming")
        self.assertIsNone(paid["bill"]["last_overdue_tick_date"])
        self.assertEqual(paid["cleared_clock"], "Landlord Patience")
        self.assertEqual(get_world_state("oakwood", vault_path=str(self.vault))["clocks"], [])

    def test_work_shift_fast_skip_clock_pay_needs_friction_and_midnight_bills(self) -> None:
        # Write a custom `slice_of_life_friction` oracle table in scenario/oracles/ to verify exact lookup
        scen_oracles = self.sdir / "oracles"
        scen_oracles.mkdir(parents=True, exist_ok=True)
        (scen_oracles / "custom-friction.yaml").write_text(
            yaml.safe_dump(
                {
                    "name": "custom",
                    "tables": {
                        "slice_of_life_friction": {
                            "description": "Test friction table",
                            "entries": ["Espresso grinder jams mid-rush"],
                        }
                    },
                },
                sort_keys=False,
            ),
            encoding="utf-8",
        )

        j = add_job(
            "oakwood",
            title="Barista",
            pay=120,
            venue_id="harbor-cafe",
            room_id="counter",
            minutes=240,
            energy_cost=20,
            mood_delta=-5,
            hunger_delta=-10,
            schedule_hint="Mornings",
            vault_path=str(self.vault),
        )
        self.assertEqual(j["action"], "created")
        self.assertEqual(j["job"]["id"], "barista")

        res = work_shift(
            "oakwood",
            "barista",
            mode="fast_skip",
            friction_roll=True,
            vault_path=str(self.vault),
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["mode"], "fast_skip")
        self.assertEqual(res["pay"], 120)
        self.assertEqual(res["cash"], 120)
        self.assertEqual(res["minutes_elapsed"], 240)
        self.assertEqual(res["clock"], {"date": "2026-10-13", "day_of_week": "Tuesday", "time": "13:00"})
        self.assertFalse(res["crossed_midnight"])
        # Needs ticked via tick_needs_for_shift: 4h base decay (E-24, M-8, H-32) + shift extra (E-20, M-5, H-10)
        self.assertIsNotNone(res["needs_tick"])
        self.assertEqual(res["needs_tick"]["deltas"], {"energy": -44, "mood": -13, "hunger": -42})
        self.assertEqual(res["needs_tick"]["after"], {"energy": 36, "mood": 62, "hunger": 38})
        # Friction roll hit
        self.assertIsNotNone(res["friction_roll"])
        self.assertEqual(res["friction_roll"]["prompt"], "Espresso grinder jams mid-rush")

        # Test fallback to starter-vault `slice-of-life-friction.everyday_hiccup` when custom table absent
        (scen_oracles / "custom-friction.yaml").unlink()
        res_fb = work_shift("oakwood", "barista", mode="fast_skip", friction_roll=True, vault_path=str(self.vault))
        self.assertIsNotNone(res_fb["friction_roll"])
        self.assertIn("everyday_hiccup", res_fb["friction_roll"]["table"])
        self.assertTrue(len(res_fb["friction_roll"]["prompt"]) > 0)

        # Late-night shift crossing midnight evaluates overdue bills!
        add_bill("oakwood", name="Water Bill", amount=50, due_date="2026-10-13", recurrence="monthly", vault_path=str(self.vault))
        update_world_state("oakwood", time="22:00", vault_path=str(self.vault))
        res_night = work_shift("oakwood", "barista", mode="fast_skip", vault_path=str(self.vault))
        self.assertTrue(res_night["crossed_midnight"])
        self.assertEqual(res_night["clock"]["date"], "2026-10-14")
        self.assertEqual(res_night["clock"]["time"], "02:00")
        self.assertIsNotNone(res_night["overdue_bills_eval"])
        self.assertEqual(len(res_night["overdue_bills_eval"]["clocks_ticked"]), 1)
        self.assertEqual(res_night["overdue_bills_eval"]["clocks_ticked"][0]["bill_id"], "water-bill")

        # When sim.needs is disabled, fast_skip still works and needs_tick is None
        configure_lifesim("oakwood", needs=False, vault_path=str(self.vault))
        res_no_needs = work_shift("oakwood", "barista", mode="fast_skip", vault_path=str(self.vault))
        self.assertTrue(res_no_needs["ok"])
        self.assertIsNone(res_no_needs["needs_tick"])

    def test_work_shift_play_mode_mapped_and_unmapped(self) -> None:
        self._seed_map_and_coworker()
        add_job(
            "oakwood",
            title="Barista",
            pay=110,
            venue_id="harbor-cafe",
            room_id="counter",
            minutes=240,
            vault_path=str(self.vault),
        )
        add_job(
            "oakwood",
            title="Freelance Delivery",
            pay=65,
            venue_id="north-docks",
            minutes=120,
            vault_path=str(self.vault),
        )

        # Mapped venue: travels to Harbor Cafe (Counter), evaluates Maya Lin in here_now, does NOT pre-pay cash
        play_res = work_shift("oakwood", "barista", mode="play", vault_path=str(self.vault))
        self.assertTrue(play_res["ok"])
        self.assertEqual(play_res["mode"], "play")
        self.assertIsNotNone(play_res["travel"])
        self.assertEqual(play_res["location"], "Harbor Cafe — Counter")
        self.assertEqual(play_res["clock"]["time"], "09:20")
        self.assertEqual([n["slug"] for n in play_res["here_now"]], ["maya-lin"])
        self.assertIn("Barista", play_res["dispatch_prompt"])
        self.assertIn("Maya Lin", play_res["dispatch_prompt"])
        self.assertEqual(get_economy_state("oakwood", vault_path=str(self.vault))["cash"], 0)

        # Unmapped venue: updates state.yaml location directly without crashing
        play_unmapped = work_shift("oakwood", "freelance-delivery", mode="play", vault_path=str(self.vault))
        self.assertTrue(play_unmapped["ok"])
        self.assertIsNone(play_unmapped["travel"])
        self.assertEqual(play_unmapped["location"], "North Docks")
        self.assertEqual(play_unmapped["location_id"], "north-docks")
        self.assertEqual(get_world_state("oakwood", vault_path=str(self.vault))["location"], "North Docks")

        # Invalid mode raises ValueError
        with self.assertRaises(ValueError):
            work_shift("oakwood", "barista", mode="teleport", vault_path=str(self.vault))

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

        es = get_economy_state("classic-rp", vault_path=str(self.vault))
        self.assertFalse(es["enabled"])
        self.assertFalse(es["lifesim_enabled"])
        self.assertEqual(es["bills"], [])

        ev = evaluate_overdue_bills(classic_dir, "2026-10-20")
        self.assertTrue(ev["skipped"])
        self.assertFalse(ev["enabled"])

        st = update_world_state("classic-rp", date="2026-10-15", vault_path=str(self.vault))
        self.assertNotIn("economy_bills", st)

        dash = _build_dashboard_payload(scenario="classic-rp", vault_path=str(self.vault))
        self.assertNotIn("economy", dash["active"])

        for fn in (
            lambda: adjust_cash("classic-rp", 50, vault_path=str(self.vault)),
            lambda: add_bill("classic-rp", "Rent", 500, "2026-11-01", vault_path=str(self.vault)),
            lambda: pay_bill("classic-rp", "rent", vault_path=str(self.vault)),
            lambda: add_job("classic-rp", "Clerk", 80, vault_path=str(self.vault)),
            lambda: work_shift("classic-rp", "clerk", vault_path=str(self.vault)),
        ):
            with self.assertRaises(ValueError):
                fn()
        self.assertFalse(sim_dir(classic_dir).exists())

        # lifesim ON but sim.economy OFF
        configure_lifesim("oakwood", economy=False, vault_path=str(self.vault))
        self.assertFalse(sim_economy_path(self.sdir).exists())
        es_off = get_economy_state("oakwood", vault_path=str(self.vault))
        self.assertFalse(es_off["enabled"])
        self.assertTrue(es_off["lifesim_enabled"])
        dash_off = _build_dashboard_payload(scenario="oakwood", vault_path=str(self.vault))
        self.assertNotIn("economy", dash_off["active"])
        with self.assertRaises(ValueError):
            adjust_cash("oakwood", 10, vault_path=str(self.vault))
        self.assertFalse(sim_economy_path(self.sdir).exists())

    def test_hud_payload_ui_tools_app_html_gating_and_node_check(self) -> None:
        # Dashboard includes `economy` when lifesim & sim.economy enabled WITHOUT creating sim/economy.yaml
        dash = _build_dashboard_payload(scenario="oakwood", vault_path=str(self.vault))
        self.assertIn("economy", dash["active"])
        self.assertTrue(dash["active"]["economy"]["enabled"])
        self.assertEqual(dash["active"]["economy"]["cash"], 0)
        self.assertFalse(sim_economy_path(self.sdir).exists())

        # ui_update_features toggles economy cleanly
        r_off = ui_update_features(scenario="oakwood", lifesim_config={"economy": False})
        self.assertIsNone(r_off.structured_content["economy"])
        r_on = ui_update_features(scenario="oakwood", lifesim_config={"economy": True})
        self.assertTrue(r_on.structured_content["economy"]["enabled"])
        self.assertFalse(sim_economy_path(self.sdir).exists())

        # Seed job + bill and exercise ui_work_shift & ui_pay_bill
        add_job("oakwood", title="Barista", pay=150, minutes=180, vault_path=str(self.vault))
        add_bill("oakwood", name="Phone", amount=60, due_date="2026-10-15", recurrence="monthly", vault_path=str(self.vault))

        ui_shift = ui_work_shift(scenario="oakwood", job_id="barista", mode="fast_skip")
        sc_shift = ui_shift.structured_content
        self.assertTrue(sc_shift["ok"])
        self.assertEqual(sc_shift["economy"]["cash"], 150)
        self.assertEqual(sc_shift["state"]["time"], "12:00")
        self.assertIn("needs", sc_shift)
        self.assertLess(sc_shift["needs"]["tracks_by_id"]["energy"]["value"], 80)

        ui_pay = ui_pay_bill(scenario="oakwood", bill_id="phone")
        sc_pay = ui_pay.structured_content
        self.assertTrue(sc_pay["ok"])
        self.assertEqual(sc_pay["economy"]["cash"], 90)
        self.assertEqual(sc_pay["economy"]["next_bill"]["due_date"], "2026-11-15")

        ui_play = ui_work_shift(scenario="oakwood", job_id="barista", mode="play")
        sc_play = ui_play.structured_content
        self.assertTrue(sc_play["ok"])
        self.assertEqual(sc_play["mode"], "play")
        self.assertIn("dispatch_prompt", sc_play)

        # Verify ui/app.html gating, controls, snapshot key, and JS syntax via node --check
        ui_html = (PLUGIN_ROOT / "ui" / "app.html").read_text(encoding="utf-8")
        self.assertIn('id="economyStrip" class="economy-strip" style="display:none;"', ui_html)
        self.assertIn("ov.lifesim_config?.modules?.economy !== false", ui_html)
        self.assertIn("ui_pay_bill", ui_html)
        self.assertIn("ui_work_shift", ui_html)
        self.assertIn('data-shift-mode="fast_skip"', ui_html)
        self.assertIn('data-shift-mode="play"', ui_html)
        snap_fn = ui_html.split("function computeSnapshotKey")[1].split("function markAwaitingNarrator")[0]
        self.assertIn("active.economy", snap_fn)

        # Ensure #economyStrip sits right below #needsStrip inside #sceneBanner
        idx_needs = ui_html.index('id="needsStrip"')
        idx_econ = ui_html.index('id="economyStrip"')
        self.assertLess(idx_needs, idx_econ)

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
        for attr in ("get_economy_state", "adjust_cash", "add_bill", "pay_bill", "add_job", "work_shift"):
            self.assertTrue(callable(getattr(server, attr)), f"server.{attr} missing or not callable")

        env = dict(os.environ, TAVERN_HOOK_FAST_IMPORT="1")
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import sys, tavern_lite.sessions, tavern_lite.world; "
                    "assert 'tavern_lite.sim' not in sys.modules "
                    "and 'tavern_lite.sim.economy' not in sys.modules"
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
