from __future__ import annotations

import math
import os
import re
import tempfile
from datetime import timedelta
from pathlib import Path
from typing import Any, Callable

import yaml

from ..core import (
    _parse_iso_date,
    _read_yaml,
    _scenario_dir,
    _slugify,
    _write_yaml,
    mcp,
)
from .config import (
    is_lifesim_enabled,
    is_subtoggle_enabled,
    sim_dir,
)

DEFAULT_TRAVEL_MINUTES = 15
DEFAULT_ROOM_HOP_MINUTES = 0

WEEKDAYS: tuple[str, ...] = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)
_WEEKDAY_ALIASES: dict[str, int] = {}
for _idx, _day in enumerate(WEEKDAYS):
    _WEEKDAY_ALIASES[_day.lower()] = _idx
    _WEEKDAY_ALIASES[_day[:3].lower()] = _idx
    if _day == "Thursday":
        _WEEKDAY_ALIASES["thur"] = _idx
        _WEEKDAY_ALIASES["thurs"] = _idx
    if _day == "Tuesday":
        _WEEKDAY_ALIASES["tues"] = _idx
    if _day == "Wednesday":
        _WEEKDAY_ALIASES["weds"] = _idx

_OPEN_HOURS_DICT_KEYS: frozenset[str] = frozenset(
    {
        "open",
        "close",
        "days",
        "closed_days",
        "always",
        "closed",
        "default",
        "weekdays",
        "weekend",
        "mon-fri",
        "sat-sun",
        *list(_WEEKDAY_ALIASES.keys()),
    }
)

_ALWAYS_OPEN_TOKENS: frozenset[str] = frozenset(
    {"24/7", "24x7", "24h", "24 hours", "always", "open", "all day", "all-day"}
)
_ALWAYS_CLOSED_TOKENS: frozenset[str] = frozenset({"closed", "none", "off", "shut"})

_TRAVEL_HOOKS: list[Callable[[dict[str, Any]], Any]] = []


# ---------------------------------------------------------------------------
# Path & Feature Isolation Helpers
# ---------------------------------------------------------------------------


def sim_map_path(sdir: Path) -> Path:
    return sim_dir(sdir) / "map.yaml"


def _require_map_enabled(sdir: Path) -> None:
    if not is_lifesim_enabled(sdir):
        raise ValueError(
            f"Life-Sim is disabled for scenario '{sdir.name}'. "
            f"Enable it first with configure_lifesim(scenario='{sdir.name}', enabled=True)."
        )
    if not is_subtoggle_enabled(sdir, "map"):
        raise ValueError(
            f"Life-Sim 'map' sub-toggle is disabled for scenario '{sdir.name}'. "
            f"Enable it with configure_lifesim(scenario='{sdir.name}', map=True)."
        )


# ---------------------------------------------------------------------------
# Travel / Time-Advance Tick-Hook Registry
# ---------------------------------------------------------------------------


def register_travel_hook(fn: Callable[[dict[str, Any]], Any]) -> Callable[[dict[str, Any]], Any]:
    """Register a callback invoked on successful travel/time-advance events.

    Can be used directly (`register_travel_hook(cb)`) or as a decorator.
    Future Life-Sim modules (Needs, Economy, Schedules) can subscribe without circular imports.
    """
    if not callable(fn):
        raise TypeError("Travel hook must be callable.")
    if fn not in _TRAVEL_HOOKS:
        _TRAVEL_HOOKS.append(fn)
    return fn


def unregister_travel_hook(fn: Callable[[dict[str, Any]], Any]) -> bool:
    """Remove a previously registered travel hook. Returns True if removed."""
    try:
        _TRAVEL_HOOKS.remove(fn)
        return True
    except ValueError:
        return False


def clear_travel_hooks() -> None:
    """Remove all registered travel hooks (primarily for test isolation)."""
    _TRAVEL_HOOKS.clear()


def list_travel_hooks() -> tuple[Callable[[dict[str, Any]], Any], ...]:
    """Return a snapshot of currently registered travel hooks."""
    return tuple(_TRAVEL_HOOKS)


