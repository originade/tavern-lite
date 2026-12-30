#!/usr/bin/env python3
"""
Tavern-Lite MCP Server & Interactive Side-Pane App
--------------------------------------------------
Self-contained plain-Markdown Lorebook (keyword/wikilink trigger scanning + SQLite FTS5,
optionally compatible with external Markdown apps like Obsidian),
Living World State, SillyTavern-style Turn Packet Compiler, Swipe Archiver,
Pluggable Solo-RPG Ruleset Engine + Character Sheets, Oracles,
and an interactive MCP App Side Pane HUD ("Tavern-Lite").
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import mimetypes
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import urllib.error
import urllib.request
from datetime import date as date_cls, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml

_FAST_HOOK_IMPORT = os.environ.get("TAVERN_HOOK_FAST_IMPORT") == "1"
if _FAST_HOOK_IMPORT:
    CallToolResult = Any  # type: ignore[misc,assignment]
    TextContent = Any  # type: ignore[misc,assignment]
else:
    from mcp.server.mcpserver import MCPServer
    from mcp.types import CallToolResult, TextContent

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
STARTER_VAULT = PLUGIN_ROOT / "starter-vault"
_CLI_DATA_DIR: Path | None = None
_CLI_VAULT_PATH: Path | None = None
_INITIALIZED_VAULTS: set[Path] = set()
RNG = secrets.SystemRandom()

APP_URI = "ui://tavern-lite/app.html"

PANE_META = {
    "ui": {"resourceUri": APP_URI},
    "com.google.antigravity/ui": {
        "entrypoints": [
            {"type": "aux_pane", "title": "Tavern-Lite"},
            {"type": "global", "title": "Tavern-Lite"},
        ]
    },
}

APP_ONLY_META = {"ui": {"visibility": ["app"]}}

class _FastHookMCPStub:
    """Zero-dependency passthrough stub used ONLY by PreInvocation hook workers (~30ms startup)."""

    def tool(self, *args: Any, **kwargs: Any):
        return lambda fn: fn

    def resource(self, *args: Any, **kwargs: Any):
        return lambda fn: fn


if _FAST_HOOK_IMPORT:
    mcp: Any = _FastHookMCPStub()
else:
    mcp = MCPServer(
        "tavern-lite",
        instructions=(
            "Tavern-Lite manages a self-contained plain-Markdown RP vault (manageable directly in the "
            "Tavern-Lite Side Pane HUD and Antigravity editor, or optionally in external apps like Obsidian): "
            "multi-scenario living world state, SillyTavern-style keyword/wikilink lorebooks, SQLite FTS5 search, "
            "turn packet compilation, git-backed swipe history, pluggable solo-RPG rulesets/character sheets, "
            "oracles, and an interactive Side Pane HUD (`open_tavern`)."
        ),
    )

# ---------------------------------------------------------------------------
# Path & Frontmatter Helpers
# ---------------------------------------------------------------------------

def _expand_path(raw: str) -> Path:
    return Path(os.path.expandvars(raw)).expanduser().resolve()


def _data_dir() -> Path:
    if _CLI_DATA_DIR is not None:
        return _CLI_DATA_DIR
    for env_key in ("TAVERN_DATA_DIR", "PLUGIN_DATA"):
        env_dir = os.environ.get(env_key, "").strip()
        if env_dir:
            return _expand_path(env_dir)
    return (Path.home() / ".tavern-lite").resolve()


def _config_file() -> Path:
    return _data_dir() / "config.json"


def _read_config() -> dict[str, Any]:
    cfg_path = _config_file()
    if not cfg_path.exists():
        return {}
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _write_config(cfg: dict[str, Any]) -> Path:
    cfg_path = _config_file()
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    return cfg_path


OPTIONAL_ADDONS: list[dict[str, str]] = [
    {
        "id": "lifesim",
        "label": "Life-Sim Expansion",
        "description": (
            "Optional living-town simulation: 2-tier visual World Map & travel, NPC schedules with "
            "Fog of War, coarse Needs, Cash/Bills/Work Shifts, Relationship meters, and In-Game Phone."
        ),
        "docs": "docs/life-sim.md",
    },
]
ALL_ADDON_IDS: tuple[str, ...] = tuple(a["id"] for a in OPTIONAL_ADDONS)


def get_enabled_addons() -> list[str]:
    """Return enabled optional add-on IDs (dormant/off by default unless enabled in config.json or TAVERN_ENABLE_ADDONS)."""
    enabled: set[str] = set()
    env_raw = os.environ.get("TAVERN_ENABLE_ADDONS", "").strip().lower()
    if env_raw:
        tokens = {t.strip() for t in re.split(r"[,;\s]+", env_raw) if t.strip()}
        if "all" in tokens or "1" in tokens or "true" in tokens:
            enabled.update(ALL_ADDON_IDS)
        else:
            enabled.update(t for t in tokens if t in ALL_ADDON_IDS)
    cfg = _read_config()
    raw_list = cfg.get("enabled_addons")
    if isinstance(raw_list, list):
        for item in raw_list:
            aid = str(item).strip().lower()
            if aid in ALL_ADDON_IDS:
                enabled.add(aid)
    if cfg.get("enable_lifesim_addon") is True:
        enabled.add("lifesim")
    return [aid for aid in ALL_ADDON_IDS if aid in enabled]


def is_addon_enabled(addon_id: str) -> bool:
    return addon_id.strip().lower() in get_enabled_addons()


def _sync_lifesim_agent_file(enabled: bool) -> bool:
    """Install or remove `agents/tavern-texter.md` so dormant installs keep `<subagents>` uncluttered."""
    src = PLUGIN_ROOT / "tavern_lite" / "sim" / "agents" / "tavern-texter.md"
    dst = PLUGIN_ROOT / "agents" / "tavern-texter.md"
    try:
        if enabled:
            if src.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                return True
        else:
            if dst.exists():
                dst.unlink()
        return dst.exists()
    except OSError:
        return dst.exists()


def set_addon_enabled(addon_id: str, enabled: bool) -> dict[str, Any]:
    """Enable or disable an optional built-in add-on persistently in `${PLUGIN_DATA}/config.json`."""
    aid = addon_id.strip().lower()
    if aid not in ALL_ADDON_IDS:
        raise ValueError(f"Unknown add-on '{addon_id}'. Available add-ons: {', '.join(ALL_ADDON_IDS)}")
    cfg = _read_config()
    cur = {str(x).strip().lower() for x in (cfg.get("enabled_addons") or []) if str(x).strip().lower() in ALL_ADDON_IDS}
    if enabled:
        cur.add(aid)
    else:
        cur.discard(aid)
    cfg["enabled_addons"] = [x for x in ALL_ADDON_IDS if x in cur]
    cfg.pop("enable_lifesim_addon", None)
    cfg_path = _write_config(cfg)

    agent_installed = False
    if aid == "lifesim":
        agent_installed = _sync_lifesim_agent_file(enabled)
        if enabled and not _FAST_HOOK_IMPORT:
            import importlib

            importlib.import_module("tavern_lite.sim")

    return {
        "addon": aid,
        "enabled": is_addon_enabled(aid),
        "enabled_addons": get_enabled_addons(),
        "config_file": str(cfg_path),
        "agent_installed": agent_installed,
    }


def list_addons_status() -> list[dict[str, Any]]:
    active = set(get_enabled_addons())
    return [{**item, "enabled": item["id"] in active} for item in OPTIONAL_ADDONS]


# ---------------------------------------------------------------------------
# Chat <-> Story Binding & Auto-Rename Helpers
# ---------------------------------------------------------------------------

def get_chat_preferences() -> dict[str, Any]:
    cfg = _read_config()
    raw_bindings = cfg.get("chat_bindings")
    bindings = raw_bindings if isinstance(raw_bindings, dict) else {}
    return {
        "auto_rename_chat": bool(cfg.get("auto_rename_chat", True)),
        "last_active_scenario": cfg.get("last_active_scenario") if isinstance(cfg.get("last_active_scenario"), str) else None,
        "last_active_conversation_id": (
            cfg.get("last_active_conversation_id")
            if isinstance(cfg.get("last_active_conversation_id"), str)
            else None
        ),
        "chat_bindings": bindings,
    }


def update_chat_preferences(
    auto_rename_chat: bool | None = None,
    last_active_scenario: str | None = None,
    last_active_conversation_id: str | None = None,
    unbind_conversation_id: str | None = None,
    unbind_scenario: str | None = None,
) -> dict[str, Any]:
    cfg = _read_config()
    changed = False
    if auto_rename_chat is not None:
        val = bool(auto_rename_chat)
        if cfg.get("auto_rename_chat") != val:
            cfg["auto_rename_chat"] = val
            changed = True
    if last_active_scenario is not None:
        clean_slug = last_active_scenario.strip() or None
        if cfg.get("last_active_scenario") != clean_slug:
            if clean_slug:
                cfg["last_active_scenario"] = clean_slug
            else:
                cfg.pop("last_active_scenario", None)
            changed = True
    if last_active_conversation_id is not None:
        clean_cid = last_active_conversation_id.strip() or None
        if cfg.get("last_active_conversation_id") != clean_cid:
            if clean_cid:
                cfg["last_active_conversation_id"] = clean_cid
            else:
                cfg.pop("last_active_conversation_id", None)
            changed = True
    if unbind_conversation_id or unbind_scenario:
        bindings = dict(cfg.get("chat_bindings") or {}) if isinstance(cfg.get("chat_bindings"), dict) else {}
        if unbind_conversation_id and unbind_conversation_id in bindings:
            bindings.pop(unbind_conversation_id, None)
            changed = True
        if unbind_scenario:
            target_slug = unbind_scenario.strip()
            removed = [k for k, v in bindings.items() if isinstance(v, dict) and v.get("scenario") == target_slug]
            for k in removed:
                bindings.pop(k, None)
                changed = True
        cfg["chat_bindings"] = bindings
    if changed:
        _write_config(cfg)
    return get_chat_preferences()


_LOOPBACK_LS_RE = re.compile(r"^(?:localhost|127\.0\.0\.1|\[::1\]):\d{1,5}$", re.IGNORECASE)


def _call_conversation_service(method: str, payload: dict[str, Any], timeout: float = 1.5) -> dict[str, Any] | None:
    ls_addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    if not ls_addr or not csrf or not _LOOPBACK_LS_RE.fullmatch(ls_addr):
        return None
    url = f"http://{ls_addr}/product.v1.ConversationService/{method}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": csrf,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            data = json.loads(raw) if raw.strip() else {}
            return data if isinstance(data, dict) else None
    except (OSError, urllib.error.URLError, json.JSONDecodeError, ValueError):
        return None


def try_rename_conversation(conversation_id: str, title: str) -> dict[str, Any]:
    cid = (conversation_id or "").strip()
    clean_title = (title or "").strip()
    if not cid or not clean_title:
        return {"renamed": False, "reason": "missing_id_or_title"}
    res = _call_conversation_service(
        "UpdateConversation",
        {"conversationId": cid, "annotations": {"title": clean_title}},
        timeout=2.0,
    )
    if res is None:
        return {"renamed": False, "reason": "ls_env_unavailable"}
    return {"renamed": True, "conversation_id": cid, "title": clean_title}


def try_detect_active_conversation() -> tuple[str | None, str | None]:
    env_cid = os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip()
    if env_cid:
        res = _call_conversation_service("GetConversation", {"conversationId": env_cid}, timeout=0.8)
        title = ((res or {}).get("annotations") or {}).get("title") if isinstance(res, dict) else None
        return env_cid, (str(title) if title else None)
    listing = _call_conversation_service("ListConversations", {"pageSize": 5, "includeArchived": False}, timeout=0.8)
    if isinstance(listing, dict):
        convs = listing.get("conversations")
        if isinstance(convs, list):
            for c in convs:
                if not isinstance(c, dict):
                    continue
                meta = c.get("metadata") or {}
                if meta.get("parentConversationId"):
                    continue
                cid = str(c.get("id") or "").strip()
                if cid:
                    ann = c.get("annotations") or {}
                    title = str(ann.get("title") or "").strip() or None
                    return cid, title
    return None, None


def bind_conversation_to_scenario(
    scenario_slug: str,
    scenario_title: str,
    conversation_id: str | None = None,
    rename_chat: bool | None = None,
) -> dict[str, Any]:
    clean_slug = scenario_slug.strip()
    clean_title = scenario_title.strip() or clean_slug
    detected_cid, _ = (conversation_id.strip(), None) if (conversation_id and conversation_id.strip()) else try_detect_active_conversation()
    cfg = _read_config()
    cfg["last_active_scenario"] = clean_slug
    should_rename = bool(cfg.get("auto_rename_chat", True)) if rename_chat is None else bool(rename_chat)
    rename_res: dict[str, Any] = {"renamed": False, "reason": "no_conversation_id"}
    if detected_cid:
        cfg["last_active_conversation_id"] = detected_cid
        bindings = dict(cfg.get("chat_bindings") or {}) if isinstance(cfg.get("chat_bindings"), dict) else {}
        bindings[detected_cid] = {
            "scenario": clean_slug,
            "title": clean_title,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }
        cfg["chat_bindings"] = bindings
        _write_config(cfg)
        if should_rename:
            rename_res = try_rename_conversation(detected_cid, clean_title)
        else:
            rename_res = {"renamed": False, "reason": "auto_rename_disabled"}
    else:
        _write_config(cfg)
    return {
        "ok": True,
        "bound": bool(detected_cid),
        "conversation_id": detected_cid,
        "scenario": clean_slug,
        "title": clean_title,
        "auto_rename_chat": bool(cfg.get("auto_rename_chat", True)),
        "renamed": bool(rename_res.get("renamed")),
        "rename_detail": rename_res,
    }


def resolve_preferred_scenario(
    scenarios: list[dict[str, Any]],
    explicit_scenario: str | None = None,
    conversation_id: str | None = None,
) -> tuple[str | None, dict[str, Any]]:
    prefs = get_chat_preferences()
    if not scenarios:
        return None, {
            "source": "empty",
            "auto_rename_chat": prefs["auto_rename_chat"],
            "conversation_id": conversation_id or prefs["last_active_conversation_id"],
            "bound_scenario": None,
            "assigned_chat_count": 0,
        }

    by_slug = {str(s["slug"]): s for s in scenarios if s.get("slug")}
    bindings = prefs["chat_bindings"]
    detected_cid, detected_title = (
        (conversation_id.strip(), None)
        if (conversation_id and conversation_id.strip())
        else try_detect_active_conversation()
    )
    active_cid = detected_cid or prefs.get("last_active_conversation_id")
    bound_entry = bindings.get(active_cid) if active_cid and isinstance(bindings.get(active_cid), dict) else None
    bound_slug = (
        str(bound_entry["scenario"])
        if bound_entry and str(bound_entry.get("scenario") or "") in by_slug
        else None
    )

    chosen: str | None = None
    source = "default"
    if explicit_scenario and explicit_scenario in by_slug:
        chosen = explicit_scenario
        source = "explicit"
    elif bound_slug:
        chosen = bound_slug
        source = "chat_binding"
    elif detected_title:
        norm_t = re.sub(r"^(?:rp\s*[-:—·]\s*|📖\s*)", "", detected_title.strip(), flags=re.IGNORECASE).strip().lower()
        for s in scenarios:
            stitle = str(s.get("title") or "").strip().lower()
            sslug = str(s.get("slug") or "").strip().lower()
            if norm_t and (norm_t == stitle or norm_t == sslug):
                chosen = str(s["slug"])
                source = "chat_title"
                break
    if not chosen:
        last_slug = prefs.get("last_active_scenario")
        if last_slug and last_slug in by_slug:
            chosen = last_slug
            source = "last_active"
        else:
            chosen = scenarios[0]["slug"]
            source = "default"

    assigned_chats = [
        cid for cid, info in bindings.items() if isinstance(info, dict) and info.get("scenario") == chosen
    ]
    return chosen, {
        "source": source,
        "auto_rename_chat": prefs["auto_rename_chat"],
        "conversation_id": active_cid,
        "bound_scenario": bound_slug,
        "assigned_chat_count": len(assigned_chats),
    }


def _resolve_default_vault() -> tuple[Path, str]:
    if _CLI_VAULT_PATH is not None:
        return _CLI_VAULT_PATH, "cli"
    env_vault = os.environ.get("TAVERN_VAULT_PATH", "").strip()
    if env_vault:
        return _expand_path(env_vault), "env"
    cfg_vault = str(_read_config().get("vault_path", "")).strip()
    if cfg_vault:
        return _expand_path(cfg_vault), "config"
    return (_data_dir() / "vault").resolve(), "default"


def _ensure_vault_initialized(root: Path) -> None:
    if root in _INITIALIZED_VAULTS and root.exists():
        return
    newly_created = not root.exists()
    root.mkdir(parents=True, exist_ok=True)
    (root / "scenarios").mkdir(parents=True, exist_ok=True)

    if STARTER_VAULT.exists():
        for src in STARTER_VAULT.rglob("*"):
            if src.name in {".gitkeep", ".DS_Store"}:
                continue
            rel = src.relative_to(STARTER_VAULT)
            dst = root / rel
            if src.is_dir():
                dst.mkdir(parents=True, exist_ok=True)
            elif not dst.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)

    if newly_created and not (root / ".git").exists():
        try:
            subprocess.run(["git", "init", "-q"], cwd=root, check=False, capture_output=True)
        except OSError:
            pass

    _INITIALIZED_VAULTS.add(root)


def _vault(vault_path: str | None = None) -> Path:
    if vault_path:
        root = _expand_path(vault_path)
        if not root.exists():
            raise ValueError(f"Vault path does not exist: {root}")
        return root
    root, _ = _resolve_default_vault()
    _ensure_vault_initialized(root)
    return root


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.strip().lower()).strip("-")
    if not slug:
        raise ValueError(f"Could not derive a valid slug from: {text!r}")
    return slug


def _scenario_dir(scenario: str, vault_path: str | None = None) -> Path:
    root = _vault(vault_path)
    slug = _slugify(scenario)
    scenarios_root = (root / "scenarios").resolve()
    sdir = (scenarios_root / slug).resolve()
    if not sdir.is_relative_to(scenarios_root):
        raise ValueError("Invalid scenario path.")
    if not sdir.exists():
        raise ValueError(f"Scenario not found: {slug} (looked in {sdir})")
    return sdir


def _split_frontmatter(raw: str) -> tuple[dict[str, Any], str]:
    if raw.startswith("---\n") or raw.startswith("---\r\n"):
        m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n?(.*)$", raw, re.DOTALL)
        if m:
            try:
                data = yaml.safe_load(m.group(1)) or {}
                if not isinstance(data, dict):
                    data = {}
            except yaml.YAMLError:
                data = {}
            return data, m.group(2)
    return {}, raw


def _render_markdown(frontmatter: dict[str, Any], body: str) -> str:
    fm_str = yaml.safe_dump(frontmatter, sort_keys=False, allow_unicode=True).strip()
    clean_body = body.lstrip("\n")
    return f"---\n{fm_str}\n---\n\n{clean_body.rstrip()}\n"


def _strip_gm_secrets(body: str) -> str:
    """Removes any `## GM Secrets` section (up to the next H1/H2 heading or EOF)."""
    return re.sub(
        r"(?ms)^##\s+GM Secrets\b.*?(?=^#{1,2}\s|\Z)",
        "",
        body,
    ).strip()


def _extract_gm_secrets(body: str) -> str:
    m = re.search(r"(?ms)^##\s+GM Secrets\b\s*\n(.*?)(?=^#{1,2}\s|\Z)", body)
    return m.group(1).strip() if m else ""


def _git_commit_quiet(vault_root: Path, message: str) -> str:
    if not (vault_root / ".git").exists():
        return "skipped (not a git repo)"
    try:
        subprocess.run(["git", "add", "-A"], cwd=vault_root, check=True, capture_output=True)
        diff = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=vault_root)
        if diff.returncode == 0:
            return "no changes"
        subprocess.run(
            ["git", "commit", "-q", "-m", message],
            cwd=vault_root,
            check=True,
            capture_output=True,
        )
        return "committed"
    except subprocess.CalledProcessError as exc:
        return f"git warning: {exc.stderr.decode(errors='ignore').strip()}"


_REALTIME_CLOCK_CACHE: dict[str, tuple[int, bool, str]] = {}


def _realtime_clock_config(state_path: Path) -> tuple[bool, str]:
    scen_md = state_path.parent / "scenario.md"
    if not scen_md.exists():
        return False, ""
    try:
        mtime_ns = scen_md.stat().st_mtime_ns
    except OSError:
        return False, ""
    key = str(scen_md)
    cached = _REALTIME_CLOCK_CACHE.get(key)
    if cached is not None and cached[0] == mtime_ns:
        return cached[1], cached[2]
    try:
        fm, _ = _split_frontmatter(scen_md.read_text(encoding="utf-8"))
    except OSError:
        return False, ""
    enabled = bool(fm.get("realtime_clock"))
    tz_name = str(fm.get("timezone") or "").strip()
    _REALTIME_CLOCK_CACHE[key] = (mtime_ns, enabled, tz_name)
    return enabled, tz_name


def _apply_realtime_clock(state_path: Path, data: dict[str, Any]) -> dict[str, Any]:
    if state_path.name != "state.yaml":
        return data
    enabled, tz_name = _realtime_clock_config(state_path)
    if not enabled:
        return data
    try:
        now = datetime.now(ZoneInfo(tz_name)) if tz_name else datetime.now().astimezone()
    except ZoneInfoNotFoundError:
        now = datetime.now().astimezone()
    data["date"] = now.strftime("%Y-%m-%d")
    data["day_of_week"] = now.strftime("%A")
    data["time"] = now.strftime("%H:%M")
    return data


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    out = data if isinstance(data, dict) else {}
    return _apply_realtime_clock(path, out)


def _write_yaml(path: Path, data: dict[str, Any]) -> None:
    _apply_realtime_clock(path, data)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )


def _active_session_path(sdir: Path, session_file: str | None = None) -> Path | None:
    sessions_dir = sdir / "sessions"
    if session_file:
        p = Path(session_file)
        if not p.is_absolute():
            norm = session_file.replace("\\", "/")
            p = sessions_dir / session_file if not norm.startswith("sessions/") else sdir / session_file
        p = p.resolve()
        if not p.is_relative_to(sdir.resolve()):
            raise ValueError("Session path escapes scenario directory.")
        return p if p.exists() else None

    state = _read_yaml(sdir / "state.yaml")
    active = state.get("active_session")
    if active:
        active_p = Path(str(active))
        cand = active_p.resolve() if active_p.is_absolute() else (sdir / active_p).resolve()
        if cand.exists():
            return cand

    if not sessions_dir.exists():
        return None
    files = sorted(
        [p for p in sessions_dir.glob("session-*.md") if p.is_file()],
        key=lambda p: p.name,
    )
    return files[-1] if files else None


def _parse_iso_date(val: Any) -> date_cls | None:
    if not val:
        return None
    m = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", str(val))
    if not m:
        return None
    try:
        return date_cls.fromisoformat(m.group(1))
    except ValueError:
        return None


def _format_world_stamp(state: dict[str, Any]) -> str:
    d_obj = _parse_iso_date(state.get("date"))
    day = str(state.get("day_of_week") or "").strip()
    tm = str(state.get("time") or "").strip()
    if d_obj:
        day_short = day[:3] if day else d_obj.strftime("%a")
        date_str = f"{day_short} {d_obj.strftime('%b')} {d_obj.day}, {d_obj.year}"
    else:
        date_str = " ".join(p for p in [day, str(state.get("date") or "").strip()] if p)
    if date_str and tm:
        return f"{date_str} · {tm}"
    return date_str or tm


def _relative_day_label(target_val: Any, ref_val: Any) -> str | None:
    td = _parse_iso_date(target_val)
    rd = _parse_iso_date(ref_val)
    if not td or not rd:
        return None
    delta = (td - rd).days
    if delta == 0:
        return "today"
    if delta == -1:
        return "yesterday"
    if delta == 1:
        return "tomorrow"
    if delta < -1:
        days = abs(delta)
        if days < 14:
            return f"{days} days ago"
        if days < 60:
            return f"{days // 7} weeks ago"
        return f"~{days // 30} months ago"
    if delta < 14:
        return f"in {delta} days"
    if delta < 60:
        return f"in {delta // 7} weeks"
    return f"in ~{delta // 30} months"


def _partition_calendar_events(events: list[str], ref_date: Any) -> tuple[list[str], list[str]]:
    rd = _parse_iso_date(ref_date)
    active: list[str] = []
    passed: list[str] = []
    for raw in events or []:
        s = str(raw).strip()
        if not s:
            continue
        ed = _parse_iso_date(s)
        if ed and rd:
            rel = _relative_day_label(ed.isoformat(), rd.isoformat())
            if (ed - rd).days < 0:
                passed.append(f"{s} [{rel}]" if rel else s)
            else:
                active.append(f"{s} [{rel}]" if rel else s)
        else:
            active.append(s)
    return active, passed


def _parse_session_turns(text: str) -> tuple[str, list[dict[str, Any]]]:
    """Splits a session doc into header + list of turn dicts."""
    pattern = re.compile(r"(?m)^###\s+(Player|Narrator|Opening|System)\b([^\n]*)\n")
    matches = list(pattern.finditer(text))
    if not matches:
        return text.strip(), []
    header = text[: matches[0].start()].strip()
    turns: list[dict[str, Any]] = []
    for idx, m in enumerate(matches):
        start = m.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        raw_content = text[start:end]
        cleaned_content = re.sub(
            r"\n*---\n+<!--\s*scene-break:[^>]*-->\s*$",
            "",
            raw_content,
            flags=re.IGNORECASE,
        ).strip()
        turns.append(
            {
                "index": idx + 1,
                "role": m.group(1),
                "meta": m.group(2).strip(" ·|-"),
                "heading": m.group(0).strip(),
                "content": cleaned_content,
                "start": m.start(),
                "end": end,
            }
        )
    return header, turns


def _roll_log_path(sdir: Path) -> Path:
    return sdir / "gm-notes" / ".roll-log.json"


def _append_roll_log(sdir: Path, entry: dict[str, Any]) -> list[dict[str, Any]]:
    path = _roll_log_path(sdir)
    path.parent.mkdir(parents=True, exist_ok=True)
    log: list[dict[str, Any]] = []
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                log = loaded
        except json.JSONDecodeError:
            log = []
    entry_with_ts = {"ts": datetime.now().strftime("%H:%M:%S"), **entry}
    log.insert(0, entry_with_ts)
    log = log[:30]
    path.write_text(json.dumps(log, indent=2), encoding="utf-8")
    return log


def _read_roll_log(sdir: Path) -> list[dict[str, Any]]:
    path = _roll_log_path(sdir)
    if not path.exists():
        return []
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, list) else []
    except json.JSONDecodeError:
        return []


# ---------------------------------------------------------------------------
# SQLite FTS5 Indexer
# ---------------------------------------------------------------------------

def _db_path(vault_root: Path) -> Path:
    return vault_root / ".tavern-index.sqlite"


def _sync_fts_index(vault_root: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(_db_path(vault_root))
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS files (
            rel_path TEXT PRIMARY KEY,
            scenario TEXT NOT NULL,
            category TEXT NOT NULL,
            title TEXT NOT NULL,
            mtime_ns INTEGER NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5(
            rel_path UNINDEXED,
            scenario UNINDEXED,
            category UNINDEXED,
            title,
            public_body,
            gm_secrets,
            tokenize = 'porter unicode61'
        )
        """
    )

    existing = {
        row[0]: row[1]
        for row in conn.execute("SELECT rel_path, mtime_ns FROM files").fetchall()
    }
    seen: set[str] = set()
    scenarios_root = vault_root / "scenarios"

    if scenarios_root.exists():
        for md in scenarios_root.rglob("*.md"):
            if "_swipes" in md.parts or any(part.startswith(".") for part in md.parts):
                continue
            rel = md.relative_to(vault_root).as_posix()
            seen.add(rel)
            mtime = md.stat().st_mtime_ns
            if existing.get(rel) == mtime:
                continue

            parts = md.relative_to(scenarios_root).parts
            if len(parts) < 2:
                continue
            scenario = parts[0]
            category = parts[1] if len(parts) > 2 else "root"

            raw = md.read_text(encoding="utf-8", errors="ignore")
            fm, body = _split_frontmatter(raw)
            title = str(fm.get("name") or fm.get("title") or md.stem)
            public_body = _strip_gm_secrets(body)
            secrets_body = _extract_gm_secrets(body)

            conn.execute("DELETE FROM docs_fts WHERE rel_path = ?", (rel,))
            conn.execute(
                "INSERT INTO docs_fts (rel_path, scenario, category, title, public_body, gm_secrets) VALUES (?, ?, ?, ?, ?, ?)",
                (rel, scenario, category, title, public_body, secrets_body),
            )
            conn.execute(
                "INSERT OR REPLACE INTO files (rel_path, scenario, category, title, mtime_ns) VALUES (?, ?, ?, ?, ?)",
                (rel, scenario, category, title, mtime),
            )

    stale = set(existing.keys()) - seen
    for rel in stale:
        conn.execute("DELETE FROM docs_fts WHERE rel_path = ?", (rel,))
        conn.execute("DELETE FROM files WHERE rel_path = ?", (rel,))

    conn.commit()
    return conn


# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Feature Modules & Presets
# ---------------------------------------------------------------------------

FEATURE_MODULES: list[dict[str, str]] = [
    {
        "id": "craft",
        "label": "Craft Packs",
        "description": "Modular style presets & FrankenWIRE-lite craft packs (_styles/packs/).",
    },
    {
        "id": "continuity",
        "label": "Deep Continuity",
        "description": "Progress clocks, calendar events, Scene Digests, Cold Clue Ledger, and async Clerk.",
    },
    {
        "id": "oracles",
        "label": "Oracles & Dice",
        "description": "Mythic Fate/Scene checks, Chaos Factor, YAML oracle tables, and dice roller.",
    },
    {
        "id": "rpg",
        "label": "Rulesets & Sheets",
        "description": "Pluggable solo-RPG rulesets, character sheets, tracks, inventory, and stat checks.",
    },
    {
        "id": "backdrops",
        "label": "Visuals & Backdrops",
        "description": "Cached 16:9 location backdrop banners and inline turn scene illustrations.",
    },
    {
        "id": "lifesim",
        "label": "Life-Sim",
        "description": "Opt-in Sims-style living world: map & travel, NPC schedules/Fog of War, needs, economy & phone.",
    },
]

ALL_FEATURE_IDS: tuple[str, ...] = tuple(f["id"] for f in FEATURE_MODULES)
OPT_IN_FEATURE_IDS: tuple[str, ...] = ("lifesim",)
LEGACY_DEFAULT_FEATURE_IDS: tuple[str, ...] = tuple(
    f["id"] for f in FEATURE_MODULES if f["id"] not in OPT_IN_FEATURE_IDS
)

