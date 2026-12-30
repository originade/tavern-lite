from __future__ import annotations

import re
from datetime import date as date_cls, datetime
from typing import Any

from .core import (
    _active_session_path,
    _parse_session_turns,
    _read_yaml,
    _scenario_dir,
    _slugify,
    _sync_fts_index,
    _vault,
    _write_yaml,
    mcp,
)

def _parse_world_date(raw: Any) -> date_cls | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date_cls):
        return raw
    text = str(raw).strip()
    if len(text) < 10:
        return None
    try:
        return date_cls.fromisoformat(text[:10])
    except ValueError:
        return None


def _parse_world_time_minutes(raw: Any) -> int | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if 0 <= raw <= 1439 else None
    text = str(raw).strip()
    if not text:
        return None
    m12 = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?(?::\d{2})?\s*([AaPp][Mm])", text)
    if m12:
        hour = int(m12.group(1))
        minute = int(m12.group(2) or 0)
        ampm = m12.group(3).lower()
        if not (1 <= hour <= 12) or not (0 <= minute <= 59):
            return None
        if ampm == "am":
            hour = 0 if hour == 12 else hour
        else:
            hour = 12 if hour == 12 else hour + 12
        return hour * 60 + minute
    m24 = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", text)
    if m24:
        hour = int(m24.group(1))
        minute = int(m24.group(2))
        sec = int(m24.group(3) or 0)
        if not (0 <= sec <= 59):
            return None
        if hour == 24 and minute == 0 and sec == 0:
            return 0
        if not (0 <= hour <= 23) or not (0 <= minute <= 59):
            return None
        return hour * 60 + minute
    return None


@mcp.tool()
def get_world_state(scenario: str, vault_path: str | None = None) -> dict[str, Any]:
    """Read the scenario's living-world state (date, day, time, weather, location, present cast, clocks, calendar)."""
    sdir = _scenario_dir(scenario, vault_path)
    return _read_yaml(sdir / "state.yaml")


