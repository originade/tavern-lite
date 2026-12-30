from __future__ import annotations

import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from ..core import (
    _git_commit_quiet,
    _read_yaml,
    _scenario_dir,
    _slugify,
    _split_frontmatter,
    _vault,
    _write_yaml,
    mcp,
)
from .config import (
    is_lifesim_enabled,
    is_subtoggle_enabled,
)
from .phone import sim_phone_dir
from .relationships import parse_iso_date
from .schedules import (
    _reconcile_location,
    _resolve_effective_clock,
)
from .world_map import (
    _format_minutes,
    _parse_time_to_minutes,
    load_world_map,
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DEFAULT_MAX_FEED_POSTS = 200
DEFAULT_FEED_LIMIT = 30
DEFAULT_PC_NAME = "You"
DEFAULT_PC_HANDLE = "@you"

_ISO_DATETIME_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2})(?:[T\s]+(\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AaPp][Mm])?|\d{1,2}\s*[AaPp][Mm]))?$"
)
_HANDLE_CLEAN_RE = re.compile(r"[^a-z0-9_]+")
_POST_ID_CLEAN_RE = re.compile(r"[^a-zA-Z0-9_-]+")


# ---------------------------------------------------------------------------
# Path & Feature Gating Helpers
# ---------------------------------------------------------------------------


def sim_feed_path(sdir: Path) -> Path:
    """Return `scenarios/<slug>/sim/phone/feed.yaml` path (never creates directories)."""
    return sim_phone_dir(sdir) / "feed.yaml"


def _require_phone_enabled(sdir: Path) -> None:
    """Raise a clean ValueError if Life-Sim or its `phone` sub-toggle is disabled (zero file writes)."""
    if not is_lifesim_enabled(sdir):
        raise ValueError(
            f"Life-Sim is disabled for scenario {sdir.name!r}. "
            "Enable the `lifesim` feature (and `phone` sub-toggle) first."
        )
    if not is_subtoggle_enabled(sdir, "phone"):
        raise ValueError(
            f"Life-Sim `phone` sub-toggle is disabled for scenario {sdir.name!r}. "
            "Enable `phone` via configure_lifesim first."
        )


# ---------------------------------------------------------------------------
# Formatting, Timestamp & Cast Resolution Helpers (Strictly Read-Only)
# ---------------------------------------------------------------------------


def _format_handle(raw_handle: str | None, fallback_text: str | None = None) -> str:
    """Normalize a Chirp-style handle into `@lowercase_handle`."""
    cand = str(raw_handle or "").strip()
    if not cand:
        cand = str(fallback_text or "").strip()
    if cand.startswith("@"):
        cand = cand[1:].strip()
    cand = cand.lower().replace("-", "_").replace(" ", "_")
    cand = _HANDLE_CLEAN_RE.sub("_", cand).strip("_")
    cand = re.sub(r"_+", "_", cand)
    if not cand:
        return "@local_user"
    return f"@{cand[:32]}"


def _display_name_from_handle(handle: str) -> str:
    """Derive a readable display name from a `@handle` when author_name is omitted."""
    stem = handle.lstrip("@").strip()
    parts = [p for p in re.split(r"[_\-\s]+", stem) if p]
    if not parts:
        return "Local Account"
    return " ".join(p.capitalize() for p in parts)


def _resolve_world_timestamp(
    sdir: Path,
    state: dict[str, Any] | None = None,
) -> str:
    """Return explicit `YYYY-MM-DD HH:MM` timestamp from scenario `state.yaml`."""
    eff_state = state if isinstance(state, dict) else _read_yaml(sdir / "state.yaml")
    clock = _resolve_effective_clock(eff_state)
    date_part = str(clock.get("date") or "").strip()
    if not parse_iso_date(date_part):
        date_part = datetime.now().strftime("%Y-%m-%d")
    time_part = str(clock.get("time") or "09:00").strip()
    try:
        mins = _parse_time_to_minutes(time_part, allow_24=False)
        time_part = _format_minutes(mins)
    except ValueError:
        time_part = "09:00"
    return f"{date_part} {time_part}"


