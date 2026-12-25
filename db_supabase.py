"""Minimal Supabase PostgREST adapter (uses requests — zero extra dependencies)."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import requests
from dotenv import load_dotenv

load_dotenv()

# Reuse TCP/TLS connections across Supabase REST calls (huge latency win)
_SESSION = requests.Session()


def _config() -> tuple[str, str, str]:
    url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    if url.endswith("/rest/v1"):
        url = url[: -len("/rest/v1")]
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    demo_mode = os.getenv("DEMO_MODE", "false").strip().lower() in {"1", "true", "yes"}
    workspace_id = os.getenv("WORKSPACE_ID", "").strip() or ("demo" if demo_mode else "default")
    return url, key, workspace_id


def is_supabase_enabled() -> bool:
    url, key, _ = _config()
    return bool(url and key and "your-project-ref" not in url and "your_supabase_" not in key)


def _headers(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    _, key, _ = _config()
    headers = {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    if extra:
        headers.update(extra)
    return headers


def sb_load_state() -> Optional[Dict[str, Any]]:
    url, _, workspace_id = _config()
    resp = _SESSION.get(
        f"{url}/rest/v1/app_state",
        headers=_headers(),
        params={"id": f"eq.{workspace_id}", "select": "data", "limit": "1"},
        timeout=12,
    )
    resp.raise_for_status()
    rows = resp.json()
    if not rows:
        return None
    return rows[0].get("data")


def sb_save_state(state: Dict[str, Any]) -> Dict[str, Any]:
    url, _, workspace_id = _config()
    payload = {
        "id": workspace_id,
        "data": state,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    resp = _SESSION.post(
        f"{url}/rest/v1/app_state",
        headers=_headers({"Prefer": "resolution=merge-duplicates,return=minimal"}),
        json=payload,
        timeout=12,
    )
    resp.raise_for_status()
    return state


def sb_push_undo(action: str, state: Dict[str, Any], max_history: int = 20) -> None:
    url, _, workspace_id = _config()
    payload = {
        "workspace_id": workspace_id,
        "action": action,
        "state": state,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    resp = _SESSION.post(
        f"{url}/rest/v1/undo_history",
        headers=_headers({"Prefer": "return=minimal"}),
        json=payload,
        timeout=12,
    )
    resp.raise_for_status()

    # Best-effort trim beyond max_history
    try:
        old_resp = _SESSION.get(
            f"{url}/rest/v1/undo_history",
            headers=_headers(),
            params={
                "workspace_id": f"eq.{workspace_id}",
                "select": "id",
                "order": "id.desc",
                "offset": str(max_history),
                "limit": "50",
            },
            timeout=8,
        )
        if old_resp.ok:
            for row in old_resp.json():
                _SESSION.delete(
                    f"{url}/rest/v1/undo_history",
                    headers=_headers(),
                    params={"id": f"eq.{row['id']}"},
                    timeout=6,
                )
    except Exception:
        pass


def sb_pop_undo() -> Optional[Dict[str, Any]]:
    url, _, workspace_id = _config()
    resp = _SESSION.get(
        f"{url}/rest/v1/undo_history",
        headers=_headers(),
        params={
            "workspace_id": f"eq.{workspace_id}",
            "select": "id,action,state,created_at",
            "order": "id.desc",
            "limit": "1",
        },
        timeout=12,
    )
    resp.raise_for_status()
    rows = resp.json()
    if not rows:
        return None
    latest = rows[0]

    del_resp = _SESSION.delete(
        f"{url}/rest/v1/undo_history",
        headers=_headers(),
        params={"id": f"eq.{latest['id']}"},
        timeout=12,
    )
    del_resp.raise_for_status()

    count_resp = _SESSION.get(
        f"{url}/rest/v1/undo_history",
        headers=_headers({"Prefer": "count=exact"}),
        params={"workspace_id": f"eq.{workspace_id}", "select": "id", "limit": "1"},
        timeout=8,
    )
    remaining = 0
    if count_resp.ok:
        cr = count_resp.headers.get("content-range", "")
        if "/" in cr and cr.split("/")[-1].isdigit():
            remaining = int(cr.split("/")[-1])

    return {
        "action": latest.get("action", "Last change"),
        "saved_at_utc": latest.get("created_at"),
        "state": latest.get("state"),
        "remaining_undo_steps": remaining,
    }


def sb_list_undo(limit: int = 5) -> List[Dict[str, Any]]:
    url, _, workspace_id = _config()
    resp = _SESSION.get(
        f"{url}/rest/v1/undo_history",
        headers=_headers(),
        params={
            "workspace_id": f"eq.{workspace_id}",
            "select": "action,created_at",
            "order": "id.desc",
            "limit": str(limit),
        },
        timeout=10,
    )
    resp.raise_for_status()
    return [
        {"action": r.get("action"), "saved_at_utc": r.get("created_at")}
        for r in resp.json()
    ]


def sb_load_zerodha_snapshot() -> Optional[Dict[str, Any]]:
    url, _, workspace_id = _config()
    resp = _SESSION.get(
        f"{url}/rest/v1/zerodha_snapshots",
        headers=_headers(),
        params={"id": f"eq.{workspace_id}", "select": "data", "limit": "1"},
        timeout=12,
    )
    resp.raise_for_status()
    rows = resp.json()
    if not rows:
        return None
    return rows[0].get("data")


def sb_save_zerodha_snapshot(snapshot: Dict[str, Any]) -> Dict[str, Any]:
    url, _, workspace_id = _config()
    payload = {
        "id": workspace_id,
        "data": snapshot,
        "synced_at": datetime.now(timezone.utc).isoformat(),
    }
    resp = _SESSION.post(
        f"{url}/rest/v1/zerodha_snapshots",
        headers=_headers({"Prefer": "resolution=merge-duplicates,return=minimal"}),
        json=payload,
        timeout=12,
    )
    resp.raise_for_status()
    return snapshot
