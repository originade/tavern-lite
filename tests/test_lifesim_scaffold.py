from __future__ import annotations

import os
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
from tavern_lite.core import (  # noqa: E402
    ALL_FEATURE_IDS,
    FEATURE_MODULES,
    FEATURE_PRESETS,
    LEGACY_DEFAULT_FEATURE_IDS,
    _render_markdown,
    _vault,
    _write_yaml,
    get_enabled_addons,
    is_addon_enabled,
    normalize_preset_name,
    resolve_scenario_features,
)
from tavern_lite.hud import _build_dashboard_payload, ui_toggle_addon, ui_update_features  # noqa: E402
from tavern_lite.scenarios import (  # noqa: E402
    configure_addons,
    create_scenario,
    get_scenario_overview,
    update_scenario_features,
)
from tavern_lite.sessions import (  # noqa: E402
    append_session_turn,
    create_session,
    prepare_turn_packet,
    read_warm_turn,
)
from tavern_lite.sim import (  # noqa: E402
    ALL_LIFESIM_SUBTOGGLE_IDS,
    LIFESIM_SUBTOGGLES,
    configure_lifesim,
    is_lifesim_enabled,
    is_subtoggle_enabled,
    load_lifesim_config,
    resolve_lifesim_modules,
    save_lifesim_config,
    sim_config_path,
    sim_dir,
)


class TestLifeSimFeatureResolution(unittest.TestCase):
    def test_feature_modules_and_presets_include_opt_in_lifesim(self) -> None:
        ids = [f["id"] for f in FEATURE_MODULES]
        self.assertIn("lifesim", ids)
        self.assertIn("lifesim", ALL_FEATURE_IDS)
        self.assertNotIn("lifesim", LEGACY_DEFAULT_FEATURE_IDS)

        self.assertIn("life-sim", FEATURE_PRESETS)
        self.assertIn("lifesim", FEATURE_PRESETS["life-sim"]["features"])
        self.assertEqual(normalize_preset_name("lifesim"), "life-sim")
        self.assertEqual(normalize_preset_name("life-sim"), "life-sim")

        for non_sim_preset in ("barebones", "living-world", "solo-rpg"):
            self.assertNotIn(
                "lifesim",
                FEATURE_PRESETS[non_sim_preset]["features"],
                f"Preset {non_sim_preset} must keep lifesim off by default",
            )

    def test_legacy_scenario_backward_compatibility(self) -> None:
        # Legacy scenario with neither `features` nor `preset`
        resolved = resolve_scenario_features({"type": "scenario", "title": "Legacy"})
        self.assertEqual(resolved, list(LEGACY_DEFAULT_FEATURE_IDS))
        self.assertNotIn("lifesim", resolved)

        # Legacy scenario with unknown preset and no features
        resolved_unknown = resolve_scenario_features({"preset": "nonexistent"})
        self.assertEqual(resolved_unknown, list(LEGACY_DEFAULT_FEATURE_IDS))
        self.assertNotIn("lifesim", resolved_unknown)

    def test_explicit_features_and_presets_resolution(self) -> None:
        self.assertEqual(
            resolve_scenario_features({"preset": "life-sim"}),
            FEATURE_PRESETS["life-sim"]["features"],
        )
        self.assertEqual(
            resolve_scenario_features({"preset": "lifesim"}),
            FEATURE_PRESETS["life-sim"]["features"],
        )
        self.assertEqual(
            resolve_scenario_features({"features": ["craft", "lifesim"]}),
            ["craft", "lifesim"],
        )
        self.assertEqual(
            resolve_scenario_features({"features": "lifesim"}),
            ["lifesim"],
        )
        self.assertEqual(
            resolve_scenario_features({"features": "life-sim"}),
            FEATURE_PRESETS["life-sim"]["features"],
        )


