"""Lightweight JSON persistence layer for monthly salary, expenses, and EMIs.

Designed with simple functions so swapping JSON for SQLite later only requires
updating this module.
"""

from __future__ import annotations

import calendar
import copy
import json
import math
import uuid
from datetime import date as date_cls, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from zerodha import DEFAULT_SNAPSHOT_PATH, load_cached_snapshot
from db_supabase import (
    is_supabase_enabled,
    sb_list_undo,
    sb_load_state,
    sb_load_zerodha_snapshot,
    sb_pop_undo,
    sb_push_undo,
    sb_save_state,
    sb_save_zerodha_snapshot,
)

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
STATE_PATH = DATA_DIR / "finance_state.json"
HISTORY_PATH = DATA_DIR / "finance_history.json"
MAX_UNDO_HISTORY = 20

EXPENSE_CATEGORIES = [
    "Housing",
    "EMI",
    "Food & Dining",
    "Groceries",
    "Transport",
    "Utilities",
    "Subscriptions",
    "Shopping",
    "Health",
    "Other",
]


def default_mock_state() -> Dict[str, Any]:
    """Realistic editable mock monthly finances (INR) for testing."""
    month_label = datetime.now().strftime("%Y-%m")
    return {
        "month": month_label,
        "monthly_salary": 120000.0,
        "bank_balance": 185000.0,
        "monthly_savings_target": 25000.0,
        "notes": "Mock sample data — edit anytime from the web app.",
        "updated_at_utc": datetime.now(timezone.utc).isoformat(),
        "expenses": [
            {
                "id": "exp_rent",
                "title": "Apartment Rent",
                "category": "Housing",
                "amount": 28000.0,
                "kind": "fixed",
                "date": f"{month_label}-01",
            },
            {
                "id": "exp_groceries",
                "title": "Groceries & Essentials",
                "category": "Groceries",
                "amount": 8500.0,
                "kind": "variable",
                "date": f"{month_label}-05",
            },
            {
                "id": "exp_utilities",
                "title": "Electricity, Water & Fiber",
                "category": "Utilities",
                "amount": 3800.0,
                "kind": "fixed",
                "date": f"{month_label}-07",
            },
            {
                "id": "exp_dining",
                "title": "Dining & Coffee",
                "category": "Food & Dining",
                "amount": 5200.0,
                "kind": "variable",
                "date": f"{month_label}-12",
            },
            {
                "id": "exp_transport",
                "title": "Fuel & Cab Rides",
                "category": "Transport",
                "amount": 4100.0,
                "kind": "variable",
                "date": f"{month_label}-14",
            },
            {
                "id": "exp_subs",
                "title": "Streaming & Cloud Apps",
                "category": "Subscriptions",
                "amount": 1499.0,
                "kind": "fixed",
                "date": f"{month_label}-15",
            },
        ],
        "emis": [
            {
                "id": "emi_car",
                "name": "Car Loan EMI",
                "lender": "HDFC Bank",
                "monthly_amount": 16500.0,
                "emi_day": 5,
                "interest_rate": 8.9,
                "remaining_months": 28,
                "remaining_principal": 418000.0,
            },
            {
                "id": "emi_laptop",
                "name": "No-Cost Laptop EMI",
                "lender": "ICICI Card",
                "monthly_amount": 6500.0,
                "emi_day": 25,
                "interest_rate": 0.0,
                "remaining_months": 5,
                "remaining_principal": 32500.0,
            },
        ],
        "goals": [
            {
                "id": "goal_bike_acc",
                "name": "Bike Accessory",
                "target_amount": 30000.0,
                "saved_amount": 7500.0,
                "monthly_contribution": 7500.0,
                "target_months": 3,
                "priority": "medium",
                "risk_preference": "low",
                "vehicle": "Bank RD / Sweep-in FD",
                "status": "active",
                "notes": "Short-term purchase — keep capital safe and liquid.",
            },
        ],
    }


def storage_backend_name() -> str:
    return "supabase" if is_supabase_enabled() else "local_json"


def is_demo_mode() -> bool:
    import os
    return os.getenv("DEMO_MODE", "false").strip().lower() in {"1", "true", "yes"}


