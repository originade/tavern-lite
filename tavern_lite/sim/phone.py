from __future__ import annotations

import re
from datetime import date as date_cls, timedelta
from pathlib import Path
from typing import Any

from ..core import (
    _read_yaml,
    _slugify,
    _split_frontmatter,
)
from .config import (
    is_lifesim_enabled,
    is_subtoggle_enabled,
    sim_config_path,
    sim_dir,
)
from .economy import (
    DEFAULT_CURRENCY,
    format_money,
    get_economy_state,
)
from .relationships import (
    get_relationship_summary,
    load_relationship_config,
    parse_iso_date,
)
from .schedules import (
    DEFAULT_OVERRIDE_VISIBILITY,
    INACTIVE_CAST_STATUSES,
    _is_known_offscreen,
    _normalize_visibility,
    _reconcile_location,
    _resolve_effective_clock,
    evaluate_presence_snapshot,
    is_override_active,
    parse_override_until,
)
from .world_map import (
    _format_minutes,
    _normalize_weekday_idx,
    _parse_time_to_minutes,
    load_world_map,
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

UNKNOWN_WHEREABOUTS_LABEL = "Whereabouts unknown"

_PORTRAIT_EXTS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".webp"})
_ISO_DATE_SEARCH_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_TIME_SEARCH_RE = re.compile(
    r"\b(\d{1,2}:\d{2}(?:\s*[AaPp][Mm])?|\d{1,2}\s*[AaPp][Mm])\b"
)
_WEEKDAY_RANGE_RE = re.compile(
    r"\b(mon(?:day)?|tue(?:s(?:day)?)?|wed(?:nesday)?|thu(?:r(?:s(?:day)?)?)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)"
    r"\s*(?:-|–|—|to)\s*"
    r"(mon(?:day)?|tue(?:s(?:day)?)?|wed(?:nesday)?|thu(?:r(?:s(?:day)?)?)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)\b",
    flags=re.IGNORECASE,
)
_WEEKDAY_TOKEN_RE = re.compile(
    r"\b(weekdays?|weekends?|daily|everyday|mon(?:day)?|tue(?:s(?:day)?)?|wed(?:nesday)?|thu(?:r(?:s(?:day)?)?)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)\b",
    flags=re.IGNORECASE,
)
_CATEGORY_SORT_ORDER: dict[str, int] = {
    "bill": 0,
    "event": 1,
    "meetup": 2,
    "shift": 3,
}


# ---------------------------------------------------------------------------
# Path & Feature Gating Helpers (Strictly Read-Only)
# ---------------------------------------------------------------------------


def sim_phone_dir(sdir: Path) -> Path:
    """Return `scenarios/<slug>/sim/phone` path for future Phone apps (never creates directories)."""
    return sim_dir(sdir) / "phone"


def _is_relationships_enabled(sdir: Path) -> bool:
    """Check whether relationship meters are enabled for a Life-Sim scenario (strictly read-only)."""
    if not is_lifesim_enabled(sdir):
        return False
    cfg_path = sim_config_path(sdir)
    if cfg_path.exists():
        raw = _read_yaml(cfg_path)
        if isinstance(raw, dict):
            mods = raw.get("modules")
            if isinstance(mods, dict) and "relationships" in mods and mods["relationships"] is not None:
                if not bool(mods["relationships"]):
                    return False
            if "relationships" in raw and isinstance(raw["relationships"], bool):
                if not raw["relationships"]:
                    return False
    rel_cfg = load_relationship_config(sdir)
    return bool(rel_cfg.get("enabled", True))


def _list_portrait_stems(sdir: Path) -> set[str]:
    portraits_dir = sdir / "assets" / "portraits"
    if not portraits_dir.exists():
        return set()
    stems: set[str] = set()
    for p in portraits_dir.iterdir():
        if p.is_file() and p.suffix.lower() in _PORTRAIT_EXTS:
            stems.add(p.stem.lower())
    return stems


