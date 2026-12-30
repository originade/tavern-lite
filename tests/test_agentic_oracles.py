"""Tests for agentic custom oracle pack creation (`upsert_oracle_pack`) and Narrator visibility."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tavern_lite import core
from tavern_lite.oracles import (
    export_oracle_pack,
    import_oracle_pack,
    list_oracles,
    roll_oracle,
    upsert_oracle_pack,
)
from tavern_lite.scenarios import create_scenario
from tavern_lite.sessions import append_session_turn, create_session, prepare_turn_packet


class TestAgenticOracles(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.vault = Path(self._tmp.name) / "vault"
        core._ensure_vault_initialized(self.vault)
        create_scenario(
            slug="blackwake-pirates",
            title="Blackwake Pirates",
            premise="Age of Sail privateers in the shattered archipelago.",
            preset="solo-rpg",
            vault_path=str(self.vault),
        )
        create_scenario(
            slug="quiet-cafe",
            title="Quiet Cafe",
            premise="A barebones coffeehouse drama.",
            vault_path=str(self.vault),
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_upsert_scenario_tailored_oracle_pack_merge_roll_and_isolation(self) -> None:
        res = upsert_oracle_pack(
            pack_slug="Pirate Seas",
            scenario="blackwake-pirates",
            description="Nautical weather, crew unrest, and port rumors.",
            tables={
                "port_rumor": {
                    "description": "Tavern whispers along the quay.",
                    "entries": [
                        {"weight": 3, "value": "Press-gangs are sweeping the east docks tonight"},
                        "A dismasted treasure brig was sighted off Reef Point",
                    ],
                },
                "sea_omen": {
                    "description": "Two-word maritime mood sparks.",
                    "pair": True,
                    "entries": ["Fogbound", "Phosphorescent", "Becalmed", "Reef-Scarred", "Blood-Red", "Squall"],
                },
                "prize_encounter": {
                    "description": "Combine omen with rumor.",
                    "combine": ["sea_omen", "port_rumor"],
                },
            },
            vault_path=str(self.vault),
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["pack"], "pirate-seas")
        self.assertEqual(res["scope"], "scenario:blackwake-pirates")
        self.assertTrue(Path(res["path"]).is_file())

        # Merge an additional table without clobbering existing ones
        res_merged = upsert_oracle_pack(
            pack_slug="pirate-seas",
            scenario="blackwake-pirates",
            tables={
                "contraband_cargo": {
                    "entries": ["Spiced rum casks", "Stolen naval ciphers", "unmarked silver ingots"],
                }
            },
            merge=True,
            vault_path=str(self.vault),
        )
        table_names = {t["table"] for t in res_merged["tables"]}
        self.assertEqual(table_names, {"port_rumor", "sea_omen", "prize_encounter", "contraband_cargo"})

        # Pair table draws 2 distinct words
        omen_roll = roll_oracle("sea_omen", count=2, scenario="blackwake-pirates", vault_path=str(self.vault))
        self.assertEqual(len(omen_roll["rolls"]), 2)
        for pair_str in omen_roll["rolls"]:
            w1, w2 = [p.strip() for p in pair_str.split("+")]
            self.assertNotEqual(w1, w2)

        # Sibling scenario does NOT see pirate-seas tables
        cafe_tables = {t["table"] for t in list_oracles(scenario="quiet-cafe", vault_path=str(self.vault))["tables"]}
        self.assertNotIn("port_rumor", cafe_tables)
        self.assertNotIn("contraband_cargo", cafe_tables)

        # Narrator turn packet for blackwake-pirates automatically includes custom scenario oracle names
        create_session(scenario="blackwake-pirates", title="Voyage 1", vault_path=str(self.vault))
        append_session_turn(
            scenario="blackwake-pirates",
            role="Player",
            content="I check the glass and scan the horizon from the quarterdeck.",
            git_commit=False,
            vault_path=str(self.vault),
        )
        pkt = prepare_turn_packet(scenario="blackwake-pirates", vault_path=str(self.vault))
        self.assertIn("pirate-seas", pkt.get("oracle_elements", {}))
        self.assertIn("port_rumor", pkt["oracle_elements"]["pirate-seas"])

    def test_upsert_oracle_pack_rejects_broken_combine_references(self) -> None:
        with self.assertRaises(ValueError):
            upsert_oracle_pack(
                pack_slug="broken-pack",
                scenario="blackwake-pirates",
                tables={
                    "bad_combo": {
                        "combine": ["nonexistent_table_a", "nonexistent_table_b"],
                    }
                },
                vault_path=str(self.vault),
            )

    def test_dropin_oraclepack_priority_override_and_dynamic_bundles(self) -> None:
        # Before drop-in: core action_pair comes from tavern-oracles (priority 0)
        base_roll = roll_oracle("action_pair", count=1, vault_path=str(self.vault))
        self.assertEqual(base_roll["table"], "tavern-oracles.action_pair")

        # Build a priority-10 drop-in .oraclepack.json (simulating external mythic-gme-2e.oraclepack.json)
        dropin = {
            "format": "tavern-lite-oracle-pack",
            "version": "1.0.0",
            "slug": "dropin-test",
            "name": "Drop-In Priority 10 Pack",
            "license": "CC-BY-NC-4.0",
            "attribution": "Test attribution notice",
            "files": [
                {
                    "filename": "dropin-core.yaml",
                    "data": {
                        "name": "dropin-core",
                        "priority": 10,
                        "tables": {
                            "action_pair": {
                                "pair": True,
                                "entries": ["Vanquish", "Parley", "Plunder", "Chart"],
                            }
                        },
                    },
                },
                {
                    "filename": "dropin-bundle.yaml",
                    "data": {
                        "name": "dropin-bundle",
                        "label": "Drop-In: Custom Bundle",
                        "bundle": True,
                        "default_enabled": True,
                        "priority": 10,
                        "tables": {
                            "custom_omen": {"pair": True, "entries": ["Crimson", "Silver", "Ashen", "Gilded"]}
                        },
                    },
                },
            ],
        }
        import json

        imp = import_oracle_pack(json.dumps(dropin), vault_path=str(self.vault))
        self.assertTrue(imp["ok"])
        self.assertEqual(set(imp["installed_files"]), {"dropin-core.yaml", "dropin-bundle.yaml"})

        # Priority 10 automatically overrides short name `action_pair`
        overridden = roll_oracle("action_pair", count=1, vault_path=str(self.vault))
        self.assertEqual(overridden["table"], "dropin-core.action_pair")

        # Dynamic bundle chip appears automatically
        bundles = core.discover_oracle_bundles(self.vault)
        bundle_ids = [b["id"] for b in bundles]
        self.assertIn("dropin-bundle", bundle_ids)

        # Round-trip export works cleanly
        exp = export_oracle_pack(pack_slugs=["dropin-core"], export_name="my-export", save_file=False, vault_path=str(self.vault))
        self.assertTrue(exp["ok"])
        self.assertEqual(exp["file_count"], 1)


if __name__ == "__main__":
    unittest.main()
