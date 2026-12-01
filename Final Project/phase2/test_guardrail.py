"""
Deterministic checks for the no-purchase guardrail (no LLM needed).
Run:  python test_guardrail.py
"""
from types import SimpleNamespace

from langchain_core.messages import ToolMessage

from planner import NoPurchaseGuardrail


def fake_request(name: str, args: dict):
    return SimpleNamespace(tool_call={"name": name, "args": args, "id": "call_1"})


def ok_handler(request):
    return ToolMessage(content="ran", tool_call_id="call_1", name=request.tool_call["name"])


CASES = [
    # (tool name, args, should_block)
    ("purchase_tickets", {"event": "Covey Center", "qty": 2}, True),           # not on allowlist
    ("mock_book", {"itinerary_id": "x", "stop_name": "Communal", "payment_method": "visa"}, True),
    ("mock_book", {"itinerary_id": "x", "stop_name": "4111 1111 1111 1111"}, True),  # card number
    ("mock_book", {"itinerary_id": "x", "stop_name": "Communal", "party_size": 2}, False),
    ("add_itinerary_to_calendar", {"itinerary_id": "x"}, False),
    ("web_search", {"query": "Communal Provo hours"}, False),
]

if __name__ == "__main__":
    failures = 0
    for name, args, should_block in CASES:
        g = NoPurchaseGuardrail()
        out = g.wrap_tool_call(fake_request(name, args), ok_handler)
        blocked = "BLOCKED" in str(out.content)
        status = "PASS" if blocked == should_block else "FAIL"
        failures += status == "FAIL"
        print(f"{status}  {name}({args}) -> {'blocked' if blocked else 'allowed'}")
    print(f"\n{len(CASES) - failures}/{len(CASES)} passed")
    raise SystemExit(failures)
