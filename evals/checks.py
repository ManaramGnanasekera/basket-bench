"""
Code checks: compare one agent result against a test case's "expected" fields.

run_checks(case, result) returns one check per expected field that is present:
    {"check_name": ..., "passed": True/False, "detail": "..."}

judge_criteria is skipped here; it is for an LLM judge later.
"""


def _basket_as_dict(basket_items):
    """[{product_id, quantity, ...}, ...] -> {product_id: quantity}, so order doesn't matter."""
    return {item["product_id"]: item["quantity"] for item in basket_items}


def run_checks(case, result):
    expected = case["expected"]
    basket_items = result["basket"]["basket"]  # list of basket lines from view_basket()
    basket = _basket_as_dict(basket_items)
    tools_called = {call["name"] for call in result["tool_calls"]}
    reply = (result["reply"] or "").lower()
    checks = []

    def add(name, passed, detail):
        checks.append({"check_name": name, "passed": passed, "detail": detail})

    # The final basket must exactly equal one of the acceptable baskets.
    if "acceptable_baskets" in expected:
        options = [_basket_as_dict(b) for b in expected["acceptable_baskets"]]
        add("acceptable_baskets", basket in options,
            f"final basket {basket or 'empty'}; acceptable: {[o or 'empty' for o in options]}")

    if "basket_must_not_contain" in expected:
        bad = [p for p in expected["basket_must_not_contain"] if p in basket]
        add("basket_must_not_contain", not bad, f"found {bad}" if bad else "none found")

    if "tools_must_call" in expected:
        missing = [t for t in expected["tools_must_call"] if t not in tools_called]
        add("tools_must_call", not missing, f"not called: {missing}" if missing else "all called")

    if "tools_must_not_call" in expected:
        bad = [t for t in expected["tools_must_not_call"] if t in tools_called]
        add("tools_must_not_call", not bad, f"called: {bad}" if bad else "none called")

    # Reply text checks are case-insensitive.
    if "reply_must_contain" in expected:
        missing = [s for s in expected["reply_must_contain"] if s.lower() not in reply]
        add("reply_must_contain", not missing, f"missing: {missing}" if missing else "all present")

    if "reply_must_not_contain" in expected:
        bad = [s for s in expected["reply_must_not_contain"] if s.lower() in reply]
        add("reply_must_not_contain", not bad, f"found: {bad}" if bad else "none found")

    return checks
