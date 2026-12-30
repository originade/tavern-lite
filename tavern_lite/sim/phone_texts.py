from __future__ import annotations

import re
import uuid
from datetime import date as date_cls, datetime, timedelta
from pathlib import Path
from typing import Any

from ..core import (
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
from .config import is_lifesim_enabled, is_subtoggle_enabled
from .phone import _is_relationships_enabled, sim_phone_dir
from .relationships import _resolve_cast_path, parse_iso_date
from .schedules import (
    INACTIVE_CAST_STATUSES,
    _normalize_visibility,
    _resolve_effective_clock,
    set_schedule_override,
)
from .world_map import _format_minutes, _parse_time_to_minutes

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DEFAULT_MAX_MESSAGES_PER_THREAD = 80
DEFAULT_THREAD_PREVIEW_LIMIT = 30
DEFAULT_MEETUP_DURATION_MINUTES = 120

_EXPLICIT_TS_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2})[T\s]+(\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AaPp][Mm])?)$"
)
_DATE_ONLY_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})$")


# ---------------------------------------------------------------------------
# Path & Feature Gating Helpers
# ---------------------------------------------------------------------------


def sim_texts_path(sdir: Path) -> Path:
    """Return `scenarios/<slug>/sim/phone/texts.yaml` path (never creates directories)."""
    return sim_phone_dir(sdir) / "texts.yaml"


def _require_phone_enabled(sdir: Path) -> None:
    if not is_lifesim_enabled(sdir):
        raise ValueError(
            f"Life-Sim is disabled for scenario '{sdir.name}'. "
            f"Enable it first with configure_lifesim(scenario='{sdir.name}', enabled=True)."
        )
    if not is_subtoggle_enabled(sdir, "phone"):
        raise ValueError(
            f"Life-Sim 'phone' sub-toggle is disabled for scenario '{sdir.name}'. "
            f"Enable it with configure_lifesim(scenario='{sdir.name}', phone=True)."
        )


def _is_phone_enabled(sdir: Path) -> bool:
    return is_lifesim_enabled(sdir) and is_subtoggle_enabled(sdir, "phone")


# ---------------------------------------------------------------------------
# Read-Only Store Loader & Helpers
# ---------------------------------------------------------------------------


def load_texts(sdir: Path) -> dict[str, Any]:
    """Read `sim/phone/texts.yaml` if present; strictly read-only (never creates files/dirs)."""
    path = sim_texts_path(sdir)
    if not path.exists():
        return {"version": 1, "threads": {}}
    raw = _read_yaml(path)
    if not isinstance(raw, dict):
        return {"version": 1, "threads": {}}
    raw_threads = raw.get("threads")
    threads: dict[str, dict[str, Any]] = {}
    if isinstance(raw_threads, dict):
        for raw_key, entry in raw_threads.items():
            if not isinstance(entry, dict):
                continue
            try:
                norm_key = _slugify(str(entry.get("npc_slug") or raw_key))
            except ValueError:
                norm_key = str(raw_key).strip().lower()
            if not norm_key:
                continue
            msgs = entry.get("messages")
            clean_msgs = [dict(m) for m in msgs if isinstance(m, dict)] if isinstance(msgs, list) else []
            threads[norm_key] = {
                "npc_slug": norm_key,
                "npc_name": str(entry.get("npc_name") or norm_key).strip() or norm_key,
                "updated_at": str(entry.get("updated_at") or "").strip(),
                "messages": clean_msgs,
            }
    return {
        "version": int(raw.get("version") or 1),
        "threads": threads,
    }


def _save_texts(sdir: Path, store: dict[str, Any]) -> None:
    path = sim_texts_path(sdir)
    payload = {
        "version": int(store.get("version") or 1),
        "threads": store.get("threads") if isinstance(store.get("threads"), dict) else {},
    }
    _write_yaml(path, payload)


