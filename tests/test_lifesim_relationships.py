from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import date as date_cls, datetime
from pathlib import Path

import yaml

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

import server  # noqa: E402
from tavern_lite.continuity import build_clerk_window_packet  # noqa: E402
from tavern_lite.core import _read_yaml, _split_frontmatter, _vault  # noqa: E402
from tavern_lite.lorebook import upsert_entry  # noqa: E402
from tavern_lite.scenarios import create_scenario, get_scenario_overview  # noqa: E402
from tavern_lite.sessions import append_session_turn, create_session  # noqa: E402
from tavern_lite.sim import (  # noqa: E402
    FRIENDSHIP_TIERS,
    ROMANCE_TIERS,
    adjust_relationship,
    clamp_meter,
    evaluate_neglect_drift,
    format_iso_date,
    get_relationship_summary,
    load_relationship_config,
    parse_iso_date,
    resolve_friendship_tier,
    resolve_romance_tier,
    sim_config_path,
    sim_dir,
)
from tavern_lite.world import update_world_state  # noqa: E402


class TestRelationshipTiersAndHelpers(unittest.TestCase):
    def test_friendship_tier_boundaries(self) -> None:
        expected = [
            (-10, "Stranger"),
            (0, "Stranger"),
            (19, "Stranger"),
            (20, "Acquaintance"),
            (39, "Acquaintance"),
            (40, "Friendly"),
            (59, "Friendly"),
            (60, "Close Friend"),
            (79, "Close Friend"),
            (80, "Confidant"),
            (100, "Confidant"),
            (150, "Confidant"),
        ]
        for score, label in expected:
            self.assertEqual(resolve_friendship_tier(score), label, f"score={score}")
        self.assertIsNone(resolve_friendship_tier(None))
        self.assertIsNone(resolve_friendship_tier(True))
        self.assertEqual(len(FRIENDSHIP_TIERS), 5)

    def test_romance_tier_boundaries(self) -> None:
        expected = [
            (-5, "Platonic"),
            (0, "Platonic"),
            (19, "Platonic"),
            (20, "Spark"),
            (39, "Spark"),
            (40, "Flirtatious"),
            (59, "Flirtatious"),
            (60, "Intimate"),
            (79, "Intimate"),
            (80, "Devoted"),
            (100, "Devoted"),
            (140, "Devoted"),
        ]
        for score, label in expected:
            self.assertEqual(resolve_romance_tier(score), label, f"score={score}")
        self.assertIsNone(resolve_romance_tier(None))
        self.assertIsNone(resolve_romance_tier(False))
        self.assertEqual(len(ROMANCE_TIERS), 5)

    def test_clamp_and_date_helpers(self) -> None:
        self.assertEqual(clamp_meter(-25), 0)
        self.assertEqual(clamp_meter(42), 42)
        self.assertEqual(clamp_meter(123.6), 100)
        with self.assertRaises(ValueError):
            clamp_meter(True)

        self.assertEqual(parse_iso_date("2026-10-13"), date_cls(2026, 10, 13))
        self.assertEqual(parse_iso_date(date_cls(2026, 10, 13)), date_cls(2026, 10, 13))
        self.assertEqual(parse_iso_date(datetime(2026, 10, 13, 14, 30)), date_cls(2026, 10, 13))
        self.assertIsNone(parse_iso_date("not-a-date"))
        self.assertIsNone(parse_iso_date(None))
        self.assertEqual(format_iso_date(date_cls(2026, 11, 2)), "2026-11-02")