FEATURE_PRESETS: dict[str, dict[str, Any]] = {
    "barebones": {
        "label": "Barebones",
        "description": "Pure character & location RP with Story, Cast/Lore, and Craft Packs.",
        "features": ["craft"],
    },
    "living-world": {
        "label": "Living World",
        "description": "Adds progress clocks, calendar, Scene Digests, Cold Clue Ledger, async Clerk, and backdrops.",
        "features": ["craft", "continuity", "backdrops"],
    },
    "life-sim": {
        "label": "Life-Sim",
        "description": "Living World plus opt-in map & travel, NPC schedules, Fog of War, needs, economy, and in-game phone.",
        "features": ["craft", "continuity", "backdrops", "lifesim"],
    },
    "solo-rpg": {
        "label": "Solo-RPG",
        "description": "Everything enabled: oracles, Chaos Factor, rulesets, character sheets, and deep continuity.",
        "features": ["craft", "continuity", "oracles", "rpg", "backdrops"],
    },
}

_PRESET_ALIASES: dict[str, str] = {
    "slice-of-life": "living-world",
    "standard": "living-world",
    "lifesim": "life-sim",
}


def get_visible_feature_modules(*, include_lifesim: bool = False) -> list[dict[str, str]]:
    """Return feature modules visible in the UI/overview (hiding `lifesim` unless the Life-Sim Add-On is enabled)."""
    show_sim = include_lifesim or is_addon_enabled("lifesim")
    if show_sim:
        return list(FEATURE_MODULES)
    return [m for m in FEATURE_MODULES if m["id"] != "lifesim"]