def demo_zerodha_snapshot() -> Dict[str, Any]:
    """Synthetic Zerodha portfolio used when DEMO_MODE=true on public showcase."""
    return {
        "synced_at_utc": datetime.now(timezone.utc).isoformat(),
        "demo": True,
        "summary": {
            "total_invested": 125000.0,
            "total_current": 134850.0,
            "total_pnl": 9850.0,
            "available_cash": 12400.0,
            "active_monthly_sip_total": 10000.0,
            "all_prices_available": True,
        },
        "equity_holdings": {
            "count": 2,
            "total_invested": 55000.0,
            "total_current": 59950.0,
            "total_pnl": 4950.0,
            "items": [
                {
                    "tradingsymbol": "INFY",
                    "exchange": "NSE",
                    "quantity": 20,
                    "average_price": 1500.0,
                    "last_price": 1625.0,
                    "invested_value": 30000.0,
                    "current_value": 32500.0,
                    "pnl": 2500.0,
                },
                {
                    "tradingsymbol": "HDFCBANK",
                    "exchange": "NSE",
                    "quantity": 15,
                    "average_price": 1666.67,
                    "last_price": 1830.0,
                    "invested_value": 25000.0,
                    "current_value": 27450.0,
                    "pnl": 2450.0,
                },
            ],
        },
        "mutual_fund_holdings": {
            "count": 2,
            "total_invested": 70000.0,
            "total_current": 74900.0,
            "total_pnl": 4900.0,
            "all_prices_available": True,
            "items": [
                {
                    "fund": "Sample Nifty 50 Index Fund - Direct Growth",
                    "tradingsymbol": "DEMO_NIFTY50",
                    "folio": "DEMO001",
                    "quantity": 200.0,
                    "average_price": 200.0,
                    "last_price": 216.0,
                    "nav_date": "Demo",
                    "nav_source": "DEMO",
                    "invested_value": 40000.0,
                    "current_value": 43200.0,
                    "pnl": 3200.0,
                    "price_available": True,
                },
                {
                    "fund": "Sample Flexi Cap Fund - Direct Growth",
                    "tradingsymbol": "DEMO_FLEXICAP",
                    "folio": "DEMO002",
                    "quantity": 300.0,
                    "average_price": 100.0,
                    "last_price": 105.67,
                    "nav_date": "Demo",
                    "nav_source": "DEMO",
                    "invested_value": 30000.0,
                    "current_value": 31700.0,
                    "pnl": 1700.0,
                    "price_available": True,
                },
            ],
        },
        "mutual_fund_sips": {
            "count": 2,
            "active_monthly_total": 10000.0,
            "items": [
                {
                    "fund": "Sample Nifty 50 Index Fund - Direct Growth",
                    "tradingsymbol": "DEMO_NIFTY50",
                    "status": "ACTIVE",
                    "frequency": "monthly",
                    "instalment_amount": 6000.0,
                    "instalment_day": 5,
                },
                {
                    "fund": "Sample Flexi Cap Fund - Direct Growth",
                    "tradingsymbol": "DEMO_FLEXICAP",
                    "status": "ACTIVE",
                    "frequency": "monthly",
                    "instalment_amount": 4000.0,
                    "instalment_day": 10,
                },
            ],
        },
    }


def get_active_zerodha_snapshot() -> Optional[Dict[str, Any]]:
    if is_demo_mode():
        return demo_zerodha_snapshot()
    if is_supabase_enabled():
        try:
            snap = sb_load_zerodha_snapshot()
            if snap:
                return snap
        except Exception:
            pass
    return load_cached_snapshot(DEFAULT_SNAPSHOT_PATH)


def save_active_zerodha_snapshot(snapshot: Dict[str, Any]) -> None:
    if is_supabase_enabled():
        sb_save_zerodha_snapshot(snapshot)
    try:
        DEFAULT_SNAPSHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = DEFAULT_SNAPSHOT_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
        tmp.replace(DEFAULT_SNAPSHOT_PATH)
    except Exception:
        pass


def load_state() -> Dict[str, Any]:
    if is_supabase_enabled():
        data = sb_load_state()
        if data is None:
            data = default_mock_state()
            sb_save_state(data)
        return data
    if not STATE_PATH.exists():
        state = default_mock_state()
        save_state(state)
        return state
    return json.loads(STATE_PATH.read_text(encoding="utf-8"))


def save_state(state: Dict[str, Any]) -> Dict[str, Any]:
    state["updated_at_utc"] = datetime.now(timezone.utc).isoformat()
    if is_supabase_enabled():
        return sb_save_state(state)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(STATE_PATH)
    return state


def reset_mock_state() -> Dict[str, Any]:
    state = load_state()
    _push_undo_snapshot(state, "Reset to sample mock data")
    return save_state(default_mock_state())


def _load_history() -> List[Dict[str, Any]]:
    if not HISTORY_PATH.exists():
        return []
    try:
        data = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_history(history: List[Dict[str, Any]]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = HISTORY_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(history[-MAX_UNDO_HISTORY:], indent=2), encoding="utf-8")
    tmp.replace(HISTORY_PATH)


def _push_undo_snapshot(state: Dict[str, Any], action: str) -> None:
    if is_supabase_enabled():
        sb_push_undo(action, copy.deepcopy(state), max_history=MAX_UNDO_HISTORY)
        return
    history = _load_history()
    history.append(
        {
            "action": action,
            "saved_at_utc": datetime.now(timezone.utc).isoformat(),
            "state": copy.deepcopy(state),
        }
    )
    _save_history(history)


def undo_last_state_change() -> Optional[Dict[str, Any]]:
    """Restore the most recent saved state snapshot from the undo stack."""
    if is_supabase_enabled():
        entry = sb_pop_undo()
        if entry is None:
            return None
        save_state(entry["state"])
        return {
            "undone_action": entry.get("action", "Last change"),
            "saved_at_utc": entry.get("saved_at_utc"),
            "remaining_undo_steps": entry.get("remaining_undo_steps", 0),
        }
    history = _load_history()
    if not history:
        return None
    entry = history.pop()
    _save_history(history)
    save_state(entry["state"])
    return {
        "undone_action": entry.get("action", "Last change"),
        "saved_at_utc": entry.get("saved_at_utc"),
        "remaining_undo_steps": len(history),
    }


