from __future__ import annotations

import json
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from .core import (
    ALL_FEATURE_IDS,
    ALL_ORACLE_TOGGLE_IDS,
    FEATURE_MODULES,
    FEATURE_PRESETS,
    ORACLE_CONFIG_PRESETS,
    ORACLE_TOGGLES,
    _active_session_path,
    _config_file,
    _data_dir,
    _ensure_vault_initialized,
    _expand_path,
    _extract_gm_secrets,
    _git_commit_quiet,
    _read_config,
    _read_yaml,
    _render_markdown,
    _resolve_default_vault,
    _scenario_dir,
    _slugify,
    _split_frontmatter,
    _sync_fts_index,
    _vault,
    _write_config,
    _write_yaml,
    discover_oracle_bundles,
    get_visible_feature_modules,
    get_visible_feature_presets,
    is_addon_enabled,
    list_addons_status,
    mcp,
    normalize_oracle_preset_name,
    normalize_preset_name,
    resolve_oracle_bundles,
    resolve_oracle_config,
    resolve_scenario_features,
    set_addon_enabled,
    update_chat_preferences,
)
from .craft import apply_craft_mutation, list_available_styles, resolve_active_craft, summarize_packs_for_ui
from .lorebook import upsert_entry
from .rpg import _list_sheets_internal


@mcp.tool()
def list_scenarios(vault_path: str | None = None) -> dict[str, Any]:
    """List all scenarios in the RP vault with their current living-world state, features, and counts."""
    root = _vault(vault_path)
    sroot = root / "scenarios"
    results = []
    if sroot.exists():
        for child in sorted(sroot.iterdir()):
            if not child.is_dir() or child.name.startswith("."):
                continue
            state = _read_yaml(child / "state.yaml")
            fm, _ = (
                _split_frontmatter((child / "scenario.md").read_text(encoding="utf-8"))
                if (child / "scenario.md").exists()
                else ({}, "")
            )
            cast_count = len(list((child / "cast").glob("*.md"))) if (child / "cast").exists() else 0
            lore_count = len(list((child / "lore").glob("*.md"))) if (child / "lore").exists() else 0
            thread_count = len(list((child / "threads").glob("*.md"))) if (child / "threads").exists() else 0
            sheet_count = len(list((child / "sheets").glob("*.yaml"))) if (child / "sheets").exists() else 0
            sessions = sorted((child / "sessions").glob("session-*.md")) if (child / "sessions").exists() else []
            results.append(
                {
                    "slug": child.name,
                    "title": fm.get("title", child.name),
                    "genre": fm.get("genre", "slice-of-life"),
                    "style": fm.get("style", "slice-of-life-default"),
                    "ruleset": fm.get("ruleset", "slice-of-life-lite"),
                    "features": resolve_scenario_features(fm),
                    "status": fm.get("status", "active"),
                    "in_world_clock": {
                        "date": state.get("date"),
                        "day_of_week": state.get("day_of_week"),
                        "time": state.get("time"),
                        "weather": state.get("weather"),
                        "location": state.get("location"),
                    },
                    "counts": {
                        "cast": cast_count,
                        "lore": lore_count,
                        "threads": thread_count,
                        "sheets": sheet_count,
                        "sessions": len(sessions),
                    },
                    "active_session": state.get("active_session") or (f"sessions/{sessions[-1].name}" if sessions else None),
                }
            )
    return {"vault": str(root), "scenarios": results}


