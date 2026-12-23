from __future__ import annotations

from typing import Any, Dict, Optional

from langchain_core.tools import tool

from storage import (
    EXPENSE_CATEGORIES,
    add_emi_item,
    add_expense_item,
    calculate_settlement,
    delete_emi_by_identifier,
    delete_expense_by_identifier,
    get_undo_history_summary,
    load_state,
    undo_last_state_change,
    update_emi_item,
    update_expense_item,
    update_salary_settings,
)


def _settlement_snapshot() -> Dict[str, Any]:
    s = calculate_settlement()
    return {
        "total_expenses": s["total_expenses"],
        "total_emis": s["total_emis"],
        "monthly_salary": s["monthly_salary"],
        "bank_balance": s["bank_balance"],
        "net_settlement": s["net_settlement"],
        "status": s["status"],
    }


@tool
def get_monthly_settlement() -> Dict[str, Any]:
    """Calculate the user's monthly cashflow settlement (Salary - Expenses - EMIs - Active Zerodha SIPs)."""
    return calculate_settlement()


@tool
def get_expenses_breakdown() -> Dict[str, Any]:
    """Get all logged monthly expenses and totals grouped by category."""
    state = load_state()
    settlement = calculate_settlement(state)
    return {
        "month": state.get("month"),
        "total_expenses": settlement["total_expenses"],
        "fixed_expenses": settlement["fixed_expenses"],
        "variable_expenses": settlement["variable_expenses"],
        "by_category": settlement["categories"],
        "items": state.get("expenses", []),
    }


@tool
def get_loans_and_emis() -> Dict[str, Any]:
    """Get all active loans and EMIs with monthly amount, due day, status this month (posted/upcoming), interest rate, and remaining balance."""
    state = load_state()
    settlement = calculate_settlement(state)
    posted_ids = set(settlement.get("posted_emi_ids", []))
    emis = []
    for e in state.get("emis", []):
        emis.append(
            {
                **e,
                "emi_day": e.get("emi_day", 5),
                "status_this_month": "auto-posted to expenses" if e.get("id") in posted_ids else "upcoming",
            }
        )
    total_principal = round(sum(float(e.get("remaining_principal") or 0.0) for e in emis), 2)
    return {
        "month": state.get("month"),
        "count": len(emis),
        "total_monthly_emi": settlement["total_emis"],
        "posted_emis_this_month": settlement["posted_emis"],
        "upcoming_emis_this_month": settlement["upcoming_emis"],
        "total_remaining_principal": total_principal,
        "emis": emis,
    }


@tool
def add_expense(title: str, amount: float, category: str = "Other", kind: str = "variable") -> Dict[str, Any]:
    """Log a new monthly expense entry into the user's tracker.

    Args:
        title: Short description of the spend (e.g., 'Coffee', 'Electricity bill').
        amount: Positive amount in INR (₹).
        category: One of Housing, Food & Dining, Groceries, Transport, Utilities, Subscriptions, Shopping, Health, Other.
        kind: Either 'fixed' or 'variable'.
    """
    if amount <= 0:
        return {"error": "Amount must be greater than 0."}
    cat = category if category in EXPENSE_CATEGORIES else "Other"
    item = add_expense_item(title=title, amount=amount, category=cat, kind=kind)
    return {"added": item, "settlement": _settlement_snapshot()}


@tool
def update_expense(
    identifier: str,
    title: Optional[str] = None,
    amount: Optional[float] = None,
    category: Optional[str] = None,
    kind: Optional[str] = None,
    date: Optional[str] = None,
) -> Dict[str, Any]:
    """Update an existing expense by its id or title (case-insensitive).

    Args:
        identifier: Expense id (e.g. 'exp_ab12cd34') or title/partial title (e.g. 'Coffee').
        title: New description (optional).
        amount: New positive amount in INR (optional).
        category: New category from the allowed list (optional).
        kind: 'fixed' or 'variable' (optional).
        date: YYYY-MM-DD date (optional).
    """
    result = update_expense_item(
        identifier=identifier,
        title=title,
        amount=amount,
        category=category,
        kind=kind,
        date=date,
    )
    if "error" in result:
        return result
    return {**result, "settlement": _settlement_snapshot()}


@tool
def delete_expense(identifier: str) -> Dict[str, Any]:
    """Delete an existing expense by its id or title (case-insensitive).

    Args:
        identifier: Expense id (e.g. 'exp_ab12cd34') or title/partial title (e.g. 'Coffee').
    """
    result = delete_expense_by_identifier(identifier)
    if "error" in result:
        return result
    return {**result, "settlement": _settlement_snapshot()}