def _normalize_timestamp(raw: Any, fallback: str) -> str:
    """Normalize explicit timestamp inputs to `YYYY-MM-DD HH:MM`."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return fallback
    if isinstance(raw, bool):
        raise ValueError(f"Invalid timestamp {raw!r}; expected 'YYYY-MM-DD HH:MM'.")
    text = str(raw).strip()
    fb_date, _, fb_time = fallback.partition(" ")
    if not fb_date:
        fb_date = datetime.now().strftime("%Y-%m-%d")
    if not fb_time:
        fb_time = "09:00"

    m = _ISO_DATETIME_RE.match(text)
    if m:
        d_obj = parse_iso_date(m.group(1))
        if d_obj is None:
            raise ValueError(f"Invalid date in timestamp {raw!r}; expected 'YYYY-MM-DD HH:MM'.")
        raw_t = m.group(2)
        if raw_t:
            raw_t_clean = re.sub(r"^(\d{1,2}:\d{2}):\d{2}", r"\1", raw_t.strip())
            try:
                mins = _parse_time_to_minutes(raw_t_clean, allow_24=False)
                t_norm = _format_minutes(mins)
            except ValueError as exc:
                raise ValueError(
                    f"Invalid time in timestamp {raw!r}; expected 'YYYY-MM-DD HH:MM'."
                ) from exc
        else:
            t_norm = fb_time
        return f"{d_obj.isoformat()} {t_norm}"

    # Allow time-only shorthand (e.g. "14:30" or "2:30 PM") anchored to world clock date
    try:
        mins = _parse_time_to_minutes(text, allow_24=False)
        return f"{fb_date} {_format_minutes(mins)}"
    except ValueError as exc:
        raise ValueError(
            f"Invalid timestamp {raw!r}; expected explicit 'YYYY-MM-DD HH:MM'."
        ) from exc


def _load_cast_lookup(sdir: Path) -> tuple[dict[str, dict[str, Any]], dict[str, Any] | None]:
    """Read `cast/*.md` frontmatter ONLY (never body / GM Secrets) for handle & name resolution."""
    by_key: dict[str, dict[str, Any]] = {}
    pc_info: dict[str, Any] | None = None
    cast_dir = sdir / "cast"
    if not cast_dir.exists():
        return by_key, pc_info

    for p in sorted(cast_dir.glob("*.md")):
        fm, _ = _split_frontmatter(p.read_text(encoding="utf-8"))
        cslug = p.stem
        ctype = str(fm.get("type") or "npc").strip().lower()
        name = str(fm.get("name") or fm.get("title") or cslug).strip() or cslug
        raw_handle = fm.get("handle") or fm.get("social_handle")
        handle = _format_handle(str(raw_handle) if raw_handle else None, cslug)
        entry = {
            "slug": "pc" if ctype == "pc" else cslug,
            "raw_slug": cslug,
            "is_pc": ctype == "pc",
            "name": name,
            "handle": handle,
        }
        if ctype == "pc" and pc_info is None:
            pc_info = entry

        for key in (
            cslug.lower(),
            name.lower(),
            handle.lower(),
            handle.lstrip("@").lower(),
        ):
            if key:
                by_key.setdefault(key, entry)
        try:
            by_key.setdefault(_slugify(name), entry)
        except ValueError:
            pass

    return by_key, pc_info


def _resolve_author(
    raw_slug: Any,
    raw_name: Any,
    raw_handle: Any,
    *,
    cast_lookup: dict[str, dict[str, Any]],
    pc_info: dict[str, Any] | None,
) -> tuple[str | None, str, str]:
    """Resolve `(author_slug, author_name, handle)` for a post or reply."""
    slug_str = str(raw_slug).strip() if raw_slug is not None and str(raw_slug).strip() else None
    name_str = str(raw_name).strip() if raw_name is not None and str(raw_name).strip() else None
    handle_str = str(raw_handle).strip() if raw_handle is not None and str(raw_handle).strip() else None

    if slug_str and slug_str.lower() == "pc":
        pc_name = name_str or (pc_info["name"] if pc_info else DEFAULT_PC_NAME)
        pc_handle = (
            _format_handle(handle_str, pc_name)
            if handle_str
            else (pc_info["handle"] if pc_info else _format_handle(None, pc_name))
        )
        return "pc", pc_name, pc_handle

    # Look up against known cast frontmatter
    matched: dict[str, Any] | None = None
    for cand in (slug_str, name_str, handle_str):
        if not cand:
            continue
        low = cand.lower()
        if low in cast_lookup:
            matched = cast_lookup[low]
            break
        if low.startswith("@") and low[1:] in cast_lookup:
            matched = cast_lookup[low[1:]]
            break
        try:
            s_cand = _slugify(cand)
            if s_cand in cast_lookup:
                matched = cast_lookup[s_cand]
                break
        except ValueError:
            pass

    if matched is not None:
        eff_slug = matched["slug"]
        eff_name = name_str or matched["name"]
        eff_handle = _format_handle(handle_str, matched["handle"]) if handle_str else matched["handle"]
        return eff_slug, eff_name, eff_handle

    if slug_str:
        try:
            norm_slug = _slugify(slug_str)
        except ValueError:
            norm_slug = slug_str.lower()
        eff_handle = _format_handle(handle_str, norm_slug)
        eff_name = name_str or _display_name_from_handle(eff_handle)
        return norm_slug, eff_name, eff_handle

    if not name_str and not handle_str:
        raise ValueError(
            "Each social feed post/reply must provide at least one of "
            "`author_slug`, `author_name`, or `handle`."
        )

    eff_handle = _format_handle(handle_str, name_str)
    eff_name = name_str or _display_name_from_handle(eff_handle)
    return None, eff_name, eff_handle


def _resolve_location_fields(
    raw_loc_id: Any,
    raw_loc_name: Any,
    map_data: dict[str, Any] | None,
) -> tuple[str | None, str | None]:
    """Reconcile optional location_id / location_name against `sim/map.yaml` (read-only)."""
    lid = str(raw_loc_id).strip() if raw_loc_id is not None and str(raw_loc_id).strip() else None
    lname = str(raw_loc_name).strip() if raw_loc_name is not None and str(raw_loc_name).strip() else None
    if not lid and not lname:
        return None, None

    probe = lid or lname
    rec = _reconcile_location(probe, None, map_data)
    if rec.get("mapped"):
        return rec.get("location_id"), lname or rec.get("location")
    if lname and lid and lid != lname:
        rec_name = _reconcile_location(lname, None, map_data)
        if rec_name.get("mapped"):
            return rec_name.get("location_id"), rec_name.get("location")
        try:
            return _slugify(lid), lname
        except ValueError:
            return lid, lname
    # Unmapped fallback
    out_id = rec.get("location_id")
    out_name = lname or rec.get("location") or lid
    return out_id, out_name


def _generate_post_id(timestamp: str, existing_ids: set[str]) -> str:
    """Create a stable unique post ID like `post-20261013-1015-a1b2c3`."""
    digits = re.sub(r"[^0-9]", "", timestamp)
    stamp = f"{digits[:8]}-{digits[8:12]}" if len(digits) >= 12 else (digits[:8] or "00000000")
    while True:
        cand = f"post-{stamp}-{uuid.uuid4().hex[:6]}"
        if cand not in existing_ids:
            existing_ids.add(cand)
            return cand


def _normalize_likes(raw_likes: Any) -> int:
    if raw_likes is None:
        return 0
    if isinstance(raw_likes, bool):
        raise ValueError("`likes` must be a non-negative integer, not a boolean.")
    try:
        val = int(raw_likes)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid `likes` value {raw_likes!r}; expected non-negative integer.") from exc
    return max(0, val)


def _normalize_reply(
    raw: Any,
    *,
    parent_timestamp: str,
    cast_lookup: dict[str, dict[str, Any]],
    pc_info: dict[str, Any] | None,
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("Each reply in `replies` must be a dict.")
    body = str(raw.get("body") or "").strip()
    if not body:
        raise ValueError("Each reply must include a non-empty `body`.")
    r_slug, r_name, r_handle = _resolve_author(
        raw.get("author_slug"),
        raw.get("author_name"),
        raw.get("handle"),
        cast_lookup=cast_lookup,
        pc_info=pc_info,
    )
    r_ts = _normalize_timestamp(raw.get("timestamp"), parent_timestamp)
    out: dict[str, Any] = {
        "author_slug": r_slug,
        "author_name": r_name,
        "handle": r_handle,
        "body": body,
        "timestamp": r_ts,
    }
    return out


def _normalize_post(
    raw: Any,
    *,
    fallback_timestamp: str,
    existing_ids: set[str],
    cast_lookup: dict[str, dict[str, Any]],
    pc_info: dict[str, Any] | None,
    map_data: dict[str, Any] | None,
    default_seen: bool | None = None,
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("Each post must be a dict.")
    body = str(raw.get("body") or "").strip()
    if not body:
        raise ValueError("Each social feed post must include a non-empty `body`.")

    a_slug, a_name, a_handle = _resolve_author(
        raw.get("author_slug"),
        raw.get("author_name"),
        raw.get("handle"),
        cast_lookup=cast_lookup,
        pc_info=pc_info,
    )
    ts = _normalize_timestamp(raw.get("timestamp"), fallback_timestamp)

    raw_id = str(raw.get("id") or "").strip()
    if raw_id:
        clean_id = _POST_ID_CLEAN_RE.sub("-", raw_id).strip("-")
        if clean_id and clean_id not in existing_ids:
            post_id = clean_id
            existing_ids.add(post_id)
        else:
            post_id = _generate_post_id(ts, existing_ids)
    else:
        post_id = _generate_post_id(ts, existing_ids)

    loc_id, loc_name = _resolve_location_fields(
        raw.get("location_id") if raw.get("location_id") is not None else raw.get("location"),
        raw.get("location_name"),
        map_data,
    )
    likes = _normalize_likes(raw.get("likes"))

    raw_replies = raw.get("replies")
    replies: list[dict[str, Any]] = []
    if raw_replies is not None:
        if not isinstance(raw_replies, list):
            raise ValueError("`replies` must be a list of reply dicts.")
        for r_item in raw_replies:
            replies.append(
                _normalize_reply(
                    r_item,
                    parent_timestamp=ts,
                    cast_lookup=cast_lookup,
                    pc_info=pc_info,
                )
            )

    if "seen" in raw and raw["seen"] is not None:
        seen_flag = bool(raw["seen"])
    elif "read" in raw and raw["read"] is not None:
        seen_flag = bool(raw["read"])
    elif default_seen is not None:
        seen_flag = bool(default_seen)
    else:
        seen_flag = a_slug == "pc"

    post: dict[str, Any] = {
        "id": post_id,
        "author_slug": a_slug,
        "author_name": a_name,
        "handle": a_handle,
        "timestamp": ts,
        "body": body,
        "likes": likes,
        "replies": replies,
        "seen": seen_flag,
    }
    if loc_id is not None:
        post["location_id"] = loc_id
    if loc_name is not None:
        post["location_name"] = loc_name
    return post


# ---------------------------------------------------------------------------
# Read-Only Load & Save Helpers
# ---------------------------------------------------------------------------


def _canonicalize_stored_posts(
    raw_posts: Any,
    *,
    last_seen_id: str | None,
    last_seen_timestamp: str | None,
    max_posts: int,
) -> tuple[list[dict[str, Any]], int]:
    """Normalize persisted posts (tolerating hand-authored YAML), sort chronologically, and enforce bound."""
    if not isinstance(raw_posts, list):
        return [], 0

    cleaned: list[tuple[int, dict[str, Any], bool]] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw_posts):
        if not isinstance(item, dict):
            continue
        body = str(item.get("body") or "").strip()
        if not body:
            continue
        ts_raw = str(item.get("timestamp") or "").strip()
        try:
            ts = _normalize_timestamp(ts_raw, "1970-01-01 00:00") if ts_raw else "1970-01-01 00:00"
        except ValueError:
            ts = ts_raw or "1970-01-01 00:00"
        pid = str(item.get("id") or "").strip()
        if not pid or pid in seen_ids:
            pid = _generate_post_id(ts, seen_ids)
        else:
            seen_ids.add(pid)

        a_slug = item.get("author_slug")
        a_slug_clean = str(a_slug).strip() if a_slug is not None and str(a_slug).strip() else None
        raw_handle = item.get("handle")
        raw_name = item.get("author_name")
        eff_handle = _format_handle(
            str(raw_handle) if raw_handle else None,
            str(raw_name or a_slug_clean or "local_user"),
        )
        eff_name = str(raw_name or "").strip() or _display_name_from_handle(eff_handle)

        has_explicit_seen = ("seen" in item and item["seen"] is not None) or (
            "read" in item and item["read"] is not None
        )
        explicit_seen = bool(item["seen"]) if ("seen" in item and item["seen"] is not None) else (
            bool(item["read"]) if ("read" in item and item["read"] is not None) else False
        )

        replies_clean: list[dict[str, Any]] = []
        if isinstance(item.get("replies"), list):
            for rep in item["replies"]:
                if not isinstance(rep, dict):
                    continue
                r_body = str(rep.get("body") or "").strip()
                if not r_body:
                    continue
                r_slug = rep.get("author_slug")
                r_slug_clean = str(r_slug).strip() if r_slug is not None and str(r_slug).strip() else None
                r_handle = _format_handle(
                    str(rep.get("handle")) if rep.get("handle") else None,
                    str(rep.get("author_name") or r_slug_clean or "local_user"),
                )
                r_name = str(rep.get("author_name") or "").strip() or _display_name_from_handle(r_handle)
                r_ts = str(rep.get("timestamp") or ts).strip() or ts
                replies_clean.append(
                    {
                        "author_slug": r_slug_clean,
                        "author_name": r_name,
                        "handle": r_handle,
                        "body": r_body,
                        "timestamp": r_ts,
                    }
                )

        try:
            likes = max(0, int(item.get("likes") or 0)) if not isinstance(item.get("likes"), bool) else 0
        except (TypeError, ValueError):
            likes = 0

        post_obj: dict[str, Any] = {
            "id": pid,
            "author_slug": a_slug_clean,
            "author_name": eff_name,
            "handle": eff_handle,
            "timestamp": ts,
            "body": body,
            "likes": likes,
            "replies": replies_clean,
            "seen": explicit_seen if has_explicit_seen else (a_slug_clean == "pc"),
        }
        if item.get("location_id") is not None and str(item.get("location_id")).strip():
            post_obj["location_id"] = str(item["location_id"]).strip()
        if item.get("location_name") is not None and str(item.get("location_name")).strip():
            post_obj["location_name"] = str(item["location_name"]).strip()

        cleaned.append((idx, post_obj, has_explicit_seen))

    # Sort chronologically oldest-first; preserve append order on equal timestamps
    cleaned.sort(key=lambda tup: (tup[1]["timestamp"], tup[0]))

    # Resolve implicit `seen` for hand-authored entries using `last_seen_id` / `last_seen_timestamp`
    seen_anchor_idx: int | None = None
    if last_seen_id:
        for i, (_, p, _) in enumerate(cleaned):
            if p["id"] == last_seen_id:
                seen_anchor_idx = i
                break

    ordered: list[dict[str, Any]] = []
    for i, (_, p, has_explicit) in enumerate(cleaned):
        if not has_explicit and p["author_slug"] != "pc":
            if seen_anchor_idx is not None:
                p["seen"] = i <= seen_anchor_idx
            elif last_seen_timestamp:
                p["seen"] = p["timestamp"] <= last_seen_timestamp
            else:
                p["seen"] = False
        ordered.append(p)

    trimmed = 0
    if len(ordered) > max_posts:
        trimmed = len(ordered) - max_posts
        ordered = ordered[-max_posts:]

    return ordered, trimmed


def load_social_feed(sdir: Path) -> dict[str, Any]:
    """Read `sim/phone/feed.yaml` strictly read-only; never creates files or directories."""
    fpath = sim_feed_path(sdir)
    if not fpath.exists():
        return {
            "version": 1,
            "max_posts": DEFAULT_MAX_FEED_POSTS,
            "last_seen_id": None,
            "last_seen_timestamp": None,
            "posts": [],
        }

    raw = _read_yaml(fpath)
    if not isinstance(raw, dict):
        raw = {}

    raw_max = raw.get("max_posts")
    try:
        max_posts = max(1, int(raw_max)) if raw_max is not None and not isinstance(raw_max, bool) else DEFAULT_MAX_FEED_POSTS
    except (TypeError, ValueError):
        max_posts = DEFAULT_MAX_FEED_POSTS

    last_seen_id = str(raw.get("last_seen_id") or "").strip() or None
    last_seen_ts = str(raw.get("last_seen_timestamp") or "").strip() or None
    posts, _ = _canonicalize_stored_posts(
        raw.get("posts"),
        last_seen_id=last_seen_id,
        last_seen_timestamp=last_seen_ts,
        max_posts=max_posts,
    )
    return {
        "version": int(raw.get("version") or 1),
        "max_posts": max_posts,
        "last_seen_id": last_seen_id,
        "last_seen_timestamp": last_seen_ts,
        "posts": posts,
    }


def save_social_feed(sdir: Path, feed_data: dict[str, Any]) -> dict[str, Any]:
    """Persist normalized `sim/phone/feed.yaml`."""
    _require_phone_enabled(sdir)
    max_posts = max(1, int(feed_data.get("max_posts") or DEFAULT_MAX_FEED_POSTS))
    last_seen_id = str(feed_data.get("last_seen_id") or "").strip() or None
    last_seen_ts = str(feed_data.get("last_seen_timestamp") or "").strip() or None
    posts, _ = _canonicalize_stored_posts(
        feed_data.get("posts"),
        last_seen_id=last_seen_id,
        last_seen_timestamp=last_seen_ts,
        max_posts=max_posts,
    )
    payload: dict[str, Any] = {
        "version": int(feed_data.get("version") or 1),
        "max_posts": max_posts,
        "last_seen_id": last_seen_id,
        "last_seen_timestamp": last_seen_ts,
        "posts": posts,
    }
    _write_yaml(sim_feed_path(sdir), payload)
    return payload


def _decorate_post_for_output(post: dict[str, Any]) -> dict[str, Any]:
    """Return a clean copy of a stored post with both `seen` and `read` booleans + avatar initial."""
    out = dict(post)
    seen_val = bool(out.get("seen", False))
    out["seen"] = seen_val
    out["read"] = seen_val
    name = str(out.get("author_name") or out.get("handle") or "?").lstrip("@").strip()
    out["avatar_initial"] = name[0].upper() if name else "?"
    out["replies"] = [dict(r) for r in (out.get("replies") or [])]
    return out


def _count_unread(posts: list[dict[str, Any]]) -> int:
    return sum(1 for p in posts if not bool(p.get("seen", False)))


# ---------------------------------------------------------------------------
# Public Dashboard & Read/Write Helpers
# ---------------------------------------------------------------------------


def build_feed_dashboard(
    sdir: Path,
    *,
    limit: int = DEFAULT_FEED_LIMIT,
) -> dict[str, Any]:
    """Build strictly read-only Social Feed payload for the Phone Drawer (zero file creation)."""
    lifesim_on = is_lifesim_enabled(sdir)
    phone_on = lifesim_on and is_subtoggle_enabled(sdir, "phone")
    if not phone_on:
        return {
            "enabled": False,
            "posts": [],
            "unread_count": 0,
            "total_count": 0,
            "last_seen_id": None,
            "last_seen_timestamp": None,
        }

    eff_limit = max(1, int(limit)) if limit is not None else DEFAULT_FEED_LIMIT
    data = load_social_feed(sdir)
    chronological = data["posts"]
    unread_count = _count_unread(chronological)
    newest_first = [_decorate_post_for_output(p) for p in reversed(chronological)][:eff_limit]
    return {
        "enabled": True,
        "posts": newest_first,
        "unread_count": unread_count,
        "total_count": len(chronological),
        "last_seen_id": data.get("last_seen_id"),
        "last_seen_timestamp": data.get("last_seen_timestamp"),
    }


def mark_feed_seen(sdir: Path) -> dict[str, Any]:
    """Mark all current feed posts as seen and advance `last_seen_id` / `last_seen_timestamp`."""
    _require_phone_enabled(sdir)
    fpath = sim_feed_path(sdir)
    if not fpath.exists():
        return {
            "ok": True,
            "scenario": sdir.name,
            "marked_count": 0,
            "unread_count": 0,
            "total_count": 0,
            "last_seen_id": None,
            "last_seen_timestamp": None,
        }

    data = load_social_feed(sdir)
    posts = data["posts"]
    marked = 0
    for p in posts:
        if not p.get("seen", False):
            p["seen"] = True
            marked += 1

    if posts:
        newest = posts[-1]
        data["last_seen_id"] = newest["id"]
        data["last_seen_timestamp"] = newest["timestamp"]

    raw_before = _read_yaml(fpath)
    prev_seen_id = raw_before.get("last_seen_id") if isinstance(raw_before, dict) else None
    prev_seen_ts = raw_before.get("last_seen_timestamp") if isinstance(raw_before, dict) else None
    if marked > 0 or (
        posts
        and (
            data.get("last_seen_id") != prev_seen_id
            or data.get("last_seen_timestamp") != prev_seen_ts
        )
    ):
        save_social_feed(sdir, data)

    return {
        "ok": True,
        "scenario": sdir.name,
        "marked_count": marked,
        "unread_count": 0,
        "total_count": len(posts),
        "last_seen_id": data.get("last_seen_id"),
        "last_seen_timestamp": data.get("last_seen_timestamp"),
    }


# ---------------------------------------------------------------------------
# MCP Tools
# ---------------------------------------------------------------------------


@mcp.tool()
def get_social_feed(
    scenario: str,
    limit: int = DEFAULT_FEED_LIMIT,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Return newest-first Chirp-style Social Feed posts, unread count, and total count (strictly read-only; never creates `sim/` files)."""
    sdir = _scenario_dir(scenario, vault_path)
    lifesim_on = is_lifesim_enabled(sdir)
    phone_on = lifesim_on and is_subtoggle_enabled(sdir, "phone")
    fpath = sim_feed_path(sdir)
    exists = fpath.exists()

    if not phone_on:
        return {
            "ok": True,
            "scenario": sdir.name,
            "enabled": False,
            "lifesim_enabled": lifesim_on,
            "exists": exists,
            "posts": [],
            "unread_count": 0,
            "total_count": 0,
            "last_seen_id": None,
            "last_seen_timestamp": None,
        }

    eff_limit = max(1, int(limit)) if limit is not None else DEFAULT_FEED_LIMIT
    data = load_social_feed(sdir)
    chronological = data["posts"]
    unread_count = _count_unread(chronological)
    newest_first = [_decorate_post_for_output(p) for p in reversed(chronological)][:eff_limit]
    return {
        "ok": True,
        "scenario": sdir.name,
        "enabled": True,
        "lifesim_enabled": True,
        "exists": exists,
        "posts": newest_first,
        "unread_count": unread_count,
        "total_count": len(chronological),
        "max_posts": data["max_posts"],
        "last_seen_id": data.get("last_seen_id"),
        "last_seen_timestamp": data.get("last_seen_timestamp"),
    }


