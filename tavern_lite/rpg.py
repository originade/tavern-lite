from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from .core import (
    ALL_FEATURE_IDS,
    RNG,
    _append_roll_log,
    _read_yaml,
    _render_markdown,
    _scenario_dir,
    _slugify,
    _split_frontmatter,
    _sync_fts_index,
    _vault,
    _write_yaml,
    mcp,
    resolve_scenario_features,
)
from .oracles import roll_dice

def _load_ruleset(root: Path, ruleset_name: str | None, sdir: Path | None = None) -> dict[str, Any]:
    # Check scenario-local ruleset.yaml first
    if sdir and (sdir / "ruleset.yaml").exists():
        local_rs = _read_yaml(sdir / "ruleset.yaml")
        if local_rs and (not ruleset_name or local_rs.get("name") == ruleset_name):
            return local_rs

    rdir = root / "_rulesets"
    if ruleset_name and rdir.exists():
        cand = rdir / f"{_slugify(ruleset_name)}.yaml"
        if cand.exists():
            return _read_yaml(cand)
        for p in sorted(rdir.glob("*.yaml")) + sorted(rdir.glob("*.yml")):
            data = _read_yaml(p)
            if str(data.get("name", "")).lower() == ruleset_name.lower() or p.stem.lower() == ruleset_name.lower():
                return data

    # Fallback default ruleset
    default_path = rdir / "slice-of-life-lite.yaml"
    if default_path.exists():
        return _read_yaml(default_path)
    return {
        "name": "slice-of-life-lite",
        "display_name": "Slice of Life (Lite)",
        "dice_formula": "2d6",
        "tiers": [
            {"min": 10, "label": "Smooth Success"},
            {"min": 7, "label": "Mixed / Subtle Friction"},
            {"min": -99, "label": "Complication"},
        ],
        "default_stats": {"charm": 1, "empathy": 1, "composure": 0, "resourcefulness": 0},
        "default_tracks": {
            "energy": {"current": 5, "max": 5},
            "social_battery": {"current": 5, "max": 5},
            "stress": {"current": 0, "max": 6},
        },
    }


def _list_sheets_internal(sdir: Path) -> list[dict[str, Any]]:
    shdir = sdir / "sheets"
    if not shdir.exists():
        return []
    sheets = []
    for p in sorted(shdir.glob("*.yaml")) + sorted(shdir.glob("*.yml")):
        data = _read_yaml(p)
        data.setdefault("slug", p.stem)
        data.setdefault("name", p.stem.replace("-", " ").title())
        sheets.append(data)
    return sheets


@mcp.tool()
def list_rulesets(vault_path: str | None = None) -> dict[str, Any]:
    """List all pluggable solo-RPG rulesets available in _rulesets/."""
    root = _vault(vault_path)
    rdir = root / "_rulesets"
    items = []
    if rdir.exists():
        for p in sorted(rdir.glob("*.yaml")) + sorted(rdir.glob("*.yml")):
            data = _read_yaml(p)
            items.append(
                {
                    "name": data.get("name", p.stem),
                    "display_name": data.get("display_name", p.stem),
                    "description": data.get("description", ""),
                    "dice_formula": data.get("dice_formula", "2d6"),
                    "default_stats": data.get("default_stats", {}),
                    "default_tracks": data.get("default_tracks", {}),
                }
            )
    return {"rulesets": items}


@mcp.tool()
def list_sheets(scenario: str, vault_path: str | None = None) -> dict[str, Any]:
    """List all character sheets (stats, tracks, inventory, abilities, conditions) in a scenario."""
    sdir = _scenario_dir(scenario, vault_path)
    return {"scenario": sdir.name, "sheets": _list_sheets_internal(sdir)}


@mcp.tool()
def get_sheet(scenario: str, character: str, vault_path: str | None = None) -> dict[str, Any]:
    """Read a character's structured sheet from scenarios/<slug>/sheets/<character>.yaml."""
    sdir = _scenario_dir(scenario, vault_path)
    slug = _slugify(character)
    path = sdir / "sheets" / f"{slug}.yaml"
    if not path.exists():
        raise ValueError(f"Character sheet not found: {slug}")
    data = _read_yaml(path)
    data.setdefault("slug", slug)
    return data