class TestLifeSimConfigAndIsolation(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name) / "data"
        self.vault = Path(self._tmp.name) / "vault"
        self._prev_env = os.environ.get("TAVERN_VAULT_PATH")
        self._prev_data_env = os.environ.get("TAVERN_DATA_DIR")
        self._prev_addon_env = os.environ.get("TAVERN_ENABLE_ADDONS")
        os.environ["TAVERN_VAULT_PATH"] = str(self.vault)
        os.environ["TAVERN_DATA_DIR"] = str(self.data_dir)
        os.environ.pop("TAVERN_ENABLE_ADDONS", None)
        _vault()

    def tearDown(self) -> None:
        # Ensure agents/tavern-texter.md is cleaned up if toggled during test
        configure_addons(lifesim=False)
        if self._prev_env is None:
            os.environ.pop("TAVERN_VAULT_PATH", None)
        else:
            os.environ["TAVERN_VAULT_PATH"] = self._prev_env
        if self._prev_data_env is None:
            os.environ.pop("TAVERN_DATA_DIR", None)
        else:
            os.environ["TAVERN_DATA_DIR"] = self._prev_data_env
        if self._prev_addon_env is None:
            os.environ.pop("TAVERN_ENABLE_ADDONS", None)
        else:
            os.environ["TAVERN_ENABLE_ADDONS"] = self._prev_addon_env
        self._tmp.cleanup()

    def _create_legacy_scenario(self, slug: str = "legacy-town") -> Path:
        sdir = self.vault / "scenarios" / slug
        for sub in ("cast", "lore", "threads", "sessions", "chronicle", "gm-notes"):
            (sdir / sub).mkdir(parents=True, exist_ok=True)
        # Legacy scenario.md with NO `features` or `preset` frontmatter
        fm = {
            "type": "scenario",
            "title": "Legacy Town",
            "slug": slug,
            "style": "slice-of-life-default",
            "status": "active",
        }
        (sdir / "scenario.md").write_text(_render_markdown(fm, "# Legacy Town\n"), encoding="utf-8")
        _write_yaml(
            sdir / "state.yaml",
            {
                "date": "2026-10-13",
                "day_of_week": "Tuesday",
                "time": "09:00",
                "weather": "clear",
                "location": "Corner Cafe",
                "present_cast": [],
                "chaos_factor": 5,
                "active_session": None,
                "scene_start_turn": 1,
                "scene_anchor": [],
                "scene_digests": [],
                "clocks": [],
                "upcoming_events": [],
            },
        )
        (sdir / "authors-note.md").write_text("# Author's Note\nKeep it grounded.\n", encoding="utf-8")
        return sdir

    def test_new_scenario_defaults_to_barebones_and_hides_dormant_lifesim(self) -> None:
        self.assertFalse(is_addon_enabled("lifesim"))
        self.assertEqual(get_enabled_addons(), [])

        default_scen = create_scenario(
            slug="clean-default",
            title="Clean Default",
            premise="A barebones default scenario.",
            vault_path=str(self.vault),
        )
        self.assertEqual(default_scen["features"], ["craft"])

        ov = get_scenario_overview("clean-default", vault_path=str(self.vault))
        self.assertEqual(ov["preset"], "barebones")
        self.assertNotIn("lifesim", [f["id"] for f in ov["available_features"]])
        self.assertNotIn("life-sim", ov["feature_presets"])
        self.assertEqual(ov["available_lifesim_toggles"], [])
        self.assertEqual(ov["addons"][0]["id"], "lifesim")
        self.assertFalse(ov["addons"][0]["enabled"])

        # Enabling the Life-Sim Add-On unlocks preset, feature chip, and sub-toggles
        toggle_res = ui_toggle_addon("lifesim", True, scenario="clean-default")
        self.assertTrue(toggle_res.structured_content["ok"])
        self.assertTrue(is_addon_enabled("lifesim"))
        ov_on = get_scenario_overview("clean-default", vault_path=str(self.vault))
        self.assertIn("lifesim", [f["id"] for f in ov_on["available_features"]])
        self.assertIn("life-sim", ov_on["feature_presets"])
        self.assertEqual(len(ov_on["available_lifesim_toggles"]), 5)

        # Disabling hides it cleanly again
        configure_addons(lifesim=False)
        self.assertFalse(is_addon_enabled("lifesim"))

    def test_disabled_scenarios_create_no_sim_files(self) -> None:
        for preset in ("barebones", "living-world", "solo-rpg"):
            slug = f"scen-{preset}"
            res = create_scenario(
                slug=slug,
                title=f"Test {preset}",
                premise="A simple test premise.",
                preset=preset,
                vault_path=str(self.vault),
            )
            sdir = Path(res["path"])
            self.assertNotIn("lifesim", res["features"])
            self.assertNotIn("lifesim_config", res)
            self.assertFalse(sim_dir(sdir).exists())
            self.assertFalse(is_lifesim_enabled(sdir))
            for sub in ALL_LIFESIM_SUBTOGGLE_IDS:
                self.assertFalse(is_subtoggle_enabled(sdir, sub))

            # Inspecting overview, dashboard, and configure_lifesim must not create sim/
            ov = get_scenario_overview(slug, vault_path=str(self.vault))
            self.assertIsNone(ov["lifesim_config"])
            self.assertEqual(ov["available_lifesim_toggles"], [])

            dash = _build_dashboard_payload(scenario=slug, vault_path=str(self.vault))
            self.assertIsNone(dash["active"]["overview"]["lifesim_config"])

            cfg_res = configure_lifesim(slug, vault_path=str(self.vault))
            self.assertFalse(cfg_res["enabled"])
            self.assertIsNone(cfg_res["config_path"])
            self.assertFalse(sim_dir(sdir).exists())

            off_res = configure_lifesim(slug, enabled=False, vault_path=str(self.vault))
            self.assertFalse(off_res["enabled"])
            self.assertFalse(sim_dir(sdir).exists())

    def test_legacy_scenario_turn_packet_and_warm_turn_unchanged(self) -> None:
        sdir = self._create_legacy_scenario("legacy-rp")
        create_session("legacy-rp", title="Session 1", vault_path=str(self.vault))
        append_session_turn(
            "legacy-rp",
            role="Player",
            content="I order an espresso and glance toward the window.",
            git_commit=False,
            vault_path=str(self.vault),
        )

        pkt = prepare_turn_packet(
            "legacy-rp",
            vault_path=str(self.vault),
        )
        self.assertNotIn("lifesim", pkt["features"])
        self.assertNotIn("sim", pkt)
        self.assertNotIn("lifesim", pkt)
        self.assertFalse(sim_dir(sdir).exists())

        append_session_turn(
            "legacy-rp",
            role="Player",
            content="I stir the coffee and wait.",
            git_commit=False,
            vault_path=str(self.vault),
        )
        warm = read_warm_turn(
            "legacy-rp",
            vault_path=str(self.vault),
        )
        self.assertNotIn("sim", warm)
        self.assertNotIn("lifesim", warm)
        self.assertEqual(len(warm["new_turns"]), 1)
        self.assertFalse(sim_dir(sdir).exists())

    def test_lifesim_preset_and_subtoggle_persistence(self) -> None:
        res = create_scenario(
            slug="oakwood",
            title="Oakwood",
            premise="A small coastal town.",
            preset="life-sim",
            vault_path=str(self.vault),
        )
        sdir = Path(res["path"])
        self.assertIn("lifesim", res["features"])
        self.assertTrue(sim_config_path(sdir).exists())
        self.assertTrue(is_lifesim_enabled(sdir))
        for sub in ALL_LIFESIM_SUBTOGGLE_IDS:
            self.assertTrue(is_subtoggle_enabled(sdir, sub))

        # Toggle individual sub-modules via configure_lifesim MCP tool
        upd = configure_lifesim(
            "oakwood",
            needs=False,
            phone=False,
            vault_path=str(self.vault),
        )
        self.assertTrue(upd["enabled"])
        self.assertFalse(upd["modules"]["needs"])
        self.assertFalse(upd["modules"]["phone"])
        self.assertTrue(upd["modules"]["map"])
        self.assertTrue(upd["modules"]["schedules"])
        self.assertTrue(upd["modules"]["economy"])

        # Reload from disk and verify persistence
        reloaded = load_lifesim_config(sdir)
        self.assertEqual(reloaded["version"], 1)
        self.assertFalse(reloaded["modules"]["needs"])
        self.assertFalse(reloaded["modules"]["phone"])
        self.assertFalse(is_subtoggle_enabled(sdir, "needs"))
        self.assertTrue(is_subtoggle_enabled(sdir, "map"))

        # Preserve extra future sub-module keys in sim/config.yaml
        raw = yaml.safe_load(sim_config_path(sdir).read_text(encoding="utf-8"))
        raw["future_needs_tuning"] = {"decay_scale": 0.5}
        sim_config_path(sdir).write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")

        save_lifesim_config(sdir, {"economy": False})
        after = yaml.safe_load(sim_config_path(sdir).read_text(encoding="utf-8"))
        self.assertEqual(after["future_needs_tuning"], {"decay_scale": 0.5})
        self.assertFalse(after["modules"]["economy"])
        self.assertFalse(after["modules"]["needs"])

    def test_ui_update_features_and_toggle_off_on_roundtrip(self) -> None:
        create_scenario(
            slug="maple-st",
            title="Maple Street",
            premise="Suburban life.",
            preset="living-world",
            vault_path=str(self.vault),
        )
        sdir = self.vault / "scenarios" / "maple-st"
        self.assertFalse(sim_dir(sdir).exists())

        # Enable lifesim via ui_update_features
        r_on = ui_update_features(
            scenario="maple-st",
            preset="life-sim",
        )
        sc_on = r_on.structured_content
        self.assertIn("lifesim", sc_on["features"])
        self.assertEqual(sc_on["preset"], "life-sim")
        self.assertTrue(sc_on["lifesim_config"]["modules"]["map"])
        self.assertTrue(sim_config_path(sdir).exists())

        # Toggle a sub-module via ui_update_features
        r_sub = ui_update_features(
            scenario="maple-st",
            lifesim_config={"phone": False, "needs": False},
        )
        sc_sub = r_sub.structured_content
        self.assertFalse(sc_sub["lifesim_config"]["modules"]["phone"])
        self.assertFalse(sc_sub["lifesim_config"]["modules"]["needs"])
        self.assertTrue(sc_sub["lifesim_config"]["modules"]["map"])

        # Turn lifesim off -> sub-toggles report disabled & overview hides lifesim_config
        r_off = update_scenario_features(
            scenario="maple-st",
            preset="living-world",
            vault_path=str(self.vault),
        )
        self.assertNotIn("lifesim", r_off["features"])
        self.assertIsNone(r_off["lifesim_config"])
        self.assertFalse(is_lifesim_enabled(sdir))
        self.assertFalse(is_subtoggle_enabled(sdir, "map"))

        # Turn lifesim back on -> previous sub-toggle choices are preserved
        r_back = update_scenario_features(
            scenario="maple-st",
            features=["craft", "continuity", "backdrops", "lifesim"],
            vault_path=str(self.vault),
        )
        self.assertFalse(r_back["lifesim_config"]["modules"]["phone"])
        self.assertFalse(r_back["lifesim_config"]["modules"]["needs"])
        self.assertTrue(r_back["lifesim_config"]["modules"]["map"])

    def test_invalid_subtoggle_raises_value_error(self) -> None:
        create_scenario(
            slug="bad-toggle",
            title="Bad Toggle",
            premise="Test.",
            preset="life-sim",
            vault_path=str(self.vault),
        )
        with self.assertRaises(ValueError):
            configure_lifesim("bad-toggle", subtoggles={"teleportation": True}, vault_path=str(self.vault))

    def test_flat_yaml_config_supported_on_read(self) -> None:
        mods = resolve_lifesim_modules({"map": True, "schedules": False, "needs": False})
        self.assertTrue(mods["map"])
        self.assertFalse(mods["schedules"])
        self.assertFalse(mods["needs"])
        self.assertTrue(mods["economy"])
        self.assertTrue(mods["phone"])

    def test_mcp_exports_and_ui_gating(self) -> None:
        self.assertTrue(callable(server.configure_addons))
        self.assertTrue(callable(configure_lifesim))
        self.assertEqual(len(LIFESIM_SUBTOGGLES), 5)

        # Verify a fresh server process with dormant config does NOT load `tavern_lite.sim`
        fresh_data = Path(self._tmp.name) / "dormant-server-data"
        env = dict(os.environ, TAVERN_DATA_DIR=str(fresh_data))
        env.pop("TAVERN_ENABLE_ADDONS", None)
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys, server; assert 'tavern_lite.sim' not in sys.modules",
            ],
            cwd=str(PLUGIN_ROOT),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

        ui_html = (PLUGIN_ROOT / "ui" / "app.html").read_text(encoding="utf-8")
        self.assertIn('id="lifesimSubWrap" style="display:none;', ui_html)
        self.assertIn('id="cardAddons"', ui_html)
        self.assertIn("ui_toggle_addon", ui_html)
        self.assertIn("feats.has('lifesim')", ui_html)
        self.assertIn("lifesim_config", ui_html)
        self.assertNotIn("'lifesim'", ui_html.split("function getActiveFeatures")[1].split("}")[0])

    def test_fast_hook_import_stays_isolated(self) -> None:
        env = dict(os.environ, TAVERN_HOOK_FAST_IMPORT="1")
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys, tavern_lite.sessions; assert 'tavern_lite.sim' not in sys.modules",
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
