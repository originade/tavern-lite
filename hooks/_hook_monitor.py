#!/usr/bin/env python3
"""
Stdlib-only structured monitoring helper for Tavern-Lite Narrator hooks.

Writes compact JSONL events to `<data_dir>/hook-monitor.jsonl` (auto-trimmed to
the latest 300 entries) so both the Tavern-Lite HUD and local inspection can
verify 1-call PreInvocation injection, latency, PostInvocation termination,
and any fallbacks or errors.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_LOG_LINES = 300


def resolve_data_dir() -> Path:
    for env_key in ("TAVERN_DATA_DIR", "PLUGIN_DATA"):
        raw = os.environ.get(env_key, "").strip()
        if raw:
            return Path(os.path.expandvars(raw)).expanduser().resolve()
    ag_default = (Path.home() / ".gemini" / "antigravity" / "plugin_data" / "tavern-lite").resolve()
    if ag_default.exists():
        return ag_default
    return (Path.home() / ".tavern-lite").resolve()


def monitor_log_path() -> Path:
    return resolve_data_dir() / "hook-monitor.jsonl"


def record_hook_event(event: dict[str, Any]) -> None:
    """Append a structured hook telemetry event (best-effort, never raises)."""
    try:
        log_path = monitor_log_path()
        log_path.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            **event,
        }
        line = json.dumps(entry, separators=(",", ":"))
        existing: list[str] = []
        if log_path.exists():
            try:
                existing = [ln for ln in log_path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
            except OSError:
                existing = []
        existing.append(line)
        if len(existing) > MAX_LOG_LINES:
            existing = existing[-MAX_LOG_LINES:]
        log_path.write_text("\n".join(existing) + "\n", encoding="utf-8")
    except Exception:
        pass
