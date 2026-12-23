from __future__ import annotations

from typing import Any, Dict, List, Optional

from langchain_core.tools import tool

from storage import (
    add_goal_item,
    apply_savings_plan as apply_plan_in_storage,
    calculate_settlement,
    contribute_to_goal_item,
    delete_goal_by_identifier,
    list_goals,
    propose_savings_plans as build_savings_plans,
    update_goal_item,
)


def _goal_settlement_summary() -> Dict[str, Any]:
    s = calculate_settlement()
    return {
        "net_settlement": s["net_settlement"],
        "investable_surplus": s["investable_surplus"],
        "active_goals_monthly": s["active_goals_monthly"],
        "unallocated_surplus": s["unallocated_surplus"],
        "active_plan_name": s.get("active_plan_name"),
    }


@tool
def get_savings_goals() -> Dict[str, Any]:
    """List all savings goals with progress %, remaining amount, monthly commitment, and unallocated surplus."""
    goals = list_goals()
    return {
        "count": len(goals),
        "goals": goals,
        "settlement": _goal_settlement_summary(),
    }


@tool
def add_savings_goal(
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
    """Create a new savings goal. Auto-calculates monthly_contribution if omitted.

    Args:
        name: Short goal name (e.g. 'Bike Accessory', 'Emergency Fund', 'Goa Trip').
        target_amount: Total target amount in INR (₹).
        target_months: Desired timeline in months.
        saved_amount: Amount already saved toward this goal in INR (default 0).
        monthly_contribution: Monthly amount to commit in INR (optional — auto-computed from remaining/months).
        priority: One of 'high', 'medium', 'low'.
        risk_preference: One of 'low' (RD/FD/liquid), 'moderate' (hybrid/debt), 'high' (equity/index SIP).
        vehicle: Suggested parking instrument (optional).
        notes: Short note or context (optional).
    """
    if target_amount <= 0:
        return {"error": "Target amount must be greater than 0."}
    goal = add_goal_item(
        name=name,
        target_amount=target_amount,
        target_months=target_months,
        saved_amount=saved_amount,
        monthly_contribution=monthly_contribution,
        priority=priority,
        risk_preference=risk_preference,
        vehicle=vehicle,
        notes=notes,
    )
    return {"added": goal, "settlement": _goal_settlement_summary()}


@tool
def update_savings_goal(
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
    """Update an existing savings goal by id or name (case-insensitive).

    Args:
        identifier: Goal id (e.g. 'goal_bike_acc') or name/partial name (e.g. 'Bike Accessory').
        name: Updated goal name (optional).
        target_amount: Updated target INR amount (optional).
        saved_amount: Updated saved INR amount (optional).
        monthly_contribution: Updated monthly commitment in INR (optional).
        target_months: Updated timeline in months (optional).
        priority: 'high', 'medium', or 'low' (optional).
        risk_preference: 'low', 'moderate', or 'high' (optional).
        vehicle: Updated parking instrument (optional).
        status: 'active', 'paused', or 'completed' (optional).
        notes: Updated notes (optional).
    """
    result = update_goal_item(
        identifier=identifier,
        name=name,
        target_amount=target_amount,
        saved_amount=saved_amount,
        monthly_contribution=monthly_contribution,
        target_months=target_months,
        priority=priority,
        risk_preference=risk_preference,
        vehicle=vehicle,
        status=status,
        notes=notes,
    )
    if "error" in result:
        return result
    return {**result, "settlement": _goal_settlement_summary()}


@tool
def contribute_to_goal(identifier: str, amount: float) -> Dict[str, Any]:
    """Record a deposit/contribution toward a savings goal (auto-marks completed when target is reached).

    Args:
        identifier: Goal id or name/partial name.
        amount: Positive INR amount added to the goal.
    """
    result = contribute_to_goal_item(identifier=identifier, amount=amount)
    if "error" in result:
        return result
    return {**result, "settlement": _goal_settlement_summary()}


@tool
def delete_savings_goal(identifier: str) -> Dict[str, Any]:
    """Delete a savings goal by id or name (case-insensitive)."""
    result = delete_goal_by_identifier(identifier)
    if "error" in result:
        return result
    return {**result, "settlement": _goal_settlement_summary()}


@tool
def propose_savings_plans() -> Dict[str, Any]:
    """Generate 3 concrete monthly savings plans (Conservative, Balanced, Growth) based on live surplus, bank balance, EMIs, and active goals."""
    return build_savings_plans()


@tool
def apply_savings_plan(plan_name: str, allocations: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Accept one of the proposed savings plans or apply a custom user-defined monthly plan into the goal tracker.

    Args:
        plan_name: Name of the accepted or custom plan (e.g. 'Balanced', 'Conservative', 'Growth', or 'Custom Plan').
        allocations: List of dicts, each with 'label' (goal name), 'amount' (monthly INR), and optional 'vehicle', 'kind' ('goal'|'emergency'|'debt'|'equity'), 'goal_id'.
    """
    if not allocations:
        return {"error": "Provide at least one allocation item to apply a plan."}
    result = apply_plan_in_storage(plan_name=plan_name, allocations=allocations)
    return {**result, "settlement": _goal_settlement_summary()}


MUTATING_GOAL_TOOL_NAMES = {
    "add_savings_goal",
    "update_savings_goal",
    "contribute_to_goal",
    "delete_savings_goal",
    "apply_savings_plan",
}

ALL_GOAL_TOOLS = [
    get_savings_goals,
    add_savings_goal,
    update_savings_goal,
    contribute_to_goal,
    delete_savings_goal,
    propose_savings_plans,
    apply_savings_plan,
]