def get_visible_feature_presets(*, include_lifesim: bool = False) -> dict[str, dict[str, Any]]:
    """Return feature presets visible in the UI/overview (hiding `life-sim` unless the Life-Sim Add-On is enabled)."""
    show_sim = include_lifesim or is_addon_enabled("lifesim")
    if show_sim:
        return dict(FEATURE_PRESETS)
    return {k: v for k, v in FEATURE_PRESETS.items() if k != "life-sim"}


def normalize_preset_name(name: str | None) -> str:
    clean = (name or "").strip().lower()
    return _PRESET_ALIASES.get(clean, clean)


def resolve_scenario_features(scenario_fm: dict[str, Any]) -> list[str]:
    """Resolve active feature modules for a scenario.
    Legacy scenarios without a `features` key default to all core (non-opt-in) features for full backward compatibility.
    """
    raw = scenario_fm.get("features")
    if raw is None:
        preset = normalize_preset_name(str(scenario_fm.get("preset") or ""))
        if preset in FEATURE_PRESETS:
            return list(FEATURE_PRESETS[preset]["features"])
        return list(LEGACY_DEFAULT_FEATURE_IDS)
    if isinstance(raw, str):
        raw_clean = raw.strip().lower()
        if raw_clean in ALL_FEATURE_IDS:
            return [raw_clean]
        preset = normalize_preset_name(raw_clean)
        if preset in FEATURE_PRESETS:
            return list(FEATURE_PRESETS[preset]["features"])
        return []
    if isinstance(raw, list):
        wanted = {str(x).strip().lower() for x in raw}
        return [f for f in ALL_FEATURE_IDS if f in wanted]
    return list(LEGACY_DEFAULT_FEATURE_IDS)


