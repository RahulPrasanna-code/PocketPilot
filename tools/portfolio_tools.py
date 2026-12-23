from __future__ import annotations

from typing import Any, Dict, List

from langchain_core.tools import tool

from zerodha import DEFAULT_SNAPSHOT_PATH, load_cached_snapshot


def _require_snapshot() -> Dict[str, Any]:
    from storage import get_active_zerodha_snapshot

    snapshot = get_active_zerodha_snapshot()
    if not snapshot:
        raise FileNotFoundError(
            "No cached Zerodha snapshot found at data/zerodha_snapshot.json. "
            "Run `python3 sync_zerodha.py` first (or set DEMO_MODE=true)."
        )
    return snapshot


def _pct(part: float, whole: float) -> float:
    if not whole:
        return 0.0
    return round((part / whole) * 100.0, 2)


def _enrich_equity_items(snapshot: Dict[str, Any]) -> List[Dict[str, Any]]:
    items = snapshot.get("equity_holdings", {}).get("items", [])
    total_current = float(snapshot.get("summary", {}).get("total_current") or 0.0)
    enriched: List[Dict[str, Any]] = []
    for item in items:
        invested = float(item.get("invested_value") or 0.0)
        current = float(item.get("current_value") or 0.0)
        pnl = float(item.get("pnl") or (current - invested))
        enriched.append(
            {
                "type": "equity",
                "symbol": item.get("tradingsymbol"),
                "exchange": item.get("exchange"),
                "quantity": item.get("quantity"),
                "average_price": item.get("average_price"),
                "last_price": item.get("last_price"),
                "invested_value": round(invested, 2),
                "current_value": round(current, 2),
                "pnl": round(pnl, 2),
                "pnl_percent": _pct(pnl, invested),
                "portfolio_weight_percent": _pct(current, total_current),
            }
        )
    return enriched


def _enrich_mf_items(snapshot: Dict[str, Any]) -> List[Dict[str, Any]]:
    items = snapshot.get("mutual_fund_holdings", {}).get("items", [])
    total_current = float(snapshot.get("summary", {}).get("total_current") or 0.0)
    enriched: List[Dict[str, Any]] = []
    for item in items:
        invested = float(item.get("invested_value") or 0.0)
        raw_last_price = item.get("last_price")
        last_price = float(raw_last_price) if raw_last_price is not None else 0.0
        has_price = last_price > 0 and item.get("price_available", True)

        if has_price:
            current = float(item.get("current_value") or 0.0)
            pnl = float(item.get("pnl") if item.get("pnl") is not None else (current - invested))
            entry: Dict[str, Any] = {
                "type": "mutual_fund",
                "fund": item.get("fund"),
                "symbol": item.get("tradingsymbol"),
                "folio": item.get("folio"),
                "units": item.get("quantity"),
                "average_price": item.get("average_price"),
                "last_price": last_price,
                "nav_date": item.get("nav_date"),
                "nav_source": item.get("nav_source"),
                "invested_value": round(invested, 2),
                "current_value": round(current, 2),
                "pnl": round(pnl, 2),
                "pnl_percent": _pct(pnl, invested),
                "portfolio_weight_percent": _pct(current, total_current),
                "price_available": True,
            }
        else:
            entry = {
                "type": "mutual_fund",
                "fund": item.get("fund"),
                "symbol": item.get("tradingsymbol"),
                "folio": item.get("folio"),
                "units": item.get("quantity"),
                "average_price": item.get("average_price"),
                "last_price": None,
                "invested_value": round(invested, 2),
                "current_value": None,
                "pnl": None,
                "pnl_percent": None,
                "portfolio_weight_percent": None,
                "price_available": False,
                "note": "Current NAV was not returned by Kite (last_price missing/0); P&L is unavailable.",
            }
        enriched.append(entry)
    return enriched


