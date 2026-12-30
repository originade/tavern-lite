from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from ..core import (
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
from .world_map import (
    advance_world_clock,
    register_travel_hook,
)

# ---------------------------------------------------------------------------
# Default Coarse Drama-First Needs & Recovery Presets
# ---------------------------------------------------------------------------

DEFAULT_MIN_TICK_MINUTES = 10
DEFAULT_LOW_THRESHOLD = 30
DEFAULT_CRITICAL_THRESHOLD = 15
DEFAULT_MULTIDAY_SKIP_MINUTES = 1440
DEFAULT_MULTIDAY_BASELINE = 75

DEFAULT_NEED_TRACKS: tuple[dict[str, Any], ...] = (
    {
        "id": "energy",
        "label": "Energy",
        "value": 80,
        "low_threshold": 30,
        "critical_threshold": 15,
        "decay_per_hour": 6.0,
        "low_cue": "Fatigue is setting in; focus and stamina are slipping.",
        "critical_cue": "Exhausted—running on fumes, heavy-lidded and dulled.",
    },
    {
        "id": "mood",
        "label": "Mood",
        "value": 75,
        "low_threshold": 30,
        "critical_threshold": 15,
        "decay_per_hour": 2.0,
        "low_cue": "Morale is sagging; patience is thin and small snags grate.",
        "critical_cue": "Spirits are rock-bottom; frayed, irritable, or emotionally drained.",
    },
    {
        "id": "hunger",
        "label": "Hunger",
        "value": 80,
        "low_threshold": 30,
        "critical_threshold": 15,
        "decay_per_hour": 8.0,
        "low_cue": "Stomach is growling; overdue for a real bite to eat.",
        "critical_cue": "Lightheaded and ravenous from skipping meals.",
    },
)

DEFAULT_RECOVERY_ACTIONS: dict[str, dict[str, Any]] = {
    "sleep": {
        "id": "sleep",
        "label": "Sleep",
        "minutes": 480,
        "deltas": {"energy": 75, "mood": 15, "hunger": -15},
    },
    "nap": {
        "id": "nap",
        "label": "Nap",
        "minutes": 60,
        "deltas": {"energy": 30, "mood": 8},
    },
    "eat": {
        "id": "eat",
        "label": "Eat",
        "minutes": 30,
        "deltas": {"hunger": 45, "mood": 6, "energy": 5},
    },
    "meal": {
        "id": "meal",
        "label": "Meal",
        "minutes": 45,
        "deltas": {"hunger": 65, "mood": 10, "energy": 8},
    },
    "snack": {
        "id": "snack",
        "label": "Snack",
        "minutes": 10,
        "deltas": {"hunger": 22, "energy": 4},
    },
    "coffee": {
        "id": "coffee",
        "label": "Coffee",
        "minutes": 15,
        "deltas": {"energy": 20, "mood": 6, "hunger": 5},
    },
    "relax": {
        "id": "relax",
        "label": "Relax",
        "minutes": 45,
        "deltas": {"mood": 30, "energy": 10},
    },
    "shower": {
        "id": "shower",
        "label": "Shower",
        "minutes": 20,
        "deltas": {"mood": 14, "energy": 12},
    },
}

_BUILTIN_TRACK_DEFAULTS: dict[str, dict[str, Any]] = {t["id"]: dict(t) for t in DEFAULT_NEED_TRACKS}
_KNOWN_ROOT_KEYS: frozenset[str] = frozenset(
    {"version", "min_tick_minutes", "tracks", "recovery_actions", "last_tick"}
)
_KNOWN_TRACK_KEYS: frozenset[str] = frozenset(
    {"id", "label", "value", "low_threshold", "critical_threshold", "decay_per_hour", "low_cue", "critical_cue"}
)


# ---------------------------------------------------------------------------
# Path, Clamping & Validation Helpers
# ---------------------------------------------------------------------------


def sim_needs_path(sdir: Path) -> Path:
    return sim_dir(sdir) / "needs.yaml"


def _require_needs_enabled(sdir: Path) -> None:
    if not is_lifesim_enabled(sdir):
        raise ValueError(
            f"Life-Sim is disabled for scenario '{sdir.name}'. "
            f"Enable it first with configure_lifesim(scenario='{sdir.name}', enabled=True)."
        )
    if not is_subtoggle_enabled(sdir, "needs"):
        raise ValueError(
            f"Life-Sim 'needs' sub-toggle is disabled for scenario '{sdir.name}'. "
            f"Enable it with configure_lifesim(scenario='{sdir.name}', needs=True)."
        )


def _round_half_up(value: float) -> int:
    if value >= 0:
        return int(math.floor(value + 0.5))
    return -int(math.floor(abs(value) + 0.5))


def clamp_need(value: int | float) -> int:
    """Clamp a numeric need value strictly to the integer range 0..100."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"Need value must be numeric, got {value!r}")
    if math.isnan(value) or math.isinf(value):
        raise ValueError(f"Need value must be finite, got {value!r}")
    return max(0, min(100, _round_half_up(float(value))))


def _normalize_nonneg_int(val: Any, field_name: str) -> int:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"{field_name} must be a non-negative integer, got {val!r}")
    iv = int(val)
    if iv < 0 or iv != val:
        raise ValueError(f"{field_name} must be a non-negative integer, got {val!r}")
    return iv


def _normalize_decay_rate(val: Any, default: float = 0.0) -> float:
    if val is None:
        return float(default)
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"decay_per_hour must be numeric, got {val!r}")
    fv = float(val)
    if math.isnan(fv) or math.isinf(fv) or fv < 0:
        raise ValueError(f"decay_per_hour must be a non-negative finite number, got {val!r}")
    return round(fv, 4)


def resolve_need_status(
    value: int,
    low_threshold: int = DEFAULT_LOW_THRESHOLD,
    critical_threshold: int = DEFAULT_CRITICAL_THRESHOLD,
) -> str:
    """Resolve a 0..100 need score to `'critical'`, `'low'`, or `'ok'`.

    A track strictly below `critical_threshold` (or at 0 when `low_threshold > 0`) is `'critical'`;
    strictly below `low_threshold` is `'low'`; otherwise `'ok'`.
    """
    val = clamp_need(value)
    low = clamp_need(low_threshold)
    crit = min(low, clamp_need(critical_threshold))
    if val < crit or (val == 0 and low > 0):
        return "critical"
    if val < low:
        return "low"
    return "ok"


def _normalize_track(raw: Any, fallback_id: str | None = None) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"Invalid need track definition: {raw!r}")
    raw_id = raw.get("id") or fallback_id or raw.get("label") or raw.get("name")
    if not raw_id or not str(raw_id).strip():
        raise ValueError(f"Need track is missing 'id' or 'label': {raw!r}")
    tid = _slugify(str(raw_id))
    base = _BUILTIN_TRACK_DEFAULTS.get(tid, {})

    label = str(raw.get("label") or raw.get("name") or base.get("label") or tid.replace("-", " ").title()).strip()
    value = clamp_need(raw["value"]) if raw.get("value") is not None else int(base.get("value", 80))
    low_t = (
        clamp_need(raw["low_threshold"])
        if raw.get("low_threshold") is not None
        else int(base.get("low_threshold", DEFAULT_LOW_THRESHOLD))
    )
    crit_raw = (
        clamp_need(raw["critical_threshold"])
        if raw.get("critical_threshold") is not None
        else int(base.get("critical_threshold", min(low_t, DEFAULT_CRITICAL_THRESHOLD)))
    )
    crit_t = min(low_t, crit_raw)
    decay = _normalize_decay_rate(raw.get("decay_per_hour"), default=float(base.get("decay_per_hour", 4.0)))

    track: dict[str, Any] = {
        "id": tid,
        "label": label,
        "value": value,
        "low_threshold": low_t,
        "critical_threshold": crit_t,
        "decay_per_hour": decay,
    }
    low_cue = raw.get("low_cue") if "low_cue" in raw else base.get("low_cue")
    if low_cue is not None and str(low_cue).strip():
        track["low_cue"] = str(low_cue).strip()
    crit_cue = raw.get("critical_cue") if "critical_cue" in raw else base.get("critical_cue")
    if crit_cue is not None and str(crit_cue).strip():
        track["critical_cue"] = str(crit_cue).strip()

    for k, v in raw.items():
        if k not in _KNOWN_TRACK_KEYS and k not in ("name", "status", "remove"):
            track[k] = v
    return track


def _normalize_recovery_action(action_id: str, raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"Invalid recovery action definition for {action_id!r}: {raw!r}")
    aid = _slugify(str(raw.get("id") or action_id))
    if not aid:
        raise ValueError(f"Invalid recovery action id: {action_id!r}")
    base = DEFAULT_RECOVERY_ACTIONS.get(aid, {})
    label = str(raw.get("label") or base.get("label") or aid.replace("-", " ").title()).strip()
    minutes = _normalize_nonneg_int(
        raw["minutes"] if raw.get("minutes") is not None else base.get("minutes", 30),
        f"recovery_actions.{aid}.minutes",
    )
    raw_deltas = raw.get("deltas") if isinstance(raw.get("deltas"), dict) else base.get("deltas", {})
    deltas: dict[str, int] = {}
    for dk, dv in raw_deltas.items():
        if dv is None:
            continue
        if isinstance(dv, bool) or not isinstance(dv, (int, float)):
            raise ValueError(f"Recovery action '{aid}' delta for '{dk}' must be numeric, got {dv!r}")
        deltas[_slugify(str(dk))] = _round_half_up(float(dv))
    out: dict[str, Any] = {
        "id": aid,
        "label": label,
        "minutes": minutes,
        "deltas": deltas,
    }
    for k, v in raw.items():
        if k not in ("id", "label", "minutes", "deltas", "remove"):
            out[k] = v
    return out


def _enrich_track(track: dict[str, Any]) -> dict[str, Any]:
    out = dict(track)
    out["status"] = resolve_need_status(
        out["value"],
        out["low_threshold"],
        out["critical_threshold"],
    )
    return out


# ---------------------------------------------------------------------------
# Load & Save (Read-Only Guarantee)
# ---------------------------------------------------------------------------


def load_needs(sdir: Path) -> dict[str, Any]:
    """Read and normalize `scenarios/<slug>/sim/needs.yaml` if present; never creates files or directories."""
    npath = sim_needs_path(sdir)
    raw = _read_yaml(npath) if npath.exists() else {}
    if not isinstance(raw, dict):
        raw = {}

    min_tick = DEFAULT_MIN_TICK_MINUTES
    if raw.get("min_tick_minutes") is not None:
        try:
            min_tick = _normalize_nonneg_int(raw["min_tick_minutes"], "min_tick_minutes")
        except ValueError:
            min_tick = DEFAULT_MIN_TICK_MINUTES

    raw_tracks = raw.get("tracks")
    tracks: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    if isinstance(raw_tracks, list) and raw_tracks:
        for item in raw_tracks:
            norm = _normalize_track(item)
            if norm["id"] not in seen_ids:
                seen_ids.add(norm["id"])
                tracks.append(norm)
    elif isinstance(raw_tracks, dict) and raw_tracks:
        for tk, tv in raw_tracks.items():
            if tv is None:
                continue
            item = dict(tv) if isinstance(tv, dict) else {"value": tv}
            norm = _normalize_track(item, fallback_id=str(tk))
            if norm["id"] not in seen_ids:
                seen_ids.add(norm["id"])
                tracks.append(norm)
    else:
        tracks = [_normalize_track(t) for t in DEFAULT_NEED_TRACKS]

    # Merge built-in recovery actions with any scenario custom overrides/additions
    custom_actions_raw = raw.get("recovery_actions") if isinstance(raw.get("recovery_actions"), dict) else {}
    merged_actions: dict[str, dict[str, Any]] = {
        k: _normalize_recovery_action(k, v) for k, v in DEFAULT_RECOVERY_ACTIONS.items()
    }
    custom_actions_clean: dict[str, dict[str, Any]] = {}
    for ak, av in custom_actions_raw.items():
        aid = _slugify(str(ak))
        if av is None or (isinstance(av, dict) and av.get("remove") is True):
            merged_actions.pop(aid, None)
            continue
        norm_act = _normalize_recovery_action(aid, av)
        merged_actions[aid] = norm_act
        custom_actions_clean[aid] = norm_act

    out: dict[str, Any] = {
        "version": int(raw.get("version") or 1),
        "min_tick_minutes": min_tick,
        "tracks": tracks,
        "recovery_actions": merged_actions,
        "_custom_recovery_actions": custom_actions_clean,
    }
    if isinstance(raw.get("last_tick"), dict):
        out["last_tick"] = dict(raw["last_tick"])
    for k, v in raw.items():
        if k not in _KNOWN_ROOT_KEYS:
            out[k] = v
    return out


def save_needs(sdir: Path, needs_data: dict[str, Any]) -> dict[str, Any]:
    """Persist normalized needs state to `scenarios/<slug>/sim/needs.yaml`, preserving extra keys."""
    tracks = [_normalize_track(t) for t in (needs_data.get("tracks") or [])]
    if not tracks:
        raise ValueError("Needs configuration must keep at least one active track.")

    min_tick = _normalize_nonneg_int(
        needs_data.get("min_tick_minutes", DEFAULT_MIN_TICK_MINUTES),
        "min_tick_minutes",
    )

    payload: dict[str, Any] = {
        "version": int(needs_data.get("version") or 1),
        "min_tick_minutes": min_tick,
        "tracks": tracks,
    }
    custom_actions = needs_data.get("_custom_recovery_actions")
    if isinstance(custom_actions, dict) and custom_actions:
        payload["recovery_actions"] = {
            k: {
                "label": v["label"],
                "minutes": v["minutes"],
                "deltas": dict(v["deltas"]),
                **{ek: ev for ek, ev in v.items() if ek not in ("id", "label", "minutes", "deltas")},
            }
            for k, v in custom_actions.items()
        }
    if isinstance(needs_data.get("last_tick"), dict):
        payload["last_tick"] = dict(needs_data["last_tick"])

    for k, v in needs_data.items():
        if k not in _KNOWN_ROOT_KEYS and not str(k).startswith("_"):
            payload[k] = v

    _write_yaml(sim_needs_path(sdir), payload)
    return load_needs(sdir)


# ---------------------------------------------------------------------------
# Low-Need Cue Formatter
# ---------------------------------------------------------------------------


def _format_cues_from_tracks(tracks: list[dict[str, Any]]) -> list[str]:
    cues: list[str] = []
    for t in tracks:
        val = int(t["value"])
        low = int(t["low_threshold"])
        crit = int(t["critical_threshold"])
        status = resolve_need_status(val, low, crit)
        if status == "ok":
            continue
        label = str(t["label"])
        if status == "critical":
            detail = str(t.get("critical_cue") or f"{label} is critically low.")
            cues.append(f"[CRITICAL] {label} ({val}/100): {detail}")
        else:
            detail = str(t.get("low_cue") or f"{label} is running low.")
            cues.append(f"[LOW] {label} ({val}/100): {detail}")
    return cues


def format_low_need_cues(sdir: Path, needs_data: dict[str, Any] | None = None) -> list[str]:
    """Return concise narrative cues ONLY for tracks below `low_threshold`.

    Returns `[]` when all needs are healthy or when `lifesim`/`sim.needs` is disabled.
    Never creates `sim/needs.yaml` on disk.
    """
    if not is_subtoggle_enabled(sdir, "needs"):
        return []
    data = needs_data if needs_data is not None else load_needs(sdir)
    return _format_cues_from_tracks(data["tracks"])


# ---------------------------------------------------------------------------
# Deterministic Time-Block Tick Engine & Shift Helper
# ---------------------------------------------------------------------------


def tick_needs_for_minutes(
    sdir: Path,
    minutes: int | float,
    reason: str = "",
    source: str = "",
    extra_deltas: dict[str, int | float] | None = None,
    *,
    force: bool = False,
    persist: bool = True,
) -> dict[str, Any]:
    """Deterministically apply coarse time-block need decay (plus optional `extra_deltas`).

    - No-ops cleanly with ZERO disk writes when `lifesim` or `sim.needs` is disabled.
    - Skips nagging tiny time increments (`minutes < min_tick_minutes`, default 10m) unless
      `force=True` or `extra_deltas` are supplied.
    - Clamps all resulting values strictly to `0..100`, persists `sim/needs.yaml` when
      `persist=True`, and returns `before`, `after`, `deltas`, and active `low_cues`.
    """
    if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or minutes < 0:
        raise ValueError(f"minutes must be a non-negative number, got {minutes!r}")
    if math.isnan(float(minutes)) or math.isinf(float(minutes)):
        raise ValueError(f"minutes must be finite, got {minutes!r}")

    if not is_subtoggle_enabled(sdir, "needs"):
        return {
            "ok": True,
            "enabled": False,
            "skipped": True,
            "skip_reason": "needs_disabled",
            "minutes": float(minutes),
            "reason": reason,
            "source": source,
            "changed": False,
            "before": {},
            "after": {},
            "deltas": {},
            "low_cues": [],
        }

    data = load_needs(sdir)
    min_block = int(data["min_tick_minutes"])
    norm_extra: dict[str, int] = {}
    if isinstance(extra_deltas, dict):
        for k, v in extra_deltas.items():
            if v is None:
                continue
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise ValueError(f"extra_deltas['{k}'] must be numeric, got {v!r}")
            norm_extra[_slugify(str(k))] = _round_half_up(float(v))

    apply_time_decay = (minutes >= min_block and minutes > 0) or (force and minutes > 0)
    before = {t["id"]: int(t["value"]) for t in data["tracks"]}

    if not apply_time_decay and not norm_extra:
        return {
            "ok": True,
            "enabled": True,
            "skipped": True,
            "skip_reason": "below_min_tick_minutes" if minutes > 0 else "zero_minutes",
            "min_tick_minutes": min_block,
            "minutes": float(minutes),
            "reason": reason,
            "source": source,
            "changed": False,
            "before": before,
            "after": dict(before),
            "deltas": {tid: 0 for tid in before},
            "tracks": [_enrich_track(t) for t in data["tracks"]],
            "low_cues": _format_cues_from_tracks(data["tracks"]),
        }

    hours = float(minutes) / 60.0
    after: dict[str, int] = {}
    applied_deltas: dict[str, int] = {}
    for track in data["tracks"]:
        tid = track["id"]
        old_val = int(track["value"])
        decay_delta = 0
        if apply_time_decay:
            decay_amount = _round_half_up(hours * float(track["decay_per_hour"]))
            decay_delta = -decay_amount
        extra = norm_extra.get(tid, 0)
        new_val = clamp_need(old_val + decay_delta + extra)
        track["value"] = new_val
        after[tid] = new_val
        applied_deltas[tid] = new_val - old_val

    changed = any(d != 0 for d in applied_deltas.values())
    if persist:
        data["last_tick"] = {
            "minutes": int(minutes) if float(minutes).is_integer() else round(float(minutes), 2),
            "reason": str(reason or ""),
            "source": str(source or ""),
            "deltas": applied_deltas,
        }
        data = save_needs(sdir, data)

    enriched = [_enrich_track(t) for t in data["tracks"]]
    return {
        "ok": True,
        "enabled": True,
        "skipped": False,
        "min_tick_minutes": min_block,
        "minutes": int(minutes) if float(minutes).is_integer() else round(float(minutes), 2),
        "reason": reason,
        "source": source,
        "changed": changed,
        "before": before,
        "after": after,
        "deltas": applied_deltas,
        "tracks": enriched,
        "low_cues": _format_cues_from_tracks(data["tracks"]),
        "needs_path": str(sim_needs_path(sdir)) if sim_needs_path(sdir).exists() else None,
    }


def normalize_needs_for_multiday_skip(
    sdir: Path,
    minutes: int | float,
    reason: str = "multiday_skip",
    source: str = "update_world_state",
    *,
    persist: bool = True,
) -> dict[str, Any]:
    """Gently settle needs to a rested/fed off-screen baseline on multi-day skips (>= 24h).

    Avoids starving Energy/Mood/Hunger to 0/0/0 when skipping one or more full days
    between sessions: drained tracks recover up to their default baseline while
    already-healthy tracks stay intact. No-ops with zero writes when disabled.
    """
    if not is_subtoggle_enabled(sdir, "needs"):
        return {
            "ok": True,
            "skipped": True,
            "skip_reason": "needs_disabled",
            "mode": "multiday_baseline",
            "minutes": int(round(float(minutes))),
            "before": {},
            "after": {},
            "deltas": {},
            "low_cues": [],
        }

    default_baselines = {t["id"]: int(t["value"]) for t in DEFAULT_NEED_TRACKS}
    data = load_needs(sdir)
    before: dict[str, int] = {}
    after: dict[str, int] = {}
    deltas: dict[str, int] = {}
    changed = False

    for track in data["tracks"]:
        tid = track["id"]
        old_val = int(track["value"])
        target_floor = default_baselines.get(tid, DEFAULT_MULTIDAY_BASELINE)
        new_val = clamp_need(max(old_val, target_floor))
        before[tid] = old_val
        after[tid] = new_val
        deltas[tid] = new_val - old_val
        if new_val != old_val:
            track["value"] = new_val
            changed = True

    if persist and (changed or sim_needs_path(sdir).exists()):
        data = save_needs(sdir, data)

    return {
        "ok": True,
        "skipped": False,
        "mode": "multiday_baseline",
        "minutes": int(round(float(minutes))),
        "reason": str(reason or "").strip(),
        "source": str(source or "").strip(),
        "before": before,
        "after": after,
        "deltas": deltas,
        "tracks": data["tracks"],
        "low_cues": _format_cues_from_tracks(data["tracks"]),
    }


def tick_needs_for_shift(
    sdir: Path,
    minutes: int | float,
    energy_cost: int | float | None = None,
    mood_delta: int | float | None = None,
    hunger_delta: int | float | None = None,
    extra_deltas: dict[str, int | float] | None = None,
    shift_name: str = "",
    *,
    force: bool = True,
) -> dict[str, Any]:
    """Convenience tick helper for work shifts (`work_shift` in Issue #6).

    Applies standard time-block decay for `minutes` plus optional exertion `energy_cost`
    (subtracted from `energy`), `mood_delta`, `hunger_delta`, and any `extra_deltas`.
    """
    merged: dict[str, int | float] = {}
    if isinstance(extra_deltas, dict):
        for k, v in extra_deltas.items():
            if v is not None:
                merged[_slugify(str(k))] = v
    if energy_cost is not None:
        if isinstance(energy_cost, bool) or not isinstance(energy_cost, (int, float)):
            raise ValueError(f"energy_cost must be numeric, got {energy_cost!r}")
        merged["energy"] = merged.get("energy", 0) - abs(float(energy_cost))
    if mood_delta is not None:
        if isinstance(mood_delta, bool) or not isinstance(mood_delta, (int, float)):
            raise ValueError(f"mood_delta must be numeric, got {mood_delta!r}")
        merged["mood"] = merged.get("mood", 0) + float(mood_delta)
    if hunger_delta is not None:
        if isinstance(hunger_delta, bool) or not isinstance(hunger_delta, (int, float)):
            raise ValueError(f"hunger_delta must be numeric, got {hunger_delta!r}")
        merged["hunger"] = merged.get("hunger", 0) + float(hunger_delta)

    label = f"work_shift:{shift_name.strip()}" if shift_name and shift_name.strip() else "work_shift"
    return tick_needs_for_minutes(
        sdir,
        minutes,
        reason=label,
        source="work_shift",
        extra_deltas=merged or None,
        force=force,
    )


# ---------------------------------------------------------------------------
# Travel Hook Integration
# ---------------------------------------------------------------------------


def _on_travel_tick_needs(event: dict[str, Any]) -> dict[str, Any] | None:
    sdir_raw = event.get("scenario_dir")
    if not sdir_raw:
        return None
    sdir = Path(str(sdir_raw))
    if not is_subtoggle_enabled(sdir, "needs"):
        return None
    minutes = int(event.get("minutes_elapsed") or 0)
    if minutes <= 0:
        return None
    transition_type = str(event.get("transition_type") or "travel")
    to_loc = str(event.get("to_location") or event.get("to_venue_id") or "").strip()
    res = tick_needs_for_minutes(
        sdir,
        minutes,
        reason=f"travel:{to_loc}" if to_loc else "travel",
        source=f"travel:{transition_type}",
    )
    if res.get("skipped"):
        return None
    return {
        "minutes": res["minutes"],
        "before": res["before"],
        "after": res["after"],
        "deltas": res["deltas"],
        "low_cues": res["low_cues"],
    }


def register_needs_travel_hook() -> None:
    """Register the Needs tick callback with `tavern_lite.sim.world_map` (idempotent)."""
    register_travel_hook(_on_travel_tick_needs)


register_needs_travel_hook()


# ---------------------------------------------------------------------------
# MCP Tools
# ---------------------------------------------------------------------------


@mcp.tool()
def get_needs(
    scenario: str,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Return active Life-Sim need tracks, ok/low/critical statuses, concise low-need cues, and recovery actions (read-only; never creates `sim/needs.yaml`)."""
    sdir = _scenario_dir(scenario, vault_path)
    lifesim_on = is_lifesim_enabled(sdir)
    needs_on = is_subtoggle_enabled(sdir, "needs")
    npath = sim_needs_path(sdir)
    exists = npath.exists()

    if not needs_on:
        return {
            "ok": True,
            "scenario": sdir.name,
            "enabled": False,
            "lifesim_enabled": lifesim_on,
            "exists": exists,
            "needs_path": str(npath) if exists else None,
            "min_tick_minutes": DEFAULT_MIN_TICK_MINUTES,
            "tracks": [],
            "tracks_by_id": {},
            "has_low_needs": False,
            "low_cues": [],
            "recovery_actions": [],
        }

    data = load_needs(sdir)
    enriched = [_enrich_track(t) for t in data["tracks"]]
    low_cues = _format_cues_from_tracks(data["tracks"])
    actions_out = [dict(a) for a in data["recovery_actions"].values()]

    return {
        "ok": True,
        "scenario": sdir.name,
        "enabled": True,
        "lifesim_enabled": True,
        "exists": exists,
        "needs_path": str(npath) if exists else None,
        "min_tick_minutes": data["min_tick_minutes"],
        "tracks": enriched,
        "tracks_by_id": {t["id"]: t for t in enriched},
        "has_low_needs": bool(low_cues),
        "low_cues": low_cues,
        "recovery_actions": actions_out,
    }


@mcp.tool()
def adjust_needs(
    scenario: str,
    deltas: dict[str, int | float] | None = None,
    set_values: dict[str, int | float] | None = None,
    configure_tracks: dict[str, Any] | list[dict[str, Any]] | None = None,
    reason: str = "",
    vault_path: str | None = None,
    min_tick_minutes: int | None = None,
    configure_recovery_actions: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Adjust/set Life-Sim need track values or customize track labels, thresholds, decay rates, and custom tracks in `sim/needs.yaml`."""
    sdir = _scenario_dir(scenario, vault_path)
    _require_needs_enabled(sdir)

    data = load_needs(sdir)
    before = {t["id"]: int(t["value"]) for t in data["tracks"]}
    tracks_by_id: dict[str, dict[str, Any]] = {t["id"]: dict(t) for t in data["tracks"]}
    track_order: list[str] = [t["id"] for t in data["tracks"]]

    if min_tick_minutes is not None:
        data["min_tick_minutes"] = _normalize_nonneg_int(min_tick_minutes, "min_tick_minutes")

    if configure_tracks is not None:
        entries: list[tuple[str | None, Any]] = []
        if isinstance(configure_tracks, dict):
            entries = [(str(k), v) for k, v in configure_tracks.items()]
        elif isinstance(configure_tracks, list):
            entries = [(None, item) for item in configure_tracks]
        else:
            raise ValueError("configure_tracks must be a dict or list of track config dicts.")

        for fallback_id, spec in entries:
            if spec is None:
                if fallback_id is not None:
                    rem_id = _slugify(fallback_id)
                    tracks_by_id.pop(rem_id, None)
                    track_order = [tid for tid in track_order if tid != rem_id]
                continue
            if not isinstance(spec, dict):
                raise ValueError(f"Track config must be a dict or None, got {spec!r}")
            raw_tid = spec.get("id") or fallback_id or spec.get("label") or spec.get("name")
            if not raw_tid or not str(raw_tid).strip():
                raise ValueError(f"Track config missing 'id' or 'label': {spec!r}")
            tid = _slugify(str(raw_tid))
            if spec.get("remove") is True:
                tracks_by_id.pop(tid, None)
                track_order = [x for x in track_order if x != tid]
                continue

            if tid in tracks_by_id:
                merged_spec = dict(tracks_by_id[tid])
                merged_spec.update(spec)
                merged_spec["id"] = tid
                tracks_by_id[tid] = _normalize_track(merged_spec, fallback_id=tid)
            else:
                norm_new = _normalize_track(spec, fallback_id=tid)
                tracks_by_id[norm_new["id"]] = norm_new
                track_order.append(norm_new["id"])

        if not track_order:
            raise ValueError("Cannot remove all need tracks; at least one track must remain.")

    if isinstance(configure_recovery_actions, dict):
        custom_map = dict(data.get("_custom_recovery_actions") or {})
        for ak, av in configure_recovery_actions.items():
            aid = _slugify(str(ak))
            if av is None or (isinstance(av, dict) and av.get("remove") is True):
                custom_map.pop(aid, None)
            else:
                custom_map[aid] = _normalize_recovery_action(aid, av)
        data["_custom_recovery_actions"] = custom_map

    if set_values is not None:
        if not isinstance(set_values, dict):
            raise ValueError("set_values must be a dict mapping track id to numeric value.")
        for k, v in set_values.items():
            tid = _slugify(str(k))
            if tid not in tracks_by_id:
                raise ValueError(
                    f"Unknown need track {k!r}. Active tracks: {', '.join(track_order)}"
                )
            tracks_by_id[tid]["value"] = clamp_need(v)

    if deltas is not None:
        if not isinstance(deltas, dict):
            raise ValueError("deltas must be a dict mapping track id to numeric delta.")
        for k, dv in deltas.items():
            tid = _slugify(str(k))
            if tid not in tracks_by_id:
                raise ValueError(
                    f"Unknown need track {k!r}. Active tracks: {', '.join(track_order)}"
                )
            if isinstance(dv, bool) or not isinstance(dv, (int, float)):
                raise ValueError(f"Delta for track {k!r} must be numeric, got {dv!r}")
            tracks_by_id[tid]["value"] = clamp_need(tracks_by_id[tid]["value"] + float(dv))

    data["tracks"] = [tracks_by_id[tid] for tid in track_order if tid in tracks_by_id]
    after = {t["id"]: int(t["value"]) for t in data["tracks"]}
    applied_deltas = {
        tid: after[tid] - before.get(tid, after[tid])
        for tid in after
    }
    data["last_tick"] = {
        "minutes": 0,
        "reason": str(reason or "manual_adjust"),
        "source": "adjust_needs",
        "deltas": applied_deltas,
    }
    saved = save_needs(sdir, data)
    enriched = [_enrich_track(t) for t in saved["tracks"]]
    low_cues = _format_cues_from_tracks(saved["tracks"])

    return {
        "ok": True,
        "scenario": sdir.name,
        "reason": str(reason or ""),
        "before": before,
        "after": after,
        "deltas": applied_deltas,
        "min_tick_minutes": saved["min_tick_minutes"],
        "tracks": enriched,
        "tracks_by_id": {t["id"]: t for t in enriched},
        "has_low_needs": bool(low_cues),
        "low_cues": low_cues,
        "needs_path": str(sim_needs_path(sdir)),
    }


@mcp.tool()
def perform_recovery_action(
    scenario: str,
    action: str,
    minutes_override: int | None = None,
    custom_deltas: dict[str, int | float] | None = None,
    vault_path: str | None = None,
    advance_clock: bool = True,
) -> dict[str, Any]:
    """Run a recovery action (`sleep`, `nap`, `eat`, `meal`, `snack`, `coffee`, `relax`, `shower`, or custom) to restore needs and cleanly advance the world clock."""
    sdir = _scenario_dir(scenario, vault_path)
    _require_needs_enabled(sdir)

    clean_action = _slugify(str(action or ""))
    if not clean_action:
        raise ValueError("action must be non-empty.")

    data = load_needs(sdir)
    actions = data["recovery_actions"]
    if clean_action not in actions:
        raise ValueError(
            f"Unknown recovery action {action!r}. Available actions: {', '.join(sorted(actions.keys()))}"
        )

    spec = actions[clean_action]
    if minutes_override is not None:
        minutes = _normalize_nonneg_int(minutes_override, "minutes_override")
    else:
        minutes = int(spec["minutes"])

    merged_deltas: dict[str, int] = dict(spec.get("deltas") or {})
    if custom_deltas is not None:
        if not isinstance(custom_deltas, dict):
            raise ValueError("custom_deltas must be a dict mapping track id to numeric delta.")
        for k, dv in custom_deltas.items():
            if dv is None:
                continue
            if isinstance(dv, bool) or not isinstance(dv, (int, float)):
                raise ValueError(f"custom_deltas['{k}'] must be numeric, got {dv!r}")
            merged_deltas[_slugify(str(k))] = _round_half_up(float(dv))

    before = {t["id"]: int(t["value"]) for t in data["tracks"]}
    after: dict[str, int] = {}
    applied_deltas: dict[str, int] = {}
    for track in data["tracks"]:
        tid = track["id"]
        old_val = int(track["value"])
        dv = merged_deltas.get(tid, 0)
        new_val = clamp_need(old_val + dv)
        track["value"] = new_val
        after[tid] = new_val
        applied_deltas[tid] = new_val - old_val

    data["last_tick"] = {
        "minutes": minutes,
        "reason": f"recovery:{clean_action}",
        "source": "recovery_action",
        "deltas": applied_deltas,
    }
    saved = save_needs(sdir, data)

    # Optionally advance world clock cleanly via advance_world_clock (rolling over midnight)
    state_path = sdir / "state.yaml"
    state = _read_yaml(state_path)
    prev_clock = {
        "date": state.get("date"),
        "day_of_week": state.get("day_of_week"),
        "time": state.get("time") or "09:00",
    }
    days_elapsed = 0
    crossed_midnight = False
    if advance_clock and minutes > 0:
        clock_res = advance_world_clock(
            prev_clock["date"],
            prev_clock["day_of_week"],
            prev_clock["time"],
            minutes,
        )
        if clock_res["date"] is not None:
            state["date"] = clock_res["date"]
        if clock_res["day_of_week"] is not None:
            state["day_of_week"] = clock_res["day_of_week"]
        state["time"] = clock_res["time"]
        days_elapsed = int(clock_res["days_elapsed"])
        crossed_midnight = bool(clock_res["crossed_midnight"])
        _write_yaml(state_path, state)

    cur_clock = {
        "date": state.get("date"),
        "day_of_week": state.get("day_of_week"),
        "time": state.get("time") or prev_clock["time"],
    }

    enriched = [_enrich_track(t) for t in saved["tracks"]]
    low_cues = _format_cues_from_tracks(saved["tracks"])

    return {
        "ok": True,
        "scenario": sdir.name,
        "action": clean_action,
        "action_label": spec["label"],
        "minutes_elapsed": minutes if advance_clock else 0,
        "days_elapsed": days_elapsed,
        "crossed_midnight": crossed_midnight,
        "previous_clock": prev_clock,
        "clock": cur_clock,
        "before": before,
        "after": after,
        "deltas": applied_deltas,
        "tracks": enriched,
        "tracks_by_id": {t["id"]: t for t in enriched},
        "has_low_needs": bool(low_cues),
        "low_cues": low_cues,
        "needs_path": str(sim_needs_path(sdir)),
    }
