from __future__ import annotations

import json
import os
import webbrowser
from dataclasses import dataclass
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

from dotenv import load_dotenv
from kiteconnect import KiteConnect

from .amfi import enrich_snapshot_with_amfi

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_SNAPSHOT_PATH = BASE_DIR / "data" / "zerodha_snapshot.json"
DEFAULT_REDIRECT_URL = "http://127.0.0.1:8000/callback"


@dataclass(frozen=True)
class ZerodhaConfig:
    api_key: str
    api_secret: str
    redirect_url: str = DEFAULT_REDIRECT_URL

    @classmethod
    def from_env(cls) -> "ZerodhaConfig":
        load_dotenv(BASE_DIR / ".env")
        api_key = os.getenv("KITE_API_KEY", "").strip()
        api_secret = os.getenv("KITE_API_SECRET", "").strip()
        redirect_url = os.getenv("KITE_REDIRECT_URL", DEFAULT_REDIRECT_URL).strip()

        missing: List[str] = []
        if not api_key or api_key == "your_kite_api_key_here":
            missing.append("KITE_API_KEY")
        if not api_secret or api_secret == "your_kite_api_secret_here":
            missing.append("KITE_API_SECRET")

        if missing:
            raise ValueError(
                f"Missing required environment variable(s): {', '.join(missing)}. "
                "Copy .env.example to .env and fill in your Kite Connect credentials."
            )

        return cls(
            api_key=api_key,
            api_secret=api_secret,
            redirect_url=redirect_url or DEFAULT_REDIRECT_URL,
        )


