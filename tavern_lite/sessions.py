from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from .core import (
    _active_session_path,
    _append_roll_log,
    _clear_warm_pending,
    _format_world_stamp,
    _git_commit_quiet,
    _hash_obj,
    _load_warm_cursor,
    _load_warm_pending,
    _parse_session_turns,
    _partition_calendar_events,
    _read_roll_log,
    _read_yaml,
    _relative_day_label,
    _save_warm_cursor,
    _save_warm_pending,
    _scenario_dir,
    _slugify,
    _split_frontmatter,
    _strip_gm_secrets,
    _sync_fts_index,
    _vault,
    _world_sync_snapshot,
    _write_yaml,
    load_scenario_oracle_context,
    mcp,
    resolve_oracle_config,
    resolve_scenario_features,
)
from .craft import load_style_text, resolve_active_craft
from .lorebook import _load_lore_entries, _scan_triggers_internal, update_npc_state
from .oracles import scene_check, summarize_active_elements_for_narrator
from .rpg import _list_sheets_internal, _load_ruleset
from .world import update_world_state


def _resolve_clerk_interval(sdir: Path, scenario_fm: dict[str, Any] | None = None) -> int:
    fm = scenario_fm
    if fm is None:
        scen_md = sdir / "scenario.md"
        fm, _ = _split_frontmatter(scen_md.read_text(encoding="utf-8")) if scen_md.exists() else ({}, "")
    raw = fm.get("clerk_interval")
    if raw is None:
        return 5
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return 5


def _is_clerk_due(turns_count: int, interval: int) -> bool:
    return interval > 0 and turns_count >= interval

@mcp.tool()
def create_session(
    scenario: str,
    title: str = "Untitled Session",
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Create the next numbered session transcript file (sessions/session-NN.md) and mark it active."""
    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)
    sessions_dir = sdir / "sessions"
    sessions_dir.mkdir(parents=True, exist_ok=True)

    existing_nums = []
    for p in sessions_dir.glob("session-*.md"):
        m = re.match(r"session-(\d+)\.md$", p.name)
        if m:
            existing_nums.append(int(m.group(1)))
    next_num = (max(existing_nums) + 1) if existing_nums else 1
    filename = f"session-{next_num:02d}.md"
    path = sessions_dir / filename

    state = _read_yaml(sdir / "state.yaml")
    header = (
        f"# Session {next_num:02d} — {title}\n\n"
        f"**In-World Start:** {state.get('date', 'TBD')} ({state.get('day_of_week', '')}), "
        f"{state.get('time', '')} · {state.get('weather', '')}  \n"
        f"**Location:** {state.get('location', 'TBD')}\n\n"
        "---\n\n"
    )
    path.write_text(header, encoding="utf-8")

    state["active_session"] = f"sessions/{filename}"
    state["scene_start_turn"] = 1
    state["scene_anchor"] = []
    state["scene_digests"] = []
    state.pop("pending_scene_check", None)
    state.pop("scene_cast_phases", None)

    features, _, oracle_cfg = load_scenario_oracle_context(sdir)
    opening_scene_check_public: dict[str, Any] | None = None
    if "oracles" in features and oracle_cfg["auto_scene_check"]:
        eff_cf = max(1, min(9, int(state.get("chaos_factor") or 5))) if oracle_cfg["use_chaos_factor"] else 5
        blind = bool(oracle_cfg["blind_scene_checks"])
        sc_res = scene_check(
            chaos_factor=eff_cf,
            auto_chain=oracle_cfg["auto_chain_events"],
            log_roll=not blind,
            scenario=sdir.name,
            vault_path=vault_path,
        )
        pending = dict(sc_res)
        pending["blind"] = blind
        pending["for_scene"] = 1
        state["pending_scene_check"] = pending
        opening_scene_check_public = (
            {"blind": True, "for_scene": 1, "note": "Rolled behind the GM screen; revealed on Turn 1."}
            if blind
            else pending
        )

    _write_yaml(sdir / "state.yaml", state)
    commit_status = _git_commit_quiet(root, f"[{sdir.name}] Start {filename}")
    out: dict[str, Any] = {
        "scenario": sdir.name,
        "session_number": next_num,
        "rel_path": f"sessions/{filename}",
        "abs_path": str(path),
        "git": commit_status,
    }
    if opening_scene_check_public is not None:
        out["opening_scene_check"] = opening_scene_check_public
    return out


@mcp.tool()
def append_session_turn(
    scenario: str,
    role: str,
    content: str,
    session_file: str | None = None,
    git_commit: bool = True,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Append a Player, Narrator, or Opening turn to the active session transcript and optionally git-commit."""
    valid_roles = {"Player", "Narrator", "Opening", "System"}
    role_norm = role.strip().capitalize()
    if role_norm not in valid_roles:
        raise ValueError(f"role must be one of {sorted(valid_roles)}")

    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)
    spath = _active_session_path(sdir, session_file)
    if not spath:
        raise ValueError("No active session found. Call create_session first.")

    existing = spath.read_text(encoding="utf-8")
    _, turns = _parse_session_turns(existing)
    turn_num = len(turns) + 1

    state = _read_yaml(sdir / "state.yaml")
    rel_sess = spath.relative_to(sdir).as_posix()
    if session_file and state.get("active_session") != rel_sess:
        state["active_session"] = rel_sess
        _write_yaml(sdir / "state.yaml", state)
    stamp_text = _format_world_stamp(state)
    stamp = f" ({stamp_text})" if stamp_text else ""

    block = f"\n### {role_norm} · Turn {turn_num}{stamp}\n\n{content.strip()}\n"
    new_text = existing.rstrip() + "\n" + block
    spath.write_text(new_text, encoding="utf-8")
    line_count = len(new_text.splitlines())

    _sync_fts_index(root).close()
    commit_status = (
        _git_commit_quiet(root, f"[{sdir.name}] {spath.stem} Turn {turn_num} ({role_norm})")
        if git_commit
        else "skipped"
    )
    return {
        "session": spath.relative_to(sdir).as_posix(),
        "abs_path": str(spath),
        "turn_number": turn_num,
        "line_count": line_count,
        "role": role_norm,
        "git": commit_status,
    }