@mcp.tool()
def create_scenario(
    slug: str,
    title: str,
    premise: str,
    preset: str = "barebones",
    features: list[str] | None = None,
    style: str = "slice-of-life-default",
    craft_packs: list[str] | None = None,
    enable_craft_modules: list[str] | None = None,
    genre: str = "slice-of-life",
    ruleset: str = "slice-of-life-lite",
    visual_style: str | None = None,
    tone: str = "grounded, character-driven, warm with realistic friction",
    start_date: str = "2026-10-13",
    day_of_week: str = "Tuesday",
    start_time: str = "08:30",
    weather: str = "cool and overcast",
    location: str = "Home",
    chaos_factor: int = 5,
    present_cast: list[str] | None = None,
    upcoming_events: list[str] | None = None,
    authors_note_content: str | None = None,
    entries: list[dict[str, Any]] | None = None,
    start_session_title: str | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Create a new scenario folder inside the RP vault, optionally bootstrapping initial Cast/Lore/Thread cards and Session 1 in a single call.

    Defaults to `preset='barebones'` (Story + Cast/Lore + Author's Note + Craft Packs).
    Other presets: `'living-world'` (+ clocks, calendar, Scene Digests, Cold Clue Ledger, async Clerk & backdrops)
    and `'solo-rpg'` (+ oracles, Chaos Factor & character sheets), plus `'life-sim'` when the optional Life-Sim Add-On is enabled.
    Pass `entries=[{"category": "cast", "title": "...", "body": "...", "frontmatter": {...}, "gm_secrets": "..."}, ...]`
    and `start_session_title="Session 1"` to scaffold an entire scenario in 1 tool call.
    """
    root = _vault(vault_path)
    clean_slug = _slugify(slug)
    sdir = root / "scenarios" / clean_slug
    if sdir.exists():
        raise ValueError(f"Scenario already exists: {clean_slug}")

    for sub in ["cast", "lore", "threads", "sessions", "chronicle", "gm-notes", "oracles", "sheets"]:
        (sdir / sub).mkdir(parents=True, exist_ok=True)

    clean_preset = normalize_preset_name(preset or "barebones")
    if features is not None:
        wanted = {str(f).strip().lower() for f in features}
        active_features = [f for f in ALL_FEATURE_IDS if f in wanted]
    elif clean_preset in FEATURE_PRESETS:
        active_features = list(FEATURE_PRESETS[clean_preset]["features"])
    else:
        active_features = list(FEATURE_PRESETS["barebones"]["features"])

    resolved_default_craft = resolve_active_craft(root, {})
    chosen_packs = craft_packs if craft_packs is not None else resolved_default_craft["active_packs"]

    fm: dict[str, Any] = {
        "type": "scenario",
        "title": title,
        "slug": clean_slug,
        "preset": clean_preset if clean_preset in FEATURE_PRESETS else "custom",
        "features": active_features,
        "style": style,
        "craft_packs": chosen_packs,
        "recent_turns": 12,
        "genre": genre,
        "status": "active",
        "created": datetime.now().strftime("%Y-%m-%d"),
    }
    if visual_style and visual_style.strip():
        fm["visual_style"] = visual_style.strip()
    if "rpg" in active_features:
        fm["ruleset"] = ruleset
    if enable_craft_modules:
        apply_craft_mutation(root, fm, enable_craft_modules=enable_craft_modules)

    scenario_md = _render_markdown(
        fm,
        (
            f"# {title}\n\n"
            f"## Premise & Setting\n{premise.strip()}\n\n"
            f"## Tone & Themes\n{tone.strip()}\n\n"
            "## Guardrails & Boundaries\n"
            "- Never speak, act, or decide emotions for the player character.\n"
            "- Respect each NPC's Knowledge Boundary — characters only know what they witnessed or were told.\n"
            "- Follow the active style preset's turn-length discipline unless overridden in `authors-note.md`.\n"
        ),
    )
    (sdir / "scenario.md").write_text(scenario_md, encoding="utf-8")

    state = {
        "date": start_date,
        "day_of_week": day_of_week,
        "time": start_time,
        "weather": weather,
        "location": location,
        "present_cast": [ _slugify(str(c)) for c in (present_cast or []) if str(c).strip() ],
        "chaos_factor": max(1, min(9, int(chaos_factor))),
        "active_session": None,
        "scene_start_turn": 1,
        "scene_anchor": [],
        "scene_digests": [],
        "clocks": [],
        "upcoming_events": [ str(ev).strip() for ev in (upcoming_events or []) if str(ev).strip() ],
    }
    _write_yaml(sdir / "state.yaml", state)

    if authors_note_content and authors_note_content.strip():
        an_body = authors_note_content.strip()
        authors_note = an_body + "\n" if an_body.startswith("#") else f"# Author's Note\n\n{an_body}\n"
    else:
        authors_note = (
            "# Author's Note\n\n"
            "<!-- Injected at the end of every /turn prompt for high salience. Edit freely! -->\n"
            "- Pacing: Keep replies tight (2–4 paragraphs) and end cleanly at the player's next reaction point.\n"
            "- Texture: Ground scenes in small sensory details and honest character subtext.\n"
        )
    (sdir / "authors-note.md").write_text(authors_note, encoding="utf-8")

    created_entries: list[str] = []
    if entries:
        type_to_cat = {
            "pc": "cast",
            "npc": "cast",
            "cast": "cast",
            "location": "lore",
            "faction": "lore",
            "item": "lore",
            "concept": "lore",
            "lore": "lore",
            "thread": "threads",
            "threads": "threads",
            "chronicle": "chronicle",
            "gm-note": "gm-notes",
            "gm-notes": "gm-notes",
        }
        lift_keys = (
            "type",
            "status",
            "mood",
            "location",
            "relationship_to_pc",
            "triggers",
            "aliases",
            "always_include",
            "color",
            "mythic_weight",
        )
        for item in entries:
            if not isinstance(item, dict):
                continue
            e_title = str(item.get("title") or item.get("name") or item.get("slug") or "").strip()
            if not e_title:
                continue
            e_fm = dict(item.get("frontmatter") or {}) if isinstance(item.get("frontmatter"), dict) else {}
            for lk in lift_keys:
                if lk in item and lk not in e_fm and item[lk] is not None:
                    e_fm[lk] = item[lk]
            raw_cat = str(item.get("category") or e_fm.get("type") or "lore").strip().lower()
            e_cat = type_to_cat.get(raw_cat, "lore")
            if raw_cat in ("pc", "npc", "location", "faction", "item", "concept", "thread") and "type" not in e_fm:
                e_fm["type"] = raw_cat
            if e_fm.get("type") == "pc" and "always_include" not in e_fm:
                e_fm["always_include"] = True
            e_slug = _slugify(str(item.get("slug") or e_title))
            e_body = str(item.get("body") or f"# {e_title}\n").strip()
            res_entry = upsert_entry(
                scenario=clean_slug,
                category=e_cat,
                slug=e_slug,
                title=e_title,
                body=e_body,
                frontmatter=e_fm,
                gm_secrets=item.get("gm_secrets"),
                vault_path=str(root),
            )
            created_entries.append(res_entry["rel_path"])

    lifesim_cfg = None
    if "lifesim" in active_features:
        from .sim.config import save_lifesim_config

        lifesim_cfg = save_lifesim_config(sdir)

    session_info = None
    if start_session_title and start_session_title.strip():
        from .sessions import create_session

        session_info = create_session(
            scenario=clean_slug,
            title=start_session_title.strip(),
            vault_path=str(root),
        )
        state = _read_yaml(sdir / "state.yaml")

    _sync_fts_index(root).close()
    commit_status = _git_commit_quiet(root, f"Create scenario: {clean_slug}")
    out: dict[str, Any] = {
        "slug": clean_slug,
        "path": str(sdir),
        "features": active_features,
        "craft_packs": fm.get("craft_packs", chosen_packs),
        "created_entries": created_entries,
        "state": state,
        "git": commit_status,
    }
    if session_info is not None:
        out["session"] = session_info
    if lifesim_cfg is not None:
        out["lifesim_config"] = lifesim_cfg
    return out


@mcp.tool()
def update_scenario_features(
    scenario: str,
    features: list[str] | None = None,
    preset: str | None = None,
    style: str | None = None,
    ruleset: str | None = None,
    visual_style: str | None = None,
    recent_turns: int | None = None,
    clerk_interval: int | None = None,
    narrator_model: str | None = None,
    craft_packs: list[str] | None = None,
    craft_overrides: dict[str, list[str]] | None = None,
    enable_craft_modules: list[str] | None = None,
    disable_craft_modules: list[str] | None = None,
    oracle_preset: str | None = None,
    oracle_config: dict[str, bool] | None = None,
    oracle_bundles: list[str] | None = None,
    lifesim_config: dict[str, bool] | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Toggle feature modules (craft, continuity, oracles, rpg, backdrops, lifesim), switch prose `style` / `ruleset` / `visual_style`, tune `recent_turns` / `clerk_interval` / `narrator_model`, enable or disable craft modules (e.g. `enable_craft_modules=['freaky-mode']`), or configure oracle & Life-Sim toggles."""
    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)
    scen_path = sdir / "scenario.md"
    raw = scen_path.read_text(encoding="utf-8") if scen_path.exists() else ""
    fm, body = _split_frontmatter(raw)
    prev_features = set(resolve_scenario_features(fm))

    if preset:
        clean_preset = normalize_preset_name(preset)
        if clean_preset not in FEATURE_PRESETS:
            raise ValueError(f"Unknown preset '{preset}'. Choose from: {', '.join(FEATURE_PRESETS)}")
        active = list(FEATURE_PRESETS[clean_preset]["features"])
        fm["preset"] = clean_preset
        fm["features"] = active
    elif features is not None:
        wanted = {str(f).strip().lower() for f in features}
        active = [f for f in ALL_FEATURE_IDS if f in wanted]
        fm["features"] = active
        matched_preset = next(
            (k for k, v in FEATURE_PRESETS.items() if list(v["features"]) == active),
            "custom",
        )
        fm["preset"] = matched_preset
    else:
        active = resolve_scenario_features(fm)

    if ruleset is not None and ruleset.strip():
        fm["ruleset"] = ruleset.strip()
        if features is None and preset is None and "rpg" not in active:
            active = [f for f in ALL_FEATURE_IDS if f in (set(active) | {"rpg"})]
            fm["features"] = active
    if visual_style is not None:
        clean_vs = visual_style.strip()
        if clean_vs:
            fm["visual_style"] = clean_vs
        else:
            fm.pop("visual_style", None)
    if recent_turns is not None:
        fm["recent_turns"] = max(1, min(200, int(recent_turns)))
    if clerk_interval is not None:
        fm["clerk_interval"] = max(0, min(100, int(clerk_interval)))
    if narrator_model is not None:
        clean_nm = narrator_model.strip()
        if not clean_nm or clean_nm.lower() in ("inherit", "default", "auto"):
            fm.pop("narrator_model", None)
        else:
            fm["narrator_model"] = clean_nm

    craft_res = apply_craft_mutation(
        root,
        fm,
        style=style,
        craft_packs=craft_packs,
        craft_overrides=craft_overrides,
        enable_craft_modules=enable_craft_modules,
        disable_craft_modules=disable_craft_modules,
    )
    if (enable_craft_modules or craft_packs) and features is None and preset is None and "craft" not in active:
        active = [f for f in ALL_FEATURE_IDS if f in (set(active) | {"craft"})]
        fm["features"] = active

    if oracle_preset is not None or oracle_config is not None:
        _, cur_cfg = resolve_oracle_config(fm)
        if oracle_preset:
            op = normalize_oracle_preset_name(oracle_preset)
            if op not in ORACLE_CONFIG_PRESETS:
                raise ValueError(f"Unknown oracle_preset '{oracle_preset}'. Choose from: {', '.join(ORACLE_CONFIG_PRESETS)}")
            cur_cfg = dict(ORACLE_CONFIG_PRESETS[op]["config"])
        if isinstance(oracle_config, dict):
            for tid in ALL_ORACLE_TOGGLE_IDS:
                if tid in oracle_config and oracle_config[tid] is not None:
                    cur_cfg[tid] = bool(oracle_config[tid])
        matched_op = next(
            (k for k, v in ORACLE_CONFIG_PRESETS.items() if v["config"] == cur_cfg),
            "custom",
        )
        fm["oracle_preset"] = matched_op
        fm["oracle_config"] = cur_cfg
        if "oracles" not in active and (normalize_oracle_preset_name(oracle_preset) in ("one-page", "mythic") or any(cur_cfg.values())):
            active = [f for f in ALL_FEATURE_IDS if f in (set(active) | {"oracles"})]
            fm["features"] = active

    discovered_bundles = discover_oracle_bundles(root)
    if oracle_bundles is not None:
        valid_b_ids = [b["id"] for b in discovered_bundles]
        valid_b_map = {bid.lower(): bid for bid in valid_b_ids}
        wanted_b = {str(b).strip().lower() for b in oracle_bundles if str(b).strip()}
        fm["oracle_bundles"] = [valid_b_map[bid.lower()] for bid in valid_b_ids if bid.lower() in wanted_b]

    lifesim_active = "lifesim" in active
    lifesim_cfg: dict[str, Any] | None = None
    if lifesim_active:
        from .sim.config import load_lifesim_config, save_lifesim_config

        if lifesim_config is not None:
            lifesim_cfg = save_lifesim_config(sdir, lifesim_config)
        elif "lifesim" not in prev_features:
            lifesim_cfg = save_lifesim_config(sdir)
        else:
            lifesim_cfg = load_lifesim_config(sdir)

    op_name, op_cfg = resolve_oracle_config(fm)
    op_bundles = resolve_oracle_bundles(fm, root=root)
    scen_path.write_text(_render_markdown(fm, body), encoding="utf-8")
    _sync_fts_index(root).close()
    return {
        "ok": True,
        "scenario": sdir.name,
        "preset": fm.get("preset", "custom"),
        "features": active,
        "style": fm.get("style", "slice-of-life-default"),
        "ruleset": fm.get("ruleset", "slice-of-life-lite"),
        "visual_style": fm.get("visual_style"),
        "recent_turns": int(fm.get("recent_turns", 12)),
        "clerk_interval": 5 if fm.get("clerk_interval") is None else int(fm["clerk_interval"]),
        "narrator_model": str(fm.get("narrator_model") or "inherit"),
        "craft_packs": craft_res["active_packs"],
        "craft_modules": craft_res["active_module_ids"],
        "craft_overrides": craft_res["craft_overrides"],
        "oracle_preset": op_name,
        "oracle_config": op_cfg,
        "oracle_bundles": op_bundles,
        "lifesim_config": lifesim_cfg,
    }


def _replace_md_section(body: str, heading: str, new_content: str) -> str:
    clean = new_content.strip()
    block = f"## {heading}\n{clean}\n\n"
    pat = re.compile(rf"(?ms)^##\s+{re.escape(heading)}\b.*?(?=^##\s|\Z)")
    m = pat.search(body)
    if m:
        return body[: m.start()] + block + body[m.end() :]
    return f"{body.rstrip()}\n\n{block.rstrip()}\n"


@mcp.tool()
def manage_scenario(
    scenario: str,
    action: str = "update",
    new_title: str | None = None,
    new_slug: str | None = None,
    premise: str | None = None,
    tone: str | None = None,
    guardrails: str | None = None,
    scenario_body: str | None = None,
    status: str | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Update `scenario.md` premise/tone/guardrails/body, rename title or slug, archive/restore, or delete a scenario (`action='update' | 'rename' | 'archive' | 'activate' | 'set_status' | 'delete'`)."""
    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)
    scenarios_root = (root / "scenarios").resolve()
    if not sdir.resolve().is_relative_to(scenarios_root) or sdir.resolve() == scenarios_root:
        raise ValueError("Invalid scenario path.")

    act = action.strip().lower()
    old_slug = sdir.name

    if act == "delete":
        shutil.rmtree(sdir)
        update_chat_preferences(unbind_scenario=old_slug)
        cfg = _read_config()
        if cfg.get("last_active_scenario") == old_slug:
            cfg.pop("last_active_scenario", None)
            _write_config(cfg)
        _sync_fts_index(root).close()
        git_res = _git_commit_quiet(root, f"Delete scenario: {old_slug}")
        return {"ok": True, "action": "delete", "deleted_slug": old_slug, "git": git_res}

    scen_path = sdir / "scenario.md"
    raw = scen_path.read_text(encoding="utf-8") if scen_path.exists() else ""
    fm, body = _split_frontmatter(raw)

    if act in ("archive", "activate", "set_status"):
        next_status = "archived" if act == "archive" else ("active" if act == "activate" else str(status or "active").strip().lower())
        fm["status"] = next_status
        scen_path.write_text(_render_markdown(fm, body), encoding="utf-8")
        _sync_fts_index(root).close()
        git_res = _git_commit_quiet(root, f"[{old_slug}] Status -> {next_status}")
        return {"ok": True, "action": act, "slug": old_slug, "status": next_status, "git": git_res}

    if act in ("rename", "update"):
        if act == "rename" and not new_title and not new_slug and premise is None and tone is None and guardrails is None and scenario_body is None:
            raise ValueError("Provide new_title, new_slug, or body updates for manage_scenario.")
        if new_title and new_title.strip():
            clean_title = new_title.strip()
            fm["title"] = clean_title
            body = re.sub(r"(?m)^#\s+.+$", f"# {clean_title}", body, count=1) if re.search(r"(?m)^#\s+", body) else f"# {clean_title}\n\n{body.lstrip()}"
        if status and status.strip():
            fm["status"] = status.strip().lower()
        if scenario_body is not None and scenario_body.strip():
            body = scenario_body.strip() + "\n"
        else:
            if premise is not None:
                body = _replace_md_section(body, "Premise & Setting", premise)
            if tone is not None:
                body = _replace_md_section(body, "Tone & Themes", tone)
            if guardrails is not None:
                body = _replace_md_section(body, "Guardrails & Boundaries", guardrails)

        final_dir = sdir
        final_slug = old_slug
        if new_slug and new_slug.strip():
            cand_slug = _slugify(new_slug)
            if cand_slug and cand_slug != old_slug:
                target_dir = (scenarios_root / cand_slug).resolve()
                if not target_dir.is_relative_to(scenarios_root) or target_dir.exists():
                    raise ValueError(f"Cannot rename scenario to {cand_slug!r} (already exists or invalid).")
                fm["slug"] = cand_slug
                scen_path.write_text(_render_markdown(fm, body.strip()), encoding="utf-8")
                sdir.rename(target_dir)
                final_dir = target_dir
                final_slug = cand_slug
            else:
                scen_path.write_text(_render_markdown(fm, body.strip()), encoding="utf-8")
        else:
            scen_path.write_text(_render_markdown(fm, body.strip()), encoding="utf-8")

        cfg = _read_config()
        cfg_changed = False
        if cfg.get("last_active_scenario") == old_slug and final_slug != old_slug:
            cfg["last_active_scenario"] = final_slug
            cfg_changed = True
        bindings = cfg.get("chat_bindings")
        if isinstance(bindings, dict):
            for info in bindings.values():
                if isinstance(info, dict) and info.get("scenario") == old_slug:
                    info["scenario"] = final_slug
                    info["title"] = str(fm.get("title") or final_slug)
                    cfg_changed = True
        if cfg_changed:
            _write_config(cfg)

        _sync_fts_index(root).close()
        git_res = _git_commit_quiet(root, f"Update scenario {old_slug} -> {final_slug}")
        return {
            "ok": True,
            "action": act,
            "old_slug": old_slug,
            "slug": final_slug,
            "title": fm.get("title", final_slug),
            "path": str(final_dir),
            "git": git_res,
        }

    raise ValueError(f"Unknown action {action!r}. Choose from: update, rename, archive, activate, set_status, delete.")


@mcp.tool()
def get_scenario_overview(scenario: str, vault_path: str | None = None) -> dict[str, Any]:
    """Return scenario.md, state.yaml, authors-note.md, features, craft packs, styles, ruleset, sheets, and cast/lore index."""
    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)

    scenario_text = (sdir / "scenario.md").read_text(encoding="utf-8") if (sdir / "scenario.md").exists() else ""
    fm, _ = _split_frontmatter(scenario_text)
    state = _read_yaml(sdir / "state.yaml")
    authors_note = (sdir / "authors-note.md").read_text(encoding="utf-8") if (sdir / "authors-note.md").exists() else ""
    features = resolve_scenario_features(fm)
    lifesim_enabled = "lifesim" in features
    show_lifesim_meta = lifesim_enabled or is_addon_enabled("lifesim")
    get_rel_fn = None
    if lifesim_enabled:
        from .sim.relationships import get_relationship_summary as get_rel_fn

    def _summarize_dir(sub: str) -> list[dict[str, Any]]:
        d = sdir / sub
        if not d.exists():
            return []
        sdir_res = sdir.resolve()
        items = []
        for p in sorted(d.glob("*.md")):
            if not p.resolve().is_relative_to(sdir_res):
                continue
            raw = p.read_text(encoding="utf-8")
            efm, body = _split_frontmatter(raw)
            entry: dict[str, Any] = {
                "slug": p.stem,
                "rel_path": f"{sub}/{p.name}",
                "name": efm.get("name") or efm.get("title") or p.stem,
                "type": efm.get("type", sub),
                "status": efm.get("status", "active"),
                "mood": efm.get("mood"),
                "location": efm.get("location"),
                "relationship_to_pc": efm.get("relationship_to_pc"),
                "aliases": efm.get("aliases") or [],
                "color": efm.get("color") or efm.get("dialogue_color"),
                "always_include": bool(efm.get("always_include", False)),
                "has_gm_secrets": bool(_extract_gm_secrets(body)),
            }
            if sub == "cast" and get_rel_fn is not None:
                entry.update(get_rel_fn(efm))
            items.append(entry)
        return items

    active_sess = _active_session_path(sdir)
    styles = list_available_styles(root)
    craft = resolve_active_craft(root, fm)
    active_ids = set(craft["active_module_ids"])
    packs_ui = summarize_packs_for_ui(craft["packs"], active_ids, craft["active_packs"])
    oracle_preset, oracle_config = resolve_oracle_config(fm)
    discovered_bundles = discover_oracle_bundles(root)
    oracle_bundles = resolve_oracle_bundles(fm, root=root)
    lifesim_config = None
    available_lifesim_toggles: list[dict[str, str]] = []
    if show_lifesim_meta:
        from .sim.config import LIFESIM_SUBTOGGLES, load_lifesim_config

        available_lifesim_toggles = list(LIFESIM_SUBTOGGLES)
        if lifesim_enabled:
            lifesim_config = load_lifesim_config(sdir)
    sheets = _list_sheets_internal(sdir)

    return {
        "scenario": sdir.name,
        "path": str(sdir),
        "preset": normalize_preset_name(fm.get("preset")) or "custom",
        "features": features,
        "available_features": get_visible_feature_modules(include_lifesim=lifesim_enabled),
        "feature_presets": get_visible_feature_presets(include_lifesim=lifesim_enabled),
        "addons": list_addons_status(),
        "lifesim_config": lifesim_config,
        "available_lifesim_toggles": available_lifesim_toggles,
        "oracle_preset": oracle_preset,
        "oracle_config": oracle_config,
        "oracle_bundles": oracle_bundles,
        "available_oracle_toggles": ORACLE_TOGGLES,
        "available_oracle_bundles": discovered_bundles,
        "oracle_presets": ORACLE_CONFIG_PRESETS,
        "style": fm.get("style", "slice-of-life-default"),
        "craft_packs": craft["active_packs"],
        "craft_overrides": craft["craft_overrides"],
        "available_craft_packs": packs_ui,
        "craft_modules": craft["active_module_ids"],
        "available_craft_modules": [
            {
                "id": m["id"],
                "name": m["id"],
                "label": m["label"],
                "pack": m["pack"],
                "tag": f"<{m['tag']}>",
                "description": m["description"],
                "default_enabled": m["default_enabled"],
            }
            for m in craft["all_modules"]
        ],
        "ruleset": fm.get("ruleset", "slice-of-life-lite"),
        "visual_style": fm.get("visual_style"),
        "recent_turns": int(fm.get("recent_turns", 12)),
        "clerk_interval": 5 if fm.get("clerk_interval") is None else int(fm["clerk_interval"]),
        "narrator_model": str(fm.get("narrator_model") or "inherit"),
        "available_styles": styles,
        "scenario_md": scenario_text,
        "state": state,
        "authors_note": authors_note,
        "active_session": str(active_sess.relative_to(sdir)) if active_sess else None,
        "cast": _summarize_dir("cast"),
        "lore": _summarize_dir("lore"),
        "threads": _summarize_dir("threads"),
        "chronicles": _summarize_dir("chronicle"),
        "gm_notes": sorted([p.name for p in (sdir / "gm-notes").glob("*.md")]) if (sdir / "gm-notes").exists() else [],
        "sheets": sheets,
    }


@mcp.tool()
def configure_vault(vault_path: str | None = None) -> dict[str, Any]:
    """Get or persistently change the active Tavern-Lite vault directory.

    Omit vault_path to inspect the active vault path, resolution source, and config file.
    Provide vault_path to save a custom vault directory into plugin config.json and auto-initialize it.
    """
    cfg_path = _config_file()
    if vault_path is not None:
        cleaned = vault_path.strip()
        cfg = _read_config()
        if cleaned:
            target = _expand_path(cleaned)
            cfg["vault_path"] = cleaned
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
            _ensure_vault_initialized(target)
        else:
            cfg.pop("vault_path", None)
            if cfg_path.exists():
                cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

    active_vault, source = _resolve_default_vault()
    _ensure_vault_initialized(active_vault)
    result: dict[str, Any] = {
        "vault_path": str(active_vault),
        "source": source,
        "config_file": str(cfg_path),
        "default_vault_path": str((_data_dir() / "vault").resolve()),
    }
    if vault_path and source in {"env", "cli"}:
        result["note"] = (
            f"Saved to {cfg_path}, but active vault is currently overridden by {source} "
            f"({active_vault}). Unset TAVERN_VAULT_PATH / --vault to use config.json."
        )
    return result


@mcp.tool()
def configure_addons(lifesim: bool | None = None) -> dict[str, Any]:
    """Inspect or toggle optional Tavern-Lite add-ons (off by default to keep core uncluttered).

    Pass `lifesim=True` to enable the optional Life-Sim Expansion (unlocking its scenario preset,
    HUD modules, `sim/` MCP tools, and `tavern-texter` subagent), or `lifesim=False` to disable it.
    Omit arguments to list available add-ons and their current status.
    """
    changed: dict[str, Any] | None = None
    if lifesim is not None:
        changed = set_addon_enabled("lifesim", bool(lifesim))
    return {
        "addons": list_addons_status(),
        "changed": changed,
        "note": (
            "Add-on setting saved to plugin config.json. If enabling an add-on mid-conversation, "
            "reload or start a new turn/chat if your client caches MCP tool lists on startup."
            if changed is not None
            else "Pass lifesim=True to enable the optional Life-Sim Expansion."
        ),
    }
