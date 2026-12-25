#!/usr/bin/env python3
"""Lightweight FastAPI backend for the personal expense, EMI, Zerodha & AI agent web app."""

from __future__ import annotations

from pathlib import Path
import base64
import hashlib
import hmac
import os
import time
from collections import defaultdict, deque
from typing import Any, Deque, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from agent import SYSTEM_PROMPT, build_agent, run_turn_with_trace
from storage import (
    EXPENSE_CATEGORIES,
    add_emi_item,
    add_expense_item,
    add_goal_item,
    apply_savings_plan,
    calculate_settlement,
    contribute_to_goal_item,
    delete_emi_item,
    delete_expense_item,
    delete_goal_item,
    get_active_zerodha_snapshot,
    get_undo_history_summary,
    is_demo_mode,
    list_goals,
    load_state,
    propose_savings_plans,
    reset_mock_state,
    save_active_zerodha_snapshot,
    storage_backend_name,
    sync_due_emis_for_month,
    undo_last_state_change,
    update_salary_settings,
)
from zerodha import (
    DEFAULT_SNAPSHOT_PATH,
    ZerodhaClient,
    ZerodhaConfig,
    enrich_snapshot_with_amfi,
    load_cached_snapshot,
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_INDEX = BASE_DIR / "static" / "index.html"
STATIC_MINIMAL = BASE_DIR / "static" / "minimal.html"
STATIC_LOGIN = BASE_DIR / "static" / "login.html"

SESSION_COOKIE_NAME = "pp_session"
SESSION_TTL_SECONDS = 14 * 24 * 60 * 60  # 14 days
PUBLIC_PATHS = {"/login", "/api/auth/login", "/api/auth/logout", "/api/auth/status", "/favicon.ico"}


def _auth_required() -> bool:
    return os.getenv("AUTH_REQUIRED", "true").strip().lower() not in {"0", "false", "no"}


def _configured_password() -> str:
    return os.getenv("APP_PASSWORD", "").strip()


def _configured_username() -> str:
    return os.getenv("APP_USERNAME", "").strip()


def _session_secret() -> bytes:
    secret = os.getenv("SESSION_SECRET", "").strip()
    if secret:
        return secret.encode("utf-8")
    pw = _configured_password()
    if not pw:
        return b""
    return hashlib.sha256(f"pocket-pilot-session:{pw}".encode("utf-8")).digest()


def _create_session_token(username: str = "owner") -> str:
    exp = int(time.time()) + SESSION_TTL_SECONDS
    payload = f"{username}|{exp}".encode("utf-8")
    sig = hmac.new(_session_secret(), payload, hashlib.sha256).digest()
    return f"{base64.urlsafe_b64encode(payload).decode()}.{base64.urlsafe_b64encode(sig).decode()}"


def _verify_session_token(token: str) -> bool:
    secret = _session_secret()
    if not token or not secret or "." not in token:
        return False
    try:
        payload_b64, sig_b64 = token.split(".", 1)
        payload = base64.urlsafe_b64decode(payload_b64.encode())
        sig = base64.urlsafe_b64decode(sig_b64.encode())
        expected = hmac.new(secret, payload, hashlib.sha256).digest()
        if not hmac.compare_digest(sig, expected):
            return False
        _, exp_s = payload.decode("utf-8").rsplit("|", 1)
        return int(exp_s) > int(time.time())
    except Exception:
        return False


def _is_authenticated(request: Request) -> bool:
    if not _auth_required():
        return True
    token = request.cookies.get(SESSION_COOKIE_NAME, "")
    return _verify_session_token(token)


app = FastAPI(title="Pocket Pilot — Personal Finance & Zerodha Assistant", version="0.1.0")
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")


@app.middleware("http")
async def enforce_owner_auth(request: Request, call_next):
    path = request.url.path
    if not _auth_required() or path in PUBLIC_PATHS or path.startswith("/static/"):
        return await call_next(request)

    if not _configured_password():
        # Fail closed so an unconfigured deployment is never accidentally public
        if path.startswith("/api/"):
            return JSONResponse(
                status_code=503,
                content={"detail": "APP_PASSWORD is not set on the server. Configure APP_PASSWORD to unlock Pocket Pilot."},
            )
        return RedirectResponse(url="/login", status_code=302)

    if not _is_authenticated(request):
        if path.startswith("/api/"):
            return JSONResponse(status_code=401, content={"detail": "Authentication required."})
        return RedirectResponse(url="/login", status_code=302)

    return await call_next(request)

# Lazy-initialized single-session agent state (fine for lightweight local trial)
_agent_bundle: Optional[tuple] = None
_chat_history: List[BaseMessage] = [SystemMessage(content=SYSTEM_PROMPT)]

# Lightweight per-IP rate limiter for DEMO_MODE (protects shared Gemini quota)
DEMO_CHAT_LIMIT = max(1, int(os.getenv("DEMO_CHAT_LIMIT_PER_IP", "5")))
DEMO_CHAT_WINDOW_SECONDS = max(60, int(os.getenv("DEMO_CHAT_WINDOW_SECONDS", "86400")))
_demo_chat_hits: Dict[str, Deque[float]] = defaultdict(deque)


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "").strip()
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _check_demo_rate_limit(request: Request) -> Optional[int]:
    """Enforce per-IP limit only in DEMO_MODE. Returns remaining requests or None."""
    if not is_demo_mode():
        return None
    ip = _client_ip(request)
    now = time.time()
    cutoff = now - DEMO_CHAT_WINDOW_SECONDS
    hits = _demo_chat_hits[ip]
    while hits and hits[0] <= cutoff:
        hits.popleft()
    if len(hits) >= DEMO_CHAT_LIMIT:
        raise HTTPException(
            status_code=429,
            detail=(
                f"Demo limit reached ({DEMO_CHAT_LIMIT} AI requests per IP per day). "
                "Self-host Pocket Pilot from GitHub with your own Gemini API key for unlimited use!"
            ),
        )
    hits.append(now)
    return DEMO_CHAT_LIMIT - len(hits)


