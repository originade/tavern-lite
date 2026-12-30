from __future__ import annotations

import calendar
import math
from datetime import date as date_cls, timedelta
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
from .relationships import parse_iso_date
from .world_map import (
    advance_world_clock,
    load_world_map,
    register_travel_hook,
    sim_map_path,
    travel_to,
)

# ---------------------------------------------------------------------------
# Constants & Defaults
# ---------------------------------------------------------------------------

DEFAULT_CURRENCY = "$"
DEFAULT_MAX_TRANSACTIONS = 100
DEFAULT_OVERDUE_CLOCK_SEGMENTS = 4
DEFAULT_SHIFT_MINUTES = 240
DEFAULT_SHIFT_ENERGY_COST = 30
DEFAULT_SHIFT_MOOD_DELTA = -5
DEFAULT_SHIFT_HUNGER_DELTA = -20

VALID_RECURRENCES: tuple[str, ...] = ("monthly", "weekly", "biweekly", "once")
VALID_BILL_STATUSES: tuple[str, ...] = ("upcoming", "due", "overdue", "paid")
VALID_SHIFT_MODES: tuple[str, ...] = ("fast_skip", "play")

_KNOWN_ROOT_KEYS: frozenset[str] = frozenset(
    {"version", "currency", "cash", "transactions", "bills", "jobs"}
)
_KNOWN_BILL_KEYS: frozenset[str] = frozenset(
    {
        "id",
        "name",
        "amount",
        "due_date",
        "recurrence",
        "status",
        "overdue_clock",
        "clock_segments",
        "last_overdue_tick_date",
    }
)
_KNOWN_JOB_KEYS: frozenset[str] = frozenset(
    {
        "id",
        "title",
        "venue_id",
        "room_id",
        "pay",
        "minutes",
        "energy_cost",
        "mood_delta",
        "hunger_delta",
        "schedule_hint",
    }
)
_KNOWN_TX_KEYS: frozenset[str] = frozenset(
    {"date", "time", "amount", "category", "memo", "balance_after"}
)


# ---------------------------------------------------------------------------
# Path, Isolation & Normalization Helpers
# ---------------------------------------------------------------------------


def sim_economy_path(sdir: Path) -> Path:
    return sim_dir(sdir) / "economy.yaml"


def _require_economy_enabled(sdir: Path) -> None:
    if not is_lifesim_enabled(sdir):
        raise ValueError(
            f"Life-Sim is disabled for scenario '{sdir.name}'. "
            f"Enable it first with configure_lifesim(scenario='{sdir.name}', enabled=True)."
        )
    if not is_subtoggle_enabled(sdir, "economy"):
        raise ValueError(
            f"Life-Sim 'economy' sub-toggle is disabled for scenario '{sdir.name}'. "
            f"Enable it with configure_lifesim(scenario='{sdir.name}', economy=True)."
        )