@tool
def add_emi(
    name: str,
    monthly_amount: float,
    emi_day: int = 5,
    lender: str = "Bank",
    interest_rate: float = 0.0,
    remaining_months: int = 12,
    remaining_principal: float = 0.0,
) -> Dict[str, Any]:
    """Add a new loan or EMI entry to the user's monthly obligations.

    Args:
        name: Loan or EMI name (e.g. 'Bike Loan EMI').
        monthly_amount: Monthly EMI amount in INR (₹), must be > 0.
        emi_day: Day of month the EMI is debited (1-31). If already passed this month, it auto-posts to expenses.
        lender: Bank or card issuer name.
        interest_rate: Annual interest rate percentage (e.g. 9.5).
        remaining_months: Number of monthly instalments left.
        remaining_principal: Remaining principal balance in INR (₹).
    """
    if monthly_amount <= 0:
        return {"error": "Monthly EMI amount must be greater than 0."}
    item = add_emi_item(
        name=name,
        monthly_amount=monthly_amount,
        emi_day=emi_day,
        lender=lender,
        interest_rate=interest_rate,
        remaining_months=remaining_months,
        remaining_principal=remaining_principal,
    )
    return {"added": item, "settlement": _settlement_snapshot()}


@tool
def update_emi(
    identifier: str,
    name: Optional[str] = None,
    monthly_amount: Optional[float] = None,
    emi_day: Optional[int] = None,
    lender: Optional[str] = None,
    interest_rate: Optional[float] = None,
    remaining_months: Optional[int] = None,
    remaining_principal: Optional[float] = None,
) -> Dict[str, Any]:
    """Update an existing loan/EMI by its id or name (case-insensitive).

    Args:
        identifier: EMI id (e.g. 'emi_car') or name/partial name (e.g. 'Car Loan').
        name: Updated loan name (optional).
        monthly_amount: Updated monthly EMI in INR (optional).
        emi_day: Updated day of month the EMI is debited (1-31, optional).
        lender: Updated lender name (optional).
        interest_rate: Updated annual interest rate % (optional).
        remaining_months: Updated remaining tenure in months (optional).
        remaining_principal: Updated remaining principal in INR (optional).
    """
    result = update_emi_item(
        identifier=identifier,
        name=name,
        monthly_amount=monthly_amount,
        emi_day=emi_day,
        lender=lender,
        interest_rate=interest_rate,
        remaining_months=remaining_months,
        remaining_principal=remaining_principal,
    )
    if "error" in result:
        return result
    return {**result, "settlement": _settlement_snapshot()}


@tool
def delete_emi(identifier: str) -> Dict[str, Any]:
    """Delete/close an existing loan or EMI by its id or name (case-insensitive).

    Args:
        identifier: EMI id (e.g. 'emi_laptop') or name/partial name (e.g. 'Laptop').
    """
    result = delete_emi_by_identifier(identifier)
    if "error" in result:
        return result
    return {**result, "settlement": _settlement_snapshot()}


@tool
def update_salary_and_balance(
    monthly_salary: Optional[float] = None,
    bank_balance: Optional[float] = None,
    monthly_savings_target: Optional[float] = None,
) -> Dict[str, Any]:
    """Update the user's monthly take-home salary, bank balance, or monthly savings target.

    Args:
        monthly_salary: New monthly take-home salary in INR (optional).
        bank_balance: New bank balance in INR (optional).
        monthly_savings_target: New monthly savings target in INR (optional).
    """
    if monthly_salary is None and bank_balance is None and monthly_savings_target is None:
        return {"error": "Provide at least one field to update."}
    update_salary_settings(
        monthly_salary=monthly_salary,
        bank_balance=bank_balance,
        monthly_savings_target=monthly_savings_target,
    )
    return {"updated": True, "settlement": _settlement_snapshot()}


@tool
def undo_last_change() -> Dict[str, Any]:
    """Undo the most recent change made to expenses, EMIs/loans, or salary settings."""
    result = undo_last_state_change()
    if result is None:
        return {"error": "Nothing to undo — the undo history is empty."}
    return {
        **result,
        "recent_remaining_history": get_undo_history_summary(limit=3),
        "settlement": _settlement_snapshot(),
    }


MUTATING_FINANCE_TOOL_NAMES = {
    "add_expense",
    "update_expense",
    "delete_expense",
    "add_emi",
    "update_emi",
    "delete_emi",
    "update_salary_and_balance",
    "undo_last_change",
}

ALL_FINANCE_TOOLS = [
    get_monthly_settlement,
    get_expenses_breakdown,
    get_loans_and_emis,
    add_expense,
    update_expense,
    delete_expense,
    add_emi,
    update_emi,
    delete_emi,
    update_salary_and_balance,
    undo_last_change,
]