class TestLifeSimRelationships(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self._tmp.name) / "vault"
        self._prev_env = os.environ.get("TAVERN_VAULT_PATH")
        os.environ["TAVERN_VAULT_PATH"] = str(self.vault)
        _vault()

    def tearDown(self) -> None:
        if self._prev_env is None:
            os.environ.pop("TAVERN_VAULT_PATH", None)
        else:
            os.environ["TAVERN_VAULT_PATH"] = self._prev_env
        self._tmp.cleanup()

    def _setup_lifesim_scenario(self, slug: str = "oakwood", start_date: str = "2026-10-01") -> Path:
        res = create_scenario(
            slug=slug,
            title="Oakwood",
            premise="A grounded coastal town.",
            preset="life-sim",
            start_date=start_date,
            day_of_week="Thursday",
            vault_path=str(self.vault),
        )
        sdir = Path(res["path"])
        upsert_entry(
            scenario=slug,
            category="cast",
            slug="alex-pc",
            title="Alex Mercer",
            body="# Alex Mercer\nThe player character.",
            frontmatter={"type": "pc", "name": "Alex Mercer"},
            vault_path=str(self.vault),
        )
        upsert_entry(
            scenario=slug,
            category="cast",
            slug="maya-lin",
            title="Maya Lin",
            body=(
                "# Maya Lin\n\n"
                "## Overview\nRuns the harbor bookstore and knows everyone's coffee order.\n\n"
                "## Knowledge Boundary\n- 2026-10-01: Met Alex at the counter."
            ),
            frontmatter={
                "type": "npc",
                "name": "Maya Lin",
                "aliases": ["Maya", "Bookstore Owner"],
                "mood": "warm",
                "location": "Harbor Books",
            },
            gm_secrets="Secretly saving to buy the building from her landlord.",
            vault_path=str(self.vault),
        )
        return sdir

    def test_adjust_relationship_deltas_sets_clamping_and_body_preservation(self) -> None:
        sdir = self._setup_lifesim_scenario()
        maya_path = sdir / "cast" / "maya-lin.md"
        _, body_before = _split_frontmatter(maya_path.read_text(encoding="utf-8"))

        # First adjustment by alias: initializes from 0 and stamps state.yaml date
        r1 = adjust_relationship(
            scenario="oakwood",
            character="Maya",
            friendship_delta=25,
            romance_delta=12,
            reason="Shared late shift closing up the shop.",
            vault_path=str(self.vault),
        )
        self.assertTrue(r1["ok"])
        self.assertEqual(r1["character"], "maya-lin")
        self.assertEqual(r1["old_friendship"], 0)
        self.assertEqual(r1["friendship"], 25)
        self.assertEqual(r1["old_friendship_tier"], "Stranger")
        self.assertEqual(r1["friendship_tier"], "Acquaintance")
        self.assertTrue(r1["friendship_tier_changed"])
        self.assertEqual(r1["old_romance"], 0)
        self.assertEqual(r1["romance"], 12)
        self.assertEqual(r1["romance_tier"], "Platonic")
        self.assertFalse(r1["romance_tier_changed"])
        self.assertEqual(r1["last_contact_date"], "2026-10-01")
        self.assertFalse(r1["decay_exempt"])

        # Body and ## GM Secrets must remain intact
        fm_after, body_after = _split_frontmatter(maya_path.read_text(encoding="utf-8"))
        self.assertEqual(body_after.strip(), body_before.strip())
        self.assertIn("## GM Secrets", body_after)
        self.assertIn("Secretly saving to buy the building", body_after)
        self.assertEqual(fm_after["friendship"], 25)
        self.assertEqual(fm_after["romance"], 12)

        # Clamping upper bound & explicit set + decay_exempt + custom contact_date
        r2 = adjust_relationship(
            scenario="oakwood",
            character="Maya Lin",
            friendship_delta=999,
            set_romance=64,
            contact_date="2026-10-05",
            decay_exempt=True,
            vault_path=str(self.vault),
        )
        self.assertEqual(r2["friendship"], 100)
        self.assertEqual(r2["friendship_tier"], "Confidant")
        self.assertEqual(r2["romance"], 64)
        self.assertEqual(r2["romance_tier"], "Intimate")
        self.assertEqual(r2["last_contact_date"], "2026-10-05")
        self.assertTrue(r2["decay_exempt"])

        # Clamping lower bound & preserving decay_exempt when omitted
        r3 = adjust_relationship(
            scenario="oakwood",
            character="maya-lin",
            friendship_delta=-500,
            romance_delta=-500,
            vault_path=str(self.vault),
        )
        self.assertEqual(r3["friendship"], 0)
        self.assertEqual(r3["romance"], 0)
        self.assertEqual(r3["friendship_tier"], "Stranger")
        self.assertEqual(r3["romance_tier"], "Platonic")
        self.assertTrue(r3["decay_exempt"])

        # Reject PC and invalid dates
        with self.assertRaises(ValueError):
            adjust_relationship("oakwood", "alex-pc", friendship_delta=5, vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            adjust_relationship("oakwood", "maya-lin", friendship_delta=5, contact_date="bad-date", vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            adjust_relationship("oakwood", "nonexistent-npc", friendship_delta=5, vault_path=str(self.vault))

    def test_neglect_drift_threshold_exemptions_idempotency_and_config(self) -> None:
        sdir = self._setup_lifesim_scenario(start_date="2026-10-01")
        # Maya: standard NPC with dual meters
        adjust_relationship(
            "oakwood",
            "maya-lin",
            set_friendship=50,
            set_romance=30,
            contact_date="2026-10-01",
            vault_path=str(self.vault),
        )
        # Exempt NPC (e.g., family member)
        upsert_entry(
            scenario="oakwood",
            category="cast",
            slug="sam-brother",
            title="Sam Mercer",
            body="# Sam Mercer\nAlex's older brother.",
            frontmatter={
                "type": "npc",
                "name": "Sam Mercer",
                "friendship": 75,
                "romance": 0,
                "last_contact_date": "2026-10-01",
                "decay_exempt": True,
            },
            vault_path=str(self.vault),
        )
        # NPC with no meters/date (should be skipped cleanly)
        upsert_entry(
            scenario="oakwood",
            category="cast",
            slug="stranger-barista",
            title="Barista",
            body="# Barista\nWorks mornings.",
            frontmatter={"type": "npc", "name": "Barista"},
            vault_path=str(self.vault),
        )
        # NPC with only friendship meter (no romance key)
        upsert_entry(
            scenario="oakwood",
            category="cast",
            slug="nora-boss",
            title="Nora Vance",
            body="# Nora Vance\nShift manager.",
            frontmatter={
                "type": "npc",
                "name": "Nora Vance",
                "friendship": 40,
                "last_contact_date": "2026-10-01",
            },
            vault_path=str(self.vault),
        )

        # Day 13 (below default 14-day threshold) -> zero decay
        d13 = evaluate_neglect_drift(sdir, "2026-10-14")
        self.assertEqual(d13["decayed"], [])
        self.assertEqual(d13["evaluated"], 2)  # maya + nora
        self.assertEqual(d13["skipped"], 3)  # alex-pc + sam (exempt) + barista (no meters)

        # Day 14 (at threshold) -> 1 tick (-2)
        d14 = evaluate_neglect_drift(sdir, "2026-10-15")
        slugs_decayed = {item["slug"]: item for item in d14["decayed"]}
        self.assertEqual(set(slugs_decayed), {"maya-lin", "nora-boss"})
        self.assertEqual(slugs_decayed["maya-lin"]["friendship"], 48)
        self.assertEqual(slugs_decayed["maya-lin"]["romance"], 28)
        self.assertEqual(slugs_decayed["nora-boss"]["friendship"], 38)
        self.assertIsNone(slugs_decayed["nora-boss"]["romance"])

        # Nora must NOT have a romance key invented
        nora_fm, _ = _split_frontmatter((sdir / "cast" / "nora-boss.md").read_text(encoding="utf-8"))
        self.assertNotIn("romance", nora_fm)

        # Sam (decay_exempt) untouched
        sam_fm, _ = _split_frontmatter((sdir / "cast" / "sam-brother.md").read_text(encoding="utf-8"))
        self.assertEqual(sam_fm["friendship"], 75)

        # Same-day re-evaluation -> zero double-decay!
        d14_again = evaluate_neglect_drift(sdir, "2026-10-15")
        self.assertEqual(d14_again["decayed"], [])

        # Day 15 (still within first 7-day interval) -> zero additional decay
        d15 = evaluate_neglect_drift(sdir, "2026-10-16")
        self.assertEqual(d15["decayed"], [])

        # Day 21 (second interval tick) -> another -2
        d21 = evaluate_neglect_drift(sdir, "2026-10-22")
        maya_21 = next(x for x in d21["decayed"] if x["slug"] == "maya-lin")
        self.assertEqual(maya_21["friendship"], 46)
        self.assertEqual(maya_21["romance"], 26)

        # Re-contacting Maya clears last_decay_date and resets inactivity clock
        adjust_relationship(
            "oakwood",
            "maya-lin",
            friendship_delta=4,
            contact_date="2026-10-22",
            vault_path=str(self.vault),
        )
        maya_fm, _ = _split_frontmatter((sdir / "cast" / "maya-lin.md").read_text(encoding="utf-8"))
        self.assertEqual(maya_fm["friendship"], 50)
        self.assertEqual(maya_fm["last_contact_date"], "2026-10-22")
        self.assertNotIn("last_decay_date", maya_fm)

        # Custom sim/config.yaml relationships tuning (threshold=5, step=3, interval=5, floor_friendship=45)
        cfg_path = sim_config_path(sdir)
        cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
        cfg["relationships"] = {
            "threshold_days": 5,
            "step": 3,
            "interval_days": 5,
            "floor_friendship": 45,
            "floor_romance": 0,
        }
        cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
        rel_cfg = load_relationship_config(sdir)
        self.assertEqual(rel_cfg["threshold_days"], 5)
        self.assertEqual(rel_cfg["step"], 3)

        # 10 days after 2026-10-22 -> 2 ticks (day 5 and day 10) = -6 raw, clamped at floor_friendship=45
        d_custom = evaluate_neglect_drift(sdir, "2026-11-01")
        maya_c = next(x for x in d_custom["decayed"] if x["slug"] == "maya-lin")
        self.assertEqual(maya_c["friendship"], 45)
        self.assertEqual(maya_c["romance"], 20)

    def test_update_world_state_calendar_advance_hook(self) -> None:
        sdir = self._setup_lifesim_scenario(start_date="2026-10-01")
        adjust_relationship(
            "oakwood",
            "maya-lin",
            set_friendship=60,
            set_romance=40,
            contact_date="2026-10-01",
            vault_path=str(self.vault),
        )

        # Same-day time update -> no drift
        st_same = update_world_state("oakwood", time="18:00", vault_path=str(self.vault))
        self.assertNotIn("relationship_drift", st_same)

        # Advance 10 days (below threshold) -> no drift
        st_10 = update_world_state("oakwood", date="2026-10-11", vault_path=str(self.vault))
        self.assertNotIn("relationship_drift", st_10)

        # Advance 28 days from last_contact_date -> 3 ticks (-6 total: 60->54, 40->34)
        st_28 = update_world_state("oakwood", date="2026-10-29", vault_path=str(self.vault))
        self.assertIn("relationship_drift", st_28)
        self.assertEqual(len(st_28["relationship_drift"]), 1)
        self.assertEqual(st_28["relationship_drift"][0]["friendship"], 54)
        self.assertEqual(st_28["relationship_drift"][0]["romance"], 34)
        self.assertEqual(st_28["relationship_drift"][0]["friendship_tier"], "Friendly")
        self.assertEqual(st_28["relationship_drift"][0]["romance_tier"], "Spark")

        # state.yaml on disk must NOT be polluted with transient relationship_drift
        disk_state = _read_yaml(sdir / "state.yaml")
        self.assertNotIn("relationship_drift", disk_state)

        # Calling update_world_state again on the same date does NOT double-decay
        st_repeat = update_world_state("oakwood", date="2026-10-29", time="20:00", vault_path=str(self.vault))
        self.assertNotIn("relationship_drift", st_repeat)
        maya_fm, _ = _split_frontmatter((sdir / "cast" / "maya-lin.md").read_text(encoding="utf-8"))
        self.assertEqual(maya_fm["friendship"], 54)
        self.assertEqual(maya_fm["romance"], 34)

    def test_overview_clerk_and_ui_gating(self) -> None:
        self._setup_lifesim_scenario(start_date="2026-10-01")
        adjust_relationship(
            "oakwood",
            "maya-lin",
            set_friendship=65,
            set_romance=42,
            contact_date="2026-10-01",
            vault_path=str(self.vault),
        )

        # Life-Sim overview exposes relationship fields on cast entries
        ov_ls = get_scenario_overview("oakwood", vault_path=str(self.vault))
        maya_ov = next(c for c in ov_ls["cast"] if c["slug"] == "maya-lin")
        self.assertEqual(maya_ov["friendship"], 65)
        self.assertEqual(maya_ov["romance"], 42)
        self.assertEqual(maya_ov["friendship_tier"], "Close Friend")
        self.assertEqual(maya_ov["romance_tier"], "Flirtatious")
        self.assertEqual(maya_ov["last_contact_date"], "2026-10-01")
        self.assertFalse(maya_ov["decay_exempt"])

        # Clerk packet for Life-Sim includes lifesim_enabled + present NPC meters
        create_session("oakwood", title="Session 1", vault_path=str(self.vault))
        update_world_state("oakwood", present_cast=["alex-pc", "maya-lin"], vault_path=str(self.vault))
        append_session_turn("oakwood", role="Player", content="I help Maya unpack crates.", git_commit=False, vault_path=str(self.vault))
        clk_ls = build_clerk_window_packet("oakwood", vault_path=str(self.vault))
        self.assertTrue(clk_ls.get("lifesim_enabled"))
        maya_clk = next(c for c in clk_ls["cast"] if c["slug"] == "maya-lin")
        self.assertEqual(maya_clk["friendship"], 65)
        self.assertEqual(maya_clk["romance_tier"], "Flirtatious")

        # Non-Life-Sim scenario omits all relationship keys from overview and clerk packet
        create_scenario(
            slug="classic-rp",
            title="Classic RP",
            premise="Standard living-world scenario.",
            preset="living-world",
            start_date="2026-10-01",
            vault_path=str(self.vault),
        )
        upsert_entry(
            scenario="classic-rp",
            category="cast",
            slug="elena",
            title="Elena",
            body="# Elena\nA neighbor.",
            frontmatter={
                "type": "npc",
                "name": "Elena",
                "friendship": 55,
                "romance": 20,
                "last_contact_date": "2026-10-01",
            },
            vault_path=str(self.vault),
        )
        ov_classic = get_scenario_overview("classic-rp", vault_path=str(self.vault))
        elena_ov = next(c for c in ov_classic["cast"] if c["slug"] == "elena")
        for key in ("friendship", "romance", "friendship_tier", "romance_tier", "last_contact_date", "decay_exempt"):
            self.assertNotIn(key, elena_ov)

        create_session("classic-rp", title="Session 1", vault_path=str(self.vault))
        update_world_state("classic-rp", present_cast=["elena"], vault_path=str(self.vault))
        append_session_turn("classic-rp", role="Player", content="Hello Elena.", git_commit=False, vault_path=str(self.vault))
        clk_classic = build_clerk_window_packet("classic-rp", vault_path=str(self.vault))
        self.assertNotIn("lifesim_enabled", clk_classic)
        elena_clk = next(c for c in clk_classic["cast"] if c["slug"] == "elena")
        self.assertNotIn("friendship", elena_clk)

        # Non-Life-Sim calendar advance must NOT decay meters or create sim/
        classic_dir = self.vault / "scenarios" / "classic-rp"
        st_classic = update_world_state("classic-rp", date="2026-11-15", vault_path=str(self.vault))
        self.assertNotIn("relationship_drift", st_classic)
        self.assertFalse(sim_dir(classic_dir).exists())
        elena_fm, _ = _split_frontmatter((classic_dir / "cast" / "elena.md").read_text(encoding="utf-8"))
        self.assertEqual(elena_fm["friendship"], 55)
        self.assertEqual(elena_fm["romance"], 20)
        self.assertNotIn("last_decay_date", elena_fm)

    def test_exports_clerk_prompt_ui_gating_and_fast_import_isolation(self) -> None:
        self.assertTrue(callable(server.adjust_relationship))
        self.assertEqual(get_relationship_summary({})["friendship"], None)

        clerk_md = (PLUGIN_ROOT / "agents" / "tavern-clerk.md").read_text(encoding="utf-8")
        self.assertIn("adjust_relationship", clerk_md)
        self.assertIn("lifesim_enabled", clerk_md)

        ui_html = (PLUGIN_ROOT / "ui" / "app.html").read_text(encoding="utf-8")
        self.assertIn('id="entryRelBox" class="entry-rel-box" style="display:none;"', ui_html)
        self.assertIn("renderRelationshipBarsHtml", ui_html)
        self.assertIn("renderEntryRelationshipSection", ui_html)
        self.assertIn("showRelMeters && item._cat === 'cast' && hasRelationshipData(item)", ui_html)

        # Verify all <script> blocks in ui/app.html pass node --check
        scripts = re.findall(r"<script(?:\s+[^>]*)?>(.*?)</script>", ui_html, re.S | re.I)
        self.assertGreaterEqual(len(scripts), 1)
        for body in scripts:
            if not body.strip():
                continue
            with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False, encoding="utf-8") as tmpf:
                tmpf.write(body)
                tmp_path = Path(tmpf.name)
            try:
                proc = subprocess.run(["node", "--check", str(tmp_path)], capture_output=True, text=True, check=False)
                self.assertEqual(proc.returncode, 0, proc.stderr)
            finally:
                tmp_path.unlink(missing_ok=True)

        # Verify TAVERN_HOOK_FAST_IMPORT=1 isolation across sessions, world, and continuity
        env = dict(os.environ, TAVERN_HOOK_FAST_IMPORT="1")
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import sys, tavern_lite.sessions, tavern_lite.world, tavern_lite.continuity; "
                    "assert 'tavern_lite.sim' not in sys.modules"
                ),
            ],
            cwd=str(PLUGIN_ROOT),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_midnight_travel_rollover_triggers_neglect_drift(self) -> None:
        from tavern_lite.sim.relationships import register_relationship_travel_hook
        from tavern_lite.sim.world_map import travel_to, upsert_location

        register_relationship_travel_hook()
        create_scenario(
            slug="midnight-drift",
            title="Midnight Drift",
            premise="Test midnight travel neglect drift.",
            preset="life-sim",
            start_date="2026-10-27",
            day_of_week="Tuesday",
            start_time="23:50",
            location="Apartment",
            vault_path=str(self.vault),
        )
        upsert_location(
            scenario="midnight-drift",
            location_id="apartment",
            name="Apartment",
            open_hours="24/7",
            travel_minutes=10,
            vault_path=str(self.vault),
        )
        upsert_location(
            scenario="midnight-drift",
            location_id="late-diner",
            name="Late Diner",
            open_hours="24/7",
            travel_minutes=25,
            vault_path=str(self.vault),
        )
        upsert_entry(
            scenario="midnight-drift",
            category="cast",
            slug="maya",
            title="Maya",
            body="## Voice & Vibe\nFriendly roommate.",
            frontmatter={"type": "npc", "name": "Maya", "status": "active"},
            vault_path=str(self.vault),
        )
        upsert_entry(
            scenario="midnight-drift",
            category="cast",
            slug="devon",
            title="Devon",
            body="## Voice & Vibe\nOld friend.",
            frontmatter={"type": "npc", "name": "Devon", "status": "active"},
            vault_path=str(self.vault),
        )
        adjust_relationship(
            "midnight-drift",
            "maya",
            set_friendship=60,
            set_romance=20,
            contact_date="2026-10-13",
            vault_path=str(self.vault),
        )
        adjust_relationship(
            "midnight-drift",
            "devon",
            set_friendship=60,
            set_romance=0,
            contact_date="2026-10-13",
            decay_exempt=True,
            vault_path=str(self.vault),
        )
        res = travel_to("midnight-drift", "late-diner", vault_path=str(self.vault))
        self.assertTrue(res["ok"])
        self.assertTrue(res["crossed_midnight"])
        self.assertEqual(res["clock"]["date"], "2026-10-28")
        drift_hooks = [h for h in res["hook_results"] if h["hook"] == "_on_travel_evaluate_neglect_drift"]
        self.assertEqual(len(drift_hooks), 1)
        decayed_slugs = [d["slug"] for d in drift_hooks[0]["result"]["decayed"]]
        self.assertEqual(decayed_slugs, ["maya"])


if __name__ == "__main__":
    unittest.main()