def _dispatch_travel_hooks(event: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    results: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for fn in tuple(_TRAVEL_HOOKS):
        hook_name = getattr(fn, "__name__", repr(fn))
        try:
            res = fn(event)
            if res is not None:
                results.append({"hook": hook_name, "result": res})
        except Exception as exc:  # noqa: BLE001
            errors.append({"hook": hook_name, "error": str(exc)})
    return results, errors


# ---------------------------------------------------------------------------
# Time, Clock & Open-Hours Engine
# ---------------------------------------------------------------------------


def _normalize_weekday_idx(day_of_week: str | None) -> int | None:
    if day_of_week is None:
        return None
    clean = str(day_of_week).strip().lower()
    if not clean:
        return None
    if clean in _WEEKDAY_ALIASES:
        return _WEEKDAY_ALIASES[clean]
    if len(clean) >= 3 and clean[:3] in _WEEKDAY_ALIASES:
        return _WEEKDAY_ALIASES[clean[:3]]
    return None


def _parse_time_to_minutes(val: Any, *, allow_24: bool = False) -> int:
    """Parse a time value into minutes since midnight (`0..1439`, or `1440` if `allow_24`).

    Accepts `HH:MM`, `H:MM`, `HH:MM:SS`, 12-hour `7am`/`7:30 PM`, or integer minutes
    (guards against PyYAML 1.1 unquoted sexagesimal parsing of `HH:MM`).
    """
    if isinstance(val, bool) or val is None:
        raise ValueError(f"Invalid time value: {val!r}")
    if isinstance(val, int):
        upper = 1440 if allow_24 else 1439
        if 0 <= val <= upper:
            return val
        raise ValueError(f"Time minutes out of range: {val}")

    text = str(val).strip()
    if not text:
        raise ValueError("Empty time string.")

    # 12-hour format: e.g. 7am, 7:30 PM, 12:00am
    m12 = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?(?::\d{2})?\s*([AaPp][Mm])", text)
    if m12:
        hour = int(m12.group(1))
        minute = int(m12.group(2) or 0)
        ampm = m12.group(3).lower()
        if not (1 <= hour <= 12) or not (0 <= minute <= 59):
            raise ValueError(f"Invalid 12-hour time: {val!r}")
        if ampm == "am":
            hour = 0 if hour == 12 else hour
        else:
            hour = 12 if hour == 12 else hour + 12
        return hour * 60 + minute

    # 24-hour format: HH:MM or H:MM or HH:MM:SS
    m24 = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", text)
    if m24:
        hour = int(m24.group(1))
        minute = int(m24.group(2))
        sec = int(m24.group(3) or 0)
        if not (0 <= sec <= 59):
            raise ValueError(f"Invalid seconds in time: {val!r}")
        if hour == 24 and minute == 0 and sec == 0:
            return 1440 if allow_24 else 0
        if not (0 <= hour <= 23) or not (0 <= minute <= 59):
            raise ValueError(f"Invalid 24-hour time: {val!r}")
        return hour * 60 + minute

    raise ValueError(f"Unrecognized time format: {val!r} (expected HH:MM like '07:30' or '22:00')")


def _format_minutes(minutes: int) -> str:
    norm = minutes % 1440
    return f"{norm // 60:02d}:{norm % 60:02d}"


def advance_world_clock(
    date_str: str | None,
    day_of_week: str | None,
    time_str: str | None,
    minutes: int,
) -> dict[str, Any]:
    """Deterministically advance `(date, day_of_week, time)` by `minutes`, rolling over midnight."""
    if isinstance(minutes, bool) or not isinstance(minutes, int) or minutes < 0:
        raise ValueError(f"minutes must be a non-negative integer, got {minutes!r}")

    cur_minutes = _parse_time_to_minutes(time_str) if (time_str is not None and str(time_str).strip()) else 9 * 60
    total = cur_minutes + minutes
    days_elapsed, new_min = divmod(total, 1440)
    new_time = _format_minutes(new_min)

    date_obj = _parse_iso_date(date_str)
    day_idx = _normalize_weekday_idx(day_of_week)

    if date_obj is not None:
        new_date_obj = date_obj + timedelta(days=days_elapsed)
        new_date: str | None = new_date_obj.isoformat()
        if day_idx is not None:
            new_day: str | None = WEEKDAYS[(day_idx + days_elapsed) % 7]
        else:
            new_day = new_date_obj.strftime("%A")
    else:
        new_date = str(date_str).strip() if date_str else None
        if day_idx is not None:
            new_day = WEEKDAYS[(day_idx + days_elapsed) % 7]
        else:
            new_day = str(day_of_week).strip() if day_of_week else None

    return {
        "date": new_date,
        "day_of_week": new_day,
        "time": new_time,
        "days_elapsed": days_elapsed,
        "minutes_elapsed": minutes,
        "crossed_midnight": days_elapsed > 0,
    }


def _parse_single_span(spec: Any) -> tuple[int, int] | str:
    """Parse one span into `(open_min, close_min)`, `'always'`, or `'closed'`."""
    if spec is None or spec is True:
        return "always"
    if spec is False:
        return "closed"

    if isinstance(spec, str):
        clean = spec.strip()
        lower = clean.lower()
        if not clean or lower in _ALWAYS_OPEN_TOKENS:
            return "always"
        if lower in _ALWAYS_CLOSED_TOKENS:
            return "closed"
        parts = re.split(r"\s*(?:-|–|—|\bto\b)\s*", clean, maxsplit=1)
        if len(parts) != 2:
            raise ValueError(f"Invalid open_hours span: {spec!r} (expected 'HH:MM-HH:MM' or '24/7')")
        open_m = _parse_time_to_minutes(parts[0], allow_24=False)
        close_m = _parse_time_to_minutes(parts[1], allow_24=True)
        if open_m == 0 and close_m in (0, 1440):
            return "always"
        if open_m == close_m:
            return "always"
        return (open_m, close_m)

    if isinstance(spec, dict):
        if spec.get("always") is True:
            return "always"
        if spec.get("closed") is True:
            return "closed"
        if "open" in spec and "close" in spec:
            open_m = _parse_time_to_minutes(spec["open"], allow_24=False)
            close_m = _parse_time_to_minutes(spec["close"], allow_24=True)
            if open_m == 0 and close_m in (0, 1440):
                return "always"
            if open_m == close_m:
                return "always"
            return (open_m, close_m)
        raise ValueError(f"Invalid open_hours dict span: {spec!r}")

    raise ValueError(f"Unsupported open_hours format: {spec!r}")


def _parse_spans(spec: Any) -> list[tuple[int, int] | str]:
    """Parse a string/list/dict schedule entry for a single day into span tokens."""
    if spec is None or spec is True:
        return ["always"]
    if spec is False:
        return ["closed"]
    if isinstance(spec, str):
        clean = spec.strip()
        if not clean:
            return ["always"]
        if "," in clean or ";" in clean:
            chunks = [c.strip() for c in re.split(r"[,;]+", clean) if c.strip()]
            return [_parse_single_span(c) for c in chunks]
        return [_parse_single_span(clean)]
    if isinstance(spec, list):
        if not spec:
            return ["closed"]
        out: list[tuple[int, int] | str] = []
        for item in spec:
            out.extend(_parse_spans(item))
        return out
    if isinstance(spec, dict):
        return [_parse_single_span(spec)]
    raise ValueError(f"Unsupported open_hours entry: {spec!r}")


def _expand_day_filter(raw_days: Any) -> set[int]:
    if isinstance(raw_days, str):
        items = [x.strip() for x in re.split(r"[,;\s]+", raw_days) if x.strip()]
    elif isinstance(raw_days, (list, tuple, set)):
        items = [str(x).strip() for x in raw_days if str(x).strip()]
    else:
        raise ValueError(f"Invalid days filter in open_hours: {raw_days!r}")
    out: set[int] = set()
    for item in items:
        low = item.lower()
        if low in ("weekdays", "mon-fri"):
            out.update(range(0, 5))
        elif low in ("weekend", "weekends", "sat-sun"):
            out.update((5, 6))
        else:
            idx = _normalize_weekday_idx(low)
            if idx is None:
                raise ValueError(f"Unknown weekday in open_hours: {item!r}")
            out.add(idx)
    return out


def _is_per_day_schedule(spec: dict[str, Any]) -> bool:
    if "open" in spec or "close" in spec:
        return False
    return any(
        str(k).strip().lower() in _WEEKDAY_ALIASES
        or str(k).strip().lower() in ("weekdays", "weekend", "weekends", "mon-fri", "sat-sun", "default")
        for k in spec
    )


def _spans_for_day(spec: Any, day_idx: int | None) -> list[tuple[int, int] | str]:
    """Return parsed spans active for `day_idx` (0=Monday..6=Sunday, or None if unspecified)."""
    if spec is None or spec is True:
        return ["always"]
    if spec is False:
        return ["closed"]

    if isinstance(spec, dict):
        if _is_per_day_schedule(spec):
            # Build normalized per-day lookup
            by_day: dict[int, Any] = {}
            default_val: Any = None
            has_default = False
            for k, v in spec.items():
                low = str(k).strip().lower()
                if low == "default":
                    default_val = v
                    has_default = True
                elif low in ("weekdays", "mon-fri"):
                    for d in range(0, 5):
                        by_day.setdefault(d, v)
                elif low in ("weekend", "weekends", "sat-sun"):
                    for d in (5, 6):
                        by_day.setdefault(d, v)
                else:
                    idx = _normalize_weekday_idx(low)
                    if idx is None:
                        raise ValueError(f"Unknown day key in open_hours: {k!r}")
                    by_day[idx] = v
            if day_idx is None:
                if has_default:
                    return _parse_spans(default_val)
                # No day specified: open if any defined day is open at that time
                all_spans: list[tuple[int, int] | str] = []
                for v in by_day.values():
                    all_spans.extend(_parse_spans(v))
                return all_spans or ["closed"]
            if day_idx in by_day:
                return _parse_spans(by_day[day_idx])
            if has_default:
                return _parse_spans(default_val)
            return ["closed"]

        # Single-span dict with optional `days` or `closed_days`
        if day_idx is not None:
            if "days" in spec and spec["days"] is not None:
                allowed = _expand_day_filter(spec["days"])
                if day_idx not in allowed:
                    return ["closed"]
            if "closed_days" in spec and spec["closed_days"] is not None:
                blocked = _expand_day_filter(spec["closed_days"])
                if day_idx in blocked:
                    return ["closed"]
        return [_parse_single_span(spec)]

    return _parse_spans(spec)


def validate_open_hours(spec: Any) -> None:
    """Validate an `open_hours` specification, raising ValueError if malformed."""
    if spec is None or spec is True or spec is False:
        return
    if isinstance(spec, dict) and _is_per_day_schedule(spec):
        for k, v in spec.items():
            low = str(k).strip().lower()
            if low not in ("default", "weekdays", "weekend", "weekends", "mon-fri", "sat-sun") and _normalize_weekday_idx(low) is None:
                raise ValueError(f"Unknown day key in open_hours: {k!r}")
            _parse_spans(v)
        return
    if isinstance(spec, dict):
        if "days" in spec and spec["days"] is not None:
            _expand_day_filter(spec["days"])
        if "closed_days" in spec and spec["closed_days"] is not None:
            _expand_day_filter(spec["closed_days"])
        _parse_single_span(spec)
        return
    _parse_spans(spec)


def _extract_open_hours_spec(venue_or_hours: Any) -> Any:
    if isinstance(venue_or_hours, dict):
        if "open_hours" in venue_or_hours:
            return venue_or_hours["open_hours"]
        if any(str(k).strip().lower() in _OPEN_HOURS_DICT_KEYS for k in venue_or_hours):
            return venue_or_hours
        return None
    return venue_or_hours


def is_venue_open(
    venue: dict[str, Any] | str | list[Any] | None,
    current_time: str | int,
    day_of_week: str | None = None,
) -> bool:
    """Deterministic open-hours check for a venue (or raw open_hours spec).

    Supports `"24/7"`, `"07:00-22:00"`, overnight spans like `"18:00-02:00"`,
    split shifts (`"08:00-14:00, 17:00-22:00"`), structured `{open, close}` dicts
    (with optional `days` / `closed_days`), and per-day schedules including
    post-midnight spillover from the previous day's overnight shift.
    """
    spec = _extract_open_hours_spec(venue)
    cur_min = _parse_time_to_minutes(current_time, allow_24=False)
    day_idx = _normalize_weekday_idx(day_of_week)

    today_spans = _spans_for_day(spec, day_idx)

    # Check today's spans
    for span in today_spans:
        if span == "always":
            return True
        if span == "closed":
            continue
        open_m, close_m = span
        if open_m < close_m:
            if open_m <= cur_min < close_m:
                return True
        else:
            # Overnight span starting today (e.g. 18:00-02:00):
            # If day_of_week is unknown, the same schedule applies every day.
            if day_idx is None:
                if cur_min >= open_m or cur_min < close_m:
                    return True
            else:
                if cur_min >= open_m:
                    return True

    # If day_of_week is known, check yesterday's overnight spillover (post-midnight tail)
    if day_idx is not None:
        prev_day_idx = (day_idx - 1) % 7
        prev_spans = _spans_for_day(spec, prev_day_idx)
        for span in prev_spans:
            if span == "always":
                return True
            if span == "closed":
                continue
            open_m, close_m = span
            if open_m > close_m and cur_min < close_m:
                return True

    return False


def _format_open_hours_label(spec: Any) -> str:
    if spec is None or spec is True:
        return "24/7"
    if spec is False:
        return "closed"
    if isinstance(spec, str):
        return spec.strip() or "24/7"
    if isinstance(spec, dict):
        if "open" in spec and "close" in spec:
            base = f"{spec['open']}-{spec['close']}"
            if spec.get("days"):
                base += f" ({', '.join(str(d) for d in spec['days'])})"
            return base
        return ", ".join(f"{k}: {_format_open_hours_label(v)}" for k, v in spec.items())
    if isinstance(spec, list):
        return ", ".join(_format_open_hours_label(x) for x in spec)
    return str(spec)


# ---------------------------------------------------------------------------
# Normalization & Backdrop Resolution
# ---------------------------------------------------------------------------


def _normalize_pin(pin: Any) -> dict[str, float] | None:
    if pin is None:
        return None
    if isinstance(pin, dict):
        if not pin:
            return None
        if "x" not in pin or "y" not in pin:
            raise ValueError("pin must contain both 'x' and 'y' coordinates in [0.0, 1.0].")
        raw_x, raw_y = pin["x"], pin["y"]
    elif isinstance(pin, (list, tuple)) and len(pin) == 2:
        raw_x, raw_y = pin[0], pin[1]
    else:
        raise ValueError(f"Invalid pin format: {pin!r} (expected {{'x': 0..1, 'y': 0..1}})")

    if isinstance(raw_x, bool) or isinstance(raw_y, bool):
        raise ValueError("pin coordinates 'x' and 'y' must be numbers, not booleans.")
    try:
        x = float(raw_x)
        y = float(raw_y)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"pin coordinates must be numeric: {pin!r}") from exc

    if not (math.isfinite(x) and math.isfinite(y)):
        raise ValueError(f"pin coordinates must be finite numbers, got x={x}, y={y}")
    if not (0.0 <= x <= 1.0) or not (0.0 <= y <= 1.0):
        raise ValueError(f"pin coordinates must be normalized within [0.0, 1.0], got x={x}, y={y}")
    return {"x": x, "y": y}


