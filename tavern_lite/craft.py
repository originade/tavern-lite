from __future__ import annotations

import json
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from .core import (
    _read_yaml,
    _render_markdown,
    _scenario_dir,
    _slugify,
    _split_frontmatter,
    _sync_fts_index,
    _vault,
    _write_yaml,
    mcp,
)

LOOSE_PACK_SLUG = "_loose"


def _parse_module_file(path: Path, pack_slug: str | None) -> dict[str, Any]:
    raw = path.read_text(encoding="utf-8")
    mfm, body = _split_frontmatter(raw)
    name = str(mfm.get("name") or path.stem).strip()
    mod_id = f"{pack_slug}/{name}" if pack_slug and pack_slug != LOOSE_PACK_SLUG else name
    raw_order = mfm.get("order", 55)
    try:
        order = int(raw_order)
    except (TypeError, ValueError):
        order = 55
    tag = str(mfm.get("tag") or name.split("-")[0]).strip().strip("<>")
    return {
        "id": mod_id,
        "name": name,
        "pack": pack_slug or LOOSE_PACK_SLUG,
        "label": str(mfm.get("label") or path.stem.replace("-", " ").title()),
        "tag": tag,
        "order": order,
        "description": str(mfm.get("description") or ""),
        "default_enabled": bool(mfm.get("default_enabled", True)),
        "content": body.strip(),
        "file": path.name,
    }