def normalize_money(value: int | float, field_name: str = "amount") -> int | float:
    """Round a monetary value cleanly to 2 decimal places, returning `int` when exact."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field_name} must be numeric, got {value!r}")
    fv = float(value)
    if math.isnan(fv) or math.isinf(fv):
        raise ValueError(f"{field_name} must be finite, got {value!r}")
    rounded = round(fv, 2)
    if rounded == 0:
        return 0
    if rounded.is_integer():
        return int(rounded)
    return rounded


def format_money(amount: int | float, currency: str = DEFAULT_CURRENCY) -> str:
    """Format a monetary amount with currency symbol (e.g. `$120`, `-$45.50`)."""
    val = normalize_money(amount)
    cur = str(currency or DEFAULT_CURRENCY)
    sign = "-" if val < 0 else ""
    abs_val = abs(val)
    if isinstance(abs_val, int):
        return f"{sign}{cur}{abs_val}"
    return f"{sign}{cur}{abs_val:.2f}"


def _normalize_nonneg_int(val: Any, field_name: str) -> int:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"{field_name} must be a non-negative integer, got {val!r}")
    iv = int(val)
    if iv < 0 or iv != val:
        raise ValueError(f"{field_name} must be a non-negative integer, got {val!r}")
    return iv


def _normalize_int_delta(val: Any, field_name: str) -> int:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"{field_name} must be an integer, got {val!r}")
    fv = float(val)
    if math.isnan(fv) or math.isinf(fv):
        raise ValueError(f"{field_name} must be finite, got {val!r}")
    return int(round(fv))


def _normalize_recurrence(raw: Any) -> str:
    clean = str(raw or "monthly").strip().lower()
    if clean not in VALID_RECURRENCES:
        raise ValueError(
            f"Invalid recurrence {raw!r}. Must be one of: {', '.join(VALID_RECURRENCES)}."
        )
    return clean


def _normalize_bill_status(raw: Any) -> str:
    clean = str(raw or "upcoming").strip().lower()
    if clean not in VALID_BILL_STATUSES:
        return "upcoming"
    return clean


def _normalize_iso_date_strict(raw: Any, field_name: str = "due_date") -> str:
    parsed = parse_iso_date(raw)
    if parsed is None:
        raise ValueError(f"Invalid {field_name} {raw!r}; expected ISO format YYYY-MM-DD.")
    return parsed.isoformat()


def advance_due_date(due_date_str: str | date_cls, recurrence: str) -> str:
    """Advance an ISO `YYYY-MM-DD` due date by one recurrence cycle with month-end clamping."""
    rec = _normalize_recurrence(recurrence)
    d = parse_iso_date(due_date_str)
    if d is None:
        raise ValueError(f"Invalid due_date {due_date_str!r}; expected ISO format YYYY-MM-DD.")
    if rec == "once":
        return d.isoformat()
    if rec == "weekly":
        return (d + timedelta(days=7)).isoformat()
    if rec == "biweekly":
        return (d + timedelta(days=14)).isoformat()
    # monthly: advance 1 calendar month, clamping day to month's last day (e.g. Jan 31 -> Feb 28/29)
    if d.month == 12:
        new_year = d.year + 1
        new_month = 1
    else:
        new_year = d.year
        new_month = d.month + 1
    max_day = calendar.monthrange(new_year, new_month)[1]
    new_day = min(d.day, max_day)
    return date_cls(new_year, new_month, new_day).isoformat()


def _compute_bill_status_for_date(
    bill: dict[str, Any],
    cur_date: date_cls | None,
) -> tuple[str, int | None, int | None]:
    """Return `(effective_status, days_until_due, days_overdue)` for a bill at `cur_date`."""
    stored = _normalize_bill_status(bill.get("status"))
    if stored == "paid":
        return "paid", None, 0
    due_dt = parse_iso_date(bill.get("due_date"))
    if cur_date is None or due_dt is None:
        return stored, None, None
    diff = (due_dt - cur_date).days
    if diff < 0:
        return "overdue", diff, -diff
    if diff == 0:
        return "due", 0, 0
    return "upcoming", diff, 0


def _enrich_bill(bill: dict[str, Any], cur_date: date_cls | None, currency: str) -> dict[str, Any]:
    out = dict(bill)
    eff_status, days_until, days_overdue = _compute_bill_status_for_date(bill, cur_date)
    out["status"] = eff_status
    out["days_until_due"] = days_until
    out["days_overdue"] = days_overdue
    out["amount_formatted"] = format_money(out["amount"], currency)
    return out


def _normalize_transaction(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"Invalid transaction entry: {raw!r}")
    amount = normalize_money(raw.get("amount", 0), "transaction.amount")
    bal_raw = raw.get("balance_after")
    balance_after = normalize_money(bal_raw, "transaction.balance_after") if bal_raw is not None else 0
    tx: dict[str, Any] = {
        "date": str(raw.get("date") or "").strip() or None,
        "time": str(raw.get("time") or "").strip() or None,
        "amount": amount,
        "category": str(raw.get("category") or "misc").strip() or "misc",
        "memo": str(raw.get("memo") or "").strip(),
        "balance_after": balance_after,
    }
    for k, v in raw.items():
        if k not in _KNOWN_TX_KEYS:
            tx[k] = v
    return tx


def _normalize_bill(raw: Any, fallback_id: str | None = None) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"Invalid bill entry: {raw!r}")
    raw_id = raw.get("id") or fallback_id or raw.get("name")
    if not raw_id or not str(raw_id).strip():
        raise ValueError(f"Bill entry is missing 'id' or 'name': {raw!r}")
    bid = _slugify(str(raw_id))
    name = str(raw.get("name") or bid.replace("-", " ").title()).strip()
    amount = normalize_money(raw.get("amount", 0), "bill.amount")
    if amount <= 0:
        raise ValueError(f"Bill amount must be > 0, got {amount!r}")
    due_date = _normalize_iso_date_strict(raw.get("due_date"), "bill.due_date")
    recurrence = _normalize_recurrence(raw.get("recurrence", "monthly"))
    status = _normalize_bill_status(raw.get("status", "upcoming"))

    raw_clock = raw.get("overdue_clock")
    overdue_clock = str(raw_clock).strip() if raw_clock is not None and str(raw_clock).strip() else f"Overdue: {name}"

    raw_segs = raw.get("clock_segments", DEFAULT_OVERDUE_CLOCK_SEGMENTS)
    if isinstance(raw_segs, bool) or not isinstance(raw_segs, (int, float)):
        raise ValueError(f"clock_segments must be an integer >= 2, got {raw_segs!r}")
    clock_segments = max(2, int(raw_segs))

    raw_last_tick = raw.get("last_overdue_tick_date")
    last_tick_dt = parse_iso_date(raw_last_tick)
    last_overdue_tick_date = last_tick_dt.isoformat() if last_tick_dt is not None else None

    bill: dict[str, Any] = {
        "id": bid,
        "name": name,
        "amount": amount,
        "due_date": due_date,
        "recurrence": recurrence,
        "status": status,
        "overdue_clock": overdue_clock,
        "clock_segments": clock_segments,
        "last_overdue_tick_date": last_overdue_tick_date,
    }
    for k, v in raw.items():
        if k not in _KNOWN_BILL_KEYS and k not in ("days_until_due", "days_overdue", "amount_formatted"):
            bill[k] = v
    return bill


def _normalize_job(raw: Any, fallback_id: str | None = None) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"Invalid job entry: {raw!r}")
    raw_id = raw.get("id") or fallback_id or raw.get("title") or raw.get("name")
    if not raw_id or not str(raw_id).strip():
        raise ValueError(f"Job entry is missing 'id' or 'title': {raw!r}")
    jid = _slugify(str(raw_id))
    title = str(raw.get("title") or raw.get("name") or jid.replace("-", " ").title()).strip()

    pay = normalize_money(raw.get("pay", 0), "job.pay")
    if pay < 0:
        raise ValueError(f"Job pay must be >= 0, got {pay!r}")

    minutes = _normalize_nonneg_int(
        raw.get("minutes") if raw.get("minutes") is not None else DEFAULT_SHIFT_MINUTES,
        "job.minutes",
    )
    energy_cost = _normalize_nonneg_int(
        raw.get("energy_cost") if raw.get("energy_cost") is not None else DEFAULT_SHIFT_ENERGY_COST,
        "job.energy_cost",
    )
    mood_delta = _normalize_int_delta(
        raw.get("mood_delta") if raw.get("mood_delta") is not None else DEFAULT_SHIFT_MOOD_DELTA,
        "job.mood_delta",
    )
    hunger_delta = _normalize_int_delta(
        raw.get("hunger_delta") if raw.get("hunger_delta") is not None else DEFAULT_SHIFT_HUNGER_DELTA,
        "job.hunger_delta",
    )

    raw_venue = raw.get("venue_id")
    venue_id = _slugify(str(raw_venue)) if raw_venue is not None and str(raw_venue).strip() else None
    raw_room = raw.get("room_id")
    room_id = _slugify(str(raw_room)) if raw_room is not None and str(raw_room).strip() else None
    schedule_hint = str(raw.get("schedule_hint") or "").strip()

    job: dict[str, Any] = {
        "id": jid,
        "title": title,
        "venue_id": venue_id,
        "room_id": room_id,
        "pay": pay,
        "minutes": minutes,
        "energy_cost": energy_cost,
        "mood_delta": mood_delta,
        "hunger_delta": hunger_delta,
        "schedule_hint": schedule_hint,
    }
    for k, v in raw.items():
        if k not in _KNOWN_JOB_KEYS and k != "name":
            job[k] = v
    return job


# ---------------------------------------------------------------------------
# Load & Save (Read-Only Guarantee on Load)
# ---------------------------------------------------------------------------


def load_economy(sdir: Path) -> dict[str, Any]:
    """Read and normalize `scenarios/<slug>/sim/economy.yaml` if present; never creates files or directories."""
    epath = sim_economy_path(sdir)
    raw = _read_yaml(epath) if epath.exists() else {}
    if not isinstance(raw, dict):
        raw = {}

    currency = str(raw.get("currency") or DEFAULT_CURRENCY).strip() or DEFAULT_CURRENCY
    try:
        cash = normalize_money(raw.get("cash", 0), "cash")
    except ValueError:
        cash = 0

    raw_txs = raw.get("transactions")
    transactions: list[dict[str, Any]] = []
    if isinstance(raw_txs, list):
        for item in raw_txs:
            try:
                transactions.append(_normalize_transaction(item))
            except ValueError:
                continue
    if len(transactions) > DEFAULT_MAX_TRANSACTIONS:
        transactions = transactions[-DEFAULT_MAX_TRANSACTIONS:]

    raw_bills = raw.get("bills")
    bills: list[dict[str, Any]] = []
    seen_bills: set[str] = set()
    if isinstance(raw_bills, list):
        for item in raw_bills:
            norm = _normalize_bill(item)
            if norm["id"] not in seen_bills:
                seen_bills.add(norm["id"])
                bills.append(norm)
    elif isinstance(raw_bills, dict):
        for bk, bv in raw_bills.items():
            if not isinstance(bv, dict):
                continue
            norm = _normalize_bill(bv, fallback_id=str(bk))
            if norm["id"] not in seen_bills:
                seen_bills.add(norm["id"])
                bills.append(norm)

    raw_jobs = raw.get("jobs")
    jobs: list[dict[str, Any]] = []
    seen_jobs: set[str] = set()
    if isinstance(raw_jobs, list):
        for item in raw_jobs:
            norm = _normalize_job(item)
            if norm["id"] not in seen_jobs:
                seen_jobs.add(norm["id"])
                jobs.append(norm)
    elif isinstance(raw_jobs, dict):
        for jk, jv in raw_jobs.items():
            if not isinstance(jv, dict):
                continue
            norm = _normalize_job(jv, fallback_id=str(jk))
            if norm["id"] not in seen_jobs:
                seen_jobs.add(norm["id"])
                jobs.append(norm)

    out: dict[str, Any] = {
        "version": int(raw.get("version") or 1),
        "currency": currency,
        "cash": cash,
        "transactions": transactions,
        "bills": bills,
        "jobs": jobs,
    }
    for k, v in raw.items():
        if k not in _KNOWN_ROOT_KEYS:
            out[k] = v
    return out


def save_economy(sdir: Path, econ_data: dict[str, Any]) -> dict[str, Any]:
    """Persist normalized economy state to `scenarios/<slug>/sim/economy.yaml`, preserving extra keys."""
    currency = str(econ_data.get("currency") or DEFAULT_CURRENCY).strip() or DEFAULT_CURRENCY
    cash = normalize_money(econ_data.get("cash", 0), "cash")
    txs = [_normalize_transaction(t) for t in (econ_data.get("transactions") or [])]
    if len(txs) > DEFAULT_MAX_TRANSACTIONS:
        txs = txs[-DEFAULT_MAX_TRANSACTIONS:]
    bills = [_normalize_bill(b) for b in (econ_data.get("bills") or [])]
    jobs = [_normalize_job(j) for j in (econ_data.get("jobs") or [])]

    payload: dict[str, Any] = {
        "version": int(econ_data.get("version") or 1),
        "currency": currency,
        "cash": cash,
        "transactions": txs,
        "bills": bills,
        "jobs": jobs,
    }
    for k, v in econ_data.items():
        if k not in _KNOWN_ROOT_KEYS and not str(k).startswith("_"):
            payload[k] = v

    _write_yaml(sim_economy_path(sdir), payload)
    return load_economy(sdir)


def _append_transaction(
    econ_data: dict[str, Any],
    *,
    amount: int | float,
    category: str,
    memo: str,
    date_str: str | None,
    time_str: str | None,
    balance_after: int | float,
) -> dict[str, Any]:
    tx = {
        "date": str(date_str).strip() if date_str else None,
        "time": str(time_str).strip() if time_str else None,
        "amount": normalize_money(amount, "transaction.amount"),
        "category": str(category or "misc").strip() or "misc",
        "memo": str(memo or "").strip(),
        "balance_after": normalize_money(balance_after, "transaction.balance_after"),
    }
    txs = list(econ_data.get("transactions") or [])
    txs.append(tx)
    if len(txs) > DEFAULT_MAX_TRANSACTIONS:
        txs = txs[-DEFAULT_MAX_TRANSACTIONS:]
    econ_data["transactions"] = txs
    return tx


def _find_bill(bills: list[dict[str, Any]], query: str) -> tuple[int, dict[str, Any]] | None:
    clean = str(query or "").strip()
    if not clean:
        return None
    low = clean.lower()
    try:
        slug = _slugify(clean)
    except ValueError:
        slug = ""
    for idx, b in enumerate(bills):
        if b["id"] == slug or b["id"].lower() == low or b["name"].lower() == low:
            return idx, b
    return None


def _find_job(jobs: list[dict[str, Any]], query: str) -> tuple[int, dict[str, Any]] | None:
    clean = str(query or "").strip()
    if not clean:
        return None
    low = clean.lower()
    try:
        slug = _slugify(clean)
    except ValueError:
        slug = ""
    for idx, j in enumerate(jobs):
        if j["id"] == slug or j["id"].lower() == low or j["title"].lower() == low:
            return idx, j
    return None


# ---------------------------------------------------------------------------
# Deterministic Overdue Bill Evaluation & Consequence Clock Ticking
# ---------------------------------------------------------------------------


def evaluate_overdue_bills(
    sdir: Path,
    current_date: str | date_cls,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Evaluate unpaid bills against `current_date`, mark due/overdue, and tick consequence clocks in `state.yaml`.

    - Strictly idempotent via per-bill `last_overdue_tick_date` so repeated same-day calls never double-tick.
    - No-ops with ZERO disk writes when `lifesim`/`sim.economy` is disabled or `sim/economy.yaml` does not exist.
    """
    if not is_subtoggle_enabled(sdir, "economy"):
        return {
            "ok": True,
            "scenario": sdir.name,
            "enabled": False,
            "skipped": True,
            "skip_reason": "economy_disabled",
            "current_date": None,
            "due_bills": [],
            "overdue_bills": [],
            "clocks_ticked": [],
        }

    epath = sim_economy_path(sdir)
    if not epath.exists():
        return {
            "ok": True,
            "scenario": sdir.name,
            "enabled": True,
            "skipped": True,
            "skip_reason": "no_economy_file",
            "current_date": None,
            "due_bills": [],
            "overdue_bills": [],
            "clocks_ticked": [],
        }

    cur_dt = parse_iso_date(current_date)
    if cur_dt is None:
        return {
            "ok": False,
            "scenario": sdir.name,
            "enabled": True,
            "skipped": True,
            "error": f"Invalid current_date: {current_date!r}",
            "current_date": None,
            "due_bills": [],
            "overdue_bills": [],
            "clocks_ticked": [],
        }

    cur_str = cur_dt.isoformat()
    data = load_economy(sdir)
    bills = data.get("bills") or []
    if not bills:
        return {
            "ok": True,
            "scenario": sdir.name,
            "enabled": True,
            "skipped": False,
            "current_date": cur_str,
            "due_bills": [],
            "overdue_bills": [],
            "clocks_ticked": [],
        }

    currency = data["currency"]
    due_bills: list[dict[str, Any]] = []
    overdue_bills: list[dict[str, Any]] = []
    clocks_ticked: list[dict[str, Any]] = []
    econ_dirty = False
    state_dirty = False
    state_path = sdir / "state.yaml"
    state_cache: dict[str, Any] | None = None

    for bill in bills:
        if bill.get("status") == "paid":
            continue
        due_dt = parse_iso_date(bill.get("due_date"))
        if due_dt is None:
            continue

        if cur_dt < due_dt:
            if bill.get("status") != "upcoming":
                bill["status"] = "upcoming"
                econ_dirty = True
            continue

        if cur_dt == due_dt:
            if bill.get("status") != "due":
                bill["status"] = "due"
                econ_dirty = True
            due_bills.append(_enrich_bill(bill, cur_dt, currency))
            continue

        # cur_dt > due_dt -> overdue!
        if bill.get("status") != "overdue":
            bill["status"] = "overdue"
            econ_dirty = True

        last_tick_dt = parse_iso_date(bill.get("last_overdue_tick_date"))
        if last_tick_dt is None or last_tick_dt < cur_dt:
            base_dt = max(due_dt, last_tick_dt) if last_tick_dt is not None else due_dt
            delta = max(1, (cur_dt - base_dt).days)
            cname = str(bill.get("overdue_clock") or f"Overdue: {bill['name']}").strip()
            bill_segs = max(2, int(bill.get("clock_segments") or DEFAULT_OVERDUE_CLOCK_SEGMENTS))

            if state_cache is None:
                state_cache = _read_yaml(state_path)
            clocks = state_cache.setdefault("clocks", [])
            existing = next(
                (c for c in clocks if str(c.get("name", "")).lower() == cname.lower()),
                None,
            )
            if existing is not None:
                segs = max(2, int(existing.get("segments") or bill_segs))
                existing["segments"] = segs
                old_filled = int(existing.get("filled", 0))
                new_filled = max(0, min(segs, old_filled + delta))
                existing["filled"] = new_filled
            else:
                segs = bill_segs
                old_filled = 0
                new_filled = max(0, min(segs, delta))
                clocks.append({"name": cname, "filled": new_filled, "segments": segs})

            bill["last_overdue_tick_date"] = cur_str
            econ_dirty = True
            state_dirty = True
            clocks_ticked.append(
                {
                    "bill_id": bill["id"],
                    "bill_name": bill["name"],
                    "clock": cname,
                    "delta": delta,
                    "old_filled": old_filled,
                    "filled": new_filled,
                    "segments": segs,
                    "completed": new_filled >= segs,
                }
            )

        overdue_bills.append(_enrich_bill(bill, cur_dt, currency))

    if not dry_run:
        if state_dirty and state_cache is not None:
            _write_yaml(state_path, state_cache)
        if econ_dirty:
            save_economy(sdir, data)

    return {
        "ok": True,
        "scenario": sdir.name,
        "enabled": True,
        "skipped": False,
        "current_date": cur_str,
        "due_bills": due_bills,
        "overdue_bills": overdue_bills,
        "clocks_ticked": clocks_ticked,
    }