@tool
def get_portfolio_summary() -> Dict[str, Any]:
    """Get overall Zerodha portfolio summary: total invested, current value, P&L, cash, and monthly SIP total."""
    snapshot = _require_snapshot()
    s = snapshot.get("summary", {})
    invested = float(s.get("total_invested") or 0.0)
    mf_items = _enrich_mf_items(snapshot)
    eq_items = _enrich_equity_items(snapshot)
    missing_nav_count = sum(1 for item in mf_items if not item.get("price_available", True))
    priced_current = sum(float(i["current_value"] or 0.0) for i in eq_items + mf_items if i.get("current_value") is not None)
    all_priced = missing_nav_count == 0
    pnl = round(priced_current - invested, 2) if all_priced else None
    result: Dict[str, Any] = {
        "synced_at_utc": snapshot.get("synced_at_utc"),
        "total_invested": round(invested, 2),
        "total_current": round(priced_current, 2) if all_priced else None,
        "total_pnl": pnl,
        "total_pnl_percent": _pct(pnl, invested) if pnl is not None else None,
        "available_cash": s.get("available_cash", 0.0),
        "active_monthly_sip_total": s.get("active_monthly_sip_total", 0.0),
        "equity_count": snapshot.get("equity_holdings", {}).get("count", 0),
        "mutual_fund_count": snapshot.get("mutual_fund_holdings", {}).get("count", 0),
        "sip_count": snapshot.get("mutual_fund_sips", {}).get("count", 0),
        "missing_nav_count": missing_nav_count,
    }
    if missing_nav_count:
        result["note"] = (
            f"{missing_nav_count} mutual fund holding(s) have no current NAV from Kite (last_price=0), "
            "so total current value and P&L are marked unavailable instead of showing a false -100% loss."
        )
    return result


@tool
def get_equity_holdings(sort_by: str = "pnl_percent") -> Dict[str, Any]:
    """Get all Zerodha equity holdings with return % and portfolio weight.

    Args:
        sort_by: Sort descending by one of 'pnl_percent', 'pnl', 'current_value', 'invested_value'.
    """
    snapshot = _require_snapshot()
    valid_keys = {"pnl_percent", "pnl", "current_value", "invested_value"}
    key = sort_by if sort_by in valid_keys else "pnl_percent"
    items = sorted(_enrich_equity_items(snapshot), key=lambda x: x[key], reverse=True)
    return {
        "synced_at_utc": snapshot.get("synced_at_utc"),
        "sorted_by": key,
        "count": len(items),
        "holdings": items,
    }


@tool
def get_mutual_fund_holdings(sort_by: str = "pnl_percent") -> Dict[str, Any]:
    """Get all Zerodha Coin mutual fund holdings with return % and portfolio weight.

    Args:
        sort_by: Sort descending by one of 'pnl_percent', 'pnl', 'current_value', 'invested_value'.
    """
    snapshot = _require_snapshot()
    valid_keys = {"pnl_percent", "pnl", "current_value", "invested_value"}
    key = sort_by if sort_by in valid_keys else "pnl_percent"
    items = sorted(
        _enrich_mf_items(snapshot),
        key=lambda x: (x[key] is not None, x[key] if x[key] is not None else float("-inf")),
        reverse=True,
    )
    return {
        "synced_at_utc": snapshot.get("synced_at_utc"),
        "sorted_by": key,
        "count": len(items),
        "holdings": items,
    }


@tool
def get_active_sips() -> Dict[str, Any]:
    """Get Zerodha Coin SIPs and total active monthly SIP commitment."""
    snapshot = _require_snapshot()
    sips = snapshot.get("mutual_fund_sips", {})
    return {
        "synced_at_utc": snapshot.get("synced_at_utc"),
        "active_monthly_total": sips.get("active_monthly_total", 0.0),
        "count": sips.get("count", 0),
        "sips": sips.get("items", []),
    }


@tool
def compare_holdings(symbols: List[str]) -> Dict[str, Any]:
    """Compare two or more stocks or mutual funds from the Zerodha portfolio side by side.

    Args:
        symbols: List of stock tradingsymbols or partial fund names (case-insensitive).
    """
    snapshot = _require_snapshot()
    universe = _enrich_equity_items(snapshot) + _enrich_mf_items(snapshot)
    matched: List[Dict[str, Any]] = []
    not_found: List[str] = []

    for query in symbols:
        q = query.strip().lower()
        found = [
            item
            for item in universe
            if q == str(item.get("symbol") or "").lower()
            or q in str(item.get("symbol") or "").lower()
            or q in str(item.get("fund") or "").lower()
        ]
        if found:
            for f in found:
                if f not in matched:
                    matched.append(f)
        else:
            not_found.append(query)

    priced = [x for x in matched if x.get("pnl_percent") is not None]
    best_by_pct = max(priced, key=lambda x: x["pnl_percent"]) if priced else None
    best_by_pnl = max(priced, key=lambda x: x["pnl"]) if priced else None

    return {
        "synced_at_utc": snapshot.get("synced_at_utc"),
        "matched": matched,
        "not_found": not_found,
        "best_by_pnl_percent": best_by_pct.get("symbol") or best_by_pct.get("fund") if best_by_pct else None,
        "best_by_absolute_pnl": best_by_pnl.get("symbol") or best_by_pnl.get("fund") if best_by_pnl else None,
    }


ALL_PORTFOLIO_TOOLS = [
    get_portfolio_summary,
    get_equity_holdings,
    get_mutual_fund_holdings,
    get_active_sips,
    compare_holdings,
]
