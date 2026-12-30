#!/usr/bin/env python3
"""
Stdlib-only helper CLI to bind an Antigravity conversation to a Tavern-Lite
scenario and optionally rename the conversation title via ConversationService.

Runs inside the agent's shell environment where ANTIGRAVITY_CONVERSATION_ID,
ANTIGRAVITY_LS_ADDRESS, and ANTIGRAVITY_CSRF_TOKEN are provided.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any


def _resolve_data_dir(explicit: str | None = None) -> Path:
    if explicit:
        return Path(os.path.expandvars(explicit)).expanduser().resolve()
    for key in ("TAVERN_DATA_DIR", "PLUGIN_DATA"):
        val = os.environ.get(key, "").strip()
        if val:
            return Path(os.path.expandvars(val)).expanduser().resolve()
    agy_default = Path.home() / ".gemini" / "antigravity" / "plugin_data" / "tavern-lite"
    if agy_default.exists():
        return agy_default.resolve()
    return (Path.home() / ".tavern-lite").resolve()


_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_LOOPBACK_LS_RE = re.compile(r"^(?:localhost|127\.0\.0\.1|\[::1\]):\d{1,5}$", re.IGNORECASE)


def _read_story_title(vault_dir: Path, slug: str) -> str:
    if not _SLUG_RE.fullmatch(slug):
        raise ValueError(f"Invalid scenario slug: {slug!r}")
    scenarios_root = (vault_dir / "scenarios").resolve()
    scen_md = (scenarios_root / slug / "scenario.md").resolve()
    if not scen_md.is_relative_to(scenarios_root) or scen_md.is_symlink():
        raise ValueError(f"Invalid scenario path for slug: {slug!r}")
    if not scen_md.exists():
        raise FileNotFoundError(f"Scenario not found: {scen_md}")
    head = scen_md.read_text(encoding="utf-8", errors="ignore")[:1600]
    m = re.search(r"(?m)^title:\s*(.+)$", head)
    if m:
        raw = m.group(1).strip().strip('"').strip("'")
        if raw:
            return raw
    return slug


def _call_ls(method: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    ls_addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    if not ls_addr or not csrf or not _LOOPBACK_LS_RE.fullmatch(ls_addr):
        return None
    req = urllib.request.Request(
        f"http://{ls_addr}/product.v1.ConversationService/{method}",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": csrf,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=2.5) as resp:
            body = resp.read().decode("utf-8")
            data = json.loads(body) if body.strip() else {}
            return data if isinstance(data, dict) else None
    except (OSError, urllib.error.URLError, json.JSONDecodeError, ValueError):
        return None


def main() -> None:
    parser = argparse.ArgumentParser(description="Bind current Antigravity chat to a Tavern-Lite scenario.")
    parser.add_argument("--scenario", required=True, help="Scenario slug")
    parser.add_argument("--conversation-id", default="", help="Override ANTIGRAVITY_CONVERSATION_ID")
    parser.add_argument("--data-dir", default="", help="Override plugin data dir")
    parser.add_argument("--title", default="", help="Custom chat title override")
    rename_grp = parser.add_mutually_exclusive_group()
    rename_grp.add_argument("--rename", dest="rename", action="store_true", default=None, help="Force rename chat")
    rename_grp.add_argument("--no-rename", dest="rename", action="store_false", help="Skip renaming chat")
    args = parser.parse_args()

    data_dir = _resolve_data_dir(args.data_dir or None)
    cfg_path = data_dir / "config.json"
    cfg: dict[str, Any] = {}
    if cfg_path.exists():
        try:
            loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cfg = loaded
        except (OSError, json.JSONDecodeError):
            cfg = {}

    raw_vp = os.environ.get("TAVERN_VAULT_PATH", "").strip() or str(cfg.get("vault_path") or "").strip()
    vault_dir = Path(os.path.expandvars(raw_vp)).expanduser().resolve() if raw_vp else (data_dir / "vault").resolve()

    slug = args.scenario.strip()
    story_title = args.title.strip() or _read_story_title(vault_dir, slug)
    conv_id = (args.conversation_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()

    cfg["last_active_scenario"] = slug
    if conv_id:
        cfg["last_active_conversation_id"] = conv_id
        bindings = dict(cfg.get("chat_bindings") or {}) if isinstance(cfg.get("chat_bindings"), dict) else {}
        bindings[conv_id] = {
            "scenario": slug,
            "title": story_title,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }
        cfg["chat_bindings"] = bindings

    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

    should_rename = bool(cfg.get("auto_rename_chat", True)) if args.rename is None else bool(args.rename)
    renamed = False
    if conv_id and should_rename:
        cur = _call_ls("GetConversation", {"conversationId": conv_id})
        cur_title = str(((cur or {}).get("annotations") or {}).get("title") or "").strip()
        if cur_title != story_title or args.rename is True:
            upd = _call_ls(
                "UpdateConversation",
                {"conversationId": conv_id, "annotations": {"title": story_title}},
            )
            renamed = upd is not None
        else:
            renamed = True

    print(
        json.dumps(
            {
                "ok": True,
                "bound": bool(conv_id),
                "conversation_id": conv_id or None,
                "scenario": slug,
                "title": story_title,
                "auto_rename_chat": bool(cfg.get("auto_rename_chat", True)),
                "renamed": renamed,
            }
        )
    )


if __name__ == "__main__":
    main()
