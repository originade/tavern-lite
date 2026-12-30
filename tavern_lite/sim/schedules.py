from __future__ import annotations

import hashlib
import random
import re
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
    mcp,
)
from .config import is_lifesim_enabled, is_subtoggle_enabled
from .relationships import _resolve_cast_path, parse_iso_date
from .world_map import (
    WEEKDAYS,
    _WEEKDAY_ALIASES,
    _format_minutes,
    _match_room,
    _match_venue,
    _normalize_weekday_idx,
    _parse_time_to_minutes,
    _resolve_current_position,
    _split_compound_location,
    load_world_map,
)

# ---------------------------------------------------------------------------
# Constants & Visibility Rules
# ---------------------------------------------------------------------------

DEFAULT_SCHEDULE_VISIBILITY = "private"
DEFAULT_OVERRIDE_VISIBILITY = "known"

KNOWN_OFFSCREEN_VISIBILITIES: frozenset[str] = frozenset(
    {"public_shift", "household", "known", "meetup", "public"}
)
VALID_VISIBILITIES: frozenset[str] = frozenset(
    {"public_shift", "household", "private", "known", "meetup", "public"}
)

INACTIVE_CAST_STATUSES: frozenset[str] = frozenset(
    {"inactive", "archived", "deceased", "dead", "retired"}
)

_SCHEDULE_META_KEYS: frozenset[str] = frozenset(
    {
        "default_visibility",
        "default_location",
        "default_room",
        "default_activity",
    }
)
_WEEKDAY_GROUP_KEYS: frozenset[str] = frozenset({"weekday", "weekdays", "mon-fri"})
_WEEKEND_GROUP_KEYS: frozenset[str] = frozenset({"weekend", "weekends", "sat-sun"})
_DAILY_GROUP_KEYS: frozenset[str] = frozenset({"daily", "default", "all", "everyday"})
_ALL_DAY_TOKENS: frozenset[str] = frozenset(
    {"24/7", "24x7", "24h", "24 hours", "always", "all day", "all-day"}
)
_OVERRIDE_FM_KEYS: tuple[str, ...] = (
    "override_location",
    "override_room",
    "override_until",
    "override_reason",
    "override_visibility",
)

_DATETIME_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2})(?:[T\s]+(\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AaPp][Mm])?))?$"
)


# ---------------------------------------------------------------------------
# Feature Gate Helpers
# ---------------------------------------------------------------------------


def _require_schedules_enabled(sdir: Path) -> None:
    if not is_lifesim_enabled(sdir):
        raise ValueError(
            f"Life-Sim is disabled for scenario '{sdir.name}'. "
            f"Enable it first with configure_lifesim(scenario='{sdir.name}', enabled=True)."
        )
    if not is_subtoggle_enabled(sdir, "schedules"):
        raise ValueError(
            f"Life-Sim 'schedules' sub-toggle is disabled for scenario '{sdir.name}'. "
            f"Enable it with configure_lifesim(scenario='{sdir.name}', schedules=True)."
        )


def _normalize_visibility(raw: Any, *, default: str | None = None, strict: bool = True) -> str:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return default if default is not None else DEFAULT_SCHEDULE_VISIBILITY
    clean = str(raw).strip().lower().replace("-", "_").replace(" ", "_")
    if clean in VALID_VISIBILITIES:
        return clean
    if strict:
        raise ValueError(
            f"Invalid visibility {raw!r}. Expected one of: {', '.join(sorted(VALID_VISIBILITIES))}"
        )
    return default if default is not None else DEFAULT_SCHEDULE_VISIBILITY


def _is_known_offscreen(visibility: str, *, is_override: bool = False) -> bool:
    clean = str(visibility or "").strip().lower()
    if is_override:
        return clean != "private"
    return clean in KNOWN_OFFSCREEN_VISIBILITIES


def _safe_slug(text: str) -> str:
    clean = str(text or "").strip()
    if not clean:
        return ""
    try:
        return _slugify(clean)
    except ValueError:
        return clean.lower()


# ---------------------------------------------------------------------------
# Time, Date & Override Expiry Parsing
# ---------------------------------------------------------------------------


def _parse_block_span(block: dict[str, Any]) -> tuple[int, int]:
    """Parse a schedule block's `hours` or `start`/`end` into `(start_min, end_min)`.

    Returns `(0, 1440)` for all-day spans. For overnight spans (e.g. `22:00-06:00`),
    `start_min > end_min`.
    """
    if "hours" in block and block["hours"] is not None:
        raw_hours = block["hours"]
        if isinstance(raw_hours, str):
            clean = raw_hours.strip()
            if not clean or clean.lower() in _ALL_DAY_TOKENS:
                return (0, 1440)
            parts = re.split(r"\s*(?:-|–|—|\bto\b)\s*", clean, maxsplit=1)
            if len(parts) != 2:
                raise ValueError(
                    f"Invalid schedule hours span {raw_hours!r} (expected 'HH:MM-HH:MM', e.g. '09:00-17:00')."
                )
            start_m = _parse_time_to_minutes(parts[0], allow_24=False)
            end_m = _parse_time_to_minutes(parts[1], allow_24=True)
            if start_m == end_m:
                return (0, 1440)
            return (start_m, end_m)
        if isinstance(raw_hours, dict):
            raw_start = raw_hours.get("start", raw_hours.get("from"))
            raw_end = raw_hours.get("end", raw_hours.get("to"))
            if raw_start is None or raw_end is None:
                raise ValueError(f"Schedule hours dict must contain 'start' and 'end': {raw_hours!r}")
            start_m = _parse_time_to_minutes(raw_start, allow_24=False)
            end_m = _parse_time_to_minutes(raw_end, allow_24=True)
            if start_m == end_m:
                return (0, 1440)
            return (start_m, end_m)
        raise ValueError(f"Unsupported schedule hours value: {raw_hours!r}")

    raw_start = block.get("start", block.get("from"))
    raw_end = block.get("end", block.get("to"))
    if raw_start is None or raw_end is None:
        raise ValueError(
            "Schedule block must specify either 'hours' (e.g. '09:00-17:00') or both 'start' and 'end'."
        )
    start_m = _parse_time_to_minutes(raw_start, allow_24=False)
    end_m = _parse_time_to_minutes(raw_end, allow_24=True)
    if start_m == end_m:
        return (0, 1440)
    return (start_m, end_m)