def _normalize_rect(rect: Any) -> dict[str, float] | None:
    """Normalize an optional room rectangle `{x, y, w, h}` into clamped `[0.0, 1.0]` bounds."""
    if rect is None:
        return None
    if not isinstance(rect, dict):
        raise ValueError(f"Invalid rect format: {rect!r} (expected {{'x', 'y', 'w', 'h'}})")
    if not rect:
        return None
    raw_x = rect.get("x")
    raw_y = rect.get("y")
    raw_w = rect.get("w") if "w" in rect else rect.get("width")
    raw_h = rect.get("h") if "h" in rect else rect.get("height")
    if raw_x is None or raw_y is None or raw_w is None or raw_h is None:
        raise ValueError("rect must contain 'x', 'y', 'w', and 'h' coordinates.")
    if any(isinstance(v, bool) for v in (raw_x, raw_y, raw_w, raw_h)):
        raise ValueError("rect coordinates must be numbers, not booleans.")
    try:
        x = float(raw_x)
        y = float(raw_y)
        w = float(raw_w)
        h = float(raw_h)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"rect coordinates must be numeric: {rect!r}") from exc
    if not all(math.isfinite(v) for v in (x, y, w, h)):
        raise ValueError(f"rect coordinates must be finite numbers: {rect!r}")
    if w <= 0.0 or h <= 0.0:
        raise ValueError(f"rect 'w' and 'h' must be positive, got w={w}, h={h}")
    x = max(0.0, min(1.0, x))
    y = max(0.0, min(1.0, y))
    w = max(0.0, min(1.0 - x, w))
    h = max(0.0, min(1.0 - y, h))
    return {"x": x, "y": y, "w": w, "h": h}


def _normalize_local_map_image(val: Any) -> str | None:
    if val is None:
        return None
    clean = str(val).strip()
    return clean or None


def _normalize_tags(tags: Any) -> list[str]:
    if tags is None:
        return []
    if isinstance(tags, str):
        raw_list = [t.strip() for t in tags.split(",") if t.strip()]
    elif isinstance(tags, (list, tuple, set)):
        raw_list = [str(t).strip() for t in tags if str(t).strip()]
    else:
        raise ValueError(f"Invalid tags value: {tags!r}")
    seen: set[str] = set()
    out: list[str] = []
    for t in raw_list:
        key = t.lower()
        if key not in seen:
            seen.add(key)
            out.append(t)
    return out