@mcp.tool()
def commit_narrator_turn(
    scenario: str,
    content: str,
    role: str = "Narrator",
    session_file: str | None = None,
    world_updates: dict[str, Any] | None = None,
    npc_updates: list[dict[str, Any]] | None = None,
    git_commit: bool = True,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """
    Atomic single-call turn commit: optionally updates world state (so the turn stamp uses
    the new clock), appends the Narrator/Opening prose turn, updates any touched NPC cards,
    and performs a single quiet git commit.
    """
    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)

    updated_state = None
    if world_updates:
        allowed_world = {
            "date", "day_of_week", "time", "weather", "location", "present_cast",
            "chaos_factor", "tick_clock", "remove_clock", "add_upcoming_event",
            "remove_upcoming_event", "set_scene_anchor", "add_scene_anchor",
            "remove_scene_anchor", "clear_scene_anchor", "scene_start_turn",
        }
        w_kwargs = {k: v for k, v in world_updates.items() if k in allowed_world and v is not None}
        if w_kwargs:
            updated_state = update_world_state(scenario=scenario, vault_path=vault_path, **w_kwargs)

    turn_res = append_session_turn(
        scenario=scenario,
        role=role,
        content=content,
        session_file=session_file,
        git_commit=False,
        vault_path=vault_path,
    )

    updated_npcs: list[str] = []
    if npc_updates:
        for item in npc_updates:
            slug = item.get("slug")
            if not slug:
                continue
            update_npc_state(
                scenario=scenario,
                slug=str(slug),
                mood=item.get("mood"),
                location=item.get("location"),
                relationship_to_pc=item.get("relationship_to_pc"),
                current_focus=item.get("current_focus"),
                add_knowledge=item.get("add_knowledge"),
                add_gm_secret=item.get("add_gm_secret"),
                vault_path=vault_path,
            )
            updated_npcs.append(str(slug))

    state_now = updated_state or _read_yaml(sdir / "state.yaml")
    revealed_scene_check: dict[str, Any] | None = None
    if isinstance(state_now.get("pending_scene_check"), dict):
        pending_sc = dict(state_now.pop("pending_scene_check"))
        _write_yaml(sdir / "state.yaml", state_now)
        if pending_sc.get("blind"):
            pending_sc["revealed_after_turn"] = turn_res["turn_number"]
            _append_roll_log(sdir, pending_sc)
            revealed_scene_check = pending_sc

    spath_now = Path(turn_res["abs_path"])
    cursor_now = _sync_cursor_after_write(sdir, spath_now, state_now, increment_clerk=True)
    turns_since_clerk = int(cursor_now.get("turns_since_clerk") or 0)
    clerk_iv = _resolve_clerk_interval(sdir)
    commit_status = (
        _git_commit_quiet(
            root,
            f"[{sdir.name}] {Path(turn_res['session']).stem} Turn {turn_res['turn_number']} ({turn_res['role']})",
        )
        if git_commit
        else "skipped"
    )
    out_commit: dict[str, Any] = {
        "session": turn_res["session"],
        "abs_path": turn_res["abs_path"],
        "turn_number": turn_res["turn_number"],
        "line_count": turn_res["line_count"],
        "role": turn_res["role"],
        "clock": _format_world_stamp(state_now),
        "location": state_now.get("location", ""),
        "weather": state_now.get("weather", ""),
        "updated_npcs": updated_npcs,
        "turns_since_clerk": turns_since_clerk,
        "clerk_interval": clerk_iv,
        "clerk_due": _is_clerk_due(turns_since_clerk, clerk_iv),
        "git": commit_status,
        "next_action": "STOP. Do NOT call send_message. If you already sent metadata in parallel, output 'Done.'; otherwise output compact plain-text metadata (Turn / Clock / State, plus ClerkDue: yes if clerk_due is true) and end your turn immediately.",
    }
    if revealed_scene_check is not None:
        out_commit["revealed_scene_check"] = revealed_scene_check
    return out_commit