def get_undo_history_summary(limit: int = 5) -> List[Dict[str, Any]]:
    if is_supabase_enabled():
        return sb_list_undo(limit=limit)
    history = _load_history()
    return [
        {"action": h.get("action"), "saved_at_utc": h.get("saved_at_utc")}
        for h in reversed(history[-limit:])
    ]


def _match_items(items: List[Dict[str, Any]], identifier: str, label_key: str) -> List[Dict[str, Any]]:
    q = str(identifier or "").strip().lower()
    if not q:
        return []
    exact_id = [i for i in items if str(i.get("id") or "").lower() == q]
    if exact_id:
        return exact_id
    exact_name = [i for i in items if str(i.get(label_key) or "").strip().lower() == q]
    if exact_name:
        return exact_name
    return [i for i in items if q in str(i.get(label_key) or "").lower()]


def _clamp_emi_day(day: Any) -> int:
    try:
        d = int(day)
    except (TypeError, ValueError):
        return 5
    return max(1, min(31, d))


def _emi_due_date_for_month(month_str: str, emi_day: int) -> Optional[date_cls]:
    try:
        year_s, mon_s = str(month_str).split("-")[:2]
        year, mon = int(year_s), int(mon_s)
        last_day = calendar.monthrange(year, mon)[1]
        return date_cls(year, mon, min(_clamp_emi_day(emi_day), last_day))
    except Exception:
        return None