@mcp.tool()
def update_world_state(
    scenario: str,
    date: str | None = None,
    day_of_week: str | None = None,
    time: str | None = None,
    weather: str | None = None,
    location: str | None = None,
    present_cast: list[str] | None = None,
    chaos_factor: int | None = None,
    tick_clock: dict[str, Any] | None = None,
    remove_clock: str | None = None,
    add_upcoming_event: str | None = None,
    remove_upcoming_event: str | None = None,
    set_scene_anchor: list[str] | None = None,
    add_scene_anchor: str | None = None,
    remove_scene_anchor: str | None = None,
    clear_scene_anchor: bool = False,
    scene_start_turn: int | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """
    Update living-world state fields (including mid-scene scene_anchor facts).
    tick_clock example: {"name": "Maya's Big Pitch", "delta": 1, "segments": 4}
    """
    sdir = _scenario_dir(scenario, vault_path)
    state = _read_yaml(sdir / "state.yaml")

    old_date_dt = _parse_world_date(state.get("date"))
    old_time_min = _parse_world_time_minutes(state.get("time"))
    old_present = [_slugify(str(c)) for c in (state.get("present_cast") or []) if str(c).strip()]

    for key, val in [
        ("date", date),
        ("day_of_week", day_of_week),
        ("time", time),
        ("weather", weather),
        ("location", location),
        ("present_cast", present_cast),
    ]:
        if val is not None:
            state[key] = val

    if present_cast is not None:
        new_present = [_slugify(str(c)) for c in present_cast if str(c).strip()]
        scene_start = max(1, int(state.get("scene_start_turn") or 1))
        cur_turn = scene_start
        spath = _active_session_path(sdir)
        if spath and spath.exists():
            _, turns = _parse_session_turns(spath.read_text(encoding="utf-8"))
            if turns:
                cur_turn = max(scene_start, len(turns) + 1)
        phases = list(state.get("scene_cast_phases") or [])
        if not phases and old_present:
            phases.append({"start_turn": scene_start, "present_cast": old_present})
        if not phases or phases[-1].get("present_cast") != new_present:
            if phases and int(phases[-1].get("start_turn") or 0) == cur_turn:
                phases[-1]["present_cast"] = new_present
            else:
                phases.append({"start_turn": cur_turn, "present_cast": new_present})
        state["scene_cast_phases"] = phases

    if chaos_factor is not None:
        state["chaos_factor"] = max(1, min(9, int(chaos_factor)))

    if tick_clock and tick_clock.get("name"):
        clocks = state.setdefault("clocks", [])
        cname = str(tick_clock["name"])
        delta = int(tick_clock.get("delta", 1))
        segments = max(2, int(tick_clock.get("segments", 4)))
        existing = next((c for c in clocks if c.get("name", "").lower() == cname.lower()), None)
        if existing:
            if "segments" in tick_clock and tick_clock["segments"] is not None:
                existing["segments"] = max(2, int(tick_clock["segments"]))
            existing["filled"] = max(0, min(existing["segments"], int(existing.get("filled", 0)) + delta))
        else:
            clocks.append({"name": cname, "filled": max(0, min(segments, delta)), "segments": segments})

    if remove_clock:
        clocks = state.get("clocks", [])
        state["clocks"] = [c for c in clocks if str(c.get("name", "")).lower() != remove_clock.lower()]

    if add_upcoming_event:
        events = state.setdefault("upcoming_events", [])
        if add_upcoming_event not in events:
            events.append(add_upcoming_event)

    if remove_upcoming_event:
        events = state.get("upcoming_events", [])
        state["upcoming_events"] = [e for e in events if remove_upcoming_event.lower() not in str(e).lower()]

    if clear_scene_anchor:
        state["scene_anchor"] = []
    if set_scene_anchor is not None:
        state["scene_anchor"] = [str(x).strip() for x in set_scene_anchor if str(x).strip()]
    if add_scene_anchor and add_scene_anchor.strip():
        anchors = list(state.get("scene_anchor") or [])
        item = add_scene_anchor.strip()
        if item not in anchors:
            anchors.append(item)
        state["scene_anchor"] = anchors
    if remove_scene_anchor and remove_scene_anchor.strip():
        needle = remove_scene_anchor.strip().lower()
        state["scene_anchor"] = [a for a in (state.get("scene_anchor") or []) if needle not in str(a).lower()]
    if scene_start_turn is not None:
        state["scene_start_turn"] = max(1, int(scene_start_turn))

    _write_yaml(sdir / "state.yaml", state)

    new_date_dt = _parse_world_date(state.get("date"))
    new_time_min = _parse_world_time_minutes(state.get("time"))
    date_advanced = (
        date is not None
        and new_date_dt is not None
        and (old_date_dt is None or new_date_dt > old_date_dt)
    )

    elapsed_minutes = 0
    if date is not None or time is not None:
        if old_date_dt is not None and new_date_dt is not None:
            day_diff = (new_date_dt - old_date_dt).days
            if day_diff > 0:
                if old_time_min is not None and new_time_min is not None:
                    elapsed_minutes = max(0, day_diff * 1440 + (new_time_min - old_time_min))
                else:
                    elapsed_minutes = day_diff * 1440
            elif day_diff == 0 and time is not None and old_time_min is not None and new_time_min is not None:
                if new_time_min > old_time_min:
                    elapsed_minutes = new_time_min - old_time_min
        elif time is not None and old_time_min is not None and new_time_min is not None:
            if new_time_min > old_time_min:
                elapsed_minutes = new_time_min - old_time_min

    extra_out: dict[str, Any] = {}
    if date_advanced or elapsed_minutes > 0:
        # Lazy import inside the clock/date-advance branch so TAVERN_HOOK_FAST_IMPORT=1
        # stays isolated and non-lifesim scenarios incur zero overhead or mutations.
        from .sim.config import is_lifesim_enabled, is_subtoggle_enabled

        if date_advanced and new_date_dt is not None and is_lifesim_enabled(sdir):
            from .sim.relationships import evaluate_neglect_drift

            drift = evaluate_neglect_drift(sdir, new_date_dt.isoformat())
            if drift.get("decayed"):
                extra_out["relationship_drift"] = drift["decayed"]

        if date_advanced and new_date_dt is not None and is_subtoggle_enabled(sdir, "economy"):
            from .sim.economy import evaluate_overdue_bills

            econ_eval = evaluate_overdue_bills(sdir, new_date_dt.isoformat())
            if econ_eval.get("overdue_bills") or econ_eval.get("due_bills") or econ_eval.get("clocks_ticked"):
                if econ_eval.get("clocks_ticked"):
                    state = _read_yaml(sdir / "state.yaml")
                extra_out["economy_bills"] = {
                    "current_date": econ_eval["current_date"],
                    "due_bills": econ_eval["due_bills"],
                    "overdue_bills": econ_eval["overdue_bills"],
                    "clocks_ticked": econ_eval["clocks_ticked"],
                }

        if elapsed_minutes > 0 and is_subtoggle_enabled(sdir, "needs"):
            from .sim.needs import (
                DEFAULT_MULTIDAY_SKIP_MINUTES,
                normalize_needs_for_multiday_skip,
                tick_needs_for_minutes,
            )

            if elapsed_minutes >= DEFAULT_MULTIDAY_SKIP_MINUTES:
                tick_res = normalize_needs_for_multiday_skip(
                    sdir,
                    elapsed_minutes,
                    reason="multiday_world_clock_skip",
                    source="update_world_state",
                )
            else:
                tick_res = tick_needs_for_minutes(
                    sdir,
                    elapsed_minutes,
                    reason="world_clock_advance",
                    source="update_world_state",
                )
            if not tick_res.get("skipped"):
                tick_out = {
                    "minutes": tick_res["minutes"],
                    "before": tick_res["before"],
                    "after": tick_res["after"],
                    "deltas": tick_res["deltas"],
                    "low_cues": tick_res["low_cues"],
                }
                if tick_res.get("mode"):
                    tick_out["mode"] = tick_res["mode"]
                extra_out["needs_tick"] = tick_out

    if extra_out:
        out = dict(state)
        out.update(extra_out)
        return out

    return state


@mcp.tool()
def get_authors_note(scenario: str, vault_path: str | None = None) -> dict[str, Any]:
    """Read the scenario's SillyTavern-style Author's Note."""
    sdir = _scenario_dir(scenario, vault_path)
    p = sdir / "authors-note.md"
    return {"scenario": sdir.name, "content": p.read_text(encoding="utf-8") if p.exists() else ""}


@mcp.tool()
def set_authors_note(scenario: str, content: str, vault_path: str | None = None) -> dict[str, Any]:
    """Replace the scenario's SillyTavern-style Author's Note (injected at the bottom of every /turn prompt)."""
    sdir = _scenario_dir(scenario, vault_path)
    p = sdir / "authors-note.md"
    p.write_text(content.strip() + "\n", encoding="utf-8")
    return {"scenario": sdir.name, "path": str(p), "status": "saved"}


# ---------------------------------------------------------------------------
