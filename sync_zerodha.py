#!/usr/bin/env python3
"""Sync your Zerodha portfolio (read-only) into data/zerodha_snapshot.json."""

from __future__ import annotations

import argparse
import sys

from zerodha import DEFAULT_SNAPSHOT_PATH, ZerodhaClient, ZerodhaConfig


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Fetch a read-only Zerodha portfolio snapshot via Kite Connect Personal."
    )
    parser.add_argument(
        "--request-token",
        help="Optional request_token if you already copied it from the redirect URL.",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Print the login URL without automatically opening your browser.",
    )
    return parser.parse_args()


def _fmt_inr(value: float | None) -> str:
    if value is None:
        return "N/A (NAV unavailable)"
    return f"₹{value:,.2f}"


def print_summary(snapshot: dict) -> None:
    s = snapshot["summary"]
    eq = snapshot["equity_holdings"]
    mf = snapshot["mutual_fund_holdings"]
    sips = snapshot["mutual_fund_sips"]

    print("\n--- Zerodha Portfolio Snapshot ---")
    print(f"Synced (UTC):        {snapshot['synced_at_utc']}")
    print(f"Equity Holdings:     {eq['count']} | Value: {_fmt_inr(eq['total_current'])} (P&L: {_fmt_inr(eq['total_pnl'])})")
    print(f"Mutual Funds (Coin): {mf['count']} | Value: {_fmt_inr(mf['total_current'])} (P&L: {_fmt_inr(mf['total_pnl'])})")
    print(f"Total Invested:      {_fmt_inr(s['total_invested'])}")
    print(f"Total Current Value: {_fmt_inr(s['total_current'])}")
    print(f"Total P&L:           {_fmt_inr(s['total_pnl'])}")
    print(f"Available Cash:      {_fmt_inr(s['available_cash'])}")
    print(f"Active Monthly SIPs: {_fmt_inr(s['active_monthly_sip_total'])} ({sips['count']} total SIPs)")
    print("----------------------------------\n")


def main() -> int:
    args = parse_args()
    try:
        config = ZerodhaConfig.from_env()
        client = ZerodhaClient(config)

        if args.request_token:
            client.create_session(args.request_token)
        else:
            client.authenticate_interactive(open_browser=not args.no_browser)

        snapshot = client.fetch_portfolio_snapshot()
        saved_path = client.save_snapshot(snapshot, DEFAULT_SNAPSHOT_PATH)
        print_summary(snapshot)
        print(f"Saved snapshot to: {saved_path}")
        return 0
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