def sync_due_emis_for_month(
    reference_date: Optional[date_cls] = None,
    state: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Auto-log or sync active EMIs whose due date in state['month'] has passed.

    Idempotent: updates an existing auto-posted entry if the EMI was edited,
    and removes it if its due date was moved into the future.
    Returns the list of newly posted expense entries.
    """
    state = state if state is not None else load_state()
    today = reference_date or date_cls.today()
    month_str = str(state.get("month") or today.strftime("%Y-%m"))
    expenses = state.setdefault("expenses", [])
    emis = state.get("emis", [])

    posted_by_key: Dict[tuple, Dict[str, Any]] = {
        (e.get("emi_id"), e.get("emi_month")): e
        for e in expenses
        if e.get("source") == "emi_auto" and e.get("emi_id")
    }

    newly_posted: List[Dict[str, Any]] = []
    mutated = False
    to_remove_ids: set = set()

    for emi in emis:
        if emi.get("emi_day") is None:
            emi["emi_day"] = 5
            mutated = True
        emi_id = emi.get("id")
        if not emi_id:
            continue
        due_dt = _emi_due_date_for_month(month_str, emi.get("emi_day", 5))
        if due_dt is None:
            continue

        expected_title = f"{emi.get('name', 'Loan')} (Auto EMI)"
        expected_amount = round(float(emi.get("monthly_amount") or 0.0), 2)
        expected_date = due_dt.isoformat()
        expected_note = f"Auto-posted for EMI due day {emi.get('emi_day')} ({emi.get('lender', 'Bank')})"

        existing = posted_by_key.get((emi_id, month_str))
        if due_dt > today:
            # Due date moved to the future — unpost so it shows as Upcoming again
            if existing is not None:
                to_remove_ids.add(existing.get("id"))
                mutated = True
            continue

        if existing is not None:
            if (
                existing.get("title") != expected_title
                or float(existing.get("amount") or 0.0) != expected_amount
                or existing.get("date") != expected_date
                or existing.get("note") != expected_note
            ):
                existing["title"] = expected_title
                existing["amount"] = expected_amount
                existing["date"] = expected_date
                existing["note"] = expected_note
                mutated = True
            continue

        entry = {
            "id": f"exp_emi_{emi_id}_{month_str.replace('-', '')}",
            "title": expected_title,
            "category": "EMI",
            "amount": expected_amount,
            "kind": "fixed",
            "date": expected_date,
            "source": "emi_auto",
            "emi_id": emi_id,
            "emi_month": month_str,
            "note": expected_note,
        }
        expenses.insert(0, entry)
        posted_by_key[(emi_id, month_str)] = entry
        newly_posted.append(entry)
        mutated = True

    if to_remove_ids:
        state["expenses"] = [e for e in expenses if e.get("id") not in to_remove_ids]

    if mutated:
        save_state(state)

    return newly_posted


def update_salary_settings(
    monthly_salary: Optional[float] = None,
    bank_balance: Optional[float] = None,
    monthly_savings_target: Optional[float] = None,
    month: Optional[str] = None,
) -> Dict[str, Any]:
    state = load_state()
    _push_undo_snapshot(state, "Update salary / balance / savings target")
    if monthly_salary is not None:
        state["monthly_salary"] = round(max(0.0, float(monthly_salary)), 2)
    if bank_balance is not None:
        state["bank_balance"] = round(float(bank_balance), 2)
    if monthly_savings_target is not None:
        state["monthly_savings_target"] = round(max(0.0, float(monthly_savings_target)), 2)
    if month is not None and month.strip():
        state["month"] = month.strip()
    save_state(state)
    # Automatically post any EMIs whose due date has already passed this month
    sync_due_emis_for_month()
    return load_state()


def add_expense_item(
    title: str,
    amount: float,
    category: str = "Other",
    kind: str = "variable",
    date: Optional[str] = None,
) -> Dict[str, Any]:
    state = load_state()
    _push_undo_snapshot(state, f"Add expense '{title.strip()}' (₹{round(float(amount), 2):,.2f})")
    cat = category if category in EXPENSE_CATEGORIES else "Other"
    entry_kind = kind if kind in {"fixed", "variable"} else "variable"
    item = {
        "id": f"exp_{uuid.uuid4().hex[:8]}",
        "title": title.strip(),
        "category": cat,
        "amount": round(float(amount), 2),
        "kind": entry_kind,
        "date": (date or datetime.now().strftime("%Y-%m-%d")).strip(),
    }
    state.setdefault("expenses", []).insert(0, item)
    save_state(state)
    return item


def update_expense_item(
    identifier: str,
    title: Optional[str] = None,
    amount: Optional[float] = None,
    category: Optional[str] = None,
    kind: Optional[str] = None,
    date: Optional[str] = None,
) -> Dict[str, Any]:
    state = load_state()
    matches = _match_items(state.get("expenses", []), identifier, "title")
    if not matches:
        return {"error": f"No expense found matching '{identifier}'."}
    if len(matches) > 1:
        return {
            "error": f"Multiple expenses match '{identifier}'. Please specify the exact id.",
            "matches": [{"id": m["id"], "title": m["title"], "amount": m["amount"]} for m in matches],
        }
    target = matches[0]
    _push_undo_snapshot(state, f"Update expense '{target['title']}' (₹{target['amount']:,.2f})")
    if title is not None and title.strip():
        target["title"] = title.strip()
    if amount is not None:
        if float(amount) <= 0:
            return {"error": "Amount must be greater than 0."}
        target["amount"] = round(float(amount), 2)
    if category is not None:
        target["category"] = category if category in EXPENSE_CATEGORIES else "Other"
    if kind is not None and kind in {"fixed", "variable"}:
        target["kind"] = kind
    if date is not None and date.strip():
        target["date"] = date.strip()
    save_state(state)
    return {"updated": target}


def delete_expense_by_identifier(identifier: str) -> Dict[str, Any]:
    state = load_state()
    matches = _match_items(state.get("expenses", []), identifier, "title")
    if not matches:
        return {"error": f"No expense found matching '{identifier}'."}
    if len(matches) > 1:
        return {
            "error": f"Multiple expenses match '{identifier}'. Please specify the exact id.",
            "matches": [{"id": m["id"], "title": m["title"], "amount": m["amount"]} for m in matches],
        }
    target = matches[0]
    _push_undo_snapshot(state, f"Delete expense '{target['title']}' (₹{target['amount']:,.2f})")
    state["expenses"] = [e for e in state.get("expenses", []) if e.get("id") != target["id"]]
    save_state(state)
    return {"deleted": target}


def delete_expense_item(expense_id: str) -> bool:
    state = load_state()
    target = next((e for e in state.get("expenses", []) if e.get("id") == expense_id), None)
    if not target:
        return False
    _push_undo_snapshot(state, f"Delete expense '{target['title']}' (₹{target['amount']:,.2f})")
    state["expenses"] = [e for e in state.get("expenses", []) if e.get("id") != expense_id]
    save_state(state)
    return True


def add_emi_item(
    name: str,
    monthly_amount: float,
    lender: str = "",
    interest_rate: float = 0.0,
    remaining_months: int = 12,
    remaining_principal: float = 0.0,
    emi_day: int = 5,
) -> Dict[str, Any]:
    state = load_state()
    _push_undo_snapshot(state, f"Add EMI '{name.strip()}' (₹{round(float(monthly_amount), 2):,.2f}/mo)")
    item = {
        "id": f"emi_{uuid.uuid4().hex[:8]}",
        "name": name.strip(),
        "lender": lender.strip() or "Bank",
        "monthly_amount": round(float(monthly_amount), 2),
        "emi_day": _clamp_emi_day(emi_day),
        "interest_rate": round(max(0.0, float(interest_rate)), 2),
        "remaining_months": max(0, int(remaining_months)),
        "remaining_principal": round(max(0.0, float(remaining_principal)), 2),
    }
    state.setdefault("emis", []).append(item)
    save_state(state)
    sync_due_emis_for_month()
    return item


def update_emi_item(
    identifier: str,
    name: Optional[str] = None,
    monthly_amount: Optional[float] = None,
    lender: Optional[str] = None,
    interest_rate: Optional[float] = None,
    remaining_months: Optional[int] = None,
    remaining_principal: Optional[float] = None,
    emi_day: Optional[int] = None,
) -> Dict[str, Any]:
    state = load_state()
    matches = _match_items(state.get("emis", []), identifier, "name")
    if not matches:
        return {"error": f"No EMI/loan found matching '{identifier}'."}
    if len(matches) > 1:
        return {
            "error": f"Multiple EMIs match '{identifier}'. Please specify the exact id.",
            "matches": [{"id": m["id"], "name": m["name"], "monthly_amount": m["monthly_amount"]} for m in matches],
        }
    target = matches[0]
    _push_undo_snapshot(state, f"Update EMI '{target['name']}' (₹{target['monthly_amount']:,.2f}/mo)")
    if name is not None and name.strip():
        target["name"] = name.strip()
    if monthly_amount is not None:
        if float(monthly_amount) <= 0:
            return {"error": "Monthly EMI amount must be greater than 0."}
        target["monthly_amount"] = round(float(monthly_amount), 2)
    if lender is not None and lender.strip():
        target["lender"] = lender.strip()
    if interest_rate is not None:
        target["interest_rate"] = round(max(0.0, float(interest_rate)), 2)
    if remaining_months is not None:
        target["remaining_months"] = max(0, int(remaining_months))
    if remaining_principal is not None:
        target["remaining_principal"] = round(max(0.0, float(remaining_principal)), 2)
    if emi_day is not None:
        target["emi_day"] = _clamp_emi_day(emi_day)
    save_state(state)
    sync_due_emis_for_month()
    return {"updated": target}


def delete_emi_by_identifier(identifier: str) -> Dict[str, Any]:
    state = load_state()
    matches = _match_items(state.get("emis", []), identifier, "name")
    if not matches:
        return {"error": f"No EMI/loan found matching '{identifier}'."}
    if len(matches) > 1:
        return {
            "error": f"Multiple EMIs match '{identifier}'. Please specify the exact id.",
            "matches": [{"id": m["id"], "name": m["name"], "monthly_amount": m["monthly_amount"]} for m in matches],
        }
    target = matches[0]
    _push_undo_snapshot(state, f"Delete EMI '{target['name']}' (₹{target['monthly_amount']:,.2f}/mo)")
    state["emis"] = [e for e in state.get("emis", []) if e.get("id") != target["id"]]
    save_state(state)
    return {"deleted": target}


def delete_emi_item(emi_id: str) -> bool:
    state = load_state()
    target = next((e for e in state.get("emis", []) if e.get("id") == emi_id), None)
    if not target:
        return False
    _push_undo_snapshot(state, f"Delete EMI '{target['name']}' (₹{target['monthly_amount']:,.2f}/mo)")
    state["emis"] = [e for e in state.get("emis", []) if e.get("id") != emi_id]
    save_state(state)
    return True


def _enrich_goal(goal: Dict[str, Any]) -> Dict[str, Any]:
    target = float(goal.get("target_amount") or 0.0)
    saved = float(goal.get("saved_amount") or 0.0)
    monthly = float(goal.get("monthly_contribution") or 0.0)
    remaining = max(0.0, target - saved)
    progress_pct = round(min(100.0, (saved / target) * 100.0), 1) if target > 0 else 0.0
    est_months = math.ceil(remaining / monthly) if (remaining > 0 and monthly > 0) else (0 if remaining == 0 else None)
    return {
        **goal,
        "target_amount": round(target, 2),
        "saved_amount": round(saved, 2),
        "monthly_contribution": round(monthly, 2),
        "remaining_amount": round(remaining, 2),
        "progress_percent": progress_pct,
        "estimated_months_left": est_months,
    }


def list_goals(state: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    s = state if state is not None else load_state()
    return [_enrich_goal(g) for g in s.get("goals", [])]


def add_goal_item(
    name: str,
    target_amount: float,
    target_months: int = 6,
    saved_amount: float = 0.0,
    monthly_contribution: Optional[float] = None,
    priority: str = "medium",
    risk_preference: str = "low",
    vehicle: str = "",
    notes: str = "",
) -> Dict[str, Any]:
    state = load_state()
    target = round(max(1.0, float(target_amount)), 2)
    saved = round(max(0.0, float(saved_amount)), 2)
    remaining = max(0.0, target - saved)
    months = max(1, int(target_months))
    if monthly_contribution is None:
        monthly = round(math.ceil(remaining / months), 2) if remaining > 0 else 0.0
    else:
        monthly = round(max(0.0, float(monthly_contribution)), 2)

    prio = priority.lower() if str(priority).lower() in {"high", "medium", "low"} else "medium"
    risk = risk_preference.lower() if str(risk_preference).lower() in {"low", "moderate", "high"} else "low"
    default_vehicle = (
        "Bank RD / Sweep-in FD"
        if risk == "low"
        else ("Hybrid / Balanced Advantage Fund" if risk == "moderate" else "Nifty 50 / Flexi Cap Index Fund")
    )

    _push_undo_snapshot(state, f"Add savings goal '{name.strip()}' (₹{target:,.2f})")
    item = {
        "id": f"goal_{uuid.uuid4().hex[:8]}",
        "name": name.strip(),
        "target_amount": target,
        "saved_amount": saved,
        "monthly_contribution": monthly,
        "target_months": months,
        "priority": prio,
        "risk_preference": risk,
        "vehicle": vehicle.strip() or default_vehicle,
        "status": "completed" if remaining <= 0 else "active",
        "notes": notes.strip(),
    }
    state.setdefault("goals", []).append(item)
    save_state(state)
    return _enrich_goal(item)


def update_goal_item(
    identifier: str,
    name: Optional[str] = None,
    target_amount: Optional[float] = None,
    saved_amount: Optional[float] = None,
    monthly_contribution: Optional[float] = None,
    target_months: Optional[int] = None,
    priority: Optional[str] = None,
    risk_preference: Optional[str] = None,
    vehicle: Optional[str] = None,
    status: Optional[str] = None,
    notes: Optional[str] = None,
) -> Dict[str, Any]:
    state = load_state()
    matches = _match_items(state.get("goals", []), identifier, "name")
    if not matches:
        return {"error": f"No savings goal found matching '{identifier}'."}
    if len(matches) > 1:
        return {
            "error": f"Multiple savings goals match '{identifier}'. Please specify the exact id.",
            "matches": [{"id": m["id"], "name": m["name"], "target_amount": m["target_amount"]} for m in matches],
        }
    target_goal = matches[0]
    _push_undo_snapshot(state, f"Update goal '{target_goal['name']}'")

    if name is not None and name.strip():
        target_goal["name"] = name.strip()
    if target_amount is not None:
        if float(target_amount) <= 0:
            return {"error": "Target amount must be greater than 0."}
        target_goal["target_amount"] = round(float(target_amount), 2)
    if saved_amount is not None:
        target_goal["saved_amount"] = round(max(0.0, float(saved_amount)), 2)
    if monthly_contribution is not None:
        target_goal["monthly_contribution"] = round(max(0.0, float(monthly_contribution)), 2)
    if target_months is not None:
        target_goal["target_months"] = max(1, int(target_months))
    if priority is not None and str(priority).lower() in {"high", "medium", "low"}:
        target_goal["priority"] = str(priority).lower()
    if risk_preference is not None and str(risk_preference).lower() in {"low", "moderate", "high"}:
        target_goal["risk_preference"] = str(risk_preference).lower()
    if vehicle is not None and vehicle.strip():
        target_goal["vehicle"] = vehicle.strip()
    if status is not None and str(status).lower() in {"active", "paused", "completed"}:
        target_goal["status"] = str(status).lower()
    if notes is not None:
        target_goal["notes"] = notes.strip()

    if float(target_goal.get("saved_amount") or 0.0) >= float(target_goal.get("target_amount") or 0.0):
        target_goal["status"] = "completed"

    save_state(state)
    return {"updated": _enrich_goal(target_goal)}


def contribute_to_goal_item(identifier: str, amount: float) -> Dict[str, Any]:
    if float(amount) <= 0:
        return {"error": "Contribution amount must be greater than 0."}
    state = load_state()
    matches = _match_items(state.get("goals", []), identifier, "name")
    if not matches:
        return {"error": f"No savings goal found matching '{identifier}'."}
    if len(matches) > 1:
        return {
            "error": f"Multiple savings goals match '{identifier}'. Please specify the exact id.",
            "matches": [{"id": m["id"], "name": m["name"], "saved_amount": m["saved_amount"]} for m in matches],
        }
    goal = matches[0]
    _push_undo_snapshot(state, f"Contribute ₹{round(float(amount), 2):,.2f} to '{goal['name']}'")
    goal["saved_amount"] = round(float(goal.get("saved_amount") or 0.0) + float(amount), 2)
    if goal["saved_amount"] >= float(goal.get("target_amount") or 0.0):
        goal["status"] = "completed"
    save_state(state)
    return {"contributed": round(float(amount), 2), "goal": _enrich_goal(goal)}


def delete_goal_by_identifier(identifier: str) -> Dict[str, Any]:
    state = load_state()
    matches = _match_items(state.get("goals", []), identifier, "name")
    if not matches:
        return {"error": f"No savings goal found matching '{identifier}'."}
    if len(matches) > 1:
        return {
            "error": f"Multiple savings goals match '{identifier}'. Please specify the exact id.",
            "matches": [{"id": m["id"], "name": m["name"], "target_amount": m["target_amount"]} for m in matches],
        }
    target = matches[0]
    _push_undo_snapshot(state, f"Delete goal '{target['name']}'")
    state["goals"] = [g for g in state.get("goals", []) if g.get("id") != target["id"]]
    save_state(state)
    return {"deleted": target}


def delete_goal_item(goal_id: str) -> bool:
    state = load_state()
    target = next((g for g in state.get("goals", []) if g.get("id") == goal_id), None)
    if not target:
        return False
    _push_undo_snapshot(state, f"Delete goal '{target['name']}'")
    state["goals"] = [g for g in state.get("goals", []) if g.get("id") != goal_id]
    save_state(state)
    return True


def propose_savings_plans(
    state: Optional[Dict[str, Any]] = None,
    zerodha_snapshot: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Deterministically generate 3 selectable monthly savings plans from surplus."""
    s = state if state is not None else load_state()
    settlement = calculate_settlement(s, zerodha_snapshot)
    surplus = float(settlement.get("investable_surplus") or 0.0)
    bank_bal = float(settlement.get("bank_balance") or 0.0)
    monthly_burn = max(1.0, float(settlement.get("total_outflow") or 0.0))
    emergency_target = round(monthly_burn * 6.0, 2)
    emergency_gap = max(0.0, emergency_target - bank_bal)
    active_goals = [_enrich_goal(g) for g in s.get("goals", []) if g.get("status") == "active"]

    if surplus <= 0:
        return {
            "investable_surplus": 0.0,
            "emergency_target_6m": emergency_target,
            "emergency_gap": round(emergency_gap, 2),
            "status": "deficit",
            "message": "Currently in deficit — trim variable expenses before committing to new savings plans.",
            "plans": [],
        }

    def _allocate_bucket(
        plan_id: str,
        name: str,
        tagline: str,
        emergency_pct: float,
        goals_first: bool,
        debt_pct: float,
    ) -> Dict[str, Any]:
        remaining = surplus
        allocations: List[Dict[str, Any]] = []

        # 1. Existing active goals (when goals_first)
        goal_total = 0.0
        for g in active_goals:
            if not goals_first:
                break
            need = min(remaining, float(g.get("monthly_contribution") or 0.0))
            if need > 0:
                allocations.append(
                    {
                        "label": g["name"],
                        "amount": round(need, 2),
                        "vehicle": g.get("vehicle") or "Bank RD / Liquid Fund",
                        "kind": "goal",
                        "goal_id": g["id"],
                    }
                )
                remaining -= need
                goal_total += need

        # 2. Emergency fund top-up (only if below 6x monthly outflow)
        if emergency_gap > 0 and remaining > 0:
            ef_amt = round(min(remaining, surplus * emergency_pct, emergency_gap), 2)
            if ef_amt > 0:
                allocations.append(
                    {
                        "label": "Emergency Fund Top-up",
                        "amount": ef_amt,
                        "vehicle": "High-yield Savings / Sweep-in FD",
                        "kind": "emergency",
                    }
                )
                remaining -= ef_amt

        # 3. Goals if not funded before emergency fund
        if not goals_first:
            for g in active_goals:
                need = min(remaining, float(g.get("monthly_contribution") or 0.0))
                if need > 0:
                    allocations.append(
                        {
                            "label": g["name"],
                            "amount": round(need, 2),
                            "vehicle": g.get("vehicle") or "Bank RD / Liquid Fund",
                            "kind": "goal",
                            "goal_id": g["id"],
                        }
                    )
                    remaining -= need
                    goal_total += need

        # 4. Remaining split between debt/safe & equity index funds
        if remaining > 0:
            safe_amt = round(remaining * debt_pct, 2)
            eq_amt = round(remaining - safe_amt, 2)
            if safe_amt > 0:
                allocations.append(
                    {
                        "label": "Safe Reserve / Short-term Debt",
                        "amount": safe_amt,
                        "vehicle": "FD / Arbitrage / Ultra-Short Debt Fund",
                        "kind": "debt",
                    }
                )
            if eq_amt > 0:
                allocations.append(
                    {
                        "label": "Long-term Wealth SIP",
                        "amount": eq_amt,
                        "vehicle": "Nifty 50 / Flexi Cap Index Fund (Zerodha Coin)",
                        "kind": "equity",
                    }
                )

        allocated_total = round(sum(a["amount"] for a in allocations), 2)
        return {
            "id": plan_id,
            "name": name,
            "tagline": tagline,
            "total_allocated": allocated_total,
            "unallocated": round(max(0.0, surplus - allocated_total), 2),
            "allocations": allocations,
        }

    plans = [
        _allocate_bucket(
            "conservative",
            "Conservative",
            "Safety first: build emergency cushion & fund short-term goals safely",
            emergency_pct=0.45,
            goals_first=False,
            debt_pct=0.65,
        ),
        _allocate_bucket(
            "balanced",
            "Balanced",
            "Recommended mix: fund active goals, steady buffer & index SIP growth",
            emergency_pct=0.25,
            goals_first=True,
            debt_pct=0.35,
        ),
        _allocate_bucket(
            "growth",
            "Growth",
            "Maximize long-term equity SIPs while keeping active goals on track",
            emergency_pct=0.10,
            goals_first=True,
            debt_pct=0.15,
        ),
    ]

    return {
        "month": settlement.get("month"),
        "investable_surplus": round(surplus, 2),
        "bank_balance": round(bank_bal, 2),
        "emergency_target_6m": emergency_target,
        "emergency_gap": round(emergency_gap, 2),
        "active_goals_count": len(active_goals),
        "status": "surplus",
        "plans": plans,
    }


def apply_savings_plan(plan_name: str, allocations: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Apply an accepted or custom monthly savings plan into the user's goals (undo-able)."""
    state = load_state()
    _push_undo_snapshot(state, f"Apply savings plan '{plan_name}'")
    goals = state.setdefault("goals", [])
    applied: List[Dict[str, Any]] = []

    for alloc in allocations:
        label = str(alloc.get("label") or alloc.get("name") or "").strip()
        amount = round(max(0.0, float(alloc.get("amount") or 0.0)), 2)
        if not label or amount <= 0:
            continue
        vehicle = str(alloc.get("vehicle") or "").strip()
        kind = str(alloc.get("kind") or "goal").lower()
        goal_id = alloc.get("goal_id")

        existing = None
        if goal_id:
            existing = next((g for g in goals if g.get("id") == goal_id), None)
        if existing is None:
            matches = _match_items(goals, label, "name")
            if len(matches) == 1:
                existing = matches[0]

        if existing:
            existing["monthly_contribution"] = amount
            if vehicle:
                existing["vehicle"] = vehicle
            if existing.get("status") == "paused":
                existing["status"] = "active"
            applied.append(_enrich_goal(existing))
        else:
            # Create a goal representing this committed monthly bucket
            default_months = 12 if kind in {"equity", "debt"} else 6
            risk = "high" if kind == "equity" else ("moderate" if kind == "debt" else "low")
            new_goal = {
                "id": f"goal_{uuid.uuid4().hex[:8]}",
                "name": label,
                "target_amount": round(amount * default_months, 2),
                "saved_amount": 0.0,
                "monthly_contribution": amount,
                "target_months": default_months,
                "priority": "high" if kind == "emergency" else "medium",
                "risk_preference": risk,
                "vehicle": vehicle or "Bank RD / Mutual Fund",
                "status": "active",
                "notes": f"Created from '{plan_name}' savings plan.",
            }
            goals.append(new_goal)
            applied.append(_enrich_goal(new_goal))

    state["active_plan_name"] = plan_name
    state["active_plan_applied_at_utc"] = datetime.now(timezone.utc).isoformat()
    save_state(state)
    return {"plan_name": plan_name, "applied_count": len(applied), "goals": applied}


def calculate_settlement(
    state: Optional[Dict[str, Any]] = None,
    zerodha_snapshot: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Deterministically compute monthly cashflow settlement (+ surplus / - deficit)."""
    s = copy.deepcopy(state if state is not None else load_state())
    snap = zerodha_snapshot if zerodha_snapshot is not None else get_active_zerodha_snapshot()

    salary = float(s.get("monthly_salary") or 0.0)
    month_str = str(s.get("month") or "")
    expenses = s.get("expenses", [])
    emis = s.get("emis", [])

    # Identify EMIs already auto-posted into expenses this month (avoid double counting!)
    posted_emi_ids = {
        e.get("emi_id")
        for e in expenses
        if e.get("source") == "emi_auto" and e.get("emi_month") == month_str and e.get("emi_id")
    }
    posted_emis_total = sum(
        float(e.get("amount") or 0.0)
        for e in expenses
        if e.get("source") == "emi_auto" and e.get("emi_month") == month_str
    )
    non_emi_expenses = sum(
        float(e.get("amount") or 0.0)
        for e in expenses
        if not (e.get("source") == "emi_auto" and e.get("emi_month") == month_str)
    )

    fixed_expenses = sum(float(e.get("amount") or 0.0) for e in expenses if e.get("kind") == "fixed")
    variable_expenses = sum(float(e.get("amount") or 0.0) for e in expenses if e.get("kind") != "fixed")
    total_expenses = fixed_expenses + variable_expenses

    total_emis_scheduled = sum(float(e.get("monthly_amount") or 0.0) for e in emis)
    upcoming_emis = sum(
        float(e.get("monthly_amount") or 0.0)
        for e in emis
        if e.get("id") not in posted_emi_ids
    )

    active_sips = float((snap or {}).get("summary", {}).get("active_monthly_sip_total") or 0.0)
    # Zero double-counting: posted EMIs are inside total_expenses; only upcoming EMIs are added separately
    total_outflow = total_expenses + upcoming_emis + active_sips
    net_settlement = salary - total_outflow
    savings_target = float(s.get("monthly_savings_target") or 0.0)

    active_goals_monthly = sum(
        float(g.get("monthly_contribution") or 0.0)
        for g in s.get("goals", [])
        if g.get("status") == "active"
    )
    unallocated_surplus = net_settlement - active_goals_monthly

    by_category: Dict[str, float] = {}
    for e in expenses:
        cat = str(e.get("category") or "Other")
        by_category[cat] = round(by_category.get(cat, 0.0) + float(e.get("amount") or 0.0), 2)

    sorted_categories = [
        {"category": k, "amount": v, "share_percent": round((v / total_expenses) * 100.0, 1) if total_expenses else 0.0}
        for k, v in sorted(by_category.items(), key=lambda kv: kv[1], reverse=True)
    ]

    return {
        "month": month_str,
        "monthly_salary": round(salary, 2),
        "bank_balance": round(float(s.get("bank_balance") or 0.0), 2),
        "monthly_savings_target": round(savings_target, 2),
        "fixed_expenses": round(fixed_expenses, 2),
        "variable_expenses": round(variable_expenses, 2),
        "non_emi_expenses": round(non_emi_expenses, 2),
        "total_expenses": round(total_expenses, 2),
        "posted_emis": round(posted_emis_total, 2),
        "upcoming_emis": round(upcoming_emis, 2),
        "total_emis": round(total_emis_scheduled, 2),
        "posted_emi_ids": sorted(posted_emi_ids),
        "active_monthly_sips": round(active_sips, 2),
        "total_outflow": round(total_outflow, 2),
        "net_settlement": round(net_settlement, 2),
        "active_goals_monthly": round(active_goals_monthly, 2),
        "unallocated_surplus": round(unallocated_surplus, 2),
        "active_plan_name": s.get("active_plan_name"),
        "status": "surplus" if net_settlement >= 0 else "deficit",
        "investable_surplus": round(max(0.0, net_settlement), 2),
        "savings_rate_percent": round(((net_settlement + active_sips) / salary) * 100.0, 1) if salary > 0 else 0.0,
        "categories": sorted_categories,
    }