def _capture_request_token_via_local_server(redirect_url: str, timeout_seconds: int = 180) -> str:
    parsed = urlparse(redirect_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 8000
    expected_path = parsed.path or "/callback"

    captured: Dict[str, Optional[str]] = {"request_token": None, "error": None}

    class CallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            req = urlparse(self.path)
            if req.path != expected_path:
                self.send_response(404)
                self.end_headers()
                self.wfile.write(b"Not found")
                return

            params = parse_qs(req.query)
            status = params.get("status", [None])[0]
            token = params.get("request_token", [None])[0]

            if status == "success" and token:
                captured["request_token"] = token
                body = (
                    b"<html><body><h2>Zerodha login successful.</h2>"
                    b"<p>You can close this tab and return to your terminal.</p>"
                    b"</body></html>"
                )
                self.send_response(200)
            else:
                captured["error"] = f"Login did not succeed (status={status!r})."
                body = (
                    b"<html><body><h2>Zerodha login failed or was cancelled.</h2>"
                    b"<p>Check your terminal for details.</p></body></html>"
                )
                self.send_response(400)

            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            # Silence default HTTP request logging.
            return

    server = HTTPServer((host, port), CallbackHandler)
    server.timeout = timeout_seconds
    try:
        while captured["request_token"] is None and captured["error"] is None:
            server.handle_request()
    finally:
        server.server_close()

    if captured["error"]:
        raise RuntimeError(captured["error"])
    if not captured["request_token"]:
        raise TimeoutError("Timed out waiting for Zerodha login callback.")

    return captured["request_token"]


def _safe_float(value: Any) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _summarize_equity_holdings(holdings: List[Dict[str, Any]]) -> Dict[str, Any]:
    items: List[Dict[str, Any]] = []
    total_invested = 0.0
    total_current = 0.0

    for h in holdings:
        qty = _safe_float(h.get("quantity")) + _safe_float(h.get("t1_quantity"))
        avg_price = _safe_float(h.get("average_price"))
        last_price = _safe_float(h.get("last_price"))
        invested = qty * avg_price
        current = qty * last_price
        pnl = _safe_float(h.get("pnl")) if h.get("pnl") is not None else (current - invested)

        total_invested += invested
        total_current += current

        items.append(
            {
                "tradingsymbol": h.get("tradingsymbol"),
                "exchange": h.get("exchange"),
                "isin": h.get("isin"),
                "quantity": qty,
                "average_price": round(avg_price, 2),
                "last_price": round(last_price, 2),
                "invested_value": round(invested, 2),
                "current_value": round(current, 2),
                "pnl": round(pnl, 2),
            }
        )

    return {
        "count": len(items),
        "total_invested": round(total_invested, 2),
        "total_current": round(total_current, 2),
        "total_pnl": round(total_current - total_invested, 2),
        "items": items,
    }


def _summarize_mf_holdings(mf_holdings: List[Dict[str, Any]]) -> Dict[str, Any]:
    items: List[Dict[str, Any]] = []
    total_invested = 0.0
    total_current = 0.0

    for h in mf_holdings:
        qty = _safe_float(h.get("quantity"))
        avg_price = _safe_float(h.get("average_price"))
        last_price = _safe_float(h.get("last_price"))
        invested = qty * avg_price
        has_price = last_price > 0
        current = qty * last_price if has_price else 0.0
        pnl = (
            (_safe_float(h.get("pnl")) if h.get("pnl") is not None else (current - invested))
            if has_price
            else 0.0
        )

        total_invested += invested
        if has_price:
            total_current += current

        items.append(
            {
                "fund": h.get("fund"),
                "tradingsymbol": h.get("tradingsymbol"),
                "folio": h.get("folio"),
                "quantity": round(qty, 4),
                "average_price": round(avg_price, 4),
                "last_price": round(last_price, 4) if has_price else None,
                "invested_value": round(invested, 2),
                "current_value": round(current, 2) if has_price else None,
                "pnl": round(pnl, 2) if has_price else None,
                "price_available": has_price,
            }
        )

    all_priced = all(i["price_available"] for i in items) if items else True
    return {
        "count": len(items),
        "total_invested": round(total_invested, 2),
        "total_current": round(total_current, 2) if all_priced else None,
        "total_pnl": round(total_current - total_invested, 2) if all_priced else None,
        "all_prices_available": all_priced,
        "items": items,
    }


def _summarize_mf_sips(mf_sips: List[Dict[str, Any]]) -> Dict[str, Any]:
    items: List[Dict[str, Any]] = []
    active_monthly_total = 0.0

    for sip in mf_sips:
        status = str(sip.get("status", "")).upper()
        frequency = str(sip.get("frequency", "")).lower()
        amount = _safe_float(sip.get("instalment_amount"))

        if status == "ACTIVE" and frequency == "monthly":
            active_monthly_total += amount

        items.append(
            {
                "fund": sip.get("fund"),
                "tradingsymbol": sip.get("tradingsymbol"),
                "status": sip.get("status"),
                "frequency": sip.get("frequency"),
                "instalment_amount": round(amount, 2),
                "instalment_day": sip.get("instalment_day"),
                "next_instalment": sip.get("next_instalment"),
            }
        )

    return {
        "count": len(items),
        "active_monthly_total": round(active_monthly_total, 2),
        "items": items,
    }


class ZerodhaClient:
    """Read-only wrapper around Kite Connect Personal for portfolio snapshots."""

    def __init__(self, config: ZerodhaConfig) -> None:
        self.config = config
        self.kite = KiteConnect(api_key=config.api_key)

    def login_url(self) -> str:
        return self.kite.login_url()

    def authenticate_interactive(self, open_browser: bool = True, timeout_seconds: int = 180) -> str:
        url = self.login_url()
        print("\nOpen this URL to log in to Zerodha (expires daily at 6:00 AM IST):")
        print(f"  {url}\n")
        if open_browser:
            webbrowser.open(url)
        print(f"Waiting for redirect on {self.config.redirect_url} ...")
        request_token = _capture_request_token_via_local_server(
            self.config.redirect_url,
            timeout_seconds=timeout_seconds,
        )
        return self.create_session(request_token)

    def create_session(self, request_token: str) -> str:
        session = self.kite.generate_session(request_token, api_secret=self.config.api_secret)
        access_token = session["access_token"]
        self.kite.set_access_token(access_token)
        return access_token

    def fetch_portfolio_snapshot(self) -> Dict[str, Any]:
        """Fetch read-only holdings, mutual funds, active SIPs, and available cash."""
        equity_raw = self.kite.holdings()
        mf_raw = self.kite.mf_holdings()
        sips_raw = self.kite.mf_sips()
        margins_raw = self.kite.margins()

        equity = _summarize_equity_holdings(equity_raw)
        mutual_funds = _summarize_mf_holdings(mf_raw)
        sips = _summarize_mf_sips(sips_raw)

        equity_margin = margins_raw.get("equity", {}) if isinstance(margins_raw, dict) else {}
        available_cash = _safe_float(equity_margin.get("available", {}).get("live_balance"))
        if available_cash == 0.0:
            available_cash = _safe_float(equity_margin.get("available", {}).get("cash"))

        total_invested = round(equity["total_invested"] + mutual_funds["total_invested"], 2)
        all_priced = mutual_funds.get("all_prices_available", True)
        total_current = (
            round(equity["total_current"] + (mutual_funds["total_current"] or 0.0), 2)
            if all_priced
            else None
        )

        snapshot = {
            "synced_at_utc": datetime.now(timezone.utc).isoformat(),
            "summary": {
                "total_invested": total_invested,
                "total_current": total_current,
                "total_pnl": round(total_current - total_invested, 2) if total_current is not None else None,
                "available_cash": round(available_cash, 2),
                "active_monthly_sip_total": sips["active_monthly_total"],
                "all_prices_available": all_priced,
            },
            "equity_holdings": equity,
            "mutual_fund_holdings": mutual_funds,
            "mutual_fund_sips": sips,
        }

        # Fill missing Coin mutual fund names & NAVs via free public AMFI feed
        if not all_priced or any(not i.get("fund") for i in mutual_funds.get("items", [])):
            try:
                snapshot, _ = enrich_snapshot_with_amfi(snapshot)
            except Exception as exc:
                print(f"Warning: AMFI NAV enrichment skipped ({exc})")

        return snapshot

    def save_snapshot(
        self,
        snapshot: Dict[str, Any],
        path: Path = DEFAULT_SNAPSHOT_PATH,
    ) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = path.with_suffix(".tmp")
        temp_path.write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
        temp_path.replace(path)
        return path


def load_cached_snapshot(path: Path = DEFAULT_SNAPSHOT_PATH) -> Optional[Dict[str, Any]]:
    """Load the latest cached Zerodha portfolio snapshot for agent tools."""
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))