def _format_block_hours(start_m: int, end_m: int) -> str:
    if start_m == 0 and end_m == 1440:
        return "00:00-24:00"
    end_str = "24:00" if end_m == 1440 else _format_minutes(end_m)
    return f"{_format_minutes(start_m)}-{end_str}"


def parse_override_until(
    raw_until: Any,
    *,
    anchor_date: str | date_cls | None = None,
    anchor_time: str | int | None = None,
) -> dict[str, Any]:
    """Parse `override_until` into structured date/time expiry bounds.

    Supports:
    - `None` / empty -> indefinite override (`kind="indefinite"`)
    - `datetime` or `"YYYY-MM-DD HH:MM"` / `"YYYY-MM-DDTHH:MM(:SS)"` -> `kind="datetime"`
    - `date` or `"YYYY-MM-DD"` -> `kind="date"` (active through end of that calendar date)
    - `"HH:MM"` / 12-hour time / int minutes:
      - If `anchor_date` is provided, anchors to `anchor_date` (or `anchor_date + 1 day`
        when `anchor_time` is provided and `until_min <= anchor_min`), producing `kind="datetime"`.
      - Without `anchor_date`, returns `kind="time"` (same-day cutoff).
    """
    if raw_until is None or (isinstance(raw_until, str) and not raw_until.strip()):
        return {"kind": "indefinite", "date": None, "minutes": None, "formatted": None}

    if isinstance(raw_until, bool):
        raise ValueError(f"Invalid override_until value: {raw_until!r}")

    if isinstance(raw_until, datetime):
        d = raw_until.date()
        mins = raw_until.hour * 60 + raw_until.minute
        return {
            "kind": "datetime",
            "date": d,
            "minutes": mins,
            "formatted": f"{d.isoformat()} {_format_minutes(mins)}",
        }

    if isinstance(raw_until, date_cls):
        return {
            "kind": "date",
            "date": raw_until,
            "minutes": 1440,
            "formatted": raw_until.isoformat(),
        }

    if isinstance(raw_until, int):
        mins = _parse_time_to_minutes(raw_until, allow_24=True)
        return _anchor_time_only_until(mins, anchor_date=anchor_date, anchor_time=anchor_time)

    text = str(raw_until).strip()
    # Strip trailing Z / timezone suffix if ISO-like
    iso_clean = re.sub(r"(Z|[+-]\d{2}:?\d{2})$", "", text).strip()
    m = _DATETIME_RE.match(iso_clean)
    if m:
        date_part = m.group(1)
        time_part = m.group(2)
        d_obj = parse_iso_date(date_part)
        if d_obj is None:
            raise ValueError(f"Invalid date in override_until: {raw_until!r}")
        if time_part is None:
            return {
                "kind": "date",
                "date": d_obj,
                "minutes": 1440,
                "formatted": d_obj.isoformat(),
            }
        mins = _parse_time_to_minutes(time_part, allow_24=True)
        if mins == 1440:
            next_d = d_obj + timedelta(days=1)
            return {
                "kind": "datetime",
                "date": next_d,
                "minutes": 0,
                "formatted": f"{next_d.isoformat()} 00:00",
            }
        return {
            "kind": "datetime",
            "date": d_obj,
            "minutes": mins,
            "formatted": f"{d_obj.isoformat()} {_format_minutes(mins)}",
        }

    # Time-only fallback (e.g. "22:00" or "10:30 PM")
    try:
        mins = _parse_time_to_minutes(text, allow_24=True)
    except ValueError as exc:
        raise ValueError(
            f"Invalid override_until {raw_until!r}; expected 'YYYY-MM-DD HH:MM', ISO timestamp, 'YYYY-MM-DD', or 'HH:MM'."
        ) from exc
    return _anchor_time_only_until(mins, anchor_date=anchor_date, anchor_time=anchor_time)


def _anchor_time_only_until(
    mins: int,
    *,
    anchor_date: str | date_cls | None,
    anchor_time: str | int | None,
) -> dict[str, Any]:
    d_obj = parse_iso_date(anchor_date)
    if d_obj is None:
        return {
            "kind": "time",
            "date": None,
            "minutes": mins,
            "formatted": "24:00" if mins == 1440 else _format_minutes(mins),
        }
    if mins == 1440:
        next_d = d_obj + timedelta(days=1)
        return {
            "kind": "datetime",
            "date": next_d,
            "minutes": 0,
            "formatted": f"{next_d.isoformat()} 00:00",
        }
    target_d = d_obj
    if anchor_time is not None and str(anchor_time).strip():
        try:
            anchor_min = _parse_time_to_minutes(anchor_time, allow_24=False)
            if mins <= anchor_min:
                target_d = d_obj + timedelta(days=1)
        except ValueError:
            pass
    return {
        "kind": "datetime",
        "date": target_d,
        "minutes": mins,
        "formatted": f"{target_d.isoformat()} {_format_minutes(mins)}",
    }


def is_override_active(
    override_until: Any,
    *,
    current_date: str | date_cls | None,
    current_time: str | int,
) -> bool:
    """Return True if an override with `override_until` has not yet expired at `(current_date, current_time)`."""
    if override_until is None or (isinstance(override_until, str) and not override_until.strip()):
        return True
    try:
        parsed = parse_override_until(override_until)
    except ValueError:
        return False

    kind = parsed["kind"]
    if kind == "indefinite":
        return True

    cur_min = _parse_time_to_minutes(current_time, allow_24=False)
    cur_d = parse_iso_date(current_date)

    if kind == "time":
        return cur_min < int(parsed["minutes"])

    until_d: date_cls = parsed["date"]
    if cur_d is None:
        # No current calendar date available; fall back to time comparison if datetime
        if kind == "datetime":
            return cur_min < int(parsed["minutes"])
        return True

    if kind == "date":
        return cur_d <= until_d

    # kind == "datetime"
    until_min = int(parsed["minutes"])
    return (cur_d, cur_min) < (until_d, until_min)


# ---------------------------------------------------------------------------
# Schedule Validation & Normalization
# ---------------------------------------------------------------------------


