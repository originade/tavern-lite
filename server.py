#!/usr/bin/env python3
"""
Tavern-Lite MCP Server & Interactive Side-Pane App
--------------------------------------------------
Thin entrypoint that loads the modular `tavern_lite` package, parses CLI flags
(--data-dir, --vault), conditionally loads enabled add-ons, and runs the MCP server over stdio.
"""

from __future__ import annotations

from tavern_lite.core import (  # noqa: F401
    FEATURE_MODULES,
    FEATURE_PRESETS,
    LEGACY_DEFAULT_FEATURE_IDS,
    OPTIONAL_ADDONS,
    _INITIALIZED_VAULTS,
    _parse_cli_args,
    _vault,
    get_enabled_addons,
    is_addon_enabled,
    list_addons_status,
    mcp,
    resolve_scenario_features,
    set_addon_enabled,
)

# Parse --data-dir / --vault before checking config.json for enabled add-ons
if __name__ == "__main__":
    _parse_cli_args()

from tavern_lite import (  # noqa: E402, F401
    continuity,
    core,
    craft,
    hud,
    importer,
    lorebook,
    oracles,
    rpg,
    scenarios,
    sessions,
    world,
)
from tavern_lite.continuity import (  # noqa: E402, F401
    list_npc_clues,
    manage_npc_clue_bucket,
    mark_clerk_synced,
    read_clerk_window,
    record_npc_clue,
    record_scene_break,
)
from tavern_lite.craft import (  # noqa: E402, F401
    _list_craft_modules,
    _resolve_active_craft_modules,
    export_craft_pack,
    import_craft_pack,
    list_craft_packs,
    resolve_active_craft,
    upsert_style_or_craft,
)
from tavern_lite.hud import (  # noqa: E402, F401
    _build_dashboard_payload,
    bind_chat_to_scenario,
    install_visual_asset,
    open_tavern,
)
from tavern_lite.importer import import_character_card  # noqa: E402, F401
from tavern_lite.lorebook import (  # noqa: E402, F401
    delete_entry,
    get_entry,
    scan_lore_triggers,
    search_vault,
    set_cast_color,
    update_npc_state,
    upsert_entry,
)
from tavern_lite.oracles import (  # noqa: E402, F401
    export_oracle_pack,
    fate_check,
    import_oracle_pack,
    list_oracles,
    roll_dice,
    roll_oracle,
    scene_check,
    upsert_oracle_pack,
)
from tavern_lite.rpg import (  # noqa: E402, F401
    adjust_track,
    get_sheet,
    list_rulesets,
    list_sheets,
    modify_inventory,
    resolve_check,
    upsert_ruleset,
    upsert_sheet,
)
from tavern_lite.scenarios import (  # noqa: E402, F401
    configure_addons,
    configure_vault,
    create_scenario,
    get_scenario_overview,
    list_scenarios,
    manage_scenario,
    update_scenario_features,
)
from tavern_lite.sessions import (  # noqa: E402, F401
    append_session_turn,
    commit_narrator_turn,
    create_session,
    edit_session_turn,
    fork_session,
    pop_last_narrator_turn,
    prepare_turn_packet,
    read_warm_turn,
    rewind_session,
)
from tavern_lite.world import (  # noqa: E402, F401
    get_authors_note,
    get_world_state,
    set_authors_note,
    update_world_state,
)

# Optional Add-On: Life-Sim stays completely unloaded (0 `sim` MCP tools registered) unless enabled.
_LAZY_SIM_EXPORTS: frozenset[str] = frozenset(
    {
        "sim",
        "LIFESIM_SUBTOGGLES",
        "add_bill",
        "add_job",
        "adjust_cash",
        "adjust_needs",
        "adjust_relationship",
        "append_feed_posts",
        "append_npc_text",
        "configure_lifesim",
        "get_economy_state",
        "get_needs",
        "get_presence_snapshot",
        "get_social_feed",
        "get_text_threads",
        "get_world_map",
        "pay_bill",
        "perform_recovery_action",
        "post_pc_update",
        "send_text",
        "set_npc_schedule",
        "set_schedule_override",
        "travel_to",
        "update_map_pins",
        "upsert_location",
        "work_shift",
    }
)


def _load_lifesim_exports() -> None:
    import importlib

    sim_mod = importlib.import_module("tavern_lite.sim")
    globals()["sim"] = sim_mod
    for attr in _LAZY_SIM_EXPORTS:
        if attr != "sim" and hasattr(sim_mod, attr):
            globals()[attr] = getattr(sim_mod, attr)


if is_addon_enabled("lifesim"):
    _load_lifesim_exports()


def __getattr__(name: str):
    if name in _LAZY_SIM_EXPORTS:
        _load_lifesim_exports()
        return globals()[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

if __name__ == "__main__":
    mcp.run(transport="stdio")
