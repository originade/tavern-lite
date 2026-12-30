from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

import server  # noqa: E402
from tavern_lite import core, hud, lorebook, scenarios  # noqa: E402


class _MockLSHandler(BaseHTTPRequestHandler):
    calls: list[tuple[str, dict]] = []
    titles: dict[str, str] = {}

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode("utf-8") if length else "{}"
        body = json.loads(raw) if raw else {}
        self.__class__.calls.append((self.path, body))

        if self.path.endswith("/GetConversation"):
            cid = body.get("conversationId", "")
            resp = {
                "id": cid,
                "metadata": {"createTime": "2026-12-30T00:00:00Z"},
                "annotations": {"title": self.__class__.titles.get(cid, "Untitled Chat")},
            }
        elif self.path.endswith("/UpdateConversation"):
            cid = body.get("conversationId", "")
            new_title = (body.get("annotations") or {}).get("title")
            if new_title is not None:
                self.__class__.titles[cid] = new_title
            resp = {
                "id": cid,
                "annotations": {"title": self.__class__.titles.get(cid, "")},
            }
        elif self.path.endswith("/ListConversations"):
            convs = [
                {
                    "id": cid,
                    "metadata": {},
                    "annotations": {"title": title},
                }
                for cid, title in self.__class__.titles.items()
            ]
            resp = {"conversations": convs}
        else:
            resp = {}

        out = json.dumps(resp).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return


class TestSettingsDrawerAndCastColors(unittest.TestCase):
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

    def test_settings_drawer_separated_from_director_in_compiled_ui(self) -> None:
        ui_html = (PLUGIN_ROOT / "ui" / "app.html").read_text(encoding="utf-8")
        self.assertIn('id="navSettings"', ui_html)
        self.assertIn('data-drawer="settings"', ui_html)
        self.assertIn('id="drawer-settings"', ui_html)

        dir_start = ui_html.index('id="drawer-director"')
        set_start = ui_html.index('id="drawer-settings"')
        ora_start = ui_html.index('id="drawer-oracles"')

        director_block = ui_html[dir_start:set_start]
        settings_block = ui_html[set_start:ora_start]

        # Story-direction controls remain in Director
        self.assertIn('id="anInput"', director_block)
        self.assertIn('id="cardCraftPacks"', director_block)
        self.assertIn('id="cardBackdrops"', director_block)
        self.assertIn('id="cardClueLedger"', director_block)

        # Settings, colors, modules, add-ons, vault config & diagnostics live in Settings
        for marker in (
            'id="cardChatBinding"',
            'id="cardCastColors"',
            'id="cardScenarioModules"',
            'id="featurePresetsRow"',
            'id="cardAddons"',
            'id="cardVaultConfig"',
            'id="cardHookMonitor"',
            'id="chkShowTelemetry"',
            'id="chkAutoRenameChat"',
        ):
            self.assertIn(marker, settings_block)
            self.assertNotIn(marker, director_block)

        # Palette includes Emerald & Slate and hex picker support
        self.assertIn("name: 'Emerald'", ui_html)
        self.assertIn("name: 'Slate'", ui_html)
        self.assertIn("class=\"color-swatch-btn", ui_html)
        self.assertIn("class=\"cast-hex-input\"", ui_html)

    def test_ui_set_cast_color_persists_and_preserves_gm_secrets(self) -> None:
        scenarios.create_scenario(slug="color-test", title="Color Test", premise="Testing cast colors.")
        lorebook.upsert_entry(
            scenario="color-test",
            category="cast",
            slug="claire-lin",
            title="Claire Lin",
            body="# Claire Lin\n\n## Appearance & Presence\n- Sharp coat.",
            frontmatter={"type": "npc", "name": "Claire Lin", "color": "Emerald"},
            gm_secrets="- Secretly holds the vault key.",
        )

        # Set custom hex color
        res = hud.ui_set_cast_color(scenario="color-test", slug="claire-lin", color="#ff66aa")
        payload = res.structured_content
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["color"], "#ff66aa")
        cast_entry = next(c for c in payload["cast"] if c["slug"] == "claire-lin")
        self.assertEqual(cast_entry["color"], "#ff66aa")

        # GM Secrets remain intact
        full_entry = lorebook.get_entry("color-test", "cast/claire-lin.md", include_gm_secrets=True)
        self.assertIn("Secretly holds the vault key.", full_entry["raw"])

        # Resetting to auto clears color frontmatter cleanly
        res_auto = hud.ui_set_cast_color(scenario="color-test", slug="claire-lin", color="auto")
        payload_auto = res_auto.structured_content
        self.assertIsNone(payload_auto["color"])
        cast_entry_auto = next(c for c in payload_auto["cast"] if c["slug"] == "claire-lin")
        self.assertIsNone(cast_entry_auto["color"])