def _normalize_nonneg_int(val: Any, field_name: str) -> int | None:
    if val is None:
        return None
    if isinstance(val, bool):
        raise ValueError(f"{field_name} must be a non-negative integer, not bool.")
    try:
        iv = int(val)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be a non-negative integer, got {val!r}") from exc
    if iv < 0:
        raise ValueError(f"{field_name} must be >= 0, got {iv}")
    return iv


def _normalize_backdrop_field(val: Any) -> str | None:
    if val is None:
        return None
    clean = str(val).strip()
    if not clean:
        return None
    return _slugify(clean)


def _normalize_room(raw: Any, fallback_id: str | None = None) -> dict[str, Any]:
    if isinstance(raw, str):
        rid = _slugify(raw)
        name = raw.replace("-", " ").title() if "-" in raw and " " not in raw else raw.strip()
        return {
            "id": rid,
            "name": name,
            "description": "",
            "backdrop_slug": None,
            "pin": None,
            "rect": None,
            "tags": [],
        }
    if not isinstance(raw, dict):
        raise ValueError(f"Room entry must be a dict or string, got {type(raw).__name__}")

    raw_id = raw.get("id") or fallback_id
    raw_name = raw.get("name")
    if not raw_id and not raw_name:
        raise ValueError("Room entry must specify 'id' or 'name'.")
    rid = _slugify(str(raw_id or raw_name))
    name = str(raw_name).strip() if raw_name else rid.replace("-", " ").title()

    room: dict[str, Any] = {
        "id": rid,
        "name": name,
        "description": str(raw.get("description") or "").strip(),
        "backdrop_slug": _normalize_backdrop_field(raw.get("backdrop_slug")),
        "pin": _normalize_pin(raw.get("pin")),
        "rect": _normalize_rect(raw.get("rect")),
        "tags": _normalize_tags(raw.get("tags")),
    }
    if raw.get("travel_minutes") is not None:
        room["travel_minutes"] = _normalize_nonneg_int(raw.get("travel_minutes"), "room.travel_minutes")
    if "open_hours" in raw and raw.get("open_hours") is not None:
        validate_open_hours(raw["open_hours"])
        room["open_hours"] = raw["open_hours"]

    known = {"id", "name", "description", "backdrop_slug", "pin", "rect", "tags", "travel_minutes", "open_hours"}
    for k, v in raw.items():
        if k not in known:
            room[k] = v
    return room


def _normalize_rooms_collection(raw_rooms: Any) -> list[dict[str, Any]]:
    if raw_rooms is None:
        return []
    items: list[dict[str, Any]] = []
    if isinstance(raw_rooms, dict):
        for k, v in raw_rooms.items():
            if isinstance(v, dict):
                items.append(_normalize_room(v, fallback_id=str(k)))
            elif isinstance(v, str):
                items.append(_normalize_room({"id": str(k), "name": v}))
    elif isinstance(raw_rooms, list):
        for entry in raw_rooms:
            items.append(_normalize_room(entry))
    else:
        raise ValueError(f"rooms must be a list or dict, got {type(raw_rooms).__name__}")

    # Deduplicate by room id (last wins)
    dedup: dict[str, dict[str, Any]] = {}
    for rm in items:
        dedup[rm["id"]] = rm
    return list(dedup.values())


def _normalize_venue(raw: Any, fallback_id: str | None = None) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"Location entry must be a dict, got {type(raw).__name__}")
    raw_id = raw.get("id") or fallback_id
    raw_name = raw.get("name")
    if not raw_id and not raw_name:
        raise ValueError("Location entry must specify 'id' or 'name'.")
    vid = _slugify(str(raw_id or raw_name))
    name = str(raw_name).strip() if raw_name else vid.replace("-", " ").title()

    open_hours = raw.get("open_hours")
    if open_hours is None:
        open_hours = "24/7"
    else:
        validate_open_hours(open_hours)

    venue: dict[str, Any] = {
        "id": vid,
        "name": name,
        "district": str(raw.get("district") or "").strip(),
        "description": str(raw.get("description") or "").strip(),
        "travel_minutes": _normalize_nonneg_int(raw.get("travel_minutes"), "travel_minutes"),
        "open_hours": open_hours,
        "backdrop_slug": _normalize_backdrop_field(raw.get("backdrop_slug")),
        "local_map_image": _normalize_local_map_image(raw.get("local_map_image")),
        "pin": _normalize_pin(raw.get("pin")),
        "tags": _normalize_tags(raw.get("tags")),
        "rooms": _normalize_rooms_collection(raw.get("rooms")),
    }
    known = {
        "id",
        "name",
        "district",
        "description",
        "travel_minutes",
        "open_hours",
        "backdrop_slug",
        "local_map_image",
        "pin",
        "tags",
        "rooms",
    }
    for k, v in raw.items():
        if k not in known:
            venue[k] = v
    return venue


def resolve_backdrop_slug(
    venue: dict[str, Any] | None,
    room: dict[str, Any] | None = None,
) -> str:
    """Resolve backdrop slug: prefer room `backdrop_slug`, fallback to venue `backdrop_slug`, fallback to venue/room slug."""
    if isinstance(room, dict) and room.get("backdrop_slug"):
        return _slugify(str(room["backdrop_slug"]))
    if isinstance(venue, dict) and venue.get("backdrop_slug"):
        return _slugify(str(venue["backdrop_slug"]))

    venue_slug = ""
    if isinstance(venue, dict) and (venue.get("id") or venue.get("name")):
        venue_slug = _slugify(str(venue.get("id") or venue.get("name")))
    room_slug = ""
    if isinstance(room, dict) and (room.get("id") or room.get("name")):
        room_slug = _slugify(str(room.get("id") or room.get("name")))

    if venue_slug and room_slug:
        if room_slug.startswith(f"{venue_slug}-"):
            return room_slug
        return f"{venue_slug}-{room_slug}"
    if venue_slug:
        return venue_slug
    if room_slug:
        return room_slug
    return "scene"


# ---------------------------------------------------------------------------
# Map YAML Load / Save
# ---------------------------------------------------------------------------


def load_world_map(sdir: Path) -> dict[str, Any]:
    """Read and normalize `scenarios/<slug>/sim/map.yaml` if present; never creates files."""
    mpath = sim_map_path(sdir)
    raw = _read_yaml(mpath) if mpath.exists() else {}
    if not isinstance(raw, dict):
        raw = {}

    raw_locs = raw.get("locations") if "locations" in raw else raw.get("venues")
    venues: list[dict[str, Any]] = []
    if isinstance(raw_locs, list):
        for entry in raw_locs:
            venues.append(_normalize_venue(entry))
    elif isinstance(raw_locs, dict):
        for k, v in raw_locs.items():
            venues.append(_normalize_venue(v, fallback_id=str(k)))

    # Deduplicate by venue id (last wins)
    dedup: dict[str, dict[str, Any]] = {}
    for v in venues:
        dedup[v["id"]] = v

    raw_img = raw.get("map_image")
    map_image = str(raw_img).strip() if raw_img is not None and str(raw_img).strip() else None

    default_travel = _normalize_nonneg_int(raw.get("default_travel_minutes"), "default_travel_minutes")
    room_hop = _normalize_nonneg_int(raw.get("room_hop_minutes"), "room_hop_minutes")

    out: dict[str, Any] = {
        "version": int(raw.get("version") or 1),
        "map_image": map_image,
        "default_travel_minutes": DEFAULT_TRAVEL_MINUTES if default_travel is None else default_travel,
        "room_hop_minutes": DEFAULT_ROOM_HOP_MINUTES if room_hop is None else room_hop,
        "locations": list(dedup.values()),
    }
    known = {"version", "map_image", "default_travel_minutes", "room_hop_minutes", "locations", "venues"}
    for k, v in raw.items():
        if k not in known:
            out[k] = v
    return out