ORACLE_TOGGLES: list[dict[str, str]] = [
    {
        "id": "use_chaos_factor",
        "label": "Chaos Factor (1–9)",
        "description": "Use Chaos Factor on the Fate Chart & Scene Checks (off = locked to CF 5, CF hidden).",
    },
    {
        "id": "auto_chaos_adjust",
        "label": "Auto-Adjust Chaos on Scene Break",
        "description": "Nudge Chaos Factor -1 (PC in control) or +1 (out of control) on /scene-break.",
    },
    {
        "id": "auto_scene_check",
        "label": "Auto Scene Check",
        "description": "Roll 1d10 Expected/Altered/Interrupted on /start-session & /scene-break and inject into Turn 1.",
    },
    {
        "id": "auto_chain_events",
        "label": "Auto-Chain Random Events",
        "description": "Automatically resolve Event Focus + Meaning Pair on Fate doubles and Altered/Interrupted scenes.",
    },
    {
        "id": "use_vault_lists",
        "label": "Roll Vault Cast & Threads",
        "description": "Pick a random active NPC from cast/ or open thread from threads/ when Event Focus targets one.",
    },
    {
        "id": "any_doubles_event",
        "label": "Any Doubles = Random Event",
        "description": "Trigger Random Events on any double 11..99 instead of doubles <= Chaos Factor.",
    },
    {
        "id": "blind_scene_checks",
        "label": "Blind Scene Checks (GM Screen)",
        "description": "Hide auto-rolled Scene Checks from the HUD log until Turn 1 commits so twists surprise you.",
    },
]