@mcp.tool()
def upsert_sheet(
    scenario: str,
    character: str,
    name: str | None = None,
    ruleset: str | None = None,
    stats: dict[str, int] | None = None,
    tracks: dict[str, dict[str, int]] | None = None,
    inventory: list[str] | None = None,
    abilities: list[str] | None = None,
    conditions: list[str] | None = None,
    notes: str | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """
    Create or update a character sheet. New sheets automatically seed default stats/tracks
    from the scenario's active ruleset (or the specified ruleset).
    """
    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)
    slug = _slugify(character)
    path = sdir / "sheets" / f"{slug}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)

    scenario_fm, _ = (
        _split_frontmatter((sdir / "scenario.md").read_text(encoding="utf-8"))
        if (sdir / "scenario.md").exists()
        else ({}, "")
    )
    active_rs_name = ruleset or str(scenario_fm.get("ruleset") or "slice-of-life-lite")
    rs_def = _load_ruleset(root, active_rs_name, sdir=sdir)

    if path.exists():
        sheet = _read_yaml(path)
    else:
        sheet = {
            "slug": slug,
            "name": name or character.strip(),
            "ruleset": rs_def.get("name", active_rs_name),
            "stats": dict(rs_def.get("default_stats") or {}),
            "tracks": {
                k: {"current": int(v.get("current", 0)), "max": int(v.get("max", 5))}
                for k, v in (rs_def.get("default_tracks") or {}).items()
                if isinstance(v, dict)
            },
            "inventory": [],
            "abilities": [],
            "conditions": [],
            "notes": "",
        }

    if name is not None:
        sheet["name"] = name
    if ruleset is not None:
        sheet["ruleset"] = ruleset
    if stats is not None:
        sheet["stats"] = {**sheet.get("stats", {}), **{str(k): int(v) for k, v in stats.items()}}
    if tracks is not None:
        merged_tracks = dict(sheet.get("tracks") or {})
        for tk, tv in tracks.items():
            if isinstance(tv, dict):
                mx = max(1, int(tv.get("max", merged_tracks.get(tk, {}).get("max", 5))))
                cur = max(0, min(mx, int(tv.get("current", mx))))
                merged_tracks[tk] = {"current": cur, "max": mx}
        sheet["tracks"] = merged_tracks
    if inventory is not None:
        sheet["inventory"] = list(inventory)
    if abilities is not None:
        sheet["abilities"] = list(abilities)
    if conditions is not None:
        sheet["conditions"] = list(conditions)
    if notes is not None:
        sheet["notes"] = notes

    _write_yaml(path, sheet)
    return sheet