def _discover_packs_internal(root: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (packs, all_modules_sorted_by_half_life).

    Scans:
      1. `_styles/packs/<slug>/` (folder-based shareable Craft Packs with `pack.yaml` + `*.md`)
      2. `_styles/_modules/*.md` (loose/personal modules, exposed as virtual `_loose` addon pack)
    """
    styles_dir = root / "_styles"
    packs_dir = styles_dir / "packs"
    packs: list[dict[str, Any]] = []
    all_modules: list[dict[str, Any]] = []
    seen_pack_bare_names: set[str] = set()

    if packs_dir.exists():
        for pdir in sorted(packs_dir.iterdir()):
            if not pdir.is_dir() or pdir.name.startswith("."):
                continue
            slug = pdir.name
            meta = _read_yaml(pdir / "pack.yaml")
            kind = str(meta.get("kind") or "base").strip().lower()
            if kind not in ("base", "addon"):
                kind = "base"
            p_mods: list[dict[str, Any]] = []
            for mp in sorted(pdir.glob("*.md")):
                if mp.name.lower() in ("readme.md", "style.md"):
                    continue
                mod = _parse_module_file(mp, slug)
                p_mods.append(mod)
                all_modules.append(mod)
                seen_pack_bare_names.add(mod["name"])
            p_mods.sort(key=lambda m: (m["order"], m["name"]))

            bundled_style = None
            style_md = pdir / "style.md"
            if style_md.exists():
                bundled_style = f"packs/{slug}/style"

            packs.append(
                {
                    "slug": slug,
                    "name": str(meta.get("name") or slug.replace("-", " ").title()),
                    "author": str(meta.get("author") or ""),
                    "version": str(meta.get("version") or "1.0.0"),
                    "description": str(meta.get("description") or ""),
                    "kind": kind,
                    "default_enabled": bool(meta.get("default_enabled", slug == "tavern-core")),
                    "default_style": str(meta.get("default_style") or bundled_style or ""),
                    "modules": p_mods,
                }
            )

    # Loose modules in `_styles/_modules/*.md` (backward compatibility + personal one-off modules)
    loose_dir = styles_dir / "_modules"
    loose_mods: list[dict[str, Any]] = []
    if loose_dir.exists():
        for mp in sorted(loose_dir.glob("*.md")):
            mod = _parse_module_file(mp, LOOSE_PACK_SLUG)
            # If the exact same bare module already lives inside a pack, avoid duplicating it
            if mod["name"] in seen_pack_bare_names:
                continue
            loose_mods.append(mod)
            all_modules.append(mod)
        loose_mods.sort(key=lambda m: (m["order"], m["name"]))

    if loose_mods:
        packs.append(
            {
                "slug": LOOSE_PACK_SLUG,
                "name": "Custom / Loose",
                "author": "Local Vault",
                "version": "",
                "description": "Standalone modules in _styles/_modules/.",
                "kind": "addon",
                "default_enabled": True,
                "default_style": "",
                "modules": loose_mods,
            }
        )

    # Sort packs: base packs first (tavern-core first), then addons, then _loose
    def _pack_sort_key(pk: dict[str, Any]) -> tuple[int, int, str]:
        if pk["slug"] == "tavern-core":
            return (0, 0, pk["slug"])
        if pk["slug"] == LOOSE_PACK_SLUG:
            return (2, 0, pk["slug"])
        return (0 if pk["kind"] == "base" else 1, 1, pk["slug"])

    packs.sort(key=_pack_sort_key)
    all_modules.sort(key=lambda m: (m["order"], m["name"], m["pack"]))
    return packs, all_modules


def _list_craft_modules(root: Path) -> list[dict[str, Any]]:
    _, all_mods = _discover_packs_internal(root)
    return all_mods


def list_available_styles(root: Path) -> list[str]:
    styles_dir = root / "_styles"
    found: list[str] = []
    if styles_dir.exists():
        found.extend(sorted(p.stem for p in styles_dir.glob("*.md")))
        packs_dir = styles_dir / "packs"
        if packs_dir.exists():
            for pdir in sorted(packs_dir.iterdir()):
                if pdir.is_dir() and (pdir / "style.md").exists():
                    found.append(f"packs/{pdir.name}/style")
    return found


def load_style_text(root: Path, style_name: str) -> str:
    styles_dir = root / "_styles"
    clean = (style_name or "slice-of-life-default").strip()
    if clean.startswith("packs/"):
        cand = (styles_dir / f"{clean}.md").resolve()
        if cand.is_relative_to(styles_dir.resolve()) and cand.exists():
            return cand.read_text(encoding="utf-8")
    cand = styles_dir / f"{clean}.md"
    if cand.exists():
        return cand.read_text(encoding="utf-8")
    return ""


def resolve_active_craft(root: Path, scenario_fm: dict[str, Any]) -> dict[str, Any]:
    """Resolve active Craft Packs and individual Craft Modules for a scenario.

    Supports both:
      - New pack-native format: `craft_packs: [tavern-core, ...]`, `craft_overrides: {enable: [...], disable: [...]}`
      - Legacy flat format: `craft_modules: [strict-epistemics, ...]`
    """
    packs, all_mods = _discover_packs_internal(root)
    by_id = {m["id"]: m for m in all_mods}
    by_bare: dict[str, list[dict[str, Any]]] = {}
    for m in all_mods:
        by_bare.setdefault(m["name"], []).append(m)
    packs_by_slug = {p["slug"]: p for p in packs}

    def _resolve_mod_ref(ref: str) -> str | None:
        r = str(ref).strip()
        if r in by_id:
            return r
        if r in by_bare and by_bare[r]:
            return by_bare[r][0]["id"]
        return None

    has_pack_config = "craft_packs" in scenario_fm
    has_legacy_list = "craft_modules" in scenario_fm

    active_packs: list[str] = []
    disabled_overrides: list[str] = []
    enabled_overrides: list[str] = []
    active_ids: set[str] = set()

    if has_pack_config:
        raw_packs = scenario_fm.get("craft_packs") or []
        if isinstance(raw_packs, list):
            for ps in raw_packs:
                slug = str(ps).strip()
                if slug in packs_by_slug and slug not in active_packs:
                    active_packs.append(slug)
        for slug in active_packs:
            for m in packs_by_slug[slug]["modules"]:
                if m["default_enabled"]:
                    active_ids.add(m["id"])

        overrides = scenario_fm.get("craft_overrides") or {}
        if isinstance(overrides, dict):
            for ref in overrides.get("disable") or []:
                mid = _resolve_mod_ref(str(ref))
                if mid:
                    active_ids.discard(mid)
                    disabled_overrides.append(mid)
            for ref in overrides.get("enable") or []:
                mid = _resolve_mod_ref(str(ref))
                if mid:
                    active_ids.add(mid)
                    enabled_overrides.append(mid)
    elif has_legacy_list:
        raw_legacy = scenario_fm.get("craft_modules")
        if isinstance(raw_legacy, list):
            for ref in raw_legacy:
                mid = _resolve_mod_ref(str(ref))
                if mid:
                    active_ids.add(mid)
        # Infer active packs for HUD display (any pack with >=1 active module)
        for pk in packs:
            if any(m["id"] in active_ids for m in pk["modules"]):
                active_packs.append(pk["slug"])
    else:
        # Default: enable default_enabled packs (e.g. tavern-core + _loose)
        for pk in packs:
            if pk["default_enabled"]:
                active_packs.append(pk["slug"])
                for m in pk["modules"]:
                    if m["default_enabled"]:
                        active_ids.add(m["id"])

    active_modules = [m for m in all_mods if m["id"] in active_ids]
    active_module_ids = [m["id"] for m in active_modules]

    return {
        "packs": packs,
        "all_modules": all_mods,
        "active_packs": active_packs,
        "active_module_ids": active_module_ids,
        "active_modules": active_modules,
        "craft_overrides": {
            "enable": enabled_overrides,
            "disable": disabled_overrides,
        },
        "recall_tags": [f"<{m['tag']}>" for m in active_modules],
    }


def _resolve_active_craft_modules(root: Path, scenario_fm: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    res = resolve_active_craft(root, scenario_fm)
    return res["all_modules"], res["active_module_ids"]


def apply_craft_mutation(
    root: Path,
    fm: dict[str, Any],
    style: str | None = None,
    craft_packs: list[str] | None = None,
    craft_overrides: dict[str, list[str]] | None = None,
    enable_craft_modules: list[str] | None = None,
    disable_craft_modules: list[str] | None = None,
) -> dict[str, Any]:
    """Mutate `fm` in-place to update prose style, craft packs, and individual craft module toggles."""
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
    elif craft_overrides is not None:
        en = [str(x).strip() for x in (craft_overrides.get("enable") or []) if str(x).strip()]
        dis = [str(x).strip() for x in (craft_overrides.get("disable") or []) if str(x).strip()]
        if en or dis:
            fm["craft_overrides"] = {k: v for k, v in (("enable", en), ("disable", dis)) if v}
        else:
            fm.pop("craft_overrides", None)

    if enable_craft_modules or disable_craft_modules:
        packs, all_mods = _discover_packs_internal(root)
        by_id = {m["id"]: m for m in all_mods}
        by_bare: dict[str, dict[str, Any]] = {}
        for m in all_mods:
            by_bare.setdefault(m["name"].lower(), m)
            by_bare.setdefault(m["id"].lower(), m)

        def _match_mod(ref: str) -> dict[str, Any] | None:
            r = str(ref).strip()
            if r in by_id:
                return by_id[r]
            return by_bare.get(r.lower())

        cur = resolve_active_craft(root, fm)
        active_ids = set(cur["active_module_ids"])
        active_pack_set = set(cur["active_packs"])

        for ref in enable_craft_modules or []:
            mod = _match_mod(ref)
            if not mod:
                raise ValueError(
                    f"Craft module {ref!r} not found. Available modules: "
                    + ", ".join(m["id"] for m in all_mods)
                )
            active_ids.add(mod["id"])
            active_pack_set.add(mod["pack"])

        for ref in disable_craft_modules or []:
            mod = _match_mod(ref)
            if not mod:
                raise ValueError(
                    f"Craft module {ref!r} not found. Available modules: "
                    + ", ".join(m["id"] for m in all_mods)
                )
            active_ids.discard(mod["id"])

        new_packs: list[str] = []
        en_ovr: list[str] = []
        dis_ovr: list[str] = []
        for pk in packs:
            pk_mods = pk["modules"]
            any_on = any(m["id"] in active_ids for m in pk_mods)
            is_pack_on = (pk["slug"] in active_pack_set) and (any_on or not pk_mods)
            if is_pack_on:
                new_packs.append(pk["slug"])
                for m in pk_mods:
                    is_on = m["id"] in active_ids
                    if m["default_enabled"] and not is_on:
                        dis_ovr.append(m["id"])
                    elif not m["default_enabled"] and is_on:
                        en_ovr.append(m["id"])
            else:
                for m in pk_mods:
                    if m["id"] in active_ids:
                        en_ovr.append(m["id"])

        fm["craft_packs"] = new_packs
        fm.pop("craft_modules", None)
        if en_ovr or dis_ovr:
            fm["craft_overrides"] = {k: v for k, v in (("enable", en_ovr), ("disable", dis_ovr)) if v}
        else:
            fm.pop("craft_overrides", None)

    return resolve_active_craft(root, fm)


def summarize_packs_for_ui(packs: list[dict[str, Any]], active_ids: set[str], active_packs: list[str]) -> list[dict[str, Any]]:
    active_pack_set = set(active_packs)
    out = []
    for pk in packs:
        mods_ui = [
            {
                "id": m["id"],
                "name": m["name"],
                "label": m["label"],
                "tag": f"<{m['tag']}>",
                "order": m["order"],
                "description": m["description"],
                "default_enabled": m["default_enabled"],
                "active": m["id"] in active_ids,
            }
            for m in pk["modules"]
        ]
        active_count = sum(1 for m in mods_ui if m["active"])
        out.append(
            {
                "slug": pk["slug"],
                "name": pk["name"],
                "author": pk["author"],
                "version": pk["version"],
                "description": pk["description"],
                "kind": pk["kind"],
                "default_style": pk["default_style"],
                "enabled": pk["slug"] in active_pack_set or active_count > 0,
                "active_count": active_count,
                "total_count": len(mods_ui),
                "modules": mods_ui,
            }
        )
    return out


@mcp.tool()
def list_craft_packs(vault_path: str | None = None) -> dict[str, Any]:
    """List all installed Craft Packs (_styles/packs/) and loose craft modules (_styles/_modules/)."""
    root = _vault(vault_path)
    packs, all_mods = _discover_packs_internal(root)
    return {
        "vault": str(root),
        "packs": [
            {
                "slug": pk["slug"],
                "name": pk["name"],
                "author": pk["author"],
                "version": pk["version"],
                "description": pk["description"],
                "kind": pk["kind"],
                "default_style": pk["default_style"],
                "module_count": len(pk["modules"]),
                "modules": [
                    {
                        "id": m["id"],
                        "name": m["name"],
                        "label": m["label"],
                        "tag": f"<{m['tag']}>",
                        "order": m["order"],
                        "default_enabled": m["default_enabled"],
                    }
                    for m in pk["modules"]
                ],
            }
            for pk in packs
        ],
        "total_modules": len(all_mods),
    }


@mcp.tool()
def export_craft_pack(
    pack_slug: str | None = None,
    scenario: str | None = None,
    export_name: str | None = None,
    author: str = "",
    kind: str = "base",
    save_file: bool = False,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Export either an installed Craft Pack or a scenario's currently active module mix as a portable .tavernpack.json object."""
    root = _vault(vault_path)
    packs, _ = _discover_packs_internal(root)
    packs_by_slug = {p["slug"]: p for p in packs}

    pack_meta: dict[str, Any]
    selected_mods: list[dict[str, Any]]
    bundled_style_text: str | None = None

    if pack_slug:
        if pack_slug not in packs_by_slug:
            raise ValueError(f"Craft pack not found: {pack_slug}")
        pk = packs_by_slug[pack_slug]
        slug = _slugify(export_name or pk["slug"])
        pack_meta = {
            "slug": slug,
            "name": export_name or pk["name"],
            "author": author or pk["author"],
            "version": pk["version"] or "1.0.0",
            "description": pk["description"],
            "kind": pk["kind"],
            "default_style": pk["default_style"],
        }
        selected_mods = pk["modules"]
        style_md = root / "_styles" / "packs" / pack_slug / "style.md"
        if style_md.exists():
            bundled_style_text = style_md.read_text(encoding="utf-8")
    elif scenario:
        sdir = _scenario_dir(scenario, vault_path)
        raw = (sdir / "scenario.md").read_text(encoding="utf-8") if (sdir / "scenario.md").exists() else ""
        fm, _ = _split_frontmatter(raw)
        resolved = resolve_active_craft(root, fm)
        slug = _slugify(export_name or f"{sdir.name}-pack")
        clean_kind = kind if kind in ("base", "addon") else "base"
        pack_meta = {
            "slug": slug,
            "name": export_name or f"{fm.get('title', sdir.name)} Craft Pack",
            "author": author,
            "version": "1.0.0",
            "description": f"Exported active craft modules from {sdir.name}.",
            "kind": clean_kind,
            "default_style": str(fm.get("style") or "slice-of-life-default"),
        }
        selected_mods = resolved["active_modules"]
    else:
        raise ValueError("Provide either pack_slug or scenario to export.")

    bundle: dict[str, Any] = {
        "format": "tavern-lite-craft-pack",
        "schema_version": 1,
        "exported_at": datetime.now().strftime("%Y-%m-%d"),
        **pack_meta,
        "modules": [
            {
                "name": m["name"],
                "label": m["label"],
                "tag": m["tag"],
                "order": m["order"],
                "description": m["description"],
                "default_enabled": m["default_enabled"],
                "content": m["content"],
            }
            for m in selected_mods
        ],
    }
    if bundled_style_text:
        bundle["style_md"] = bundled_style_text

    saved_path = None
    if save_file:
        exports_dir = root / "_styles" / "exports"
        exports_dir.mkdir(parents=True, exist_ok=True)
        out_path = exports_dir / f"{pack_meta['slug']}.tavernpack.json"
        out_path.write_text(json.dumps(bundle, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        saved_path = str(out_path)

    return {
        "ok": True,
        "slug": pack_meta["slug"],
        "module_count": len(bundle["modules"]),
        "saved_path": saved_path,
        "pack_json": bundle,
    }


MAX_CRAFT_PACK_BYTES = 10 * 1024 * 1024


@mcp.tool()
def import_craft_pack(
    pack_json: str | dict[str, Any],
    overwrite: bool = False,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Import a portable .tavernpack.json string or object into _styles/packs/<slug>/."""
    root = _vault(vault_path)
    if isinstance(pack_json, str):
        if len(pack_json.encode("utf-8")) > MAX_CRAFT_PACK_BYTES:
            raise ValueError("Craft pack JSON exceeds 10 MiB safety limit.")
        data = json.loads(pack_json)
    else:
        data = pack_json
    if not isinstance(data, dict):
        raise ValueError("Craft pack payload must be a JSON object.")

    raw_slug = str(data.get("slug") or data.get("name") or "").strip()
    if not raw_slug:
        raise ValueError("Craft pack must define 'slug' or 'name'.")
    slug = _slugify(raw_slug)
    if slug in (LOOSE_PACK_SLUG, "loose"):
        raise ValueError(f"Reserved pack slug: {slug}")

    modules = data.get("modules")
    if not isinstance(modules, list) or not modules:
        raise ValueError("Craft pack must include a non-empty 'modules' list.")

    packs_root = (root / "_styles" / "packs").resolve()
    target_dir = (packs_root / slug).resolve()
    if not target_dir.is_relative_to(packs_root):
        raise ValueError("Invalid pack slug.")
    if target_dir.exists() and not overwrite:
        raise ValueError(f"Craft pack '{slug}' already exists. Pass overwrite=True to replace it.")

    target_dir.mkdir(parents=True, exist_ok=True)
    kind = str(data.get("kind") or "base").strip().lower()
    if kind not in ("base", "addon"):
        kind = "base"

    pack_yaml = {
        "name": str(data.get("name") or slug.replace("-", " ").title()),
        "slug": slug,
        "author": str(data.get("author") or ""),
        "version": str(data.get("version") or "1.0.0"),
        "kind": kind,
        "default_enabled": bool(data.get("default_enabled", False)),
        "default_style": str(data.get("default_style") or ""),
        "description": str(data.get("description") or ""),
    }
    _write_yaml(target_dir / "pack.yaml", pack_yaml)

    written: list[str] = []
    for mod in modules:
        if not isinstance(mod, dict):
            continue
        m_name = _slugify(str(mod.get("name") or mod.get("label") or "module"))
        fm = {
            "name": m_name,
            "label": str(mod.get("label") or m_name.replace("-", " ").title()),
            "tag": str(mod.get("tag") or m_name.split("-")[0]).strip().strip("<>"),
            "order": int(mod.get("order", 55)),
            "description": str(mod.get("description") or ""),
            "default_enabled": bool(mod.get("default_enabled", True)),
        }
        body = str(mod.get("content") or "").strip()
        (target_dir / f"{m_name}.md").write_text(_render_markdown(fm, body), encoding="utf-8")
        written.append(f"{slug}/{m_name}")

    if data.get("style_md"):
        (target_dir / "style.md").write_text(str(data["style_md"]).rstrip() + "\n", encoding="utf-8")

    return {
        "ok": True,
        "slug": slug,
        "path": str(target_dir),
        "kind": kind,
        "imported_modules": written,
    }


@mcp.tool()
def upsert_style_or_craft(
    kind: str,
    slug: str,
    content: str = "",
    label: str | None = None,
    description: str = "",
    tag: str | None = None,
    order: int = 55,
    default_enabled: bool = True,
    pack_slug: str | None = None,
    activate_for_scenario: str | None = None,
    delete: bool = False,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Create, update, or delete (`delete=True`) a custom prose style preset (`kind='style'`), craft rule module (`kind='craft_module'`), or custom craft pack (`kind='craft_pack'`).

    - `kind='style'`: Writes or deletes `<vault>/_styles/<slug>.md`.
    - `kind='craft_module'`: Writes or deletes `<vault>/_styles/_modules/<slug>.md` (or `<vault>/_styles/packs/<pack_slug>/<slug>.md`).
    - `kind='craft_pack'` (`delete=True`): Deletes a custom craft pack folder `<vault>/_styles/packs/<slug>/`.
    - Pass `activate_for_scenario='<scenario-slug>'` to immediately switch that scenario to the new style or enable the new craft module.
    """
    root = _vault(vault_path)
    clean_kind = kind.strip().lower()
    clean_slug = _slugify(slug)
    if not clean_slug:
        raise ValueError("A non-empty slug is required.")

    if delete:
        if clean_kind in ("style", "style_preset"):
            if clean_slug == "slice-of-life-default":
                raise ValueError("Cannot delete the built-in fallback style 'slice-of-life-default'.")
            target = (root / "_styles" / f"{clean_slug}.md").resolve()
            if not target.is_relative_to((root / "_styles").resolve()) or not target.exists():
                raise ValueError(f"Style preset not found: {clean_slug}")
            target.unlink()
            return {"ok": True, "deleted": True, "kind": "style", "slug": clean_slug, "available_styles": list_available_styles(root)}

        if clean_kind in ("craft_module", "module", "craft"):
            if pack_slug and pack_slug.strip() not in ("", LOOSE_PACK_SLUG, "loose"):
                pslug = _slugify(pack_slug)
                target = (root / "_styles" / "packs" / pslug / f"{clean_slug}.md").resolve()
            else:
                target = (root / "_styles" / "_modules" / f"{clean_slug}.md").resolve()
            if not target.is_relative_to((root / "_styles").resolve()) or not target.exists():
                raise ValueError(f"Craft module not found: {clean_slug}")
            target.unlink()
            return {"ok": True, "deleted": True, "kind": "craft_module", "slug": clean_slug}

        if clean_kind in ("craft_pack", "pack"):
            if clean_slug == "tavern-core":
                raise ValueError("Cannot delete the built-in 'tavern-core' pack.")
            target_dir = (root / "_styles" / "packs" / clean_slug).resolve()
            if not target_dir.is_relative_to((root / "_styles" / "packs").resolve()) or not target_dir.is_dir():
                raise ValueError(f"Craft pack not found: {clean_slug}")
            shutil.rmtree(target_dir)
            return {"ok": True, "deleted": True, "kind": "craft_pack", "slug": clean_slug}

        raise ValueError("kind must be 'style', 'craft_module', or 'craft_pack'.")

    clean_body = content.strip()
    if not clean_body:
        raise ValueError("Non-empty markdown content is required unless delete=True.")

    activated_on: str | None = None
    if clean_kind in ("style", "style_preset"):
        styles_dir = root / "_styles"
        styles_dir.mkdir(parents=True, exist_ok=True)
        out_path = styles_dir / f"{clean_slug}.md"
        if not clean_body.startswith("#") and not clean_body.startswith("---"):
            title_txt = label or clean_slug.replace("-", " ").title()
            out_text = f"# Style Preset: {title_txt}\n\n{clean_body}\n"
        else:
            out_text = clean_body + "\n"
        out_path.write_text(out_text, encoding="utf-8")

        if activate_for_scenario:
            sdir = _scenario_dir(activate_for_scenario, vault_path)
            scen_path = sdir / "scenario.md"
            fm, sbody = _split_frontmatter(scen_path.read_text(encoding="utf-8")) if scen_path.exists() else ({}, "")
            apply_craft_mutation(root, fm, style=clean_slug)
            scen_path.write_text(_render_markdown(fm, sbody), encoding="utf-8")
            _sync_fts_index(root).close()
            activated_on = sdir.name

        return {
            "ok": True,
            "kind": "style",
            "slug": clean_slug,
            "path": str(out_path),
            "available_styles": list_available_styles(root),
            "activated_for_scenario": activated_on,
        }

    if clean_kind in ("craft_module", "module", "craft"):
        if pack_slug and pack_slug.strip() not in ("", LOOSE_PACK_SLUG, "loose"):
            pslug = _slugify(pack_slug)
            target_dir = root / "_styles" / "packs" / pslug
            target_dir.mkdir(parents=True, exist_ok=True)
            pack_yaml_path = target_dir / "pack.yaml"
            if not pack_yaml_path.exists():
                _write_yaml(
                    pack_yaml_path,
                    {
                        "name": pslug.replace("-", " ").title(),
                        "slug": pslug,
                        "kind": "addon",
                        "default_enabled": False,
                        "description": f"Custom craft pack ({pslug}).",
                    },
                )
            mod_id = f"{pslug}/{clean_slug}"
        else:
            target_dir = root / "_styles" / "_modules"
            target_dir.mkdir(parents=True, exist_ok=True)
            mod_id = clean_slug

        fm_mod = {
            "name": clean_slug,
            "label": (label or clean_slug.replace("-", " ").title()).strip(),
            "tag": (tag or clean_slug.split("-")[0]).strip().strip("<>"),
            "order": int(order),
            "description": description.strip(),
            "default_enabled": bool(default_enabled),
        }
        out_path = target_dir / f"{clean_slug}.md"
        out_path.write_text(_render_markdown(fm_mod, clean_body), encoding="utf-8")

        if activate_for_scenario:
            sdir = _scenario_dir(activate_for_scenario, vault_path)
            scen_path = sdir / "scenario.md"
            fm, sbody = _split_frontmatter(scen_path.read_text(encoding="utf-8")) if scen_path.exists() else ({}, "")
            apply_craft_mutation(root, fm, enable_craft_modules=[mod_id])
            scen_path.write_text(_render_markdown(fm, sbody), encoding="utf-8")
            _sync_fts_index(root).close()
            activated_on = sdir.name

        return {
            "ok": True,
            "kind": "craft_module",
            "module_id": mod_id,
            "slug": clean_slug,
            "path": str(out_path),
            "activated_for_scenario": activated_on,
        }

    raise ValueError("kind must be 'style' or 'craft_module'.")