# ---------------------------------------------------------------------------
# Travel Hook Integration (Midnight Rollovers)
# ---------------------------------------------------------------------------


def _on_travel_evaluate_overdue_bills(event: dict[str, Any]) -> dict[str, Any] | None:
    """Travel hook callback: evaluate overdue bills when travel crosses midnight."""
    if not event.get("crossed_midnight") and int(event.get("days_elapsed") or 0) <= 0:
        return None
    sdir_raw = event.get("scenario_dir")
    if not sdir_raw:
        return None
    sdir = Path(str(sdir_raw))
    if not is_subtoggle_enabled(sdir, "economy"):
        return None
    clock = event.get("current_clock") or event.get("clock") or event.get("state") or {}
    new_date = str(clock.get("date") or "").strip() if isinstance(clock, dict) else ""
    if not new_date:
        return None
    res = evaluate_overdue_bills(sdir, new_date)
    if not (res.get("overdue_bills") or res.get("due_bills") or res.get("clocks_ticked")):
        return None
    return {
        "current_date": res["current_date"],
        "due_bills": res["due_bills"],
        "overdue_bills": res["overdue_bills"],
        "clocks_ticked": res["clocks_ticked"],
    }


def register_economy_travel_hook() -> None:
    """Register the midnight overdue-bills travel callback with `tavern_lite.sim.world_map` (idempotent)."""
    register_travel_hook(_on_travel_evaluate_overdue_bills)