ALL_ORACLE_TOGGLE_IDS: tuple[str, ...] = tuple(t["id"] for t in ORACLE_TOGGLES)

ORACLE_CONFIG_PRESETS: dict[str, dict[str, Any]] = {
    "manual": {
        "label": "Manual",
        "description": "HUD buttons & /oracle only — zero automatic scene checks, Chaos drift, or event chaining.",
        "config": {
            "use_chaos_factor": False,
            "auto_chaos_adjust": False,
            "auto_scene_check": False,
            "auto_chain_events": False,
            "use_vault_lists": False,
            "any_doubles_event": False,
            "blind_scene_checks": False,
        },
    },
    "one-page": {
        "label": "Light (One-Page)",
        "description": "No Chaos Factor or Scene Checks; Fate Chart locked at 5, any double auto-chains Meaning.",
        "config": {
            "use_chaos_factor": False,
            "auto_chaos_adjust": False,
            "auto_scene_check": False,
            "auto_chain_events": True,
            "use_vault_lists": False,
            "any_doubles_event": True,
            "blind_scene_checks": False,
        },
    },
    "mythic": {
        "label": "Full Emulator",
        "description": "Chaos Factor 1–9, auto adjustment & Scene Checks on scene breaks, auto-chained events using vault Cast/Threads.",
        "config": {
            "use_chaos_factor": True,
            "auto_chaos_adjust": True,
            "auto_scene_check": True,
            "auto_chain_events": True,
            "use_vault_lists": True,
            "any_doubles_event": False,
            "blind_scene_checks": False,
        },
    },
}

