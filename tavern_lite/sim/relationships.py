from __future__ import annotations

import re
from datetime import date as date_cls, datetime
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
from .config import load_lifesim_config

# ---------------------------------------------------------------------------
# Relationship Tier Definitions (0..100 inclusive)
# ---------------------------------------------------------------------------

FRIENDSHIP_TIERS: tuple[tuple[int, int, str], ...] = (
    (0, 19, "Stranger"),
    (20, 39, "Acquaintance"),
    (40, 59, "Friendly"),
    (60, 79, "Close Friend"),
    (80, 100, "Confidant"),
)

ROMANCE_TIERS: tuple[tuple[int, int, str], ...] = (
    (0, 19, "Platonic"),
    (20, 39, "Spark"),
    (40, 59, "Flirtatious"),
    (60, 79, "Intimate"),
    (80, 100, "Devoted"),
)

DEFAULT_NEGLECT_THRESHOLD_DAYS = 14
DEFAULT_NEGLECT_STEP = 2
DEFAULT_NEGLECT_INTERVAL_DAYS = 7

_ISO_DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")


def clamp_meter(value: int | float) -> int:
    """Clamp a numeric relationship meter strictly to the integer range 0..100."""
    if isinstance(value, bool):
        raise ValueError("Relationship meter must be numeric, not boolean.")
    return max(0, min(100, int(round(float(value)))))


def _parse_optional_meter(raw: Any) -> int | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        return clamp_meter(raw)
    except (TypeError, ValueError):
        return None