def save_world_map(sdir: Path, map_data: dict[str, Any]) -> dict[str, Any]:
    """Persist normalized map data to `scenarios/<slug>/sim/map.yaml`."""
    mpath = sim_map_path(sdir)
    payload: dict[str, Any] = {
        "version": int(map_data.get("version") or 1),
        "map_image": map_data.get("map_image"),
        "default_travel_minutes": (
            DEFAULT_TRAVEL_MINUTES
            if map_data.get("default_travel_minutes") is None
            else int(map_data["default_travel_minutes"])
        ),
        "room_hop_minutes": (
            DEFAULT_ROOM_HOP_MINUTES
            if map_data.get("room_hop_minutes") is None
            else int(map_data["room_hop_minutes"])
        ),
        "locations": [_normalize_venue(v) for v in (map_data.get("locations") or [])],
    }
    known = {"version", "map_image", "default_travel_minutes", "room_hop_minutes", "locations", "venues"}
    for k, v in map_data.items():
        if k not in known:
            payload[k] = v
    mpath.parent.mkdir(parents=True, exist_ok=True)
    serialized = yaml.safe_dump(payload, sort_keys=False, allow_unicode=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".map-", suffix=".yaml.tmp", dir=str(mpath.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(serialized)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, mpath)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return payload


def update_map_pins(
    sdir: Path,
    *,
    venue_pins: dict[str, Any] | None = None,
    venue_id: str | None = None,
    room_pins: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate normalized `[0.0, 1.0]` venue/room pin coordinates and persist atomically to `sim/map.yaml`."""
    _require_map_enabled(sdir)
    map_data = load_world_map(sdir)
    locations: list[dict[str, Any]] = list(map_data.get("locations") or [])
    by_venue_id: dict[str, dict[str, Any]] = {loc["id"]: loc for loc in locations}

    validated_venues: list[tuple[dict[str, Any], dict[str, float]]] = []
    if venue_pins is not None:
        if not isinstance(venue_pins, dict):
            raise ValueError("venue_pins must be a mapping of {venue_id: {x, y}}.")
        for raw_vid, raw_pin in venue_pins.items():
            vid_key = str(raw_vid or "").strip()
            target = by_venue_id.get(vid_key)
            if target is None and vid_key:
                try:
                    target = by_venue_id.get(_slugify(vid_key))
                except ValueError:
                    target = None
            if target is None:
                raise ValueError(f"Unknown venue id in venue_pins: {raw_vid!r}")
            norm_pin = _normalize_pin(raw_pin)
            if norm_pin is None:
                raise ValueError(f"Pin for venue {target['id']!r} must specify numeric 'x' and 'y' in [0.0, 1.0].")
            validated_venues.append(
                (target, {"x": round(norm_pin["x"], 4), "y": round(norm_pin["y"], 4)})
            )

    resolved_venue: dict[str, Any] | None = None
    validated_rooms: list[tuple[dict[str, Any], dict[str, float]]] = []
    if room_pins is not None:
        if not isinstance(room_pins, dict):
            raise ValueError("room_pins must be a mapping of {room_id: {x, y}}.")
        vid_raw = str(venue_id or "").strip()
        if not vid_raw:
            raise ValueError("venue_id is required when updating room_pins.")
        resolved_venue = by_venue_id.get(vid_raw)
        if resolved_venue is None:
            try:
                resolved_venue = by_venue_id.get(_slugify(vid_raw))
            except ValueError:
                resolved_venue = None
        if resolved_venue is None:
            raise ValueError(f"Unknown venue id: {venue_id!r}")
        by_room_id: dict[str, dict[str, Any]] = {
            rm["id"]: rm for rm in (resolved_venue.get("rooms") or [])
        }
        for raw_rid, raw_pin in room_pins.items():
            rid_key = str(raw_rid or "").strip()
            rm_target = by_room_id.get(rid_key)
            if rm_target is None and rid_key:
                try:
                    rm_target = by_room_id.get(_slugify(rid_key))
                except ValueError:
                    rm_target = None
            if rm_target is None:
                raise ValueError(
                    f"Unknown room id {raw_rid!r} in venue {resolved_venue['id']!r}."
                )
            norm_pin = _normalize_pin(raw_pin)
            if norm_pin is None:
                raise ValueError(
                    f"Pin for room {rm_target['id']!r} must specify numeric 'x' and 'y' in [0.0, 1.0]."
                )
            validated_rooms.append(
                (rm_target, {"x": round(norm_pin["x"], 4), "y": round(norm_pin["y"], 4)})
            )

    updated_venues: list[str] = []
    for target, pin_val in validated_venues:
        target["pin"] = pin_val
        updated_venues.append(target["id"])

    updated_rooms: list[str] = []
    for rm_target, pin_val in validated_rooms:
        rm_target["pin"] = pin_val
        updated_rooms.append(rm_target["id"])

    map_data["locations"] = locations
    saved = save_world_map(sdir, map_data)
    return {
        "ok": True,
        "scenario": sdir.name,
        "updated_venues": updated_venues,
        "venue_id": resolved_venue["id"] if resolved_venue else None,
        "updated_rooms": updated_rooms,
        "map": saved,
    }


# ---------------------------------------------------------------------------
# Venue / Room Resolution & Travel Duration Calculation
# ---------------------------------------------------------------------------


def _match_room(venue: dict[str, Any], query: str) -> dict[str, Any] | None:
    q = query.strip()
    if not q:
        return None
    q_low = q.lower()
    try:
        q_slug = _slugify(q)
    except ValueError:
        q_slug = ""
    for rm in venue.get("rooms") or []:
        if rm["id"] == q_slug or rm["name"].lower() == q_low:
            return rm
    return None


def _match_venue(locations: list[dict[str, Any]], query: str) -> dict[str, Any] | None:
    q = query.strip()
    if not q:
        return None
    q_low = q.lower()
    try:
        q_slug = _slugify(q)
    except ValueError:
        q_slug = ""
    for loc in locations:
        if loc["id"] == q_slug or loc["name"].lower() == q_low:
            return loc
    return None


def _split_compound_location(raw: str) -> tuple[str, str] | None:
    for sep in (" — ", " - ", " / ", "/", ":", " > "):
        if sep in raw:
            left, right = raw.split(sep, 1)
            if left.strip() and right.strip():
                return left.strip(), right.strip()
    return None


def _resolve_current_position(
    map_data: dict[str, Any],
    state: dict[str, Any],
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Match `state.yaml` location fields against the world map without trusting stale IDs."""
    locations: list[dict[str, Any]] = map_data.get("locations") or []
    if not locations:
        return None, None

    state_loc = str(state.get("location") or "").strip()
    state_loc_id = str(state.get("location_id") or "").strip()
    state_room = str(state.get("room") or "").strip()
    state_room_id = str(state.get("room_id") or "").strip()

    # Check if state_loc_id matches a venue AND state_loc is consistent with it
    if state_loc_id:
        venue_by_id = _match_venue(locations, state_loc_id)
        if venue_by_id is not None:
            consistent = not state_loc
            if state_loc:
                sl_low = state_loc.lower()
                if (
                    sl_low == venue_by_id["name"].lower()
                    or sl_low == venue_by_id["id"].lower()
                    or sl_low.startswith(venue_by_id["name"].lower() + " ")
                    or sl_low.startswith(venue_by_id["name"].lower() + "—")
                    or sl_low.startswith(venue_by_id["id"].lower() + "/")
                    or _match_room(venue_by_id, state_loc) is not None
                ):
                    consistent = True
                else:
                    split = _split_compound_location(state_loc)
                    if split and _match_venue([venue_by_id], split[0]) is not None:
                        consistent = True
            if consistent:
                room_obj = None
                if state_room_id:
                    room_obj = _match_room(venue_by_id, state_room_id)
                if room_obj is None and state_room:
                    room_obj = _match_room(venue_by_id, state_room)
                if room_obj is None and state_loc:
                    split = _split_compound_location(state_loc)
                    if split:
                        room_obj = _match_room(venue_by_id, split[1])
                return venue_by_id, room_obj

    # Fallback: resolve from state_loc text directly
    if state_loc:
        direct = _match_venue(locations, state_loc)
        if direct is not None:
            room_obj = None
            if state_room_id:
                room_obj = _match_room(direct, state_room_id)
            if room_obj is None and state_room:
                room_obj = _match_room(direct, state_room)
            return direct, room_obj

        split = _split_compound_location(state_loc)
        if split:
            v = _match_venue(locations, split[0])
            if v is not None:
                return v, _match_room(v, split[1])

    return None, None


def _resolve_destination(
    map_data: dict[str, Any],
    destination: str,
    room: str | None,
    current_venue: dict[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    locations: list[dict[str, Any]] = map_data.get("locations") or []
    dest_clean = str(destination or "").strip()
    room_clean = str(room).strip() if room is not None and str(room).strip() else None

    if not dest_clean:
        raise ValueError("Destination must not be empty.")

    # Handle compound shorthand like "apartment/bedroom" or "Apartment — Bedroom"
    if room_clean is None:
        split = _split_compound_location(dest_clean)
        if split:
            v_cand = _match_venue(locations, split[0])
            if v_cand is not None:
                r_cand = _match_room(v_cand, split[1])
                if r_cand is None:
                    avail_rooms = [r["id"] for r in (v_cand.get("rooms") or [])]
                    raise ValueError(
                        f"Room '{split[1]}' not found in venue '{v_cand['id']}'. "
                        f"Available rooms: {', '.join(avail_rooms) if avail_rooms else '(none)'}"
                    )
                return v_cand, r_cand

    # 1. Exact venue match
    venue = _match_venue(locations, dest_clean)
    if venue is not None:
        if room_clean is None:
            return venue, None
        room_obj = _match_room(venue, room_clean)
        if room_obj is None:
            avail_rooms = [r["id"] for r in (venue.get("rooms") or [])]
            raise ValueError(
                f"Room '{room_clean}' not found in venue '{venue['id']}'. "
                f"Available rooms: {', '.join(avail_rooms) if avail_rooms else '(none)'}"
            )
        return venue, room_obj

    # 2. If room wasn't specified, check if destination names a room in the current venue
    if room_clean is None and current_venue is not None:
        cur_rm = _match_room(current_venue, dest_clean)
        if cur_rm is not None:
            return current_venue, cur_rm

    # 3. If room wasn't specified, check if destination uniquely names a room across all venues
    if room_clean is None:
        matches: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for loc in locations:
            rm = _match_room(loc, dest_clean)
            if rm is not None:
                matches.append((loc, rm))
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            choices = ", ".join(f"{v['id']}/{r['id']}" for v, r in matches)
            raise ValueError(
                f"Ambiguous room destination '{dest_clean}' matches multiple venues: {choices}. "
                "Specify both destination venue and room."
            )

    avail = ", ".join(loc["id"] for loc in locations)
    raise ValueError(
        f"Unknown destination '{dest_clean}'. Available locations: {avail or '(none)'}"
    )


def _compute_major_travel_minutes(
    map_data: dict[str, Any],
    origin_venue: dict[str, Any] | None,
    dest_venue: dict[str, Any],
) -> int:
    # 1. Explicit pairwise travel_times on origin or destination
    if origin_venue is not None:
        orig_tt = origin_venue.get("travel_times")
        if isinstance(orig_tt, dict) and dest_venue["id"] in orig_tt:
            return int(_normalize_nonneg_int(orig_tt[dest_venue["id"]], "travel_times") or 0)
        dest_tt = dest_venue.get("travel_times")
        if isinstance(dest_tt, dict) and origin_venue["id"] in dest_tt:
            return int(_normalize_nonneg_int(dest_tt[origin_venue["id"]], "travel_times") or 0)

    # 2. Per-venue travel_minutes
    if dest_venue.get("travel_minutes") is not None:
        return int(dest_venue["travel_minutes"])

    # 3. District-level defaults if configured on map
    dest_dist = str(dest_venue.get("district") or "").strip().lower()
    if (
        origin_venue is not None
        and dest_dist
        and str(origin_venue.get("district") or "").strip().lower() == dest_dist
        and map_data.get("same_district_travel_minutes") is not None
    ):
        return int(_normalize_nonneg_int(map_data["same_district_travel_minutes"], "same_district_travel_minutes") or 0)

    dist_map = map_data.get("district_travel_minutes")
    if isinstance(dist_map, dict) and dest_dist:
        for k, v in dist_map.items():
            if str(k).strip().lower() == dest_dist:
                return int(_normalize_nonneg_int(v, "district_travel_minutes") or 0)

    # 4. Map-level default
    return int(map_data.get("default_travel_minutes", DEFAULT_TRAVEL_MINUTES))


# ---------------------------------------------------------------------------
# MCP Tools
# ---------------------------------------------------------------------------


@mcp.tool()
def upsert_location(
    scenario: str,
    name: str | None = None,
    location_id: str | None = None,
    district: str | None = None,
    description: str | None = None,
    travel_minutes: int | None = None,
    open_hours: str | dict[str, Any] | list[Any] | None = None,
    backdrop_slug: str | None = None,
    local_map_image: str | None = None,
    pin: dict[str, float] | None = None,
    tags: list[str] | None = None,
    rooms: list[dict[str, Any]] | None = None,
    merge_rooms: bool = True,
    map_image: str | None = None,
    default_travel_minutes: int | None = None,
    room_hop_minutes: int | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Create or update a venue/location (and optional nested rooms, pin, open_hours, district, travel_minutes, backdrop_slug, local_map_image, tags, map_image) in `scenarios/<slug>/sim/map.yaml`."""
    sdir = _scenario_dir(scenario, vault_path)
    _require_map_enabled(sdir)

    if not (location_id and str(location_id).strip()) and not (name and str(name).strip()):
        raise ValueError("Must provide 'name' or 'location_id'.")

    loc_id = _slugify(str(location_id or name))
    map_data = load_world_map(sdir)

    if map_image is not None:
        cleaned_img = str(map_image).strip()
        map_data["map_image"] = cleaned_img or None
    if default_travel_minutes is not None:
        map_data["default_travel_minutes"] = _normalize_nonneg_int(
            default_travel_minutes, "default_travel_minutes"
        )
    if room_hop_minutes is not None:
        map_data["room_hop_minutes"] = _normalize_nonneg_int(room_hop_minutes, "room_hop_minutes")

    locations: list[dict[str, Any]] = list(map_data.get("locations") or [])
    existing_idx = next((i for i, loc in enumerate(locations) if loc["id"] == loc_id), None)
    existed = existing_idx is not None

    if existed and existing_idx is not None:
        venue = dict(locations[existing_idx])
        venue["rooms"] = [dict(r) for r in (venue.get("rooms") or [])]
    else:
        venue = {
            "id": loc_id,
            "name": str(name).strip() if name else loc_id.replace("-", " ").title(),
            "district": "",
            "description": "",
            "travel_minutes": None,
            "open_hours": "24/7",
            "backdrop_slug": None,
            "local_map_image": None,
            "pin": None,
            "tags": [],
            "rooms": [],
        }

    if name is not None and str(name).strip():
        venue["name"] = str(name).strip()
    if district is not None:
        venue["district"] = str(district).strip()
    if description is not None:
        venue["description"] = str(description).strip()
    if travel_minutes is not None:
        venue["travel_minutes"] = _normalize_nonneg_int(travel_minutes, "travel_minutes")
    if open_hours is not None:
        validate_open_hours(open_hours)
        venue["open_hours"] = open_hours
    if backdrop_slug is not None:
        venue["backdrop_slug"] = _normalize_backdrop_field(backdrop_slug)
    if local_map_image is not None:
        venue["local_map_image"] = _normalize_local_map_image(local_map_image)
    if pin is not None:
        venue["pin"] = _normalize_pin(pin)
    if tags is not None:
        venue["tags"] = _normalize_tags(tags)

    if rooms is not None:
        if merge_rooms and existed:
            by_id = {r["id"]: dict(r) for r in venue["rooms"]}
            raw_pairs: list[tuple[Any, str | None]] = (
                [(v, str(k)) for k, v in rooms.items()]
                if isinstance(rooms, dict)
                else [(entry, None) for entry in rooms]
            )
            for raw_entry, fallback_rid in raw_pairs:
                norm_room = _normalize_room(raw_entry, fallback_id=fallback_rid)
                rid = norm_room["id"]
                if rid in by_id and isinstance(raw_entry, dict):
                    merged = dict(by_id[rid])
                    for field in ("name", "description", "backdrop_slug", "pin", "rect", "tags", "travel_minutes", "open_hours"):
                        if field in raw_entry:
                            merged[field] = norm_room.get(field)
                    for k, v in raw_entry.items():
                        if k not in ("id", "name", "description", "backdrop_slug", "pin", "rect", "tags", "travel_minutes", "open_hours"):
                            merged[k] = v
                    by_id[rid] = merged
                else:
                    by_id[rid] = norm_room
            venue["rooms"] = list(by_id.values())
        else:
            venue["rooms"] = _normalize_rooms_collection(rooms)

    venue = _normalize_venue(venue)
    if existed and existing_idx is not None:
        locations[existing_idx] = venue
    else:
        locations.append(venue)

    map_data["locations"] = locations
    saved = save_world_map(sdir, map_data)
    saved_venue = next(v for v in saved["locations"] if v["id"] == loc_id)

    return {
        "ok": True,
        "action": "updated" if existed else "created",
        "scenario": sdir.name,
        "map_path": str(sim_map_path(sdir)),
        "map_image": saved.get("map_image"),
        "location": saved_venue,
        "total_locations": len(saved["locations"]),
    }


@mcp.tool()
def get_world_map(
    scenario: str,
    include_open_status: bool = True,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Return normalized world map, current venue/room from `state.yaml`, and open/closed status at current world clock (read-only; never creates `sim/map.yaml`)."""
    sdir = _scenario_dir(scenario, vault_path)
    lifesim_on = is_lifesim_enabled(sdir)
    map_on = is_subtoggle_enabled(sdir, "map")
    mpath = sim_map_path(sdir)
    exists = mpath.exists()

    state = _read_yaml(sdir / "state.yaml")
    cur_date = state.get("date")
    cur_day = state.get("day_of_week")
    cur_time = state.get("time") or "09:00"
    clock = {"date": cur_date, "day_of_week": cur_day, "time": cur_time}

    if not map_on:
        return {
            "ok": True,
            "scenario": sdir.name,
            "enabled": False,
            "lifesim_enabled": lifesim_on,
            "exists": exists,
            "map_path": str(mpath) if exists else None,
            "version": 1,
            "map_image": None,
            "default_travel_minutes": DEFAULT_TRAVEL_MINUTES,
            "room_hop_minutes": DEFAULT_ROOM_HOP_MINUTES,
            "clock": clock,
            "current": {
                "location": state.get("location"),
                "location_id": state.get("location_id"),
                "venue_name": None,
                "room": state.get("room"),
                "room_id": state.get("room_id"),
                "backdrop_slug": None,
                "mapped": False,
            },
            "districts": [],
            "locations": [],
        }

    map_data = load_world_map(sdir)
    cur_venue, cur_room = _resolve_current_position(map_data, state)

    districts: list[str] = []
    seen_districts: set[str] = set()
    annotated_locations: list[dict[str, Any]] = []

    for venue in map_data["locations"]:
        d = venue.get("district") or ""
        if d and d.lower() not in seen_districts:
            seen_districts.add(d.lower())
            districts.append(d)

        v_out = dict(venue)
        is_cur_venue = cur_venue is not None and cur_venue["id"] == venue["id"]
        v_out["is_current"] = is_cur_venue
        v_out["backdrop_slug_resolved"] = resolve_backdrop_slug(venue)

        v_open: bool | None = None
        if include_open_status:
            v_open = is_venue_open(venue, cur_time, cur_day)
            v_out["is_open"] = v_open

        rooms_out: list[dict[str, Any]] = []
        for rm in venue.get("rooms") or []:
            r_out = dict(rm)
            r_out["is_current"] = bool(is_cur_venue and cur_room is not None and cur_room["id"] == rm["id"])
            r_out["backdrop_slug_resolved"] = resolve_backdrop_slug(venue, rm)
            if include_open_status:
                if "open_hours" in rm and rm.get("open_hours") is not None:
                    r_out["is_open"] = is_venue_open(rm, cur_time, cur_day)
                else:
                    r_out["is_open"] = v_open
            rooms_out.append(r_out)
        v_out["rooms"] = rooms_out
        annotated_locations.append(v_out)

    current_info = {
        "location": state.get("location"),
        "location_id": cur_venue["id"] if cur_venue else state.get("location_id"),
        "venue_name": cur_venue["name"] if cur_venue else None,
        "room": cur_room["name"] if cur_room else state.get("room"),
        "room_id": cur_room["id"] if cur_room else state.get("room_id"),
        "backdrop_slug": resolve_backdrop_slug(cur_venue, cur_room) if cur_venue else None,
        "mapped": cur_venue is not None,
    }

    return {
        "ok": True,
        "scenario": sdir.name,
        "enabled": True,
        "lifesim_enabled": lifesim_on,
        "exists": exists,
        "map_path": str(mpath) if exists else None,
        "version": map_data["version"],
        "map_image": map_data["map_image"],
        "default_travel_minutes": map_data["default_travel_minutes"],
        "room_hop_minutes": map_data["room_hop_minutes"],
        "clock": clock,
        "current": current_info,
        "districts": districts,
        "locations": annotated_locations,
    }


@mcp.tool()
def travel_to(
    scenario: str,
    destination: str,
    room: str | None = None,
    force: bool = False,
    minutes_override: int | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Travel deterministically to a venue (major_venue) or hop between rooms within the current venue (room_hop).

    Validates destination/room, enforces open_hours unless `force=True`, advances `state.yaml`
    clock across midnight (rolling over `date` and `day_of_week`), updates location/room fields,
    resolves `backdrop_slug`, and invokes registered travel/time tick hooks.
    """
    sdir = _scenario_dir(scenario, vault_path)
    _require_map_enabled(sdir)

    mpath = sim_map_path(sdir)
    if not mpath.exists():
        raise ValueError(
            f"No world map found for scenario '{sdir.name}' ({mpath}). "
            "Add locations first with upsert_location."
        )

    map_data = load_world_map(sdir)
    if not map_data["locations"]:
        raise ValueError(
            f"World map for scenario '{sdir.name}' has no locations. "
            "Add locations first with upsert_location."
        )

    override_mins = _normalize_nonneg_int(minutes_override, "minutes_override")

    state_path = sdir / "state.yaml"
    state = _read_yaml(state_path)
    prev_location = state.get("location")
    prev_location_id = state.get("location_id")
    prev_room_name = state.get("room")
    prev_room_id = state.get("room_id")

    cur_date = state.get("date")
    cur_day = state.get("day_of_week")
    cur_time = state.get("time") or "09:00"

    prev_venue, prev_room = _resolve_current_position(map_data, state)
    target_venue, target_room = _resolve_destination(map_data, destination, room, prev_venue)

    same_venue = prev_venue is not None and prev_venue["id"] == target_venue["id"]
    transition_type = "room_hop" if same_venue else "major_venue"

    # Check open hours (room-hops within an already-occupied venue only check room-level hours if explicitly set)
    was_open = True
    closed_spec: Any = target_venue.get("open_hours")
    if transition_type == "major_venue":
        if not is_venue_open(target_venue, cur_time, cur_day):
            was_open = False
            closed_spec = target_venue.get("open_hours")
        elif target_room is not None and target_room.get("open_hours") is not None:
            if not is_venue_open(target_room, cur_time, cur_day):
                was_open = False
                closed_spec = target_room.get("open_hours")
    else:
        if target_room is not None and target_room.get("open_hours") is not None:
            if not is_venue_open(target_room, cur_time, cur_day):
                was_open = False
                closed_spec = target_room.get("open_hours")

    if not was_open and not force:
        target_label = (
            f"{target_venue['name']} — {target_room['name']}"
            if target_room
            else target_venue["name"]
        )
        day_clause = f" ({cur_day})" if cur_day else ""
        return {
            "ok": False,
            "status": "closed",
            "closed": True,
            "forced": False,
            "scenario": sdir.name,
            "destination": target_venue["id"],
            "venue_name": target_venue["name"],
            "room": target_room["name"] if target_room else None,
            "room_id": target_room["id"] if target_room else None,
            "open_hours": closed_spec,
            "transition_type": transition_type,
            "minutes_elapsed": 0,
            "current_clock": {
                "date": cur_date,
                "day_of_week": cur_day,
                "time": cur_time,
            },
            "message": (
                f"{target_label} is currently closed at {cur_time}{day_clause}. "
                f"Open hours: {_format_open_hours_label(closed_spec)}. "
                "Pass force=True to travel anyway."
            ),
        }

    # Compute travel duration
    if override_mins is not None:
        minutes_elapsed = override_mins
    elif transition_type == "room_hop":
        if target_room is not None and target_room.get("travel_minutes") is not None:
            minutes_elapsed = int(target_room["travel_minutes"])
        else:
            minutes_elapsed = int(map_data.get("room_hop_minutes", DEFAULT_ROOM_HOP_MINUTES))
    else:
        minutes_elapsed = _compute_major_travel_minutes(map_data, prev_venue, target_venue)

    clock_res = advance_world_clock(cur_date, cur_day, cur_time, minutes_elapsed)

    formatted_location = (
        f"{target_venue['name']} — {target_room['name']}"
        if target_room
        else target_venue["name"]
    )
    backdrop_slug = resolve_backdrop_slug(target_venue, target_room)

    state["location"] = formatted_location
    state["location_id"] = target_venue["id"]
    state["room"] = target_room["name"] if target_room else None
    state["room_id"] = target_room["id"] if target_room else None
    if clock_res["date"] is not None:
        state["date"] = clock_res["date"]
    if clock_res["day_of_week"] is not None:
        state["day_of_week"] = clock_res["day_of_week"]
    state["time"] = clock_res["time"]

    _write_yaml(state_path, state)

    event = {
        "event": "travel",
        "scenario": sdir.name,
        "scenario_dir": str(sdir),
        "vault_path": str(sdir.parent.parent),
        "transition_type": transition_type,
        "minutes_elapsed": minutes_elapsed,
        "days_elapsed": clock_res["days_elapsed"],
        "crossed_midnight": clock_res["crossed_midnight"],
        "from_location": prev_location,
        "from_venue_id": prev_venue["id"] if prev_venue else prev_location_id,
        "from_room_id": prev_room["id"] if prev_room else prev_room_id,
        "to_location": formatted_location,
        "to_venue_id": target_venue["id"],
        "to_venue": target_venue,
        "to_room_id": target_room["id"] if target_room else None,
        "to_room": target_room,
        "backdrop_slug": backdrop_slug,
        "forced": bool(force and not was_open),
        "previous_clock": {
            "date": cur_date,
            "day_of_week": cur_day,
            "time": cur_time,
        },
        "current_clock": {
            "date": state.get("date"),
            "day_of_week": state.get("day_of_week"),
            "time": state.get("time"),
        },
        "state": dict(state),
    }
    hook_results, hook_errors = _dispatch_travel_hooks(event)

    return {
        "ok": True,
        "status": "arrived",
        "closed": not was_open,
        "forced": bool(force and not was_open),
        "scenario": sdir.name,
        "transition_type": transition_type,
        "stays_warm": transition_type == "room_hop",
        "minutes_elapsed": minutes_elapsed,
        "days_elapsed": clock_res["days_elapsed"],
        "crossed_midnight": clock_res["crossed_midnight"],
        "from": {
            "location": prev_location,
            "location_id": prev_venue["id"] if prev_venue else prev_location_id,
            "room": prev_room["name"] if prev_room else prev_room_name,
            "room_id": prev_room["id"] if prev_room else prev_room_id,
        },
        "to": {
            "location": formatted_location,
            "location_id": target_venue["id"],
            "venue_name": target_venue["name"],
            "district": target_venue["district"],
            "room": target_room["name"] if target_room else None,
            "room_id": target_room["id"] if target_room else None,
        },
        "location": formatted_location,
        "location_id": target_venue["id"],
        "room": target_room["name"] if target_room else None,
        "room_id": target_room["id"] if target_room else None,
        "backdrop_slug": backdrop_slug,
        "previous_clock": {
            "date": cur_date,
            "day_of_week": cur_day,
            "time": cur_time,
        },
        "clock": {
            "date": state.get("date"),
            "day_of_week": state.get("day_of_week"),
            "time": state.get("time"),
        },
        "hook_results": hook_results,
        "hook_errors": hook_errors,
    }
