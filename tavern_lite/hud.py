from __future__ import annotations

import base64
import json
import mimetypes
import os
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from mcp.types import CallToolResult, TextContent

from .continuity import _read_clue_ledger, manage_npc_clue_bucket
from .core import (
    APP_ONLY_META,
    APP_URI,
    PANE_META,
    PLUGIN_ROOT,
    _active_session_path,
    _expand_path,
    _extract_gm_secrets,
    _git_commit_quiet,
    _hook_monitor_log_path,
    _parse_session_turns,
    _read_roll_log,
    _read_yaml,
    _render_markdown,
    _scenario_dir,
    _slugify,
    _split_frontmatter,
    _sync_fts_index,
    _vault,
    _write_yaml,
    bind_conversation_to_scenario,
    list_addons_status,
    mcp,
    resolve_preferred_scenario,
    set_addon_enabled,
    update_chat_preferences,
)
from .craft import export_craft_pack, import_craft_pack, list_craft_packs
from .lorebook import delete_entry, get_entry, search_vault, set_cast_color, upsert_entry
from .oracles import (
    export_oracle_pack,
    fate_check,
    import_oracle_pack,
    list_oracles,
    roll_dice,
    roll_oracle,
    scene_check,
)
from .rpg import adjust_track, list_rulesets, modify_inventory, resolve_check, upsert_sheet
from .scenarios import (
    configure_vault,
    create_scenario,
    get_scenario_overview,
    list_scenarios,
    update_scenario_features,
)
from .sessions import append_session_turn, create_session, edit_session_turn, fork_session, rewind_session
from .world import set_authors_note, update_world_state

def _swipe_files_for_turn(sdir: Path, session_stem: str, turn_index: int) -> list[Path]:
    swipes_dir = sdir / "sessions" / "_swipes"
    if not swipes_dir.exists():
        return []
    pat = re.compile(rf"^{re.escape(session_stem)}-turn-0*{turn_index}-.*\.md$")
    return sorted([p for p in swipes_dir.glob("*.md") if pat.match(p.name)])


def _swipe_counts_map(sdir: Path, session_stem: str | None) -> dict[str, int]:
    if not session_stem:
        return {}
    swipes_dir = sdir / "sessions" / "_swipes"
    if not swipes_dir.exists():
        return {}
    pat = re.compile(rf"^{re.escape(session_stem)}-turn-(\d+)-.*\.md$")
    counts: dict[str, int] = {}
    for p in swipes_dir.glob("*.md"):
        m = pat.match(p.name)
        if m:
            key = str(int(m.group(1)))
            counts[key] = counts.get(key, 0) + 1
    return counts


def _extract_swipe_body(raw_text: str) -> str:
    _, turns = _parse_session_turns(raw_text)
    if turns:
        return turns[0]["content"]
    return raw_text.strip()


def _find_location_backdrop(
    sdir: Path,
    location: str,
    preferred_slug: str | None = None,
) -> tuple[Path | None, str, list[str]]:
    backdrops_dir = sdir / "assets" / "backdrops"
    loc_clean = (location or "").strip()
    loc_lower = loc_clean.lower()
    loc_slug = _slugify(loc_clean) if loc_clean else "scene"
    pref_clean = _slugify(preferred_slug) if (preferred_slug and str(preferred_slug).strip()) else ""

    # Prefer explicit preferred_slug (e.g. map backdrop_slug) or matching lore card slug
    suggested_slug = pref_clean or loc_slug
    lore_dir = sdir / "lore"
    if not pref_clean and lore_dir.exists() and loc_clean:
        for lp in sorted(lore_dir.glob("*.md")):
            fm, _ = _split_frontmatter(lp.read_text(encoding="utf-8"))
            names = [lp.stem, str(fm.get("name") or "")] + [str(a) for a in (fm.get("aliases") or [])]
            if any(n and len(n) >= 3 and n.lower() in loc_lower for n in names):
                suggested_slug = lp.stem
                break

    exts = {".png", ".jpg", ".jpeg", ".webp"}
    if not backdrops_dir.exists():
        return None, suggested_slug, []

    files = sorted([p for p in backdrops_dir.iterdir() if p.is_file() and p.suffix.lower() in exts])
    all_names = [p.name for p in files]
    if not files or (not loc_clean and not pref_clean):
        return None, suggested_slug, all_names

    # 1. Exact stem match on preferred_slug, suggested_slug, or loc_slug
    candidates = [c for c in (pref_clean, suggested_slug, loc_slug) if c]
    for candidate in candidates:
        for p in files:
            if p.stem.lower() == candidate.lower():
                return p, suggested_slug, all_names

    # 2. Substring / token overlap match
    loc_tokens = {t for t in re.split(r"[^a-z0-9]+", loc_lower) if len(t) >= 3}
    best: tuple[int, Path | None] = (0, None)
    for p in files:
        stem_l = p.stem.lower()
        if loc_slug and (stem_l in loc_slug or loc_slug in stem_l):
            return p, suggested_slug, all_names
        stem_tokens = {t for t in re.split(r"[^a-z0-9]+", stem_l) if len(t) >= 3}
        overlap = len(loc_tokens & stem_tokens)
        if overlap > best[0]:
            best = (overlap, p)
    if best[0] >= 1 and best[1] is not None:
        return best[1], suggested_slug, all_names

    return None, suggested_slug, all_names


_MAP_IMAGE_EXTS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".webp", ".svg"})
_MAP_IMAGE_PROBE_EXTS: tuple[str, ...] = (".png", ".webp", ".jpg", ".jpeg", ".svg")


def _find_map_image(sdir: Path, map_image_ref: str | None) -> Path | None:
    """Resolve optional world/local `map_image` safely under scenario `assets/` or `sim/`."""
    raw = str(map_image_ref or "").strip()
    if not raw or "\x00" in raw:
        return None
    p_ref = Path(raw)
    if p_ref.is_absolute():
        return None

    sdir_res = sdir.resolve()
    allowed_roots = ((sdir / "assets").resolve(), (sdir / "sim").resolve())
    candidates: list[Path] = [(sdir / p_ref).resolve()]
    if len(p_ref.parts) == 1 or p_ref.parts[0] not in ("assets", "sim"):
        candidates.append((sdir / "assets" / "maps" / p_ref).resolve())
        candidates.append((sdir / "assets" / p_ref).resolve())
        candidates.append((sdir / "sim" / p_ref).resolve())

    for cand in candidates:
        if not cand.is_relative_to(sdir_res):
            continue
        if not any(cand.is_relative_to(root_dir) for root_dir in allowed_roots):
            continue
        if cand.is_file() and cand.suffix.lower() in _MAP_IMAGE_EXTS:
            return cand
    return None


def _find_world_map_image(sdir: Path, map_image_ref: str | None) -> Path | None:
    """Resolve explicit `map_image` (never falling back if unsafe/missing) or conventional `assets/maps/world.<ext>`."""
    raw = str(map_image_ref or "").strip()
    if raw:
        return _find_map_image(sdir, raw)
    for ext in _MAP_IMAGE_PROBE_EXTS:
        cand = _find_map_image(sdir, f"assets/maps/world{ext}")
        if cand is not None:
            return cand
    return None


def _find_venue_local_map_image(sdir: Path, venue: dict[str, Any] | None) -> Path | None:
    """Resolve a venue's explicit `local_map_image` or conventional `assets/maps/venues/<venue_id>.<ext>`."""
    if not isinstance(venue, dict):
        return None
    raw = str(venue.get("local_map_image") or "").strip()
    if raw:
        return _find_map_image(sdir, raw)
    vid = str(venue.get("id") or "").strip()
    if not vid or "/" in vid or "\\" in vid or ".." in vid or "\x00" in vid:
        return None
    for ext in _MAP_IMAGE_PROBE_EXTS:
        cand = _find_map_image(sdir, f"assets/maps/venues/{vid}{ext}")
        if cand is not None:
            return cand
    return None


def _build_backdrop_info(
    sdir: Path,
    location: str,
    preferred_slug: str | None = None,
) -> dict[str, Any]:
    bd_path, bd_slug, bd_all = _find_location_backdrop(sdir, location, preferred_slug=preferred_slug)
    bd_mtime = None
    if bd_path and bd_path.exists():
        try:
            bd_mtime = int(bd_path.stat().st_mtime)
        except OSError:
            bd_mtime = 0
    return {
        "available": bd_path is not None,
        "file": bd_path.name if bd_path else None,
        "mtime": bd_mtime,
        "location": location,
        "suggested_slug": bd_slug,
        "all_backdrops": bd_all,
    }


