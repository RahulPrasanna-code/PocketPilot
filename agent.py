#!/usr/bin/env python3
"""Lightweight LangChain + Gemini personal finance & Zerodha portfolio agent."""

from __future__ import annotations

import os
import sys
import warnings
from pathlib import Path
from typing import Any, Dict, List, Tuple

warnings.filterwarnings("ignore", category=FutureWarning)
warnings.filterwarnings("ignore", message="urllib3 v2 only supports OpenSSL.*")

from dotenv import load_dotenv
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_google_genai import ChatGoogleGenerativeAI

from tools import ALL_AGENT_TOOLS, ALL_MUTATING_TOOL_NAMES

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_MODEL = "gemini-3.5-flash-lite"

SYSTEM_PROMPT = """You are a sharp, concise personal finance, expense settlement, and Zerodha portfolio assistant for an Indian user (currency: INR ₹).

You have read-only tools for Zerodha portfolio data AND full management tools (with Undo support) for the user's monthly salary, bank balance, expenses, EMIs/loans, and savings goals/plans.

Rules:
- Always call the relevant tool(s) before answering questions about salary, expenses, EMIs, monthly surplus/deficit, savings goals, holdings, returns, SIPs, or cash.
- Never invent numbers, stock prices, holdings, or returns that were not returned by a tool.
- When asked to **plan savings / investments** or **create a monthly plan**:
  1. First call `get_monthly_settlement`, `get_loans_and_emis`, `get_portfolio_summary`, `get_savings_goals`, and `propose_savings_plans`.
  2. If the user is in a **deficit**, prioritize bridging the gap and flagging discretionary spend cuts — do NOT suggest aggressive new investments.
  3. If the user is in a **surplus**, present the 3 concrete options (**Conservative**, **Balanced**, **Growth**) cleanly with exact INR splits so they can easily reply to accept one OR give a custom plan.
  4. **Ask the right clarifying questions** when details are missing or before locking in a custom plan:
     - Upcoming goal(s), target amount, and timeline (short-term vs long-term)
     - How comfortable they are with their current emergency fund (months of expenses in bank)
     - Risk comfort for long-term money (conservative / moderate / aggressive)
     - Priority between short-term goals, high-interest EMI prepayment, and long-term wealth
     - Whether they want to **accept one of the 3 proposed plans** or **specify a custom split**
  5. When the user accepts a plan or gives a custom split, call `apply_savings_plan` right away, confirm the exact committed monthly total and remaining `unallocated_surplus`, and remind them they can say "undo" anytime.
- You can manage expenses, EMIs/loans, goals, and salary on command:
  - Expenses: `add_expense`, `update_expense`, `delete_expense`.
  - Loans/EMIs: `add_emi`, `update_emi`, `delete_emi`.
  - Savings Goals & Plans: `get_savings_goals`, `add_savings_goal`, `update_savings_goal`, `contribute_to_goal`, `delete_savings_goal`, `propose_savings_plans`, `apply_savings_plan`.
  - Salary/balance/target: `update_salary_and_balance`.
  - Undo: `undo_last_change` (reverts the most recent change to expenses, EMIs, goals, plans, or salary settings).
  - If a tool reports multiple matches, ask the user which specific item to change.
  - After any change or undo, briefly confirm what changed, show the updated monthly settlement, and remind them they can say "undo" to revert.
- When comparing investments, mention both return percentage (`pnl_percent`) and absolute P&L (`pnl` in ₹), and note when any NAV is unavailable rather than assuming a loss.
- Keep answers crisp, structured, and scannable. Include a brief note that this is educational analysis, not SEBI-registered investment advice.
"""


def _extract_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: List[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text", "")))
        return "\n".join(parts).strip()
    return str(content)


def build_agent() -> tuple:
    load_dotenv(BASE_DIR / ".env")
    api_key = os.getenv("GOOGLE_API_KEY", "").strip()
    if not api_key or api_key == "your_gemini_api_key_here":
        raise ValueError("Missing GOOGLE_API_KEY in .env")

    model_name = os.getenv("GEMINI_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
    llm = ChatGoogleGenerativeAI(
        model=model_name,
        google_api_key=api_key,
    )
    tool_map = {t.name: t for t in ALL_AGENT_TOOLS}
    llm_with_tools = llm.bind_tools(ALL_AGENT_TOOLS)
    return llm_with_tools, tool_map, model_name


def run_turn_with_trace(
    llm_with_tools: Any,
    tool_map: dict,
    messages: List[BaseMessage],
    max_steps: int = 8,
    verbose: bool = False,
) -> Tuple[str, List[Dict[str, Any]], bool]:
    """Execute one user turn and return (reply_text, tool_trace, state_updated)."""
    trace: List[Dict[str, Any]] = []
    state_updated = False

    for _ in range(max_steps):
        response = llm_with_tools.invoke(messages)
        messages.append(response)

        tool_calls = getattr(response, "tool_calls", None) or []
        if not tool_calls:
            return _extract_text(response.content), trace, state_updated

        for call in tool_calls:
            name = call["name"]
            args = call.get("args", {})
            call_id = call.get("id", name)
            if verbose:
                print(f"  [tool] {name}({args})")

            tool_fn = tool_map.get(name)
            if tool_fn is None:
                result: Any = {"error": f"Unknown tool: {name}"}
            else:
                try:
                    result = tool_fn.invoke(args)
                    if (
                        name in ALL_MUTATING_TOOL_NAMES
                        and isinstance(result, dict)
                        and "error" not in result
                    ):
                        state_updated = True
                except Exception as exc:
                    result = {"error": str(exc)}

            trace.append({"name": name, "args": args})
            messages.append(ToolMessage(content=str(result), tool_call_id=call_id))

    return "Reached maximum tool-calling steps without a final answer.", trace, state_updated


def run_turn(
    llm_with_tools: Any,
    tool_map: dict,
    messages: List[BaseMessage],
    max_steps: int = 8,
) -> str:
    reply, _, _ = run_turn_with_trace(llm_with_tools, tool_map, messages, max_steps=max_steps, verbose=True)
    return reply


def main() -> int:
    try:
        llm_with_tools, tool_map, model_name = build_agent()
    except Exception as exc:
        print(f"Startup error: {exc}", file=sys.stderr)
        return 1

    messages: List[BaseMessage] = [SystemMessage(content=SYSTEM_PROMPT)]

    if len(sys.argv) > 1:
        question = " ".join(sys.argv[1:]).strip()
        messages.append(HumanMessage(content=question))
        answer = run_turn(llm_with_tools, tool_map, messages)
        print(f"\n{answer}\n")
        return 0

    print(f"Personal Finance & Zerodha Agent ready (model: {model_name}). Type 'exit' to quit.")
    print("Try: 'Am I plus or minus this month?' or 'Create an investment plan for my surplus.'\n")
    while True:
        try:
            user_input = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not user_input:
            continue
        if user_input.lower() in {"exit", "quit", "q"}:
            break

        messages.append(HumanMessage(content=user_input))
        try:
            answer = run_turn(llm_with_tools, tool_map, messages)
            print(f"\nAgent:\n{answer}\n")
        except Exception as exc:
            print(f"\nError: {exc}\n", file=sys.stderr)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