def _has_contact_portrait(
    sdir: Path,
    slug: str,
    fm: dict[str, Any],
    portrait_stems: set[str],
) -> bool:
    portraits_dir = sdir / "assets" / "portraits"
    if not portraits_dir.exists():
        return False
    explicit = str(fm.get("portrait") or fm.get("avatar") or "").strip()
    if explicit:
        try:
            cand = (portraits_dir / explicit).resolve()
            if (
                cand.is_relative_to(portraits_dir.resolve())
                and cand.is_file()
                and cand.suffix.lower() in _PORTRAIT_EXTS
            ):
                return True
        except OSError:
            pass
    low = slug.strip().lower()
    if low in portrait_stems:
        return True
    try:
        return _slugify(slug) in portrait_stems
    except ValueError:
        return False


def _parse_time_opt(raw: Any) -> tuple[str | None, int]:
    """Return `(formatted_HH:MM, sort_minutes)` or `(None, -1)` for untimed items."""
    if raw is None or isinstance(raw, bool):
        return None, -1
    text = str(raw).strip()
    if not text:
        return None, -1
    try:
        mins = _parse_time_to_minutes(text, allow_24=False)
        return _format_minutes(mins), mins
    except ValueError:
        return None, -1


def _parse_weekdays_from_text(text: str) -> set[int]:
    """Extract weekday indices (0=Mon..6=Sun) from freeform shift schedule hints."""
    if not text:
        return set()
    days: set[int] = set()
    for m in _WEEKDAY_RANGE_RE.finditer(text):
        start_idx = _normalize_weekday_idx(m.group(1))
        end_idx = _normalize_weekday_idx(m.group(2))
        if start_idx is not None and end_idx is not None:
            if start_idx <= end_idx:
                days.update(range(start_idx, end_idx + 1))
            else:
                days.update(range(start_idx, 7))
                days.update(range(0, end_idx + 1))
    for m in _WEEKDAY_TOKEN_RE.finditer(text):
        tok = m.group(1).lower()
        if tok in ("weekday", "weekdays"):
            days.update(range(0, 5))
        elif tok in ("weekend", "weekends"):
            days.update((5, 6))
        elif tok in ("daily", "everyday"):
            days.update(range(0, 7))
        else:
            idx = _normalize_weekday_idx(tok)
            if idx is not None:
                days.add(idx)
    return days


def _next_matching_date(cur_dt: date_cls | None, weekday_set: set[int]) -> date_cls | None:
    if cur_dt is None or not weekday_set:
        return None
    for offset in range(7):
        cand = cur_dt + timedelta(days=offset)
        if cand.weekday() in weekday_set:
            return cand
    return None


