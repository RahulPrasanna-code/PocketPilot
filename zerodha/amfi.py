"""Free public AMFI NAV lookup by ISIN (no API key required)."""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Tuple

import requests

AMFI_NAV_URL = "https://www.amfiindia.com/spages/NAVAll.txt"


def fetch_amfi_nav_by_isin(
    isins: Iterable[str],
    timeout: int = 15,
) -> Dict[str, Dict[str, Any]]:
    """Fetch latest NAV and fund name from AMFI's public NAVAll.txt for the given ISINs."""
    targets = {str(code).strip().upper() for code in isins if code and str(code).strip()}
    if not targets:
        return {}

    resp = requests.get(AMFI_NAV_URL, timeout=timeout)
    resp.raise_for_status()

    results: Dict[str, Dict[str, Any]] = {}
    for raw_line in resp.text.splitlines():
        if ";" not in raw_line:
            continue
        parts = [p.strip() for p in raw_line.split(";")]
        # Supports both classic 6-column and newer 8-column AMFI formats:
        # [code, isin_growth, isin_reinv, ...name parts..., nav, date]
        if len(parts) < 6:
            continue

        isin_1 = parts[1].upper()
        isin_2 = parts[2].upper()
        matched_isins: List[str] = []
        if isin_1 in targets:
            matched_isins.append(isin_1)
        if isin_2 in targets and isin_2 != isin_1:
            matched_isins.append(isin_2)
        if not matched_isins:
            continue

        try:
            nav = float(parts[-2])
        except ValueError:
            continue
        if nav <= 0:
            continue

        name_parts = [p for p in parts[3:-2] if p and p != "-"]
        fund_name = " - ".join(name_parts) if name_parts else matched_isins[0]
        entry = {
            "scheme_code": parts[0],
            "fund_name": fund_name,
            "nav": round(nav, 4),
            "nav_date": parts[-1],
            "nav_source": "AMFI",
        }
        for code in matched_isins:
            results[code] = entry

        if len(results) == len(targets):
            break

    return results


def enrich_snapshot_with_amfi(
    snapshot: Dict[str, Any],
    timeout: int = 15,
) -> Tuple[Dict[str, Any], int]:
    """Fill missing MF fund names/NAVs in a Zerodha snapshot and recompute totals.

    Returns (updated_snapshot, count_of_enriched_funds).
    """
    mf_section = snapshot.get("mutual_fund_holdings")
    if not isinstance(mf_section, dict):
        return snapshot, 0

    items = mf_section.get("items") or []
    isins = [item.get("tradingsymbol") for item in items if item.get("tradingsymbol")]
    if not isins:
        return snapshot, 0

    nav_map = fetch_amfi_nav_by_isin(isins, timeout=timeout)
    updated_count = 0
    total_mf_invested = 0.0
    total_mf_current = 0.0
    all_mf_priced = True

    for item in items:
        symbol = str(item.get("tradingsymbol") or "").strip().upper()
        qty = float(item.get("quantity") or 0.0)
        invested = float(item.get("invested_value") or 0.0)
        if invested <= 0 and qty > 0:
            invested = qty * float(item.get("average_price") or 0.0)
            item["invested_value"] = round(invested, 2)

        match = nav_map.get(symbol)
        if match:
            if not item.get("fund"):
                item["fund"] = match["fund_name"]
            else:
                # Keep full AMFI name if existing name is empty/blank or just the ISIN
                if str(item["fund"]).strip().upper() == symbol:
                    item["fund"] = match["fund_name"]
            nav = float(match["nav"])
            current = round(qty * nav, 2)
            pnl = round(current - invested, 2)
            item["last_price"] = nav
            item["nav_date"] = match["nav_date"]
            item["nav_source"] = "AMFI"
            item["current_value"] = current
            item["pnl"] = pnl
            item["price_available"] = True
            updated_count += 1
        elif float(item.get("last_price") or 0.0) > 0:
            current = round(qty * float(item["last_price"]), 2)
            item["current_value"] = current
            item["pnl"] = round(current - invested, 2)
            item["price_available"] = True
        else:
            item["price_available"] = False
            all_mf_priced = False

        total_mf_invested += invested
        if item.get("price_available") and item.get("current_value") is not None:
            total_mf_current += float(item["current_value"])

    mf_section["count"] = len(items)
    mf_section["total_invested"] = round(total_mf_invested, 2)
    mf_section["all_prices_available"] = all_mf_priced
    mf_section["total_current"] = round(total_mf_current, 2) if all_mf_priced else None
    mf_section["total_pnl"] = round(total_mf_current - total_mf_invested, 2) if all_mf_priced else None

    eq_section = snapshot.get("equity_holdings") or {}
    eq_invested = float(eq_section.get("total_invested") or 0.0)
    eq_current = float(eq_section.get("total_current") or 0.0)

    summary = snapshot.setdefault("summary", {})
    total_invested = round(eq_invested + total_mf_invested, 2)
    summary["total_invested"] = total_invested
    summary["all_prices_available"] = all_mf_priced
    if all_mf_priced:
        total_current = round(eq_current + total_mf_current, 2)
        summary["total_current"] = total_current
        summary["total_pnl"] = round(total_current - total_invested, 2)
    else:
        summary["total_current"] = None
        summary["total_pnl"] = None

    return snapshot, updated_count
