from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from .core import (
    RNG,
    _append_roll_log,
    _git_commit_quiet,
    _read_roll_log,
    _read_yaml,
    _scenario_dir,
    _slugify,
    _split_frontmatter,
    _vault,
    _write_yaml,
    is_oracle_bundle_doc,
    load_scenario_oracle_bundles,
    load_scenario_oracle_context,
    mcp,
)

# 6. Mythic-Style Oracles, Random Tables & Dice
# ---------------------------------------------------------------------------

# Exact Mythic GME 2e Fate Chart diagonal ladder: (exceptional_yes, yes, exceptional_no)
# None indicates "X" (impossible to roll Exceptional Yes at 1% or Exceptional No at 99%).
_FATE_LADDER: tuple[tuple[int | None, int, int | None], ...] = (
    (None,  1,  81),  # 0
    (   1,  5,  82),  # 1
    (   2, 10,  83),  # 2
    (   3, 15,  84),  # 3
    (   5, 25,  86),  # 4
    (   7, 35,  88),  # 5
    (  10, 50,  91),  # 6
    (  13, 65,  94),  # 7
    (  15, 75,  96),  # 8
    (  17, 85,  98),  # 9
    (  18, 90,  99),  # 10
    (  19, 95, 100),  # 11
    (  20, 99, None), # 12
)

_ODDS_ORDER: tuple[str, ...] = (
    "impossible",
    "nearly_impossible",
    "very_unlikely",
    "unlikely",
    "fifty_fifty",
    "likely",
    "very_likely",
    "nearly_certain",
    "certain",
)

# Full 9x9 matrix of (exc_yes, yes, exc_no) tuples matching Mythic GME 2e Fate Chart verbatim
FATE_CHART_CELLS: dict[str, list[tuple[int | None, int, int | None]]] = {
    odd: [_FATE_LADDER[max(0, min(12, rank + cf_idx - 2))] for cf_idx in range(9)]
    for rank, odd in enumerate(_ODDS_ORDER)
}

# Backward-compatible Yes-threshold matrix
FATE_CHART: dict[str, list[int]] = {
    odd: [cell[1] for cell in cells]
    for odd, cells in FATE_CHART_CELLS.items()
}


def _roll_vault_list(sdir: Path, list_kind: str) -> dict[str, Any] | None:
    """Roll a random active NPC/faction (from cast/ + faction entries in lore/) or open thread (from threads/), honoring mythic_weight 1-3."""
    weighted: list[tuple[int, dict[str, Any]]] = []
    total = 0

    def _scan_dir(folder: Path, mode: str) -> None:
        nonlocal total
        if not folder.exists():
            return
        for p in sorted(folder.glob("*.md")):
            try:
                fm, _ = _split_frontmatter(p.read_text(encoding="utf-8"))
            except OSError:
                continue
            if fm.get("mythic_exclude"):
                continue
            status = str(fm.get("status") or "active").strip().lower()
            if mode == "cast":
                ctype = str(fm.get("type") or "npc").strip().lower()
                if ctype in ("pc", "player"):
                    continue
                if status in ("inactive", "archived", "dead", "retired", "closed"):
                    continue
                item_type = "faction" if ctype in ("faction", "organization", "group", "crew", "guild") else "npc"
            elif mode == "lore_factions":
                ctype = str(fm.get("type") or "").strip().lower()
                if ctype not in ("faction", "organization", "group", "crew", "guild") and not fm.get("mythic_character"):
                    continue
                if status in ("inactive", "archived", "dead", "retired", "closed", "dissolved"):
                    continue
                item_type = "faction"
            else:
                if status in ("closed", "resolved", "completed", "archived", "inactive"):
                    continue
                item_type = "thread"
            try:
                w = max(1, min(3, int(fm.get("mythic_weight") or 1)))
            except (TypeError, ValueError):
                w = 1
            total += w
            weighted.append(
                (
                    total,
                    {
                        "slug": p.stem,
                        "name": str(fm.get("name") or fm.get("title") or p.stem),
                        "rel_path": f"{folder.name}/{p.name}",
                        "type": item_type,
                        "weight": w,
                    },
                )
            )

    if list_kind == "cast":
        _scan_dir(sdir / "cast", "cast")
        _scan_dir(sdir / "lore", "lore_factions")
    else:
        _scan_dir(sdir / "threads", "threads")

    if not weighted:
        return None
    pick = RNG.randint(1, total)
    for cutoff, item in weighted:
        if pick <= cutoff:
            return item
    return weighted[-1][1]


def _roll_element_pair(tables: dict[str, dict[str, Any]], table_name: str) -> str | None:
    """Roll 2 distinct words from an enabled Elements table (returns None if table/bundle is disabled)."""
    t = tables.get(table_name)
    if not t or not t.get("entries"):
        return None
    return _roll_combined_tables(tables, [t["full_name"], t["full_name"]], 1)[0]


def _pick_meaning_pair_str(tables: dict[str, dict[str, Any]], prefer_desc: bool = False) -> str:
    if prefer_desc:
        if "description_pair" in tables and tables["description_pair"].get("combine"):
            return _roll_combined_tables(tables, tables["description_pair"]["combine"], 1)[0]
        if "descriptor_1" in tables and "descriptor_2" in tables:
            return _roll_combined_tables(tables, ["descriptor_1", "descriptor_2"], 1)[0]
        for cand in ("meaning_description", "opm_description"):
            if cand in tables and tables[cand].get("entries"):
                return _roll_combined_tables(tables, [cand, cand], 1)[0]
    if "action_pair" in tables and tables["action_pair"].get("combine"):
        return _roll_combined_tables(tables, tables["action_pair"]["combine"], 1)[0]
    if "action_1" in tables and "action_2" in tables:
        return _roll_combined_tables(tables, ["action_1", "action_2"], 1)[0]
    if "action_spark" in tables and "theme_spark" in tables:
        return _roll_combined_tables(tables, ["action_spark", "theme_spark"], 1)[0]
    if "meaning_action" in tables and "meaning_subject" in tables:
        return _roll_combined_tables(tables, ["meaning_action", "meaning_subject"], 1)[0]
    if "opm_action" in tables and tables["opm_action"].get("entries"):
        return _roll_combined_tables(tables, ["opm_action", "opm_action"], 1)[0]
    return ""


