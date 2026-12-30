from __future__ import annotations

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

from tavern_lite.core import _read_yaml, _split_frontmatter, _vault, _write_yaml  # noqa: E402
from tavern_lite.hud import (  # noqa: E402
    ui_load_dashboard,
    ui_mark_text_read,
    ui_send_text,
)
from tavern_lite.lorebook import upsert_entry  # noqa: E402
from tavern_lite.scenarios import create_scenario  # noqa: E402
from tavern_lite.sim import (  # noqa: E402
    append_npc_text,
    build_phone_dashboard,
    build_texts_dashboard,
    configure_lifesim,
    evaluate_presence_snapshot,
    get_text_threads,
    mark_thread_read,
    send_text,
    set_npc_schedule,
    sim_config_path,
    sim_dir,
    sim_phone_dir,
    sim_texts_path,
    upsert_location,
)


class TestLifeSimPhoneTexts(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self._tmp.name) / "vault"
        self._prev_env = os.environ.get("TAVERN_VAULT_PATH")
        os.environ["TAVERN_VAULT_PATH"] = str(self.vault)
        _vault()

        create_scenario(
            slug="harborview",
            title="Harborview",
            premise="A sunlit coastal district.",
            preset="life-sim",
            start_date="2026-10-13",
            day_of_week="Tuesday",
            start_time="10:30",
            location="Apartment — Living Room",
            vault_path=str(self.vault),
        )
        self.sdir = self.vault / "scenarios" / "harborview"

    def tearDown(self) -> None:
        if self._prev_env is None:
            os.environ.pop("TAVERN_VAULT_PATH", None)
        else:
            os.environ["TAVERN_VAULT_PATH"] = self._prev_env
        self._tmp.cleanup()

    def _seed_map_and_cast(self) -> None:
        upsert_location(
            "harborview",
            location_id="apartment",
            name="Apartment",
            district="Old Quarter",
            open_hours="24/7",
            rooms=[{"id": "living-room", "name": "Living Room"}],
            vault_path=str(self.vault),
        )
        upsert_location(
            "harborview",
            location_id="corner-roastery",
            name="Corner Roastery",
            district="Harbor",
            open_hours="07:00-18:00",
            rooms=[{"id": "patio", "name": "Patio"}],
            vault_path=str(self.vault),
        )
        upsert_location(
            "harborview",
            location_id="pier-warehouse",
            name="Pier Warehouse",
            district="Harbor",
            open_hours="24/7",
            vault_path=str(self.vault),
        )

        # PC card (cannot be texted)
        upsert_entry(
            "harborview",
            category="cast",
            slug="alex-mercer",
            title="Alex Mercer",
            frontmatter={"type": "pc", "status": "active", "name": "Alex Mercer"},
            body="The player character.",
            vault_path=str(self.vault),
        )

        # Archived NPC (cannot be texted)
        upsert_entry(
            "harborview",
            category="cast",
            slug="retired-skipper",
            title="Retired Skipper",
            frontmatter={"type": "npc", "status": "archived", "name": "Retired Skipper"},
            body="Moved inland.",
            vault_path=str(self.vault),
        )

        # Active NPC 1: Private off-screen NPC (hidden under Fog of War initially)
        upsert_entry(
            "harborview",
            category="cast",
            slug="claire-bennett",
            title="Claire Bennett",
            frontmatter={
                "type": "npc",
                "status": "active",
                "name": "Claire Bennett",
                "aliases": ["Claire"],
                "role": "Archivist",
                "relationship_to_pc": "Friend",
                "friendship": 55,
                "romance": 10,
                "last_contact_date": "2026-10-01",
            },
            body=(
                "## Voice & Vibe\nDry humor, crisp texts.\n\n"
                "## GM Secrets\nSECRET_CLAIRE_TOKEN_4421: Holds a spare harbor key.\n"
            ),
            vault_path=str(self.vault),
        )
        set_npc_schedule(
            "harborview",
            "claire-bennett",
            schedule={
                "daily": [
                    {
                        "hours": "08:00-16:00",
                        "location": "pier-warehouse",
                        "activity": "Cataloging boxes",
                        "visibility": "private",
                    }
                ]
            },
            vault_path=str(self.vault),
        )

        # Active NPC 2
        upsert_entry(
            "harborview",
            category="cast",
            slug="devon-cho",
            title="Devon Cho",
            frontmatter={
                "type": "npc",
                "status": "active",
                "name": "Devon Cho",
                "role": "Mechanic",
                "relationship_to_pc": "Neighbor",
                "friendship": 40,
                "romance": 0,
                "last_contact_date": "2026-10-02",
            },
            body="## Voice & Vibe\nShort lowercase texts.\n",
            vault_path=str(self.vault),
        )

    def test_isolation_gating_read_only_and_fast_import(self) -> None:
        # 1. Non-Life-Sim scenario: strictly gated, creates ZERO files
        create_scenario(
            slug="classic-rp",
            title="Classic RP",
            premise="Standard non-Life-Sim story.",
            preset="living-world",
            vault_path=str(self.vault),
        )
        classic_dir = self.vault / "scenarios" / "classic-rp"
        upsert_entry(
            "classic-rp",
            category="cast",
            slug="sam-reed",
            title="Sam Reed",
            frontmatter={"type": "npc", "status": "active", "name": "Sam Reed"},
            body="Friend.",
            vault_path=str(self.vault),
        )

        self.assertFalse(sim_dir(classic_dir).exists())
        res_off = get_text_threads("classic-rp", vault_path=str(self.vault))
        self.assertTrue(res_off["ok"])
        self.assertFalse(res_off["enabled"])
        self.assertEqual(res_off["threads"], [])
        self.assertEqual(res_off["unread_count"], 0)

        dash_off = build_texts_dashboard(classic_dir)
        self.assertFalse(dash_off["enabled"])
        self.assertEqual(dash_off["threads"], [])

        with self.assertRaises(ValueError):
            send_text("classic-rp", "sam-reed", "Hey", vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            append_npc_text("classic-rp", "sam-reed", "Hi", vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            mark_thread_read(classic_dir, "sam-reed")

        self.assertFalse(sim_dir(classic_dir).exists())
        self.assertFalse(sim_phone_dir(classic_dir).exists())

        # 2. Life-Sim enabled with phone=True: read-only calls create ZERO sim/phone files
        self._seed_map_and_cast()
        self.assertFalse(sim_phone_dir(self.sdir).exists())
        res_on = get_text_threads("harborview", npc_slug="claire-bennett", vault_path=str(self.vault))
        self.assertTrue(res_on["enabled"])
        self.assertEqual(res_on["threads"], [])
        self.assertIsNotNone(res_on["thread"])
        self.assertEqual(res_on["thread"]["npc_slug"], "claire-bennett")
        self.assertEqual(res_on["thread"]["messages"], [])

        phone_dash = build_phone_dashboard(self.sdir, "harborview", self.vault)
        self.assertTrue(phone_dash["texts"]["enabled"])
        self.assertEqual(phone_dash["texts"]["threads"], [])
        self.assertEqual(phone_dash["badges"]["unread_texts_count"], 0)

        # Marking read when no texts exist must NOT create texts.yaml
        mr = mark_thread_read(self.sdir, "claire-bennett")
        self.assertEqual(mr["marked_count"], 0)
        self.assertFalse(sim_phone_dir(self.sdir).exists())
        self.assertFalse(sim_texts_path(self.sdir).exists())

        # 3. Life-Sim enabled with phone=False: raises on writes, read-only empty
        configure_lifesim("harborview", phone=False, vault_path=str(self.vault))
        res_p_off = get_text_threads("harborview", vault_path=str(self.vault))
        self.assertFalse(res_p_off["enabled"])
        with self.assertRaises(ValueError):
            send_text("harborview", "claire-bennett", "Hello?", vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            append_npc_text("harborview", "claire-bennett", "Hey", vault_path=str(self.vault))
        self.assertFalse(sim_phone_dir(self.sdir).exists())

        # 4. TAVERN_HOOK_FAST_IMPORT=1 stays completely clean
        env = dict(os.environ)
        env["TAVERN_HOOK_FAST_IMPORT"] = "1"
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys, tavern_lite; "
                "assert 'tavern_lite.sim' not in sys.modules; "
                "assert 'tavern_lite.sim.phone_texts' not in sys.modules; "
                "print('CLEAN')",
            ],
            cwd=str(PLUGIN_ROOT),
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(proc.stdout.strip(), "CLEAN")

    def test_send_append_timestamps_unread_sorting_validation_and_last_contact(self) -> None:
        self._seed_map_and_cast()

        # Validation: reject PC, archived NPC, unknown NPC, empty body
        with self.assertRaises(ValueError):
            send_text("harborview", "alex-mercer", "Texting myself", vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            send_text("harborview", "retired-skipper", "Are you around?", vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            send_text("harborview", "nobody-here", "Hello?", vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            send_text("harborview", "claire-bennett", "   ", vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            send_text("harborview", "claire-bennett", "Hi", timestamp="not-a-time", vault_path=str(self.vault))

        # Send text using alias ("Claire") -> normalizes to claire-bennett, stamps state clock 2026-10-13 10:30
        s1 = send_text("harborview", "Claire", "Coffee later?", vault_path=str(self.vault))
        self.assertTrue(s1["ok"])
        self.assertEqual(s1["npc_slug"], "claire-bennett")
        self.assertEqual(s1["npc_name"], "Claire Bennett")
        self.assertEqual(s1["message"]["sender"], "pc")
        self.assertEqual(s1["message"]["timestamp"], "2026-10-13 10:30")
        self.assertTrue(s1["message"]["read"])
        self.assertTrue(s1["last_contact_updated"])
        self.assertEqual(s1["last_contact_date"], "2026-10-13")
        self.assertEqual(s1["unread_count"], 0)
        self.assertTrue(sim_texts_path(self.sdir).exists())

        # Verify cast card last_contact_date updated AND GM Secrets body untouched
        claire_raw = (self.sdir / "cast" / "claire-bennett.md").read_text(encoding="utf-8")
        claire_fm, claire_body = _split_frontmatter(claire_raw)
        self.assertEqual(claire_fm["last_contact_date"], "2026-10-13")
        self.assertIn("SECRET_CLAIRE_TOKEN_4421", claire_body)

        # NPC replies twice -> unread increments to 2
        r1 = append_npc_text(
            "harborview",
            "claire-bennett",
            "Give me ten minutes.",
            timestamp="2026-10-13 10:34",
            vault_path=str(self.vault),
        )
        self.assertEqual(r1["message"]["sender"], "npc")
        self.assertFalse(r1["message"]["read"])
        self.assertEqual(r1["message"]["timestamp"], "2026-10-13 10:34")
        self.assertEqual(r1["unread_count"], 1)
        self.assertEqual(r1["thread_unread_count"], 1)

        r2 = append_npc_text(
            "harborview",
            "claire-bennett",
            "Finishing up here now.",
            timestamp="10:35",  # anchored to world clock date 2026-10-13
            vault_path=str(self.vault),
        )
        self.assertEqual(r2["message"]["timestamp"], "2026-10-13 10:35")
        self.assertEqual(r2["unread_count"], 2)

        # Newer text from Devon -> Devon sorts first in get_text_threads
        r_devon = append_npc_text(
            "harborview",
            "devon-cho",
            "bike tire is patched whenever you want it",
            timestamp="2026-10-13 11:05",
            vault_path=str(self.vault),
        )
        self.assertEqual(r_devon["unread_count"], 3)

        threads_res = get_text_threads("harborview", vault_path=str(self.vault))
        self.assertEqual(threads_res["unread_count"], 3)
        self.assertEqual([t["npc_slug"] for t in threads_res["threads"]], ["devon-cho", "claire-bennett"])

        # Limit per thread bounds messages cleanly
        limited = get_text_threads("harborview", npc_slug="claire-bennett", limit_per_thread=2, vault_path=str(self.vault))
        self.assertEqual(len(limited["thread"]["messages"]), 2)
        self.assertEqual(limited["thread"]["message_count"], 3)
        self.assertEqual(limited["thread"]["messages"][-1]["body"], "Finishing up here now.")

        # Mark Claire read -> 2 marked, 1 remaining (Devon)
        mr = mark_thread_read(self.sdir, "claire-bennett")
        self.assertEqual(mr["marked_count"], 2)
        self.assertEqual(mr["unread_count"], 1)

        # Relationships disabled -> last_contact_date gracefully skipped
        cfg = _read_yaml(sim_config_path(self.sdir))
        cfg["relationships"] = {"enabled": False}
        _write_yaml(sim_config_path(self.sdir), cfg)
        s_norel = send_text(
            "harborview",
            "devon-cho",
            "Thanks! Heading over soon.",
            timestamp="2026-10-14 09:00",
            vault_path=str(self.vault),
        )
        self.assertFalse(s_norel["last_contact_updated"])
        devon_fm, _ = _split_frontmatter((self.sdir / "cast" / "devon-cho.md").read_text(encoding="utf-8"))
        self.assertEqual(devon_fm["last_contact_date"], "2026-10-13")

    def test_append_npc_text_auto_meetup_override_reveals_under_fog_of_war(self) -> None:
        self._seed_map_and_cast()

        # Before meetup text: Claire is private at Pier Warehouse -> hidden under Fog of War!
        snap_before = evaluate_presence_snapshot(self.sdir, gm_reveal=False)
        visible_slugs_before = [n["slug"] for n in snap_before["npcs"]]
        self.assertNotIn("claire-bennett", visible_slugs_before)
        self.assertEqual(snap_before["hidden_count"], 1)

        # Claire replies agreeing to meet at Corner Roastery patio until 14:00
        res = append_npc_text(
            "harborview",
            "claire-bennett",
            "Sure, meet me on the patio at Corner Roastery! I'll grab a table.",
            meetup_override={
                "location": "corner-roastery",
                "room": "patio",
                "date": "2026-10-13",
                "start_time": "10:30",
                "end_time": "14:00",
                "activity": "Coffee catch-up",
                "reason": "Coffee meetup",
            },
            timestamp="2026-10-13 10:32",
            vault_path=str(self.vault),
        )
        self.assertTrue(res["ok"])
        self.assertTrue(res["schedule_override_applied"])
        self.assertIsNotNone(res["schedule_override"])
        self.assertEqual(res["schedule_override"]["location"], "Corner Roastery")
        self.assertEqual(res["schedule_override"]["room"], "Patio")
        self.assertEqual(res["schedule_override"]["visibility"], "meetup")
        self.assertEqual(res["schedule_override"]["until"], "2026-10-13 14:00")
        self.assertIsNotNone(res["message"]["meetup_override"])

        # After meetup text: Claire MUST appear at Corner Roastery and be visible under Fog of War!
        snap_after = evaluate_presence_snapshot(self.sdir, gm_reveal=False)
        claire_entry = next((n for n in snap_after["npcs"] if n["slug"] == "claire-bennett"), None)
        self.assertIsNotNone(claire_entry)
        self.assertEqual(claire_entry["location"], "Corner Roastery")
        self.assertEqual(claire_entry["room"], "Patio")
        self.assertTrue(claire_entry["override_active"])
        self.assertTrue(claire_entry["known_to_pc"])
        self.assertFalse(claire_entry["fog_hidden"])

        # Phone Calendar tab also reflects the new meetup override!
        phone = build_phone_dashboard(self.sdir, "harborview", self.vault, gm_reveal=False)
        meetups = [it for it in phone["calendar"] if it["category"] == "meetup" and it.get("npc_slug") == "claire-bennett"]
        self.assertEqual(len(meetups), 1)
        self.assertIn("Corner Roastery", meetups[0]["location"])
        # Ensure GM Secrets still never leak in phone payload
        self.assertNotIn("SECRET_CLAIRE_TOKEN_4421", json.dumps(phone))

        # When schedules sub-toggle is disabled, meetup_override degrades gracefully without error
        configure_lifesim("harborview", schedules=False, vault_path=str(self.vault))
        res_nosched = append_npc_text(
            "harborview",
            "devon-cho",
            "See you at the roastery at 3",
            meetup_override={"location": "corner-roastery", "start_time": "15:00"},
            vault_path=str(self.vault),
        )
        self.assertTrue(res_nosched["ok"])
        self.assertFalse(res_nosched["schedule_override_applied"])
        self.assertEqual(res_nosched["schedule_override_skipped_reason"], "schedules sub-toggle disabled")

    def test_hud_tools_texter_agent_contract_and_app_html_node_check(self) -> None:
        self._seed_map_and_cast()

        # 1. ui_send_text saves message, returns refreshed phone + tavern-texter dispatch_prompt
        sent = ui_send_text(
            scenario="harborview",
            npc_slug="claire-bennett",
            body="Want to grab espresso on the patio?",
        ).structured_content
        self.assertTrue(sent["ok"])
        self.assertIn("phone", sent)
        self.assertEqual(len(sent["phone"]["texts"]["threads"]), 1)
        self.assertEqual(sent["phone"]["texts"]["unread_count"], 0)
        prompt = sent["dispatch_prompt"]
        self.assertIn("[HUD] [TEXT_REPLY:harborview:claire-bennett]", prompt)
        self.assertIn("tavern-texter", prompt)
        self.assertIn("append_npc_text", prompt)
        self.assertIn("tavern-narrator", prompt)

        # 2. NPC replies -> ui_load_dashboard reflects unread badge -> ui_mark_text_read clears it
        append_npc_text(
            "harborview",
            "claire-bennett",
            "On my way in 15!",
            timestamp="2026-10-13 10:33",
            vault_path=str(self.vault),
        )
        dash = ui_load_dashboard(scenario="harborview").structured_content
        phone_dash = dash["active"]["sim"]["phone"]
        self.assertEqual(phone_dash["badges"]["unread_texts_count"], 1)
        self.assertEqual(phone_dash["texts"]["unread_count"], 1)
        self.assertEqual(phone_dash["texts"]["threads"][0]["npc_slug"], "claire-bennett")
        self.assertEqual(phone_dash["texts"]["threads"][0]["unread_count"], 1)

        marked = ui_mark_text_read(scenario="harborview", npc_slug="claire-bennett").structured_content
        self.assertTrue(marked["ok"])
        self.assertEqual(marked["marked_count"], 1)
        self.assertEqual(marked["phone"]["badges"]["unread_texts_count"], 0)
        self.assertEqual(marked["phone"]["texts"]["unread_count"], 0)

        # 3. Verify dormant sim add-on tavern-texter.md contract
        texter_md = (PLUGIN_ROOT / "tavern_lite" / "sim" / "agents" / "tavern-texter.md").read_text(encoding="utf-8")
        texter_fm, texter_body = _split_frontmatter(texter_md)
        self.assertEqual(texter_fm.get("name"), "tavern-texter")
        self.assertTrue(texter_fm.get("subagent"))
        self.assertEqual(texter_fm.get("model"), "flash")
        for token in (
            "get_text_threads",
            "get_world_state",
            "append_npc_text",
            "meetup_override",
            "## GM Secrets",
            "tavern-narrator",
            "Texter:",
        ):
            self.assertIn(token, texter_body)

        # 4. Verify ui/app.html Messages tab markers and valid JS via node --check
        ui_html = (PLUGIN_ROOT / "ui" / "app.html").read_text(encoding="utf-8")
        for marker in (
            "Life-Sim Phone Texts (#9)",
            'data-phone-tab="messages"',
            'id="phoneTabTextsBadge"',
            "Messages (#9)",
            "Social Feed (#10)",
            "ui_send_text",
            "ui_mark_text_read",
            "openPhoneThread",
            "submitPhoneText",
            "phone-meetup-pill",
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