register_economy_travel_hook()


# ---------------------------------------------------------------------------
# Internal Helpers for Work Shifts
# ---------------------------------------------------------------------------


def _run_slice_of_life_friction_roll(
    scenario_slug: str,
    vault_path: str | None = None,
) -> dict[str, Any] | None:
    """Attempt a Slice-of-Life friction roll via `tavern_lite.oracles.roll_oracle`."""
    from ..oracles import roll_oracle

    for table_candidate in (
        "slice_of_life_friction",
        "slice-of-life-friction.everyday_hiccup",
        "everyday_hiccup",
    ):
        try:
            rolled = roll_oracle(
                table_name=table_candidate,
                count=1,
                scenario=scenario_slug,
                vault_path=vault_path,
            )
            rolls = rolled.get("rolls") or []
            return {
                "table": rolled.get("table", table_candidate),
                "rolls": rolls,
                "prompt": rolls[0] if rolls else "",
            }
        except ValueError:
            continue
    return None


def _is_venue_mapped(map_data: dict[str, Any], venue_id: str) -> dict[str, Any] | None:
    target_slug = _slugify(venue_id)
    for loc in map_data.get("locations") or []:
        if loc.get("id") == target_slug or str(loc.get("name") or "").strip().lower() == venue_id.lower():
            return loc
    return None


