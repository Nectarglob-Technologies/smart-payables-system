"""Rule tables: the default templates give the documented answers, with both evaluators."""

from decimal import Decimal
from typing import Any

import pytest

from app.rules import engine
from app.rules.service import RULE_KEYS, load_template

EVALUATORS = [False, True] if engine.zen_available() else [False]


def decision(rows: list[dict[str, str]], inputs: list[str], outputs: list[str]) -> dict[str, Any]:
    """A one-table JDM document, like the files in rule_templates/."""
    return {
        "nodes": [
            {"id": "in", "type": "inputNode", "name": "Request"},
            {
                "id": "table",
                "type": "decisionTableNode",
                "name": "Test",
                "content": {
                    "hitPolicy": "first",
                    "inputs": [{"id": f"in_{f}", "name": f, "field": f} for f in inputs],
                    "outputs": [{"id": f"out_{f}", "name": f, "field": f} for f in outputs],
                    "rules": [{"_id": str(i), **row} for i, row in enumerate(rows)],
                },
            },
            {"id": "out", "type": "outputNode", "name": "Response"},
        ],
        "edges": [
            {"id": "e1", "sourceId": "in", "targetId": "table", "type": "edge"},
            {"id": "e2", "sourceId": "table", "targetId": "out", "type": "edge"},
        ],
    }


@pytest.mark.parametrize("rule_key", RULE_KEYS)
def test_templates_are_valid_single_tables(rule_key: str) -> None:
    table = engine.decision_table(load_template(rule_key))
    # resolution_reasons lists every reason of a type (B3); the others pick one row
    assert table["hitPolicy"] == ("collect" if rule_key == "resolution_reasons" else "first")
    assert table["inputs"] and table["outputs"] and table["rules"]


@pytest.mark.parametrize("use_zen", EVALUATORS)
@pytest.mark.parametrize(
    ("inputs", "role"),
    [
        ({"subjectType": "invoice", "cleanMatch": True, "amount": 127440}, "approver"),
        ({"subjectType": "invoice", "cleanMatch": True, "amount": 50000}, "auto"),
        ({"subjectType": "invoice", "cleanMatch": False, "amount": 50000}, "approver"),
        ({"subjectType": "invoice", "cleanMatch": True, "amount": 99999.99}, "auto"),
        ({"subjectType": "invoice", "cleanMatch": True, "amount": 100000}, "approver"),
        (
            {"subjectType": "invoice", "cleanMatch": True, "amount": Decimal("1500000")},
            "finance_head",
        ),
        ({"subjectType": "invoice", "cleanMatch": False, "amount": 1000000}, "finance_head"),
        ({"subjectType": "debit_note", "cleanMatch": False, "amount": 1000}, "ap_manager"),
    ],
)
def test_approval_matrix(inputs: dict[str, Any], role: str, use_zen: bool) -> None:
    result = engine.evaluate(load_template("approval_matrix"), inputs, use_zen=use_zen)
    assert result["approverRole"] == role


@pytest.mark.parametrize("use_zen", EVALUATORS)
@pytest.mark.parametrize(
    ("exception_type", "role", "sla", "severity"),
    [
        ("bank_change", "vendor_master", 24, "critical"),
        ("duplicate", "ap_manager", 24, "high"),
        ("gst", "tax", 48, "high"),
        ("price_variance", "purchase", 48, "medium"),
        ("quantity_variance", "stores", 48, "medium"),
        ("posting_failed", "ap_manager", 8, "high"),
        ("something_new", "ap_manager", 48, "medium"),  # catch-all row
    ],
)
def test_exception_routing(
    exception_type: str, role: str, sla: int, severity: str, use_zen: bool
) -> None:
    result = engine.evaluate(
        load_template("exception_routing"), {"exceptionType": exception_type}, use_zen=use_zen
    )
    assert (result["assignedRole"], result["slaHours"], result["severity"]) == (role, sla, severity)


@pytest.mark.parametrize("use_zen", EVALUATORS)
def test_match_tolerance(use_zen: bool) -> None:
    rule = load_template("match_tolerance")
    price = engine.evaluate(rule, {"varianceType": "price"}, use_zen=use_zen)
    assert (price["tolerancePct"], price["toleranceAmount"]) == (2, 5000)
    quantity = engine.evaluate(rule, {"varianceType": "quantity"}, use_zen=use_zen)
    assert quantity["tolerancePct"] == 0


@pytest.mark.parametrize(
    ("cell", "value", "expected"),
    [
        ("", 5, True),
        ("-", "x", True),
        ('"invoice"', "invoice", True),
        ('"invoice", "debit_note"', "debit_note", True),
        ('"invoice"', "other", False),
        ("< 100000", 99999, True),
        ("< 100000", 100000, False),
        (">= 10", Decimal("10"), True),
        ("[1..5]", 5, True),
        ("[1..5)", 5, False),
        ("(1..5]", 1, False),
        ("true", True, True),
        ("true", False, False),
        ("== 3", 3, True),
        ("!= 3", 3, False),
        ("< 5", None, False),
    ],
)
def test_builtin_cells(cell: str, value: Any, expected: bool) -> None:
    rule = decision([{"in_v": cell, "out_r": '"hit"'}], ["v"], ["r"])
    result = engine.evaluate(rule, {"v": value}, use_zen=False)
    assert (result == {"r": "hit"}) is expected


def test_first_row_wins_and_no_match_is_empty() -> None:
    rule = decision(
        [{"in_v": "> 10", "out_r": '"big"'}, {"in_v": "> 0", "out_r": '"small"'}], ["v"], ["r"]
    )
    assert engine.evaluate(rule, {"v": 50}, use_zen=False) == {"r": "big"}
    assert engine.evaluate(rule, {"v": 5}, use_zen=False) == {"r": "small"}
    assert engine.evaluate(rule, {"v": -1}, use_zen=False) == {}


def test_unsupported_hit_policy_is_an_error() -> None:
    rule = decision([], ["v"], ["r"])
    rule["nodes"][1]["content"]["hitPolicy"] = "unique"
    with pytest.raises(engine.RuleError):
        engine.evaluate(rule, {"v": 1}, use_zen=False)
