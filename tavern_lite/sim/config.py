from __future__ import annotations

from pathlib import Path
from typing import Any

from ..core import (
    ALL_FEATURE_IDS,
    FEATURE_PRESETS,
    _read_yaml,
    _render_markdown,
    _scenario_dir,
    _split_frontmatter,
    _sync_fts_index,
    _vault,
    _write_yaml,
    mcp,
    resolve_scenario_features,
)

LIFESIM_SUBTOGGLES: list[dict[str, str]] = [
    {
        "id": "map",
        "label": "World Map & Travel",
        "description": "Venue/room map (sim/map.yaml), travel times, open hours, and Map HUD tab.",
    },
    {
        "id": "schedules",
        "label": "NPC Schedules & Fog of War",
        "description": "Deterministic daily routines, narrative overrides, and realistic presence tracking.",
    },
    {
        "id": "needs",
        "label": "Needs Meters",
        "description": "Coarse Energy, Mood & Hunger meters ticking on meaningful time blocks.",
    },
    {
        "id": "economy",
        "label": "Economy & Shifts",
        "description": "Cash balance, calendar Rent/Bills deadlines, and Fast-Skip vs. Playable Work Shifts.",
    },
    {
        "id": "phone",
        "label": "In-Game Phone",
        "description": "Slide-over Phone drawer with Contacts, Bank/Bills, Calendar, Texts, and Social Feed.",
    },
]

ALL_LIFESIM_SUBTOGGLE_IDS: tuple[str, ...] = tuple(t["id"] for t in LIFESIM_SUBTOGGLES)
DEFAULT_LIFESIM_MODULES: dict[str, bool] = {tid: True for tid in ALL_LIFESIM_SUBTOGGLE_IDS}


def sim_dir(sdir: Path) -> Path:
    return sdir / "sim"


def sim_config_path(sdir: Path) -> Path:
    return sim_dir(sdir) / "config.yaml"


def is_lifesim_enabled(sdir: Path) -> bool:
    """Return True iff the opt-in `lifesim` feature module is enabled in scenario.md."""
    scen_path = sdir / "scenario.md"
    if not scen_path.exists():
        return False
    fm, _ = _split_frontmatter(scen_path.read_text(encoding="utf-8"))
    return "lifesim" in resolve_scenario_features(fm)


def resolve_lifesim_modules(raw_cfg: dict[str, Any] | None = None) -> dict[str, bool]:
    """Resolve per-scenario Life-Sim sub-toggles with defaults, without touching disk.

    Accepts either canonical `{modules: {map: true, ...}}` or flat `{map: true, ...}` dicts.
    """
    modules = dict(DEFAULT_LIFESIM_MODULES)
    if not isinstance(raw_cfg, dict):
        return modules
    source = raw_cfg.get("modules") if isinstance(raw_cfg.get("modules"), dict) else raw_cfg
    for tid in ALL_LIFESIM_SUBTOGGLE_IDS:
        if tid in source and source[tid] is not None:
            modules[tid] = bool(source[tid])
    return modules


def load_lifesim_config(sdir: Path) -> dict[str, Any]:
    """Read `scenarios/<slug>/sim/config.yaml` if present; never creates files or directories."""
    cfg_path = sim_config_path(sdir)
    raw = _read_yaml(cfg_path) if cfg_path.exists() else {}
    modules = resolve_lifesim_modules(raw)
    out = dict(raw) if isinstance(raw, dict) else {}
    out["version"] = int(out.get("version") or 1)
    out["modules"] = modules
    return out