def _expand_block_days(raw_days: Any) -> set[int]:
    if isinstance(raw_days, str):
        tokens = [t.strip() for t in re.split(r"[,;\s]+", raw_days) if t.strip()]
    elif isinstance(raw_days, (list, tuple, set)):
        tokens = [str(t).strip() for t in raw_days if str(t).strip()]
    else:
        raise ValueError(f"Invalid days filter in schedule block: {raw_days!r}")
    out: set[int] = set()
    for tok in tokens:
        low = tok.lower()
        if low in _WEEKDAY_GROUP_KEYS:
            out.update(range(0, 5))
        elif low in _WEEKEND_GROUP_KEYS:
            out.update((5, 6))
        elif low in _DAILY_GROUP_KEYS:
            out.update(range(0, 7))
        else:
            idx = _normalize_weekday_idx(low)
            if idx is None:
                raise ValueError(f"Unknown weekday in schedule block days filter: {tok!r}")
            out.add(idx)
    return out


def _normalize_option(raw: Any, parent_block: dict[str, Any]) -> dict[str, Any]:
    if isinstance(raw, str):
        loc = raw.strip()
        if not loc:
            raise ValueError("Weighted hangout option string must be non-empty.")
        return {
            "location": loc,
            "weight": 1.0,
        }
    if not isinstance(raw, dict):
        raise ValueError(f"Weighted hangout option must be a dict or string, got {type(raw).__name__}")

    loc = raw.get("location")
    if loc is None or not str(loc).strip():
        loc = parent_block.get("location")
    if loc is None or not str(loc).strip():
        raise ValueError(f"Weighted hangout option must specify 'location': {raw!r}")

    raw_weight = raw.get("weight", 1)
    if isinstance(raw_weight, bool):
        raise ValueError("Weighted hangout option 'weight' must be numeric, not boolean.")
    try:
        weight = float(raw_weight)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid weight in hangout option: {raw_weight!r}") from exc
    if weight <= 0:
        raise ValueError(f"Hangout option weight must be > 0, got {weight}")

    out: dict[str, Any] = {
        "location": str(loc).strip(),
        "weight": int(weight) if weight.is_integer() else weight,
    }
    room = raw.get("room")
    if room is not None and str(room).strip():
        out["room"] = str(room).strip()
    activity = raw.get("activity")
    if activity is not None and str(activity).strip():
        out["activity"] = str(activity).strip()
    if raw.get("visibility") is not None and str(raw.get("visibility")).strip():
        out["visibility"] = _normalize_visibility(raw["visibility"], strict=True)

    known = {"location", "room", "weight", "activity", "visibility"}
    for k, v in raw.items():
        if k not in known:
            out[k] = v
    return out


def _normalize_block(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"Schedule block must be a dict, got {type(raw).__name__}")

    start_m, end_m = _parse_block_span(raw)
    out: dict[str, Any] = {}

    if "hours" in raw and raw["hours"] is not None:
        out["hours"] = _format_block_hours(start_m, end_m)
    else:
        out["start"] = _format_minutes(start_m)
        out["end"] = "24:00" if end_m == 1440 else _format_minutes(end_m)

    raw_options = raw.get("options")
    if raw_options is None:
        raw_options = raw.get("choices")
    if raw_options is None:
        raw_options = raw.get("hangouts")

    if raw_options is not None:
        if not isinstance(raw_options, list) or not raw_options:
            raise ValueError("Schedule block 'options' must be a non-empty list.")
        out["options"] = [_normalize_option(opt, raw) for opt in raw_options]
        if raw.get("location") is not None and str(raw.get("location")).strip():
            out["location"] = str(raw["location"]).strip()
    else:
        loc = raw.get("location")
        if loc is None or not str(loc).strip():
            raise ValueError(f"Schedule block must specify 'location' or 'options': {raw!r}")
        out["location"] = str(loc).strip()

    if raw.get("room") is not None and str(raw.get("room")).strip():
        out["room"] = str(raw["room"]).strip()
    if raw.get("activity") is not None and str(raw.get("activity")).strip():
        out["activity"] = str(raw["activity"]).strip()
    if raw.get("visibility") is not None and str(raw.get("visibility")).strip():
        out["visibility"] = _normalize_visibility(raw["visibility"], strict=True)
    if raw.get("key") is not None and str(raw.get("key")).strip():
        out["key"] = str(raw["key"]).strip()
    elif raw.get("id") is not None and str(raw.get("id")).strip():
        out["id"] = str(raw["id"]).strip()
    if raw.get("days") is not None:
        _expand_block_days(raw["days"])
        out["days"] = raw["days"]

    known = {
        "hours",
        "start",
        "end",
        "from",
        "to",
        "location",
        "room",
        "activity",
        "visibility",
        "options",
        "choices",
        "hangouts",
        "key",
        "id",
        "days",
    }
    for k, v in raw.items():
        if k not in known:
            out[k] = v
    return out


def _canonical_day_key(raw_key: str) -> str:
    low = str(raw_key).strip().lower()
    if low in _WEEKDAY_GROUP_KEYS:
        return "weekday"
    if low in _WEEKEND_GROUP_KEYS:
        return "weekend"
    if low in _DAILY_GROUP_KEYS:
        return "daily" if low != "default" else "default"
    idx = _normalize_weekday_idx(low)
    if idx is not None:
        return WEEKDAYS[idx].lower()
    raise ValueError(
        f"Unknown schedule day key {raw_key!r}. Expected weekday/weekend/daily/default or monday..sunday."
    )


def normalize_schedule(
    raw_schedule: Any,
    *,
    default_visibility: str | None = None,
) -> dict[str, Any]:
    """Validate and normalize an NPC `schedule:` YAML structure."""
    if raw_schedule is None:
        return {}

    if isinstance(raw_schedule, list):
        out: dict[str, Any] = {}
        if default_visibility is not None:
            out["default_visibility"] = _normalize_visibility(default_visibility, strict=True)
        out["daily"] = [_normalize_block(b) for b in raw_schedule]
        return out

    if not isinstance(raw_schedule, dict):
        raise ValueError(f"schedule must be a dict or list of time blocks, got {type(raw_schedule).__name__}")

    out = {}
    if default_visibility is not None:
        out["default_visibility"] = _normalize_visibility(default_visibility, strict=True)
    elif raw_schedule.get("default_visibility") is not None:
        out["default_visibility"] = _normalize_visibility(raw_schedule["default_visibility"], strict=True)

    for meta_key in ("default_location", "default_room", "default_activity"):
        if raw_schedule.get(meta_key) is not None and str(raw_schedule[meta_key]).strip():
            out[meta_key] = str(raw_schedule[meta_key]).strip()

    for k, v in raw_schedule.items():
        low = str(k).strip().lower()
        if low in _SCHEDULE_META_KEYS:
            continue
        canon_key = _canonical_day_key(low)
        if v is None:
            out[canon_key] = []
        elif isinstance(v, dict):
            out[canon_key] = [_normalize_block(v)]
        elif isinstance(v, list):
            out[canon_key] = [_normalize_block(b) for b in v]
        else:
            raise ValueError(f"Schedule entry for '{k}' must be a list of time blocks, got {type(v).__name__}")

    return out