def _parse_upcoming_event_item(
    raw_ev: Any,
    idx: int,
    cur_dt: date_cls | None,
) -> dict[str, Any] | None:
    """Normalize a string or dict entry from `state.yaml` `upcoming_events`."""
    date_str: str | None = None
    time_str: str | None = None
    sort_min = -1
    title = ""
    subtitle = ""

    if isinstance(raw_ev, dict):
        title = str(
            raw_ev.get("title")
            or raw_ev.get("name")
            or raw_ev.get("label")
            or raw_ev.get("event")
            or ""
        ).strip()
        subtitle = str(raw_ev.get("location") or raw_ev.get("notes") or raw_ev.get("detail") or "").strip()
        d_obj = parse_iso_date(raw_ev.get("date"))
        if d_obj is not None:
            date_str = d_obj.isoformat()
        time_str, sort_min = _parse_time_opt(raw_ev.get("time"))
        if not title:
            return None
    else:
        raw_text = str(raw_ev or "").strip()
        if not raw_text:
            return None
        cleaned = raw_text
        m_date = _ISO_DATE_SEARCH_RE.search(cleaned)
        if m_date:
            d_obj = parse_iso_date(m_date.group(1))
            if d_obj is not None:
                date_str = d_obj.isoformat()
                # Strip leading date prefix like "2026-10-16: " or "2026-10-16 - "
                prefix_pat = rf"^{re.escape(m_date.group(1))}\s*(?:[:\-–—|]\s*|\s+)?"
                cleaned = re.sub(prefix_pat, "", cleaned).strip()
        m_time = _TIME_SEARCH_RE.search(cleaned)
        if m_time:
            t_norm, t_min = _parse_time_opt(m_time.group(1))
            if t_norm is not None:
                time_str = t_norm
                sort_min = t_min
                # Strip leading time prefix if it sits at the start (e.g. "19:00 - Dinner")
                t_prefix = rf"^{re.escape(m_time.group(1))}\s*(?:[:\-–—|]\s*)?"
                stripped_t = re.sub(t_prefix, "", cleaned).strip()
                if stripped_t:
                    cleaned = stripped_t
        title = cleaned or raw_text

    item_dt = parse_iso_date(date_str) if date_str else None
    days_until = (item_dt - cur_dt).days if (item_dt is not None and cur_dt is not None) else None
    return {
        "id": f"event:{idx}:{_slugify(title)[:32] if title else idx}",
        "category": "event",
        "category_label": "Event",
        "title": title,
        "subtitle": subtitle,
        "date": date_str,
        "time": time_str,
        "overdue": bool(days_until is not None and days_until < 0),
        "is_today": bool(days_until == 0),
        "days_until": days_until,
        "_sort_min": sort_min,
    }


# ---------------------------------------------------------------------------
# Sub-App Builders
# ---------------------------------------------------------------------------