def save_lifesim_config(
    sdir: Path,
    updates: dict[str, bool] | None = None,
) -> dict[str, Any]:
    """Persist Life-Sim sub-toggles to `scenarios/<slug>/sim/config.yaml`, preserving extra keys."""
    cfg_path = sim_config_path(sdir)
    existing = _read_yaml(cfg_path) if cfg_path.exists() else {}
    modules = resolve_lifesim_modules(existing)

    if isinstance(updates, dict):
        unknown = [k for k in updates if str(k).strip().lower() not in ALL_LIFESIM_SUBTOGGLE_IDS]
        if unknown:
            raise ValueError(
                f"Unknown Life-Sim sub-toggle(s): {', '.join(unknown)}. "
                f"Valid sub-toggles: {', '.join(ALL_LIFESIM_SUBTOGGLE_IDS)}"
            )
        for k, v in updates.items():
            clean_k = str(k).strip().lower()
            if clean_k in ALL_LIFESIM_SUBTOGGLE_IDS and v is not None:
                modules[clean_k] = bool(v)

    payload = {k: v for k, v in existing.items() if k not in ALL_LIFESIM_SUBTOGGLE_IDS}
    payload["version"] = int(payload.get("version") or 1)
    payload["modules"] = modules
    _write_yaml(cfg_path, payload)
    return payload


def is_subtoggle_enabled(sdir: Path, subtoggle: str) -> bool:
    """Return True iff `lifesim` is active AND the requested sub-toggle is enabled."""
    clean = subtoggle.strip().lower()
    if clean not in ALL_LIFESIM_SUBTOGGLE_IDS:
        return False
    if not is_lifesim_enabled(sdir):
        return False
    return bool(load_lifesim_config(sdir)["modules"].get(clean, False))


@mcp.tool()
def configure_lifesim(
    scenario: str,
    enabled: bool | None = None,
    map: bool | None = None,
    schedules: bool | None = None,
    needs: bool | None = None,
    economy: bool | None = None,
    phone: bool | None = None,
    subtoggles: dict[str, bool] | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Inspect or configure the opt-in Life-Sim feature flag and per-scenario sub-toggles (map, schedules, needs, economy, phone).

    When `lifesim` is disabled and no enabling change is requested, no `sim/` files are created.
    """
    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)
    scen_path = sdir / "scenario.md"
    raw = scen_path.read_text(encoding="utf-8") if scen_path.exists() else ""
    fm, body = _split_frontmatter(raw)

    active = resolve_scenario_features(fm)
    currently_enabled = "lifesim" in active

    merged_updates: dict[str, bool] = {}
    if isinstance(subtoggles, dict):
        for k, v in subtoggles.items():
            if v is not None:
                merged_updates[str(k).strip().lower()] = bool(v)
    for k, v in (
        ("map", map),
        ("schedules", schedules),
        ("needs", needs),
        ("economy", economy),
        ("phone", phone),
    ):
        if v is not None:
            merged_updates[k] = bool(v)

    unknown = [k for k in merged_updates if k not in ALL_LIFESIM_SUBTOGGLE_IDS]
    if unknown:
        raise ValueError(
            f"Unknown Life-Sim sub-toggle(s): {', '.join(unknown)}. "
            f"Valid sub-toggles: {', '.join(ALL_LIFESIM_SUBTOGGLE_IDS)}"
        )

    target_enabled = currently_enabled
    if enabled is not None:
        target_enabled = bool(enabled)
    elif merged_updates and not currently_enabled:
        target_enabled = True

    features_changed = target_enabled != currently_enabled
    if features_changed:
        wanted = set(active)
        if target_enabled:
            wanted.add("lifesim")
        else:
            wanted.discard("lifesim")
        active = [f for f in ALL_FEATURE_IDS if f in wanted]
        fm["features"] = active
        fm["preset"] = next(
            (k for k, v in FEATURE_PRESETS.items() if list(v["features"]) == active),
            "custom",
        )
        scen_path.write_text(_render_markdown(fm, body), encoding="utf-8")
        _sync_fts_index(root).close()

    config_path = sim_config_path(sdir)
    if target_enabled and (merged_updates or enabled is True or config_path.exists()):
        cfg = save_lifesim_config(sdir, merged_updates)
    elif target_enabled:
        cfg = load_lifesim_config(sdir)
    else:
        cfg = load_lifesim_config(sdir)

    return {
        "ok": True,
        "scenario": sdir.name,
        "enabled": target_enabled,
        "preset": fm.get("preset", "custom"),
        "features": active,
        "modules": cfg["modules"],
        "config_path": str(config_path) if config_path.exists() else None,
        "available_subtoggles": LIFESIM_SUBTOGGLES,
    }