def _get_agent() -> tuple:
    global _agent_bundle
    if _agent_bundle is None:
        _agent_bundle = build_agent()
    return _agent_bundle


def _build_overview() -> Dict[str, Any]:
    # Load state once from DB instead of 3 separate round-trips
    state = load_state()
    auto_posted = sync_due_emis_for_month(state=state)
    zerodha_snapshot = get_active_zerodha_snapshot()
    settlement = calculate_settlement(state, zerodha_snapshot)
    return {
        "settlement": settlement,
        "state": state,
        "categories": EXPENSE_CATEGORIES,
        "zerodha": zerodha_snapshot,
        "goals": list_goals(state=state),
        "proposed_plans": propose_savings_plans(state, zerodha_snapshot),
        "undo_history": get_undo_history_summary(limit=5),
        "auto_posted_emis": auto_posted,
        "storage_backend": storage_backend_name(),
        "demo_mode": is_demo_mode(),
    }


class SalaryUpdate(BaseModel):
    monthly_salary: Optional[float] = Field(default=None, ge=0)
    bank_balance: Optional[float] = None
    monthly_savings_target: Optional[float] = Field(default=None, ge=0)
    month: Optional[str] = None


class ExpenseCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=120)
    amount: float = Field(..., gt=0)
    category: str = "Other"
    kind: str = "variable"
    date: Optional[str] = None


class EmiCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    monthly_amount: float = Field(..., gt=0)
    emi_day: int = Field(default=5, ge=1, le=31)
    lender: str = ""
    interest_rate: float = Field(default=0.0, ge=0, le=100)
    remaining_months: int = Field(default=12, ge=0, le=600)
    remaining_principal: float = Field(default=0.0, ge=0)


class GoalCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    target_amount: float = Field(..., gt=0)
    target_months: int = Field(default=6, ge=1, le=360)
    saved_amount: float = Field(default=0.0, ge=0)
    monthly_contribution: Optional[float] = Field(default=None, ge=0)
    priority: str = "medium"
    risk_preference: str = "low"
    vehicle: str = ""
    notes: str = ""


class GoalContribute(BaseModel):
    amount: float = Field(..., gt=0)


class PlanApplyRequest(BaseModel):
    plan_name: str = Field(..., min_length=1, max_length=120)
    allocations: List[Dict[str, Any]] = Field(..., min_length=1)


class LoginRequest(BaseModel):
    username: str = ""
    password: str = Field(..., min_length=1)


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)


