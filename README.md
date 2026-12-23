# Pocket Pilot — Personal Finance & Investment Assistant

Lightweight Python integration for **Zerodha Kite Connect Personal (Free Tier)** that fetches a **read-only** snapshot of your portfolio into `data/zerodha_snapshot.json` for the LangChain + Gemini agent to consume.

## What you need from Zerodha

1. Go to [developers.kite.trade](https://developers.kite.trade/) and create an account (or sign in).
2. Click **Create new app** and select the **Personal** tier (₹0/month).
3. Fill in:
   - **App name:** anything (e.g., `Personal Finance Agent`)
   - **Zerodha Client ID:** your own Kite user ID
   - **Redirect URL:** `http://127.0.0.1:8000/callback`
4. Copy the generated **API key** and **API secret**.

## Local setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Edit `.env` and fill in `KITE_API_KEY` and `KITE_API_SECRET`.

## Run a portfolio sync

```bash
python3 sync_zerodha.py
```

This will:
1. Open the Zerodha login URL in your browser (password + 2FA/TOTP).
2. Automatically capture the `request_token` on `http://127.0.0.1:8000/callback`.
3. Fetch **read-only** data: equity holdings, Coin mutual fund holdings, active SIPs, and available cash.
4. Save a clean summary snapshot to `data/zerodha_snapshot.json` (git-ignored).

> **Note:** Kite Connect access tokens expire daily at **6:00 AM IST**. Re-run `python3 sync_zerodha.py` whenever you want to refresh your snapshot (e.g., once a month when your salary arrives).

## Planned Architecture: Tiered Model Routing
- **Fast / action tasks** (`gemini-3.5-flash-lite`): expense/EMI/goal CRUD, quick lookups, undo, and simple check-ins.
- **High-quality reasoning tasks** (Gemini Hydrogen / Helium — e.g. `gemini-4-hydrogen` / `gemini-4-helium`): investment plan proposals, stock/MF analysis, and prepay-vs-invest trade-offs.