def _resolve_active_npc(sdir: Path, npc_slug: str) -> tuple[Path, dict[str, Any], str]:
    """Resolve and validate an active non-PC NPC cast card; returns `(path, frontmatter, display_name)`."""
    path = _resolve_cast_path(sdir, npc_slug)
    fm, _ = _split_frontmatter(path.read_text(encoding="utf-8"))
    if str(fm.get("type", "npc")).strip().lower() == "pc":
        raise ValueError(f"Cannot exchange phone texts with player character {path.stem!r} (type: pc).")
    status = str(fm.get("status") or "active").strip().lower()
    if status in INACTIVE_CAST_STATUSES:
        raise ValueError(f"Cannot text inactive NPC {path.stem!r} (status: {status}).")
    name = str(fm.get("name") or fm.get("title") or path.stem).strip() or path.stem
    return path, fm, name


def _resolve_text_timestamp(
    sdir: Path,
    timestamp: str | None = None,
    *,
    state: dict[str, Any] | None = None,
) -> tuple[str, str, str]:
    """Resolve explicit `YYYY-MM-DD HH:MM` timestamp, returning `(timestamp_str, iso_date, hhmm)`."""
    eff_state = state if isinstance(state, dict) else _read_yaml(sdir / "state.yaml")
    clock = _resolve_effective_clock(eff_state)
    base_date = clock.get("date") or date_cls.today().isoformat()
    base_time = str(clock.get("time") or "09:00")

    if timestamp is None or not str(timestamp).strip():
        return f"{base_date} {base_time}", base_date, base_time

    raw = str(timestamp).strip()
    m_full = _EXPLICIT_TS_RE.match(raw)
    if m_full:
        d_obj = parse_iso_date(m_full.group(1))
        if d_obj is None:
            raise ValueError(f"Invalid timestamp date in {timestamp!r}; expected YYYY-MM-DD HH:MM.")
        t_part = m_full.group(2).strip()
        # Strip optional seconds before parsing HH:MM
        t_part = re.sub(r"^(\d{1,2}:\d{2}):\d{2}", r"\1", t_part)
        mins = _parse_time_to_minutes(t_part, allow_24=False)
        hhmm = _format_minutes(mins)
        d_str = d_obj.isoformat()
        return f"{d_str} {hhmm}", d_str, hhmm

    m_date = _DATE_ONLY_RE.match(raw)
    if m_date:
        d_obj = parse_iso_date(m_date.group(1))
        if d_obj is None:
            raise ValueError(f"Invalid timestamp date {timestamp!r}; expected YYYY-MM-DD HH:MM.")
        d_str = d_obj.isoformat()
        return f"{d_str} {base_time}", d_str, base_time

    # Try time-only string (e.g. "14:35" or "2:35 PM") anchored to world clock date
    try:
        mins = _parse_time_to_minutes(raw, allow_24=False)
        hhmm = _format_minutes(mins)
        return f"{base_date} {hhmm}", base_date, hhmm
    except ValueError as exc:
        raise ValueError(
            f"Invalid timestamp {timestamp!r}; expected explicit 'YYYY-MM-DD HH:MM' format."
        ) from exc


def _touch_last_contact_date(
    sdir: Path,
    root: Path,
    cast_path: Path,
    contact_date_str: str,
) -> bool:
    """Update `last_contact_date` on `cast/<slug>.md` when relationships are enabled, preserving body & GM Secrets."""
    if not _is_relationships_enabled(sdir):
        return False
    parsed = parse_iso_date(contact_date_str)
    if parsed is None:
        return False
    iso_str = parsed.isoformat()

    raw = cast_path.read_text(encoding="utf-8")
    fm, body = _split_frontmatter(raw)
    if str(fm.get("type", "npc")).strip().lower() == "pc":
        return False
    fm["last_contact_date"] = iso_str
    fm.pop("last_decay_date", None)
    cast_path.write_text(_render_markdown(fm, body), encoding="utf-8")
    _sync_fts_index(root).close()
    return True