# ---------------------------------------------------------------------------
# MCP Tools
# ---------------------------------------------------------------------------


@mcp.tool()
def get_economy_state(
    scenario: str,
    vault_path: str | None = None,
    recent_limit: int = 20,
) -> dict[str, Any]:
    """Return Life-Sim cash balance, upcoming/overdue bills, jobs, and recent transactions (read-only; never creates `sim/economy.yaml`)."""
    sdir = _scenario_dir(scenario, vault_path)
    lifesim_on = is_lifesim_enabled(sdir)
    econ_on = is_subtoggle_enabled(sdir, "economy")
    epath = sim_economy_path(sdir)
    exists = epath.exists()

    if not econ_on:
        return {
            "ok": True,
            "scenario": sdir.name,
            "enabled": False,
            "lifesim_enabled": lifesim_on,
            "exists": exists,
            "economy_path": str(epath) if exists else None,
            "currency": DEFAULT_CURRENCY,
            "cash": 0,
            "cash_formatted": format_money(0, DEFAULT_CURRENCY),
            "bills": [],
            "next_bill": None,
            "overdue_bills": [],
            "jobs": [],
            "transactions": [],
            "total_transactions": 0,
            "current_date": None,
        }

    data = load_economy(sdir)
    state = _read_yaml(sdir / "state.yaml")
    cur_dt = parse_iso_date(state.get("date"))
    cur_date_str = cur_dt.isoformat() if cur_dt is not None else None
    currency = data["currency"]

    enriched_bills = [_enrich_bill(b, cur_dt, currency) for b in data["bills"]]
    unpaid = [b for b in enriched_bills if b["status"] != "paid"]
    unpaid.sort(key=lambda b: (b["due_date"], b["id"]))
    overdue_bills = [b for b in unpaid if b["status"] == "overdue"]
    next_bill = unpaid[0] if unpaid else None

    limit = max(1, int(recent_limit)) if not isinstance(recent_limit, bool) else 20
    all_txs = data["transactions"]
    recent_txs = list(all_txs[-limit:])

    return {
        "ok": True,
        "scenario": sdir.name,
        "enabled": True,
        "lifesim_enabled": True,
        "exists": exists,
        "economy_path": str(epath) if exists else None,
        "currency": currency,
        "cash": data["cash"],
        "cash_formatted": format_money(data["cash"], currency),
        "bills": enriched_bills,
        "next_bill": next_bill,
        "overdue_bills": overdue_bills,
        "jobs": [dict(j) for j in data["jobs"]],
        "transactions": recent_txs,
        "total_transactions": len(all_txs),
        "current_date": cur_date_str,
    }


