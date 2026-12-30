"""Tests for off-by-default freaky/realism modules in tavern-core and standalone non-Obsidian HUD CRUD."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from tavern_lite import core, craft, hud
from tavern_lite.lorebook import get_entry, upsert_entry


class TestStandaloneHudAndCorePack(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name) / "data"
        self.vault = Path(self._tmp.name) / "vault"
        self._prev_vault = os.environ.get("TAVERN_VAULT_PATH")
        self._prev_data = os.environ.get("TAVERN_DATA_DIR")
        os.environ["TAVERN_VAULT_PATH"] = str(self.vault)
        os.environ["TAVERN_DATA_DIR"] = str(self.data_dir)
        core._vault()

    def tearDown(self) -> None:
        if self._prev_vault is None:
            os.environ.pop("TAVERN_VAULT_PATH", None)
        else:
            os.environ["TAVERN_VAULT_PATH"] = self._prev_vault
        if self._prev_data is None:
            os.environ.pop("TAVERN_DATA_DIR", None)
        else:
            os.environ["TAVERN_DATA_DIR"] = self._prev_data
        self._tmp.cleanup()

    def test_tavern_core_includes_freaky_and_realism_off_by_default(self) -> None:
        resolved = craft.resolve_active_craft(self.vault, {})
        all_by_id = {m["id"]: m for m in resolved["all_modules"]}
        self.assertIn("tavern-core/freaky-mode", all_by_id)
        self.assertIn("tavern-core/realism-mode", all_by_id)
        self.assertFalse(all_by_id["tavern-core/freaky-mode"]["default_enabled"])
        self.assertFalse(all_by_id["tavern-core/realism-mode"]["default_enabled"])

        # Neither adult module is active by default
        active_ids = set(resolved["active_module_ids"])
        self.assertNotIn("tavern-core/freaky-mode", active_ids)
        self.assertNotIn("tavern-core/realism-mode", active_ids)
        self.assertIn("tavern-core/prose-anti-slop", active_ids)

        # Opting in via craft_overrides enables them cleanly
        opted_in = craft.resolve_active_craft(
            self.vault,
            {
                "craft_packs": ["tavern-core"],
                "craft_overrides": {"enable": ["tavern-core/realism-mode"]},
            },
        )
        self.assertIn("tavern-core/realism-mode", opted_in["active_module_ids"])
        self.assertNotIn("tavern-core/freaky-mode", opted_in["active_module_ids"])

    def test_standalone_hud_crud_without_obsidian_and_secret_preservation(self) -> None:
        # 1. Create scenario directly from HUD (0 LLM tokens)
        sc_res = hud.ui_create_scenario(title="Harbor Fog", premise="Standalone test.", preset="barebones").structured_content
        self.assertTrue(sc_res["ok"])
        self.assertEqual(sc_res["slug"], "harbor-fog")
        self.assertEqual(sc_res["dashboard"]["active"]["overview"]["features"], ["craft"])

        # 2. Create blank session directly from HUD
        sess_res = hud.ui_create_session(scenario="harbor-fog", title="Episode 1").structured_content
        self.assertTrue(sess_res["ok"])
        self.assertEqual(sess_res["dashboard"]["active"]["current_session"], "session-01.md")

        # 3. Create NPC card directly from HUD
        card_res = hud.ui_create_entry(
            scenario="harbor-fog",
            kind="npc",
            title="Captain Voss",
            triggers=["Voss", "brigantine"],
        ).structured_content
        self.assertTrue(card_res["ok"])
        self.assertEqual(card_res["rel_path"], "cast/captain-voss.md")

        # Attach a hidden GM Secret, then edit public card with Secrets: Hidden (preserve_hidden_secrets=True)
        upsert_entry(
            scenario="harbor-fog",
            category="cast",
            slug="captain-voss",
            title="Captain Voss",
            body="## Appearance & Presence\nWeathered coat.",
            gm_secrets="SUPER_SECRET_MUTINY_LEDGER_99",
        )
        masked_view = hud.ui_read_entry(
            scenario="harbor-fog",
            rel_path="cast/captain-voss.md",
            include_gm_secrets=False,
        ).structured_content
        self.assertNotIn("SUPER_SECRET_MUTINY_LEDGER_99", masked_view["raw"])

        edited_public = masked_view["raw"].replace("Weathered coat.", "Salt-stained greatcoat.")
        hud.ui_save_entry(
            scenario="harbor-fog",
            rel_path="cast/captain-voss.md",
            raw_markdown=edited_public,
            preserve_hidden_secrets=True,
        )
        full_after = get_entry("harbor-fog", "cast/captain-voss.md", include_gm_secrets=True)
        self.assertIn("Salt-stained greatcoat.", full_after["raw"])
        self.assertIn("SUPER_SECRET_MUTINY_LEDGER_99", full_after["raw"])

        # 4. Delete card from HUD (and ensure scenario.md cannot be deleted)
        with self.assertRaises(ValueError):
            hud.ui_delete_entry(scenario="harbor-fog", rel_path="scenario.md")
        del_res = hud.ui_delete_entry(scenario="harbor-fog", rel_path="cast/captain-voss.md").structured_content
        self.assertTrue(del_res["ok"])
        self.assertFalse((self.vault / "scenarios" / "harbor-fog" / "cast" / "captain-voss.md").exists())


if __name__ == "__main__":
    unittest.main()