class TestChatBindingAndAutoRename(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name) / "data"
        self.vault_dir = Path(self._tmp.name) / "vault"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        core._ensure_vault_initialized(self.vault_dir)

        _MockLSHandler.calls = []
        _MockLSHandler.titles = {"conv-alpha": "New Chat", "conv-beta": "Another Chat"}
        self.httpd = HTTPServer(("127.0.0.1", 0), _MockLSHandler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

        self._env_patch = patch.dict(
            os.environ,
            {
                "TAVERN_DATA_DIR": str(self.data_dir),
                "TAVERN_VAULT_PATH": str(self.vault_dir),
                "ANTIGRAVITY_LS_ADDRESS": f"127.0.0.1:{self.port}",
                "ANTIGRAVITY_CSRF_TOKEN": "test-csrf-token",
            },
            clear=False,
        )
        self._env_patch.start()
        os.environ.pop("ANTIGRAVITY_CONVERSATION_ID", None)
        self._old_cli_data = core._CLI_DATA_DIR
        self._old_cli_vault = core._CLI_VAULT_PATH
        core._CLI_DATA_DIR = self.data_dir
        core._CLI_VAULT_PATH = self.vault_dir

        scenarios.create_scenario(slug="alpha-harbor", title="Alpha Harbor", premise="First story.")
        scenarios.create_scenario(slug="zeta-station", title="Zeta Station", premise="Second story.")

    def tearDown(self) -> None:
        core._CLI_DATA_DIR = self._old_cli_data
        core._CLI_VAULT_PATH = self._old_cli_vault
        self._env_patch.stop()
        self.httpd.shutdown()
        self.httpd.server_close()
        self._tmp.cleanup()

    def test_dashboard_remembers_assigned_chat_and_last_active_story(self) -> None:
        # Bind conv-alpha -> zeta-station and verify auto-rename via ConversationService
        res = server.bind_chat_to_scenario(
            scenario="zeta-station",
            conversation_id="conv-alpha",
            rename_chat=True,
        )
        self.assertTrue(res["bound"])
        self.assertTrue(res["renamed"])
        self.assertEqual(_MockLSHandler.titles["conv-alpha"], "Zeta Station")

        # Opening dashboard with scenario=None inside conv-alpha automatically selects zeta-station (not alpha-harbor!)
        dash_alpha = hud._build_dashboard_payload(scenario=None, conversation_id="conv-alpha")
        self.assertEqual(dash_alpha["active"]["slug"], "zeta-station")
        self.assertEqual(dash_alpha["chat_prefs"]["source"], "chat_binding")

        # Bind conv-beta -> alpha-harbor with auto_rename_chat disabled
        core.update_chat_preferences(auto_rename_chat=False)
        res_beta = server.bind_chat_to_scenario(
            scenario="alpha-harbor",
            conversation_id="conv-beta",
        )
        self.assertTrue(res_beta["bound"])
        self.assertFalse(res_beta["renamed"])
        self.assertEqual(_MockLSHandler.titles["conv-beta"], "Another Chat")

        # Each chat automatically resolves to its own assigned story!
        self.assertEqual(
            hud._build_dashboard_payload(scenario=None, conversation_id="conv-alpha")["active"]["slug"],
            "zeta-station",
        )
        self.assertEqual(
            hud._build_dashboard_payload(scenario=None, conversation_id="conv-beta")["active"]["slug"],
            "alpha-harbor",
        )

    def test_bind_chat_cli_script_renames_current_conversation(self) -> None:
        env = dict(os.environ)
        env["ANTIGRAVITY_CONVERSATION_ID"] = "conv-beta"
        script = PLUGIN_ROOT / "scripts" / "bind_chat.py"
        proc = subprocess.run(
            [sys.executable, str(script), "--scenario", "zeta-station"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        out = json.loads(proc.stdout)
        self.assertTrue(out["ok"])
        self.assertTrue(out["bound"])
        self.assertTrue(out["renamed"])
        self.assertEqual(_MockLSHandler.titles["conv-beta"], "Zeta Station")


if __name__ == "__main__":
    unittest.main()