@mcp.tool()
def adjust_cash(
    scenario: str,
    delta: int | float,
    reason: str = "",
    category: str = "misc",
    allow_negative: bool = True,
    vault_path: str | None = None,
    currency: str | None = None,
) -> dict[str, Any]:
    """Adjust Life-Sim cash balance and append a transaction entry to `scenarios/<slug>/sim/economy.yaml`."""
    sdir = _scenario_dir(scenario, vault_path)
    _require_economy_enabled(sdir)

    clean_delta = normalize_money(delta, "delta")
    data = load_economy(sdir)
    if currency is not None and str(currency).strip():
        data["currency"] = str(currency).strip()
    cur = data["currency"]

    old_cash = normalize_money(data["cash"], "cash")
    new_cash = normalize_money(old_cash + clean_delta, "cash")
    if not allow_negative and new_cash < 0:
        raise ValueError(
            f"Insufficient funds: current balance is {format_money(old_cash, cur)}, "
            f"adjustment {format_money(clean_delta, cur)} would leave {format_money(new_cash, cur)}."
        )

    state = _read_yaml(sdir / "state.yaml")
    data["cash"] = new_cash
    tx = _append_transaction(
        data,
        amount=clean_delta,
        category=category,
        memo=reason,
        date_str=state.get("date"),
        time_str=state.get("time"),
        balance_after=new_cash,
    )
    saved = save_economy(sdir, data)

    return {
        "ok": True,
        "scenario": sdir.name,
        "currency": saved["currency"],
        "old_cash": old_cash,
        "delta": clean_delta,
        "cash": saved["cash"],
        "cash_formatted": format_money(saved["cash"], saved["currency"]),
        "transaction": tx,
        "total_transactions": len(saved["transactions"]),
        "economy_path": str(sim_economy_path(sdir)),
    }


