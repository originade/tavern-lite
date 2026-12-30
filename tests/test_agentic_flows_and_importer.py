from __future__ import annotations

import base64
import json
import os
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

import server  # noqa: E402
from tavern_lite import core, hud  # noqa: E402


def _make_minimal_png_with_chunk(chunk_type: bytes, chunk_data: bytes) -> bytes:
    """Construct a valid 1x1 RGB PNG containing a custom metadata chunk (`tEXt`, `zTXt`, or `iTXt`)."""
    sig = b"\x89PNG\r\n\x1a\n"

    def _pack_chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I4s", len(data), ctype) + data + struct.pack(">I", crc)

    ihdr = _pack_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    idat = _pack_chunk(b"IDAT", zlib.compress(b"\x00\x11\x22\x33"))
    meta = _pack_chunk(chunk_type, chunk_data)
    iend = _pack_chunk(b"IEND", b"")
    return sig + ihdr + meta + idat + iend


class TestAgenticNaturalLanguageTools(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name) / "data"
        self.vault_dir = Path(self._tmp.name) / "vault"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        core._ensure_vault_initialized(self.vault_dir)
        self._env_patch = patch.dict(
            os.environ,
            {
                "TAVERN_DATA_DIR": str(self.data_dir),
                "TAVERN_VAULT_PATH": str(self.vault_dir),
            },
            clear=False,
        )
        self._env_patch.start()
        self._old_cli_data = core._CLI_DATA_DIR
        self._old_cli_vault = core._CLI_VAULT_PATH
        core._CLI_DATA_DIR = self.data_dir
        core._CLI_VAULT_PATH = self.vault_dir

    def tearDown(self) -> None:
        core._CLI_DATA_DIR = self._old_cli_data
        core._CLI_VAULT_PATH = self._old_cli_vault
        self._env_patch.stop()
        self._tmp.cleanup()

    def test_one_call_batch_create_scenario_and_manage_scenario(self) -> None:
        res = server.create_scenario(
            slug="snowy-inn",
            title="Snowy Mountain Inn",
            premise="Snowbound travelers at a remote pass.",
            preset="barebones",
            enable_craft_modules=["realism-mode"],
            present_cast=["lady-evelyn"],
            authors_note_content="- Keep tension simmering by the hearth.",
            start_session_title="Night One",
            entries=[
                {
                    "type": "pc",
                    "title": "Arthur Pendelton",
                    "body": "# Arthur Pendelton\n\n## Overview\n- Retired inspector.",
                },
                {
                    "type": "npc",
                    "title": "Lady Evelyn",
                    "mood": "composed",
                    "color": "Emerald",
                    "triggers": ["Evelyn", "Lady Evelyn"],
                    "body": "# Lady Evelyn\n\n## Appearance & Presence\n- Fur-trimmed coat.",
                    "gm_secrets": "- Hid the signet ring under the floorboard.",
                },
                {
                    "type": "location",
                    "title": "The Hearth Room",
                    "triggers": ["Hearth Room", "fireplace"],
                    "body": "# The Hearth Room\n\n## Sensory Snapshot\n- Crackling pine logs.",
                },
            ],
        )
        self.assertEqual(res["slug"], "snowy-inn")
        self.assertEqual(len(res["created_entries"]), 3)
        self.assertEqual(res["session"]["rel_path"], "sessions/session-01.md")

        ov = server.get_scenario_overview("snowy-inn")
        self.assertIn("tavern-core/realism-mode", ov["craft_modules"])
        self.assertNotIn("tavern-core/freaky-mode", ov["craft_modules"])
        self.assertEqual(ov["state"]["present_cast"], ["lady-evelyn"])

        # Toggle freaky-mode & switch style via update_scenario_features
        upd = server.update_scenario_features(
            scenario="snowy-inn",
            style="cinematic-third",
            enable_craft_modules=["freaky-mode"],
            disable_craft_modules=["realism-mode"],
            visual_style="watercolor",
        )
        self.assertEqual(upd["style"], "cinematic-third")
        self.assertEqual(upd["visual_style"], "watercolor")
        self.assertIn("tavern-core/freaky-mode", upd["craft_modules"])
        self.assertNotIn("tavern-core/realism-mode", upd["craft_modules"])

        # Set cast color & delete lore entry by display name
        col_res = server.set_cast_color("snowy-inn", "Lady Evelyn", "Rose")
        self.assertEqual(col_res["color"], "Rose")
        del_res = server.delete_entry("snowy-inn", "The Hearth Room")
        self.assertEqual(del_res["deleted"], "lore/the-hearth-room.md")

        # Rename & delete scenario via manage_scenario
        ren = server.manage_scenario("snowy-inn", action="rename", new_title="Crimson Pass", new_slug="crimson-pass")
        self.assertEqual(ren["slug"], "crimson-pass")
        self.assertEqual(ren["title"], "Crimson Pass")
        rem = server.manage_scenario("crimson-pass", action="delete")
        self.assertEqual(rem["deleted_slug"], "crimson-pass")
        self.assertFalse((self.vault_dir / "scenarios" / "crimson-pass").exists())

    def test_custom_style_craft_and_ruleset_authoring_and_resolve_check(self) -> None:
        server.create_scenario(slug="noir-case", title="Noir Case", premise="Rain-slicked docks.")

        st_res = server.upsert_style_or_craft(
            kind="style",
            slug="noir-first-person",
            label="Noir 1st-Person",
            content="- Write in clipped 1st-person past tense.",
            activate_for_scenario="noir-case",
        )
        self.assertEqual(st_res["activated_for_scenario"], "noir-case")

        cm_res = server.upsert_style_or_craft(
            kind="craft_module",
            slug="dockside-cant",
            label="Dockside Cant",
            description="Harbor slang and terse understatement.",
            content="<cant>\nUse harbor vernacular sparingly.\n</cant>",
            activate_for_scenario="noir-case",
        )
        self.assertEqual(cm_res["module_id"], "dockside-cant")

        rs_res = server.upsert_ruleset(
            slug="noir-d100-lite",
            display_name="Noir d100 Lite",
            dice_formula="1d100",
            tiers=[
                {"min": 75, "label": "Clean Lead"},
                {"min": 40, "label": "Messy Clue"},
                {"min": 1, "label": "Heat Rises"},
            ],
            default_stats={"grit": 10, "instinct": 15},
            default_tracks={"sanity": {"current": 8, "max": 8}},
            activate_for_scenario="noir-case",
        )
        self.assertTrue(rs_res["ok"])
        ov = server.get_scenario_overview("noir-case")
        self.assertEqual(ov["style"], "noir-first-person")
        self.assertIn("dockside-cant", ov["craft_modules"])
        self.assertIn("rpg", ov["features"])
        self.assertEqual(ov["ruleset"], "noir-d100-lite")

        server.upsert_sheet(scenario="noir-case", character="Jack Cole")
        chk = server.resolve_check(scenario="noir-case", character="Jack Cole", stat="instinct")
        self.assertEqual(chk["ruleset"], "noir-d100-lite")
        self.assertEqual(chk["stat_value"], 15)

    def test_session_timeline_edit_rewind_and_fork_tools(self) -> None:
        server.create_scenario(slug="timeline-lab", title="Timeline Lab", premise="Testing rewinds.")
        server.create_session("timeline-lab", title="Session 1")
        for i in range(1, 5):
            role = "Player" if i % 2 == 1 else "Narrator"
            server.append_session_turn("timeline-lab", role=role, content=f"Turn {i} original text.", git_commit=False)

        ed = server.edit_session_turn("timeline-lab", turn_index=2, content="Turn 2 revised prose.")
        self.assertTrue(ed["ok"])

        fk = server.fork_session("timeline-lab", from_turn_index=3, switch_to=False)
        self.assertEqual(fk["fork_file"], "session-01-fork-1.md")

        rw = server.rewind_session("timeline-lab", turns_back=2)
        self.assertEqual(rw["removed_turns"], 2)
        self.assertEqual(rw["remaining_turns"], 2)
        self.assertTrue(Path(rw["archived_to"]).exists())

    def test_sillytavern_png_and_json_character_card_importer(self) -> None:
        v2_card = {
            "spec": "chara_card_v2",
            "spec_version": "2.0",
            "data": {
                "name": "Captain Vera",
                "nickname": "Vera",
                "description": "{{char}} commands the corsair brig *Blackwake* alongside {{user}}.",
                "personality": "Dry-witted, calculating, fiercely loyal to her crew.",
                "scenario": "{{char}} corners {{user}} in the chartroom after finding a forged manifest.",
                "first_mes": "\"Explain this seal, {{user}},\" {{char}} says, tapping the wax with her compass.",
                "alternate_greetings": [
                    "Rain lashes the stern windows as {{char}} slides a pistol across the oak table toward {{user}}.",
                    "\"You're late for watch, {{user}},\" {{char}} calls down from the quarterdeck.",
                ],
                "mes_example": "<START>\n{{user}}: \"It wasn't me.\"\n{{char}}: \"Save that for the harbour magistrate.\"",
                "post_history_instructions": "Keep naval details tactile and unsentimental.",
                "tags": ["pirate", "adventure"],
                "character_book": {
                    "entries": [
                        {
                            "keys": ["Blackwake", "corsair brig"],
                            "comment": "The Blackwake",
                            "content": "A fast twin-masted brigantine captured off Port Royal.",
                            "enabled": True,
                            "constant": False,
                        },
                        {
                            "keys": ["Disabled Entry"],
                            "content": "Should not import.",
                            "enabled": False,
                        },
                    ]
                },
            },
        }
        b64_payload = base64.b64encode(json.dumps(v2_card).encode("utf-8"))
        png_bytes = _make_minimal_png_with_chunk(b"tEXt", b"chara\x00" + b64_payload)
        png_path = Path(self._tmp.name) / "captain-vera.png"
        png_path.write_bytes(png_bytes)

        imp = server.import_character_card(
            source=str(png_path),
            user_name="Rafe",
            user_persona="- Former Royal Navy cartographer.",
        )
        self.assertTrue(imp["ok"])
        self.assertEqual(imp["mode"], "new_scenario")
        self.assertEqual(imp["scenario"], "captain-vera")
        self.assertEqual(imp["portrait_installed"], "assets/portraits/captain-vera.png")
        self.assertEqual(imp["imported_lore_entries"], ["lore/the-blackwake.md"])
        self.assertEqual(imp["session_started"], "sessions/session-01.md")
        self.assertEqual(imp["alternate_greetings_archived"], 2)

        # Verify macros replaced in cast card & Turn 1 swipes visible in HUD
        vera_card = server.get_entry("captain-vera", "cast/captain-vera.md")
        self.assertIn("Captain Vera commands the corsair brig *Blackwake* alongside Rafe.", vera_card["content"])
        self.assertNotIn("{{char}}", vera_card["content"])
        self.assertNotIn("{{user}}", vera_card["content"])

        swipes = hud.ui_list_swipes(scenario="captain-vera", turn_index=1).structured_content
        self.assertEqual(len(swipes["takes"]), 3)
        self.assertIn("Explain this seal, Rafe", swipes["takes"][0]["content"])

        # Also test adding a zTXt V3 PNG card as an NPC into an existing scenario
        v3_npc = {
            "spec": "chara_card_v3",
            "data": {
                "name": "Boatswain Pike",
                "description": "{{char}} keeps the lower gun deck running.",
            },
        }
        ztxt_data = b"ccv3\x00\x00" + zlib.compress(base64.b64encode(json.dumps(v3_npc).encode("utf-8")))
        npc_png = Path(self._tmp.name) / "pike.png"
        npc_png.write_bytes(_make_minimal_png_with_chunk(b"zTXt", ztxt_data))

        imp_npc = server.import_character_card(source=str(npc_png), target_scenario="captain-vera")
        self.assertEqual(imp_npc["mode"], "add_npc")
        self.assertEqual(imp_npc["cast_card"], "cast/boatswain-pike.md")
        self.assertTrue((self.vault_dir / "scenarios" / "captain-vera" / "assets" / "portraits" / "boatswain-pike.png").exists())

    def test_group_a_knobs_premise_clerk_interval_narrator_model_and_deletes(self) -> None:
        server.create_scenario(slug="knob-lab", title="Knob Lab", premise="Initial premise.", tone="Warm.")

        # 1. Rewrite scenario.md premise, tone & guardrails via manage_scenario(action='update')
        server.manage_scenario(
            "knob-lab",
            action="update",
            premise="Updated noir harbor premise.",
            tone="Bleak, foggy, high-stakes.",
            guardrails="- Strict first-person noir constraints.",
        )
        ov0 = server.get_scenario_overview("knob-lab")
        self.assertIn("Updated noir harbor premise.", ov0["scenario_md"])
        self.assertIn("Bleak, foggy, high-stakes.", ov0["scenario_md"])
        self.assertIn("Strict first-person noir constraints.", ov0["scenario_md"])

        # 2. Tune recent_turns, clerk_interval & narrator_model via update_scenario_features
        upd = server.update_scenario_features(
            scenario="knob-lab",
            recent_turns=24,
            clerk_interval=2,
            narrator_model="flash",
        )
        self.assertEqual(upd["recent_turns"], 24)
        self.assertEqual(upd["clerk_interval"], 2)
        self.assertEqual(upd["narrator_model"], "flash")

        server.create_session("knob-lab", title="Session 1")
        c1 = server.commit_narrator_turn("knob-lab", content="Opening beat.", role="Opening", git_commit=False)
        self.assertFalse(c1["clerk_due"])
        c2 = server.commit_narrator_turn("knob-lab", content="Second beat.", role="Narrator", git_commit=False)
        self.assertTrue(c2["clerk_due"])

        # Setting clerk_interval=0 disables periodic clerk triggers
        server.update_scenario_features(scenario="knob-lab", clerk_interval=0, narrator_model="inherit")
        c3 = server.commit_narrator_turn("knob-lab", content="Third beat.", role="Narrator", git_commit=False)
        self.assertFalse(c3["clerk_due"])
        self.assertEqual(server.get_scenario_overview("knob-lab")["narrator_model"], "inherit")

        # 3. Delete custom styles, craft modules, rulesets, and oracle packs/tables via MCP
        server.upsert_style_or_craft(kind="style", slug="temp-style", content="- Temporary style.")
        self.assertTrue((self.vault_dir / "_styles" / "temp-style.md").exists())
        server.upsert_style_or_craft(kind="style", slug="temp-style", delete=True)
        self.assertFalse((self.vault_dir / "_styles" / "temp-style.md").exists())

        server.upsert_style_or_craft(kind="craft_module", slug="temp-mod", content="<tmp>Rule</tmp>")
        self.assertTrue((self.vault_dir / "_styles" / "_modules" / "temp-mod.md").exists())
        server.upsert_style_or_craft(kind="craft_module", slug="temp-mod", delete=True)
        self.assertFalse((self.vault_dir / "_styles" / "_modules" / "temp-mod.md").exists())

        server.upsert_ruleset(slug="temp-rs", display_name="Temp RS", dice_formula="2d6")
        self.assertTrue((self.vault_dir / "_rulesets" / "temp-rs.yaml").exists())
        server.upsert_ruleset(slug="temp-rs", delete=True)
        self.assertFalse((self.vault_dir / "_rulesets" / "temp-rs.yaml").exists())

        server.upsert_oracle_pack(
            pack_slug="temp-oracles",
            scenario="knob-lab",
            tables={"t1": {"entries": ["A", "B"]}, "t2": {"entries": ["C", "D"]}},
        )
        server.upsert_oracle_pack(pack_slug="temp-oracles", scenario="knob-lab", delete_tables=["t1"])
        rem_tables = [t["table"] for t in server.list_oracles("knob-lab")["tables"]]
        self.assertNotIn("t1", rem_tables)
        self.assertIn("t2", rem_tables)
        server.upsert_oracle_pack(pack_slug="temp-oracles", scenario="knob-lab", delete=True)
        self.assertFalse((self.vault_dir / "scenarios" / "knob-lab" / "oracles" / "temp-oracles.yaml").exists())


if __name__ == "__main__":
    unittest.main()
