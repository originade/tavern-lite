from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from .core import (
    _active_session_path,
    _format_world_stamp,
    _git_commit_quiet,
    _hash_obj,
    _load_warm_cursor,
    _parse_session_turns,
    _read_yaml,
    _save_warm_cursor,
    _scenario_dir,
    _slugify,
    _split_frontmatter,
    _sync_fts_index,
    _vault,
    _world_sync_snapshot,
    _write_yaml,
    load_scenario_oracle_context,
    mcp,
    resolve_scenario_features,
)
from .lorebook import _allowed_clerk_witnesses, update_npc_state
from .oracles import scene_check

def _clue_ledger_path(sdir: Path) -> Path:
    return sdir / "gm-notes" / "clue-ledger.yaml"


def _read_clue_ledger(sdir: Path) -> dict[str, list[dict[str, Any]]]:
    p = _clue_ledger_path(sdir)
    if not p.exists():
        return {}
    data = yaml.safe_load(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return {}
    cleaned: dict[str, list[dict[str, Any]]] = {}
    for k, v in data.items():
        if isinstance(v, list):
            cleaned[str(k)] = [item for item in v if isinstance(item, dict)]
    return cleaned


def _write_clue_ledger(sdir: Path, ledger: dict[str, list[dict[str, Any]]]) -> None:
    p = _clue_ledger_path(sdir)
    p.parent.mkdir(parents=True, exist_ok=True)
    pruned = {k: v for k, v in ledger.items() if v}
    p.write_text(
        yaml.safe_dump(pruned, sort_keys=False, allow_unicode=True) if pruned else "{}\n",
        encoding="utf-8",
    )


@mcp.tool()
def record_npc_clue(
    scenario: str,
    slug: str,
    bucket: str,
    detail: str,
    weight: int = 1,
    threshold: int = 3,
    date: str | None = None,
    note: str | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """
    Record a neutral, first-hand sensory observation in an NPC's cold clue ledger
    (gm-notes/clue-ledger.yaml, excluded from normal prepare_turn_packet prompts to prevent
    pink-elephant bias). Only returns threshold_reached=True when cumulative weight >= threshold,
    signaling the GM to promote the neutral clue chain onto the NPC's active Knowledge Boundary.
    """
    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)
    npc_slug = _slugify(slug)
    bucket_slug = _slugify(bucket)
    if not detail or not detail.strip():
        raise ValueError("detail must be non-empty.")

    state = _read_yaml(sdir / "state.yaml")
    eff_date = (date or str(state.get("date") or "")).strip() or datetime.now().strftime("%Y-%m-%d")
    w = max(1, min(10, int(weight)))
    thr = max(1, min(12, int(threshold)))

    ledger = _read_clue_ledger(sdir)
    npc_buckets = ledger.setdefault(npc_slug, [])
    entry = next((b for b in npc_buckets if b.get("bucket") == bucket_slug and b.get("status", "cold") == "cold"), None)
    if entry is None:
        entry = {
            "bucket": bucket_slug,
            "status": "cold",
            "threshold": thr,
            "note": (note or "").strip(),
            "clues": [],
        }
        npc_buckets.append(entry)
    else:
        if threshold is not None:
            entry["threshold"] = thr
        if note is not None and note.strip():
            entry["note"] = note.strip()

    entry["clues"].append(
        {
            "date": eff_date,
            "weight": w,
            "detail": detail.strip(),
            "logged_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
    )
    score = sum(int(c.get("weight", 1)) for c in entry["clues"])
    entry["score"] = score
    _write_clue_ledger(sdir, ledger)
    _git_commit_quiet(root, f"[{sdir.name}] Cold clue logged for {npc_slug} ({bucket_slug}, {score}/{entry['threshold']})")

    reached = score >= int(entry["threshold"])
    return {
        "npc": npc_slug,
        "bucket": bucket_slug,
        "score": score,
        "threshold": int(entry["threshold"]),
        "threshold_reached": reached,
        "ledger_path": "gm-notes/clue-ledger.yaml",
        "clues": entry["clues"],
    }


@mcp.tool()
def list_npc_clues(
    scenario: str,
    slug: str | None = None,
    include_promoted: bool = False,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Inspect the cold clue ledger (gm-notes/clue-ledger.yaml) for GM auditing or debugging."""
    sdir = _scenario_dir(scenario, vault_path)
    ledger = _read_clue_ledger(sdir)
    out: dict[str, list[dict[str, Any]]] = {}
    target_slug = _slugify(slug) if slug else None
    for npc, buckets in ledger.items():
        if target_slug and npc != target_slug:
            continue
        filtered = [b for b in buckets if include_promoted or b.get("status", "cold") == "cold"]
        if filtered:
            out[npc] = filtered
    return {"scenario": sdir.name, "ledger_path": "gm-notes/clue-ledger.yaml", "ledger": out}


@mcp.tool()
def manage_npc_clue_bucket(
    scenario: str,
    slug: str,
    bucket: str,
    action: str = "promote",
    clue_index: int | None = None,
    threshold: int | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """
    Manage an NPC's cold clue bucket:
    - action='promote': mark bucket promoted after copying the realized pattern to cast/<slug>.md
    - action='delete': delete the entire bucket
    - action='remove_clue': remove a single clue by 0-based clue_index
    - action='set_threshold': update the bucket's pattern threshold
    """
    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)
    npc_slug = _slugify(slug)
    bucket_slug = _slugify(bucket)
    ledger = _read_clue_ledger(sdir)
    npc_buckets = ledger.get(npc_slug) or []
    idx = next((i for i, b in enumerate(npc_buckets) if b.get("bucket") == bucket_slug), None)
    if idx is None:
        raise ValueError(f"Clue bucket {bucket_slug!r} not found for {npc_slug!r}.")

    entry = npc_buckets[idx]
    act = action.strip().lower()
    if act == "promote":
        entry["status"] = "promoted"
        entry["promoted_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    elif act == "delete":
        npc_buckets.pop(idx)
    elif act == "remove_clue":
        clues = list(entry.get("clues") or [])
        if clue_index is None or not (0 <= int(clue_index) < len(clues)):
            raise ValueError(f"Invalid clue_index {clue_index!r}")
        clues.pop(int(clue_index))
        if not clues:
            npc_buckets.pop(idx)
        else:
            entry["clues"] = clues
            entry["score"] = sum(int(c.get("weight", 1)) for c in clues)
    elif act == "set_threshold":
        if threshold is None:
            raise ValueError("threshold is required for set_threshold.")
        entry["threshold"] = max(1, min(12, int(threshold)))
    else:
        raise ValueError(f"Unknown action: {action!r}")

    _write_clue_ledger(sdir, ledger)
    _git_commit_quiet(root, f"[{sdir.name}] Clue ledger {act}: {npc_slug}/{bucket_slug}")
    return {"ok": True, "npc": npc_slug, "bucket": bucket_slug, "action": act, "ledger": _read_clue_ledger(sdir)}


# ---------------------------------------------------------------------------


@mcp.tool()
def record_scene_break(
    scenario: str,
    title: str,
    summary: str = "",
    witnesses: list[str] | None = None,
    segments: list[dict[str, Any]] | None = None,
    new_location: str | None = None,
    new_time: str | None = None,
    new_day_of_week: str | None = None,
    new_date: str | None = None,
    new_weather: str | None = None,
    new_present_cast: list[str] | None = None,
    pc_in_control: str | None = None,
    session_file: str | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """
    Condense the completed scene within the active session into a compact Scene Digest
    tagged with explicit ISO date and witnesses (for epistemic isolation), clear mid-scene
    scene_anchor facts, advance scene_start_turn, and optionally transition to the next scene.
    Supports optional `segments` (`[{"witnesses": [...], "summary": "...", "start_turn"?: int, "end_turn"?: int, "title"?: str}]`)
    for multi-phase scenes where characters enter or leave mid-scene.
    When Mythic automation toggles are enabled, also adjusts chaos_factor (via pc_in_control:
    'yes'|'no'|'mixed') and rolls a pending_scene_check for the next scene.
    """
    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)
    spath = _active_session_path(sdir, session_file)
    if not spath or not spath.exists():
        raise ValueError(f"No active session found in scenario {sdir.name!r}")

    text = spath.read_text(encoding="utf-8")
    _, all_turns = _parse_session_turns(text)
    state = _read_yaml(sdir / "state.yaml")

    start_turn = int(state.get("scene_start_turn") or 1)
    end_turn = len(all_turns)
    digests = list(state.get("scene_digests") or [])
    scene_num = len(digests) + 1

    norm_segments: list[dict[str, Any]] = []
    if segments:
        for seg in segments:
            if not isinstance(seg, dict):
                continue
            seg_sum = str(seg.get("summary") or "").strip()
            if not seg_sum:
                continue
            seg_wit = [_slugify(str(w)) for w in (seg.get("witnesses") or []) if str(w).strip()]
            seg_obj: dict[str, Any] = {
                "witnesses": seg_wit,
                "summary": seg_sum,
            }
            if seg.get("title"):
                seg_obj["title"] = str(seg["title"]).strip()
            if seg.get("start_turn") is not None:
                seg_obj["start_turn"] = int(seg["start_turn"])
            if seg.get("end_turn") is not None:
                seg_obj["end_turn"] = int(seg["end_turn"])
            norm_segments.append(seg_obj)

    # Compute turn-accurate cast phases from mid-scene present_cast updates if recorded
    raw_phases = list(state.get("scene_cast_phases") or [])
    cast_phases: list[dict[str, Any]] = []
    for i, ph in enumerate(raw_phases):
        if not isinstance(ph, dict):
            continue
        p_start = max(start_turn, int(ph.get("start_turn") or start_turn))
        p_end = (
            min(end_turn, int(raw_phases[i + 1].get("start_turn") or (end_turn + 1)) - 1)
            if (i + 1 < len(raw_phases) and isinstance(raw_phases[i + 1], dict))
            else end_turn
        )
        if p_start <= p_end:
            p_wit = [_slugify(str(w)) for w in (ph.get("present_cast") or []) if str(w).strip()]
            if p_wit:
                cast_phases.append({"start_turn": p_start, "end_turn": p_end, "witnesses": p_wit})

    if witnesses is not None:
        effective_witnesses = [_slugify(str(w)) for w in witnesses if str(w).strip()]
    elif norm_segments:
        effective_witnesses = list(dict.fromkeys(w for seg in norm_segments for w in seg["witnesses"]))
    elif cast_phases:
        effective_witnesses = list(dict.fromkeys(w for ph in cast_phases for w in ph["witnesses"]))
    else:
        effective_witnesses = [_slugify(str(w)) for w in (state.get("present_cast") or []) if str(w).strip()]

    effective_summary = summary.strip()
    if not effective_summary and norm_segments:
        parts = []
        for seg in norm_segments:
            tag = ", ".join(seg["witnesses"]) if seg["witnesses"] else "all"
            rng = (
                f", turns {seg['start_turn']}-{seg['end_turn']}"
                if ("start_turn" in seg and "end_turn" in seg)
                else ""
            )
            hdr = f"[{seg.get('title') + ' · ' if seg.get('title') else ''}witnesses: {tag}{rng}]"
            parts.append(f"{hdr}\n{seg['summary']}")
        effective_summary = "\n\n".join(parts)

    if not effective_summary:
        raise ValueError("Either `summary` or non-empty `segments` must be provided to record_scene_break.")

    digest_entry: dict[str, Any] = {
        "scene": scene_num,
        "title": title.strip() or f"Scene {scene_num}",
        "start_turn": start_turn,
        "end_turn": end_turn,
        "date": str(state.get("date", "")),
        "time": _format_world_stamp(state),
        "location": str(state.get("location", "")),
        "witnesses": effective_witnesses,
        "summary": effective_summary,
    }
    if norm_segments:
        digest_entry["segments"] = norm_segments
    if len(cast_phases) > 1:
        digest_entry["cast_phases"] = cast_phases

    digests.append(digest_entry)
    state["scene_digests"] = digests
    state["scene_anchor"] = []
    state["scene_start_turn"] = end_turn + 1
    state.pop("pending_scene_check", None)
    state.pop("scene_cast_phases", None)

    for key, val in [
        ("location", new_location),
        ("time", new_time),
        ("day_of_week", new_day_of_week),
        ("date", new_date),
        ("weather", new_weather),
        ("present_cast", new_present_cast),
    ]:
        if val is not None:
            state[key] = val

    # Optional Mythic procedural hooks (all individually toggleable per scenario)
    features, _, oracle_cfg = load_scenario_oracle_context(sdir)
    chaos_adjustment: dict[str, Any] | None = None
    next_scene_check_public: dict[str, Any] | None = None
    if "oracles" in features:
        if oracle_cfg["use_chaos_factor"] and oracle_cfg["auto_chaos_adjust"] and pc_in_control:
            cur_cf = max(1, min(9, int(state.get("chaos_factor") or 5)))
            ctl = pc_in_control.strip().lower()
            if ctl in ("yes", "true", "in_control", "pc"):
                new_cf = max(1, cur_cf - 1)
            elif ctl in ("no", "false", "out_of_control", "chaos", "world"):
                new_cf = min(9, cur_cf + 1)
            else:
                new_cf = cur_cf
            state["chaos_factor"] = new_cf
            chaos_adjustment = {"from": cur_cf, "to": new_cf, "pc_in_control": ctl}

        if oracle_cfg["auto_scene_check"]:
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
            pending["for_scene"] = scene_num + 1
            state["pending_scene_check"] = pending
            next_scene_check_public = (
                {"blind": True, "for_scene": scene_num + 1, "note": "Rolled behind the GM screen; revealed on Turn 1."}
                if blind
                else pending
            )

    wit_meta = f" | witnesses: {', '.join(effective_witnesses)}" if effective_witnesses else ""
    phase_sources = norm_segments if any("start_turn" in s and "end_turn" in s for s in norm_segments) else cast_phases
    phase_items = [
        f"{p['start_turn']}-{p['end_turn']}={'+'.join(p.get('witnesses') or [])}"
        for p in phase_sources
        if p.get("start_turn") is not None and p.get("end_turn") is not None and p.get("witnesses")
    ]
    phase_meta = f" | phases: {';'.join(phase_items)}" if phase_items else ""
    divider = (
        f"\n\n---\n\n<!-- scene-break: Scene {scene_num} — {digest_entry['title']} "
        f"(turns {start_turn}-{end_turn}){wit_meta}{phase_meta} -->\n"
    )
    if not re.search(r"<!--\s*scene-break:[^>]*-->\s*$", text):
        spath.write_text(text.rstrip() + divider, encoding="utf-8")

    _write_yaml(sdir / "state.yaml", state)
    _sync_fts_index(root).close()
    commit_status = _git_commit_quiet(root, f"[{sdir.name}] Scene break: {digest_entry['title']} (turns {start_turn}-{end_turn})")
    res_state = dict(state)
    if isinstance(res_state.get("pending_scene_check"), dict) and res_state["pending_scene_check"].get("blind"):
        res_state["pending_scene_check"] = {"blind": True, "for_scene": scene_num + 1}
    out: dict[str, Any] = {
        "scenario": sdir.name,
        "session": spath.relative_to(sdir).as_posix(),
        "digest": digest_entry,
        "scene_start_turn": state["scene_start_turn"],
        "state": res_state,
        "git": commit_status,
    }
    if chaos_adjustment is not None:
        out["chaos_adjustment"] = chaos_adjustment
    if next_scene_check_public is not None:
        out["next_scene_check"] = next_scene_check_public
    return out




def build_clerk_window_packet(
    scenario: str,
    last_n_turns: int = 12,
    session_file: str | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    sdir = _scenario_dir(scenario, vault_path)
    spath = _active_session_path(sdir, session_file)
    state = _read_yaml(sdir / "state.yaml")
    cursor = _load_warm_cursor(sdir)
    last_clerk_turn = int(cursor.get("last_clerk_turn") or 0)

    all_turns: list[dict[str, Any]] = []
    if spath and spath.exists():
        _, all_turns = _parse_session_turns(spath.read_text(encoding="utf-8"))

    unreviewed = [t for t in all_turns if t["index"] > last_clerk_turn]
    if len(unreviewed) > max(2, int(last_n_turns)):
        unreviewed = unreviewed[-max(2, int(last_n_turns)):]
    elif not unreviewed and all_turns:
        unreviewed = all_turns[-min(6, len(all_turns)):]

    transcript_chunk = "\n\n".join(f"{t['heading']}\n\n{t['content']}" for t in unreviewed)
    allowed_witnesses = _allowed_clerk_witnesses(sdir)

    scen_path = sdir / "scenario.md"
    scen_fm, _ = _split_frontmatter(scen_path.read_text(encoding="utf-8")) if scen_path.exists() else ({}, "")
    lifesim_enabled = "lifesim" in resolve_scenario_features(scen_fm)
    rel_summary_fn = None
    if lifesim_enabled:
        from .sim.relationships import get_relationship_summary

        rel_summary_fn = get_relationship_summary

    cast_cards: list[dict[str, Any]] = []
    offscreen_cast: list[dict[str, Any]] = []
    if (sdir / "cast").exists():
        for p in sorted((sdir / "cast").glob("*.md")):
            fm, body = _split_frontmatter(p.read_text(encoding="utf-8"))
            is_present = (not allowed_witnesses) or (p.stem in allowed_witnesses) or (str(fm.get("type", "")).lower() == "pc")
            if is_present:
                card: dict[str, Any] = {
                    "slug": p.stem,
                    "name": fm.get("name", p.stem),
                    "type": fm.get("type", "npc"),
                    "present_in_scene": True,
                    "mood": fm.get("mood", ""),
                    "location": fm.get("location", ""),
                    "relationship_to_pc": fm.get("relationship_to_pc", ""),
                    "content": body.strip(),
                }
                if rel_summary_fn is not None and str(fm.get("type", "npc")).strip().lower() != "pc":
                    card.update(rel_summary_fn(fm))
                cast_cards.append(card)
            else:
                offscreen_cast.append(
                    {
                        "slug": p.stem,
                        "name": fm.get("name", p.stem),
                        "type": fm.get("type", "npc"),
                        "present_in_scene": False,
                        "location": fm.get("location", ""),
                        "note": (
                            "OFF-SCREEN during these turns — do NOT call update_npc_state on this character. "
                            "Only call record_npc_clue if they physically witnessed a sensory near-miss."
                        ),
                    }
                )

    threads: list[dict[str, Any]] = []
    if (sdir / "threads").exists():
        for p in sorted((sdir / "threads").glob("*.md")):
            fm, body = _split_frontmatter(p.read_text(encoding="utf-8"))
            threads.append(
                {
                    "rel_path": f"threads/{p.name}",
                    "title": fm.get("title") or fm.get("name") or p.stem,
                    "status": fm.get("status", "active"),
                    "content": body.strip()[:600],
                }
            )

    packet: dict[str, Any] = {
        "scenario": sdir.name,
        "session": spath.name if spath else None,
        "last_clerk_turn": last_clerk_turn,
        "latest_turn": all_turns[-1]["index"] if all_turns else 0,
        "on_screen_witnesses": sorted(allowed_witnesses),
        "world_state": _world_sync_snapshot(state),
        "recent_transcript": transcript_chunk,
        "cast": cast_cards,
        "offscreen_cast": offscreen_cast,
        "threads": threads,
        "clue_ledger": _read_clue_ledger(sdir),
    }
    if lifesim_enabled:
        from .sim.config import is_subtoggle_enabled

        packet["lifesim_enabled"] = True
        packet["sim_phone_enabled"] = is_subtoggle_enabled(sdir, "phone")
    return packet


@mcp.tool()
def read_clerk_window(
    scenario: str,
    last_n_turns: int = 12,
    session_file: str | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """
    Compact audit packet for the async Background Clerk (`tavern-clerk` on flash).
    Returns turns since last clerk sync, current world_state, on-screen cast cards
    (with off-screen cast isolated to stubs), active threads, and the Cold Clue Ledger.
    """
    return build_clerk_window_packet(
        scenario=scenario,
        last_n_turns=last_n_turns,
        session_file=session_file,
        vault_path=vault_path,
    )


@mcp.tool()
def mark_clerk_synced(
    scenario: str,
    up_to_turn: int | None = None,
    summary: str = "",
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Reset turns_since_clerk after the Background Clerk completes an audit pass."""
    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)
    spath = _active_session_path(sdir)
    state = _read_yaml(sdir / "state.yaml")
    cursor = _load_warm_cursor(sdir)

    latest_turn = up_to_turn
    if latest_turn is None and spath and spath.exists():
        _, all_turns = _parse_session_turns(spath.read_text(encoding="utf-8"))
        latest_turn = all_turns[-1]["index"] if all_turns else 0

    cursor["turns_since_clerk"] = 0
    cursor["last_clerk_turn"] = int(latest_turn or 0)
    cursor["last_clerk_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cursor["world_state_hash"] = _hash_obj(_world_sync_snapshot(state))
    _save_warm_cursor(sdir, cursor)
    git_status = _git_commit_quiet(
        root,
        f"[{sdir.name}] Clerk sync through Turn {cursor['last_clerk_turn']}" + (f" ({summary[:50]})" if summary else ""),
    )
    return {
        "ok": True,
        "scenario": sdir.name,
        "last_clerk_turn": cursor["last_clerk_turn"],
        "turns_since_clerk": 0,
        "git": git_status,
    }


# ---------------------------------------------------------------------------