@app.get("/login", include_in_schema=False)
def login_page() -> FileResponse:
    return FileResponse(STATIC_LOGIN)


@app.get("/api/auth/status")
def auth_status(request: Request) -> Dict[str, Any]:
    return {
        "auth_required": _auth_required(),
        "authenticated": _is_authenticated(request),
        "username_required": bool(_configured_username()),
        "configured": bool(_configured_password()),
    }


@app.post("/api/auth/login")
def login(payload: LoginRequest, request: Request, response: Response) -> Dict[str, Any]:
    expected_pw = _configured_password()
    if not expected_pw:
        raise HTTPException(
            status_code=503,
            detail="APP_PASSWORD is not configured on the server.",
        )
    expected_user = _configured_username()
    user_ok = True if not expected_user else hmac.compare_digest(payload.username.strip(), expected_user)
    pw_ok = hmac.compare_digest(payload.password, expected_pw)
    if not (user_ok and pw_ok):
        raise HTTPException(status_code=401, detail="Invalid credentials.")

    token = _create_session_token(expected_user or "owner")
    is_https = (
        request.url.scheme == "https"
        or request.headers.get("x-forwarded-proto", "").lower() == "https"
    )
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=is_https,
        path="/",
    )
    return {"ok": True}


@app.post("/api/auth/logout")
def logout(response: Response) -> Dict[str, Any]:
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return {"ok": True}


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC_INDEX)


@app.get("/minimal", include_in_schema=False)
def minimal_view() -> FileResponse:
    return FileResponse(STATIC_MINIMAL)


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> Response:
    return Response(status_code=204)


@app.get("/api/overview")
def get_overview() -> Dict[str, Any]:
    return _build_overview()


@app.post("/api/salary")
def save_salary(payload: SalaryUpdate) -> Dict[str, Any]:
    update_salary_settings(
        monthly_salary=payload.monthly_salary,
        bank_balance=payload.bank_balance,
        monthly_savings_target=payload.monthly_savings_target,
        month=payload.month,
    )
    return _build_overview()


@app.post("/api/expenses")
def create_expense(payload: ExpenseCreate) -> Dict[str, Any]:
    item = add_expense_item(
        title=payload.title,
        amount=payload.amount,
        category=payload.category,
        kind=payload.kind,
        date=payload.date,
    )
    return {"item": item, "overview": _build_overview()}


@app.delete("/api/expenses/{expense_id}")
def remove_expense(expense_id: str) -> Dict[str, Any]:
    if not delete_expense_item(expense_id):
        raise HTTPException(status_code=404, detail="Expense not found")
    return _build_overview()


@app.post("/api/emis")
def create_emi(payload: EmiCreate) -> Dict[str, Any]:
    item = add_emi_item(
        name=payload.name,
        monthly_amount=payload.monthly_amount,
        emi_day=payload.emi_day,
        lender=payload.lender,
        interest_rate=payload.interest_rate,
        remaining_months=payload.remaining_months,
        remaining_principal=payload.remaining_principal,
    )
    return {"item": item, "overview": _build_overview()}


@app.delete("/api/emis/{emi_id}")
def remove_emi(emi_id: str) -> Dict[str, Any]:
    if not delete_emi_item(emi_id):
        raise HTTPException(status_code=404, detail="EMI not found")
    return _build_overview()


@app.post("/api/goals")
def create_goal(payload: GoalCreate) -> Dict[str, Any]:
    goal = add_goal_item(
        name=payload.name,
        target_amount=payload.target_amount,
        target_months=payload.target_months,
        saved_amount=payload.saved_amount,
        monthly_contribution=payload.monthly_contribution,
        priority=payload.priority,
        risk_preference=payload.risk_preference,
        vehicle=payload.vehicle,
        notes=payload.notes,
    )
    return {"goal": goal, "overview": _build_overview()}


@app.post("/api/goals/{goal_id}/contribute")
def contribute_goal(goal_id: str, payload: GoalContribute) -> Dict[str, Any]:
    result = contribute_to_goal_item(goal_id, payload.amount)
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    return {"result": result, "overview": _build_overview()}


@app.delete("/api/goals/{goal_id}")
def remove_goal(goal_id: str) -> Dict[str, Any]:
    if not delete_goal_item(goal_id):
        raise HTTPException(status_code=404, detail="Goal not found")
    return _build_overview()


