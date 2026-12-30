from __future__ import annotations

import base64
import json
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

from tavern_lite.core import _read_yaml, _vault, _write_yaml  # noqa: E402
from tavern_lite.hud import (  # noqa: E402
    _build_dashboard_payload,
    ui_load_dashboard,
    ui_pay_bill,
    ui_update_features,
    ui_work_shift,
)
from tavern_lite.lorebook import upsert_entry  # noqa: E402
from tavern_lite.scenarios import create_scenario  # noqa: E402
from tavern_lite.sim import (  # noqa: E402
    UNKNOWN_WHEREABOUTS_LABEL,
    add_bill,
    add_job,
    adjust_cash,
    adjust_relationship,
    build_phone_dashboard,
    configure_lifesim,
    set_npc_schedule,
    set_schedule_override,
    sim_config_path,
    sim_dir,
    sim_phone_dir,
    upsert_location,
)
from tavern_lite.world import update_world_state  # noqa: E402

_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+X2dIAAAAASUVORK5CYII="
)


class TestLifeSimPhoneDrawer(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self._tmp.name) / "vault"
        self._prev_env = os.environ.get("TAVERN_VAULT_PATH")
        os.environ["TAVERN_VAULT_PATH"] = str(self.vault)
        _vault()

        create_scenario(
            slug="cedarbay",
            title="Cedar Bay",
            premise="A breezy harbor town.",
            preset="life-sim",
            start_date="2026-10-13",
            day_of_week="Tuesday",
            start_time="10:00",
            location="Apartment — Studio",
            vault_path=str(self.vault),
        )
        self.sdir = self.vault / "scenarios" / "cedarbay"

    def tearDown(self) -> None:
        if self._prev_env is None:
            os.environ.pop("TAVERN_VAULT_PATH", None)
        else:
            os.environ["TAVERN_VAULT_PATH"] = self._prev_env
        self._tmp.cleanup()

    def _seed_world_cast_and_economy(self) -> None:
        upsert_location(
            "cedarbay",
            location_id="apartment",
            name="Apartment",
            district="Old Quarter",
            open_hours="24/7",
            rooms=[
                {"id": "studio", "name": "Studio"},
                {"id": "balcony", "name": "Balcony"},
            ],
            vault_path=str(self.vault),
        )
        upsert_location(
            "cedarbay",
            location_id="corner-roastery",
            name="Corner Roastery",
            district="Harbor",
            open_hours="07:00-18:00",
            vault_path=str(self.vault),
        )
        upsert_location(
            "cedarbay",
            location_id="pier-warehouse",
            name="Pier Warehouse",
            district="Harbor",
            open_hours="24/7",
            vault_path=str(self.vault),
        )

        # PC card (must NEVER appear in contacts)
        upsert_entry(
            "cedarbay",
            category="cast",
            slug="jordan",
            title="Jordan",
            frontmatter={"type": "pc", "status": "active", "name": "Jordan"},
            body="The player character.",
            vault_path=str(self.vault),
        )

        # Inactive NPC (must NEVER appear in contacts)
        upsert_entry(
            "cedarbay",
            category="cast",
            slug="old-captain",
            title="Old Captain",
            frontmatter={"type": "npc", "status": "archived", "name": "Old Captain"},
            body="Moved away years ago.",
            vault_path=str(self.vault),
        )

        # NPC 1: Here at PC's venue (different room), with portrait + GM Secrets
        upsert_entry(
            "cedarbay",
            category="cast",
            slug="nora-quinn",
            title="Nora Quinn",
            frontmatter={
                "type": "npc",
                "status": "active",
                "name": "Nora Quinn",
                "role": "Graphic Designer",
                "relationship_to_pc": "Roommate",
            },
            body=(
                "## Profile\nCreative roommate who sketches at dawn.\n\n"
                "## GM Secrets\nSECRET_TOKEN_NORA_9991: Secretly planning a surprise move.\n"
            ),
            vault_path=str(self.vault),
        )
        adjust_relationship(
            "cedarbay",
            "nora-quinn",
            set_friendship=68,
            set_romance=24,
            contact_date="2026-10-12",
            vault_path=str(self.vault),
        )
        set_npc_schedule(
            "cedarbay",
            "nora-quinn",
            schedule={
                "daily": [
                    {
                        "hours": "08:00-12:00",
                        "location": "apartment",
                        "room": "balcony",
                        "activity": "Watering plants",
                        "visibility": "household",
                    }
                ]
            },
            vault_path=str(self.vault),
        )
        portraits_dir = self.sdir / "assets" / "portraits"
        portraits_dir.mkdir(parents=True, exist_ok=True)
        (portraits_dir / "nora-quinn.png").write_bytes(_TINY_PNG)

        # NPC 2: Public shift off-screen (known whereabouts)
        upsert_entry(
            "cedarbay",
            category="cast",
            slug="theo-park",
            title="Theo Park",
            frontmatter={
                "type": "npc",
                "status": "active",
                "name": "Theo Park",
                "role": "Head Barista",
                "relationship_to_pc": "Friend",
            },
            body="Runs the espresso bar on the pier.\n\n## GM Secrets\nSECRET_TOKEN_THEO_8882: Owes the supplier.\n",
            vault_path=str(self.vault),
        )
        adjust_relationship(
            "cedarbay",
            "theo-park",
            set_friendship=45,
            set_romance=5,
            contact_date="2026-10-10",
            vault_path=str(self.vault),
        )
        set_npc_schedule(
            "cedarbay",
            "theo-park",
            schedule={
                "daily": [
                    {
                        "hours": "07:00-15:00",
                        "location": "corner-roastery",
                        "activity": "Pulling espresso shots",
                        "visibility": "public_shift",
                    }
                ]
            },
            vault_path=str(self.vault),
        )

        # NPC 3: Private off-screen NPC (Fog of War MUST hide location unless gm_reveal=True)
        upsert_entry(
            "cedarbay",
            category="cast",
            slug="iris-cole",
            title="Iris Cole",
            frontmatter={
                "type": "npc",
                "status": "active",
                "name": "Iris Cole",
                "role": "Courier",
                "relationship_to_pc": "Acquaintance",
                "location": "Pier Warehouse",
            },
            body="Rarely shares her whereabouts.\n\n## GM Secrets\nSECRET_TOKEN_IRIS_7773: Meeting a fence.\n",
            vault_path=str(self.vault),
        )
        adjust_relationship(
            "cedarbay",
            "iris-cole",
            set_friendship=25,
            set_romance=0,
            contact_date="2026-10-05",
            vault_path=str(self.vault),
        )
        set_npc_schedule(
            "cedarbay",
            "iris-cole",
            schedule={
                "daily": [
                    {
                        "hours": "08:00-14:00",
                        "location": "pier-warehouse",
                        "activity": "Checking crates",
                        "visibility": "private",
                    }
                ]
            },
            vault_path=str(self.vault),
        )

    def test_isolation_read_only_and_fast_import(self) -> None:
        # 1. Non-Life-Sim scenario: no sim payload, zero sim/ files
        create_scenario(
            slug="classic-story",
            title="Classic Story",
            premise="No life-sim.",
            preset="living-world",
            vault_path=str(self.vault),
        )
        classic_dir = self.vault / "scenarios" / "classic-story"
        self.assertFalse(sim_dir(classic_dir).exists())
        dash_classic = _build_dashboard_payload(scenario="classic-story", vault_path=str(self.vault))
        self.assertNotIn("sim", dash_classic["active"])
        disabled_phone = build_phone_dashboard(classic_dir, "classic-story", self.vault)
        self.assertFalse(disabled_phone["enabled"])
        self.assertFalse(disabled_phone["lifesim_enabled"])
        self.assertFalse(sim_dir(classic_dir).exists())
        self.assertFalse(sim_phone_dir(classic_dir).exists())

        # 2. Life-Sim enabled with phone=True: read-only, NEVER creates sim/phone/
        self.assertFalse(sim_phone_dir(self.sdir).exists())
        dash_on = ui_load_dashboard(scenario="cedarbay").structured_content
        self.assertIn("sim", dash_on["active"])
        self.assertIn("phone", dash_on["active"]["sim"])
        self.assertTrue(dash_on["active"]["sim"]["phone"]["enabled"])
        self.assertFalse(sim_phone_dir(self.sdir).exists())

        # 3. Life-Sim enabled with phone=False: sim.phone omitted completely
        upd = ui_update_features(scenario="cedarbay", lifesim_config={"phone": False}).structured_content
        self.assertIn("sim", upd)
        self.assertNotIn("phone", upd["sim"])
        dash_off = ui_load_dashboard(scenario="cedarbay").structured_content
        self.assertNotIn("phone", dash_off["active"]["sim"])
        phone_off = build_phone_dashboard(self.sdir, "cedarbay", self.vault)
        self.assertFalse(phone_off["enabled"])
        self.assertFalse(sim_phone_dir(self.sdir).exists())

        # 4. TAVERN_HOOK_FAST_IMPORT=1 must NOT import tavern_lite.sim or tavern_lite.sim.phone
        env = dict(os.environ)
        env["TAVERN_HOOK_FAST_IMPORT"] = "1"
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys, tavern_lite; "
                "assert 'tavern_lite.sim' not in sys.modules; "
                "assert 'tavern_lite.sim.phone' not in sys.modules; "
                "print('CLEAN')",
            ],
            cwd=str(PLUGIN_ROOT),
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(proc.stdout.strip(), "CLEAN")

    def test_contacts_relationships_fog_of_war_and_zero_gm_secrets(self) -> None:
        self._seed_world_cast_and_economy()

        phone = build_phone_dashboard(self.sdir, "cedarbay", self.vault, gm_reveal=False)
        self.assertTrue(phone["enabled"])
        self.assertFalse(sim_phone_dir(self.sdir).exists())

        contacts = phone["contacts"]
        slugs = [c["slug"] for c in contacts]
        self.assertEqual(slugs, ["iris-cole", "nora-quinn", "theo-park"])
        self.assertNotIn("jordan", slugs)
        self.assertNotIn("old-captain", slugs)

        by_slug = {c["slug"]: c for c in contacts}

        # Nora: here at PC venue, has portrait, Close Friend / Spark
        nora = by_slug["nora-quinn"]
        self.assertEqual(nora["rel_path"], "cast/nora-quinn.md")
        self.assertEqual(nora["role"], "Graphic Designer")
        self.assertEqual(nora["relationship_to_pc"], "Roommate")
        self.assertTrue(nora["portrait_available"])
        self.assertEqual(nora["avatar_initial"], "N")
        self.assertEqual(nora["friendship"], 68)
        self.assertEqual(nora["friendship_tier"], "Close Friend")
        self.assertEqual(nora["romance"], 24)
        self.assertEqual(nora["romance_tier"], "Spark")
        self.assertEqual(nora["last_contact_date"], "2026-10-12")
        self.assertTrue(nora["whereabouts_known"])
        self.assertTrue(nora["at_pc_location"])
        self.assertEqual(nora["whereabouts_status"], "here")
        self.assertIn("Apartment", nora["whereabouts"])
        self.assertIn("Balcony", nora["whereabouts"])

        # Theo: off-screen public_shift -> known whereabouts
        theo = by_slug["theo-park"]
        self.assertFalse(theo["portrait_available"])
        self.assertTrue(theo["whereabouts_known"])
        self.assertFalse(theo["at_pc_location"])
        self.assertEqual(theo["whereabouts_status"], "known")
        self.assertEqual(theo["whereabouts"], "Corner Roastery")
        self.assertEqual(theo["friendship_tier"], "Friendly")
        self.assertEqual(theo["romance_tier"], "Platonic")

        # Iris: off-screen private -> MUST be hidden under Fog of War!
        iris = by_slug["iris-cole"]
        self.assertFalse(iris["whereabouts_known"])
        self.assertEqual(iris["whereabouts"], UNKNOWN_WHEREABOUTS_LABEL)
        self.assertEqual(iris["whereabouts_status"], "unknown")
        self.assertIsNone(iris["whereabouts_location"])
        self.assertFalse(iris["fog_revealed_by_gm"])

        # Never leak hidden location or GM Secrets anywhere in serialized payload
        serialized_player = json.dumps(phone)
        self.assertNotIn("Pier Warehouse", serialized_player)
        self.assertNotIn("SECRET_TOKEN_NORA_9991", serialized_player)
        self.assertNotIn("SECRET_TOKEN_THEO_8882", serialized_player)
        self.assertNotIn("SECRET_TOKEN_IRIS_7773", serialized_player)

        # With gm_reveal=True: Iris's whereabouts are revealed, STILL zero GM Secrets!
        phone_gm = build_phone_dashboard(self.sdir, "cedarbay", self.vault, gm_reveal=True)
        iris_gm = {c["slug"]: c for c in phone_gm["contacts"]}["iris-cole"]
        self.assertTrue(iris_gm["whereabouts_known"])
        self.assertTrue(iris_gm["fog_revealed_by_gm"])
        self.assertEqual(iris_gm["whereabouts_status"], "gm_revealed")
        self.assertEqual(iris_gm["whereabouts"], "Pier Warehouse")
        serialized_gm = json.dumps(phone_gm)
        self.assertNotIn("SECRET_TOKEN_NORA_9991", serialized_gm)
        self.assertNotIn("SECRET_TOKEN_THEO_8882", serialized_gm)
        self.assertNotIn("SECRET_TOKEN_IRIS_7773", serialized_gm)

        # Relationships disabled -> meters gracefully None/empty
        cfg = _read_yaml(sim_config_path(self.sdir))
        cfg["relationships"] = {"enabled": False}
        _write_yaml(sim_config_path(self.sdir), cfg)
        phone_no_rel = build_phone_dashboard(self.sdir, "cedarbay", self.vault)
        self.assertFalse(phone_no_rel["submodules"]["relationships"])
        nora_no_rel = {c["slug"]: c for c in phone_no_rel["contacts"]}["nora-quinn"]
        self.assertIsNone(nora_no_rel["friendship"])
        self.assertIsNone(nora_no_rel["romance"])
        self.assertIsNone(nora_no_rel["friendship_tier"])
        self.assertIsNone(nora_no_rel["romance_tier"])
        self.assertIsNone(nora_no_rel["last_contact_date"])

    def test_bank_bills_transactions_pay_and_economy_disabled(self) -> None:
        adjust_cash("cedarbay", 500, reason="Opening balance", category="deposit", vault_path=str(self.vault))
        adjust_cash("cedarbay", -25, reason="Groceries", category="food", vault_path=str(self.vault))
        add_bill(
            "cedarbay",
            name="Rent",
            amount=300,
            due_date="2026-10-10",  # 3 days overdue (current date 2026-10-13)
            recurrence="monthly",
            vault_path=str(self.vault),
        )
        add_bill(
            "cedarbay",
            name="Phone Plan",
            amount=45,
            due_date="2026-10-13",  # due today
            recurrence="monthly",
            vault_path=str(self.vault),
        )
        add_bill(
            "cedarbay",
            name="Studio Insurance",
            amount=80,
            due_date="2026-10-20",  # upcoming
            recurrence="once",
            vault_path=str(self.vault),
        )

        phone = build_phone_dashboard(self.sdir, "cedarbay", self.vault)
        bank = phone["bank"]
        self.assertTrue(bank["enabled"])
        self.assertEqual(bank["currency"], "$")
        self.assertEqual(bank["cash"], 475)
        self.assertEqual(bank["cash_formatted"], "$475")
        self.assertEqual(phone["badges"]["overdue_bills_count"], 1)
        self.assertEqual(phone["badges"]["due_bills_count"], 1)

        # Bills sorted: overdue first, due today second, upcoming third
        self.assertEqual([b["id"] for b in bank["bills"]], ["rent", "phone-plan", "studio-insurance"])
        self.assertTrue(bank["bills"][0]["overdue"])
        self.assertEqual(bank["bills"][0]["days_until_due"], -3)
        self.assertFalse(bank["bills"][0]["paid"])
        self.assertTrue(bank["bills"][1]["due_today"])
        self.assertEqual(bank["bills"][2]["days_until_due"], 7)

        # Transactions sorted most recent first
        self.assertEqual(len(bank["transactions"]), 2)
        self.assertEqual(bank["transactions"][0]["memo"], "Groceries")
        self.assertEqual(bank["transactions"][0]["amount"], -25)
        self.assertEqual(bank["transactions"][1]["memo"], "Opening balance")

        # Trigger ui_pay_bill -> deducts cash, advances recurring rent, refreshes phone payload immediately
        pay_res = ui_pay_bill(scenario="cedarbay", bill_id="rent").structured_content
        self.assertTrue(pay_res["ok"])
        self.assertIn("phone", pay_res)
        refreshed_bank = pay_res["phone"]["bank"]
        self.assertEqual(refreshed_bank["cash"], 175)
        self.assertEqual(pay_res["phone"]["badges"]["overdue_bills_count"], 0)
        self.assertEqual(refreshed_bank["transactions"][0]["category"], "bill")
        self.assertIn("Rent", refreshed_bank["transactions"][0]["memo"])
        rent_bill = next(b for b in refreshed_bank["bills"] if b["id"] == "rent")
        self.assertEqual(rent_bill["due_date"], "2026-11-10")
        self.assertFalse(rent_bill["overdue"])

        # Disable economy sub-toggle -> Bank degrades gracefully
        configure_lifesim("cedarbay", economy=False, vault_path=str(self.vault))
        phone_no_econ = build_phone_dashboard(self.sdir, "cedarbay", self.vault)
        self.assertTrue(phone_no_econ["enabled"])
        self.assertFalse(phone_no_econ["bank"]["enabled"])
        self.assertEqual(phone_no_econ["bank"]["bills"], [])
        self.assertEqual(phone_no_econ["bank"]["transactions"], [])
        self.assertEqual(phone_no_econ["badges"]["overdue_bills_count"], 0)

    def test_calendar_merges_events_bills_shifts_and_active_overrides_chronologically(self) -> None:
        self._seed_world_cast_and_economy()

        # 1. Upcoming events in state.yaml (dated + undated)
        update_world_state(
            "cedarbay",
            add_upcoming_event="2026-10-15 19:30: Harbor Lantern Festival",
            vault_path=str(self.vault),
        )
        update_world_state(
            "cedarbay",
            add_upcoming_event="2026-10-13 18:00: Rooftop Dinner",
            vault_path=str(self.vault),
        )
        update_world_state(
            "cedarbay",
            add_upcoming_event="Call landlord about leaky sink",
            vault_path=str(self.vault),
        )

        # 2. Bills (overdue + upcoming)
        add_bill(
            "cedarbay",
            name="Electric Bill",
            amount=60,
            due_date="2026-10-11",  # overdue
            recurrence="monthly",
            vault_path=str(self.vault),
        )
        add_bill(
            "cedarbay",
            name="Internet",
            amount=55,
            due_date="2026-10-17",
            recurrence="monthly",
            vault_path=str(self.vault),
        )

        # 3. Job with recurring weekday shift (today is Tuesday 2026-10-13 -> next Wed is 2026-10-14)
        add_job(
            "cedarbay",
            title="Roastery Shift",
            venue_id="corner-roastery",
            pay=90,
            minutes=240,
            schedule_hint="Wed/Fri 09:00-13:00",
            vault_path=str(self.vault),
        )

        # 4. Active NPC override (known meetup -> included) & expired override (excluded) & private override (Fog of War)
        set_schedule_override(
            "cedarbay",
            "theo-park",
            location="corner-roastery",
            until="2026-10-13 16:00",
            reason="Tasting new coffee roast",
            visibility="meetup",
            vault_path=str(self.vault),
        )
        set_schedule_override(
            "cedarbay",
            "nora-quinn",
            location="apartment",
            until="2026-10-12 20:00",  # expired yesterday -> must NOT appear
            reason="Old expired errand",
            visibility="known",
            vault_path=str(self.vault),
        )
        set_schedule_override(
            "cedarbay",
            "iris-cole",
            location="pier-warehouse",
            until="2026-10-14 21:00",
            reason="Clandestine handoff",
            visibility="private",  # hidden under Fog of War unless gm_reveal=True
            vault_path=str(self.vault),
        )

        phone = build_phone_dashboard(self.sdir, "cedarbay", self.vault, gm_reveal=False)
        cal = phone["calendar"]

        # Verify all 4 categories present and expired/private excluded
        categories = {item["category"] for item in cal}
        self.assertEqual(categories, {"bill", "event", "shift", "meetup"})
        titles = [item["title"] for item in cal]
        self.assertFalse(any("Old expired errand" in t for t in titles))
        self.assertFalse(any("Clandestine handoff" in t for t in titles))

        # Verify exact chronological ordering:
        # 2026-10-11 (Electric Bill - overdue)
        # 2026-10-13 16:00 (Theo meetup)
        # 2026-10-13 18:00 (Rooftop Dinner)
        # 2026-10-14 09:00 (Roastery Shift)
        # 2026-10-15 19:30 (Harbor Lantern Festival)
        # 2026-10-17 (Internet bill)
        # None (Call landlord about leaky sink)
        dates_and_cats = [(item["date"], item["time"], item["category"]) for item in cal]
        self.assertEqual(
            dates_and_cats,
            [
                ("2026-10-11", None, "bill"),
                ("2026-10-13", "16:00", "meetup"),
                ("2026-10-13", "18:00", "event"),
                ("2026-10-14", "09:00", "shift"),
                ("2026-10-15", "19:30", "event"),
                ("2026-10-17", None, "bill"),
                (None, None, "event"),
            ],
        )
        self.assertTrue(cal[0]["overdue"])
        self.assertTrue(cal[1]["is_today"])
        self.assertEqual(cal[1]["npc_slug"], "theo-park")
        self.assertEqual(cal[1]["location"], "Corner Roastery")

        # With gm_reveal=True, Iris's private override appears on 2026-10-14 21:00
        phone_gm = build_phone_dashboard(self.sdir, "cedarbay", self.vault, gm_reveal=True)
        gm_titles = [item["title"] for item in phone_gm["calendar"]]
        self.assertTrue(any("Clandestine handoff" in t for t in gm_titles))

        # ui_work_shift also returns refreshed phone payload
        shift_res = ui_work_shift(scenario="cedarbay", job_id="roastery-shift", mode="fast_skip").structured_content
        self.assertTrue(shift_res["ok"])
        self.assertIn("phone", shift_res)
        self.assertEqual(shift_res["phone"]["bank"]["cash"], 90)

    def test_dashboard_serialization_and_app_html_contract_with_node_check(self) -> None:
        self._seed_world_cast_and_economy()
        add_bill(
            "cedarbay",
            name="Rent",
            amount=250,
            due_date="2026-10-12",
            recurrence="monthly",
            vault_path=str(self.vault),
        )

        dash = ui_load_dashboard(scenario="cedarbay").structured_content
        phone = dash["active"]["sim"]["phone"]
        self.assertTrue(phone["enabled"])
        self.assertEqual(phone["badges"]["contacts_count"], 3)
        self.assertEqual(phone["badges"]["overdue_bills_count"], 1)
        self.assertGreaterEqual(phone["badges"]["upcoming_events_count"], 1)
        self.assertFalse(sim_phone_dir(self.sdir).exists())

        # Verify app.html Phone Drawer markup, hooks, and valid JS via node --check
        ui_html = (PLUGIN_ROOT / "ui" / "app.html").read_text(encoding="utf-8")
        for marker in (
            'id="btnPhone"',
            'id="phoneDrawerOverlay"',
            'data-phone-tab="contacts"',
            'data-phone-tab="bank"',
            'data-phone-tab="calendar"',
            "Life-Sim Phone Drawer (#8)",
            "Messages (#9)",
            "Social Feed (#10)",
            "simPhone:",
            "renderPhoneDrawer",
        ):
            self.assertIn(marker, ui_html)

        scripts = re.findall(r"<script[^>]*>(.*?)</script>", ui_html, flags=re.S)
        app_js = max(scripts, key=len)
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as tf:
            tf.write(app_js)
            js_path = tf.name
        try:
            proc = subprocess.run(["node", "--check", js_path], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, msg=f"node --check failed:\n{proc.stderr}")
        finally:
            os.unlink(js_path)


if __name__ == "__main__":
    unittest.main()