_ORACLE_PRESET_ALIASES: dict[str, str] = {
    "full": "mythic",
    "emulator": "mythic",
    "light": "one-page",
}


def normalize_oracle_preset_name(name: str | None) -> str:
    clean = (name or "").strip().lower()
    return _ORACLE_PRESET_ALIASES.get(clean, clean)


def resolve_oracle_config(scenario_fm: dict[str, Any]) -> tuple[str, dict[str, bool]]:
    """Resolve granular per-scenario oracle procedure toggles + matched preset name."""
    base = dict(ORACLE_CONFIG_PRESETS["manual"]["config"])
    preset_raw = normalize_oracle_preset_name(str(scenario_fm.get("oracle_preset") or ""))
    if preset_raw in ORACLE_CONFIG_PRESETS:
        base.update(ORACLE_CONFIG_PRESETS[preset_raw]["config"])
    raw_cfg = scenario_fm.get("oracle_config")
    if isinstance(raw_cfg, dict):
        for tid in ALL_ORACLE_TOGGLE_IDS:
            if tid in raw_cfg and raw_cfg[tid] is not None:
                base[tid] = bool(raw_cfg[tid])
    matched = next(
        (k for k, v in ORACLE_CONFIG_PRESETS.items() if v["config"] == base),
        "custom",
    )
    return matched, base


def load_scenario_oracle_context(sdir: Path) -> tuple[set[str], str, dict[str, bool]]:
    """Load (features_set, oracle_preset, oracle_config) from scenario.md."""
    scen_path = sdir / "scenario.md"
    raw = scen_path.read_text(encoding="utf-8") if scen_path.exists() else ""
    fm, _ = _split_frontmatter(raw)
    features = set(resolve_scenario_features(fm))
    preset, cfg = resolve_oracle_config(fm)
    return features, preset, cfg


ORACLE_BUNDLES: list[dict[str, str]] = [
    {
        "id": "theme-characters",
        "label": "Characters & Motives",
        "description": "Universal character demeanor, inner drives, and conversational angles (2-word sparks, any era).",
    },
    {
        "id": "theme-scenes",
        "label": "Scenes & Sensory",
        "description": "Era-agnostic room atmosphere, sensory details, physical props, and plot twists (2-word sparks).",
    },
    {
        "id": "theme-exploration",
        "label": "Wilderness & High Seas",
        "description": "Overland terrain, coastal & maritime landmarks, camps/ports, and travel snags (2-word sparks).",
    },
    {
        "id": "theme-speculative",
        "label": "Magic, Tech & Factions",
        "description": "Separate Fantasy arcane omens, Sci-Fi tech anomalies, and large-scale Faction moves (2-word sparks).",
    },
    {
        "id": "slice-of-life-friction",
        "label": "Modern Slice of Life",
        "description": "Opt-in modern everyday snags, conversational subtext, off-screen routines, and small joys.",
    },
]