@mcp.tool()
def add_bill(
    scenario: str,
    name: str,
    amount: int | float,
    due_date: str,
    recurrence: str = "monthly",
    bill_id: str | None = None,
    overdue_clock: str | None = None,
    clock_segments: int = DEFAULT_OVERDUE_CLOCK_SEGMENTS,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Create or update a recurring (`monthly`/`weekly`/`biweekly`) or one-time (`once`) bill in `sim/economy.yaml`."""
    sdir = _scenario_dir(scenario, vault_path)
    _require_economy_enabled(sdir)

    clean_name = str(name or "").strip()
    if not clean_name:
        raise ValueError("Bill name must not be empty.")
    bid = _slugify(str(bill_id or clean_name))
    clean_amount = normalize_money(amount, "amount")
    if clean_amount <= 0:
        raise ValueError(f"Bill amount must be > 0, got {amount!r}")
    clean_due = _normalize_iso_date_strict(due_date, "due_date")
    clean_rec = _normalize_recurrence(recurrence)
    if isinstance(clock_segments, bool) or not isinstance(clock_segments, (int, float)) or int(clock_segments) < 2:
        raise ValueError(f"clock_segments must be an integer >= 2, got {clock_segments!r}")
    segs = int(clock_segments)
    clock_name = (
        str(overdue_clock).strip()
        if overdue_clock is not None and str(overdue_clock).strip()
        else f"Overdue: {clean_name}"
    )

    data = load_economy(sdir)
    bills = list(data["bills"])
    existing_idx = next((i for i, b in enumerate(bills) if b["id"] == bid), None)
    existed = existing_idx is not None

    state = _read_yaml(sdir / "state.yaml")
    cur_dt = parse_iso_date(state.get("date"))

    base: dict[str, Any] = dict(bills[existing_idx]) if (existed and existing_idx is not None) else {}
    due_changed = base.get("due_date") != clean_due
    base.update(
        {
            "id": bid,
            "name": clean_name,
            "amount": clean_amount,
            "due_date": clean_due,
            "recurrence": clean_rec,
            "overdue_clock": clock_name,
            "clock_segments": segs,
        }
    )
    if not existed or due_changed or base.get("status") == "paid":
        base["status"] = "upcoming"
        base["last_overdue_tick_date"] = None
    eff_status, _, _ = _compute_bill_status_for_date(base, cur_dt)
    base["status"] = eff_status

    norm_bill = _normalize_bill(base)
    if existed and existing_idx is not None:
        bills[existing_idx] = norm_bill
    else:
        bills.append(norm_bill)

    data["bills"] = bills
    saved = save_economy(sdir, data)
    saved_bill = next(b for b in saved["bills"] if b["id"] == bid)

    return {
        "ok": True,
        "action": "updated" if existed else "created",
        "scenario": sdir.name,
        "bill": _enrich_bill(saved_bill, cur_dt, saved["currency"]),
        "total_bills": len(saved["bills"]),
        "economy_path": str(sim_economy_path(sdir)),
    }


@mcp.tool()
def pay_bill(
    scenario: str,
    bill_id: str,
    allow_negative: bool = False,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Pay an unpaid bill: validates cash (unless `allow_negative=True`), deducts cash, logs transaction, and marks paid or advances recurring `due_date`."""
    sdir = _scenario_dir(scenario, vault_path)
    _require_economy_enabled(sdir)

    data = load_economy(sdir)
    bills = list(data["bills"])
    found = _find_bill(bills, bill_id)
    if found is None:
        avail = ", ".join(b["id"] for b in bills) or "(none)"
        raise ValueError(f"Unknown bill '{bill_id}'. Available bills: {avail}")

    idx, bill = found
    bill = dict(bill)
    if bill.get("status") == "paid":
        raise ValueError(f"Bill '{bill['id']}' ({bill['name']}) is already paid.")

    cur = data["currency"]
    old_cash = normalize_money(data["cash"], "cash")
    amount = normalize_money(bill["amount"], "bill.amount")
    new_cash = normalize_money(old_cash - amount, "cash")
    if not allow_negative and new_cash < 0:
        raise ValueError(
            f"Insufficient cash to pay '{bill['name']}' ({format_money(amount, cur)}): "
            f"current balance is {format_money(old_cash, cur)}."
        )

    state_path = sdir / "state.yaml"
    state = _read_yaml(state_path)
    cur_dt = parse_iso_date(state.get("date"))
    previous_due = bill["due_date"]

    data["cash"] = new_cash
    tx = _append_transaction(
        data,
        amount=-amount,
        category="bill",
        memo=f"Paid bill: {bill['name']}",
        date_str=state.get("date"),
        time_str=state.get("time"),
        balance_after=new_cash,
    )

    if bill["recurrence"] == "once":
        bill["status"] = "paid"
        bill["last_overdue_tick_date"] = None
        next_due: str | None = None
    else:
        next_due = advance_due_date(bill["due_date"], bill["recurrence"])
        bill["due_date"] = next_due
        bill["last_overdue_tick_date"] = None
        bill["status"] = "upcoming"
        eff_status, _, _ = _compute_bill_status_for_date(bill, cur_dt)
        bill["status"] = eff_status

    bills[idx] = _normalize_bill(bill)
    data["bills"] = bills

    # Clear any active overdue consequence clock for this bill in state.yaml
    cleared_clock: str | None = None
    cname = str(bill.get("overdue_clock") or "").strip()
    if cname and isinstance(state.get("clocks"), list):
        orig_clocks = state["clocks"]
        remaining = [c for c in orig_clocks if str(c.get("name", "")).lower() != cname.lower()]
        if len(remaining) != len(orig_clocks):
            state["clocks"] = remaining
            _write_yaml(state_path, state)
            cleared_clock = cname

    saved = save_economy(sdir, data)
    saved_bill = next(b for b in saved["bills"] if b["id"] == bill["id"])

    return {
        "ok": True,
        "scenario": sdir.name,
        "bill": _enrich_bill(saved_bill, cur_dt, saved["currency"]),
        "previous_due_date": previous_due,
        "next_due_date": next_due,
        "amount_paid": amount,
        "currency": saved["currency"],
        "old_cash": old_cash,
        "cash": saved["cash"],
        "cash_formatted": format_money(saved["cash"], saved["currency"]),
        "transaction": tx,
        "cleared_clock": cleared_clock,
        "economy_path": str(sim_economy_path(sdir)),
    }


@mcp.tool()
def add_job(
    scenario: str,
    title: str,
    pay: int | float,
    venue_id: str | None = None,
    room_id: str | None = None,
    minutes: int = DEFAULT_SHIFT_MINUTES,
    energy_cost: int = DEFAULT_SHIFT_ENERGY_COST,
    mood_delta: int = DEFAULT_SHIFT_MOOD_DELTA,
    hunger_delta: int = DEFAULT_SHIFT_HUNGER_DELTA,
    job_id: str | None = None,
    schedule_hint: str = "",
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Create or update a job definition in `scenarios/<slug>/sim/economy.yaml`."""
    sdir = _scenario_dir(scenario, vault_path)
    _require_economy_enabled(sdir)

    clean_title = str(title or "").strip()
    if not clean_title:
        raise ValueError("Job title must not be empty.")
    jid = _slugify(str(job_id or clean_title))

    data = load_economy(sdir)
    jobs = list(data["jobs"])
    existing_idx = next((i for i, j in enumerate(jobs) if j["id"] == jid), None)
    existed = existing_idx is not None

    base = dict(jobs[existing_idx]) if (existed and existing_idx is not None) else {}
    base.update(
        {
            "id": jid,
            "title": clean_title,
            "venue_id": venue_id,
            "room_id": room_id,
            "pay": pay,
            "minutes": minutes,
            "energy_cost": energy_cost,
            "mood_delta": mood_delta,
            "hunger_delta": hunger_delta,
            "schedule_hint": schedule_hint,
        }
    )
    norm_job = _normalize_job(base)
    if existed and existing_idx is not None:
        jobs[existing_idx] = norm_job
    else:
        jobs.append(norm_job)

    data["jobs"] = jobs
    saved = save_economy(sdir, data)
    saved_job = next(j for j in saved["jobs"] if j["id"] == jid)

    return {
        "ok": True,
        "action": "updated" if existed else "created",
        "scenario": sdir.name,
        "job": saved_job,
        "total_jobs": len(saved["jobs"]),
        "economy_path": str(sim_economy_path(sdir)),
    }


@mcp.tool()
def work_shift(
    scenario: str,
    job_id: str,
    mode: str = "fast_skip",
    friction_roll: bool = False,
    vault_path: str | None = None,
) -> dict[str, Any]:
    """Work a shift in `fast_skip` (0-token deterministic clock/pay/needs/friction/bills) or `play` (travel + presence + interactive scene dispatch) mode."""
    sdir = _scenario_dir(scenario, vault_path)
    _require_economy_enabled(sdir)

    norm_mode = str(mode or "fast_skip").strip().lower().replace("-", "_")
    if norm_mode not in VALID_SHIFT_MODES:
        raise ValueError(
            f"Invalid work_shift mode {mode!r}. Expected one of: {', '.join(VALID_SHIFT_MODES)}."
        )

    data = load_economy(sdir)
    found = _find_job(data["jobs"], job_id)
    if found is None:
        avail = ", ".join(j["id"] for j in data["jobs"]) or "(none)"
        raise ValueError(f"Unknown job '{job_id}'. Available jobs: {avail}")
    _, job = found
    job = dict(job)
    cur = data["currency"]

    if norm_mode == "fast_skip":
        state_path = sdir / "state.yaml"
        state = _read_yaml(state_path)
        prev_clock = {
            "date": state.get("date"),
            "day_of_week": state.get("day_of_week"),
            "time": state.get("time") or "09:00",
        }

        clock_res = advance_world_clock(
            prev_clock["date"],
            prev_clock["day_of_week"],
            prev_clock["time"],
            int(job["minutes"]),
        )
        if clock_res["date"] is not None:
            state["date"] = clock_res["date"]
        if clock_res["day_of_week"] is not None:
            state["day_of_week"] = clock_res["day_of_week"]
        state["time"] = clock_res["time"]
        _write_yaml(state_path, state)

        new_clock = {
            "date": state.get("date"),
            "day_of_week": state.get("day_of_week"),
            "time": state.get("time"),
        }

        # Pay cash + log transaction
        old_cash = normalize_money(data["cash"], "cash")
        pay_amount = normalize_money(job["pay"], "job.pay")
        new_cash = normalize_money(old_cash + pay_amount, "cash")
        data["cash"] = new_cash
        tx = _append_transaction(
            data,
            amount=pay_amount,
            category="work",
            memo=f"Work shift: {job['title']}",
            date_str=new_clock["date"],
            time_str=new_clock["time"],
            balance_after=new_cash,
        )
        saved = save_economy(sdir, data)

        # Tick needs if sim.needs is enabled
        needs_tick: dict[str, Any] | None = None
        if is_subtoggle_enabled(sdir, "needs"):
            from .needs import tick_needs_for_shift

            needs_tick = tick_needs_for_shift(
                sdir,
                minutes=int(job["minutes"]),
                energy_cost=int(job["energy_cost"]),
                mood_delta=int(job["mood_delta"]),
                hunger_delta=int(job["hunger_delta"]),
                shift_name=job["title"],
            )

        # Optional Slice-of-Life friction roll
        friction_res: dict[str, Any] | None = None
        if friction_roll:
            friction_res = _run_slice_of_life_friction_roll(sdir.name, vault_path=vault_path)

        # Evaluate overdue bills if midnight crossed
        overdue_eval: dict[str, Any] | None = None
        if clock_res["crossed_midnight"] and new_clock["date"]:
            overdue_eval = evaluate_overdue_bills(sdir, new_clock["date"])

        return {
            "ok": True,
            "scenario": sdir.name,
            "mode": "fast_skip",
            "job": job,
            "pay": pay_amount,
            "currency": saved["currency"],
            "old_cash": old_cash,
            "cash": saved["cash"],
            "cash_formatted": format_money(saved["cash"], saved["currency"]),
            "transaction": tx,
            "minutes_elapsed": clock_res["minutes_elapsed"],
            "days_elapsed": clock_res["days_elapsed"],
            "crossed_midnight": clock_res["crossed_midnight"],
            "previous_clock": prev_clock,
            "clock": new_clock,
            "needs_tick": needs_tick,
            "friction_roll": friction_res,
            "overdue_bills_eval": overdue_eval,
        }

    # mode == "play": move/travel to job venue, evaluate here_now presence, return interactive dispatch payload
    travel_res: dict[str, Any] | None = None
    venue_id = job.get("venue_id")
    room_id = job.get("room_id")

    if venue_id:
        did_travel = False
        if is_subtoggle_enabled(sdir, "map") and sim_map_path(sdir).exists():
            map_data = load_world_map(sdir)
            if _is_venue_mapped(map_data, venue_id) is not None:
                travel_res = travel_to(
                    scenario=sdir.name,
                    destination=venue_id,
                    room=room_id,
                    force=True,
                    vault_path=vault_path,
                )
                did_travel = True

        if not did_travel:
            state_path = sdir / "state.yaml"
            state = _read_yaml(state_path)
            venue_label = venue_id.replace("-", " ").title()
            room_label = room_id.replace("-", " ").title() if room_id else None
            state["location"] = f"{venue_label} — {room_label}" if room_label else venue_label
            state["location_id"] = venue_id
            state["room"] = room_label
            state["room_id"] = room_id
            _write_yaml(state_path, state)

    state = _read_yaml(sdir / "state.yaml")
    clock = {
        "date": state.get("date"),
        "day_of_week": state.get("day_of_week"),
        "time": state.get("time") or "09:00",
    }

    here_now: list[dict[str, Any]] = []
    if is_subtoggle_enabled(sdir, "schedules"):
        from .schedules import evaluate_presence_snapshot

        snap = evaluate_presence_snapshot(sdir, state=state)
        here_now = list(snap.get("here_now") or [])

    friction_res = _run_slice_of_life_friction_roll(sdir.name, vault_path=vault_path) if friction_roll else None

    loc_label = str(state.get("location") or (venue_id.replace("-", " ").title() if venue_id else "workplace"))
    clock_bits = [b for b in (clock.get("day_of_week"), clock.get("time")) if b]
    clock_str = " ".join(clock_bits) if clock_bits else "now"
    pay_str = format_money(job["pay"], cur)
    hrs_val = round(int(job["minutes"]) / 60.0, 2)
    dur_str = f"{int(hrs_val)}h" if float(hrs_val).is_integer() else f"{hrs_val:g}h"

    present_names = [str(n.get("name") or n.get("slug")) for n in here_now if n.get("name") or n.get("slug")]
    present_clause = f" Present on-site: {', '.join(present_names)}." if present_names else ""
    friction_clause = (
        f" Shift friction spark: {friction_res['prompt']}."
        if friction_res and friction_res.get("prompt")
        else ""
    )
    dispatch_prompt = (
        f"[HUD] ({sdir.name}) Play out a live work shift: {job['title']} at {loc_label} "
        f"({clock_str}, {dur_str} shift, pay {pay_str}).{present_clause}{friction_clause} "
        f"Start the shift scene in-character; settle shift pay ({pay_str}) and needs when the shift wraps."
    )

    return {
        "ok": True,
        "scenario": sdir.name,
        "mode": "play",
        "job": job,
        "location": state.get("location"),
        "location_id": state.get("location_id"),
        "room": state.get("room"),
        "room_id": state.get("room_id"),
        "travel": travel_res,
        "clock": clock,
        "here_now": here_now,
        "friction_roll": friction_res,
        "dispatch_prompt": dispatch_prompt,
    }
