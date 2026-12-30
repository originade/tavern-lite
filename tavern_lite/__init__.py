"""Tavern-Lite modular MCP server & Side Pane HUD package."""

import os

if os.environ.get("TAVERN_HOOK_FAST_IMPORT") == "1":
    from . import core
    from .core import mcp

    __all__ = ["mcp", "core"]
else:
    from . import continuity, core, craft, hud, importer, lorebook, oracles, rpg, scenarios, sessions, world
    from .core import mcp

    __all__ = [
        "mcp",
        "core",
        "craft",
        "scenarios",
        "lorebook",
        "continuity",
        "world",
        "rpg",
        "sessions",
        "oracles",
        "importer",
        "hud",
    ]