def _build_contacts_payload(
    sdir: Path,
    *,
    state: dict[str, Any],
    schedules_on: bool,
    relationships_on: bool,
    gm_reveal: bool,
    presence_snapshot: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Build 0-token Contacts list from `cast/*.md`, enforcing Fog of War and excluding PC & GM Secrets."""
    cast_dir = sdir / "cast"
    if not cast_dir.exists():
        return []

    portrait_stems = _list_portrait_stems(sdir)
    visible_by_slug: dict[str, dict[str, Any]] = {}
    if schedules_on and isinstance(presence_snapshot, dict):
        for entry in presence_snapshot.get("npcs") or []:
            cslug = str(entry.get("slug") or "").strip()
            if cslug:
                visible_by_slug[cslug] = entry

    present_cast_slugs: set[str] = set()
    if not schedules_on:
        for raw_pc_item in state.get("present_cast") or []:
            tok = str(raw_pc_item or "").strip()
            if not tok:
                continue
            present_cast_slugs.add(tok.lower())
            try:
                present_cast_slugs.add(_slugify(tok))
            except ValueError:
                pass
    pc_scene_loc = str(state.get("location") or "").strip()

    contacts: list[dict[str, Any]] = []
    for p in sorted(cast_dir.glob("*.md")):
        # Frontmatter only — body and `## GM Secrets` are never read or leaked.
        fm, _ = _split_frontmatter(p.read_text(encoding="utf-8"))
        if str(fm.get("type", "npc")).strip().lower() == "pc":
            continue
        status = str(fm.get("status") or "active").strip().lower()
        if status in INACTIVE_CAST_STATUSES:
            continue

        cslug = p.stem
        name = str(fm.get("name") or fm.get("title") or cslug).strip() or cslug
        role = str(fm.get("role") or fm.get("occupation") or "").strip()
        rel_to_pc = str(fm.get("relationship_to_pc") or fm.get("relationship") or "").strip()
        avatar_initial = name[0].upper() if name else "?"

        if relationships_on:
            rel_sum = get_relationship_summary(fm)
            friendship = rel_sum["friendship"]
            romance = rel_sum["romance"]
            friendship_tier = rel_sum["friendship_tier"]
            romance_tier = rel_sum["romance_tier"]
            last_contact_date = rel_sum["last_contact_date"]
            decay_exempt = rel_sum["decay_exempt"]
        else:
            friendship = None
            romance = None
            friendship_tier = None
            romance_tier = None
            last_contact_date = None
            decay_exempt = False

        # Fog-of-War whereabouts (never read `fm.get("location")` directly)
        whereabouts = UNKNOWN_WHEREABOUTS_LABEL
        whereabouts_known = False
        whereabouts_location: str | None = None
        whereabouts_room: str | None = None
        whereabouts_activity = ""
        at_pc_location = False
        same_room = False
        fog_revealed_by_gm = False
        whereabouts_status = "unknown"

        if schedules_on:
            pres = visible_by_slug.get(cslug)
            if pres is not None and pres.get("location"):
                loc_str = str(pres["location"]).strip()
                room_str = str(pres.get("room") or "").strip() or None
                whereabouts = f"{loc_str} — {room_str}" if room_str else loc_str
                whereabouts_known = True
                whereabouts_location = loc_str
                whereabouts_room = room_str
                whereabouts_activity = str(pres.get("activity") or "").strip()
                at_pc_location = bool(pres.get("at_pc_location"))
                same_room = bool(pres.get("same_room"))
                fog_revealed_by_gm = bool(gm_reveal and pres.get("fog_hidden"))
                if at_pc_location:
                    whereabouts_status = "here"
                elif fog_revealed_by_gm:
                    whereabouts_status = "gm_revealed"
                else:
                    whereabouts_status = "known"
        else:
            if pc_scene_loc and (cslug.lower() in present_cast_slugs or name.lower() in present_cast_slugs):
                whereabouts = pc_scene_loc
                whereabouts_known = True
                whereabouts_location = pc_scene_loc
                at_pc_location = True
                same_room = True
                whereabouts_status = "here"

        contacts.append(
            {
                "slug": cslug,
                "name": name,
                "role": role,
                "relationship_to_pc": rel_to_pc,
                "rel_path": f"cast/{cslug}.md",
                "friendship": friendship,
                "romance": romance,
                "friendship_tier": friendship_tier,
                "romance_tier": romance_tier,
                "last_contact_date": last_contact_date,
                "decay_exempt": decay_exempt,
                "whereabouts": whereabouts,
                "whereabouts_known": whereabouts_known,
                "whereabouts_status": whereabouts_status,
                "whereabouts_location": whereabouts_location,
                "whereabouts_room": whereabouts_room,
                "whereabouts_activity": whereabouts_activity,
                "at_pc_location": at_pc_location,
                "same_room": same_room,
                "fog_revealed_by_gm": fog_revealed_by_gm,
                "portrait_available": _has_contact_portrait(sdir, cslug, fm, portrait_stems),
                "avatar_initial": avatar_initial,
            }
        )

    contacts.sort(key=lambda c: (c["name"].lower(), c["slug"]))
    return contacts


def _build_bank_payload(
    slug: str,
    root: Path,
    *,
    economy_on: bool,
    cur_date_str: str | None,
    economy_state: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Build 0-token Bank & Bills payload and return `(bank_payload, raw_jobs)`."""
    if not economy_on:
        return (
            {
                "enabled": False,
                "currency": DEFAULT_CURRENCY,
                "cash": 0,
                "cash_formatted": format_money(0, DEFAULT_CURRENCY),
                "bills": [],
                "overdue_bills": [],
                "upcoming_bills": [],
                "transactions": [],
                "total_transactions": 0,
                "current_date": cur_date_str,
            },
            [],
        )

    econ = (
        economy_state
        if isinstance(economy_state, dict) and economy_state.get("enabled")
        else get_economy_state(slug, vault_path=str(root), recent_limit=25)
    )
    currency = str(econ.get("currency") or DEFAULT_CURRENCY)
    cash = econ.get("cash", 0)
    cash_formatted = str(econ.get("cash_formatted") or format_money(cash, currency))

    bills: list[dict[str, Any]] = []
    for raw_b in econ.get("bills") or []:
        status = str(raw_b.get("status") or "upcoming").lower()
        is_paid = status == "paid"
        is_overdue = status == "overdue"
        is_due_today = status == "due"
        amt = raw_b.get("amount", 0)
        bills.append(
            {
                "id": str(raw_b.get("id") or ""),
                "name": str(raw_b.get("name") or ""),
                "amount": amt,
                "amount_formatted": str(raw_b.get("amount_formatted") or format_money(amt, currency)),
                "due_date": raw_b.get("due_date"),
                "overdue": is_overdue,
                "due_today": is_due_today,
                "days_until_due": raw_b.get("days_until_due"),
                "days_overdue": raw_b.get("days_overdue"),
                "recurrence": str(raw_b.get("recurrence") or "monthly"),
                "paid": is_paid,
                "status": status,
            }
        )

    bills.sort(
        key=lambda b: (
            1 if b["paid"] else 0,
            0 if b["overdue"] else (1 if b["due_today"] else 2),
            str(b.get("due_date") or "9999-99-99"),
            b["id"],
        )
    )

    overdue_bills = [b for b in bills if b["overdue"]]
    upcoming_bills = [b for b in bills if not b["paid"] and not b["overdue"]]

    # Transactions in most-recent-first order
    txs_recent_first: list[dict[str, Any]] = []
    for raw_tx in reversed(econ.get("transactions") or []):
        amt = raw_tx.get("amount", 0)
        bal = raw_tx.get("balance_after", 0)
        sign_prefix = "+" if isinstance(amt, (int, float)) and amt > 0 else ""
        txs_recent_first.append(
            {
                "date": raw_tx.get("date"),
                "time": raw_tx.get("time"),
                "amount": amt,
                "amount_formatted": f"{sign_prefix}{format_money(amt, currency)}",
                "category": str(raw_tx.get("category") or "misc"),
                "memo": str(raw_tx.get("memo") or ""),
                "balance_after": bal,
                "balance_after_formatted": format_money(bal, currency),
            }
        )

    bank = {
        "enabled": True,
        "currency": currency,
        "cash": cash,
        "cash_formatted": cash_formatted,
        "bills": bills,
        "overdue_bills": overdue_bills,
        "upcoming_bills": upcoming_bills,
        "transactions": txs_recent_first,
        "total_transactions": int(econ.get("total_transactions") or len(txs_recent_first)),
        "current_date": econ.get("current_date") or cur_date_str,
    }
    return bank, [dict(j) for j in (econ.get("jobs") or [])]


def _build_calendar_payload(
    sdir: Path,
    *,
    state: dict[str, Any],
    clock: dict[str, Any],
    bank: dict[str, Any],
    jobs: list[dict[str, Any]],
    schedules_on: bool,
    gm_reveal: bool,
    map_data: dict[str, Any] | None,
    presence_snapshot: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Build unified chronologically sorted Calendar timeline from events, bills, shifts, and active meetups."""
    cur_date_str = clock.get("date")
    cur_dt = parse_iso_date(cur_date_str)
    cur_time_str = str(clock.get("time") or "09:00")

    items: list[dict[str, Any]] = []

    # 1. state.yaml upcoming_events
    for idx, raw_ev in enumerate(state.get("upcoming_events") or []):
        parsed_ev = _parse_upcoming_event_item(raw_ev, idx, cur_dt)
        if parsed_ev is not None:
            items.append(parsed_ev)

    # 2. Unpaid upcoming & overdue bills (from economy)
    if bank.get("enabled"):
        currency = str(bank.get("currency") or DEFAULT_CURRENCY)
        for bill in bank.get("bills") or []:
            if bill.get("paid"):
                continue
            due_str = bill.get("due_date")
            rec = str(bill.get("recurrence") or "monthly")
            rec_label = "One-time bill" if rec == "once" else f"Recurring ({rec})"
            items.append(
                {
                    "id": f"bill:{bill['id']}",
                    "category": "bill",
                    "category_label": "Bill",
                    "title": f"{bill['name']} ({bill['amount_formatted']})",
                    "subtitle": rec_label,
                    "date": due_str,
                    "time": None,
                    "overdue": bool(bill.get("overdue")),
                    "is_today": bool(bill.get("due_today")),
                    "days_until": bill.get("days_until_due"),
                    "bill_id": bill["id"],
                    "amount": bill["amount"],
                    "amount_formatted": bill["amount_formatted"],
                    "recurrence": rec,
                    "_sort_min": -1,
                }
            )

        # 3. Scheduled jobs / shifts (from economy)
        for job in jobs:
            hint = str(job.get("schedule_hint") or "").strip()
            raw_days = job.get("days")
            weekdays: set[int] = set()
            if isinstance(raw_days, list):
                for d_tok in raw_days:
                    weekdays.update(_parse_weekdays_from_text(str(d_tok)))
            elif isinstance(raw_days, str):
                weekdays.update(_parse_weekdays_from_text(raw_days))
            if hint:
                weekdays.update(_parse_weekdays_from_text(hint))

            shift_date_obj = _next_matching_date(cur_dt, weekdays)
            shift_date_str = shift_date_obj.isoformat() if shift_date_obj is not None else None

            time_str: str | None = None
            sort_min = -1
            if job.get("start_time"):
                time_str, sort_min = _parse_time_opt(job.get("start_time"))
            if time_str is None and hint:
                m_t = _TIME_SEARCH_RE.search(hint)
                if m_t:
                    time_str, sort_min = _parse_time_opt(m_t.group(1))

            pay_fmt = format_money(job.get("pay", 0), currency)
            mins = int(job.get("minutes") or 0)
            hrs_label = f"{round(mins / 60, 1):g}h" if mins else ""
            sub_bits = [b for b in (hint, f"+{pay_fmt}" if job.get("pay") is not None else "", hrs_label) if b]
            days_until = (
                (shift_date_obj - cur_dt).days
                if (shift_date_obj is not None and cur_dt is not None)
                else None
            )
            items.append(
                {
                    "id": f"shift:{job['id']}",
                    "category": "shift",
                    "category_label": "Shift",
                    "title": str(job.get("title") or job["id"]),
                    "subtitle": " · ".join(sub_bits),
                    "date": shift_date_str,
                    "time": time_str,
                    "overdue": False,
                    "is_today": bool(days_until == 0),
                    "days_until": days_until,
                    "job_id": job["id"],
                    "schedule_hint": hint,
                    "pay_formatted": pay_fmt,
                    "minutes": mins,
                    "venue_id": job.get("venue_id"),
                    "_sort_min": sort_min,
                }
            )

    # 4. Active NPC schedule / meetup overrides (from schedules)
    if schedules_on:
        cast_dir = sdir / "cast"
        here_slugs: set[str] = set()
        if isinstance(presence_snapshot, dict):
            for h in presence_snapshot.get("here_now") or []:
                if h.get("slug"):
                    here_slugs.add(str(h["slug"]))

        if cast_dir.exists():
            for p in sorted(cast_dir.glob("*.md")):
                fm, _ = _split_frontmatter(p.read_text(encoding="utf-8"))
                if str(fm.get("type", "npc")).strip().lower() == "pc":
                    continue
                status = str(fm.get("status") or "active").strip().lower()
                if status in INACTIVE_CAST_STATUSES:
                    continue

                ov_loc = fm.get("override_location")
                if ov_loc is None or not str(ov_loc).strip():
                    continue
                ov_until = fm.get("override_until")
                if not is_override_active(ov_until, current_date=cur_dt, current_time=cur_time_str):
                    continue

                ov_vis = _normalize_visibility(
                    fm.get("override_visibility"),
                    default=DEFAULT_OVERRIDE_VISIBILITY,
                    strict=False,
                )
                cslug = p.stem
                if not gm_reveal and cslug not in here_slugs and not _is_known_offscreen(ov_vis, is_override=True):
                    continue

                name = str(fm.get("name") or fm.get("title") or cslug).strip() or cslug
                ov_reason = str(fm.get("override_reason") or "").strip()
                rec = _reconcile_location(str(ov_loc).strip(), fm.get("override_room"), map_data)
                loc_display = str(rec.get("location") or str(ov_loc).strip())
                if rec.get("room"):
                    loc_display = f"{loc_display} — {rec['room']}"

                ov_date_str: str | None = cur_date_str
                ov_time_str: str | None = None
                ov_sort_min = -1
                until_formatted: str | None = None

                if ov_until is not None and str(ov_until).strip():
                    try:
                        parsed_u = parse_override_until(
                            ov_until,
                            anchor_date=cur_dt,
                            anchor_time=cur_time_str,
                        )
                        until_formatted = parsed_u.get("formatted")
                        if parsed_u.get("date") is not None:
                            ov_date_str = parsed_u["date"].isoformat()
                        if parsed_u.get("kind") in ("datetime", "time") and parsed_u.get("minutes") is not None:
                            mins_u = int(parsed_u["minutes"])
                            if 0 <= mins_u < 1440:
                                ov_time_str = _format_minutes(mins_u)
                                ov_sort_min = mins_u
                    except ValueError:
                        until_formatted = str(ov_until).strip()

                ov_dt = parse_iso_date(ov_date_str) if ov_date_str else None
                days_until = (
                    (ov_dt - cur_dt).days
                    if (ov_dt is not None and cur_dt is not None)
                    else None
                )
                title = f"{name}: {ov_reason}" if ov_reason else f"{name} at {loc_display}"
                sub_parts = [loc_display]
                if until_formatted:
                    sub_parts.append(f"until {until_formatted}")

                items.append(
                    {
                        "id": f"meetup:{cslug}",
                        "category": "meetup",
                        "category_label": "Meetup",
                        "title": title,
                        "subtitle": " · ".join(sub_parts),
                        "date": ov_date_str,
                        "time": ov_time_str,
                        "overdue": False,
                        "is_today": bool(days_until == 0),
                        "days_until": days_until,
                        "npc_slug": cslug,
                        "npc_name": name,
                        "rel_path": f"cast/{cslug}.md",
                        "location": loc_display,
                        "reason": ov_reason,
                        "until": until_formatted,
                        "_sort_min": ov_sort_min,
                    }
                )

    items.sort(
        key=lambda it: (
            0 if it.get("date") else 1,
            str(it.get("date") or "9999-99-99"),
            int(it.get("_sort_min", -1)),
            _CATEGORY_SORT_ORDER.get(str(it.get("category") or ""), 9),
            str(it.get("title") or "").lower(),
        )
    )
    for it in items:
        it.pop("_sort_min", None)
    return items


# ---------------------------------------------------------------------------
# Public Phone Dashboard Builder (0-Token, Strictly Read-Only)
# ---------------------------------------------------------------------------


def build_phone_dashboard(
    sdir: Path,
    slug: str,
    root: Path,
    *,
    gm_reveal: bool = False,
    map_data: dict[str, Any] | None = None,
    presence_snapshot: dict[str, Any] | None = None,
    economy_state: dict[str, Any] | None = None,
    state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build read-only 0-token Phone Drawer payload (Contacts, Bank/Bills, Calendar & badges).

    Strictly gated by `is_lifesim_enabled(sdir)` AND `is_subtoggle_enabled(sdir, "phone")`.
    Never creates `sim/phone/` directories or writes any files.
    """
    lifesim_on = is_lifesim_enabled(sdir)
    phone_on = lifesim_on and is_subtoggle_enabled(sdir, "phone")

    if not phone_on:
        return {
            "enabled": False,
            "lifesim_enabled": lifesim_on,
            "scenario": slug,
            "gm_reveal": bool(gm_reveal),
            "clock": None,
            "submodules": {
                "relationships": False,
                "schedules": False,
                "economy": False,
            },
            "contacts": [],
            "bank": {
                "enabled": False,
                "currency": DEFAULT_CURRENCY,
                "cash": 0,
                "cash_formatted": format_money(0, DEFAULT_CURRENCY),
                "bills": [],
                "overdue_bills": [],
                "upcoming_bills": [],
                "transactions": [],
                "total_transactions": 0,
                "current_date": None,
            },
            "calendar": [],
            # --- Life-Sim Phone Feed (#10) ---
            "feed": {
                "enabled": False,
                "posts": [],
                "unread_count": 0,
                "total_count": 0,
                "last_seen_id": None,
                "last_seen_timestamp": None,
            },
            # --- Life-Sim Phone Texts (#9) ---
            "texts": {
                "enabled": False,
                "threads": [],
                "unread_count": 0,
                "total_threads": 0,
            },
            "badges": {
                "overdue_bills_count": 0,
                "due_bills_count": 0,
                "upcoming_events_count": 0,
                "contacts_count": 0,
                "unread_feed_count": 0,
                "unread_texts_count": 0,
                "alert_count": 0,
            },
        }

    eff_state = state if isinstance(state, dict) else _read_yaml(sdir / "state.yaml")
    clock = _resolve_effective_clock(eff_state)
    schedules_on = is_subtoggle_enabled(sdir, "schedules")
    economy_on = is_subtoggle_enabled(sdir, "economy")
    relationships_on = _is_relationships_enabled(sdir)

    eff_map = map_data
    if eff_map is None and schedules_on and is_subtoggle_enabled(sdir, "map"):
        eff_map = load_world_map(sdir)

    eff_presence = presence_snapshot
    if eff_presence is None and schedules_on:
        eff_presence = evaluate_presence_snapshot(
            sdir,
            gm_reveal=bool(gm_reveal),
            map_data=eff_map,
            state=eff_state,
        )

    contacts = _build_contacts_payload(
        sdir,
        state=eff_state,
        schedules_on=schedules_on,
        relationships_on=relationships_on,
        gm_reveal=bool(gm_reveal),
        presence_snapshot=eff_presence,
    )
    bank, jobs = _build_bank_payload(
        slug,
        root,
        economy_on=economy_on,
        cur_date_str=clock.get("date"),
        economy_state=economy_state,
    )
    calendar_items = _build_calendar_payload(
        sdir,
        state=eff_state,
        clock=clock,
        bank=bank,
        jobs=jobs,
        schedules_on=schedules_on,
        gm_reveal=bool(gm_reveal),
        map_data=eff_map,
        presence_snapshot=eff_presence,
    )

    # --- Life-Sim Phone Feed (#10) ---
    from .phone_feed import build_feed_dashboard

    feed_payload = build_feed_dashboard(sdir)
    unread_feed_count = int(feed_payload.get("unread_count") or 0)

    # --- Life-Sim Phone Texts (#9) ---
    from .phone_texts import build_texts_dashboard

    texts_payload = build_texts_dashboard(sdir, contacts=contacts)
    unread_texts_count = int(texts_payload.get("unread_count") or 0)

    overdue_count = len(bank.get("overdue_bills") or [])
    due_today_count = sum(1 for b in (bank.get("bills") or []) if b.get("due_today"))

    return {
        "enabled": True,
        "lifesim_enabled": True,
        "scenario": slug,
        "gm_reveal": bool(gm_reveal),
        "clock": clock,
        "submodules": {
            "relationships": relationships_on,
            "schedules": schedules_on,
            "economy": economy_on,
        },
        "contacts": contacts,
        "bank": bank,
        "calendar": calendar_items,
        "feed": feed_payload,
        "texts": texts_payload,
        "badges": {
            "overdue_bills_count": overdue_count,
            "due_bills_count": due_today_count,
            "upcoming_events_count": len(calendar_items),
            "contacts_count": len(contacts),
            "unread_feed_count": unread_feed_count,
            "unread_texts_count": unread_texts_count,
            "alert_count": overdue_count + due_today_count + unread_texts_count,
        },
    }