@mcp.tool()
def pop_last_narrator_turn(
    scenario: str,
    session_file: str | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Archive the latest Narrator turn to sessions/_swipes/ and remove it from the session doc so /swipe can regenerate."""
    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)
    spath = _active_session_path(sdir, session_file)
    if not spath:
        raise ValueError("No active session found.")

    text = spath.read_text(encoding="utf-8")
    _, turns = _parse_session_turns(text)
    if not turns:
        raise ValueError("Session has no turns to swipe.")

    last = turns[-1]
    if last["role"] not in ("Narrator", "Opening"):
        raise ValueError(f"Last turn is {last['role']!r}, not Narrator/Opening. Nothing popped.")

    swipes_dir = sdir / "sessions" / "_swipes"
    swipes_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    archive_path = swipes_dir / f"{spath.stem}-turn-{last['index']:02d}-{ts}.md"
    archive_path.write_text(f"{last['heading']}\n\n{last['content']}\n", encoding="utf-8")

    new_text = text[: last["start"]].rstrip() + "\n"
    spath.write_text(new_text, encoding="utf-8")

    # Rewind warm cursor so the next warm swipe / read_warm_turn re-reads the trailing
    # Player turn (picking up any inline edits the user made before swiping).
    remaining = turns[:-1]
    cursor = _load_warm_cursor(sdir)
    if cursor and cursor.get("session") == spath.name:
        if remaining and str(remaining[-1].get("role", "")).lower() == "player":
            cursor["last_turn_index"] = max(0, int(remaining[-1]["index"]) - 1)
        elif remaining:
            cursor["last_turn_index"] = int(remaining[-1]["index"])
        else:
            cursor["last_turn_index"] = 0
        prev_narr = next(
            (t for t in reversed(remaining) if str(t.get("role", "")).lower() in ("narrator", "opening")),
            None,
        )
        cursor["last_narrator_turn"] = (
            {"index": prev_narr["index"], "hash": _hash_obj(prev_narr["content"])}
            if prev_narr
            else None
        )
        cursor["turns_since_clerk"] = max(0, int(cursor.get("turns_since_clerk") or 0) - 1)
        cursor["swipe_pending"] = True
        _save_warm_cursor(sdir, cursor)
    _clear_warm_pending(sdir)

    commit_status = _git_commit_quiet(root, f"[{sdir.name}] Archive swipe for {spath.stem} Turn {last['index']}")
    return {
        "session": spath.relative_to(sdir).as_posix(),
        "archived_to": archive_path.relative_to(sdir).as_posix(),
        "removed_turn_index": last["index"],
        "removed_excerpt": last["content"][:220],
        "git": commit_status,
    }




def _extract_public_stub_lines(content: str, max_bullets: int = 2) -> str:
    """Extract 1-2 concise public appearance/overview lines for an offscreen NPC reference stub."""
    clean = _strip_gm_secrets(content or "").strip()
    if not clean:
        return ""
    lines = clean.splitlines()
    # Prefer Appearance & Presence / Observable Appearance section bullets
    in_app = False
    picked: list[str] = []
    for ln in lines:
        s = ln.strip()
        if s.startswith("## "):
            hdr = s[3:].strip().lower()
            if in_app:
                break
            if "appearance" in hdr or "overview" in hdr:
                in_app = True
            continue
        if in_app and s.startswith("- "):
            picked.append(s)
            if len(picked) >= max_bullets:
                break
    if not picked:
        for ln in lines:
            s = ln.strip()
            if s and not s.startswith("#"):
                picked.append(s)
                if len(picked) >= max_bullets:
                    break
    return "\n".join(picked)


def _format_triggered_lore_item(
    item: dict[str, Any],
    present_slugs: set[str],
    allow_non_cast_secrets: bool = True,
) -> tuple[dict[str, Any], str, dict[str, str] | None]:
    """
    Format a triggered lorebook item with Presence-vs-Mention separation for cast cards:
    - Present cast / PC / always_include -> full card (cursor key: rel_path) + optional voice_signature
    - Offscreen mentioned NPC -> compact public stub (cursor key: rel_path#stub) without GM secrets/voice/live location
    - Lore / Threads / Chronicles -> unchanged full entry
    """
    rp = item["rel_path"]
    fm_raw = item.get("frontmatter") or {}
    cat = item.get("category") or ""
    matched_by = item.get("matched_by") or []

    if cat == "cast":
        c_type = str(fm_raw.get("type") or "npc").lower()
        slug_norm = _slugify(item.get("slug") or Path(rp).stem)
        is_present = (
            c_type == "pc"
            or bool(fm_raw.get("always_include"))
            or slug_norm in present_slugs
            or "present_in_scene" in matched_by
        )
        if not is_present:
            fm_stub = {
                k: fm_raw[k]
                for k in ("age", "role", "relationship_to_pc", "typical_orbit", "status")
                if fm_raw.get(k) not in (None, "", [])
            }
            public_body = _strip_gm_secrets(item.get("content") or "").strip()
            note = "(Offscreen character — full public canon reference only; do not teleport them into the scene unless narrative events bring them in. Upgrades automatically with GM secrets and voice signature if they enter.)"
            stub_body = f"{public_body}\n\n{note}".strip() if public_body else note
            return (
                {
                    "rel_path": rp,
                    "name": item["name"],
                    "card_mode": "public_stub",
                    "matched_by": matched_by,
                    "meta": fm_stub,
                    "content": stub_body,
                },
                f"{rp}#stub",
                None,
            )

        fm_lean = {
            k: fm_raw[k]
            for k in ("age", "role", "mood", "location", "relationship_to_pc", "status")
            if fm_raw.get(k) not in (None, "", [])
        }
        voice_entry = None
        vsig = str(fm_raw.get("voice_signature") or "").strip()
        if vsig and c_type != "pc":
            voice_entry = {"slug": slug_norm, "name": item["name"], "voice_signature": vsig}
        return (
            {
                "rel_path": rp,
                "name": item["name"],
                "card_mode": "full",
                "matched_by": matched_by,
                "meta": fm_lean,
                "content": item["content"],
            },
            rp,
            voice_entry,
        )

    fm_lean = {
        k: fm_raw[k]
        for k in ("role", "mood", "location", "relationship_to_pc", "status")
        if fm_raw.get(k) not in (None, "", [])
    }
    body = item["content"] if allow_non_cast_secrets else _strip_gm_secrets(item["content"])
    return (
        {
            "rel_path": rp,
            "name": item["name"],
            "matched_by": matched_by,
            "meta": fm_lean,
            "content": body,
        },
        rp,
        None,
    )


def _build_offscreen_cast_orbits(sdir: Path, present_slugs: set[str]) -> dict[str, Any] | None:
    """
    Build a lightweight, non-omniscient list of active offscreen NPCs and their timeless broad orbits
    (never live locations, moods, or return ETAs) so the Narrator can gauge organic overlap risk
    without leaking whereabouts or forcing countdown tension.
    """
    entries = _load_lore_entries(sdir)
    orbits: list[dict[str, str]] = []
    for e in entries:
        if e.get("category") != "cast":
            continue
        if e.get("status") in ("archived", "closed", "resolved", "inactive"):
            continue
        fm = e.get("frontmatter") or {}
        if str(fm.get("type") or "npc").lower() == "pc":
            continue
        slug_norm = _slugify(e.get("slug") or "")
        if slug_norm in present_slugs:
            continue
        row: dict[str, str] = {"slug": slug_norm, "name": e["name"]}
        orb = str(fm.get("typical_orbit") or "").strip()
        if orb:
            row["typical_orbit"] = orb
        orbits.append(row)
    if not orbits:
        return None
    return {
        "note": (
            "Broad timeless routines only (no live locations or return ETAs). Present NPCs know only "
            "habits or what they were told; roll fate_check if a scene organically crosses an offscreen "
            "orbit rather than creating countdown tension."
        ),
        "cast": orbits,
    }


def _build_lifesim_turn_context(sdir: Path, state: dict[str, Any]) -> dict[str, Any] | None:
    """Build a concise read-only Life-Sim location & `here_now` snapshot for Narrator turns.

    Called ONLY when `"lifesim" in features`. Uses lazy `.sim.*` imports so
    `TAVERN_HOOK_FAST_IMPORT=1` stays isolated and never creates `sim/` files.
    """
    from .sim.config import is_subtoggle_enabled

    map_on = is_subtoggle_enabled(sdir, "map")
    sched_on = is_subtoggle_enabled(sdir, "schedules")
    if not map_on and not sched_on:
        return None

    ctx: dict[str, Any] = {}
    map_data: dict[str, Any] | None = None

    if map_on:
        from .sim.world_map import (
            _resolve_current_position,
            is_venue_open,
            load_world_map,
            sim_map_path,
        )

        if sim_map_path(sdir).exists():
            map_data = load_world_map(sdir)
            cur_venue, cur_room = _resolve_current_position(map_data, state)
            if cur_venue is not None:
                cur_time = state.get("time") or "09:00"
                cur_day = state.get("day_of_week")
                open_target = (
                    cur_room
                    if (cur_room is not None and cur_room.get("open_hours") is not None)
                    else cur_venue
                )
                loc_info: dict[str, Any] = {
                    "location_id": cur_venue["id"],
                    "venue": cur_venue["name"],
                    "is_open": is_venue_open(open_target, cur_time, cur_day),
                }
                if cur_venue.get("district"):
                    loc_info["district"] = cur_venue["district"]
                if cur_room is not None:
                    loc_info["room_id"] = cur_room["id"]
                    loc_info["room"] = cur_room["name"]
                ctx["location"] = loc_info
        elif state.get("location_id") or state.get("room_id") or state.get("room"):
            loc_info = {}
            if state.get("location_id"):
                loc_info["location_id"] = state["location_id"]
            if state.get("location"):
                loc_info["venue"] = state["location"]
            if state.get("room_id"):
                loc_info["room_id"] = state["room_id"]
            if state.get("room"):
                loc_info["room"] = state["room"]
            if loc_info:
                ctx["location"] = loc_info

    if sched_on:
        from .sim.schedules import evaluate_presence_snapshot

        snap = evaluate_presence_snapshot(
            sdir,
            gm_reveal=False,
            state=state,
            map_data=map_data,
        )
        here_now = snap.get("here_now") or []
        if here_now:
            ctx["here_now"] = [
                {
                    k: v
                    for k, v in {
                        "slug": n["slug"],
                        "name": n["name"],
                        "room": n.get("room"),
                        "same_room": bool(n.get("same_room")),
                        "activity": n.get("activity") or None,
                    }.items()
                    if v is not None
                }
                for n in here_now
            ]
        elif "location" in ctx and int(snap.get("total_active_npcs") or 0) > 0:
            ctx["here_now"] = []

    return ctx or None


@mcp.tool()
def prepare_turn_packet(
    scenario: str,
    session_file: str | None = None,
    recent_turns: int | None = None,
    extra_trigger_text: str = "",
    include_gm_secrets: bool = True,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """
    Compile a complete SillyTavern-style context packet for the fresh-context Narrator subagent:
    style preset, active craft modules, scenario premise, compact ruleset & sheets, living world state,
    rolling story_so_far + scene_digests + scene_anchor, triggered cast/lore/threads/chronicles,
    current-scene recent transcript, active GM notes, and pinned Author's Note.
    """
    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)

    scenario_raw = (sdir / "scenario.md").read_text(encoding="utf-8") if (sdir / "scenario.md").exists() else ""
    scenario_fm, scenario_body = _split_frontmatter(scenario_raw)
    features = set(resolve_scenario_features(scenario_fm))

    style_name = str(scenario_fm.get("style") or "slice-of-life-default")
    style_text = load_style_text(root, style_name)

    craft_modules: list[dict[str, Any]] = []
    recall_tags: list[str] = []
    if "craft" in features:
        craft_res = resolve_active_craft(root, scenario_fm)
        craft_modules = [
            {"id": m["id"], "name": m["name"], "tag": f"<{m['tag']}>", "content": m["content"]}
            for m in craft_res["active_modules"]
        ]
        recall_tags = craft_res["recall_tags"]

    compact_ruleset = None
    sheets: list[dict[str, Any]] = []
    if "rpg" in features:
        rs_name = str(scenario_fm.get("ruleset") or "slice-of-life-lite")
        full_ruleset = _load_ruleset(root, rs_name, sdir=sdir)
        compact_ruleset = {
            "name": full_ruleset.get("name", rs_name),
            "display_name": full_ruleset.get("display_name", rs_name),
            "dice_formula": full_ruleset.get("dice_formula", "2d6"),
        }
        if full_ruleset.get("tiers"):
            compact_ruleset["tiers"] = full_ruleset["tiers"]
        sheets = _list_sheets_internal(sdir)

    state = _read_yaml(sdir / "state.yaml")
    authors_note = (sdir / "authors-note.md").read_text(encoding="utf-8") if (sdir / "authors-note.md").exists() else ""

    spath = _active_session_path(sdir, session_file)
    session_header = ""
    all_turns: list[dict[str, Any]] = []
    if spath and spath.exists():
        session_header, all_turns = _parse_session_turns(spath.read_text(encoding="utf-8"))

    effective_recent = max(1, int(recent_turns if recent_turns is not None else (scenario_fm.get("recent_turns") or 12)))
    scene_start_turn = max(1, int(state.get("scene_start_turn") or 1))
    active_scene_turns = [t for t in all_turns if t["index"] >= scene_start_turn]
    window = active_scene_turns[-effective_recent:] if active_scene_turns else []
    recent_transcript = "\n\n".join(f"{t['heading']}\n\n{t['content']}" for t in window)

    scene_anchor = list(state.get("scene_anchor") or [])
    scene_digests = list(state.get("scene_digests") or [])

    scan_corpus = "\n".join(
        [
            recent_transcript,
            "\n".join(str(a) for a in scene_anchor),
            str(state.get("location", "")),
            extra_trigger_text,
        ]
    )
    present_cast = [str(c) for c in (state.get("present_cast") or [])]
    present_slugs = {_slugify(c) for c in present_cast if c.strip()}
    triggered = _scan_triggers_internal(
        sdir,
        scan_corpus,
        include_gm_secrets=include_gm_secrets,
        include_always_on=True,
        force_names=present_cast,
    )

    gm_notes: list[dict[str, str]] = []
    if include_gm_secrets and (sdir / "gm-notes").exists():
        for p in sorted((sdir / "gm-notes").glob("*.md")):
            gm_notes.append({"file": p.name, "content": p.read_text(encoding="utf-8").strip()})

    story_so_far = None
    latest_chronicle = None
    chron_dir = sdir / "chronicle"
    if chron_dir.exists():
        ssf = chron_dir / "story-so-far.md"
        if ssf.exists():
            _, ssf_body = _split_frontmatter(ssf.read_text(encoding="utf-8"))
            story_so_far = ssf_body.strip()
        chronicles = sorted([p for p in chron_dir.glob("*.md") if p.name.lower() != "story-so-far.md"])
        if chronicles:
            cpath = chronicles[-1]
            cbody = cpath.read_text(encoding="utf-8").strip()
            latest_chronicle = {"file": cpath.name, "content": cbody if include_gm_secrets else _strip_gm_secrets(cbody)}

    # Keep triggered_lore lean: present cast get full cards, offscreen mentioned NPCs get public stubs
    lean_triggered = []
    loaded_lore_keys: set[str] = set()
    active_voices: list[dict[str, str]] = []
    for item in triggered:
        formatted, cursor_key, voice_entry = _format_triggered_lore_item(
            item,
            present_slugs=present_slugs,
            allow_non_cast_secrets=include_gm_secrets,
        )
        lean_triggered.append(formatted)
        loaded_lore_keys.add(cursor_key)
        if voice_entry:
            active_voices.append(voice_entry)

    offscreen_orbits = _build_offscreen_cast_orbits(sdir, present_slugs)

    # Keep world_state clean and scoped to enabled feature modules
    oracle_preset, oracle_cfg = resolve_oracle_config(scenario_fm)
    pending_scene_check = state.get("pending_scene_check") if "oracles" in features else None
    world_state_clean = {
        k: v
        for k, v in state.items()
        if k not in ("scene_digests", "scene_anchor", "pending_scene_check", "scene_cast_phases")
    }
    if "oracles" not in features or not oracle_cfg["use_chaos_factor"]:
        world_state_clean.pop("chaos_factor", None)
    if "continuity" in features or "rpg" in features:
        active_events, passed_events = _partition_calendar_events(
            list(world_state_clean.get("upcoming_events") or []),
            state.get("date"),
        )
        world_state_clean["upcoming_events"] = active_events
        if passed_events:
            world_state_clean["passed_calendar_events"] = passed_events
    else:
        world_state_clean.pop("clocks", None)
        world_state_clean.pop("upcoming_events", None)

    annotated_digests = []
    if "continuity" in features:
        for d in scene_digests:
            d_copy = dict(d)
            rel_age = _relative_day_label(d.get("date"), state.get("date"))
            if rel_age:
                d_copy["relative_age"] = rel_age
            if isinstance(d_copy.get("segments"), list) and d_copy["segments"]:
                ann_segs = []
                for seg in d_copy["segments"]:
                    if not isinstance(seg, dict):
                        continue
                    s_copy = dict(seg)
                    s_wit = [_slugify(str(w)) for w in (s_copy.get("witnesses") or []) if str(w).strip()]
                    if present_slugs and s_wit:
                        s_copy["witnessed_by_present_cast"] = [w for w in s_wit if w in present_slugs]
                    ann_segs.append(s_copy)
                d_copy["segments"] = ann_segs
            else:
                d_wit = [_slugify(str(w)) for w in (d_copy.get("witnesses") or []) if str(w).strip()]
                if present_slugs and d_wit:
                    d_copy["witnessed_by_present_cast"] = [w for w in d_wit if w in present_slugs]
            annotated_digests.append(d_copy)

    # Attention Half-Life ordering:
    # 1. Static scenario, optional RPG ruleset/sheets, continuity & lore early (prefix-cached, slow decay)
    # 2. Active scene transcript in the middle
    # 3. Volatile style preset, ordered craft modules (<omni> -> ... -> <bans> -> <prose>), and Author's Note LAST
    prev_cursor_for_meta = _load_warm_cursor(sdir)
    prev_turns_since_clerk = int(prev_cursor_for_meta.get("turns_since_clerk") or 0)
    clerk_iv = _resolve_clerk_interval(sdir, scenario_fm)
    packet: dict[str, Any] = {
        "scenario": sdir.name,
        "features": sorted(features),
        "session_rel_path": spath.relative_to(sdir).as_posix() if spath else None,
        "session_abs_path": str(spath) if spath else None,
        "total_turns_in_session": len(all_turns),
        "next_turn_number": len(all_turns) + 1,
        "turns_since_clerk": prev_turns_since_clerk,
        "clerk_interval": clerk_iv,
        "clerk_due_after_commit": _is_clerk_due(prev_turns_since_clerk + 1, clerk_iv),
        "scene_start_turn": scene_start_turn,
        "active_scene_turns": len(active_scene_turns),
        "included_recent_turns": len(window),
        "older_turns_omitted": max(0, len(all_turns) - len(window)),
        "scenario_md": scenario_body.strip() or scenario_raw.strip(),
    }
    if compact_ruleset is not None:
        packet["ruleset"] = compact_ruleset
        packet["character_sheets"] = sheets
    if "continuity" in features:
        if story_so_far:
            packet["story_so_far"] = story_so_far
        if latest_chronicle:
            packet["latest_chronicle"] = latest_chronicle
        if annotated_digests:
            packet["scene_digests"] = annotated_digests
    packet["world_state"] = world_state_clean
    if "lifesim" in features:
        # Lazy import inside the lifesim branch so TAVERN_HOOK_FAST_IMPORT=1 stays isolated
        # and non-lifesim scenarios incur zero overhead or output changes.
        from .sim.config import is_subtoggle_enabled

        if is_subtoggle_enabled(sdir, "needs"):
            from .sim.needs import format_low_need_cues

            low_cues = format_low_need_cues(sdir)
            if low_cues:
                packet["low_need_cues"] = low_cues

        sim_ctx = _build_lifesim_turn_context(sdir, state)
        if sim_ctx:
            packet["sim"] = sim_ctx
    if offscreen_orbits:
        packet["offscreen_cast_orbits"] = offscreen_orbits
    if "oracles" in features:
        active_elements = summarize_active_elements_for_narrator(root, sdir.name)
        packet["oracle_config"] = {"preset": oracle_preset, **oracle_cfg}
        if active_elements:
            packet["oracle_elements"] = active_elements
        if isinstance(pending_scene_check, dict):
            packet["pending_scene_check"] = pending_scene_check
    if scene_anchor:
        packet["scene_anchor"] = scene_anchor
    packet["triggered_lore"] = lean_triggered
    if gm_notes:
        packet["gm_notes"] = gm_notes
    packet["session_header"] = session_header
    packet["recent_transcript"] = recent_transcript
    packet["style_preset"] = {"name": style_name, "content": style_text.strip()}
    if craft_modules:
        packet["craft_modules"] = craft_modules
        packet["recall_tags"] = recall_tags
    if active_voices:
        packet["active_voices"] = active_voices
    packet["authors_note"] = authors_note.strip()
    packet["next_action"] = (
        "PARALLEL 2-CALL STEP: When ready to commit, call commit_narrator_turn AND send_message "
        "(to the parent GM with compact Turn/Clock/State metadata using next_turn_number and "
        "clerk_due_after_commit) IN PARALLEL in the same step so the PostInvocation hook ends "
        "your turn immediately after commit."
    )

    # Seed warm-turn delta cursor so subsequent warm turns only send deltas
    if spath and spath.exists():
        prev_cursor = _load_warm_cursor(sdir)
        last_narr = next(
            (t for t in reversed(all_turns) if str(t.get("role", "")).lower() in ("narrator", "opening")),
            None,
        )
        _save_warm_cursor(
            sdir,
            {
                "session": spath.name,
                "last_turn_index": all_turns[-1]["index"] if all_turns else 0,
                "loaded_lore": sorted(loaded_lore_keys),
                "authors_note_hash": _hash_obj(authors_note.strip()),
                "world_state_hash": _hash_obj(_world_sync_snapshot(state)),
                "craft_modules_hash": _hash_obj(craft_modules),
                "last_roll_count": len(_read_roll_log(sdir)),
                "last_narrator_turn": (
                    {"index": last_narr["index"], "hash": _hash_obj(last_narr["content"])}
                    if last_narr
                    else None
                ),
                "turns_since_clerk": int(prev_cursor.get("turns_since_clerk") or 0),
                "last_clerk_turn": int(prev_cursor.get("last_clerk_turn") or 0),
                "last_clerk_at": prev_cursor.get("last_clerk_at") or "",
            },
        )
    return packet


# ---------------------------------------------------------------------------
# 5b. Warm-Turn Delta Loader & Background Clerk Helpers
# ---------------------------------------------------------------------------


def _sync_cursor_after_write(
    sdir: Path,
    spath: Path,
    state: dict[str, Any],
    increment_clerk: bool = False,
    reset_clerk: bool = False,
) -> dict[str, Any]:
    cursor = _load_warm_cursor(sdir)
    all_turns: list[dict[str, Any]] = []
    if spath and spath.exists():
        _, all_turns = _parse_session_turns(spath.read_text(encoding="utf-8"))
    authors_note = (sdir / "authors-note.md").read_text(encoding="utf-8").strip() if (sdir / "authors-note.md").exists() else ""
    last_narr = next(
        (t for t in reversed(all_turns) if str(t.get("role", "")).lower() in ("narrator", "opening")),
        None,
    )
    turns_since = int(cursor.get("turns_since_clerk") or 0)
    if reset_clerk:
        turns_since = 0
    elif increment_clerk:
        turns_since += 1

    pending = _load_warm_pending(sdir)
    merged_lore = set(cursor.get("loaded_lore") or [])
    if isinstance(pending.get("loaded_lore"), list):
        merged_lore.update(str(x) for x in pending["loaded_lore"])

    cursor.update(
        {
            "session": spath.name if spath else cursor.get("session"),
            "last_turn_index": all_turns[-1]["index"] if all_turns else 0,
            "authors_note_hash": _hash_obj(authors_note),
            "world_state_hash": _hash_obj(_world_sync_snapshot(state)),
            "last_roll_count": len(_read_roll_log(sdir)),
            "last_narrator_turn": (
                {"index": last_narr["index"], "hash": _hash_obj(last_narr["content"])}
                if last_narr
                else cursor.get("last_narrator_turn")
            ),
            "turns_since_clerk": turns_since,
            "loaded_lore": sorted(merged_lore),
            "swipe_pending": False,
        }
    )
    if pending.get("craft_modules_hash"):
        cursor["craft_modules_hash"] = str(pending["craft_modules_hash"])
    cursor.setdefault("last_clerk_turn", 0)
    _save_warm_cursor(sdir, cursor)
    _clear_warm_pending(sdir)
    return cursor


def build_warm_turn_delta(
    scenario: str,
    session_file: str | None = None,
    include_gm_secrets: bool = False,
    vault_path: str | None = None,
    persist_cursor: bool = True,
    for_pre_invocation: bool = False,
    is_swipe: bool = False,
) -> dict[str, Any]:
    """
    Compute the compact delta for a warm scene turn (turns 2..N).
    When persist_cursor=False (used by the PreInvocation hook), .warm-cursor.json is NOT
    mutated until commit_narrator_turn succeeds; newly triggered lore & craft module hashes
    are staged in .warm-pending.json so failed/cancelled calls never lose deltas on retry.
    """
    sdir = _scenario_dir(scenario, vault_path)
    spath = _active_session_path(sdir, session_file)
    if not spath or not spath.exists():
        return {"needs_cold_start": True, "reason": "No active session file."}

    cursor = _load_warm_cursor(sdir)
    if not cursor or cursor.get("session") != spath.name:
        return {
            "needs_cold_start": True,
            "reason": "No warm cursor for this session; call prepare_turn_packet once to seed scene context.",
        }

    _, all_turns = _parse_session_turns(spath.read_text(encoding="utf-8"))
    last_idx = int(cursor.get("last_turn_index") or 0)
    new_turns = [
        {"index": t["index"], "role": t["role"], "meta": t["meta"], "content": t["content"]}
        for t in all_turns
        if t["index"] > last_idx
    ]
    swipe_mode = bool(is_swipe or cursor.get("swipe_pending") or len(all_turns) < last_idx)
    if swipe_mode and not new_turns and all_turns and str(all_turns[-1].get("role", "")).lower() == "player":
        t = all_turns[-1]
        new_turns = [{"index": t["index"], "role": t["role"], "meta": t["meta"], "content": t["content"]}]

    turns_since_clerk = int(cursor.get("turns_since_clerk") or 0)
    clerk_iv = _resolve_clerk_interval(sdir)
    result: dict[str, Any] = {
        "session": spath.name,
        "total_turns": len(all_turns),
        "next_turn_number": len(all_turns) + 1,
        "turns_since_clerk": turns_since_clerk,
        "clerk_interval": clerk_iv,
        "clerk_due_after_commit": _is_clerk_due(turns_since_clerk + 1, clerk_iv),
        "new_turns": new_turns,
    }
    if swipe_mode:
        result["is_swipe"] = True

    # Check if the previous Narrator turn was edited inline or swipe-swapped in the HUD
    prev_narr_info = cursor.get("last_narrator_turn")
    edited_prev = None
    if isinstance(prev_narr_info, dict) and prev_narr_info.get("index"):
        target_prev = next((t for t in all_turns if t["index"] == int(prev_narr_info["index"])), None)
        if target_prev:
            cur_hash = _hash_obj(target_prev["content"])
            if cur_hash != prev_narr_info.get("hash"):
                edited_prev = {"index": target_prev["index"], "content": target_prev["content"]}
                result["edited_previous_narrator_turn"] = edited_prev
                cursor["last_narrator_turn"] = {"index": target_prev["index"], "hash": cur_hash}

    # Delta lorebook scan on new turns (+ any edited previous turn)
    delta_corpus_parts = [t["content"] for t in new_turns]
    if edited_prev:
        delta_corpus_parts.append(edited_prev["content"])
    delta_corpus = "\n".join(delta_corpus_parts).strip()

    loaded_set = set(cursor.get("loaded_lore") or [])
    state = _read_yaml(sdir / "state.yaml")
    present_cast = [str(c) for c in (state.get("present_cast") or [])]
    present_slugs = {_slugify(c) for c in present_cast if c.strip()}

    if delta_corpus or present_cast:
        # Always load raw secrets from disk so newly-arriving present_cast NPCs upgrade cleanly to full cards;
        # offscreen stubs and non-cast entries still respect include_gm_secrets inside _format_triggered_lore_item.
        triggered = _scan_triggers_internal(
            sdir,
            delta_corpus,
            include_gm_secrets=True,
            include_always_on=False,
            force_names=present_cast,
        )
        new_lore = []
        new_voices: list[dict[str, str]] = []
        for item in triggered:
            formatted, cursor_key, voice_entry = _format_triggered_lore_item(
                item,
                present_slugs=present_slugs,
                allow_non_cast_secrets=include_gm_secrets,
            )
            # If the full card is already loaded, never downgrade/re-emit a stub
            if formatted.get("card_mode") == "public_stub" and item["rel_path"] in loaded_set:
                continue
            if cursor_key in loaded_set:
                continue
            loaded_set.add(cursor_key)
            new_lore.append(formatted)
            if voice_entry:
                new_voices.append(voice_entry)
        if new_lore:
            result["new_triggered_lore"] = new_lore
            cursor["loaded_lore"] = sorted(loaded_set)
        if new_voices:
            result["new_active_voices"] = new_voices

    # Check for manual HUD edits to authors-note.md
    an_text = (sdir / "authors-note.md").read_text(encoding="utf-8").strip() if (sdir / "authors-note.md").exists() else ""
    an_hash = _hash_obj(an_text)
    if an_hash != cursor.get("authors_note_hash"):
        result["updated_authors_note"] = an_text
        cursor["authors_note_hash"] = an_hash

    # Check for manual HUD edits to world state (clock, weather, location, chaos, clocks, scene_anchor)
    ws_snap = _world_sync_snapshot(state)
    ws_hash = _hash_obj(ws_snap)
    if ws_hash != cursor.get("world_state_hash"):
        result["updated_world_state"] = ws_snap
        cursor["world_state_hash"] = ws_hash

    # Check for mid-scene craft pack/module toggles or feature changes in the HUD
    root = _vault(vault_path)
    scen_raw = (sdir / "scenario.md").read_text(encoding="utf-8") if (sdir / "scenario.md").exists() else ""
    scen_fm, _ = _split_frontmatter(scen_raw)
    features = set(resolve_scenario_features(scen_fm))
    cur_mods: list[dict[str, Any]] = []
    if "craft" in features:
        craft_res = resolve_active_craft(root, scen_fm)
        cur_mods = [
            {"id": m["id"], "name": m["name"], "tag": f"<{m['tag']}>", "content": m["content"]}
            for m in craft_res["active_modules"]
        ]
    mods_hash = _hash_obj(cur_mods)
    if cursor.get("craft_modules_hash") and mods_hash != cursor.get("craft_modules_hash"):
        result["updated_craft_modules"] = cur_mods
        cursor["craft_modules_hash"] = mods_hash
    elif not cursor.get("craft_modules_hash"):
        cursor["craft_modules_hash"] = mods_hash
    if cur_mods:
        result["recall_tags"] = [m["tag"] for m in cur_mods]

    if "lifesim" in features:
        # Lazy import inside the lifesim branch so TAVERN_HOOK_FAST_IMPORT=1 stays isolated
        # and non-lifesim scenarios incur zero overhead or output changes.
        from .sim.config import is_subtoggle_enabled

        if is_subtoggle_enabled(sdir, "needs"):
            from .sim.needs import format_low_need_cues

            low_cues = format_low_need_cues(sdir)
            if low_cues:
                result["low_need_cues"] = low_cues

        sim_ctx = _build_lifesim_turn_context(sdir, state)
        if sim_ctx:
            result["sim"] = sim_ctx

    # Check for fresh HUD Oracle/Fate/Dice rolls since the last turn
    rolls = _read_roll_log(sdir)
    prev_roll_count = int(cursor.get("last_roll_count") or 0)
    if len(rolls) > prev_roll_count:
        diff_count = len(rolls) - prev_roll_count
        # _read_roll_log is newest-first
        result["new_hud_rolls"] = rolls[:diff_count]
        cursor["last_roll_count"] = len(rolls)
    elif len(rolls) < prev_roll_count:
        cursor["last_roll_count"] = len(rolls)

    if persist_cursor:
        cursor["swipe_pending"] = False
        _save_warm_cursor(sdir, cursor)
        _clear_warm_pending(sdir)
    else:
        _save_warm_pending(
            sdir,
            {
                "for_turn": result["next_turn_number"],
                "loaded_lore": sorted(loaded_set),
                "craft_modules_hash": mods_hash,
            },
        )

    if for_pre_invocation:
        result["next_action"] = (
            "1-CALL TURN: Warm delta is already pre-injected above. Do NOT call read_warm_turn or "
            "prepare_turn_packet. Draft 2-4 crisp paragraphs and call commit_narrator_turn AND "
            "send_message (compact Turn/Clock/State metadata using next_turn_number and "
            "clerk_due_after_commit) IN PARALLEL in this response."
        )
    else:
        result["next_action"] = (
            "PARALLEL 2-CALL STEP: In your VERY NEXT response, call commit_narrator_turn AND "
            "send_message (to the parent GM with compact Turn/Clock/State metadata using "
            "next_turn_number and clerk_due_after_commit) IN PARALLEL in the same step so the "
            "PostInvocation hook ends your turn at 2 calls total."
        )
    return result


@mcp.tool()
def read_warm_turn(
    scenario: str,
    session_file: str | None = None,
    include_gm_secrets: bool = False,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """
    Fast delta loader for warm scene turns (replaces read_file on turns 2..N).
    Returns ONLY:
      - new Player/System turns since the last Narrator turn,
      - newly triggered lorebook/NPC/thread cards not already loaded in this scene,
      - manual HUD edits to authors-note.md, world state, or the previous Narrator turn,
      - any fresh HUD Oracle/Fate/Dice rolls since the last turn.
    Preserves 100% of the Narrator's prefix KV cache while keeping live HUD edits & lore active.
    """
    return build_warm_turn_delta(
        scenario=scenario,
        session_file=session_file,
        include_gm_secrets=include_gm_secrets,
        vault_path=vault_path,
        persist_cursor=True,
        for_pre_invocation=False,
    )


@mcp.tool()
def edit_session_turn(
    scenario: str,
    turn_index: int,
    content: str,
    session_file: str | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Edit a specific turn's prose/text in place inside a session transcript while preserving scene-break markers."""
    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)
    spath = _active_session_path(sdir, session_file)
    if not spath or not spath.exists():
        raise ValueError("No active session found.")

    text = spath.read_text(encoding="utf-8")
    _, turns = _parse_session_turns(text)
    idx_int = int(turn_index)
    target = next((t for t in turns if t["index"] == idx_int), None)
    if not target:
        raise ValueError(f"Turn #{idx_int} not found in {spath.name}.")

    raw_slice = text[target["start"] : target["end"]]
    sb_match = re.search(r"(\n*---\n+<!--\s*scene-break:[^>]*-->\s*)$", raw_slice, flags=re.IGNORECASE)
    trailing_sb = sb_match.group(1) if sb_match else ""

    replacement = f"{target['heading']}\n\n{content.strip()}\n"
    if trailing_sb:
        replacement = replacement.rstrip() + "\n\n" + trailing_sb.lstrip("\n").rstrip() + "\n"
    if target["end"] < len(text):
        replacement = replacement.rstrip() + "\n\n"

    new_text = text[: target["start"]] + replacement + text[target["end"] :]
    spath.write_text(new_text.rstrip() + "\n", encoding="utf-8")
    _sync_fts_index(root).close()
    _git_commit_quiet(root, f"[{sdir.name}] Edit {spath.stem} Turn {idx_int}")
    return {
        "ok": True,
        "scenario": sdir.name,
        "session": spath.relative_to(sdir).as_posix(),
        "turn_index": idx_int,
    }


@mcp.tool()
def rewind_session(
    scenario: str,
    from_turn_index: int | None = None,
    turns_back: int | None = None,
    delete_single: bool = False,
    session_file: str | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Rewind a session transcript (by `turns_back=N` or `from_turn_index=K`, or `delete_single=True` to remove one turn), safely archiving removed turns to `sessions/_swipes/`."""
    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)
    spath = _active_session_path(sdir, session_file)
    if not spath or not spath.exists():
        raise ValueError("No active session found.")

    text = spath.read_text(encoding="utf-8")
    header, turns = _parse_session_turns(text)
    if not turns:
        raise ValueError(f"Session {spath.name} has no turns to rewind.")

    if from_turn_index is not None:
        idx_int = int(from_turn_index)
    elif turns_back is not None:
        n_back = max(1, int(turns_back))
        idx_int = max(1, len(turns) - n_back + 1)
    else:
        idx_int = len(turns)

    target = next((t for t in turns if t["index"] == idx_int), None)
    if not target:
        raise ValueError(f"Turn #{idx_int} not found in {spath.name}.")

    swipes_dir = sdir / "sessions" / "_swipes"
    swipes_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")

    if not delete_single:
        removed = [t for t in turns if t["index"] >= idx_int]
        backup_path = swipes_dir / f"{spath.stem}-rewind-from-{idx_int:02d}-{ts}.md"
        backup_path.write_text(
            "\n\n".join(f"{t['heading']}\n\n{t['content']}" for t in removed) + "\n",
            encoding="utf-8",
        )
        new_text = text[: target["start"]].rstrip() + "\n"
        spath.write_text(new_text, encoding="utf-8")

        state = _read_yaml(sdir / "state.yaml")
        digests = [d for d in (state.get("scene_digests") or []) if int(d.get("end_turn") or 0) < idx_int]
        state["scene_digests"] = digests
        if int(state.get("scene_start_turn") or 1) >= idx_int:
            state["scene_start_turn"] = (int(digests[-1]["end_turn"]) + 1) if digests else 1
        _write_yaml(sdir / "state.yaml", state)
        remaining_count = idx_int - 1
    else:
        removed = [target]
        backup_path = swipes_dir / f"{spath.stem}-deleted-turn-{idx_int:02d}-{ts}.md"
        backup_path.write_text(f"{target['heading']}\n\n{target['content']}\n", encoding="utf-8")

        kept = [t for t in turns if t["index"] != idx_int]
        parts = [header.rstrip()] if header else []
        for new_i, t in enumerate(kept, start=1):
            new_heading = re.sub(r"(Turn\s+)\d+", rf"\g<1>{new_i}", t["heading"], count=1)
            raw_slice = text[t["start"] : t["end"]]
            sb_match = re.search(r"(\n*---\n+<!--\s*scene-break:[^>]*-->\s*)$", raw_slice, flags=re.IGNORECASE)
            sb = ("\n\n" + sb_match.group(1).strip()) if sb_match else ""
            parts.append(f"{new_heading}\n\n{t['content']}{sb}")
        spath.write_text("\n\n".join(parts).rstrip() + "\n", encoding="utf-8")
        remaining_count = len(kept)

    _clear_warm_pending(sdir)
    cursor_file = sdir / ".warm_cursor.json"
    if cursor_file.exists():
        cursor_file.unlink()
    _sync_fts_index(root).close()
    git_res = _git_commit_quiet(
        root,
        f"[{sdir.name}] {'Delete' if delete_single else 'Rewind'} {spath.stem} turn {idx_int}",
    )
    return {
        "ok": True,
        "scenario": sdir.name,
        "session": spath.relative_to(sdir).as_posix(),
        "turn_index": idx_int,
        "rewind": not delete_single,
        "removed_turns": len(removed),
        "remaining_turns": remaining_count,
        "archived_to": str(backup_path),
        "git": git_res,
    }


@mcp.tool()
def fork_session(
    scenario: str,
    from_turn_index: int | None = None,
    session_file: str | None = None,
    switch_to: bool = True,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Branch a session transcript from `from_turn_index` (defaults to latest turn) into a parallel `session-NN-fork-K.md` file."""
    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)
    spath = _active_session_path(sdir, session_file)
    if not spath or not spath.exists():
        raise ValueError("No active session found.")

    text = spath.read_text(encoding="utf-8")
    _, turns = _parse_session_turns(text)
    if not turns:
        raise ValueError(f"Session {spath.name} has no turns to fork.")
    idx_int = int(from_turn_index) if from_turn_index is not None else int(turns[-1]["index"])
    target = next((t for t in turns if t["index"] == idx_int), None)
    if not target:
        raise ValueError(f"Turn #{idx_int} not found in {spath.name}.")

    base_stem = re.sub(r"-fork-\d+$", "", spath.stem)
    existing_forks = sorted((sdir / "sessions").glob(f"{base_stem}-fork-*.md"))
    fork_nums = []
    for fp in existing_forks:
        m = re.search(r"-fork-(\d+)\.md$", fp.name)
        if m:
            fork_nums.append(int(m.group(1)))
    next_fork = (max(fork_nums) + 1) if fork_nums else 1
    fork_name = f"{base_stem}-fork-{next_fork}.md"
    fork_path = sdir / "sessions" / fork_name

    fork_text = text[: target["end"]].rstrip() + "\n"
    fork_path.write_text(fork_text, encoding="utf-8")

    if switch_to:
        state = _read_yaml(sdir / "state.yaml")
        state["active_session"] = f"sessions/{fork_name}"
        digests = [d for d in (state.get("scene_digests") or []) if int(d.get("end_turn") or 0) <= idx_int]
        state["scene_digests"] = digests
        if int(state.get("scene_start_turn") or 1) > idx_int:
            state["scene_start_turn"] = (int(digests[-1]["end_turn"]) + 1) if digests else 1
        _write_yaml(sdir / "state.yaml", state)
        _clear_warm_pending(sdir)
        cursor_file = sdir / ".warm_cursor.json"
        if cursor_file.exists():
            cursor_file.unlink()

    _sync_fts_index(root).close()
    git_res = _git_commit_quiet(root, f"[{sdir.name}] Fork {spath.stem} at turn {idx_int} -> {fork_name}")
    return {
        "ok": True,
        "scenario": sdir.name,
        "fork_file": fork_name,
        "rel_path": f"sessions/{fork_name}",
        "abs_path": str(fork_path),
        "from_turn_index": idx_int,
        "switched_active": switch_to,
        "git": git_res,
    }