ALL_ORACLE_BUNDLE_IDS: tuple[str, ...] = tuple(b["id"] for b in ORACLE_BUNDLES)
DEFAULT_ORACLE_BUNDLES: list[str] = ["theme-characters", "theme-scenes"]


def is_oracle_bundle_doc(data: dict[str, Any], pack_name: str = "") -> bool:
    raw_b = data.get("bundle")
    if isinstance(raw_b, bool):
        return raw_b
    if isinstance(raw_b, str) and raw_b.strip().lower() in ("true", "1", "yes", "elements", "optional", "default", "bundle"):
        return True
    return pack_name in ALL_ORACLE_BUNDLE_IDS


def discover_oracle_bundles(root: Path | None = None) -> list[dict[str, Any]]:
    """Dynamically discover toggleable oracle bundles from `<vault>/_oracles/*.yaml` (including drop-in packs)."""
    if root is None:
        return [dict(b, default_enabled=(b["id"] in DEFAULT_ORACLE_BUNDLES)) for b in ORACLE_BUNDLES]
    odir = root / "_oracles"
    if not odir.exists():
        return [dict(b, default_enabled=(b["id"] in DEFAULT_ORACLE_BUNDLES)) for b in ORACLE_BUNDLES]

    discovered: list[tuple[int, int, str, dict[str, Any]]] = []
    yfiles = sorted(list(odir.glob("*.yaml")) + list(odir.glob("*.yml")), key=lambda p: p.name.lower())
    for yfile in yfiles:
        data = _read_yaml(yfile)
        if not data:
            continue
        pack_id = str(data.get("name") or yfile.stem).strip()
        if not is_oracle_bundle_doc(data, pack_id):
            continue
        try:
            prio = int(data.get("priority") or 0)
        except (TypeError, ValueError):
            prio = 0
        if "default_enabled" in data and data["default_enabled"] is not None:
            def_on = bool(data["default_enabled"])
        else:
            def_on = pack_id in ("theme-characters", "theme-scenes", "elements-characters", "elements-scenes")
        label = str(data.get("label") or pack_id.replace("-", " ").title()).strip()
        desc = str(data.get("description") or "").strip()
        # Sort default-enabled first, higher-priority drop-in packs ahead, then alphabetical
        discovered.append(
            (
                -prio,
                0 if def_on else 1,
                pack_id.lower(),
                {
                    "id": pack_id,
                    "label": label,
                    "description": desc,
                    "default_enabled": def_on,
                    "priority": prio,
                },
            )
        )
    if not discovered:
        return [dict(b, default_enabled=(b["id"] in DEFAULT_ORACLE_BUNDLES)) for b in ORACLE_BUNDLES]
    discovered.sort(key=lambda item: (item[0], item[1], item[2]))
    return [item[3] for item in discovered]


def resolve_oracle_bundles(scenario_fm: dict[str, Any], root: Path | None = None) -> list[str]:
    """Resolve enabled oracle bundles for a scenario dynamically against available `_oracles/` bundles."""
    bundles = discover_oracle_bundles(root)
    valid_ids = [b["id"] for b in bundles]
    valid_map = {bid.lower(): bid for bid in valid_ids}
    default_ids = [b["id"] for b in bundles if b.get("default_enabled")]

    raw = scenario_fm.get("oracle_bundles")
    if raw is None:
        return default_ids
    if isinstance(raw, list):
        wanted = {str(x).strip().lower() for x in raw if str(x).strip()}
        matched = [valid_map[w] for w in [bid.lower() for bid in valid_ids] if w in wanted]
        return matched
    return default_ids


def load_scenario_oracle_bundles(sdir: Path) -> list[str]:
    scen_path = sdir / "scenario.md"
    raw = scen_path.read_text(encoding="utf-8") if scen_path.exists() else ""
    fm, _ = _split_frontmatter(raw)
    root = sdir.parent.parent if sdir.parent.name == "scenarios" else None
    return resolve_oracle_bundles(fm, root=root)


def _hash_obj(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _warm_cursor_path(sdir: Path) -> Path:
    return sdir / "sessions" / ".warm-cursor.json"


def _warm_pending_path(sdir: Path) -> Path:
    return sdir / "sessions" / ".warm-pending.json"


def _hook_monitor_log_path() -> Path:
    return _data_dir() / "hook-monitor.jsonl"


def _world_sync_snapshot(state: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "date", "day_of_week", "time", "weather", "location",
        "present_cast", "chaos_factor", "clocks", "scene_anchor", "upcoming_events",
    )
    return {k: state.get(k) for k in keys if state.get(k) not in (None, "", [])}


def _load_warm_cursor(sdir: Path) -> dict[str, Any]:
    p = _warm_cursor_path(sdir)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_warm_cursor(sdir: Path, data: dict[str, Any]) -> None:
    p = _warm_cursor_path(sdir)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        pass


def _load_warm_pending(sdir: Path) -> dict[str, Any]:
    p = _warm_pending_path(sdir)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_warm_pending(sdir: Path, data: dict[str, Any]) -> None:
    p = _warm_pending_path(sdir)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        pass


def _clear_warm_pending(sdir: Path) -> None:
    p = _warm_pending_path(sdir)
    try:
        if p.exists():
            p.unlink()
    except OSError:
        pass


def _parse_cli_args(argv: list[str] | None = None) -> None:
    global _CLI_DATA_DIR, _CLI_VAULT_PATH
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--data-dir", "--data_dir", dest="data_dir", default=None)
    parser.add_argument("--vault", dest="vault", default=None)
    args, _ = parser.parse_known_args(argv)
    if args.data_dir:
        _CLI_DATA_DIR = _expand_path(args.data_dir)
    if args.vault:
        _CLI_VAULT_PATH = _expand_path(args.vault)