def _resolve_random_event_internal(
    root: Path,
    scenario: str | None = None,
    sdir: Path | None = None,
    use_vault_lists: bool = False,
    context_only_focus: bool = False,
) -> dict[str, Any]:
    """Deterministically resolve a Random Event: Event Focus + optional Vault List target + Meaning & Theme Sparks."""
    tables = _load_all_oracle_tables(root, scenario)
    if context_only_focus:
        focus = "Current Context"
    elif "event_focus" in tables and tables["event_focus"].get("entries"):
        focus = _pick_from_entries(tables["event_focus"]["entries"])
    else:
        focus = "Current Context"

    focus_lc = focus.lower()
    target_type: str | None = None
    target: dict[str, Any] | None = None
    if use_vault_lists and sdir is not None:
        is_new_arrival = any(k in focus_lc for k in ("new npc", "introduce a new npc", "new arrival"))
        if "npc" in focus_lc and not is_new_arrival:
            target_type = "npc"
            target = _roll_vault_list(sdir, "cast")
        elif "thread" in focus_lc:
            target_type = "thread"
            target = _roll_vault_list(sdir, "threads")

    meaning = _pick_meaning_pair_str(tables, prefer_desc=False)
    element_sparks: list[dict[str, str]] = []
    if not context_only_focus:
        if any(k in focus_lc for k in ("new npc", "new arrival")):
            for cand_group in (("characters", "character_demeanor"), ("character_motivations", "character_motive")):
                chosen_tbl = next((c for c in cand_group if c in tables), None)
                if chosen_tbl:
                    r_el = _roll_element_pair(tables, chosen_tbl)
                    if r_el:
                        element_sparks.append({"table": chosen_tbl, "roll": r_el})
        elif "npc" in focus_lc:
            npc_pool = [c for c in ("character_actions_general", "character_conversations", "dialogue_move", "character_demeanor") if c in tables]
            if npc_pool:
                pick_tbl = RNG.choice(npc_pool)
                r_el = _roll_element_pair(tables, pick_tbl)
                if r_el:
                    element_sparks.append({"table": pick_tbl, "roll": r_el})
        elif any(k in focus_lc for k in ("ambiguous", "remote", "distant ripple", "thread complicates", "move away", "close a thread")):
            twist_tbl = next((c for c in ("plot_twists", "plot_twist") if c in tables), None)
            if twist_tbl:
                r_el = _roll_element_pair(tables, twist_tbl)
                if r_el:
                    element_sparks.append({"table": twist_tbl, "roll": r_el})

    ev: dict[str, Any] = {"focus": focus, "meaning": meaning}
    if target_type:
        ev["target_type"] = target_type
        ev["target"] = target
    if element_sparks:
        ev["element_sparks"] = element_sparks
    return ev


def _resolve_scene_adjustment_internal(
    root: Path,
    scenario: str | None = None,
) -> dict[str, Any]:
    """Resolve an Altered Scene adjustment + matching Theme/Element sparks."""
    tables = _load_all_oracle_tables(root, scenario)
    base_six = [
        "Someone unexpected is already present",
        "Someone expected is missing or delayed",
        "A notable object, mess, or clue is out in the open",
        "Something needed is missing, barred, or damaged",
        "The mood or stakes here are sharper than anticipated",
        "Time or privacy is much tighter than planned",
    ]
    if "scene_adjustment" in tables and tables["scene_adjustment"].get("entries"):
        first = _pick_from_entries(tables["scene_adjustment"]["entries"])
        if any(k in first.lower() for k in ("2 adjustments", "two adjustments")):
            pool = [
                str(e.get("value", "") if isinstance(e, dict) else e)
                for e in tables["scene_adjustment"]["entries"]
                if not any(k in str(e.get("value", "") if isinstance(e, dict) else e).lower() for k in ("2 adjustments", "two adjustments"))
            ] or base_six
            a = RNG.choice(pool)
            b = RNG.choice([x for x in pool if x != a] or pool)
            adjustments = [a, b]
        else:
            adjustments = [first]
    elif "scene_alteration" in tables and tables["scene_alteration"].get("entries"):
        adjustments = [_pick_from_entries(tables["scene_alteration"]["entries"])]
    else:
        adjustments = [RNG.choice(base_six)]

    element_sparks: list[dict[str, str]] = []
    for adj in adjustments:
        adj_l = adj.strip().lower()
        cands: tuple[str, ...] = ()
        if "add a character" in adj_l or "unexpected is already" in adj_l:
            cands = ("characters", "character_demeanor")
        elif "object" in adj_l or "clue" in adj_l:
            cands = ("objects", "curious_object")
        elif "activity" in adj_l or "mood" in adj_l or "stakes" in adj_l or "remove a character" in adj_l:
            cands = ("adventure_tone", "scene_atmosphere", "character_actions_general")
        el_tbl = next((c for c in cands if c in tables), None)
        if el_tbl:
            r_el = _roll_element_pair(tables, el_tbl)
            if r_el:
                element_sparks.append({"for": adj, "table": el_tbl, "roll": r_el})

    spark = _pick_meaning_pair_str(tables, prefer_desc=True) or _pick_meaning_pair_str(tables, prefer_desc=False)
    out: dict[str, Any] = {"adjustments": adjustments, "meaning_spark": spark}
    if element_sparks:
        out["element_sparks"] = element_sparks
    return out