# ---------------------------------------------------------------------------
# Deterministic Day-Seeded Weighted Hangout Selection
# ---------------------------------------------------------------------------


def select_weighted_option(
    options: list[dict[str, Any]],
    *,
    scenario_slug: str,
    npc_slug: str,
    seed_date: str,
    block_key: str,
) -> dict[str, Any]:
    """Deterministically pick a weighted hangout option seeded by `(scenario_slug, npc_slug, date, block_key)`."""
    if not options:
        raise ValueError("options must be non-empty.")

    weights: list[float] = []
    for opt in options:
        raw_w = opt.get("weight", 1) if isinstance(opt, dict) else 1
        try:
            w = float(raw_w)
        except (TypeError, ValueError):
            w = 1.0
        weights.append(w if w > 0 else 0.0)

    total = sum(weights)
    if total <= 0:
        weights = [1.0] * len(options)
        total = float(len(options))

    seed_material = f"{scenario_slug}|{npc_slug}|{seed_date}|{block_key}".encode("utf-8")
    digest = hashlib.sha256(seed_material).digest()
    seed_int = int.from_bytes(digest[:8], "big")
    rng = random.Random(seed_int)
    roll = rng.random() * total

    acc = 0.0
    for opt, w in zip(options, weights):
        acc += w
        if roll < acc:
            return opt if isinstance(opt, dict) else {"location": str(opt), "weight": w}
    last = options[-1]
    return last if isinstance(last, dict) else {"location": str(last), "weight": weights[-1]}


# ---------------------------------------------------------------------------
# Map & Location Reconciliation (Read-Only)
# ---------------------------------------------------------------------------


def _reconcile_location(
    raw_location: str | None,
    raw_room: str | None,
    map_data: dict[str, Any] | None,
) -> dict[str, Any]:
    """Reconcile a location/room pair against `map_data` (read-only), tolerating unmapped spots."""
    loc_text = str(raw_location or "").strip()
    room_text = str(raw_room or "").strip() if raw_room is not None and str(raw_room).strip() else None

    if not loc_text:
        return {
            "location_id": None,
            "location": None,
            "room_id": None,
            "room": None,
            "mapped": False,
        }

    locations: list[dict[str, Any]] = (map_data or {}).get("locations") or []

    # Check compound shorthand like "apartment/bedroom" or "Apartment — Bedroom" when room wasn't explicitly set
    if room_text is None:
        split = _split_compound_location(loc_text)
        if split:
            left, right = split
            if locations:
                v_cand = _match_venue(locations, left)
                if v_cand is not None:
                    r_cand = _match_room(v_cand, right)
                    return {
                        "location_id": v_cand["id"],
                        "location": v_cand["name"],
                        "room_id": r_cand["id"] if r_cand else _safe_slug(right),
                        "room": r_cand["name"] if r_cand else right,
                        "mapped": True,
                    }
            # Unmapped compound string
            return {
                "location_id": _safe_slug(left),
                "location": left,
                "room_id": _safe_slug(right),
                "room": right,
                "mapped": False,
            }

    if locations:
        venue = _match_venue(locations, loc_text)
        if venue is not None:
            if room_text is None:
                return {
                    "location_id": venue["id"],
                    "location": venue["name"],
                    "room_id": None,
                    "room": None,
                    "mapped": True,
                }
            room_obj = _match_room(venue, room_text)
            return {
                "location_id": venue["id"],
                "location": venue["name"],
                "room_id": room_obj["id"] if room_obj else _safe_slug(room_text),
                "room": room_obj["name"] if room_obj else room_text,
                "mapped": True,
            }

    return {
        "location_id": _safe_slug(loc_text),
        "location": loc_text,
        "room_id": _safe_slug(room_text) if room_text else None,
        "room": room_text,
        "mapped": False,
    }


def _resolve_pc_position(
    state: dict[str, Any],
    map_data: dict[str, Any] | None,
) -> dict[str, Any]:
    """Resolve PC's current venue & room from `state.yaml`, reconciled against `map_data`."""
    cur_venue, cur_room = _resolve_current_position(map_data or {"locations": []}, state)
    if cur_venue is not None:
        raw_room = state.get("room") or state.get("room_id")
        if cur_room is not None:
            room_id: str | None = cur_room["id"]
            room_name: str | None = cur_room["name"]
        elif raw_room is not None and str(raw_room).strip():
            room_id = _safe_slug(str(raw_room))
            room_name = str(raw_room).strip()
        else:
            room_id = None
            room_name = None
        return {
            "location_id": cur_venue["id"],
            "location": cur_venue["name"],
            "room_id": room_id,
            "room": room_name,
            "mapped": True,
        }

    # Unmapped fallback: prefer explicit location text, falling back to location_id
    state_loc = str(state.get("location") or "").strip()
    state_loc_id = str(state.get("location_id") or "").strip()
    state_room = str(state.get("room") or "").strip() or None
    state_room_id = str(state.get("room_id") or "").strip() or None

    raw_loc = state_loc or state_loc_id or None
    raw_rm = state_room or state_room_id
    rec = _reconcile_location(raw_loc, raw_rm, map_data)
    if rec["location_id"] is None and state_loc_id:
        rec["location_id"] = _safe_slug(state_loc_id)
    return rec


# ---------------------------------------------------------------------------
# Pure-Python NPC Schedule Resolver
# ---------------------------------------------------------------------------