@mcp.tool()
def adjust_track(
    scenario: str,
    character: str,
    track_name: str,
    delta: int | None = None,
    set_value: int | None = None,
    max_value: int | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Deterministically adjust a character sheet track/meter (e.g., energy, stress, hp, spell_slots)."""
    sdir = _scenario_dir(scenario, vault_path)
    slug = _slugify(character)
    path = sdir / "sheets" / f"{slug}.yaml"
    if not path.exists():
        raise ValueError(f"Character sheet not found: {slug}")

    sheet = _read_yaml(path)
    tracks = sheet.setdefault("tracks", {})
    key = track_name.strip().lower().replace(" ", "_")
    entry = tracks.get(key) or {"current": 0, "max": max_value or 5}
    if max_value is not None:
        entry["max"] = max(1, int(max_value))
    mx = int(entry.get("max", 5))
    cur = int(entry.get("current", 0))
    if set_value is not None:
        cur = int(set_value)
    elif delta is not None:
        cur = cur + int(delta)
    entry["current"] = max(0, min(mx, cur))
    tracks[key] = entry
    _write_yaml(path, sheet)
    return {"character": slug, "track": key, "value": entry, "sheet": sheet}


@mcp.tool()
def modify_inventory(
    scenario: str,
    character: str,
    add: list[str] | None = None,
    remove: list[str] | None = None,
    add_conditions: list[str] | None = None,
    remove_conditions: list[str] | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Add or remove items from a character sheet's inventory and/or conditions."""
    sdir = _scenario_dir(scenario, vault_path)
    slug = _slugify(character)
    path = sdir / "sheets" / f"{slug}.yaml"
    if not path.exists():
        raise ValueError(f"Character sheet not found: {slug}")

    sheet = _read_yaml(path)
    inv = list(sheet.get("inventory") or [])
    for item in add or []:
        if item.strip() and item.strip() not in inv:
            inv.append(item.strip())
    for item in remove or []:
        inv = [x for x in inv if x.lower() != item.strip().lower()]
    sheet["inventory"] = inv

    conds = list(sheet.get("conditions") or [])
    for c in add_conditions or []:
        if c.strip() and c.strip() not in conds:
            conds.append(c.strip())
    for c in remove_conditions or []:
        conds = [x for x in conds if x.lower() != c.strip().lower()]
    sheet["conditions"] = conds

    _write_yaml(path, sheet)
    return {"character": slug, "inventory": inv, "conditions": conds, "sheet": sheet}


@mcp.tool()
def resolve_check(
    scenario: str,
    character: str | None = None,
    stat: str | None = None,
    modifier: int = 0,
    dc: int | None = None,
    advantage: str = "none",
    formula_override: str | None = None,
    label: str = "",
    vault_path: str | None = None,
) -> dict[str, Any]:
    """
    Resolve a skill/stat/vibe check deterministically using the scenario's active ruleset
    and character sheet stats (supports PbtA 2d6 tiers, d20 vs DC + adv/disadv, Fate 4dF, or custom YAML).
    """
    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)
    scenario_fm, _ = (
        _split_frontmatter((sdir / "scenario.md").read_text(encoding="utf-8"))
        if (sdir / "scenario.md").exists()
        else ({}, "")
    )
    rs_name = str(scenario_fm.get("ruleset") or "slice-of-life-lite")

    stat_val = 0
    char_display = character
    if character:
        sh_path = sdir / "sheets" / f"{_slugify(character)}.yaml"
        if sh_path.exists():
            sh = _read_yaml(sh_path)
            char_display = sh.get("name", character)
            if sh.get("ruleset"):
                rs_name = str(sh["ruleset"])
            if stat:
                for k, v in (sh.get("stats") or {}).items():
                    if k.lower() == stat.strip().lower():
                        stat_val = int(v)
                        break

    rs = _load_ruleset(root, rs_name, sdir=sdir)
    adv = advantage.strip().lower()
    if formula_override:
        base_formula = formula_override
    elif adv == "advantage" and rs.get("advantage_formula"):
        base_formula = str(rs["advantage_formula"])
    elif adv == "disadvantage" and rs.get("disadvantage_formula"):
        base_formula = str(rs["disadvantage_formula"])
    elif adv == "advantage" and str(rs.get("dice_formula", "")) == "2d6":
        base_formula = "3d6kh2"
    elif adv == "disadvantage" and str(rs.get("dice_formula", "")) == "2d6":
        base_formula = "3d6kl2"
    else:
        base_formula = str(rs.get("dice_formula") or "2d6")

    roll_res = roll_dice(base_formula)
    raw_total = int(roll_res["total"])
    total_mod = stat_val + int(modifier)
    final_total = raw_total + total_mod

    outcome = "Rolled"
    guidance = ""
    tiers = rs.get("tiers") or []
    target_dc = dc if dc is not None else rs.get("default_dc")

    # Check crit nat rules (e.g., d20)
    crit_s = rs.get("crit_success_nat")
    crit_f = rs.get("crit_fail_nat")
    first_kept = (
        roll_res["breakdown"][0].get("kept", [None])[0]
        if roll_res.get("breakdown") and isinstance(roll_res["breakdown"][0], dict)
        else None
    )

    if crit_s is not None and first_kept == crit_s and len(roll_res["breakdown"][0].get("kept", [])) == 1:
        outcome = "Critical Success"
        guidance = "Natural peak roll — extraordinary success!"
    elif crit_f is not None and first_kept == crit_f and len(roll_res["breakdown"][0].get("kept", [])) == 1:
        outcome = "Critical Failure"
        guidance = "Natural 1 — immediate snag or twist."
    elif tiers:
        for t in sorted(tiers, key=lambda x: int(x.get("min", -999)), reverse=True):
            if final_total >= int(t.get("min", -999)):
                outcome = str(t.get("label", "Result"))
                guidance = str(t.get("guidance", ""))
                break
    elif target_dc is not None:
        if final_total >= int(target_dc):
            outcome = f"Success (vs DC {target_dc})"
        else:
            outcome = f"Failure (vs DC {target_dc})"

    result = {
        "kind": "check",
        "label": label or (f"{char_display or 'Check'}: {stat}" if stat else "Ruleset Check"),
        "ruleset": rs.get("name", rs_name),
        "character": char_display,
        "stat": stat,
        "stat_value": stat_val,
        "modifier": int(modifier),
        "advantage": adv,
        "formula": base_formula,
        "raw_roll": raw_total,
        "breakdown": roll_res["breakdown"],
        "total": final_total,
        "dc": target_dc,
        "outcome": outcome,
        "guidance": guidance,
    }
    _append_roll_log(sdir, result)
    return result