@mcp.tool()
def fate_check(
    question: str,
    likelihood: str = "fifty_fifty",
    chaos_factor: int | None = None,
    any_doubles: bool | None = None,
    auto_chain: bool | None = None,
    scenario: str | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """
    Roll a Mythic 2e 1d100 Fate Check using true OS entropy.
    likelihood: impossible, nearly_impossible, very_unlikely, unlikely, fifty_fifty,
                likely, very_likely, nearly_certain, certain.
    Honors per-scenario oracle_config toggles when scenario is provided (use_chaos_factor,
    any_doubles_event, auto_chain_events, use_vault_lists).
    """
    key = likelihood.strip().lower().replace(" ", "_").replace("-", "_")
    aliases = {
        "50/50": "fifty_fifty",
        "even": "fifty_fifty",
        "50_50": "fifty_fifty",
        "unknown": "fifty_fifty",
        "50/50_or_unknown": "fifty_fifty",
        "50_50_or_unknown": "fifty_fifty",
    }
    key = aliases.get(key, key)
    if key not in FATE_CHART_CELLS:
        raise ValueError(f"Unknown likelihood {likelihood!r}. Choose from: {list(FATE_CHART_CELLS.keys())}")

    root = _vault(vault_path)
    sdir: Path | None = None
    oracle_cfg: dict[str, bool] | None = None
    if scenario:
        try:
            sdir = _scenario_dir(scenario, vault_path)
            _, _, oracle_cfg = load_scenario_oracle_context(sdir)
        except ValueError:
            sdir = None

    use_cf = oracle_cfg["use_chaos_factor"] if oracle_cfg is not None else True
    if not use_cf:
        cf = 5
    elif chaos_factor is not None:
        cf = max(1, min(9, int(chaos_factor)))
    elif sdir is not None:
        state = _read_yaml(sdir / "state.yaml")
        cf = max(1, min(9, int(state.get("chaos_factor") or 5)))
    else:
        cf = 5

    eff_any_doubles = (
        bool(any_doubles)
        if any_doubles is not None
        else bool(oracle_cfg["any_doubles_event"]) if oracle_cfg is not None else False
    )
    eff_auto_chain = (
        bool(auto_chain)
        if auto_chain is not None
        else bool(oracle_cfg["auto_chain_events"]) if oracle_cfg is not None else False
    )
    eff_vault_lists = bool(oracle_cfg["use_vault_lists"]) if oracle_cfg is not None else False

    exc_yes, threshold, exc_no = FATE_CHART_CELLS[key][cf - 1]
    roll = RNG.randint(1, 100)
    if exc_yes is not None and roll <= exc_yes:
        answer = "Exceptional Yes"
    elif roll <= threshold:
        answer = "Yes"
    elif exc_no is not None and roll >= exc_no:
        answer = "Exceptional No"
    else:
        answer = "No"

    is_double = (roll < 100) and (roll % 11 == 0)
    random_event = is_double and (eff_any_doubles or ((roll // 11) <= cf))

    res: dict[str, Any] = {
        "kind": "fate",
        "question": question,
        "likelihood": key,
        "chaos_factor": cf,
        "use_chaos_factor": use_cf,
        "roll": roll,
        "thresholds": {"exceptional_yes": exc_yes, "yes": threshold, "exceptional_no": exc_no},
        "answer": answer,
        "random_event_triggered": random_event,
    }

    if random_event and eff_auto_chain:
        context_only = (not use_cf) and eff_any_doubles and (not eff_vault_lists)
        res["random_event"] = _resolve_random_event_internal(
            root,
            scenario=scenario,
            sdir=sdir,
            use_vault_lists=eff_vault_lists,
            context_only_focus=context_only,
        )

    if sdir is not None:
        _append_roll_log(sdir, res)
    return res


@mcp.tool()
def scene_check(
    chaos_factor: int | None = None,
    auto_chain: bool | None = None,
    log_roll: bool = True,
    scenario: str | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Mythic 2e 1d10 Scene Check against Chaos Factor (Expected / Altered / Interrupted), with optional auto-chaining."""
    root = _vault(vault_path)
    sdir: Path | None = None
    oracle_cfg: dict[str, bool] | None = None
    if scenario:
        try:
            sdir = _scenario_dir(scenario, vault_path)
            _, _, oracle_cfg = load_scenario_oracle_context(sdir)
        except ValueError:
            sdir = None

    use_cf = oracle_cfg["use_chaos_factor"] if oracle_cfg is not None else True
    if not use_cf and chaos_factor is None:
        cf = 5
    elif chaos_factor is not None:
        cf = max(1, min(9, int(chaos_factor)))
    elif sdir is not None:
        state = _read_yaml(sdir / "state.yaml")
        cf = max(1, min(9, int(state.get("chaos_factor") or 5)))
    else:
        cf = 5

    eff_auto_chain = (
        bool(auto_chain)
        if auto_chain is not None
        else bool(oracle_cfg["auto_chain_events"]) if oracle_cfg is not None else False
    )
    eff_vault_lists = bool(oracle_cfg["use_vault_lists"]) if oracle_cfg is not None else False

    roll = RNG.randint(1, 10)
    if roll > cf:
        outcome = "Expected"
        guidance = "Scene proceeds as set up."
    elif roll % 2 == 1:
        outcome = "Altered"
        guidance = "Something about the expected scene is slightly off. Apply Scene Adjustment or Meaning spark."
    else:
        outcome = "Interrupted"
        guidance = "A Random Event hijacks the scene start!"

    res: dict[str, Any] = {"kind": "scene", "roll": roll, "chaos_factor": cf, "outcome": outcome, "guidance": guidance}
    if outcome == "Altered" and eff_auto_chain:
        res["scene_adjustment"] = _resolve_scene_adjustment_internal(root, scenario=scenario)
    elif outcome == "Interrupted" and eff_auto_chain:
        res["random_event"] = _resolve_random_event_internal(
            root,
            scenario=scenario,
            sdir=sdir,
            use_vault_lists=eff_vault_lists,
            context_only_focus=False,
        )

    if sdir is not None and log_roll:
        _append_roll_log(sdir, res)
    return res


def _load_all_oracle_tables(
    root: Path,
    scenario: str | None = None,
    filter_bundles: bool = True,
) -> dict[str, dict[str, Any]]:
    tables: dict[str, dict[str, Any]] = {}
    search_dirs = [root / "_oracles"]
    enabled_bundles: set[str] | None = None
    if scenario:
        try:
            sdir = _scenario_dir(scenario, str(root))
            search_dirs.append(sdir / "oracles")
            if filter_bundles:
                enabled_bundles = set(load_scenario_oracle_bundles(sdir))
        except ValueError:
            pass

    for odir in search_dirs:
        if not odir.exists():
            continue
        is_scenario_local = odir != (root / "_oracles")
        raw_files = list(odir.glob("*.yaml")) + list(odir.glob("*.yml"))
        parsed_files: list[tuple[int, str, Path, dict[str, Any]]] = []
        for yfile in raw_files:
            data = _read_yaml(yfile)
            if not data:
                continue
            try:
                prio = int(data.get("priority") or 0)
            except (TypeError, ValueError):
                prio = 0
            # Lower priority loads first; higher priority (e.g. drop-in priority: 10) overrides short table names cleanly
            base_tier = -1 if yfile.stem.lower() in ("tavern-oracles", "mythic-core") and prio == 0 else prio
            parsed_files.append((base_tier, yfile.name.lower(), yfile, data))
        parsed_files.sort(key=lambda item: (item[0], item[1]))

        for _, _, yfile, data in parsed_files:
            pack_name = str(data.get("name") or yfile.stem)
            is_bundle = is_oracle_bundle_doc(data, pack_name)
            if (
                not is_scenario_local
                and enabled_bundles is not None
                and is_bundle
                and pack_name not in enabled_bundles
            ):
                continue
            raw_tables = data.get("tables") or {}
            if not isinstance(raw_tables, dict):
                continue
            for tname, tdef in raw_tables.items():
                if not isinstance(tdef, dict):
                    continue
                entries = tdef.get("entries")
                combine = tdef.get("combine")
                if not entries and not (isinstance(combine, list) and len(combine) >= 2):
                    continue
                entry_obj = {
                    "pack": pack_name,
                    "bundle": "bundle" if is_bundle else "",
                    "is_scenario_local": is_scenario_local,
                    "table": tname,
                    "full_name": f"{pack_name}.{tname}",
                    "description": tdef.get("description", ""),
                    "entries": entries or [],
                    "combine": [str(c) for c in combine] if isinstance(combine, list) else None,
                    "pair": bool(tdef.get("pair", False)),
                }
                tables[f"{pack_name}.{tname}"] = entry_obj
                tables[tname] = entry_obj
    return tables


def summarize_active_elements_for_narrator(root: Path, scenario: str) -> dict[str, list[str]]:
    """Return a lean pack -> [table_names] map of enabled theme/elements bundles + scenario-local custom oracles."""
    tables = _load_all_oracle_tables(root, scenario=scenario, filter_bundles=True)
    grouped: dict[str, list[str]] = {}
    seen: set[str] = set()
    for t in tables.values():
        if t["full_name"] in seen:
            continue
        if not t.get("bundle") and not t.get("is_scenario_local"):
            continue
        seen.add(t["full_name"])
        grouped.setdefault(t["pack"], []).append(t["table"])
    return grouped


def _pick_from_entries(entries: list[Any], avoid: set[str] | None = None) -> str:
    items: list[tuple[int, str]] = []
    for item in entries:
        if isinstance(item, dict):
            w = max(1, int(item.get("weight", 1)))
            val = str(item.get("value", ""))
        else:
            w = 1
            val = str(item)
        items.append((w, val))

    pool = [(w, val) for (w, val) in items if not avoid or val not in avoid]
    if not pool:
        pool = items

    total = 0
    weighted: list[tuple[int, str]] = []
    for w, val in pool:
        total += w
        weighted.append((total, val))

    pick = RNG.randint(1, total)
    for cutoff, val in weighted:
        if pick <= cutoff:
            return val
    return weighted[-1][1]


def _recent_oracle_avoids(
    sdir: Path | None,
    target_table_names: set[str],
    max_recent: int = 5,
) -> list[str]:
    """
    Inspect `gm-notes/.roll-log.json` (newest-first) and return recently drawn oracle
    values (and individual `" + "` components of combined/pair rolls) in recency order
    so `roll_oracle` acts like a non-repeating deck instead of drawing back-to-back duplicates.
    """
    if not sdir or max_recent <= 0:
        return []
    log = _read_roll_log(sdir)
    recent_vals: list[str] = []
    norm_targets = {t.lower() for t in target_table_names if t}
    for entry in log:
        if not isinstance(entry, dict) or entry.get("kind") != "oracle":
            continue
        tbl = str(entry.get("table") or "").lower()
        short_tbl = tbl.split(".", 1)[-1]
        if tbl not in norm_targets and short_tbl not in norm_targets:
            continue
        for r in entry.get("rolls") or []:
            text = str(r or "").strip()
            if not text:
                continue
            if text not in recent_vals:
                recent_vals.append(text)
            if " + " in text:
                for part in text.split(" + "):
                    p = part.strip()
                    if p and p not in recent_vals:
                        recent_vals.append(p)
            if len(recent_vals) >= max_recent * 3:
                return recent_vals
    return recent_vals


def _roll_combined_tables(
    tables: dict[str, dict[str, Any]],
    sub_names: list[str],
    count: int,
    recent_avoid: list[str] | None = None,
) -> list[str]:
    sub_tables: list[dict[str, Any]] = []
    for name in sub_names:
        sub = tables.get(name)
        if not sub or not sub.get("entries"):
            raise ValueError(f"Combined oracle sub-table {name!r} not found or empty.")
        sub_tables.append(sub)

    rolls: list[str] = []
    batch_seen_per_table: dict[str, set[str]] = {}
    for _ in range(count):
        parts: list[str] = []
        for sub in sub_tables:
            key = sub["full_name"]
            batch_avoid = batch_seen_per_table.setdefault(key, set())
            entry_count = len(sub["entries"])
            entry_vals = {
                str(e.get("value", "")) if isinstance(e, dict) else str(e)
                for e in sub["entries"]
            }
            sub_recent: set[str] = set()
            if recent_avoid and entry_count > 2:
                cap = min(5, max(1, entry_count // 2))
                for val in recent_avoid:
                    if val in entry_vals:
                        sub_recent.add(val)
                        if len(sub_recent) >= cap:
                            break
            combined_avoid = batch_avoid | sub_recent
            picked = _pick_from_entries(sub["entries"], avoid=combined_avoid)
            batch_avoid.add(picked)
            parts.append(picked)
        rolls.append(" + ".join(parts))
    return rolls


@mcp.tool()
def list_oracles(scenario: str | None = None, vault_path: str | None = None) -> dict[str, Any]:
    """List all available YAML oracle tables in _oracles/ (and optional scenario/oracles/)."""
    root = _vault(vault_path)
    tables = _load_all_oracle_tables(root, scenario)
    seen: set[str] = set()
    listing = []
    for t in tables.values():
        if t["full_name"] in seen:
            continue
        seen.add(t["full_name"])
        listing.append(
            {
                "table": t["table"],
                "full_name": t["full_name"],
                "description": t["description"],
                "entry_count": len(t["combine"]) if t.get("combine") else len(t["entries"]),
            }
        )
    short_names = {item["table"] for item in listing}
    if "meaning_pair" not in short_names and "meaning_action" in tables and "meaning_subject" in tables:
        listing.append(
            {
                "table": "meaning_pair",
                "full_name": "builtin.meaning_pair",
                "description": "Convenience combo rolling meaning_action + meaning_subject together.",
                "entry_count": 2,
            }
        )
    if "description_pair" not in short_names and ("discover_description" in tables or "meaning_description" in tables):
        listing.append(
            {
                "table": "description_pair",
                "full_name": "builtin.description_pair",
                "description": "Convenience combo rolling two distinct description prompts together.",
                "entry_count": 2,
            }
        )
    if "4w_scene_seed" not in short_names:
        listing.append(
            {
                "table": "4w_scene_seed",
                "full_name": "builtin.4w_scene_seed",
                "description": "4W Scene Seeder (Who, What, Where, Why) using active tables.",
                "entry_count": 4,
            }
        )
    return {"tables": listing}


@mcp.tool()
def roll_oracle(
    table_name: str,
    count: int = 1,
    scenario: str | None = None,
    avoid_recent: bool = True,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Roll on any oracle table, pair spark table, combo, or '4w_scene_seed' by name (deprioritizes recently rolled entries like a deck)."""
    root = _vault(vault_path)
    tables = _load_all_oracle_tables(root, scenario)
    n = max(1, min(10, int(count)))
    norm = table_name.strip().lower()

    sdir: Path | None = None
    if scenario:
        try:
            sdir = _scenario_dir(scenario, vault_path)
        except ValueError:
            sdir = None

    t = tables.get(table_name) or tables.get(norm)
    if t is None:
        # Allow explicit direct rolls against installed opt-in bundles even if unchecked in UI dropdown
        all_unfiltered = _load_all_oracle_tables(root, scenario, filter_bundles=False)
        t = all_unfiltered.get(table_name) or all_unfiltered.get(norm)
        if t is not None:
            tables = all_unfiltered
    recent_avoid: list[str] = []
    if avoid_recent and sdir:
        target_keys = {norm}
        if t:
            target_keys.add(str(t.get("full_name") or "").lower())
            target_keys.add(str(t.get("table") or "").lower())
            for sub in t.get("combine") or []:
                target_keys.add(str(sub).lower())
        recent_avoid = _recent_oracle_avoids(sdir, target_keys, max_recent=5)

    if t and t.get("combine"):
        rolls = _roll_combined_tables(tables, t["combine"], n, recent_avoid=recent_avoid)
        res = {"kind": "oracle", "table": t["full_name"], "description": t["description"], "rolls": rolls}
    elif t and t.get("entries") and t.get("pair"):
        rolls = _roll_combined_tables(tables, [t["full_name"], t["full_name"]], n, recent_avoid=recent_avoid)
        res = {"kind": "oracle", "table": t["full_name"], "description": t["description"], "rolls": rolls}
    elif t and t.get("entries"):
        batch_seen: set[str] = set()
        cap = min(5, max(1, len(t["entries"]) // 2)) if len(t["entries"]) > 2 else 0
        hist_cap = set(recent_avoid[:cap]) if cap else set()
        rolls = []
        for _ in range(n):
            picked = _pick_from_entries(t["entries"], avoid=batch_seen | hist_cap)
            batch_seen.add(picked)
            rolls.append(picked)
        res = {"kind": "oracle", "table": t["full_name"], "description": t["description"], "rolls": rolls}
    elif norm in ("4w_scene_seed", "builtin.4w_scene_seed", "4w"):
        rolls = []
        four_w_list = []
        for _ in range(n):
            who = _roll_element_pair(tables, "characters") or _pick_meaning_pair_str(tables, prefer_desc=True)
            what = _pick_meaning_pair_str(tables, prefer_desc=False)
            where = _roll_element_pair(tables, "locations") or _pick_meaning_pair_str(tables, prefer_desc=True)
            why = _roll_element_pair(tables, "character_motivations") or _pick_meaning_pair_str(tables, prefer_desc=False)
            four_w_list.append({"who": who, "what": what, "where": where, "why": why})
            rolls.append(f"Who: {who} | What: {what} | Where: {where} | Why: {why}")
        res = {
            "kind": "oracle",
            "table": "4w_scene_seed",
            "description": "Mythic 2e 4W Scene Seeder (Who, What, Where, Why).",
            "rolls": rolls,
            "four_w": four_w_list[0] if n == 1 else four_w_list,
        }
    elif norm in ("meaning_pair", "builtin.meaning_pair", "meaning"):
        if "meaning_action" in tables and "meaning_subject" in tables:
            rolls = _roll_combined_tables(tables, ["meaning_action", "meaning_subject"], n)
        elif "discover_action" in tables:
            rolls = _roll_combined_tables(tables, ["discover_action", "discover_action"], n)
        else:
            raise ValueError("meaning_action and meaning_subject tables not found in _oracles/.")
        res = {"kind": "oracle", "table": "meaning_pair", "rolls": rolls}
    elif norm in ("action_pair", "builtin.action_pair"):
        if "discover_action" in tables:
            rolls = _roll_combined_tables(tables, ["discover_action", "discover_action"], n)
        elif "meaning_action" in tables and "meaning_subject" in tables:
            rolls = _roll_combined_tables(tables, ["meaning_action", "meaning_subject"], n)
        else:
            raise ValueError("discover_action or meaning_action/meaning_subject tables not found in _oracles/.")
        res = {"kind": "oracle", "table": "action_pair", "rolls": rolls}
    elif norm in ("description_pair", "builtin.description_pair", "desc_pair"):
        src = "discover_description" if "discover_description" in tables else ("meaning_description" if "meaning_description" in tables else None)
        if not src:
            raise ValueError("discover_description or meaning_description table not found in _oracles/.")
        rolls = _roll_combined_tables(tables, [src, src], n)
        res = {"kind": "oracle", "table": "description_pair", "rolls": rolls}
    elif norm in ("action_description_pair", "builtin.action_description_pair"):
        a_src = "discover_action" if "discover_action" in tables else ("meaning_action" if "meaning_action" in tables else None)
        d_src = "discover_description" if "discover_description" in tables else ("meaning_description" if "meaning_description" in tables else None)
        if not a_src or not d_src:
            raise ValueError("Action and Description tables not found in _oracles/.")
        rolls = _roll_combined_tables(tables, [a_src, d_src], n)
        res = {"kind": "oracle", "table": "action_description_pair", "rolls": rolls}
    else:
        available = sorted({v["table"] for v in tables.values()})
        raise ValueError(f"Oracle table {table_name!r} not found. Available: {available}")

    if scenario:
        try:
            _append_roll_log(_scenario_dir(scenario, vault_path), res)
        except ValueError:
            pass
    return res


@mcp.tool()
def roll_dice(
    expression: str,
    scenario: str | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """
    Roll dice with real OS entropy.
    Supports: NdM, keep highest/lowest (2d20kh1, 4d6kl3), exploding (1d6!), Fate/Fudge (4dF), and +/- modifiers.
    """
    expr = expression.replace(" ", "")
    tokens = re.findall(r"[+-]?[^+-]+", expr)
    if not tokens:
        raise ValueError(f"Invalid dice expression: {expression!r}")

    total = 0
    breakdown: list[dict[str, Any]] = []

    for tok in tokens:
        sign = -1 if tok.startswith("-") else 1
        body = tok.lstrip("+-")

        m = re.fullmatch(r"(\d*)d(\d+|[fF])(!)?(?:(kh|kl)(\d+))?", body)
        if m:
            num = int(m.group(1)) if m.group(1) else 1
            sides_raw = m.group(2).lower()
            exploding = bool(m.group(3))
            keep_mode = m.group(4)
            keep_n = int(m.group(5)) if m.group(5) else None

            if num < 1 or num > 100:
                raise ValueError("Dice count must be between 1 and 100.")

            rolls: list[int] = []
            if sides_raw == "f":
                rolls = [RNG.choice([-1, 0, 1]) for _ in range(num)]
            else:
                sides = int(sides_raw)
                if sides < 2 or sides > 1000:
                    raise ValueError("Dice sides must be between 2 and 1000.")
                for _ in range(num):
                    r = RNG.randint(1, sides)
                    rolls.append(r)
                    cap = 0
                    while exploding and r == sides and cap < 10:
                        r = RNG.randint(1, sides)
                        rolls.append(r)
                        cap += 1

            kept = list(rolls)
            if keep_mode and keep_n:
                sorted_r = sorted(rolls, reverse=(keep_mode == "kh"))
                kept = sorted_r[:keep_n]

            subtotal = sign * sum(kept)
            total += subtotal
            breakdown.append({"term": tok, "rolls": rolls, "kept": kept, "subtotal": subtotal})
        elif body.isdigit():
            val = sign * int(body)
            total += val
            breakdown.append({"term": tok, "subtotal": val})
        else:
            raise ValueError(f"Could not parse dice term: {tok!r}")

    res = {"kind": "dice", "expression": expression, "total": total, "breakdown": breakdown}
    if scenario:
        try:
            _append_roll_log(_scenario_dir(scenario, vault_path), res)
        except ValueError:
            pass
    return res


@mcp.tool()
def upsert_oracle_pack(
    pack_slug: str,
    tables: dict[str, dict[str, Any]] | None = None,
    description: str = "",
    scenario: str | None = None,
    merge: bool = True,
    delete: bool = False,
    delete_tables: list[str] | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Create, update, or delete (`delete=True` / `delete_tables=[...]`) a YAML oracle pack for a specific scenario or vault-wide.

    - When `scenario` is provided (recommended for setting-specific tables like pirate sea hazards,
      medieval court intrigue, or sci-fi salvage), writes to `scenarios/<slug>/oracles/<pack_slug>.yaml`
      so those tables appear automatically in that scenario's HUD Oracles dropdown and Narrator context.
    - When `scenario` is omitted, writes to `<vault>/_oracles/<pack_slug>.yaml` (shared across all scenarios).
    - Pass `delete=True` to remove a custom oracle pack file completely, or `delete_tables=['table_a']` to remove specific tables from a pack.
    """
    root = _vault(vault_path)
    clean_pack = _slugify(pack_slug)
    if not clean_pack:
        raise ValueError("A non-empty pack_slug is required.")
    if scenario:
        sdir = _scenario_dir(scenario, vault_path)
        target_dir = sdir / "oracles"
        scope = f"scenario:{sdir.name}"
    else:
        sdir = None
        target_dir = root / "_oracles"
        scope = "vault"

    target_path = target_dir / f"{clean_pack}.yaml"

    if delete:
        if sdir is None and clean_pack == "tavern-oracles":
            raise ValueError("Cannot delete the core 'tavern-oracles' table file.")
        if not target_path.exists():
            raise ValueError(f"Oracle pack not found: {target_path}")
        target_path.unlink()
        git_status = _git_commit_quiet(root, f"Delete oracle pack: {clean_pack} ({scope})")
        return {"ok": True, "deleted": True, "pack": clean_pack, "scope": scope, "path": str(target_path), "git": git_status}

    if not delete_tables and (not isinstance(tables, dict) or not tables):
        raise ValueError("`tables` must be a non-empty mapping of table_name -> table_definition (unless delete=True or delete_tables is set).")

    target_dir.mkdir(parents=True, exist_ok=True)

    existing: dict[str, Any] = _read_yaml(target_path) if ((merge or delete_tables) and target_path.exists()) else {}
    merged_tables: dict[str, dict[str, Any]] = {}
    if isinstance(existing.get("tables"), dict):
        for k, v in existing["tables"].items():
            if isinstance(v, dict):
                merged_tables[str(k)] = dict(v)

    for del_name in delete_tables or []:
        norm_del = re.sub(r"[^a-z0-9_]+", "_", str(del_name or "").strip().lower()).strip("_")
        merged_tables.pop(norm_del, None)

    tables = tables or {}

    # Validate incoming tables before writing
    normalized_incoming: dict[str, dict[str, Any]] = {}
    for raw_name, tdef in tables.items():
        tname = re.sub(r"[^a-z0-9_]+", "_", str(raw_name or "").strip().lower()).strip("_")
        if not tname:
            raise ValueError(f"Invalid oracle table name: {raw_name!r}")
        if not isinstance(tdef, dict):
            raise ValueError(f"Table '{tname}' must be a dict definition.")

        raw_entries = tdef.get("entries")
        raw_combine = tdef.get("combine")
        clean_obj: dict[str, Any] = {}
        desc = str(tdef.get("description") or "").strip()
        if desc:
            clean_obj["description"] = desc
        if tdef.get("pair"):
            clean_obj["pair"] = True

        if raw_combine is not None:
            if not isinstance(raw_combine, list) or len(raw_combine) < 2:
                raise ValueError(f"Table '{tname}' `combine` must be a list of at least 2 table names.")
            clean_combine = [str(c).strip() for c in raw_combine if str(c).strip()]
            if len(clean_combine) < 2:
                raise ValueError(f"Table '{tname}' `combine` must contain at least 2 non-empty table names.")
            clean_obj["combine"] = clean_combine
        elif raw_entries is not None:
            if not isinstance(raw_entries, list) or not raw_entries:
                raise ValueError(f"Table '{tname}' `entries` must be a non-empty list.")
            clean_entries: list[Any] = []
            for item in raw_entries:
                if isinstance(item, dict):
                    val = str(item.get("value") or "").strip()
                    if not val:
                        raise ValueError(f"Table '{tname}' has a weighted entry with an empty `value`.")
                    w = int(item.get("weight", 1))
                    if w < 1:
                        raise ValueError(f"Table '{tname}' weight must be >= 1.")
                    clean_entries.append({"weight": w, "value": val})
                else:
                    val = str(item or "").strip()
                    if not val:
                        raise ValueError(f"Table '{tname}' contains an empty entry.")
                    clean_entries.append(val)
            clean_obj["entries"] = clean_entries
        else:
            raise ValueError(f"Table '{tname}' must specify either `entries` or `combine`.")

        normalized_incoming[tname] = clean_obj

    merged_tables.update(normalized_incoming)

    # Verify all `combine` references resolve against either this pack or existing loaded tables
    existing_loaded = _load_all_oracle_tables(root, scenario=sdir.name if sdir else None, filter_bundles=False)
    known_names = set(existing_loaded.keys()) | set(merged_tables.keys()) | {f"{clean_pack}.{k}" for k in merged_tables}
    for tname, tdef in merged_tables.items():
        if "combine" in tdef:
            missing = [ref for ref in tdef["combine"] if ref not in known_names]
            if missing:
                raise ValueError(
                    f"Table '{tname}' `combine` references unknown table(s): {', '.join(missing)}"
                )

    final_desc = description.strip() or str(existing.get("description") or f"Custom oracle tables ({clean_pack}).")
    doc: dict[str, Any] = {
        "name": clean_pack,
        "description": final_desc,
        "tables": merged_tables,
    }
    _write_yaml(target_path, doc)
    git_status = _git_commit_quiet(root, f"Upsert oracle pack: {clean_pack} ({scope})")

    summary = [
        {
            "table": k,
            "full_name": f"{clean_pack}.{k}",
            "description": v.get("description", ""),
            "entry_count": len(v.get("entries") or []),
            "pair": bool(v.get("pair", False)),
            "combine": v.get("combine"),
        }
        for k, v in merged_tables.items()
    ]
    return {
        "ok": True,
        "pack": clean_pack,
        "scope": scope,
        "path": str(target_path),
        "tables": summary,
        "git": git_status,
    }


@mcp.tool()
def export_oracle_pack(
    pack_slugs: list[str] | None = None,
    scenario: str | None = None,
    export_name: str = "custom-oracles",
    author: str = "",
    license_name: str = "MIT",
    attribution: str = "",
    description: str = "",
    save_file: bool = True,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Export one or more YAML oracle files into a single shareable `.oraclepack.json` bundle."""
    root = _vault(vault_path)
    clean_slug = _slugify(export_name)
    search_dirs: list[Path] = []
    if scenario:
        sdir = _scenario_dir(scenario, vault_path)
        if (sdir / "oracles").exists():
            search_dirs.append(sdir / "oracles")
    if (root / "_oracles").exists():
        search_dirs.append(root / "_oracles")

    wanted = {_slugify(s) for s in pack_slugs if str(s).strip()} if pack_slugs else None
    files_out: list[dict[str, Any]] = []
    seen_files: set[str] = set()
    for d in search_dirs:
        for yfile in sorted(list(d.glob("*.yaml")) + list(d.glob("*.yml")), key=lambda p: p.name.lower()):
            data = _read_yaml(yfile)
            if not data or not isinstance(data.get("tables"), dict):
                continue
            p_slug = _slugify(str(data.get("name") or yfile.stem))
            if wanted is not None and p_slug not in wanted and _slugify(yfile.stem) not in wanted:
                continue
            fname = f"{yfile.stem}.yaml"
            if fname in seen_files:
                continue
            seen_files.add(fname)
            files_out.append({"filename": fname, "data": data})

    if not files_out:
        raise ValueError("No matching oracle YAML files found to export.")

    payload: dict[str, Any] = {
        "format": "tavern-lite-oracle-pack",
        "version": "1.0.0",
        "slug": clean_slug,
        "name": export_name.strip() or clean_slug,
        "author": author.strip(),
        "license": license_name.strip(),
        "attribution": attribution.strip(),
        "description": description.strip() or f"Exported Tavern-Lite oracle pack ({len(files_out)} file(s)).",
        "files": files_out,
    }
    pack_json = json.dumps(payload, indent=2, ensure_ascii=False)
    saved_path: str | None = None
    if save_file:
        exports_dir = root / "_oracles" / "exports"
        exports_dir.mkdir(parents=True, exist_ok=True)
        out_path = exports_dir / f"{clean_slug}.oraclepack.json"
        out_path.write_text(pack_json + "\n", encoding="utf-8")
        saved_path = str(out_path)

    return {
        "ok": True,
        "slug": clean_slug,
        "file_count": len(files_out),
        "saved_path": saved_path,
        "pack_json": pack_json,
    }


MAX_PACK_JSON_BYTES = 10 * 1024 * 1024


@mcp.tool()
def import_oracle_pack(
    pack_json: str,
    target_scenario: str | None = None,
    overwrite: bool = True,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Import a `.oraclepack.json` bundle (such as a drop-in Mythic or genre oracle pack) into `_oracles/` or `scenarios/<slug>/oracles/`."""
    root = _vault(vault_path)
    raw = pack_json.strip()
    # Allow passing a file path to a local .oraclepack.json file directly
    if raw and not raw.startswith("{") and Path(raw).expanduser().is_file():
        p_file = Path(raw).expanduser()
        if p_file.stat().st_size > MAX_PACK_JSON_BYTES:
            raise ValueError("Oracle pack file exceeds 10 MiB safety limit.")
        raw = p_file.read_text(encoding="utf-8")
    if len(raw.encode("utf-8")) > MAX_PACK_JSON_BYTES:
        raise ValueError("Oracle pack payload exceeds 10 MiB safety limit.")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid .oraclepack.json JSON: {exc}") from exc

    if not isinstance(parsed, dict) or parsed.get("format") != "tavern-lite-oracle-pack":
        raise ValueError("Invalid oracle pack format (expected `format: 'tavern-lite-oracle-pack'`).")
    files = parsed.get("files")
    if not isinstance(files, list) or not files:
        raise ValueError("Oracle pack contains no `files`.")

    if target_scenario:
        sdir = _scenario_dir(target_scenario, vault_path)
        dest_dir = sdir / "oracles"
        scope = f"scenario:{sdir.name}"
    else:
        dest_dir = root / "_oracles"
        scope = "vault"
    dest_dir.mkdir(parents=True, exist_ok=True)

    installed: list[str] = []
    skipped: list[str] = []
    attribution = str(parsed.get("attribution") or "").strip()
    for item in files:
        if not isinstance(item, dict):
            continue
        raw_fname = str(item.get("filename") or "").strip()
        data = item.get("data")
        if not raw_fname or not isinstance(data, dict) or not isinstance(data.get("tables"), dict):
            continue
        stem = _slugify(Path(raw_fname).stem)
        out_file = (dest_dir / f"{stem}.yaml").resolve()
        if not out_file.is_relative_to(dest_dir.resolve()):
            continue
        if out_file.exists() and not overwrite:
            skipped.append(out_file.name)
            continue
        header = f"# {attribution}\n" if attribution else ""
        yaml_body = yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
        out_file.write_text(header + yaml_body, encoding="utf-8")
        installed.append(out_file.name)

    if not installed and not skipped:
        raise ValueError("No valid oracle YAML definitions found in pack.")

    git_status = _git_commit_quiet(root, f"Import oracle pack: {parsed.get('slug', 'pack')} ({scope})")
    return {
        "ok": True,
        "slug": parsed.get("slug"),
        "name": parsed.get("name"),
        "scope": scope,
        "installed_files": installed,
        "skipped_files": skipped,
        "license": parsed.get("license"),
        "attribution": attribution,
        "git": git_status,
    }


# ---------------------------------------------------------------------------
