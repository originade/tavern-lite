from __future__ import annotations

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

import server  # noqa: E402
from tavern_lite.continuity import build_clerk_window_packet  # noqa: E402
from tavern_lite.core import _read_yaml, _vault, _write_yaml  # noqa: E402
from tavern_lite.hud import (  # noqa: E402
    _build_dashboard_payload,
    ui_load_dashboard,
    ui_mark_feed_seen,
    ui_post_pc_update,
)
from tavern_lite.lorebook import upsert_entry  # noqa: E402
from tavern_lite.scenarios import create_scenario  # noqa: E402
from tavern_lite.sim import (  # noqa: E402
    append_feed_posts,
    build_feed_dashboard,
    build_phone_dashboard,
    configure_lifesim,
    get_social_feed,
    load_social_feed,
    mark_feed_seen,
    post_pc_update,
    sim_dir,
    sim_feed_path,
    sim_phone_dir,
    upsert_location,
)


class TestLifeSimPhoneFeed(unittest.TestCase):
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
            start_date="2026-11-04",
            day_of_week="Wednesday",
            start_time="10:15",
            location="Corner Roastery",
            vault_path=str(self.vault),
        )
        self.sdir = self.vault / "scenarios" / "harborview"

    def tearDown(self) -> None:
        if self._prev_env is None:
            os.environ.pop("TAVERN_VAULT_PATH", None)
        else:
            os.environ["TAVERN_VAULT_PATH"] = self._prev_env
        self._tmp.cleanup()

    def _seed_cast_and_map(self) -> None:
        upsert_location(
            "harborview",
            location_id="corner-roastery",
            name="Corner Roastery",
            district="Pier District",
            open_hours="07:00-18:00",
            vault_path=str(self.vault),
        )
        upsert_location(
            "harborview",
            location_id="boardwalk-market",
            name="Boardwalk Market",
            district="Waterfront",
            open_hours="08:00-20:00",
            vault_path=str(self.vault),
        )

        upsert_entry(
            "harborview",
            category="cast",
            slug="alex-rivera",
            title="Alex Rivera",
            frontmatter={
                "type": "pc",
                "status": "active",
                "name": "Alex Rivera",
                "handle": "@alex_r",
            },
            body="The player character.",
            vault_path=str(self.vault),
        )
        upsert_entry(
            "harborview",
            category="cast",
            slug="maya-lin",
            title="Maya Lin",
            frontmatter={
                "type": "npc",
                "status": "active",
                "name": "Maya Lin",
                "role": "Florist",
            },
            body=(
                "## Profile\nRuns the flower stall near the pier.\n\n"
                "## GM Secrets\nSECRET_FEED_TOKEN_MAYA_4412: Quietly bidding on a bigger shop.\n"
            ),
            vault_path=str(self.vault),
        )
        upsert_entry(
            "harborview",
            category="cast",
            slug="sam-okafor",
            title="Sam Okafor",
            frontmatter={
                "type": "npc",
                "status": "active",
                "name": "Sam Okafor",
                "handle": "@sam_brews",
                "role": "Barista",
            },
            body="Pulls shots at Corner Roastery.",
            vault_path=str(self.vault),
        )

    def test_isolation_disabled_gating_reexports_and_fast_import(self) -> None:
        # 1. Non-Life-Sim scenario: zero files, read-only empty, writes raise
        create_scenario(
            slug="classic-noir",
            title="Classic Noir",
            premise="No life-sim.",
            preset="living-world",
            vault_path=str(self.vault),
        )
        classic_dir = self.vault / "scenarios" / "classic-noir"
        self.assertFalse(sim_dir(classic_dir).exists())

        feed_off = get_social_feed("classic-noir", vault_path=str(self.vault))
        self.assertTrue(feed_off["ok"])
        self.assertFalse(feed_off["enabled"])
        self.assertFalse(feed_off["lifesim_enabled"])
        self.assertEqual(feed_off["posts"], [])
        self.assertEqual(feed_off["unread_count"], 0)
        self.assertEqual(feed_off["total_count"], 0)

        dash_feed_off = build_feed_dashboard(classic_dir)
        self.assertFalse(dash_feed_off["enabled"])
        self.assertEqual(dash_feed_off["posts"], [])

        with self.assertRaises(ValueError):
            append_feed_posts(
                "classic-noir",
                [{"author_name": "Harbor Weather", "body": "Rain moving in."}],
                vault_path=str(self.vault),
            )
        with self.assertRaises(ValueError):
            post_pc_update("classic-noir", "Hello world", vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            mark_feed_seen(classic_dir)

        self.assertFalse(sim_dir(classic_dir).exists())
        self.assertFalse(sim_phone_dir(classic_dir).exists())

        clerk_classic = build_clerk_window_packet("classic-noir", vault_path=str(self.vault))
        self.assertNotIn("lifesim_enabled", clerk_classic)
        self.assertNotIn("sim_phone_enabled", clerk_classic)

        # 2. Life-Sim enabled with phone=True: strictly read-only until write
        self.assertFalse(sim_phone_dir(self.sdir).exists())
        res_empty = get_social_feed("harborview", vault_path=str(self.vault))
        self.assertTrue(res_empty["enabled"])
        self.assertFalse(res_empty["exists"])
        self.assertEqual(res_empty["posts"], [])
        self.assertEqual(res_empty["unread_count"], 0)
        self.assertFalse(sim_phone_dir(self.sdir).exists())

        phone_dash = build_phone_dashboard(self.sdir, "harborview", self.vault)
        self.assertTrue(phone_dash["enabled"])
        self.assertTrue(phone_dash["feed"]["enabled"])
        self.assertEqual(phone_dash["feed"]["posts"], [])
        self.assertEqual(phone_dash["badges"]["unread_feed_count"], 0)
        self.assertFalse(sim_phone_dir(self.sdir).exists())

        clerk_on = build_clerk_window_packet("harborview", vault_path=str(self.vault))
        self.assertTrue(clerk_on.get("lifesim_enabled"))
        self.assertTrue(clerk_on.get("sim_phone_enabled"))

        # 3. Life-Sim enabled with phone=False: writes raise, reads return disabled, zero sim/phone files
        configure_lifesim("harborview", phone=False, vault_path=str(self.vault))
        feed_phone_off = get_social_feed("harborview", vault_path=str(self.vault))
        self.assertFalse(feed_phone_off["enabled"])
        self.assertTrue(feed_phone_off["lifesim_enabled"])
        with self.assertRaises(ValueError):
            append_feed_posts(
                "harborview",
                [{"handle": "@harbor_weather", "body": "Fog lifting."}],
                vault_path=str(self.vault),
            )
        with self.assertRaises(ValueError):
            post_pc_update("harborview", "Trying to post", vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            mark_feed_seen(self.sdir)
        self.assertFalse(sim_phone_dir(self.sdir).exists())

        clerk_phone_off = build_clerk_window_packet("harborview", vault_path=str(self.vault))
        self.assertTrue(clerk_phone_off.get("lifesim_enabled"))
        self.assertFalse(clerk_phone_off.get("sim_phone_enabled"))

        # 4. server.py re-exports + TAVERN_HOOK_FAST_IMPORT=1 isolation
        for tool_name in ("get_social_feed", "append_feed_posts", "post_pc_update"):
            self.assertTrue(hasattr(server, tool_name), f"server missing {tool_name}")

        env = dict(os.environ)
        env["TAVERN_HOOK_FAST_IMPORT"] = "1"
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys, tavern_lite; "
                "assert 'tavern_lite.sim' not in sys.modules; "
                "assert 'tavern_lite.sim.phone_feed' not in sys.modules; "
                "print('CLEAN')",
            ],
            cwd=str(PLUGIN_ROOT),
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(proc.stdout.strip(), "CLEAN")

    def test_append_sort_limit_replies_locations_and_pc_updates(self) -> None:
        self._seed_cast_and_map()

        # Batch append with cast auto-resolution, local account, missing timestamp, replies & location
        res = append_feed_posts(
            "harborview",
            [
                {
                    "author_slug": "maya-lin",
                    "body": "Fresh sunflowers just unloaded at the market stall!",
                    "timestamp": "2026-11-04 08:30",
                    "location_id": "boardwalk-market",
                    "likes": 12,
                    "replies": [
                        {
                            "author_slug": "sam-okafor",
                            "body": "Saving you a cortado when you swing by.",
                            "timestamp": "2026-11-04 08:42",
                        }
                    ],
                },
                {
                    "handle": "@harbor_weather",
                    "body": "Marine layer clearing by noon. Light breeze 8 kt.",
                    # Omit timestamp -> auto-fills from state.yaml (2026-11-04 10:15)
                    "likes": 5,
                },
                {
                    "author_slug": "sam-okafor",
                    "body": "New single-origin roast on drip today.",
                    "timestamp": "2026-11-04T09:15",
                    "location_id": "corner-roastery",
                    "likes": 7,
                },
            ],
            vault_path=str(self.vault),
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["added_count"], 3)
        self.assertEqual(res["total_count"], 3)
        self.assertEqual(res["unread_count"], 3)
        self.assertTrue(sim_feed_path(self.sdir).exists())

        # Verify newest-first order and full field resolution
        feed = get_social_feed("harborview", limit=10, vault_path=str(self.vault))
        self.assertEqual(feed["total_count"], 3)
        self.assertEqual(feed["unread_count"], 3)
        posts = feed["posts"]
        self.assertEqual(
            [p["timestamp"] for p in posts],
            ["2026-11-04 10:15", "2026-11-04 09:15", "2026-11-04 08:30"],
        )

        # Local account resolved cleanly
        weather_post = posts[0]
        self.assertIsNone(weather_post["author_slug"])
        self.assertEqual(weather_post["author_name"], "Harbor Weather")
        self.assertEqual(weather_post["handle"], "@harbor_weather")
        self.assertFalse(weather_post["seen"])
        self.assertFalse(weather_post["read"])

        # Cast handle override respected from frontmatter (`@sam_brews`) + mapped location
        sam_post = posts[1]
        self.assertEqual(sam_post["author_slug"], "sam-okafor")
        self.assertEqual(sam_post["author_name"], "Sam Okafor")
        self.assertEqual(sam_post["handle"], "@sam_brews")
        self.assertEqual(sam_post["location_id"], "corner-roastery")
        self.assertEqual(sam_post["location_name"], "Corner Roastery")

        # Cast derived handle (`@maya_lin`) + nested reply resolved
        maya_post = posts[2]
        self.assertEqual(maya_post["author_slug"], "maya-lin")
        self.assertEqual(maya_post["author_name"], "Maya Lin")
        self.assertEqual(maya_post["handle"], "@maya_lin")
        self.assertEqual(maya_post["location_id"], "boardwalk-market")
        self.assertEqual(maya_post["location_name"], "Boardwalk Market")
        self.assertEqual(len(maya_post["replies"]), 1)
        self.assertEqual(maya_post["replies"][0]["author_name"], "Sam Okafor")
        self.assertEqual(maya_post["replies"][0]["handle"], "@sam_brews")
        self.assertEqual(maya_post["replies"][0]["timestamp"], "2026-11-04 08:42")

        # Never leaks GM Secrets
        self.assertNotIn("SECRET_FEED_TOKEN_MAYA_4412", str(feed))

        # Limit slicing returns top N newest while preserving total & unread counts
        limited = get_social_feed("harborview", limit=2, vault_path=str(self.vault))
        self.assertEqual(len(limited["posts"]), 2)
        self.assertEqual(limited["total_count"], 3)
        self.assertEqual(limited["unread_count"], 3)

        # PC update starts seen, auto-tags PC's current location (map enabled), and does NOT inflate unread count
        pc_res = post_pc_update(
            "harborview",
            body="Grabbing coffee before the afternoon shift.",
            timestamp="2026-11-04 10:20",
            vault_path=str(self.vault),
        )
        self.assertTrue(pc_res["ok"])
        pc_post = pc_res["post"]
        self.assertEqual(pc_post["author_slug"], "pc")
        self.assertEqual(pc_post["author_name"], "Alex Rivera")
        self.assertEqual(pc_post["handle"], "@alex_r")
        self.assertTrue(pc_post["seen"])
        self.assertTrue(pc_post["read"])
        self.assertEqual(pc_post["location_id"], "corner-roastery")
        self.assertEqual(pc_post["location_name"], "Corner Roastery")
        self.assertEqual(pc_res["unread_count"], 3)
        self.assertEqual(pc_res["total_count"], 4)

        # When map sub-toggle is disabled, omitting location_id leaves location untagged
        configure_lifesim("harborview", map=False, vault_path=str(self.vault))
        pc_nomap = post_pc_update(
            "harborview",
            body="Quiet walk down the lane.",
            timestamp="2026-11-04 10:25",
            vault_path=str(self.vault),
        )
        self.assertNotIn("location_id", pc_nomap["post"])
        self.assertNotIn("location_name", pc_nomap["post"])
        self.assertEqual(pc_nomap["unread_count"], 3)

        # mark_feed_seen clears unread_count and advances last_seen_id / last_seen_timestamp
        seen_res = mark_feed_seen(self.sdir)
        self.assertTrue(seen_res["ok"])
        self.assertEqual(seen_res["marked_count"], 3)
        self.assertEqual(seen_res["unread_count"], 0)
        self.assertEqual(seen_res["last_seen_id"], pc_nomap["post"]["id"])
        self.assertEqual(seen_res["last_seen_timestamp"], "2026-11-04 10:25")

        after_seen = get_social_feed("harborview", vault_path=str(self.vault))
        self.assertEqual(after_seen["unread_count"], 0)
        self.assertTrue(all(p["seen"] for p in after_seen["posts"]))

        # Appending a new NPC post increments unread_count back to 1
        append_feed_posts(
            "harborview",
            [{"author_slug": "maya-lin", "body": "Afternoon delivery just arrived.", "timestamp": "2026-11-04 13:00"}],
            vault_path=str(self.vault),
        )
        after_new = get_social_feed("harborview", vault_path=str(self.vault))
        self.assertEqual(after_new["unread_count"], 1)
        self.assertFalse(after_new["posts"][0]["seen"])

    def test_bounded_storage_hand_authored_yaml_and_validation(self) -> None:
        self._seed_cast_and_map()

        # Hand-authored feed.yaml using max_posts=4 and last_seen_id without per-post `seen` flags
        _write_yaml(
            sim_feed_path(self.sdir),
            {
                "version": 1,
                "max_posts": 4,
                "last_seen_id": "p2",
                "posts": [
                    {"id": "p1", "handle": "@harbor_weather", "body": "First", "timestamp": "2026-11-04 07:00"},
                    {"id": "p2", "handle": "@harbor_weather", "body": "Second", "timestamp": "2026-11-04 08:00"},
                    {"id": "p3", "handle": "@harbor_weather", "body": "Third", "timestamp": "2026-11-04 09:00"},
                ],
            },
        )
        loaded = get_social_feed("harborview", vault_path=str(self.vault))
        self.assertEqual(loaded["total_count"], 3)
        self.assertEqual(loaded["unread_count"], 1)  # p3 is after last_seen_id=p2
        by_id = {p["id"]: p for p in loaded["posts"]}
        self.assertTrue(by_id["p1"]["seen"])
        self.assertTrue(by_id["p2"]["seen"])
        self.assertFalse(by_id["p3"]["seen"])

        # Append 3 more -> total 6, trimmed down to bounded max_posts=4 (keeps 4 newest)
        batch = append_feed_posts(
            "harborview",
            [
                {"handle": "@harbor_weather", "body": "Fourth", "timestamp": "2026-11-04 10:00"},
                {"handle": "@harbor_weather", "body": "Fifth", "timestamp": "2026-11-04 11:00"},
                {"handle": "@harbor_weather", "body": "Sixth", "timestamp": "2026-11-04 12:00"},
            ],
            vault_path=str(self.vault),
        )
        self.assertEqual(batch["total_count"], 4)
        self.assertEqual(batch["trimmed_count"], 2)
        stored = load_social_feed(self.sdir)
        self.assertEqual([p["body"] for p in stored["posts"]], ["Third", "Fourth", "Fifth", "Sixth"])

        # Validation error checks
        with self.assertRaises(ValueError):
            append_feed_posts("harborview", [], vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            append_feed_posts("harborview", [{"handle": "@a", "body": "   "}], vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            append_feed_posts("harborview", [{"body": "No author"}], vault_path=str(self.vault))
        with self.assertRaises(ValueError):
            append_feed_posts(
                "harborview",
                [{"handle": "@a", "body": "Bad ts", "timestamp": "yesterday afternoon"}],
                vault_path=str(self.vault),
            )
        with self.assertRaises(ValueError):
            post_pc_update("harborview", "   ", vault_path=str(self.vault))

    def test_hud_tools_clerk_prompt_and_app_html_contract_with_node_check(self) -> None:
        self._seed_cast_and_map()

        # Before any writes, ui_load_dashboard is strictly read-only
        dash0 = ui_load_dashboard(scenario="harborview").structured_content
        phone0 = dash0["active"]["sim"]["phone"]
        self.assertTrue(phone0["feed"]["enabled"])
        self.assertEqual(phone0["feed"]["posts"], [])
        self.assertEqual(phone0["badges"]["unread_feed_count"], 0)
        self.assertFalse(sim_phone_dir(self.sdir).exists())

        # Seed 2 unread NPC posts
        append_feed_posts(
            "harborview",
            [
                {"author_slug": "maya-lin", "body": "Setting up the sidewalk buckets.", "timestamp": "2026-11-04 09:00"},
                {"author_slug": "sam-okafor", "body": "Oat milk restocked!", "timestamp": "2026-11-04 09:45"},
            ],
            vault_path=str(self.vault),
        )

        dash1 = _build_dashboard_payload(scenario="harborview", vault_path=str(self.vault))
        phone1 = dash1["active"]["sim"]["phone"]
        self.assertEqual(phone1["feed"]["unread_count"], 2)
        self.assertEqual(phone1["feed"]["total_count"], 2)
        self.assertEqual(phone1["badges"]["unread_feed_count"], 2)

        # ui_post_pc_update (0 tokens) adds PC post (seen) and refreshes phone payload
        post_res = ui_post_pc_update(
            scenario="harborview",
            body="Morning coffee run at the pier.",
        ).structured_content
        self.assertTrue(post_res["ok"])
        self.assertIn("phone", post_res)
        self.assertEqual(post_res["phone"]["feed"]["total_count"], 3)
        self.assertEqual(post_res["phone"]["feed"]["unread_count"], 2)
        self.assertEqual(post_res["phone"]["badges"]["unread_feed_count"], 2)
        self.assertEqual(post_res["phone"]["feed"]["posts"][0]["author_slug"], "pc")
        self.assertEqual(post_res["phone"]["feed"]["posts"][0]["location_id"], "corner-roastery")

        # ui_mark_feed_seen (0 tokens) clears unread count cleanly
        seen_res = ui_mark_feed_seen(scenario="harborview").structured_content
        self.assertTrue(seen_res["ok"])
        self.assertEqual(seen_res["unread_count"], 0)
        self.assertEqual(seen_res["phone"]["feed"]["unread_count"], 0)
        self.assertEqual(seen_res["phone"]["badges"]["unread_feed_count"], 0)

        # Verify persisted YAML has last_seen_id populated
        raw_yaml = _read_yaml(sim_feed_path(self.sdir))
        self.assertTrue(raw_yaml.get("last_seen_id"))
        self.assertTrue(raw_yaml.get("last_seen_timestamp"))

        # Verify agents/tavern-clerk.md social feed & spoiler discipline instructions
        clerk_md = (PLUGIN_ROOT / "agents" / "tavern-clerk.md").read_text(encoding="utf-8")
        for marker in (
            "append_feed_posts",
            "sim_phone_enabled",
            "sim.phone",
            "2–4",
            "Knowledge Boundary",
            "## GM Secrets",
        ):
            self.assertIn(marker, clerk_md)

        # Verify ui/app.html Feed tab markers + node --check
        ui_html = (PLUGIN_ROOT / "ui" / "app.html").read_text(encoding="utf-8")
        for marker in (
            'data-phone-tab="feed"',
            "Life-Sim Phone Feed (#10)",
            "phoneFeedInput",
            "btnPhoneFeedPost",
            "ui_post_pc_update",
            "ui_mark_feed_seen",
            "unread_feed_count",
            "renderPhoneFeedHtml",
            "markPhoneFeedSeenIfNeeded",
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