def _collect_day_tiers(
    schedule: dict[str, Any],
    day_idx: int | None,
) -> list[tuple[str, list[dict[str, Any]]]]:
    """Collect candidate `(bucket_name, blocks)` tiers ordered from most specific to least specific."""
    buckets: dict[str, list[dict[str, Any]]] = {}
    for k, v in schedule.items():
        low = str(k).strip().lower()
        if low in _SCHEDULE_META_KEYS:
            continue
        if isinstance(v, dict):
            blocks = [v]
        elif isinstance(v, list):
            blocks = [b for b in v if isinstance(b, dict)]
        else:
            continue
        if low in _WEEKDAY_GROUP_KEYS:
            buckets.setdefault("weekday", []).extend(blocks)
        elif low in _WEEKEND_GROUP_KEYS:
            buckets.setdefault("weekend", []).extend(blocks)
        elif low in _DAILY_GROUP_KEYS:
            buckets.setdefault("daily", []).extend(blocks)
        else:
            idx = _normalize_weekday_idx(low)
            if idx is not None:
                buckets.setdefault(WEEKDAYS[idx].lower(), []).extend(blocks)

    tiers: list[tuple[str, list[dict[str, Any]]]] = []
    if day_idx is not None:
        day_name = WEEKDAYS[day_idx].lower()
        if day_name in buckets:
            tiers.append((day_name, buckets[day_name]))
        group_key = "weekday" if day_idx < 5 else "weekend"
        if group_key in buckets:
            tiers.append((group_key, buckets[group_key]))
        if "daily" in buckets:
            tiers.append(("daily", buckets["daily"]))
    else:
        if "daily" in buckets:
            tiers.append(("daily", buckets["daily"]))
        if "weekday" in buckets:
            tiers.append(("weekday", buckets["weekday"]))
        if "weekend" in buckets:
            tiers.append(("weekend", buckets["weekend"]))
        for day_name in (d.lower() for d in WEEKDAYS):
            if day_name in buckets:
                tiers.append((day_name, buckets[day_name]))
    return tiers


def _block_applies_to_day(block: dict[str, Any], day_idx: int | None) -> bool:
    if day_idx is None or block.get("days") is None:
        return True
    try:
        allowed = _expand_block_days(block["days"])
    except ValueError:
        return False
    return day_idx in allowed


def _find_matching_block(
    schedule: dict[str, Any],
    *,
    cur_min: int,
    day_idx: int | None,
    cur_date: date_cls | None,
) -> tuple[dict[str, Any], str, str, tuple[int, int]] | None:
    """Find the active schedule block at `(cur_date, day_idx, cur_min)`.

    Returns `(block, block_key, seed_date_str, (start_m, end_m))` or `None`.
    Handles daytime spans, all-day spans, and overnight spans (including post-midnight
    spillover from yesterday's schedule seeded on yesterday's date).
    """
    today_seed = cur_date.isoformat() if cur_date is not None else (
        WEEKDAYS[day_idx].lower() if day_idx is not None else "default"
    )

    # 1. Check today's blocks across specificity tiers (exact day -> group -> daily)
    for bucket_name, blocks in _collect_day_tiers(schedule, day_idx):
        for idx, block in enumerate(blocks):
            if not _block_applies_to_day(block, day_idx):
                continue
            try:
                start_m, end_m = _parse_block_span(block)
            except ValueError:
                continue

            matched = False
            if start_m == 0 and end_m == 1440:
                matched = True
            elif start_m < end_m:
                matched = start_m <= cur_min < end_m
            else:
                # Overnight span starting today (e.g. 22:00-06:00)
                if day_idx is None:
                    matched = cur_min >= start_m or cur_min < end_m
                else:
                    matched = cur_min >= start_m

            if matched:
                custom_key = block.get("key") or block.get("id")
                bkey = (
                    str(custom_key).strip()
                    if custom_key is not None and str(custom_key).strip()
                    else f"{bucket_name}:{idx}:{_format_block_hours(start_m, end_m)}"
                )
                return (block, bkey, today_seed, (start_m, end_m))

    # 2. Check yesterday's overnight spillover when day_idx is known
    if day_idx is not None:
        prev_day_idx = (day_idx - 1) % 7
        prev_seed = (
            (cur_date - timedelta(days=1)).isoformat()
            if cur_date is not None
            else WEEKDAYS[prev_day_idx].lower()
        )
        for bucket_name, blocks in _collect_day_tiers(schedule, prev_day_idx):
            for idx, block in enumerate(blocks):
                if not _block_applies_to_day(block, prev_day_idx):
                    continue
                try:
                    start_m, end_m = _parse_block_span(block)
                except ValueError:
                    continue
                if start_m > end_m and cur_min < end_m:
                    custom_key = block.get("key") or block.get("id")
                    bkey = (
                        str(custom_key).strip()
                        if custom_key is not None and str(custom_key).strip()
                        else f"{bucket_name}:{idx}:{_format_block_hours(start_m, end_m)}"
                    )
                    return (block, bkey, prev_seed, (start_m, end_m))

    return None