def _build_sim_payload(
    sdir: Path,
    slug: str,
    root: Path,
    *,
    gm_reveal: bool = False,
    economy_state: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Build strictly read-only Life-Sim HUD payload (`map`, `presence`, and `phone`).

    Returns `None` when `lifesim` is disabled. Never creates `sim/` files or directories.
    """
    from .sim.config import is_lifesim_enabled, is_subtoggle_enabled

    if not is_lifesim_enabled(sdir):
        return None

    sim_payload: dict[str, Any] = {
        "enabled": True,
        "gm_reveal": bool(gm_reveal),
    }

    map_on = is_subtoggle_enabled(sdir, "map")
    sched_on = is_subtoggle_enabled(sdir, "schedules")
    phone_on = is_subtoggle_enabled(sdir, "phone")
    raw_map_data: dict[str, Any] | None = None
    raw_presence_snap: dict[str, Any] | None = None

    if map_on:
        from .sim.world_map import (
            _compute_major_travel_minutes,
            _format_open_hours_label,
            _resolve_current_position,
            get_world_map,
            load_world_map,
        )

        raw_map_data = load_world_map(sdir)
        state = _read_yaml(sdir / "state.yaml")
        cur_venue, _ = _resolve_current_position(raw_map_data, state)
        wm = get_world_map(slug, include_open_status=True, vault_path=str(root))

        img_path = _find_world_map_image(sdir, wm.get("map_image"))
        img_mtime: int | None = None
        if img_path is not None:
            try:
                img_mtime = int(img_path.stat().st_mtime)
            except OSError:
                img_mtime = 0

        room_hop_mins = int(wm.get("room_hop_minutes") or 0)
        enriched_locs: list[dict[str, Any]] = []
        grouped_order: list[str] = []
        grouped_buckets: dict[str, list[dict[str, Any]]] = {}

        for loc in wm.get("locations") or []:
            loc_copy = dict(loc)
            is_cur = bool(loc_copy.get("is_current"))
            eff_travel = 0 if is_cur else _compute_major_travel_minutes(raw_map_data, cur_venue, loc_copy)
            loc_copy["effective_travel_minutes"] = eff_travel
            loc_copy["transition_type"] = "room_hop" if is_cur else "major_venue"
            loc_copy["open_hours_label"] = _format_open_hours_label(loc_copy.get("open_hours"))

            local_img_path = _find_venue_local_map_image(sdir, loc_copy)
            local_img_mtime: int | None = None
            if local_img_path is not None:
                try:
                    local_img_mtime = int(local_img_path.stat().st_mtime)
                except OSError:
                    local_img_mtime = 0
            loc_copy["local_map_image_available"] = local_img_path is not None
            loc_copy["local_map_image_file"] = (
                local_img_path.relative_to(sdir).as_posix() if local_img_path else None
            )
            loc_copy["local_map_image_mtime"] = local_img_mtime

            enriched_rooms: list[dict[str, Any]] = []
            for rm in loc_copy.get("rooms") or []:
                rm_copy = dict(rm)
                rm_copy.setdefault("pin", None)
                rm_copy.setdefault("rect", None)
                if is_cur:
                    rm_mins = (
                        int(rm_copy["travel_minutes"])
                        if rm_copy.get("travel_minutes") is not None
                        else room_hop_mins
                    )
                    rm_copy["effective_travel_minutes"] = rm_mins
                    rm_copy["transition_type"] = "room_hop"
                else:
                    rm_copy["effective_travel_minutes"] = eff_travel
                    rm_copy["transition_type"] = "major_venue"
                if rm_copy.get("open_hours") is not None:
                    rm_copy["open_hours_label"] = _format_open_hours_label(rm_copy.get("open_hours"))
                else:
                    rm_copy["open_hours_label"] = loc_copy["open_hours_label"]
                enriched_rooms.append(rm_copy)
            loc_copy["rooms"] = enriched_rooms
            enriched_locs.append(loc_copy)

            dist_label = str(loc_copy.get("district") or "").strip() or "General"
            if dist_label not in grouped_buckets:
                grouped_buckets[dist_label] = []
                grouped_order.append(dist_label)
            grouped_buckets[dist_label].append(loc_copy)

        sim_payload["map"] = {
            **wm,
            "locations": enriched_locs,
            "districts_grouped": [
                {"district": d_name, "locations": grouped_buckets[d_name]}
                for d_name in grouped_order
            ],
            "map_image_available": img_path is not None,
            "map_image_file": img_path.relative_to(sdir).as_posix() if img_path else None,
            "map_image_mtime": img_mtime,
        }

    if sched_on:
        from .sim.schedules import evaluate_presence_snapshot

        snap = evaluate_presence_snapshot(
            sdir,
            gm_reveal=bool(gm_reveal),
            map_data=raw_map_data,
        )
        raw_presence_snap = snap
        # Attach rel_path so HUD pills can directly open each NPC's cast entry drawer
        for item in snap.get("here_now") or []:
            item.setdefault("rel_path", f"cast/{item['slug']}.md")
        for bucket in (snap.get("by_location") or {}).values():
            for item in bucket.get("npcs") or []:
                item.setdefault("rel_path", f"cast/{item['slug']}.md")
        sim_payload["presence"] = {
            "enabled": snap.get("enabled", True),
            "gm_reveal": bool(snap.get("gm_reveal", gm_reveal)),
            "clock": snap.get("clock"),
            "pc_location": snap.get("pc_location"),
            "pc_location_id": snap.get("pc_location_id"),
            "pc_room": snap.get("pc_room"),
            "pc_room_id": snap.get("pc_room_id"),
            "here_now": snap.get("here_now") or [],
            "by_location": snap.get("by_location") or {},
            "hidden_count": int(snap.get("hidden_count") or 0),
            "total_active_npcs": int(snap.get("total_active_npcs") or 0),
        }

    if phone_on:
        from .sim.phone import build_phone_dashboard

        sim_payload["phone"] = build_phone_dashboard(
            sdir,
            slug,
            root,
            gm_reveal=bool(gm_reveal),
            map_data=raw_map_data,
            presence_snapshot=raw_presence_snap,
            economy_state=economy_state,
        )

    return sim_payload


def _build_travel_dispatch_prompt(
    slug: str,
    travel_res: dict[str, Any],
    here_now: list[dict[str, Any]] | None = None,
    schedules_active: bool = False,
) -> str:
    """Build a crisp `/turn (<slug>)` arrival dispatch distinguishing major venue vs room hop."""
    transition_type = str(travel_res.get("transition_type") or "major_venue")
    dest_label = str(travel_res.get("location") or travel_res.get("to", {}).get("venue_name") or "destination")
    mins = int(travel_res.get("minutes_elapsed") or 0)
    clock = travel_res.get("clock") or {}
    clock_bits = [b for b in (clock.get("day_of_week"), clock.get("time")) if b]
    clock_str = " ".join(str(b) for b in clock_bits)
    forced = bool(travel_res.get("forced"))

    here_list = here_now or []
    pc_room_id = travel_res.get("room_id")
    if pc_room_id:
        in_room = [n["name"] for n in here_list if n.get("same_room") or not n.get("room_id")]
        nearby = [f"{n['name']} ({n.get('room')})" for n in here_list if not n.get("same_room") and n.get("room")]
    else:
        in_room = [n["name"] for n in here_list]
        nearby = []

    cast_parts: list[str] = []
    if in_room:
        cast_parts.append(f"Present here: {', '.join(in_room)}.")
    elif schedules_active:
        cast_parts.append("No one else is immediately here right now.")
    if nearby:
        cast_parts.append(f"Elsewhere in venue: {', '.join(nearby)}.")
    cast_clause = (" " + " ".join(cast_parts)) if cast_parts else ""

    forced_clause = " (entered after hours / closed venue)" if forced else ""
    if transition_type == "room_hop":
        time_clause = f", +{mins}m" if mins > 0 else ""
        stamp = f" ({clock_str}{time_clause})" if (clock_str or time_clause) else ""
        return (
            f"/turn ({slug}) [HUD] [OOC: Room hop to {dest_label}{stamp}{forced_clause}. "
            f"Warm continuation inside the current scene — keep continuity and render a brief arrival beat.{cast_clause}]"
        )

    stamp_bits = [b for b in (clock_str, f"+{mins}m travel" if mins > 0 else "") if b]
    stamp = f" ({', '.join(stamp_bits)})" if stamp_bits else ""
    return (
        f"/turn ({slug}) [HUD] [OOC: Scene transition — arrived at {dest_label}{stamp}{forced_clause}. "
        f"Treat this as a fresh scene arrival at the new venue: establish the space, atmosphere, and opening arrival beat.{cast_clause}]"
    )


def _list_portraits(sdir: Path) -> dict[str, dict[str, Any]]:
    portraits_dir = sdir / "assets" / "portraits"
    exts = {".png", ".jpg", ".jpeg", ".webp"}
    if not portraits_dir.exists():
        return {}
    out: dict[str, dict[str, Any]] = {}
    for p in sorted(portraits_dir.iterdir()):
        if p.is_file() and p.suffix.lower() in exts:
            try:
                mtime = int(p.stat().st_mtime)
            except OSError:
                mtime = 0
            out[p.stem.lower()] = {"file": p.name, "mtime": mtime}
    return out


def _find_portrait(sdir: Path, slug: str) -> Path | None:
    portraits_dir = sdir / "assets" / "portraits"
    if not portraits_dir.exists():
        return None
    exts = {".png", ".jpg", ".jpeg", ".webp"}
    clean_slug = _slugify(slug)
    # Check optional explicit portrait filename in cast frontmatter
    cast_path = sdir / "cast" / f"{clean_slug}.md"
    if cast_path.exists():
        try:
            fm, _ = _split_frontmatter(cast_path.read_text(encoding="utf-8"))
            explicit = str(fm.get("portrait") or fm.get("avatar") or "").strip()
            if explicit:
                cand = (portraits_dir / explicit).resolve()
                if cand.is_relative_to(portraits_dir.resolve()) and cand.is_file() and cand.suffix.lower() in exts:
                    return cand
        except Exception:
            pass
    for p in sorted(portraits_dir.iterdir()):
        if p.is_file() and p.suffix.lower() in exts and p.stem.lower() in (slug.strip().lower(), clean_slug):
            return p
    return None


def _list_turn_images(sdir: Path, session_stem: str | None) -> dict[str, dict[str, Any]]:
    """Scan `assets/scenes/` for `<session_stem>-t<N>.<ext>` inline turn POV images."""
    if not session_stem:
        return {}
    scenes_dir = sdir / "assets" / "scenes"
    exts = {".png", ".jpg", ".jpeg", ".webp"}
    if not scenes_dir.exists():
        return {}
    pat = re.compile(rf"^{re.escape(session_stem)}-t0*(\d+)$", re.IGNORECASE)
    # Prefer .png if multiple extensions exist for the same turn index
    ext_rank = {".png": 0, ".webp": 1, ".jpg": 2, ".jpeg": 3}
    chosen: dict[str, tuple[int, Path]] = {}
    for p in sorted(scenes_dir.iterdir()):
        if not p.is_file() or p.suffix.lower() not in exts:
            continue
        m = pat.match(p.stem)
        if not m:
            continue
        t_key = str(int(m.group(1)))
        rank = ext_rank.get(p.suffix.lower(), 9)
        if t_key not in chosen or rank < chosen[t_key][0]:
            chosen[t_key] = (rank, p)
    out: dict[str, dict[str, Any]] = {}
    for t_key, (_, p) in chosen.items():
        try:
            mtime = int(p.stat().st_mtime)
        except OSError:
            mtime = 0
        out[t_key] = {"file": p.name, "mtime": mtime}
    return out


def _find_turn_image(sdir: Path, file: str) -> Path | None:
    """Resolve an inline turn image safely inside `assets/scenes/`."""
    raw = str(file or "").strip()
    if not raw or "/" in raw or "\\" in raw or ".." in raw or "\x00" in raw:
        return None
    scenes_dir = (sdir / "assets" / "scenes").resolve()
    if not scenes_dir.exists():
        return None
    exts = {".png", ".jpg", ".jpeg", ".webp"}
    cand = (scenes_dir / raw).resolve()
    if cand.is_relative_to(scenes_dir) and cand.is_file() and cand.suffix.lower() in exts:
        return cand
    return None


_BRAIN_ROOT = Path(os.environ.get("ANTIGRAVITY_BRAIN_DIR", "~/.gemini/antigravity/brain")).expanduser()


def _summarize_step_label(step: dict[str, Any]) -> str:
    tcs = step.get("tool_calls") or []
    if not tcs:
        return "reply"
    names: list[str] = []
    for tc in tcs:
        nm = str(tc.get("name") or "")
        args = tc.get("args") or {}
        if nm == "call_mcp_tool" and isinstance(args, dict):
            tn = str(args.get("ToolName") or nm).strip().strip('"').strip("'")
            names.append(tn)
        elif nm:
            names.append(nm)
    # Deduplicate while preserving order
    seen: list[str] = []
    for n in names:
        if n not in seen:
            seen.append(n)
    return " + ".join(seen[:3]) if seen else "tool"


def _group_invoked_turn_write(group: list[dict[str, Any]]) -> bool:
    for s in group:
        if s.get("type") != "PLANNER_RESPONSE":
            continue
        for tc in s.get("tool_calls") or []:
            nm = str(tc.get("name") or "")
            args = tc.get("args") or {}
            if nm == "call_mcp_tool" and isinstance(args, dict):
                tn = str(args.get("ToolName") or "").strip().strip('"').strip("'")
                if tn in ("append_session_turn", "commit_narrator_turn"):
                    return True
            elif nm.endswith("append_session_turn") or nm.endswith("commit_narrator_turn"):
                return True
    return False


def _collect_turn_metrics(sdir: Path, spath: Path | None) -> dict[str, Any]:
    """
    Incrementally collect real server-reported token telemetry for Narrator/Opening turns
    from Antigravity's local brain transcript logs and cache in sessions/.turn-metrics.json.
    """
    cache_path = sdir / "sessions" / ".turn-metrics.json"
    cache: dict[str, Any] = {"version": 3, "scanned_mtimes": {}, "sessions": {}}
    if cache_path.exists():
        try:
            loaded = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and loaded.get("version") == 3:
                cache = loaded
        except Exception:
            pass

    scanned: dict[str, float] = cache.setdefault("scanned_mtimes", {})
    sessions_map: dict[str, dict[str, Any]] = cache.setdefault("sessions", {})
    sdir_resolved = sdir.resolve()
    dirty = False

    if _BRAIN_ROOT.exists():
        try:
            for tp in _BRAIN_ROOT.glob("*/.system_generated/logs/transcript.jsonl"):
                conv_id = tp.parents[2].name
                try:
                    mtime = tp.stat().st_mtime
                except OSError:
                    continue
                if scanned.get(conv_id) is not None and abs(mtime - float(scanned[conv_id])) < 1e-6:
                    continue

                try:
                    raw = tp.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue

                scanned[conv_id] = mtime
                dirty = True

                if (
                    ("append_session_turn" not in raw and "commit_narrator_turn" not in raw)
                    or sdir.name not in raw
                ):
                    continue

                steps: list[dict[str, Any]] = []
                for line in raw.splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        steps.append(json.loads(line))
                    except Exception:
                        continue

                # Split conversation into wake-up turns on SYSTEM_MESSAGE or USER_INPUT
                # (keep contiguous SYSTEM_MESSAGE steps — e.g. parent dispatch + PreInvocation
                # injected delta + restart notices — together in the same turn group).
                groups: list[list[dict[str, Any]]] = []
                cur: list[dict[str, Any]] = []
                for st in steps:
                    if st.get("type") in ("SYSTEM_MESSAGE", "USER_INPUT") and any(
                        x.get("type") == "PLANNER_RESPONSE" for x in cur
                    ):
                        groups.append(cur)
                        cur = []
                    cur.append(st)
                if cur:
                    groups.append(cur)

                for grp in groups:
                    if not _group_invoked_turn_write(grp):
                        continue

                    turn_num: int | None = None
                    sess_name: str | None = None
                    turn_role = ""
                    for st in grp:
                        if st.get("type") != "GENERIC":
                            continue
                        content = st.get("content") or ""
                        if '"turn_number":' not in content or '"abs_path":' not in content:
                            continue
                        m_abs = re.search(r'"abs_path":\s*("(?:\\.|[^"\\])*")', content)
                        if not m_abs:
                            continue
                        try:
                            abs_p = json.loads(m_abs.group(1))
                            resolved_p = Path(abs_p).resolve()
                            if not resolved_p.is_relative_to(sdir_resolved):
                                continue
                        except Exception:
                            continue
                        m_num = re.search(r'"turn_number":\s*(\d+)', content)
                        if not m_num:
                            continue
                        turn_num = int(m_num.group(1))
                        sess_name = Path(abs_p).name
                        m_role = re.search(r'"role":\s*"([^"]+)"', content)
                        turn_role = m_role.group(1) if m_role else ""
                        break

                    if turn_num is None or not sess_name:
                        continue
                    if turn_role.lower() == "player":
                        continue

                    prs = [st for st in grp if st.get("type") == "PLANNER_RESPONSE"]
                    if not prs:
                        continue

                    def _is_inj_delta(c: str) -> bool:
                        if not c or ("[Message] timestamp=" in c and "sender=" in c):
                            return False
                        return "[TAVERN_WARM_DELTA_PAYLOAD]" in c or c.lstrip().startswith("[TAVERN_WARM_DELTA]\nOVERRIDE")

                    pre_injected = any(
                        st.get("type") == "SYSTEM_MESSAGE"
                        and _is_inj_delta(str(st.get("content") or ""))
                        for st in grp
                    )

                    tot_in = 0
                    tot_cache = 0
                    tot_out = 0
                    peak_ctx = 0
                    model_name = ""
                    last_ts = ""
                    step_rows: list[dict[str, Any]] = []

                    for pr in prs:
                        s_in = int(pr.get("input_tokens") or 0)
                        s_cac = int(pr.get("cache_read_tokens") or 0)
                        s_out = int(pr.get("output_tokens") or 0)
                        s_ctx = s_in + s_cac
                        tot_in += s_in
                        tot_cache += s_cac
                        tot_out += s_out
                        if s_ctx > peak_ctx:
                            peak_ctx = s_ctx
                        if pr.get("model"):
                            model_name = str(pr["model"])
                        if pr.get("created_at"):
                            last_ts = str(pr["created_at"])
                        step_rows.append(
                            {
                                "label": _summarize_step_label(pr),
                                "context": s_ctx,
                                "fresh": s_in,
                                "cached": s_cac,
                                "output": s_out,
                            }
                        )

                    prompt_tot = tot_in + tot_cache
                    cache_pct = int(round((tot_cache * 100.0) / prompt_tot)) if prompt_tot > 0 else 0
                    entry = {
                        "total_tokens": prompt_tot + tot_out,
                        "input_tokens": tot_in,
                        "cache_read_tokens": tot_cache,
                        "output_tokens": tot_out,
                        "peak_context": peak_ctx,
                        "cache_pct": cache_pct,
                        "step_count": len(prs),
                        "pre_injected": pre_injected,
                        "model": model_name,
                        "timestamp": last_ts,
                        "conv_id": conv_id[:8],
                        "steps": step_rows,
                    }

                    sess_bucket = sessions_map.setdefault(sess_name, {})
                    key = str(turn_num)
                    prev = sess_bucket.get(key)
                    if not prev or (last_ts and last_ts >= str(prev.get("timestamp") or "")):
                        sess_bucket[key] = entry
        except Exception:
            pass

    if dirty:
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(json.dumps(cache, indent=2), encoding="utf-8")
        except OSError:
            pass

    if not spath:
        return {}
    return dict(sessions_map.get(spath.name) or {})


def _read_hook_monitor(scenario_slug: str | None = None, limit: int = 16) -> dict[str, Any]:
    log_path = _hook_monitor_log_path()
    events: list[dict[str, Any]] = []
    if log_path.exists():
        try:
            for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict):
                        events.append(obj)
                except json.JSONDecodeError:
                    continue
        except OSError:
            pass

    if scenario_slug:
        scoped = [e for e in events if not e.get("scenario") or e.get("scenario") == scenario_slug]
    else:
        scoped = events

    pre_ok = [e for e in scoped if e.get("hook") == "pre" and e.get("outcome") == "injected"]
    pre_err = [e for e in scoped if e.get("hook") == "pre" and e.get("outcome") == "error"]
    pre_cold = [e for e in scoped if e.get("hook") == "pre" and e.get("outcome") == "skipped_cold_cursor"]
    post_warm = [e for e in scoped if e.get("hook") == "post" and e.get("mode") != "cold_start"]
    post_1call = [e for e in post_warm if e.get("outcome") == "terminated_1call"]
    post_2call_oracle = [e for e in post_warm if e.get("outcome") == "terminated_2call_oracle"]
    post_2call = [e for e in post_warm if e.get("outcome") == "terminated_2call"]
    post_multi = [e for e in post_warm if e.get("outcome") == "terminated_multicall"]
    post_err = [e for e in scoped if e.get("hook") == "post" and e.get("outcome") in ("error_not_terminated", "continued_no_send_msg")]
    redundant_rw = [e for e in post_warm if e.get("redundant_read_warm")]

    latencies = [float(e["latency_ms"]) for e in pre_ok if isinstance(e.get("latency_ms"), (int, float))]
    avg_pre_ms = round(sum(latencies) / len(latencies), 1) if latencies else None
    fast_hits = len(post_1call) + len(post_2call_oracle)
    one_call_pct = int(round((fast_hits * 100.0) / len(post_warm))) if post_warm else None

    return {
        "log_path": str(log_path),
        "total_events": len(scoped),
        "pre_injected": len(pre_ok),
        "pre_errors": len(pre_err),
        "pre_skipped_cold": len(pre_cold),
        "warm_commits": len(post_warm),
        "post_1call": len(post_1call),
        "post_2call_oracle": len(post_2call_oracle),
        "post_2call": len(post_2call),
        "post_multicall": len(post_multi),
        "post_errors": len(post_err),
        "redundant_read_warm": len(redundant_rw),
        "one_call_pct": one_call_pct,
        "avg_pre_ms": avg_pre_ms,
        "recent": list(reversed(scoped[-limit:])),
    }


def _build_dashboard_payload(
    scenario: str | None = None,
    session_file: str | None = None,
    tab: str = "story",
    include_gm_secrets: bool = False,
    gm_reveal: bool = False,
    vault_path: str | None = None,
    set_active: bool = False,
    conversation_id: str | None = None,
) -> dict[str, Any]:
    root = _vault(vault_path)
    scens_data = list_scenarios(vault_path=str(root))
    scenarios = scens_data["scenarios"]
    rulesets = list_rulesets(vault_path=str(root))["rulesets"]

    if set_active and scenario and any(s.get("slug") == scenario for s in scenarios):
        update_chat_preferences(last_active_scenario=scenario)

    selected_slug, chat_prefs = resolve_preferred_scenario(
        scenarios,
        explicit_scenario=scenario,
        conversation_id=conversation_id,
    )

    active_payload: dict[str, Any] | None = None
    if selected_slug:
        try:
            sdir = _scenario_dir(selected_slug, str(root))
            overview = get_scenario_overview(selected_slug, vault_path=str(root))
            # Redact blind pending_scene_check so the HUD doesn't spoil hidden twists before Turn 1
            ov_state = overview.get("state")
            if isinstance(ov_state, dict) and isinstance(ov_state.get("pending_scene_check"), dict):
                if ov_state["pending_scene_check"].get("blind"):
                    ov_state["pending_scene_check"] = {
                        "blind": True,
                        "for_scene": ov_state["pending_scene_check"].get("for_scene"),
                    }
            sessions_dir = sdir / "sessions"
            session_files = sorted([p.name for p in sessions_dir.glob("session-*.md")]) if sessions_dir.exists() else []
            spath = _active_session_path(sdir, session_file)
            session_header = ""
            turns: list[dict[str, Any]] = []
            if spath and spath.exists():
                session_header, parsed_turns = _parse_session_turns(spath.read_text(encoding="utf-8"))
                turns = [
                    {
                        "index": t["index"],
                        "role": t["role"],
                        "meta": t["meta"],
                        "content": t["content"],
                    }
                    for t in parsed_turns
                ]

            oracles = list_oracles(selected_slug, vault_path=str(root))["tables"]
            roll_log = _read_roll_log(sdir)
            swipe_counts = _swipe_counts_map(sdir, spath.stem if spath else None)
            turn_metrics = _collect_turn_metrics(sdir, spath)
            cur_loc = str((overview.get("state") or {}).get("location") or "")
            portraits_info = _list_portraits(sdir)
            turn_images = _list_turn_images(sdir, spath.stem if spath else None)
            needs_payload = None
            economy_payload = None
            sim_payload = None
            preferred_bd_slug: str | None = None
            if "lifesim" in (overview.get("features") or []):
                from .sim.config import is_subtoggle_enabled

                if is_subtoggle_enabled(sdir, "needs"):
                    from .sim.needs import get_needs

                    needs_payload = get_needs(selected_slug, vault_path=str(root))
                if is_subtoggle_enabled(sdir, "economy"):
                    from .sim.economy import get_economy_state

                    economy_payload = get_economy_state(selected_slug, vault_path=str(root))
                sim_payload = _build_sim_payload(
                    sdir,
                    selected_slug,
                    root,
                    gm_reveal=gm_reveal,
                    economy_state=economy_payload,
                )
                if sim_payload and isinstance(sim_payload.get("map"), dict):
                    preferred_bd_slug = (sim_payload["map"].get("current") or {}).get("backdrop_slug")
            backdrop_info = _build_backdrop_info(sdir, cur_loc, preferred_slug=preferred_bd_slug)
            active_payload = {
                "slug": sdir.name,
                "path": str(sdir),
                "overview": overview,
                "sessions": session_files,
                "current_session": spath.name if spath else None,
                "current_session_abs": str(spath) if spath else None,
                "session_header": session_header,
                "turns": turns,
                "swipe_counts": swipe_counts,
                "turn_metrics": turn_metrics,
                "hook_monitor": _read_hook_monitor(sdir.name),
                "backdrop_info": backdrop_info,
                "portraits_info": portraits_info,
                "turn_images": turn_images,
                "oracles": oracles,
                "roll_log": roll_log,
                "clue_ledger": _read_clue_ledger(sdir),
                "include_gm_secrets": include_gm_secrets,
            }
            if needs_payload is not None:
                active_payload["needs"] = needs_payload
            if economy_payload is not None:
                active_payload["economy"] = economy_payload
            if sim_payload is not None:
                active_payload["sim"] = sim_payload
        except ValueError:
            active_payload = None

    return {
        "vault": str(root),
        "vault_info": configure_vault(),
        "chat_prefs": chat_prefs,
        "tab": tab,
        "addons": list_addons_status(),
        "scenarios": scenarios,
        "rulesets": rulesets,
        "global_oracles": list_oracles(None, vault_path=str(root))["tables"],
        "active": active_payload,
    }


@mcp.tool(
    name="open_tavern",
    title="Tavern-Lite",
    description=(
        "Open the interactive Tavern-Lite Side Pane HUD: Story reader & turn composer, "
        "Author's Note editor, Cast & Lorebook browser (with GM spoiler shield), "
        "Character Sheets & Progress Clocks, Oracles & Dice tray, and Settings."
    ),
    meta=PANE_META,
)
def open_tavern(
    scenario: str | None = None,
    tab: str = "story",
) -> CallToolResult:
    payload = _build_dashboard_payload(
        scenario=scenario,
        tab=tab,
        include_gm_secrets=False,
        set_active=bool(scenario),
    )
    active = payload.get("active")
    if active:
        st = active["overview"].get("state", {})
        summary = (
            f"Opened Tavern-Lite HUD for **{active['slug']}** "
            f"({st.get('day_of_week', '')} {st.get('time', '')} · {st.get('location', '')}, "
            f"{len(active['turns'])} turns in {active['current_session'] or 'no active session'})."
        )
    else:
        summary = f"Opened Tavern-Lite HUD ({len(payload['scenarios'])} scenarios in {payload['vault']})."
    return CallToolResult(
        content=[TextContent(type="text", text=summary)],
        structured_content=payload,
    )


# --- App-Only UI Tools (zero model tokens while interacting in the Side Pane) ---

@mcp.tool(name="ui_load_dashboard", description="Load full Tavern-Lite dashboard state for UI.", meta=APP_ONLY_META)
def ui_load_dashboard(
    scenario: str | None = None,
    session_file: str | None = None,
    tab: str = "story",
    include_gm_secrets: bool = False,
    gm_reveal: bool = False,
    set_active: bool = False,
) -> CallToolResult:
    payload = _build_dashboard_payload(
        scenario=scenario,
        session_file=session_file,
        tab=tab,
        include_gm_secrets=include_gm_secrets,
        gm_reveal=gm_reveal,
        set_active=set_active,
    )
    return CallToolResult(content=[TextContent(type="text", text="ok")], structured_content=payload)


@mcp.tool()
def bind_chat_to_scenario(
    scenario: str,
    conversation_id: str | None = None,
    rename_chat: bool | None = None,
) -> dict[str, Any]:
    """Assign an Antigravity conversation to a scenario so opening the HUD selects it automatically, and optionally rename the conversation to the scenario title."""
    sdir = _scenario_dir(scenario)
    scen_path = sdir / "scenario.md"
    fm, _ = _split_frontmatter(scen_path.read_text(encoding="utf-8")) if scen_path.exists() else ({}, "")
    story_title = str(fm.get("title") or sdir.name).strip()
    res = bind_conversation_to_scenario(
        scenario_slug=sdir.name,
        scenario_title=story_title,
        conversation_id=conversation_id,
        rename_chat=rename_chat,
    )
    res["script_path"] = str((PLUGIN_ROOT / "scripts" / "bind_chat.py").resolve())
    return res


@mcp.tool(name="ui_bind_chat", description="Assign the active story as preferred/bound from the HUD and rename the chat if LS credentials are present.", meta=APP_ONLY_META)
def ui_bind_chat(
    scenario: str,
    rename_chat: bool | None = None,
) -> CallToolResult:
    res = bind_chat_to_scenario(scenario=scenario, rename_chat=rename_chat)
    scens = list_scenarios()["scenarios"]
    _, chat_prefs = resolve_preferred_scenario(scens, explicit_scenario=res["scenario"])
    return CallToolResult(
        content=[TextContent(type="text", text="bound")],
        structured_content={**res, "chat_prefs": chat_prefs},
    )


@mcp.tool(name="ui_update_chat_preferences", description="Update chat-binding & auto-rename preferences from the HUD Settings drawer.", meta=APP_ONLY_META)
def ui_update_chat_preferences(
    auto_rename_chat: bool | None = None,
    active_scenario: str | None = None,
    unbind_scenario: str | None = None,
) -> CallToolResult:
    update_chat_preferences(
        auto_rename_chat=auto_rename_chat,
        last_active_scenario=active_scenario,
        unbind_scenario=unbind_scenario,
    )
    scens = list_scenarios()["scenarios"]
    _, chat_prefs = resolve_preferred_scenario(scens, explicit_scenario=active_scenario)
    return CallToolResult(
        content=[TextContent(type="text", text="saved")],
        structured_content={"ok": True, "chat_prefs": chat_prefs},
    )


@mcp.tool(name="ui_set_cast_color", description="Set or clear a cast character's dialogue color in cast/<slug>.md frontmatter without modifying GM Secrets.", meta=APP_ONLY_META)
def ui_set_cast_color(
    scenario: str,
    slug: str,
    color: str | None = None,
) -> CallToolResult:
    res = set_cast_color(scenario=scenario, character=slug, color=color)
    overview = get_scenario_overview(scenario)
    return CallToolResult(
        content=[TextContent(type="text", text="saved")],
        structured_content={
            "ok": True,
            "slug": res["slug"],
            "color": res["color"],
            "cast": overview["cast"],
        },
    )


@mcp.tool(name="ui_read_entry", description="Read a vault markdown entry for the UI drawer.", meta=APP_ONLY_META)
def ui_read_entry(scenario: str, rel_path: str, include_gm_secrets: bool = False) -> CallToolResult:
    data = get_entry(scenario, rel_path, include_gm_secrets=include_gm_secrets)
    return CallToolResult(content=[TextContent(type="text", text="ok")], structured_content={"ok": True, **data})


@mcp.tool(name="ui_save_entry", description="Save edited markdown content directly from the UI.", meta=APP_ONLY_META)
def ui_save_entry(
    scenario: str,
    rel_path: str,
    raw_markdown: str,
    preserve_hidden_secrets: bool = False,
) -> CallToolResult:
    root = _vault()
    sdir = _scenario_dir(scenario)
    target = (sdir / rel_path).resolve()
    if not target.is_relative_to(sdir.resolve()) or target.suffix != ".md":
        raise ValueError("Invalid entry path.")
    out_text = raw_markdown.rstrip()
    if preserve_hidden_secrets and target.exists() and not re.search(r"(?m)^##\s+GM Secrets\b", out_text):
        existing_secrets = _extract_gm_secrets(target.read_text(encoding="utf-8"))
        if existing_secrets:
            out_text = f"{out_text}\n\n## GM Secrets\n{existing_secrets}"
    target.write_text(out_text + "\n", encoding="utf-8")
    _sync_fts_index(root).close()
    return CallToolResult(
        content=[TextContent(type="text", text="saved")],
        structured_content={
            "ok": True,
            "rel_path": target.relative_to(sdir).as_posix(),
            "overview": get_scenario_overview(scenario),
        },
    )


@mcp.tool(name="ui_create_entry", description="Create a new Cast, Lore, Thread, or GM Note Markdown card directly from the HUD without needing an external editor.", meta=APP_ONLY_META)
def ui_create_entry(
    scenario: str,
    kind: str,
    title: str,
    triggers: list[str] | None = None,
) -> CallToolResult:
    clean_title = title.strip()
    if not clean_title:
        raise ValueError("Card title is required.")
    sdir = _scenario_dir(scenario)
    base_slug = _slugify(clean_title)
    clean_kind = kind.strip().lower()
    clean_triggers = [str(t).strip() for t in (triggers or []) if str(t).strip()] or [clean_title]

    if clean_kind == "npc":
        category = "cast"
        fm: dict[str, Any] = {
            "type": "npc",
            "name": clean_title,
            "status": "active",
            "mood": "neutral",
            "location": "",
            "relationship_to_pc": "",
            "triggers": clean_triggers,
            "aliases": [],
            "always_include": False,
        }
        body = (
            f"# {clean_title}\n\n"
            "## Appearance & Presence\n- \n\n"
            "## Voice & Speech Patterns\n- \n\n"
            "## Routine\n- \n\n"
            "## Current Focus\n- \n\n"
            "## Relationships\n- \n\n"
            "## Knowledge Boundary\n- "
        )
    elif clean_kind == "pc":
        category = "cast"
        fm = {
            "type": "pc",
            "name": clean_title,
            "status": "active",
            "triggers": clean_triggers,
            "aliases": [],
            "always_include": True,
        }
        body = (
            f"# {clean_title}\n\n"
            "## Overview & Background\n- \n\n"
            "## Personality & Tendencies\n- \n\n"
            "## Key Ties\n- "
        )
    elif clean_kind in ("location", "faction", "lore", "item"):
        category = "lore"
        ltype = clean_kind if clean_kind != "lore" else "location"
        fm = {
            "type": ltype,
            "name": clean_title,
            "status": "active",
            "triggers": clean_triggers,
            "aliases": [],
            "always_include": False,
        }
        if ltype == "faction":
            body = f"# {clean_title}\n\n## Overview & Territory\n- \n\n## Goals & Methods\n- \n\n## Key Figures\n- "
        else:
            body = f"# {clean_title}\n\n## Sensory Snapshot\n- \n\n## Details & Regulars\n- "
    elif clean_kind in ("thread", "threads"):
        category = "threads"
        fm = {
            "type": "thread",
            "title": clean_title,
            "status": "active",
            "triggers": clean_triggers,
        }
        body = f"# {clean_title}\n\n## Stakes & Context\n- \n\n## Open Leads\n- "
    elif clean_kind in ("gm-note", "gm-notes", "note"):
        category = "gm-notes"
        fm = {"type": "gm-notes", "title": clean_title}
        body = f"# {clean_title}\n\n- "
    else:
        raise ValueError(f"Unknown card kind: {kind!r}")

    slug = base_slug
    counter = 2
    while (sdir / category / f"{slug}.md").exists():
        slug = f"{base_slug}-{counter}"
        counter += 1

    res = upsert_entry(
        scenario=scenario,
        category=category,
        slug=slug,
        title=clean_title,
        body=body,
        frontmatter=fm,
    )
    return CallToolResult(
        content=[TextContent(type="text", text="created")],
        structured_content={
            "ok": True,
            "rel_path": res["rel_path"],
            "overview": get_scenario_overview(scenario),
        },
    )


@mcp.tool(name="ui_delete_entry", description="Delete a Cast, Lore, Thread, Chronicle, or GM Note Markdown file from the HUD.", meta=APP_ONLY_META)
def ui_delete_entry(scenario: str, rel_path: str) -> CallToolResult:
    delete_entry(scenario=scenario, path_or_name=rel_path)
    return CallToolResult(
        content=[TextContent(type="text", text="deleted")],
        structured_content={
            "ok": True,
            "deleted": rel_path,
            "overview": get_scenario_overview(scenario),
        },
    )


@mcp.tool(name="ui_create_scenario", description="Create a new scenario directly from the HUD with zero LLM tokens.", meta=APP_ONLY_META)
def ui_create_scenario(
    title: str,
    premise: str = "",
    preset: str = "barebones",
) -> CallToolResult:
    clean_title = title.strip()
    if not clean_title:
        raise ValueError("Scenario title is required.")
    root = _vault()
    base_slug = _slugify(clean_title)
    slug = base_slug
    counter = 2
    while (root / "scenarios" / slug).exists():
        slug = f"{base_slug}-{counter}"
        counter += 1
    create_scenario(
        slug=slug,
        title=clean_title,
        premise=premise.strip() or "Write your premise and setting details in `scenario.md` (or ask the GM in chat).",
        preset=preset or "barebones",
    )
    payload = _build_dashboard_payload(scenario=slug, tab="story", include_gm_secrets=False, set_active=True)
    return CallToolResult(
        content=[TextContent(type="text", text="created")],
        structured_content={"ok": True, "slug": slug, "dashboard": payload},
    )


@mcp.tool(name="ui_create_session", description="Start a new blank numbered session transcript directly from the HUD with zero LLM tokens.", meta=APP_ONLY_META)
def ui_create_session(scenario: str, title: str = "Session") -> CallToolResult:
    res = create_session(scenario=scenario, title=title.strip() or "Session")
    payload = _build_dashboard_payload(scenario=scenario, tab="story", include_gm_secrets=False)
    return CallToolResult(
        content=[TextContent(type="text", text="created")],
        structured_content={"ok": True, "session": res, "dashboard": payload},
    )


@mcp.tool(name="ui_configure_vault", description="Inspect or switch the active Tavern-Lite vault folder path directly from the HUD.", meta=APP_ONLY_META)
def ui_configure_vault(vault_path: str | None = None) -> CallToolResult:
    info = configure_vault(vault_path=vault_path)
    payload = _build_dashboard_payload(scenario=None, tab="story", include_gm_secrets=False)
    return CallToolResult(
        content=[TextContent(type="text", text="configured")],
        structured_content={"ok": True, "vault_info": info, "dashboard": payload},
    )


@mcp.tool(name="ui_search_vault", description="Live FTS5 vault search from the UI.", meta=APP_ONLY_META)
def ui_search_vault(
    scenario: str,
    query: str,
    scope: str = "all",
    include_gm_secrets: bool = False,
) -> CallToolResult:
    data = search_vault(scenario, query, scope=scope, limit=15, include_gm_secrets=include_gm_secrets)
    return CallToolResult(content=[TextContent(type="text", text="ok")], structured_content={"ok": True, **data})


@mcp.tool(name="ui_save_authors_note", description="Save authors-note.md from the UI.", meta=APP_ONLY_META)
def ui_save_authors_note(scenario: str, content: str) -> CallToolResult:
    res = set_authors_note(scenario, content)
    return CallToolResult(content=[TextContent(type="text", text="saved")], structured_content={"ok": True, **res})


@mcp.tool(name="ui_update_craft_modules", description="Update active style preset, craft packs, and module overrides in scenario.md from UI.", meta=APP_ONLY_META)
def ui_update_craft_modules(
    scenario: str,
    style: str | None = None,
    craft_packs: list[str] | None = None,
    craft_overrides: dict[str, list[str]] | None = None,
    craft_modules: list[str] | None = None,
) -> CallToolResult:
    root = _vault()
    sdir = _scenario_dir(scenario)
    scen_path = sdir / "scenario.md"
    raw = scen_path.read_text(encoding="utf-8") if scen_path.exists() else ""
    fm, body = _split_frontmatter(raw)
    if style is not None and style.strip():
        fm["style"] = style.strip()
    if craft_packs is not None:
        fm["craft_packs"] = [str(p).strip() for p in craft_packs if str(p).strip()]
        fm.pop("craft_modules", None)
        if craft_overrides is not None:
            en = [str(x).strip() for x in (craft_overrides.get("enable") or []) if str(x).strip()]
            dis = [str(x).strip() for x in (craft_overrides.get("disable") or []) if str(x).strip()]
            if en or dis:
                fm["craft_overrides"] = {k: v for k, v in (("enable", en), ("disable", dis)) if v}
            else:
                fm.pop("craft_overrides", None)
    elif craft_modules is not None:
        fm["craft_modules"] = [str(m).strip() for m in craft_modules if str(m).strip()]
        fm.pop("craft_packs", None)
        fm.pop("craft_overrides", None)
    scen_path.write_text(_render_markdown(fm, body), encoding="utf-8")
    _sync_fts_index(root).close()
    overview = get_scenario_overview(scenario, vault_path=str(root))
    return CallToolResult(
        content=[TextContent(type="text", text="saved")],
        structured_content={
            "ok": True,
            "style": overview["style"],
            "craft_packs": overview["craft_packs"],
            "craft_overrides": overview["craft_overrides"],
            "available_craft_packs": overview["available_craft_packs"],
            "craft_modules": overview["craft_modules"],
            "available_styles": overview["available_styles"],
        },
    )


@mcp.tool(name="ui_update_features", description="Toggle scenario feature modules, apply a preset, or update granular Mythic oracle toggles, Elements bundles & Life-Sim sub-toggles from UI.", meta=APP_ONLY_META)
def ui_update_features(
    scenario: str,
    features: list[str] | None = None,
    preset: str | None = None,
    oracle_preset: str | None = None,
    oracle_config: dict[str, bool] | None = None,
    oracle_bundles: list[str] | None = None,
    lifesim_config: dict[str, bool] | None = None,
) -> CallToolResult:
    res = update_scenario_features(
        scenario=scenario,
        features=features,
        preset=preset,
        oracle_preset=oracle_preset,
        oracle_config=oracle_config,
        oracle_bundles=oracle_bundles,
        lifesim_config=lifesim_config,
    )
    if oracle_bundles is not None:
        res["oracles"] = list_oracles(scenario)["tables"]
    sdir = _scenario_dir(scenario)
    root = _vault()
    if "lifesim" in (res.get("features") or []):
        from .sim.config import is_subtoggle_enabled

        if is_subtoggle_enabled(sdir, "needs"):
            from .sim.needs import get_needs

            res["needs"] = get_needs(scenario)
        else:
            res["needs"] = None
        if is_subtoggle_enabled(sdir, "economy"):
            from .sim.economy import get_economy_state

            res["economy"] = get_economy_state(scenario)
        else:
            res["economy"] = None
        res["sim"] = _build_sim_payload(
            sdir,
            sdir.name,
            root,
            gm_reveal=False,
            economy_state=res.get("economy"),
        )
    else:
        res["needs"] = None
        res["economy"] = None
        res["sim"] = None
    return CallToolResult(content=[TextContent(type="text", text="saved")], structured_content=res)


@mcp.tool(name="ui_export_craft_pack", description="Export a Craft Pack or a scenario's active craft modules to .tavernpack.json from UI.", meta=APP_ONLY_META)
def ui_export_craft_pack(
    pack_slug: str | None = None,
    scenario: str | None = None,
    export_name: str | None = None,
    author: str = "",
    kind: str = "base",
    save_file: bool = True,
) -> CallToolResult:
    res = export_craft_pack(
        pack_slug=pack_slug,
        scenario=scenario,
        export_name=export_name,
        author=author,
        kind=kind,
        save_file=save_file,
    )
    return CallToolResult(content=[TextContent(type="text", text="exported")], structured_content=res)


@mcp.tool(name="ui_import_craft_pack", description="Import a .tavernpack.json payload into _styles/packs/ from UI.", meta=APP_ONLY_META)
def ui_import_craft_pack(
    pack_json: str,
    overwrite: bool = False,
    scenario: str | None = None,
) -> CallToolResult:
    res = import_craft_pack(pack_json=pack_json, overwrite=overwrite)
    payload: dict[str, Any] = dict(res)
    if scenario:
        ov = get_scenario_overview(scenario)
        payload["available_craft_packs"] = ov["available_craft_packs"]
        payload["available_styles"] = ov["available_styles"]
    return CallToolResult(content=[TextContent(type="text", text="imported")], structured_content=payload)


@mcp.tool(name="ui_export_oracle_pack", description="Export active or vault oracle YAML files to .oraclepack.json from UI.", meta=APP_ONLY_META)
def ui_export_oracle_pack(
    scenario: str | None = None,
    export_name: str = "custom-oracles",
    save_file: bool = True,
) -> CallToolResult:
    res = export_oracle_pack(scenario=scenario, export_name=export_name, save_file=save_file)
    return CallToolResult(content=[TextContent(type="text", text="exported")], structured_content=res)


@mcp.tool(name="ui_import_oracle_pack", description="Import a .oraclepack.json drop-in bundle from UI.", meta=APP_ONLY_META)
def ui_import_oracle_pack(
    pack_json: str,
    target_scenario: str | None = None,
    overwrite: bool = True,
    active_scenario: str | None = None,
) -> CallToolResult:
    res = import_oracle_pack(pack_json=pack_json, target_scenario=target_scenario, overwrite=overwrite)
    payload: dict[str, Any] = dict(res)
    scen = active_scenario or target_scenario
    if scen:
        try:
            ov = get_scenario_overview(scen)
            payload["available_oracle_bundles"] = ov["available_oracle_bundles"]
            payload["oracle_bundles"] = ov["oracle_bundles"]
            payload["oracles"] = list_oracles(scen)["tables"]
        except ValueError:
            pass
    payload["global_oracles"] = list_oracles(None)["tables"]
    return CallToolResult(content=[TextContent(type="text", text="imported")], structured_content=payload)


@mcp.tool(name="ui_update_world_state", description="Update living world clock, chaos, clocks, or calendar from UI.", meta=APP_ONLY_META)
def ui_update_world_state(
    scenario: str,
    date: str | None = None,
    day_of_week: str | None = None,
    time: str | None = None,
    weather: str | None = None,
    location: str | None = None,
    chaos_factor: int | None = None,
    tick_clock: dict[str, Any] | None = None,
    remove_clock: str | None = None,
    add_upcoming_event: str | None = None,
    remove_upcoming_event: str | None = None,
) -> CallToolResult:
    state = update_world_state(
        scenario=scenario,
        date=date,
        day_of_week=day_of_week,
        time=time,
        weather=weather,
        location=location,
        chaos_factor=chaos_factor,
        tick_clock=tick_clock,
        remove_clock=remove_clock,
        add_upcoming_event=add_upcoming_event,
        remove_upcoming_event=remove_upcoming_event,
    )
    return CallToolResult(content=[TextContent(type="text", text="ok")], structured_content={"ok": True, "state": state})


@mcp.tool(name="ui_save_player_turn", description="Append a Player move to the session doc from the UI.", meta=APP_ONLY_META)
def ui_save_player_turn(scenario: str, content: str, session_file: str | None = None) -> CallToolResult:
    res = append_session_turn(scenario=scenario, role="Player", content=content, session_file=session_file, git_commit=False)
    return CallToolResult(content=[TextContent(type="text", text="ok")], structured_content={"ok": True, **res})


@mcp.tool(name="ui_create_sheet", description="Create a new character sheet from a ruleset preset in the UI.", meta=APP_ONLY_META)
def ui_create_sheet(scenario: str, character: str, ruleset: str | None = None) -> CallToolResult:
    sheet = upsert_sheet(scenario=scenario, character=character, name=character, ruleset=ruleset)
    return CallToolResult(content=[TextContent(type="text", text="ok")], structured_content={"ok": True, "sheet": sheet})


@mcp.tool(name="ui_adjust_track", description="Increment/decrement a character sheet track from the UI.", meta=APP_ONLY_META)
def ui_adjust_track(
    scenario: str,
    character: str,
    track_name: str,
    delta: int | None = None,
    set_value: int | None = None,
) -> CallToolResult:
    res = adjust_track(scenario=scenario, character=character, track_name=track_name, delta=delta, set_value=set_value)
    return CallToolResult(content=[TextContent(type="text", text="ok")], structured_content={"ok": True, **res})


@mcp.tool(name="ui_modify_inventory", description="Modify a sheet's inventory or conditions from the UI.", meta=APP_ONLY_META)
def ui_modify_inventory(
    scenario: str,
    character: str,
    add: list[str] | None = None,
    remove: list[str] | None = None,
    add_conditions: list[str] | None = None,
    remove_conditions: list[str] | None = None,
) -> CallToolResult:
    res = modify_inventory(
        scenario=scenario,
        character=character,
        add=add,
        remove=remove,
        add_conditions=add_conditions,
        remove_conditions=remove_conditions,
    )
    return CallToolResult(content=[TextContent(type="text", text="ok")], structured_content={"ok": True, **res})


@mcp.tool(name="ui_roll_action", description="Run Fate check, Scene check, Oracle table, Dice, or Ruleset check from UI.", meta=APP_ONLY_META)
def ui_roll_action(
    action: str,
    scenario: str | None = None,
    params: dict[str, Any] | None = None,
) -> CallToolResult:
    p = params or {}
    if action == "fate":
        res = fate_check(
            question=str(p.get("question") or "Does it go as expected?"),
            likelihood=str(p.get("likelihood") or "fifty_fifty"),
            chaos_factor=int(p["chaos_factor"]) if p.get("chaos_factor") is not None else None,
            scenario=scenario,
        )
    elif action == "scene":
        res = scene_check(
            chaos_factor=int(p["chaos_factor"]) if p.get("chaos_factor") is not None else None,
            scenario=scenario,
        )
    elif action == "oracle":
        res = roll_oracle(
            table_name=str(p.get("table_name") or "meaning_pair"),
            count=int(p.get("count") or 1),
            scenario=scenario,
        )
    elif action == "dice":
        res = roll_dice(expression=str(p.get("expression") or "2d6"), scenario=scenario)
    elif action == "check":
        if not scenario:
            raise ValueError("A scenario is required for ruleset checks.")
        res = resolve_check(
            scenario=scenario,
            character=p.get("character"),
            stat=p.get("stat"),
            modifier=int(p.get("modifier") or 0),
            dc=int(p["dc"]) if p.get("dc") not in (None, "") else None,
            advantage=str(p.get("advantage") or "none"),
            label=str(p.get("label") or ""),
        )
    else:
        raise ValueError(f"Unknown roll action: {action}")

    roll_log = _read_roll_log(_scenario_dir(scenario)) if scenario else []
    return CallToolResult(
        content=[TextContent(type="text", text="ok")],
        structured_content={"ok": True, "result": res, "roll_log": roll_log},
    )


@mcp.tool(name="ui_edit_turn", description="Edit a single turn's prose/text in place inside the active session transcript.", meta=APP_ONLY_META)
def ui_edit_turn(
    scenario: str,
    turn_index: int,
    content: str,
    session_file: str | None = None,
) -> CallToolResult:
    res = edit_session_turn(scenario=scenario, turn_index=turn_index, content=content, session_file=session_file)
    return CallToolResult(
        content=[TextContent(type="text", text="saved")],
        structured_content={"ok": True, "turn_index": res["turn_index"]},
    )


@mcp.tool(name="ui_delete_turn", description="Delete a single turn (or rewind from turn_index onward), archiving removed turns to _swipes.", meta=APP_ONLY_META)
def ui_delete_turn(
    scenario: str,
    turn_index: int,
    rewind: bool = False,
    session_file: str | None = None,
) -> CallToolResult:
    res = rewind_session(
        scenario=scenario,
        from_turn_index=turn_index,
        delete_single=not rewind,
        session_file=session_file,
    )
    return CallToolResult(
        content=[TextContent(type="text", text="deleted")],
        structured_content={"ok": True, "turn_index": res["turn_index"], "rewind": rewind},
    )


@mcp.tool(name="ui_fork_session", description="Fork the active session from a specific turn into a new branched session file.", meta=APP_ONLY_META)
def ui_fork_session(
    scenario: str,
    from_turn_index: int,
    session_file: str | None = None,
    switch_to: bool = True,
) -> CallToolResult:
    res = fork_session(
        scenario=scenario,
        from_turn_index=from_turn_index,
        session_file=session_file,
        switch_to=switch_to,
    )
    return CallToolResult(
        content=[TextContent(type="text", text="forked")],
        structured_content={"ok": True, "fork_file": res["fork_file"], "from_turn_index": res["from_turn_index"]},
    )


@mcp.tool(name="ui_list_swipes", description="List active and archived swipe takes for a specific Narrator turn.", meta=APP_ONLY_META)
def ui_list_swipes(
    scenario: str,
    turn_index: int,
    session_file: str | None = None,
) -> CallToolResult:
    sdir = _scenario_dir(scenario)
    spath = _active_session_path(sdir, session_file)
    if not spath or not spath.exists():
        raise ValueError("No active session found.")

    _, turns = _parse_session_turns(spath.read_text(encoding="utf-8"))
    idx_int = int(turn_index)
    target = next((t for t in turns if t["index"] == idx_int), None)
    if not target:
        raise ValueError(f"Turn #{idx_int} not found.")

    takes: list[dict[str, Any]] = [
        {
            "id": "current",
            "label": "Active",
            "active": True,
            "content": target["content"],
        }
    ]
    for ap in _swipe_files_for_turn(sdir, spath.stem, idx_int):
        takes.append(
            {
                "id": ap.name,
                "label": ap.stem.split("-")[-1],
                "active": False,
                "content": _extract_swipe_body(ap.read_text(encoding="utf-8")),
            }
        )
    return CallToolResult(
        content=[TextContent(type="text", text="ok")],
        structured_content={"ok": True, "turn_index": idx_int, "takes": takes},
    )


@mcp.tool(name="ui_select_swipe", description="Swap an archived swipe file into the live session turn without losing the currently active take.", meta=APP_ONLY_META)
def ui_select_swipe(
    scenario: str,
    turn_index: int,
    swipe_file: str,
    session_file: str | None = None,
) -> CallToolResult:
    root = _vault()
    sdir = _scenario_dir(scenario)
    spath = _active_session_path(sdir, session_file)
    if not spath or not spath.exists():
        raise ValueError("No active session found.")

    swipes_dir = (sdir / "sessions" / "_swipes").resolve()
    chosen = (swipes_dir / swipe_file).resolve()
    if not str(chosen).startswith(str(swipes_dir)) or not chosen.exists():
        raise ValueError(f"Swipe file not found: {swipe_file}")

    text = spath.read_text(encoding="utf-8")
    _, turns = _parse_session_turns(text)
    idx_int = int(turn_index)
    target = next((t for t in turns if t["index"] == idx_int), None)
    if not target:
        raise ValueError(f"Turn #{idx_int} not found.")

    chosen_body = _extract_swipe_body(chosen.read_text(encoding="utf-8"))
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    archive_prev = swipes_dir / f"{spath.stem}-turn-{idx_int:02d}-{ts}.md"
    if archive_prev == chosen:
        archive_prev = swipes_dir / f"{spath.stem}-turn-{idx_int:02d}-{ts}b.md"
    archive_prev.write_text(f"{target['heading']}\n\n{target['content']}\n", encoding="utf-8")
    chosen.unlink()

    raw_slice = text[target["start"] : target["end"]]
    sb_match = re.search(r"(\n*---\n+<!--\s*scene-break:[^>]*-->\s*)$", raw_slice, flags=re.IGNORECASE)
    trailing_sb = sb_match.group(1) if sb_match else ""
    replacement = f"{target['heading']}\n\n{chosen_body}\n"
    if trailing_sb:
        replacement = replacement.rstrip() + "\n\n" + trailing_sb.lstrip("\n").rstrip() + "\n"
    if target["end"] < len(text):
        replacement = replacement.rstrip() + "\n\n"

    new_text = text[: target["start"]] + replacement + text[target["end"] :]
    spath.write_text(new_text.rstrip() + "\n", encoding="utf-8")
    _sync_fts_index(root).close()
    return CallToolResult(
        content=[TextContent(type="text", text="swapped")],
        structured_content={"ok": True, "turn_index": idx_int, "archived_previous": archive_prev.name},
    )


@mcp.tool(name="ui_update_memory", description="Directly edit scene_anchor bullets or scene_digests from the Director/Memory drawer.", meta=APP_ONLY_META)
def ui_update_memory(
    scenario: str,
    scene_anchor: list[str] | None = None,
    scene_digests: list[dict[str, Any]] | None = None,
) -> CallToolResult:
    sdir = _scenario_dir(scenario)
    state = _read_yaml(sdir / "state.yaml")
    if scene_anchor is not None:
        state["scene_anchor"] = [str(x).strip() for x in scene_anchor if str(x).strip()]
    if scene_digests is not None:
        state["scene_digests"] = scene_digests
    _write_yaml(sdir / "state.yaml", state)
    return CallToolResult(
        content=[TextContent(type="text", text="saved")],
        structured_content={"ok": True, "state": state},
    )


@mcp.tool(name="ui_get_backdrop", description="Fetch a cached location backdrop image as a data URI for the active location or a specific cached file.", meta=APP_ONLY_META)
def ui_get_backdrop(
    scenario: str,
    location: str | None = None,
    file: str | None = None,
) -> CallToolResult:
    sdir = _scenario_dir(scenario)
    state = _read_yaml(sdir / "state.yaml")
    loc = location if location is not None else str(state.get("location") or "")
    bd_path, bd_slug, bd_all = _find_location_backdrop(sdir, loc)
    if file:
        backdrops_dir = (sdir / "assets" / "backdrops").resolve()
        cand = (backdrops_dir / file).resolve()
        exts = {".png", ".jpg", ".jpeg", ".webp"}
        if cand.is_relative_to(backdrops_dir) and cand.is_file() and cand.suffix.lower() in exts:
            bd_path = cand
        else:
            bd_path = None
    if not bd_path or not bd_path.exists():
        return CallToolResult(
            content=[TextContent(type="text", text="none")],
            structured_content={
                "ok": True,
                "available": False,
                "location": loc,
                "suggested_slug": bd_slug,
                "all_backdrops": bd_all,
            },
        )
    mime = mimetypes.guess_type(bd_path.name)[0] or "image/png"
    raw = bd_path.read_bytes()
    b64 = base64.b64encode(raw).decode("ascii")
    try:
        mtime = int(bd_path.stat().st_mtime)
    except OSError:
        mtime = 0
    return CallToolResult(
        content=[TextContent(type="text", text="ok")],
        structured_content={
            "ok": True,
            "available": True,
            "file": bd_path.name,
            "mtime": mtime,
            "location": loc,
            "suggested_slug": bd_slug,
            "all_backdrops": bd_all,
            "data_uri": f"data:{mime};base64,{b64}",
        },
    )


@mcp.tool(name="ui_get_portrait", description="Fetch a cached character portrait image as a data URI for a cast slug.", meta=APP_ONLY_META)
def ui_get_portrait(
    scenario: str,
    slug: str,
) -> CallToolResult:
    sdir = _scenario_dir(scenario)
    clean_slug = _slugify(slug)
    p = _find_portrait(sdir, slug)
    if not p or not p.exists():
        return CallToolResult(
            content=[TextContent(type="text", text="none")],
            structured_content={
                "ok": True,
                "available": False,
                "slug": clean_slug,
                "suggested_file": f"{clean_slug}.png",
            },
        )
    mime = mimetypes.guess_type(p.name)[0] or "image/png"
    raw = p.read_bytes()
    b64 = base64.b64encode(raw).decode("ascii")
    try:
        mtime = int(p.stat().st_mtime)
    except OSError:
        mtime = 0
    return CallToolResult(
        content=[TextContent(type="text", text="ok")],
        structured_content={
            "ok": True,
            "available": True,
            "slug": clean_slug,
            "file": p.name,
            "mtime": mtime,
            "data_uri": f"data:{mime};base64,{b64}",
        },
    )


@mcp.tool(name="ui_get_turn_image", description="Fetch an inline POV scene image for a story turn as a data URI.", meta=APP_ONLY_META)
def ui_get_turn_image(
    scenario: str,
    file: str,
) -> CallToolResult:
    sdir = _scenario_dir(scenario)
    p = _find_turn_image(sdir, file)
    if not p or not p.exists():
        return CallToolResult(
            content=[TextContent(type="text", text="none")],
            structured_content={
                "ok": True,
                "available": False,
                "file": str(file or ""),
            },
        )
    mime = mimetypes.guess_type(p.name)[0] or "image/png"
    raw = p.read_bytes()
    b64 = base64.b64encode(raw).decode("ascii")
    try:
        mtime = int(p.stat().st_mtime)
    except OSError:
        mtime = 0
    return CallToolResult(
        content=[TextContent(type="text", text="ok")],
        structured_content={
            "ok": True,
            "available": True,
            "file": p.name,
            "mtime": mtime,
            "data_uri": f"data:{mime};base64,{b64}",
        },
    )


@mcp.tool(name="ui_delete_turn_image", description="Delete a cached inline POV scene image for a story turn.", meta=APP_ONLY_META)
def ui_delete_turn_image(
    scenario: str,
    file: str,
) -> CallToolResult:
    sdir = _scenario_dir(scenario)
    p = _find_turn_image(sdir, file)
    if not p or not p.exists():
        return CallToolResult(
            content=[TextContent(type="text", text="none")],
            structured_content={"ok": True, "deleted": False, "file": str(file or "")},
        )
    try:
        p.unlink()
    except OSError as exc:
        return CallToolResult(
            content=[TextContent(type="text", text=f"error: {exc}")],
            structured_content={"ok": False, "deleted": False, "error": str(exc)},
        )
    return CallToolResult(
        content=[TextContent(type="text", text="deleted")],
        structured_content={"ok": True, "deleted": True, "file": p.name},
    )


@mcp.tool()
def install_visual_asset(
    scenario: str,
    source_path: str,
    kind: str = "portrait",
    target_slug: str | None = None,
    session_file: str | None = None,
    turn: int | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Install a generated image (.png, .jpg, .jpeg, .webp) into a scenario's HUD asset cache cross-platform.

    Replaces OS-specific shell image commands so portraits, backdrops, inline turn illustrations, and optional
    maps work identically on Windows, macOS, and Linux.
    - `kind="portrait"`: requires `target_slug` -> `assets/portraits/<target_slug><ext>`
    - `kind="backdrop"`: requires `target_slug` -> `assets/backdrops/<target_slug><ext>`
    - `kind="scene"`: requires `turn` (uses `session_file` or active session) -> `assets/scenes/<session_stem>-t<turn><ext>`
    - `kind="city_map"`: -> `assets/maps/world<ext>`
    - `kind="local_map"`: requires `target_slug` (venue ID) -> `assets/maps/venues/<target_slug><ext>`
    """
    sdir = _scenario_dir(scenario, vault_path)
    src = _expand_path(source_path)
    if not src.is_file():
        raise ValueError(f"Source image file does not exist: {src}")
    ext = src.suffix.lower()
    allowed_exts = {".png", ".jpg", ".jpeg", ".webp"}
    if ext not in allowed_exts:
        raise ValueError(f"Unsupported image extension '{ext}'. Expected one of: {', '.join(sorted(allowed_exts))}")

    clean_kind = kind.strip().lower()
    if clean_kind == "portrait":
        if not target_slug or not str(target_slug).strip():
            raise ValueError("target_slug (character slug) is required for kind='portrait'.")
        stem = _slugify(str(target_slug))
        dest_dir = sdir / "assets" / "portraits"
    elif clean_kind == "backdrop":
        if not target_slug or not str(target_slug).strip():
            raise ValueError("target_slug (location slug) is required for kind='backdrop'.")
        stem = _slugify(str(target_slug))
        dest_dir = sdir / "assets" / "backdrops"
    elif clean_kind == "scene":
        if turn is None or int(turn) < 1:
            raise ValueError("A positive turn number is required for kind='scene'.")
        spath = _active_session_path(sdir, session_file)
        if not spath:
            raise ValueError("No active session found; provide session_file explicitly.")
        stem = f"{spath.stem}-t{int(turn)}"
        dest_dir = sdir / "assets" / "scenes"
    elif clean_kind == "city_map":
        stem = "world"
        dest_dir = sdir / "assets" / "maps"
    elif clean_kind == "local_map":
        if not target_slug or not str(target_slug).strip():
            raise ValueError("target_slug (venue ID) is required for kind='local_map'.")
        stem = _slugify(str(target_slug))
        dest_dir = sdir / "assets" / "maps" / "venues"
    else:
        raise ValueError("Unknown kind. Choose from: 'portrait', 'backdrop', 'scene', 'city_map', 'local_map'.")

    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_path = (dest_dir / f"{stem}{ext}").resolve()
    if not dest_path.is_relative_to(sdir.resolve()):
        raise ValueError("Invalid target asset path.")

    # Remove stale sibling files with different image extensions for the same slot so the new asset wins cleanly
    for other_ext in allowed_exts:
        if other_ext == ext:
            continue
        sibling = dest_dir / f"{stem}{other_ext}"
        if sibling.is_file():
            try:
                sibling.unlink()
            except OSError:
                pass

    if src.resolve() != dest_path:
        shutil.copy2(src, dest_path)

    return {
        "ok": True,
        "scenario": sdir.name,
        "kind": clean_kind,
        "file": dest_path.name,
        "rel_path": dest_path.relative_to(sdir).as_posix(),
        "abs_path": str(dest_path),
    }


@mcp.tool(name="ui_toggle_addon", description="Enable or disable an optional Tavern-Lite add-on from the HUD.", meta=APP_ONLY_META)
def ui_toggle_addon(
    addon_id: str,
    enabled: bool,
    scenario: str | None = None,
) -> CallToolResult:
    res = set_addon_enabled(addon_id, bool(enabled))
    payload: dict[str, Any] = {
        "ok": True,
        "addons": list_addons_status(),
        "changed": res,
    }
    if scenario:
        try:
            ov = get_scenario_overview(scenario)
            payload["available_features"] = ov["available_features"]
            payload["feature_presets"] = ov["feature_presets"]
            payload["available_lifesim_toggles"] = ov["available_lifesim_toggles"]
        except ValueError:
            pass
    return CallToolResult(content=[TextContent(type="text", text="saved")], structured_content=payload)


@mcp.tool(name="ui_update_clue_ledger", description="Inspect, delete, adjust threshold, or promote cold NPC clues from the HUD Director drawer.", meta=APP_ONLY_META)
def ui_update_clue_ledger(
    scenario: str,
    action: str,
    slug: str,
    bucket: str,
    clue_index: int | None = None,
    threshold: int | None = None,
) -> CallToolResult:
    res = manage_npc_clue_bucket(
        scenario=scenario,
        slug=slug,
        bucket=bucket,
        action=action,
        clue_index=clue_index,
        threshold=threshold,
    )
    return CallToolResult(content=[TextContent(type="text", text="ok")], structured_content=res)


@mcp.tool(
    name="ui_perform_recovery_action",
    description="Run a Life-Sim needs recovery action (eat, nap, sleep, relax, etc.) from the HUD with zero model tokens.",
    meta=APP_ONLY_META,
)
def ui_perform_recovery_action(
    scenario: str,
    action: str,
    minutes_override: int | None = None,
) -> CallToolResult:
    from .sim.needs import get_needs, perform_recovery_action

    res = perform_recovery_action(
        scenario=scenario,
        action=action,
        minutes_override=minutes_override,
    )
    sdir = _scenario_dir(scenario)
    state = _read_yaml(sdir / "state.yaml")
    needs = get_needs(scenario)
    return CallToolResult(
        content=[TextContent(type="text", text="ok")],
        structured_content={
            **res,
            "state": state,
            "needs": needs,
        },
    )


@mcp.tool(
    name="ui_pay_bill",
    description="Pay a Life-Sim bill from the HUD with zero model tokens.",
    meta=APP_ONLY_META,
)
def ui_pay_bill(
    scenario: str,
    bill_id: str,
    gm_reveal: bool = False,
) -> CallToolResult:
    from .sim.config import is_subtoggle_enabled
    from .sim.economy import get_economy_state, pay_bill

    res = pay_bill(scenario=scenario, bill_id=bill_id)
    root = _vault()
    sdir = _scenario_dir(scenario)
    state = _read_yaml(sdir / "state.yaml")
    economy = get_economy_state(scenario)
    payload: dict[str, Any] = {
        **res,
        "state": state,
        "economy": economy,
    }
    if is_subtoggle_enabled(sdir, "phone"):
        from .sim.phone import build_phone_dashboard

        payload["phone"] = build_phone_dashboard(
            sdir,
            sdir.name,
            root,
            gm_reveal=bool(gm_reveal),
            economy_state=economy,
            state=state,
        )
    return CallToolResult(
        content=[TextContent(type="text", text="ok")],
        structured_content=payload,
    )


@mcp.tool(
    name="ui_work_shift",
    description="Run a Life-Sim Work Shift (fast_skip with zero tokens or play to travel & dispatch interactive shift) from the HUD.",
    meta=APP_ONLY_META,
)
def ui_work_shift(
    scenario: str,
    job_id: str,
    mode: str = "fast_skip",
    friction_roll: bool = False,
) -> CallToolResult:
    from .sim.config import is_subtoggle_enabled
    from .sim.economy import get_economy_state, work_shift

    res = work_shift(
        scenario=scenario,
        job_id=job_id,
        mode=mode,
        friction_roll=friction_roll,
    )
    sdir = _scenario_dir(scenario)
    state = _read_yaml(sdir / "state.yaml")
    economy = get_economy_state(scenario)
    payload: dict[str, Any] = {
        **res,
        "state": state,
        "economy": economy,
    }
    if is_subtoggle_enabled(sdir, "needs"):
        from .sim.needs import get_needs

        payload["needs"] = get_needs(scenario)
    if is_subtoggle_enabled(sdir, "phone"):
        from .sim.phone import build_phone_dashboard

        payload["phone"] = build_phone_dashboard(
            sdir,
            sdir.name,
            _vault(),
            gm_reveal=False,
            economy_state=economy,
            state=state,
        )
    return CallToolResult(
        content=[TextContent(type="text", text="ok")],
        structured_content=payload,
    )


# --- Life-Sim Phone Feed (#10) ---
@mcp.tool(
    name="ui_post_pc_update",
    description="Post a PC social feed update from the Phone Drawer with zero model tokens.",
    meta=APP_ONLY_META,
)
def ui_post_pc_update(
    scenario: str,
    body: str,
    location_id: str | None = None,
    gm_reveal: bool = False,
) -> CallToolResult:
    from .sim.phone import build_phone_dashboard
    from .sim.phone_feed import post_pc_update

    res = post_pc_update(scenario=scenario, body=body, location_id=location_id)
    root = _vault()
    sdir = _scenario_dir(scenario)
    phone = build_phone_dashboard(
        sdir,
        sdir.name,
        root,
        gm_reveal=bool(gm_reveal),
    )
    payload: dict[str, Any] = {
        **res,
        "phone": phone,
    }
    return CallToolResult(
        content=[TextContent(type="text", text="ok")],
        structured_content=payload,
    )


@mcp.tool(
    name="ui_mark_feed_seen",
    description="Mark all current Life-Sim social feed posts as seen from the Phone Drawer with zero model tokens.",
    meta=APP_ONLY_META,
)
def ui_mark_feed_seen(
    scenario: str,
    gm_reveal: bool = False,
) -> CallToolResult:
    from .sim.phone import build_phone_dashboard
    from .sim.phone_feed import mark_feed_seen

    root = _vault()
    sdir = _scenario_dir(scenario)
    res = mark_feed_seen(sdir)
    phone = build_phone_dashboard(
        sdir,
        sdir.name,
        root,
        gm_reveal=bool(gm_reveal),
    )
    payload: dict[str, Any] = {
        **res,
        "phone": phone,
    }
    return CallToolResult(
        content=[TextContent(type="text", text="ok")],
        structured_content=payload,
    )


@mcp.tool(
    name="ui_get_map_image",
    description="Fetch the optional Life-Sim city overworld map or per-venue local floorplan image as a base64 data URI.",
    meta=APP_ONLY_META,
)
def ui_get_map_image(scenario: str, venue_id: str | None = None) -> CallToolResult:
    from .sim.config import is_subtoggle_enabled
    from .sim.world_map import load_world_map

    sdir = _scenario_dir(scenario)
    if not is_subtoggle_enabled(sdir, "map"):
        return CallToolResult(
            content=[TextContent(type="text", text="disabled")],
            structured_content={"ok": True, "available": False, "enabled": False},
        )
    map_data = load_world_map(sdir)

    resolved_venue_id: str | None = None
    if venue_id is not None and str(venue_id).strip():
        vid_raw = str(venue_id).strip()
        if "/" in vid_raw or "\\" in vid_raw or ".." in vid_raw or "\x00" in vid_raw:
            return CallToolResult(
                content=[TextContent(type="text", text="invalid")],
                structured_content={
                    "ok": True,
                    "available": False,
                    "enabled": True,
                    "venue_id": vid_raw,
                },
            )
        try:
            vid_slug = _slugify(vid_raw)
        except ValueError:
            vid_slug = ""
        target_venue = next(
            (
                loc
                for loc in (map_data.get("locations") or [])
                if loc.get("id") == vid_raw or (vid_slug and loc.get("id") == vid_slug)
            ),
            None,
        )
        if target_venue is None:
            return CallToolResult(
                content=[TextContent(type="text", text="none")],
                structured_content={
                    "ok": True,
                    "available": False,
                    "enabled": True,
                    "venue_id": vid_raw,
                },
            )
        resolved_venue_id = str(target_venue["id"])
        map_ref = target_venue.get("local_map_image")
        img_path = _find_venue_local_map_image(sdir, target_venue)
    else:
        map_ref = map_data.get("map_image")
        img_path = _find_world_map_image(sdir, map_ref)

    if img_path is None or not img_path.exists():
        none_payload: dict[str, Any] = {
            "ok": True,
            "available": False,
            "enabled": True,
            "map_image": map_ref,
        }
        if resolved_venue_id is not None:
            none_payload["venue_id"] = resolved_venue_id
        return CallToolResult(
            content=[TextContent(type="text", text="none")],
            structured_content=none_payload,
        )
    if img_path.suffix.lower() == ".svg":
        mime = "image/svg+xml"
    else:
        mime = mimetypes.guess_type(img_path.name)[0] or "image/png"
    raw = img_path.read_bytes()
    b64 = base64.b64encode(raw).decode("ascii")
    try:
        mtime = int(img_path.stat().st_mtime)
    except OSError:
        mtime = 0
    ok_payload: dict[str, Any] = {
        "ok": True,
        "available": True,
        "enabled": True,
        "file": img_path.relative_to(sdir).as_posix(),
        "name": img_path.name,
        "mtime": mtime,
        "data_uri": f"data:{mime};base64,{b64}",
    }
    if resolved_venue_id is not None:
        ok_payload["venue_id"] = resolved_venue_id
    return CallToolResult(
        content=[TextContent(type="text", text="ok")],
        structured_content=ok_payload,
    )


@mcp.tool(
    name="ui_update_map_pins",
    description="Persist dragged normalized (0..1) venue or room pin coordinates into sim/map.yaml with zero model tokens.",
    meta=APP_ONLY_META,
)
def ui_update_map_pins(
    scenario: str,
    venue_pins: dict[str, Any] | None = None,
    venue_id: str | None = None,
    room_pins: dict[str, Any] | None = None,
    gm_reveal: bool = False,
) -> CallToolResult:
    from .sim.world_map import update_map_pins

    root = _vault()
    sdir = _scenario_dir(scenario, str(root))
    res = update_map_pins(
        sdir,
        venue_pins=venue_pins,
        venue_id=venue_id,
        room_pins=room_pins,
    )
    sim_payload = _build_sim_payload(sdir, sdir.name, root, gm_reveal=bool(gm_reveal))
    return CallToolResult(
        content=[TextContent(type="text", text="saved")],
        structured_content={
            "ok": True,
            "scenario": sdir.name,
            "updated_venues": res["updated_venues"],
            "venue_id": res["venue_id"],
            "updated_rooms": res["updated_rooms"],
            "sim": sim_payload,
        },
    )


@mcp.tool(
    name="ui_quick_add_map_entry",
    description="Quick-add a new venue (when venue_id is omitted) or room inside a venue (when venue_id is set) at a clicked (x, y) map spot with zero model tokens.",
    meta=APP_ONLY_META,
)
def ui_quick_add_map_entry(
    scenario: str,
    name: str,
    district: str | None = None,
    venue_id: str | None = None,
    pin_x: float | None = None,
    pin_y: float | None = None,
    open_hours: str | None = None,
    description: str | None = None,
    gm_reveal: bool = False,
) -> CallToolResult:
    from .sim.world_map import _normalize_pin, _require_map_enabled, load_world_map, upsert_location

    root = _vault()
    sdir = _scenario_dir(scenario, str(root))
    _require_map_enabled(sdir)

    clean_name = str(name or "").strip()
    if not clean_name:
        raise ValueError("name must not be empty.")

    pin_obj: dict[str, float] | None = None
    if pin_x is not None or pin_y is not None:
        if pin_x is None or pin_y is None:
            raise ValueError("Both pin_x and pin_y must be provided together.")
        norm = _normalize_pin({"x": pin_x, "y": pin_y})
        if norm is not None:
            pin_obj = {"x": round(norm["x"], 4), "y": round(norm["y"], 4)}

    vid_clean = str(venue_id or "").strip() if venue_id is not None else ""
    if not vid_clean:
        res = upsert_location(
            scenario=scenario,
            name=clean_name,
            district=(str(district).strip() if district is not None else "") or "General",
            description=str(description or "").strip(),
            open_hours=open_hours if (open_hours is not None and str(open_hours).strip()) else "24/7",
            pin=pin_obj,
            vault_path=str(root),
        )
        sim_payload = _build_sim_payload(sdir, sdir.name, root, gm_reveal=bool(gm_reveal))
        return CallToolResult(
            content=[TextContent(type="text", text="added")],
            structured_content={
                "ok": True,
                "kind": "venue",
                "scenario": sdir.name,
                "location": res["location"],
                "sim": sim_payload,
            },
        )

    map_data = load_world_map(sdir)
    try:
        vid_slug = _slugify(vid_clean)
    except ValueError:
        vid_slug = ""
    target_venue = next(
        (
            loc
            for loc in (map_data.get("locations") or [])
            if loc.get("id") == vid_clean or (vid_slug and loc.get("id") == vid_slug)
        ),
        None,
    )
    if target_venue is None:
        raise ValueError(f"Unknown venue_id: {venue_id!r}")

    rid = _slugify(clean_name)
    room_entry: dict[str, Any] = {
        "id": rid,
        "name": clean_name,
        "description": str(description or "").strip(),
        "pin": pin_obj,
    }
    if open_hours is not None and str(open_hours).strip():
        room_entry["open_hours"] = open_hours

    res = upsert_location(
        scenario=scenario,
        location_id=str(target_venue["id"]),
        rooms=[room_entry],
        merge_rooms=True,
        vault_path=str(root),
    )
    added_room = next(
        (r for r in (res["location"].get("rooms") or []) if r["id"] == rid),
        None,
    )
    sim_payload = _build_sim_payload(sdir, sdir.name, root, gm_reveal=bool(gm_reveal))
    return CallToolResult(
        content=[TextContent(type="text", text="added")],
        structured_content={
            "ok": True,
            "kind": "room",
            "scenario": sdir.name,
            "venue_id": str(target_venue["id"]),
            "room": added_room,
            "location": res["location"],
            "sim": sim_payload,
        },
    )


@mcp.tool(
    name="ui_travel_to",
    description="Run deterministic Life-Sim travel from the HUD Map tab, sync present_cast on arrival, and return refreshed HUD state + Narrator arrival dispatch.",
    meta=APP_ONLY_META,
)
def ui_travel_to(
    scenario: str,
    destination: str,
    room: str | None = None,
    force: bool = False,
    gm_reveal: bool = False,
) -> CallToolResult:
    from .sim.config import is_subtoggle_enabled
    from .sim.world_map import travel_to

    res = travel_to(
        scenario=scenario,
        destination=destination,
        room=room,
        force=force,
    )
    if not res.get("ok"):
        return CallToolResult(
            content=[TextContent(type="text", text=str(res.get("status") or "closed"))],
            structured_content=dict(res),
        )

    root = _vault()
    sdir = _scenario_dir(scenario)
    state_path = sdir / "state.yaml"
    state = _read_yaml(state_path)

    sched_active = is_subtoggle_enabled(sdir, "schedules")
    here_now: list[dict[str, Any]] = []
    present_cast_synced = False
    if sched_active:
        from .sim.schedules import evaluate_presence_snapshot

        presence_snap = evaluate_presence_snapshot(sdir, gm_reveal=bool(gm_reveal), state=state)
        here_now = list(presence_snap.get("here_now") or [])
        pc_room_id = presence_snap.get("pc_room_id")
        if pc_room_id:
            synced_slugs = [
                n["slug"]
                for n in here_now
                if n.get("same_room") or not n.get("room_id")
            ]
        else:
            synced_slugs = [n["slug"] for n in here_now]
        state["present_cast"] = synced_slugs
        _write_yaml(state_path, state)
        present_cast_synced = True

    sim_payload = _build_sim_payload(sdir, sdir.name, root, gm_reveal=bool(gm_reveal))
    needs_payload = None
    if is_subtoggle_enabled(sdir, "needs"):
        from .sim.needs import get_needs

        needs_payload = get_needs(scenario)

    cur_loc = str(state.get("location") or res.get("location") or "")
    backdrop_info = _build_backdrop_info(
        sdir,
        cur_loc,
        preferred_slug=res.get("backdrop_slug"),
    )
    dispatch_prompt = _build_travel_dispatch_prompt(
        slug=sdir.name,
        travel_res=res,
        here_now=here_now,
        schedules_active=sched_active,
    )

    out: dict[str, Any] = {
        **res,
        "state": state,
        "sim": sim_payload,
        "backdrop_info": backdrop_info,
        "present_cast_synced": present_cast_synced,
        "dispatch_prompt": dispatch_prompt,
    }
    if needs_payload is not None:
        out["needs"] = needs_payload
    return CallToolResult(
        content=[TextContent(type="text", text="arrived")],
        structured_content=out,
    )


# --- Life-Sim Phone Texts HUD Tools (#9) ---


@mcp.tool(
    name="ui_send_text",
    description="Send an off-screen SMS text from the Phone Messages tab, returning refreshed phone state and a lightweight tavern-texter dispatch prompt.",
    meta=APP_ONLY_META,
)
def ui_send_text(
    scenario: str,
    npc_slug: str,
    body: str,
    gm_reveal: bool = False,
) -> CallToolResult:
    from .sim.phone import build_phone_dashboard
    from .sim.phone_texts import send_text

    res = send_text(scenario=scenario, npc_slug=npc_slug, body=body)
    root = _vault()
    sdir = _scenario_dir(scenario)
    phone = build_phone_dashboard(
        sdir,
        sdir.name,
        root,
        gm_reveal=bool(gm_reveal),
    )

    norm_slug = str(res.get("npc_slug") or npc_slug)
    npc_name = str(res.get("npc_name") or norm_slug)
    snippet = " ".join(str(body or "").strip().split())
    if len(snippet) > 180:
        snippet = snippet[:177].rstrip() + "..."
    safe_snippet = snippet.replace('"', "'")
    dispatch_prompt = (
        f'[HUD] [TEXT_REPLY:{sdir.name}:{norm_slug}] Player texted {npc_name}: '
        f'"{safe_snippet}" — invoke tavern-texter (Model="flash") for a quick '
        f'in-character reply via append_npc_text without touching tavern-narrator.'
    )

    return CallToolResult(
        content=[TextContent(type="text", text="sent")],
        structured_content={
            **res,
            "phone": phone,
            "dispatch_prompt": dispatch_prompt,
        },
    )


@mcp.tool(
    name="ui_mark_text_read",
    description="Mark all unread NPC messages in a Phone text thread as read (0 model tokens) and return refreshed phone state.",
    meta=APP_ONLY_META,
)
def ui_mark_text_read(
    scenario: str,
    npc_slug: str,
    gm_reveal: bool = False,
) -> CallToolResult:
    from .sim.phone import build_phone_dashboard
    from .sim.phone_texts import mark_thread_read

    root = _vault()
    sdir = _scenario_dir(scenario)
    res = mark_thread_read(sdir, npc_slug)
    phone = build_phone_dashboard(
        sdir,
        sdir.name,
        root,
        gm_reveal=bool(gm_reveal),
    )
    return CallToolResult(
        content=[TextContent(type="text", text="ok")],
        structured_content={
            **res,
            "phone": phone,
        },
    )


# ---------------------------------------------------------------------------
# 8. MCP App UI Resource (single-file HTML with inlined @modelcontextprotocol/ext-apps)
# ---------------------------------------------------------------------------

def _build_bundled_html() -> str:
    html_path = Path(os.environ.get("TAVERN_APP_HTML") or (PLUGIN_ROOT / "ui" / "app.html"))
    sdk_path = PLUGIN_ROOT / "ui" / "app-with-deps.js"
    html = html_path.read_text(encoding="utf-8")
    sdk = sdk_path.read_text(encoding="utf-8")
    idx = sdk.rfind("export{")
    if idx == -1:
        raise RuntimeError("Could not locate export statement in app-with-deps.js")
    export_body = sdk[idx + len("export{") :].strip()
    if export_body.endswith(";"):
        export_body = export_body[:-1]
    if export_body.endswith("}"):
        export_body = export_body[:-1]
    mappings = []
    for part in export_body.split(","):
        part = part.strip()
        if " as " in part:
            local_name, exp_name = part.split(" as ", 1)
            mappings.append(f"{exp_name.strip()}:{local_name.strip()}")
        elif part:
            mappings.append(f"{part}:{part}")
    sdk_inlined = sdk[:idx] + "\nwindow.__MCP_APPS__ = {" + ",".join(mappings) + "};\n"
    return html.replace("/*__MCP_EXT_APPS_SDK__*/", sdk_inlined, 1)




@mcp.resource(
    APP_URI,
    name="Tavern-Lite HUD",
    description="Interactive Roleplay & Solo-RPG Side Pane HUD for Tavern-Lite.",
    mime_type="text/html;profile=mcp-app",
    meta={"ui": {"prefersBorder": False}},
)
def tavern_app_html() -> str:
    return _build_bundled_html()