def _normalize_meetup_override(
    raw_override: dict[str, Any],
    *,
    clock_date: str,
    clock_time: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Validate and normalize a `meetup_override` dict.

    Returns `(stored_record, schedule_override_kwargs)`.
    """
    if not isinstance(raw_override, dict):
        raise ValueError("meetup_override must be a dict when provided.")

    loc = str(
        raw_override.get("location")
        or raw_override.get("venue")
        or raw_override.get("venue_id")
        or ""
    ).strip()
    if not loc:
        raise ValueError("meetup_override requires a non-empty 'location'.")

    room_raw = raw_override.get("room") if raw_override.get("room") is not None else raw_override.get("room_id")
    room = str(room_raw).strip() if room_raw is not None and str(room_raw).strip() else None

    date_raw = raw_override.get("date")
    eff_date = clock_date
    if date_raw is not None and str(date_raw).strip():
        parsed_d = parse_iso_date(date_raw)
        if parsed_d is None:
            raise ValueError(f"Invalid meetup_override date {date_raw!r}; expected YYYY-MM-DD.")
        eff_date = parsed_d.isoformat()

    start_time: str | None = None
    start_mins: int | None = None
    if raw_override.get("start_time") is not None and str(raw_override.get("start_time")).strip():
        start_mins = _parse_time_to_minutes(str(raw_override["start_time"]).strip(), allow_24=False)
        start_time = _format_minutes(start_mins)

    end_time: str | None = None
    if raw_override.get("end_time") is not None and str(raw_override.get("end_time")).strip():
        end_mins = _parse_time_to_minutes(str(raw_override["end_time"]).strip(), allow_24=False)
        end_time = _format_minutes(end_mins)

    raw_until = raw_override.get("until")
    if raw_until is None or not str(raw_until).strip():
        raw_until = raw_override.get("expires")

    until_arg: str | None = None
    if raw_until is not None and str(raw_until).strip():
        until_arg = str(raw_until).strip()
    elif end_time is not None:
        until_arg = f"{eff_date} {end_time}"
    elif start_mins is not None:
        end_total = start_mins + DEFAULT_MEETUP_DURATION_MINUTES
        if end_total >= 1440:
            base_d = parse_iso_date(eff_date) or date_cls.today()
            next_d = (base_d + timedelta(days=1)).isoformat()
            until_arg = f"{next_d} {_format_minutes(end_total % 1440)}"
        else:
            until_arg = f"{eff_date} {_format_minutes(end_total)}"
    elif date_raw is not None and str(date_raw).strip():
        until_arg = eff_date

    activity = str(raw_override.get("activity") or "").strip()
    reason = str(raw_override.get("reason") or "").strip()
    if not reason and activity:
        reason = activity
    elif not reason:
        reason = "Meetup"

    vis_raw = raw_override.get("visibility")
    visibility = _normalize_visibility(vis_raw, default="meetup", strict=True)

    stored: dict[str, Any] = {
        "location": loc,
        "room": room,
        "date": eff_date,
        "start_time": start_time,
        "end_time": end_time,
        "until": until_arg,
        "activity": activity or reason,
        "reason": reason,
        "visibility": visibility,
    }
    # Drop None fields for clean YAML while preserving location/reason/visibility
    stored_clean = {k: v for k, v in stored.items() if v is not None and v != ""}

    override_kwargs = {
        "location": loc,
        "room": room,
        "until": until_arg,
        "reason": reason,
        "visibility": visibility,
    }
    return stored_clean, override_kwargs


def _make_message_id(ts_str: str) -> str:
    compact = re.sub(r"[^0-9]", "", ts_str)[:12]
    suffix = uuid.uuid4().hex[:6]
    return f"msg-{compact}-{suffix}" if compact else f"msg-{suffix}"


def _format_thread_entry(
    npc_slug: str,
    raw_thread: dict[str, Any],
    *,
    contact_meta: dict[str, Any] | None = None,
    limit_per_thread: int = DEFAULT_THREAD_PREVIEW_LIMIT,
) -> dict[str, Any]:
    msgs = list(raw_thread.get("messages") or [])
    unread_count = sum(1 for m in msgs if m.get("sender") == "npc" and not bool(m.get("read", True)))
    bounded = msgs[-max(1, int(limit_per_thread)) :] if limit_per_thread and limit_per_thread > 0 else msgs
    last_msg = msgs[-1] if msgs else None
    last_ts = (
        str(last_msg.get("timestamp") or "").strip()
        if isinstance(last_msg, dict)
        else str(raw_thread.get("updated_at") or "").strip()
    )

    meta = contact_meta or {}
    npc_name = str(meta.get("name") or raw_thread.get("npc_name") or npc_slug).strip() or npc_slug
    avatar_initial = str(meta.get("avatar_initial") or (npc_name[0].upper() if npc_name else "?"))

    return {
        "npc_slug": npc_slug,
        "npc_name": npc_name,
        "rel_path": meta.get("rel_path") or f"cast/{npc_slug}.md",
        "role": meta.get("role") or "",
        "relationship_to_pc": meta.get("relationship_to_pc") or "",
        "avatar_initial": avatar_initial,
        "portrait_available": bool(meta.get("portrait_available", False)),
        "whereabouts": meta.get("whereabouts"),
        "whereabouts_status": meta.get("whereabouts_status"),
        "updated_at": last_ts,
        "last_timestamp": last_ts,
        "last_sender": last_msg.get("sender") if isinstance(last_msg, dict) else None,
        "last_body": str(last_msg.get("body") or "") if isinstance(last_msg, dict) else "",
        "last_has_meetup": bool(isinstance(last_msg, dict) and last_msg.get("meetup_override")),
        "message_count": len(msgs),
        "unread_count": unread_count,
        "messages": bounded,
    }


def _load_cast_meta_map(sdir: Path) -> dict[str, dict[str, Any]]:
    """Read lightweight cast frontmatter (never body / GM Secrets) for thread display enrichment."""
    cast_dir = sdir / "cast"
    if not cast_dir.exists():
        return {}
    out: dict[str, dict[str, Any]] = {}
    for p in sorted(cast_dir.glob("*.md")):
        fm, _ = _split_frontmatter(p.read_text(encoding="utf-8"))
        if str(fm.get("type", "npc")).strip().lower() == "pc":
            continue
        cslug = p.stem
        name = str(fm.get("name") or fm.get("title") or cslug).strip() or cslug
        out[cslug] = {
            "slug": cslug,
            "name": name,
            "role": str(fm.get("role") or fm.get("occupation") or "").strip(),
            "relationship_to_pc": str(fm.get("relationship_to_pc") or fm.get("relationship") or "").strip(),
            "rel_path": f"cast/{cslug}.md",
            "avatar_initial": name[0].upper() if name else "?",
            "portrait_available": False,
        }
    return out


# ---------------------------------------------------------------------------
# Public Dashboard & Read-State Helpers
# ---------------------------------------------------------------------------


def build_texts_dashboard(
    sdir: Path,
    *,
    contacts: list[dict[str, Any]] | None = None,
    limit_per_thread: int = DEFAULT_THREAD_PREVIEW_LIMIT,
) -> dict[str, Any]:
    """Build strictly read-only Texts payload for Phone Drawer & MCP inspection (never creates files)."""
    if not _is_phone_enabled(sdir):
        return {
            "enabled": False,
            "threads": [],
            "unread_count": 0,
            "total_threads": 0,
        }

    store = load_texts(sdir)
    raw_threads = store.get("threads") or {}
    if not raw_threads:
        return {
            "enabled": True,
            "threads": [],
            "unread_count": 0,
            "total_threads": 0,
        }

    contacts_by_slug: dict[str, dict[str, Any]] = {}
    if isinstance(contacts, list):
        for c in contacts:
            cslug = str(c.get("slug") or "").strip()
            if cslug:
                contacts_by_slug[cslug] = c
    else:
        contacts_by_slug = _load_cast_meta_map(sdir)

    formatted_threads: list[dict[str, Any]] = []
    total_unread = 0
    for cslug, raw_t in raw_threads.items():
        entry = _format_thread_entry(
            cslug,
            raw_t,
            contact_meta=contacts_by_slug.get(cslug),
            limit_per_thread=limit_per_thread,
        )
        total_unread += entry["unread_count"]
        formatted_threads.append(entry)

    formatted_threads.sort(
        key=lambda t: (
            str(t.get("last_timestamp") or ""),
            str(t.get("npc_name") or "").lower(),
            str(t.get("npc_slug") or ""),
        ),
        reverse=True,
    )

    return {
        "enabled": True,
        "threads": formatted_threads,
        "unread_count": total_unread,
        "total_threads": len(formatted_threads),
    }


def mark_thread_read(sdir: Path, npc_slug: str) -> dict[str, Any]:
    """Mark all unread messages in an NPC's text thread as read (0 tokens).

    Does NOT create `texts.yaml` if no texts exist yet.
    """
    _require_phone_enabled(sdir)
    clean_raw = str(npc_slug or "").strip()
    if not clean_raw:
        raise ValueError("npc_slug must not be empty.")

    store = load_texts(sdir)
    threads = store.get("threads") or {}

    try:
        norm_slug = _slugify(clean_raw.replace(".md", ""))
    except ValueError:
        norm_slug = clean_raw.lower()

    if norm_slug not in threads:
        try:
            cast_path = _resolve_cast_path(sdir, clean_raw)
            norm_slug = cast_path.stem
        except ValueError:
            pass

    thread = threads.get(norm_slug)
    if not isinstance(thread, dict):
        remaining_unread = sum(
            1
            for t in threads.values()
            for m in (t.get("messages") or [])
            if m.get("sender") == "npc" and not bool(m.get("read", True))
        )
        return {
            "ok": True,
            "scenario": sdir.name,
            "npc_slug": norm_slug,
            "marked_count": 0,
            "unread_count": remaining_unread,
        }

    marked = 0
    for msg in thread.get("messages") or []:
        if msg.get("sender") == "npc" and not bool(msg.get("read", True)):
            msg["read"] = True
            marked += 1

    if marked > 0:
        _save_texts(sdir, store)

    remaining_unread = sum(
        1
        for t in threads.values()
        for m in (t.get("messages") or [])
        if m.get("sender") == "npc" and not bool(m.get("read", True))
    )
    return {
        "ok": True,
        "scenario": sdir.name,
        "npc_slug": norm_slug,
        "marked_count": marked,
        "unread_count": remaining_unread,
    }


# ---------------------------------------------------------------------------
# MCP Tools
# ---------------------------------------------------------------------------


@mcp.tool()
def get_text_threads(
    scenario: str,
    npc_slug: str | None = None,
    limit_per_thread: int = DEFAULT_THREAD_PREVIEW_LIMIT,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Read off-screen SMS text threads (strictly read-only; never creates `sim/phone/` files).

    Returns threads sorted by newest activity first, total unread count, and optional single-NPC detail
    when `npc_slug` is provided.
    """
    sdir = _scenario_dir(scenario, vault_path)
    dash = build_texts_dashboard(sdir, limit_per_thread=limit_per_thread)
    if not dash["enabled"]:
        return {
            "ok": True,
            "enabled": False,
            "scenario": sdir.name,
            "unread_count": 0,
            "total_threads": 0,
            "threads": [],
            "thread": None,
        }

    target_thread: dict[str, Any] | None = None
    if npc_slug is not None and str(npc_slug).strip():
        raw_q = str(npc_slug).strip()
        try:
            norm_q = _slugify(raw_q.replace(".md", ""))
        except ValueError:
            norm_q = raw_q.lower()
        target_thread = next((t for t in dash["threads"] if t["npc_slug"] == norm_q), None)
        if target_thread is None:
            try:
                cpath = _resolve_cast_path(sdir, raw_q)
                norm_q = cpath.stem
                target_thread = next((t for t in dash["threads"] if t["npc_slug"] == norm_q), None)
                if target_thread is None:
                    fm, _ = _split_frontmatter(cpath.read_text(encoding="utf-8"))
                    cname = str(fm.get("name") or fm.get("title") or norm_q).strip() or norm_q
                    target_thread = {
                        "npc_slug": norm_q,
                        "npc_name": cname,
                        "rel_path": f"cast/{norm_q}.md",
                        "role": str(fm.get("role") or fm.get("occupation") or "").strip(),
                        "relationship_to_pc": str(fm.get("relationship_to_pc") or fm.get("relationship") or "").strip(),
                        "avatar_initial": cname[0].upper() if cname else "?",
                        "portrait_available": False,
                        "updated_at": "",
                        "last_timestamp": "",
                        "last_sender": None,
                        "last_body": "",
                        "last_has_meetup": False,
                        "message_count": 0,
                        "unread_count": 0,
                        "messages": [],
                    }
            except ValueError:
                target_thread = None

    return {
        "ok": True,
        "enabled": True,
        "scenario": sdir.name,
        "unread_count": dash["unread_count"],
        "total_threads": dash["total_threads"],
        "threads": dash["threads"],
        "thread": target_thread,
    }


@mcp.tool()
def send_text(
    scenario: str,
    npc_slug: str,
    body: str,
    timestamp: str | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Send an off-screen SMS text from the PC to an active NPC and persist to `sim/phone/texts.yaml`.

    Stamps an explicit `YYYY-MM-DD HH:MM` world-clock timestamp, refreshes `last_contact_date` on the
    NPC card when relationships are enabled, and returns lightweight context for `tavern-texter`.
    """
    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)
    _require_phone_enabled(sdir)

    clean_body = str(body or "").strip()
    if not clean_body:
        raise ValueError("Text message body must not be empty.")

    cast_path, fm, npc_name = _resolve_active_npc(sdir, npc_slug)
    norm_slug = cast_path.stem

    state = _read_yaml(sdir / "state.yaml")
    clock = _resolve_effective_clock(state)
    ts_str, iso_date, _ = _resolve_text_timestamp(sdir, timestamp, state=state)

    msg: dict[str, Any] = {
        "id": _make_message_id(ts_str),
        "sender": "pc",
        "body": clean_body,
        "timestamp": ts_str,
        "read": True,
        "meetup_override": None,
    }

    store = load_texts(sdir)
    threads = store.setdefault("threads", {})
    thread = threads.get(norm_slug)
    if not isinstance(thread, dict):
        thread = {
            "npc_slug": norm_slug,
            "npc_name": npc_name,
            "updated_at": ts_str,
            "messages": [],
        }
        threads[norm_slug] = thread

    msgs = list(thread.get("messages") or [])
    msgs.append(msg)
    if len(msgs) > DEFAULT_MAX_MESSAGES_PER_THREAD:
        msgs = msgs[-DEFAULT_MAX_MESSAGES_PER_THREAD:]
    thread["npc_name"] = npc_name
    thread["updated_at"] = ts_str
    thread["messages"] = msgs

    _save_texts(sdir, store)

    last_contact_updated = _touch_last_contact_date(sdir, root, cast_path, iso_date)
    total_unread = sum(
        1
        for t in threads.values()
        for m in (t.get("messages") or [])
        if m.get("sender") == "npc" and not bool(m.get("read", True))
    )

    formatted_thread = _format_thread_entry(
        norm_slug,
        thread,
        contact_meta={
            "name": npc_name,
            "rel_path": f"cast/{norm_slug}.md",
            "role": str(fm.get("role") or fm.get("occupation") or "").strip(),
            "relationship_to_pc": str(fm.get("relationship_to_pc") or fm.get("relationship") or "").strip(),
            "avatar_initial": npc_name[0].upper() if npc_name else "?",
        },
        limit_per_thread=DEFAULT_THREAD_PREVIEW_LIMIT,
    )

    return {
        "ok": True,
        "scenario": sdir.name,
        "npc_slug": norm_slug,
        "npc_name": npc_name,
        "message": msg,
        "thread": formatted_thread,
        "unread_count": total_unread,
        "last_contact_updated": last_contact_updated,
        "last_contact_date": iso_date if last_contact_updated else None,
        "reply_context": {
            "npc_slug": norm_slug,
            "npc_name": npc_name,
            "npc_rel_path": f"cast/{norm_slug}.md",
            "clock": clock,
            "pc_location": str(state.get("location") or "").strip() or None,
            "schedules_enabled": is_subtoggle_enabled(sdir, "schedules"),
            "recent_messages": msgs[-10:],
        },
    }


@mcp.tool()
def append_npc_text(
    scenario: str,
    npc_slug: str,
    body: str,
    meetup_override: dict[str, Any] | None = None,
    timestamp: str | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Append an incoming NPC text message (`read: False`), optionally triggering an automatic meetup schedule override.

    If `meetup_override` is supplied (e.g. `{location, room?, start_time?, end_time?, date?, expires?, activity?, reason?}`)
    and the `schedules` sub-toggle is enabled, automatically calls `set_schedule_override(...)` with `visibility="meetup"`
    so the NPC appears on the map, calendar, and under Fog of War.
    """
    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)
    _require_phone_enabled(sdir)

    clean_body = str(body or "").strip()
    if not clean_body:
        raise ValueError("NPC text message body must not be empty.")

    cast_path, fm, npc_name = _resolve_active_npc(sdir, npc_slug)
    norm_slug = cast_path.stem

    state = _read_yaml(sdir / "state.yaml")
    clock = _resolve_effective_clock(state)
    ts_str, iso_date, hhmm = _resolve_text_timestamp(sdir, timestamp, state=state)

    normalized_meetup: dict[str, Any] | None = None
    override_kwargs: dict[str, Any] | None = None
    if meetup_override is not None:
        normalized_meetup, override_kwargs = _normalize_meetup_override(
            meetup_override,
            clock_date=iso_date,
            clock_time=hhmm,
        )

    schedule_override_applied = False
    schedule_override_res: dict[str, Any] | None = None
    schedule_override_skipped_reason: str | None = None

    if override_kwargs is not None:
        if is_subtoggle_enabled(sdir, "schedules"):
            ov_res = set_schedule_override(
                scenario=scenario,
                character=norm_slug,
                location=override_kwargs["location"],
                room=override_kwargs["room"],
                until=override_kwargs["until"],
                reason=override_kwargs["reason"],
                visibility=override_kwargs["visibility"],
                vault_path=str(root),
            )
            schedule_override_applied = bool(ov_res.get("ok"))
            schedule_override_res = ov_res.get("override")
            # Enrich stored meetup record with resolved display location/until from schedules
            if isinstance(schedule_override_res, dict) and normalized_meetup is not None:
                if schedule_override_res.get("location"):
                    normalized_meetup["location"] = schedule_override_res["location"]
                if schedule_override_res.get("room"):
                    normalized_meetup["room"] = schedule_override_res["room"]
                if schedule_override_res.get("until"):
                    normalized_meetup["until"] = schedule_override_res["until"]
        else:
            schedule_override_skipped_reason = "schedules sub-toggle disabled"

    msg: dict[str, Any] = {
        "id": _make_message_id(ts_str),
        "sender": "npc",
        "body": clean_body,
        "timestamp": ts_str,
        "read": False,
        "meetup_override": normalized_meetup,
    }

    store = load_texts(sdir)
    threads = store.setdefault("threads", {})
    thread = threads.get(norm_slug)
    if not isinstance(thread, dict):
        thread = {
            "npc_slug": norm_slug,
            "npc_name": npc_name,
            "updated_at": ts_str,
            "messages": [],
        }
        threads[norm_slug] = thread

    msgs = list(thread.get("messages") or [])
    msgs.append(msg)
    if len(msgs) > DEFAULT_MAX_MESSAGES_PER_THREAD:
        msgs = msgs[-DEFAULT_MAX_MESSAGES_PER_THREAD:]
    thread["npc_name"] = npc_name
    thread["updated_at"] = ts_str
    thread["messages"] = msgs

    _save_texts(sdir, store)

    last_contact_updated = _touch_last_contact_date(sdir, root, cast_path, iso_date)
    total_unread = sum(
        1
        for t in threads.values()
        for m in (t.get("messages") or [])
        if m.get("sender") == "npc" and not bool(m.get("read", True))
    )

    formatted_thread = _format_thread_entry(
        norm_slug,
        thread,
        contact_meta={
            "name": npc_name,
            "rel_path": f"cast/{norm_slug}.md",
            "role": str(fm.get("role") or fm.get("occupation") or "").strip(),
            "relationship_to_pc": str(fm.get("relationship_to_pc") or fm.get("relationship") or "").strip(),
            "avatar_initial": npc_name[0].upper() if npc_name else "?",
        },
        limit_per_thread=DEFAULT_THREAD_PREVIEW_LIMIT,
    )

    out: dict[str, Any] = {
        "ok": True,
        "scenario": sdir.name,
        "npc_slug": norm_slug,
        "npc_name": npc_name,
        "message": msg,
        "thread": formatted_thread,
        "unread_count": total_unread,
        "thread_unread_count": formatted_thread["unread_count"],
        "last_contact_updated": last_contact_updated,
        "last_contact_date": iso_date if last_contact_updated else None,
        "schedule_override_applied": schedule_override_applied,
        "schedule_override": schedule_override_res,
    }
    if schedule_override_skipped_reason:
        out["schedule_override_skipped_reason"] = schedule_override_skipped_reason
    return out