@mcp.tool()
def upsert_ruleset(
    slug: str,
    display_name: str = "",
    dice_formula: str = "2d6",
    description: str = "",
    tiers: list[dict[str, Any]] | None = None,
    default_dc: int | None = None,
    advantage_formula: str | None = None,
    disadvantage_formula: str | None = None,
    crit_success_nat: int | None = None,
    crit_fail_nat: int | None = None,
    default_stats: dict[str, int] | None = None,
    default_tracks: dict[str, dict[str, int]] | None = None,
    scenario_local: str | None = None,
    activate_for_scenario: str | None = None,
    delete: bool = False,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Create, update, or delete (`delete=True`) a pluggable RPG ruleset YAML (`_rulesets/<slug>.yaml` or scenario-local `ruleset.yaml`).

    Validates all dice formulas (`dice_formula`, `advantage_formula`, `disadvantage_formula`), configures
    tier bands (`[{"min": 10, "label": "Strong Hit", "guidance": "..."}]`) or `default_dc`, default stats/tracks,
    and optionally activates the ruleset (+ `rpg` feature module) on `activate_for_scenario`.
    """
    root = _vault(vault_path)
    clean_slug = _slugify(slug)
    if not clean_slug:
        raise ValueError("A non-empty ruleset slug is required.")

    if delete:
        if scenario_local:
            sdir_local = _scenario_dir(scenario_local, vault_path)
            target = sdir_local / "ruleset.yaml"
        else:
            if clean_slug == "slice-of-life-lite":
                raise ValueError("Cannot delete the built-in fallback ruleset 'slice-of-life-lite'.")
            target = (root / "_rulesets" / f"{clean_slug}.yaml").resolve()
        if not target.exists():
            raise ValueError(f"Ruleset not found: {clean_slug}")
        target.unlink()
        return {"ok": True, "deleted": True, "slug": clean_slug, "path": str(target)}

    # Validate dice formulas upfront
    roll_dice(dice_formula)
    if advantage_formula:
        roll_dice(advantage_formula)
    if disadvantage_formula:
        roll_dice(disadvantage_formula)

    rs_doc: dict[str, Any] = {
        "name": clean_slug,
        "display_name": display_name.strip() or clean_slug.replace("-", " ").title(),
        "description": description.strip(),
        "dice_formula": dice_formula.strip(),
    }
    if advantage_formula:
        rs_doc["advantage_formula"] = advantage_formula.strip()
    if disadvantage_formula:
        rs_doc["disadvantage_formula"] = disadvantage_formula.strip()
    if crit_success_nat is not None:
        rs_doc["crit_success_nat"] = int(crit_success_nat)
    if crit_fail_nat is not None:
        rs_doc["crit_fail_nat"] = int(crit_fail_nat)
    if tiers:
        norm_tiers = []
        for t in tiers:
            if not isinstance(t, dict) or "min" not in t or "label" not in t:
                raise ValueError("Each tier must be a dict with 'min' (int) and 'label' (str).")
            entry_t: dict[str, Any] = {"min": int(t["min"]), "label": str(t["label"]).strip()}
            if t.get("guidance"):
                entry_t["guidance"] = str(t["guidance"]).strip()
            norm_tiers.append(entry_t)
        norm_tiers.sort(key=lambda x: x["min"], reverse=True)
        rs_doc["tiers"] = norm_tiers
    elif default_dc is not None:
        rs_doc["default_dc"] = int(default_dc)
    else:
        rs_doc["tiers"] = [
            {"min": 10, "label": "Strong Success"},
            {"min": 7, "label": "Mixed Success / Cost"},
            {"min": -99, "label": "Complication"},
        ]

    rs_doc["default_stats"] = (
        {str(k).strip(): int(v) for k, v in default_stats.items()}
        if isinstance(default_stats, dict)
        else {}
    )
    norm_tracks: dict[str, dict[str, int]] = {}
    if isinstance(default_tracks, dict):
        for tk, tv in default_tracks.items():
            key = str(tk).strip().lower().replace(" ", "_")
            if isinstance(tv, dict):
                mx = max(1, int(tv.get("max", 5)))
                cur = max(0, min(mx, int(tv.get("current", mx))))
                norm_tracks[key] = {"current": cur, "max": mx}
            elif isinstance(tv, (int, float)):
                mx = max(1, int(tv))
                norm_tracks[key] = {"current": mx, "max": mx}
    rs_doc["default_tracks"] = norm_tracks

    if scenario_local:
        sdir_local = _scenario_dir(scenario_local, vault_path)
        out_path = sdir_local / "ruleset.yaml"
    else:
        rdir = root / "_rulesets"
        rdir.mkdir(parents=True, exist_ok=True)
        out_path = rdir / f"{clean_slug}.yaml"
    _write_yaml(out_path, rs_doc)

    target_scen = activate_for_scenario or scenario_local
    activated_on: str | None = None
    if target_scen:
        sdir = _scenario_dir(target_scen, vault_path)
        scen_path = sdir / "scenario.md"
        fm, sbody = _split_frontmatter(scen_path.read_text(encoding="utf-8")) if scen_path.exists() else ({}, "")
        fm["ruleset"] = clean_slug
        cur_feats = set(resolve_scenario_features(fm))
        if "rpg" not in cur_feats:
            cur_feats.add("rpg")
            fm["features"] = [f for f in ALL_FEATURE_IDS if f in cur_feats]
        scen_path.write_text(_render_markdown(fm, sbody), encoding="utf-8")
        _sync_fts_index(root).close()
        activated_on = sdir.name

    return {
        "ok": True,
        "slug": clean_slug,
        "path": str(out_path),
        "ruleset": rs_doc,
        "activated_for_scenario": activated_on,
    }


# ---------------------------------------------------------------------------