def parse_iso_date(raw: Any) -> date_cls | None:
    """Parse an ISO calendar date (`YYYY-MM-DD`, `date`, or `datetime`) safely."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date_cls):
        return raw
    text = str(raw).strip()
    if not text:
        return None
    m = _ISO_DATE_RE.match(text)
    if not m:
        return None
    try:
        return date_cls.fromisoformat(m.group(1))
    except ValueError:
        return None


def format_iso_date(raw: Any) -> str | None:
    """Normalize a date value into an explicit `YYYY-MM-DD` string, or None."""
    parsed = parse_iso_date(raw)
    return parsed.isoformat() if parsed is not None else None


def resolve_friendship_tier(score: int | float | None) -> str | None:
    """Resolve a 0..100 friendship score into its deterministic named tier."""
    val = _parse_optional_meter(score)
    if val is None:
        return None
    for lo, hi, label in FRIENDSHIP_TIERS:
        if lo <= val <= hi:
            return label
    return FRIENDSHIP_TIERS[-1][2]


def resolve_romance_tier(score: int | float | None) -> str | None:
    """Resolve a 0..100 romance score into its deterministic named tier."""
    val = _parse_optional_meter(score)
    if val is None:
        return None
    for lo, hi, label in ROMANCE_TIERS:
        if lo <= val <= hi:
            return label
    return ROMANCE_TIERS[-1][2]


def get_relationship_summary(frontmatter: dict[str, Any] | None) -> dict[str, Any]:
    """Extract normalized dual relationship meters, named tiers, and decay metadata from cast frontmatter."""
    fm = frontmatter if isinstance(frontmatter, dict) else {}
    friendship = _parse_optional_meter(fm.get("friendship"))
    romance = _parse_optional_meter(fm.get("romance"))
    return {
        "friendship": friendship,
        "romance": romance,
        "friendship_tier": resolve_friendship_tier(friendship),
        "romance_tier": resolve_romance_tier(romance),
        "last_contact_date": format_iso_date(fm.get("last_contact_date")),
        "decay_exempt": bool(fm.get("decay_exempt", False)),
    }


def load_relationship_config(sdir: Path) -> dict[str, Any]:
    """Read optional `relationships:` tuning from `sim/config.yaml` without creating files."""
    cfg = load_lifesim_config(sdir)
    raw_rel = cfg.get("relationships") if isinstance(cfg.get("relationships"), dict) else {}

    enabled = True if raw_rel.get("enabled") is None else bool(raw_rel.get("enabled"))

    def _pos_int(val: Any, default: int, minimum: int = 1) -> int:
        if val is None or isinstance(val, bool):
            return default
        try:
            return max(minimum, int(val))
        except (TypeError, ValueError):
            return default

    threshold_days = _pos_int(raw_rel.get("threshold_days"), DEFAULT_NEGLECT_THRESHOLD_DAYS, minimum=1)
    step = _pos_int(raw_rel.get("step"), DEFAULT_NEGLECT_STEP, minimum=0)
    interval_days = _pos_int(raw_rel.get("interval_days"), DEFAULT_NEGLECT_INTERVAL_DAYS, minimum=1)
    floor_friendship = _parse_optional_meter(raw_rel.get("floor_friendship"))
    floor_romance = _parse_optional_meter(raw_rel.get("floor_romance"))

    return {
        "enabled": enabled,
        "threshold_days": threshold_days,
        "step": step,
        "interval_days": interval_days,
        "floor_friendship": 0 if floor_friendship is None else floor_friendship,
        "floor_romance": 0 if floor_romance is None else floor_romance,
    }


def _resolve_cast_path(sdir: Path, character: str) -> Path:
    cast_dir = sdir / "cast"
    if not cast_dir.exists():
        raise ValueError(f"Cast directory not found for scenario {sdir.name!r}")

    clean_name = str(character or "").strip()
    if not clean_name:
        raise ValueError("character must be non-empty.")

    clean_slug = _slugify(clean_name.replace(".md", ""))
    direct = cast_dir / f"{clean_slug}.md"
    if direct.exists():
        return direct

    needle_low = clean_name.lower()
    for p in sorted(cast_dir.glob("*.md")):
        if p.stem.lower() == needle_low:
            return p
        fm, _ = _split_frontmatter(p.read_text(encoding="utf-8"))
        name_val = str(fm.get("name") or fm.get("title") or "").strip()
        if name_val and (name_val.lower() == needle_low or _slugify(name_val) == clean_slug):
            return p
        for alias in fm.get("aliases") or []:
            a_str = str(alias or "").strip()
            if a_str and (a_str.lower() == needle_low or _slugify(a_str) == clean_slug):
                return p

    raise ValueError(f"Character not found in cast/: {character!r} (scenario: {sdir.name})")


def _inactive_ticks(days_inactive: int, threshold_days: int, interval_days: int) -> int:
    if days_inactive < threshold_days:
        return 0
    return 1 + ((days_inactive - threshold_days) // max(1, interval_days))


def evaluate_neglect_drift(
    sdir: Path,
    current_date: str | date_cls,
    threshold_days: int | None = None,
    step: int | None = None,
    interval_days: int | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Deterministically evaluate and apply gentle neglect drift across NPC cast cards.

    - Only fades NPCs whose `days_inactive >= threshold_days` (default 14 days since
      `last_contact_date`, configurable via `sim/config.yaml` under `relationships:`).
    - Applies `step` (default 2) at the threshold day and every `interval_days` (default 7)
      thereafter, using `last_decay_date` to guarantee path-independent, non-duplicating drift.
    - Skips PCs (`type: pc`), `decay_exempt: true`, and cards missing meters or `last_contact_date`.
    - Preserves cast body text and `## GM Secrets` untouched.
    """
    cur_dt = parse_iso_date(current_date)
    if cur_dt is None:
        return {
            "scenario": sdir.name,
            "current_date": None,
            "evaluated": 0,
            "skipped": 0,
            "decayed": [],
            "error": f"Invalid current_date: {current_date!r}",
        }

    cur_str = cur_dt.isoformat()
    rel_cfg = load_relationship_config(sdir)
    if not rel_cfg["enabled"] and threshold_days is None and step is None and interval_days is None:
        return {
            "scenario": sdir.name,
            "current_date": cur_str,
            "disabled": True,
            "evaluated": 0,
            "skipped": 0,
            "decayed": [],
        }

    eff_threshold = max(1, int(threshold_days)) if threshold_days is not None else int(rel_cfg["threshold_days"])
    eff_step = max(0, int(step)) if step is not None else int(rel_cfg["step"])
    eff_interval = max(1, int(interval_days)) if interval_days is not None else int(rel_cfg["interval_days"])
    floor_f = int(rel_cfg["floor_friendship"])
    floor_r = int(rel_cfg["floor_romance"])

    cast_dir = sdir / "cast"
    if not cast_dir.exists() or eff_step == 0:
        return {
            "scenario": sdir.name,
            "current_date": cur_str,
            "threshold_days": eff_threshold,
            "step": eff_step,
            "interval_days": eff_interval,
            "evaluated": 0,
            "skipped": 0,
            "decayed": [],
        }

    evaluated = 0
    skipped = 0
    decayed: list[dict[str, Any]] = []

    for p in sorted(cast_dir.glob("*.md")):
        raw = p.read_text(encoding="utf-8")
        fm, body = _split_frontmatter(raw)

        if str(fm.get("type", "npc")).strip().lower() == "pc":
            skipped += 1
            continue
        if bool(fm.get("decay_exempt", False)):
            skipped += 1
            continue

        old_f = _parse_optional_meter(fm.get("friendship"))
        old_r = _parse_optional_meter(fm.get("romance"))
        if old_f is None and old_r is None:
            skipped += 1
            continue

        last_contact_dt = parse_iso_date(fm.get("last_contact_date"))
        if last_contact_dt is None:
            skipped += 1
            continue

        evaluated += 1
        days_inactive = (cur_dt - last_contact_dt).days
        total_ticks = _inactive_ticks(days_inactive, eff_threshold, eff_interval)
        if total_ticks <= 0:
            continue

        last_decay_dt = parse_iso_date(fm.get("last_decay_date"))
        if last_decay_dt is not None:
            if last_decay_dt >= cur_dt:
                continue
            prev_days = (last_decay_dt - last_contact_dt).days
            prev_ticks = _inactive_ticks(prev_days, eff_threshold, eff_interval)
        else:
            prev_ticks = 0

        new_ticks = total_ticks - prev_ticks
        if new_ticks <= 0:
            continue

        delta = new_ticks * eff_step
        new_f = max(floor_f, old_f - delta) if old_f is not None else None
        new_r = max(floor_r, old_r - delta) if old_r is not None else None

        changed = (new_f != old_f) or (new_r != old_r)
        if not changed:
            continue

        if new_f is not None:
            fm["friendship"] = new_f
        if new_r is not None:
            fm["romance"] = new_r
        fm["last_contact_date"] = last_contact_dt.isoformat()
        fm["last_decay_date"] = cur_str

        if not dry_run:
            p.write_text(_render_markdown(fm, body), encoding="utf-8")

        decayed.append(
            {
                "slug": p.stem,
                "name": str(fm.get("name") or fm.get("title") or p.stem),
                "days_inactive": days_inactive,
                "ticks": new_ticks,
                "old_friendship": old_f,
                "friendship": new_f,
                "friendship_tier": resolve_friendship_tier(new_f),
                "old_romance": old_r,
                "romance": new_r,
                "romance_tier": resolve_romance_tier(new_r),
                "last_contact_date": last_contact_dt.isoformat(),
                "last_decay_date": cur_str,
            }
        )

    return {
        "scenario": sdir.name,
        "current_date": cur_str,
        "threshold_days": eff_threshold,
        "step": eff_step,
        "interval_days": eff_interval,
        "evaluated": evaluated,
        "skipped": skipped,
        "decayed": decayed,
    }


