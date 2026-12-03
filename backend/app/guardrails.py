"""
Deterministic guardrails (middleware). These run no matter what the LLM
decides. Phase 2 team: call `check_tool_call` before executing ANY tool the
agent picks, and `check_budget` on every draft itinerary.
"""
from __future__ import annotations

from .schemas import GuardrailResponse, Itinerary

# Tools that spend money. The agent may *propose* these, but middleware
# always blocks them. DayMaker never purchases on the user's behalf.
PURCHASE_TOOLS = {
    "purchase_tickets",
    "book_reservation_with_payment",
    "checkout",
    "pay",
}

# Tools that write to the user's accounts. Allowed only after the traveler
# approves the plan in the UI (human-in-the-loop gate).
APPROVAL_REQUIRED_TOOLS = {"create_calendar_events"}


def check_tool_call(tool_name: str, approved: bool = False) -> GuardrailResponse:
    if tool_name in PURCHASE_TOOLS:
        return GuardrailResponse(
            blocked=True,
            guardrail="no_purchases",
            message=f"Blocked '{tool_name}': DayMaker never buys anything on the traveler's behalf.",
            safe_alternative="Give the traveler a booking link instead.",
        )
    if tool_name in APPROVAL_REQUIRED_TOOLS and not approved:
        return GuardrailResponse(
            blocked=True,
            guardrail="hitl_calendar_gate",
            message=f"Paused '{tool_name}': waiting for the traveler to approve the plan.",
            safe_alternative="Show the draft itinerary and ask for approval.",
        )
    return GuardrailResponse(blocked=False, guardrail="tool_allowlist", message=f"'{tool_name}' allowed.")


def check_budget(itin: Itinerary) -> GuardrailResponse:
    if itin.total_cost > itin.budget:
        return GuardrailResponse(
            blocked=True,
            guardrail="budget_cap",
            message=f"Plan costs ${itin.total_cost:.0f}/person, over the ${itin.budget:.0f} budget.",
            safe_alternative="Swap the most expensive stop for a cheaper match.",
        )
    return GuardrailResponse(
        blocked=False,
        guardrail="budget_cap",
        message=f"Plan costs ${itin.total_cost:.0f}/person, within the ${itin.budget:.0f} budget.",
    )