@mcp.tool()
def append_feed_posts(
    scenario: str,
    posts: list[dict[str, Any]],
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Validate and batch-append 1+ Chirp-style posts into `sim/phone/feed.yaml` (Life-Sim `phone` only)."""
    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)
    _require_phone_enabled(sdir)

    if not isinstance(posts, list) or not posts:
        raise ValueError("`posts` must be a non-empty list of post dicts.")

    state = _read_yaml(sdir / "state.yaml")
    fallback_ts = _resolve_world_timestamp(sdir, state)
    cast_lookup, pc_info = _load_cast_lookup(sdir)
    map_data = load_world_map(sdir) if is_subtoggle_enabled(sdir, "map") else None

    feed_data = load_social_feed(sdir)
    existing_posts: list[dict[str, Any]] = list(feed_data["posts"])
    existing_ids: set[str] = {str(p["id"]) for p in existing_posts}

    added: list[dict[str, Any]] = []
    for raw_post in posts:
        norm = _normalize_post(
            raw_post,
            fallback_timestamp=fallback_ts,
            existing_ids=existing_ids,
            cast_lookup=cast_lookup,
            pc_info=pc_info,
            map_data=map_data,
        )
        added.append(norm)

    combined = existing_posts + added
    max_posts = max(1, int(feed_data.get("max_posts") or DEFAULT_MAX_FEED_POSTS))
    ordered, trimmed_count = _canonicalize_stored_posts(
        combined,
        last_seen_id=feed_data.get("last_seen_id"),
        last_seen_timestamp=feed_data.get("last_seen_timestamp"),
        max_posts=max_posts,
    )
    feed_data["posts"] = ordered
    saved = save_social_feed(sdir, feed_data)

    _git_commit_quiet(
        root,
        f"[{sdir.name}] Social feed: appended {len(added)} post(s)",
    )

    unread_count = _count_unread(saved["posts"])
    return {
        "ok": True,
        "scenario": sdir.name,
        "added_count": len(added),
        "added": [_decorate_post_for_output(p) for p in added],
        "unread_count": unread_count,
        "total_count": len(saved["posts"]),
        "trimmed_count": trimmed_count,
        "feed_path": "sim/phone/feed.yaml",
    }


@mcp.tool()
def post_pc_update(
    scenario: str,
    body: str,
    location_id: str | None = None,
    timestamp: str | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Append a PC-authored Chirp-style update (marked seen by default; auto-tags current location when `map` is enabled)."""
    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)
    _require_phone_enabled(sdir)

    clean_body = str(body or "").strip()
    if not clean_body:
        raise ValueError("`body` must be non-empty.")

    state = _read_yaml(sdir / "state.yaml")
    fallback_ts = _resolve_world_timestamp(sdir, state)
    eff_ts = _normalize_timestamp(timestamp, fallback_ts)
    cast_lookup, pc_info = _load_cast_lookup(sdir)
    map_on = is_subtoggle_enabled(sdir, "map")
    map_data = load_world_map(sdir) if map_on else None

    eff_loc_id: str | None = None
    eff_loc_name: str | None = None
    if location_id is not None and str(location_id).strip():
        eff_loc_id, eff_loc_name = _resolve_location_fields(location_id, None, map_data)
    elif location_id is None and map_on:
        raw_pc_loc = str(state.get("location") or "").strip()
        if raw_pc_loc:
            rec = _reconcile_location(raw_pc_loc, None, map_data)
            eff_loc_id = rec.get("location_id")
            eff_loc_name = rec.get("location")

    feed_data = load_social_feed(sdir)
    existing_posts: list[dict[str, Any]] = list(feed_data["posts"])
    existing_ids: set[str] = {str(p["id"]) for p in existing_posts}

    pc_post = _normalize_post(
        {
            "author_slug": "pc",
            "author_name": pc_info["name"] if pc_info else DEFAULT_PC_NAME,
            "handle": pc_info["handle"] if pc_info else DEFAULT_PC_HANDLE,
            "timestamp": eff_ts,
            "body": clean_body,
            "location_id": eff_loc_id,
            "location_name": eff_loc_name,
            "likes": 0,
            "replies": [],
            "seen": True,
        },
        fallback_timestamp=fallback_ts,
        existing_ids=existing_ids,
        cast_lookup=cast_lookup,
        pc_info=pc_info,
        map_data=map_data,
        default_seen=True,
    )

    combined = existing_posts + [pc_post]
    max_posts = max(1, int(feed_data.get("max_posts") or DEFAULT_MAX_FEED_POSTS))
    ordered, trimmed_count = _canonicalize_stored_posts(
        combined,
        last_seen_id=feed_data.get("last_seen_id"),
        last_seen_timestamp=feed_data.get("last_seen_timestamp"),
        max_posts=max_posts,
    )
    feed_data["posts"] = ordered
    saved = save_social_feed(sdir, feed_data)

    _git_commit_quiet(
        root,
        f"[{sdir.name}] Social feed: PC posted update",
    )

    unread_count = _count_unread(saved["posts"])
    return {
        "ok": True,
        "scenario": sdir.name,
        "post": _decorate_post_for_output(pc_post),
        "unread_count": unread_count,
        "total_count": len(saved["posts"]),
        "trimmed_count": trimmed_count,
        "feed": build_feed_dashboard(sdir),
    }