def resolve_npc_location(
    frontmatter: dict[str, Any],
    *,
    scenario_slug: str = "",
    npc_slug: str = "",
    current_date: str | date_cls | None = None,
    current_time: str | int = "09:00",
    day_of_week: str | None = None,
    map_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Pure-Python deterministic resolver for a single NPC's location at the given clock.

    Resolution priority:
    1. Active temporary narrative override (`override_location` + unexpired `override_until`)
    2. Matching time block in `schedule:` (fixed or day-seeded weighted hangout)
    3. `schedule.default_location` if defined
    4. Cast frontmatter `location` ONLY when the NPC has no `schedule:` defined
    5. Otherwise `source="unscheduled"` (`location=None`)
    """
    fm = frontmatter if isinstance(frontmatter, dict) else {}
    slug = npc_slug or _safe_slug(str(fm.get("name") or fm.get("title") or "npc"))
    name = str(fm.get("name") or fm.get("title") or slug).strip()

    cur_d = parse_iso_date(current_date)
    day_idx = _normalize_weekday_idx(day_of_week)
    if day_idx is None and cur_d is not None:
        day_idx = cur_d.weekday()
    cur_min = _parse_time_to_minutes(current_time, allow_24=False)

    # 1. Temporary narrative override
    ov_loc = fm.get("override_location")
    if ov_loc is not None and str(ov_loc).strip():
        ov_until = fm.get("override_until")
        if is_override_active(ov_until, current_date=cur_d, current_time=cur_min):
            ov_room = fm.get("override_room")
            ov_reason = str(fm.get("override_reason") or "").strip()
            ov_vis = _normalize_visibility(
                fm.get("override_visibility"),
                default=DEFAULT_OVERRIDE_VISIBILITY,
                strict=False,
            )
            rec = _reconcile_location(str(ov_loc).strip(), ov_room, map_data)
            parsed_until = None
            if ov_until is not None and str(ov_until).strip():
                try:
                    parsed_until = parse_override_until(ov_until)["formatted"]
                except ValueError:
                    parsed_until = str(ov_until).strip()
            return {
                "slug": slug,
                "name": name,
                "location_id": rec["location_id"],
                "location": rec["location"],
                "room_id": rec["room_id"],
                "room": rec["room"],
                "mapped": rec["mapped"],
                "activity": ov_reason,
                "visibility": ov_vis,
                "source": "override",
                "override_active": True,
                "override_reason": ov_reason,
                "override_until": parsed_until,
                "block_hours": None,
                "weighted_choice": False,
            }

    # 2. Baseline schedule
    raw_sched = fm.get("schedule")
    if isinstance(raw_sched, list):
        schedule: dict[str, Any] = {"daily": raw_sched}
    elif isinstance(raw_sched, dict):
        schedule = raw_sched
    else:
        schedule = {}

    has_schedule = bool(schedule)
    sched_default_vis = _normalize_visibility(
        schedule.get("default_visibility") if schedule else fm.get("schedule_visibility"),
        default=DEFAULT_SCHEDULE_VISIBILITY,
        strict=False,
    )

    if has_schedule:
        hit = _find_matching_block(
            schedule,
            cur_min=cur_min,
            day_idx=day_idx,
            cur_date=cur_d,
        )
        if hit is not None:
            block, bkey, seed_date, (start_m, end_m) = hit
            raw_options = block.get("options") or block.get("choices") or block.get("hangouts")
            weighted_choice = False
            if isinstance(raw_options, list) and raw_options:
                chosen = select_weighted_option(
                    raw_options,
                    scenario_slug=scenario_slug,
                    npc_slug=slug,
                    seed_date=seed_date,
                    block_key=bkey,
                )
                weighted_choice = True
                loc_raw = chosen.get("location") or block.get("location")
                room_raw = chosen.get("room") if chosen.get("room") is not None else block.get("room")
                activity = str(chosen.get("activity") or block.get("activity") or "").strip()
                vis_raw = chosen.get("visibility") if chosen.get("visibility") is not None else block.get("visibility")
            else:
                loc_raw = block.get("location")
                room_raw = block.get("room")
                activity = str(block.get("activity") or "").strip()
                vis_raw = block.get("visibility")

            vis = _normalize_visibility(vis_raw, default=sched_default_vis, strict=False)
            rec = _reconcile_location(str(loc_raw) if loc_raw is not None else None, room_raw, map_data)
            return {
                "slug": slug,
                "name": name,
                "location_id": rec["location_id"],
                "location": rec["location"],
                "room_id": rec["room_id"],
                "room": rec["room"],
                "mapped": rec["mapped"],
                "activity": activity,
                "visibility": vis,
                "source": "schedule",
                "override_active": False,
                "override_reason": "",
                "override_until": None,
                "block_hours": _format_block_hours(start_m, end_m),
                "weighted_choice": weighted_choice,
            }

        # 3. Schedule-level default_location fallback
        def_loc = schedule.get("default_location")
        if def_loc is not None and str(def_loc).strip():
            rec = _reconcile_location(str(def_loc).strip(), schedule.get("default_room"), map_data)
            return {
                "slug": slug,
                "name": name,
                "location_id": rec["location_id"],
                "location": rec["location"],
                "room_id": rec["room_id"],
                "room": rec["room"],
                "mapped": rec["mapped"],
                "activity": str(schedule.get("default_activity") or "").strip(),
                "visibility": sched_default_vis,
                "source": "schedule_default",
                "override_active": False,
                "override_reason": "",
                "override_until": None,
                "block_hours": None,
                "weighted_choice": False,
            }

        # Schedule is defined, but current time falls outside all blocks and no default_location is set
        return {
            "slug": slug,
            "name": name,
            "location_id": None,
            "location": None,
            "room_id": None,
            "room": None,
            "mapped": False,
            "activity": "",
            "visibility": sched_default_vis,
            "source": "unscheduled",
            "override_active": False,
            "override_reason": "",
            "override_until": None,
            "block_hours": None,
            "weighted_choice": False,
        }

    # 4. Legacy / unscheduled NPC card: fall back to frontmatter `location` if present
    fm_loc = fm.get("location")
    if fm_loc is not None and str(fm_loc).strip():
        rec = _reconcile_location(str(fm_loc).strip(), fm.get("room"), map_data)
        return {
            "slug": slug,
            "name": name,
            "location_id": rec["location_id"],
            "location": rec["location"],
            "room_id": rec["room_id"],
            "room": rec["room"],
            "mapped": rec["mapped"],
            "activity": "",
            "visibility": sched_default_vis,
            "source": "frontmatter",
            "override_active": False,
            "override_reason": "",
            "override_until": None,
            "block_hours": None,
            "weighted_choice": False,
        }

    # 5. Completely unscheduled
    return {
        "slug": slug,
        "name": name,
        "location_id": None,
        "location": None,
        "room_id": None,
        "room": None,
        "mapped": False,
        "activity": "",
        "visibility": sched_default_vis,
        "source": "unscheduled",
        "override_active": False,
        "override_reason": "",
        "override_until": None,
        "block_hours": None,
        "weighted_choice": False,
    }


# ---------------------------------------------------------------------------
# Realistic Fog of War Presence Snapshot Engine
# ---------------------------------------------------------------------------


def _resolve_effective_clock(
    state: dict[str, Any],
    *,
    date: str | None = None,
    time: str | None = None,
    day_of_week: str | None = None,
) -> dict[str, Any]:
    """Resolve `(date, day_of_week, time)` from optional overrides and `state.yaml`."""
    date_explicit = date is not None and str(date).strip() != ""
    day_explicit = day_of_week is not None and str(day_of_week).strip() != ""
    time_explicit = time is not None and str(time).strip() != ""

    raw_date = date if date_explicit else state.get("date")
    parsed_d = parse_iso_date(raw_date)
    if date_explicit and parsed_d is None:
        raise ValueError(f"Invalid date {date!r}; expected ISO format YYYY-MM-DD.")
    eff_date = parsed_d.isoformat() if parsed_d is not None else (str(raw_date).strip() if raw_date else None)

    if day_explicit:
        idx = _normalize_weekday_idx(day_of_week)
        if idx is None:
            raise ValueError(f"Invalid day_of_week {day_of_week!r}; expected Monday..Sunday.")
        eff_day: str | None = WEEKDAYS[idx]
    elif date_explicit and parsed_d is not None:
        eff_day = WEEKDAYS[parsed_d.weekday()]
    else:
        state_day = state.get("day_of_week")
        s_idx = _normalize_weekday_idx(state_day)
        if s_idx is not None:
            eff_day = WEEKDAYS[s_idx]
        elif parsed_d is not None:
            eff_day = WEEKDAYS[parsed_d.weekday()]
        else:
            eff_day = str(state_day).strip() if state_day else None

    raw_time = time if time_explicit else (state.get("time") or "09:00")
    eff_min = _parse_time_to_minutes(raw_time, allow_24=False)
    eff_time = _format_minutes(eff_min)

    return {
        "date": eff_date,
        "day_of_week": eff_day,
        "time": eff_time,
    }


def evaluate_presence_snapshot(
    sdir: Path,
    *,
    gm_reveal: bool = False,
    date: str | None = None,
    time: str | None = None,
    day_of_week: str | None = None,
    map_data: dict[str, Any] | None = None,
    state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate NPC physical presence and apply Realistic Fog of War (pure read-only; never creates `sim/` files).

    - Always includes the full `here_now` list of active NPCs physically at the PC's venue
      (with `same_room: bool`).
    - For off-screen locations, hides `private` NPCs when `gm_reveal=False` while exposing
      `public_shift`, `household`, and known narrative overrides (`override_visibility != "private"`).
    - When `gm_reveal=True`, exposes all active NPCs and locations with full truth.
    """
    lifesim_on = is_lifesim_enabled(sdir)
    sched_on = is_subtoggle_enabled(sdir, "schedules")

    eff_state = state if isinstance(state, dict) else _read_yaml(sdir / "state.yaml")
    clock = _resolve_effective_clock(eff_state, date=date, time=time, day_of_week=day_of_week)

    if not sched_on:
        pc_pos = _resolve_pc_position(eff_state, None)
        return {
            "ok": True,
            "scenario": sdir.name,
            "enabled": False,
            "lifesim_enabled": lifesim_on,
            "gm_reveal": bool(gm_reveal),
            "clock": clock,
            "pc_location": pc_pos["location"],
            "pc_location_id": pc_pos["location_id"],
            "pc_room": pc_pos["room"],
            "pc_room_id": pc_pos["room_id"],
            "here_now": [],
            "by_location": {},
            "locations": [],
            "npcs": [],
            "hidden_count": 0,
            "total_active_npcs": 0,
        }

    eff_map = map_data if isinstance(map_data, dict) else load_world_map(sdir)
    pc_pos = _resolve_pc_position(eff_state, eff_map)
    pc_loc_id = pc_pos["location_id"]
    pc_room_id = pc_pos["room_id"]

    here_now: list[dict[str, Any]] = []
    visible_npcs: list[dict[str, Any]] = []
    by_location: dict[str, dict[str, Any]] = {}
    hidden_count = 0
    total_active = 0

    cast_dir = sdir / "cast"
    if cast_dir.exists():
        for p in sorted(cast_dir.glob("*.md")):
            fm, _ = _split_frontmatter(p.read_text(encoding="utf-8"))
            if str(fm.get("type", "npc")).strip().lower() == "pc":
                continue
            status = str(fm.get("status") or "active").strip().lower()
            if status in INACTIVE_CAST_STATUSES:
                continue

            total_active += 1
            resolved = resolve_npc_location(
                fm,
                scenario_slug=sdir.name,
                npc_slug=p.stem,
                current_date=clock["date"],
                current_time=clock["time"],
                day_of_week=clock["day_of_week"],
                map_data=eff_map,
            )

            npc_loc_id = resolved["location_id"]
            npc_room_id = resolved["room_id"]
            at_pc_loc = bool(pc_loc_id is not None and npc_loc_id is not None and npc_loc_id == pc_loc_id)
            if not at_pc_loc:
                same_room = False
            elif pc_room_id is None and npc_room_id is None:
                same_room = True
            else:
                same_room = bool(pc_room_id is not None and npc_room_id is not None and pc_room_id == npc_room_id)

            offscreen_known = (
                npc_loc_id is not None
                and _is_known_offscreen(resolved["visibility"], is_override=resolved["override_active"])
            )
            known_to_pc = bool(at_pc_loc or offscreen_known)
            fog_hidden = bool(npc_loc_id is not None and not known_to_pc)

            entry = {
                **resolved,
                "at_pc_location": at_pc_loc,
                "same_room": same_room,
                "known_to_pc": known_to_pc,
                "fog_hidden": fog_hidden,
            }

            if at_pc_loc:
                here_now.append(entry)

            if gm_reveal or known_to_pc:
                visible_npcs.append(entry)
                if npc_loc_id is not None:
                    bucket = by_location.setdefault(
                        npc_loc_id,
                        {
                            "location_id": npc_loc_id,
                            "location": resolved["location"],
                            "mapped": resolved["mapped"],
                            "is_pc_location": at_pc_loc,
                            "count": 0,
                            "npcs": [],
                        },
                    )
                    bucket["npcs"].append(entry)
                    bucket["count"] = len(bucket["npcs"])
            elif fog_hidden:
                hidden_count += 1

    here_now.sort(key=lambda item: (not item["same_room"], item["name"].lower(), item["slug"]))

    return {
        "ok": True,
        "scenario": sdir.name,
        "enabled": True,
        "lifesim_enabled": lifesim_on,
        "gm_reveal": bool(gm_reveal),
        "clock": clock,
        "pc_location": pc_pos["location"],
        "pc_location_id": pc_loc_id,
        "pc_room": pc_pos["room"],
        "pc_room_id": pc_room_id,
        "here_now": here_now,
        "by_location": by_location,
        "locations": list(by_location.values()),
        "npcs": visible_npcs,
        "hidden_count": 0 if gm_reveal else hidden_count,
        "total_active_npcs": total_active,
    }


# ---------------------------------------------------------------------------
# MCP Tools
# ---------------------------------------------------------------------------


@mcp.tool()
def set_npc_schedule(
    scenario: str,
    character: str,
    schedule: dict[str, Any] | list[dict[str, Any]] | None,
    default_visibility: str | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Write or update the `schedule:` YAML block on `cast/<slug>.md`, preserving body and `## GM Secrets`.

    Supports `weekday` / `weekend` groups, explicit per-day keys (`monday`..`sunday`),
    `daily`/`default`, overnight spans (`"22:00-06:00"`), fixed `location`/`room`/`activity`/`visibility`,
    and day-seeded weighted hangout `options: [{location, room, weight, activity, visibility}, ...]`.
    Pass `schedule=None` or `{}` to clear the schedule block.
    """
    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)
    _require_schedules_enabled(sdir)

    path = _resolve_cast_path(sdir, character)
    raw = path.read_text(encoding="utf-8")
    fm, body = _split_frontmatter(raw)

    if str(fm.get("type", "npc")).strip().lower() == "pc":
        raise ValueError(f"Cannot set an NPC schedule on player character {path.stem!r} (type: pc).")

    if schedule is None or (isinstance(schedule, dict) and not schedule and default_visibility is None):
        fm.pop("schedule", None)
        normalized: dict[str, Any] | None = None
        action = "cleared"
    else:
        normalized = normalize_schedule(schedule, default_visibility=default_visibility)
        fm["schedule"] = normalized
        action = "saved"

    path.write_text(_render_markdown(fm, body), encoding="utf-8")
    _sync_fts_index(root).close()

    eff_default_vis = (
        normalized.get("default_visibility", DEFAULT_SCHEDULE_VISIBILITY)
        if isinstance(normalized, dict)
        else DEFAULT_SCHEDULE_VISIBILITY
    )
    return {
        "ok": True,
        "action": action,
        "scenario": sdir.name,
        "character": path.stem,
        "name": str(fm.get("name") or fm.get("title") or path.stem),
        "rel_path": path.relative_to(sdir).as_posix(),
        "default_visibility": eff_default_vis,
        "schedule": normalized,
    }


@mcp.tool()
def set_schedule_override(
    scenario: str,
    character: str,
    location: str | None = None,
    room: str | None = None,
    until: str | None = None,
    reason: str = "",
    visibility: str | None = None,
    clear: bool = False,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Set or clear a temporary narrative schedule override on `cast/<slug>.md`, preserving body & `## GM Secrets`.

    Overrides beat baseline routines until `until` (`YYYY-MM-DD HH:MM`, ISO timestamp, `YYYY-MM-DD`,
    or `HH:MM` anchored to `state.yaml`), then fall back automatically. Pass `clear=True` or
    `location=None` to remove an active override immediately.
    """
    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)
    _require_schedules_enabled(sdir)

    path = _resolve_cast_path(sdir, character)
    raw = path.read_text(encoding="utf-8")
    fm, body = _split_frontmatter(raw)

    if str(fm.get("type", "npc")).strip().lower() == "pc":
        raise ValueError(f"Cannot set a schedule override on player character {path.stem!r} (type: pc).")

    loc_clean = str(location).strip() if location is not None else ""
    if clear or not loc_clean:
        for key in _OVERRIDE_FM_KEYS:
            fm.pop(key, None)
        path.write_text(_render_markdown(fm, body), encoding="utf-8")
        _sync_fts_index(root).close()
        return {
            "ok": True,
            "action": "cleared",
            "scenario": sdir.name,
            "character": path.stem,
            "name": str(fm.get("name") or fm.get("title") or path.stem),
            "rel_path": path.relative_to(sdir).as_posix(),
            "override": None,
        }

    room_clean = str(room).strip() if room is not None and str(room).strip() else None
    reason_clean = str(reason or "").strip()

    # Validate visibility if explicitly provided
    norm_vis: str | None = None
    if visibility is not None and str(visibility).strip():
        norm_vis = _normalize_visibility(visibility, strict=True)

    # Validate & anchor `until` if provided
    state = _read_yaml(sdir / "state.yaml")
    until_formatted: str | None = None
    if until is not None and str(until).strip():
        parsed_until = parse_override_until(
            until,
            anchor_date=state.get("date"),
            anchor_time=state.get("time"),
        )
        until_formatted = parsed_until["formatted"]

    # Reconcile against sim/map.yaml (read-only) for response metadata
    map_data = load_world_map(sdir)
    rec = _reconcile_location(loc_clean, room_clean, map_data)

    # Store clean frontmatter override fields
    if room_clean is None and _split_compound_location(loc_clean):
        stored_loc = rec["location"] or loc_clean
        stored_room = rec["room"]
    else:
        stored_loc = loc_clean
        stored_room = room_clean

    fm["override_location"] = stored_loc
    if stored_room:
        fm["override_room"] = stored_room
    else:
        fm.pop("override_room", None)

    if until_formatted is not None:
        fm["override_until"] = until_formatted
    else:
        fm.pop("override_until", None)

    if reason_clean:
        fm["override_reason"] = reason_clean
    else:
        fm.pop("override_reason", None)

    if norm_vis is not None:
        fm["override_visibility"] = norm_vis
    else:
        fm.pop("override_visibility", None)

    path.write_text(_render_markdown(fm, body), encoding="utf-8")
    _sync_fts_index(root).close()

    return {
        "ok": True,
        "action": "set",
        "scenario": sdir.name,
        "character": path.stem,
        "name": str(fm.get("name") or fm.get("title") or path.stem),
        "rel_path": path.relative_to(sdir).as_posix(),
        "override": {
            "location": rec["location"] or stored_loc,
            "location_id": rec["location_id"],
            "room": rec["room"] or stored_room,
            "room_id": rec["room_id"],
            "mapped": rec["mapped"],
            "until": until_formatted,
            "reason": reason_clean,
            "visibility": norm_vis or DEFAULT_OVERRIDE_VISIBILITY,
        },
    }


@mcp.tool()
def get_presence_snapshot(
    scenario: str,
    gm_reveal: bool = False,
    date: str | None = None,
    time: str | None = None,
    day_of_week: str | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Resolve active NPC presence at the current (or supplied) world clock with Realistic Fog of War.

    Read-only (never creates `sim/` files). Always returns the full `here_now` cast list at the PC's
    current venue, while filtering off-screen `private` NPCs out of `by_location`/`locations`/`npcs`
    unless `gm_reveal=True`.
    """
    sdir = _scenario_dir(scenario, vault_path)
    return evaluate_presence_snapshot(
        sdir,
        gm_reveal=gm_reveal,
        date=date,
        time=time,
        day_of_week=day_of_week,
    )