@mcp.tool()
def adjust_relationship(
    scenario: str,
    character: str,
    friendship_delta: int = 0,
    romance_delta: int = 0,
    set_friendship: int | None = None,
    set_romance: int | None = None,
    reason: str = "",
    contact_date: str | None = None,
    decay_exempt: bool | None = None,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Adjust an NPC's dual Friendship and Romance meters (0..100) on `cast/<slug>.md`.

    - `set_friendship` / `set_romance` override a meter to an explicit clamped 0..100 value.
    - `friendship_delta` / `romance_delta` apply relative adjustments when the corresponding `set_*` is omitted.
    - Preserves all cast card body prose and `## GM Secrets` untouched.
    - Refreshes `last_contact_date` to `contact_date` or the current in-world date from `state.yaml`
      and clears any prior `last_decay_date` watermark.
    - Returns old/new numeric scores and deterministic named Friendship & Romance tiers.
    """
    root = _vault(vault_path)
    sdir = _scenario_dir(scenario, vault_path)
    path = _resolve_cast_path(sdir, character)

    raw = path.read_text(encoding="utf-8")
    fm, body = _split_frontmatter(raw)

    if str(fm.get("type", "npc")).strip().lower() == "pc":
        raise ValueError(f"Cannot adjust relationship meters on player character {path.stem!r} (type: pc).")

    if isinstance(friendship_delta, bool) or isinstance(romance_delta, bool):
        raise ValueError("friendship_delta and romance_delta must be integers, not booleans.")

    existing_f = _parse_optional_meter(fm.get("friendship"))
    existing_r = _parse_optional_meter(fm.get("romance"))
    old_f = 0 if existing_f is None else existing_f
    old_r = 0 if existing_r is None else existing_r

    if set_friendship is not None:
        new_f = clamp_meter(set_friendship)
    else:
        new_f = clamp_meter(old_f + int(friendship_delta))

    if set_romance is not None:
        new_r = clamp_meter(set_romance)
    else:
        new_r = clamp_meter(old_r + int(romance_delta))

    if contact_date is not None and str(contact_date).strip():
        parsed_contact = parse_iso_date(contact_date)
        if parsed_contact is None:
            raise ValueError(f"Invalid contact_date {contact_date!r}; expected ISO format YYYY-MM-DD.")
        eff_date_str = parsed_contact.isoformat()
    else:
        state = _read_yaml(sdir / "state.yaml")
        parsed_state = parse_iso_date(state.get("date"))
        eff_date_str = parsed_state.isoformat() if parsed_state is not None else date_cls.today().isoformat()

    fm["friendship"] = new_f
    fm["romance"] = new_r
    fm["last_contact_date"] = eff_date_str
    fm.pop("last_decay_date", None)
    if decay_exempt is not None:
        fm["decay_exempt"] = bool(decay_exempt)

    path.write_text(_render_markdown(fm, body), encoding="utf-8")
    _sync_fts_index(root).close()

    old_f_tier = resolve_friendship_tier(old_f)
    old_r_tier = resolve_romance_tier(old_r)
    new_f_tier = resolve_friendship_tier(new_f)
    new_r_tier = resolve_romance_tier(new_r)

    return {
        "ok": True,
        "scenario": sdir.name,
        "character": path.stem,
        "name": str(fm.get("name") or fm.get("title") or path.stem),
        "rel_path": path.relative_to(sdir).as_posix(),
        "old_friendship": old_f,
        "friendship": new_f,
        "friendship_delta": new_f - old_f,
        "old_friendship_tier": old_f_tier,
        "friendship_tier": new_f_tier,
        "friendship_tier_changed": new_f_tier != old_f_tier,
        "old_romance": old_r,
        "romance": new_r,
        "romance_delta": new_r - old_r,
        "old_romance_tier": old_r_tier,
        "romance_tier": new_r_tier,
        "romance_tier_changed": new_r_tier != old_r_tier,
        "last_contact_date": eff_date_str,
        "decay_exempt": bool(fm.get("decay_exempt", False)),
        "reason": str(reason or "").strip(),
    }


def _on_travel_evaluate_neglect_drift(event: dict[str, Any]) -> dict[str, Any] | None:
    """Travel hook callback: evaluate relationship neglect drift when travel crosses midnight."""
    if not event.get("crossed_midnight") and int(event.get("days_elapsed") or 0) <= 0:
        return None
    sdir_raw = event.get("scenario_dir")
    if not sdir_raw:
        return None
    sdir = Path(str(sdir_raw))
    from .config import is_lifesim_enabled

    if not is_lifesim_enabled(sdir):
        return None
    clock = event.get("current_clock") or event.get("clock") or event.get("state") or {}
    new_date = str(clock.get("date") or "").strip() if isinstance(clock, dict) else ""
    if not new_date:
        return None
    drift = evaluate_neglect_drift(sdir, new_date)
    if not drift.get("decayed"):
        return None
    return {"decayed": drift["decayed"]}


def register_relationship_travel_hook() -> None:
    """Register the midnight neglect-drift travel callback with `tavern_lite.sim.world_map` (idempotent)."""
    from .world_map import register_travel_hook

    register_travel_hook(_on_travel_evaluate_neglect_drift)


register_relationship_travel_hook()