@app.get("/api/goals/plans")
def get_savings_plans() -> Dict[str, Any]:
    return propose_savings_plans()


@app.post("/api/goals/apply-plan")
def apply_plan_endpoint(payload: PlanApplyRequest) -> Dict[str, Any]:
    result = apply_savings_plan(payload.plan_name, payload.allocations)
    return {"result": result, "overview": _build_overview()}


@app.post("/api/reset-mock")
def reset_mock() -> Dict[str, Any]:
    reset_mock_state()
    return _build_overview()


@app.post("/api/undo")
def undo_last() -> Dict[str, Any]:
    result = undo_last_state_change()
    if result is None:
        raise HTTPException(status_code=400, detail="Nothing to undo.")
    return {"undone": result, "overview": _build_overview()}


@app.get("/api/zerodha/connect")
def zerodha_connect(request: Request) -> Dict[str, Any]:
    """Return the Zerodha Kite OAuth login URL so the user can connect in-browser."""
    try:
        config = ZerodhaConfig.from_env()
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail=f"{exc} Add KITE_API_KEY and KITE_API_SECRET to your environment variables.",
        )
    client = ZerodhaClient(config)
    base_url = str(request.base_url).rstrip("/")
    suggested_redirect = f"{base_url}/callback"
    return {
        "login_url": client.login_url(),
        "configured_redirect_url": config.redirect_url,
        "suggested_redirect_url": suggested_redirect,
    }


@app.get("/callback", include_in_schema=False)
@app.get("/api/zerodha/callback", include_in_schema=False)
def zerodha_callback(
    request_token: Optional[str] = None,
    status: Optional[str] = None,
) -> RedirectResponse:
    """Handle Zerodha Kite OAuth redirect and sync the read-only portfolio snapshot."""
    if status != "success" or not request_token:
        return RedirectResponse(url="/?zerodha=failed", status_code=302)
    try:
        config = ZerodhaConfig.from_env()
        client = ZerodhaClient(config)
        client.create_session(request_token)
        snapshot = client.fetch_portfolio_snapshot()
        save_active_zerodha_snapshot(snapshot)
    except Exception:
        return RedirectResponse(url="/?zerodha=error", status_code=302)
    return RedirectResponse(url="/?zerodha=connected", status_code=302)


@app.post("/api/zerodha/refresh-navs")
def refresh_zerodha_navs() -> Dict[str, Any]:
    snapshot = get_active_zerodha_snapshot()
    if not snapshot:
        raise HTTPException(
            status_code=404,
            detail="Zerodha is not connected yet. Click Connect Zerodha to sync your portfolio.",
        )
    if snapshot.get("demo"):
        return {"updated_count": 0, "overview": _build_overview()}
    try:
        updated_snapshot, count = enrich_snapshot_with_amfi(snapshot)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"AMFI NAV fetch failed: {exc}")

    save_active_zerodha_snapshot(updated_snapshot)
    return {"updated_count": count, "overview": _build_overview()}


@app.post("/api/chat/reset")
def reset_chat() -> Dict[str, Any]:
    global _chat_history
    _chat_history = [SystemMessage(content=SYSTEM_PROMPT)]
    return {"ok": True}


@app.post("/api/chat")
def chat(payload: ChatRequest, request: Request) -> Dict[str, Any]:
    remaining_demo = _check_demo_rate_limit(request)

    try:
        llm_with_tools, tool_map, model_name = _get_agent()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Agent configuration error: {exc}")

    _chat_history.append(HumanMessage(content=payload.message.strip()))
    try:
        reply, tool_calls, state_updated = run_turn_with_trace(
            llm_with_tools,
            tool_map,
            _chat_history,
            verbose=False,
        )
    except Exception as exc:
        # Remove the failed user message so history stays clean
        _chat_history.pop()
        raise HTTPException(status_code=500, detail=str(exc))

    result: Dict[str, Any] = {
        "reply": reply,
        "tool_calls": tool_calls,
        "state_updated": state_updated,
        "model": model_name,
        "overview": _build_overview() if state_updated else None,
    }
    if remaining_demo is not None:
        result["demo_requests_remaining"] = remaining_demo
    return result
