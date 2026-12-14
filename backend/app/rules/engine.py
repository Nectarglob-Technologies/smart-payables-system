"""Evaluates decision tables in GoRules JDM format (JSON Decision Model).

Uses the GoRules ZEN engine (package zen-engine) when installed. Otherwise a small built-in
evaluator handles the subset our rule files use, so the app also runs without it:

- one decision table between an input node and an output node
- hit policy "first" (first matching row wins) or "collect" (all matching rows)
- input cells: empty (= any), "x" / 'x' strings, numbers, true/false, comparisons
  (< <= > >= == !=), ranges [a..b] (a..b) [a..b) (a..b], and lists separated by commas
- output cells: strings, numbers, true/false

tests/test_rules.py checks that both evaluators give the same answers for our rule files.
"""

import importlib
import json
import re
from decimal import Decimal
from typing import Any

try:  # optional: uv sync --extra zen
    _zen: Any = importlib.import_module("zen")
except ImportError:  # pragma: no cover - depends on the machine
    _zen = None

Decision = dict[str, Any]

RANGE_RE = re.compile(r"^([\[(])\s*(-?[\d.]+)\s*\.\.\s*(-?[\d.]+)\s*([\])])$")
COMPARE_RE = re.compile(r"^(<=|>=|==|!=|<|>)\s*(.+)$")


class RuleError(ValueError):
    """A rule file uses something the built-in evaluator doesn't support."""


def zen_available() -> bool:
    return _zen is not None


def evaluate(decision: Decision, inputs: dict[str, Any], *, use_zen: bool | None = None) -> Any:
    """Runs a decision. "first" returns a dict (empty if no row matched); "collect" a list."""
    if use_zen is None:
        use_zen = zen_available()
    clean = _plain(inputs)
    if use_zen:
        if _zen is None:
            raise RuleError("zen-engine is not installed")
        engine = _zen.ZenEngine()
        result = engine.create_decision(json.dumps(decision)).evaluate(clean)
        return result["result"]
    return _evaluate_builtin(decision, clean)


def decision_table(decision: Decision) -> dict[str, Any]:
    """The table's content (hitPolicy, inputs, outputs, rules), e.g. for the Rules screen."""
    tables = [n for n in decision.get("nodes", []) if n.get("type") == "decisionTableNode"]
    if len(tables) != 1:
        raise RuleError("Expected exactly one decision table")
    content: dict[str, Any] = tables[0]["content"]
    return content


# ------------------------------------------------------------------ built-in evaluator


def _evaluate_builtin(decision: Decision, inputs: dict[str, Any]) -> Any:
    table = decision_table(decision)
    policy = table.get("hitPolicy", "first")
    if policy not in ("first", "collect"):
        raise RuleError(f"Unsupported hit policy {policy!r}")
    matches: list[dict[str, Any]] = []
    for row in table["rules"]:
        if all(
            _cell_matches(str(row.get(col["id"], "")), _field(inputs, col["field"]))
            for col in table["inputs"]
        ):
            output = {
                col["field"]: _literal(str(row.get(col["id"], ""))) for col in table["outputs"]
            }
            if policy == "first":
                return output
            matches.append(output)
    return matches if policy == "collect" else {}


def _field(inputs: dict[str, Any], path: str) -> Any:
    value: Any = inputs
    for part in path.split("."):
        value = value.get(part) if isinstance(value, dict) else None
    return value


def _cell_matches(cell: str, value: Any) -> bool:
    cell = cell.strip()
    if cell in ("", "-"):
        return True
    return any(_test(part.strip(), value) for part in _split_list(cell))


def _test(test: str, value: Any) -> bool:
    if value is None:
        return False
    if m := RANGE_RE.match(test):
        low, high = Decimal(m.group(2)), Decimal(m.group(3))
        number = _number(value)
        if number is None:
            return False
        above = number >= low if m.group(1) == "[" else number > low
        below = number <= high if m.group(4) == "]" else number < high
        return above and below
    if m := COMPARE_RE.match(test):
        operator, target = m.group(1), _literal(m.group(2))
        if operator in ("==", "!="):
            return bool(value == target) == (operator == "==")
        number, limit = _number(value), _number(target)
        if number is None or limit is None:
            return False
        return {
            "<": number < limit,
            "<=": number <= limit,
            ">": number > limit,
            ">=": number >= limit,
        }[operator]
    return bool(value == _literal(test))


def _split_list(cell: str) -> list[str]:
    """Splits on commas outside quotes and brackets: '"a", "b"' -> ['"a"', '"b"']."""
    parts, depth, quote, current = [], 0, "", ""
    for char in cell:
        if quote:
            quote = "" if char == quote else quote
        elif char in "\"'":
            quote = char
        elif char in "[(":
            depth += 1
        elif char in "])":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append(current)
            current = ""
            continue
        current += char
    parts.append(current)
    return parts


def _literal(text: str) -> Any:
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        return text[1:-1]
    if text in ("true", "false"):
        return text == "true"
    if text in ("", "null"):
        return None
    number = _number(text)
    if number is None:
        raise RuleError(f"Unsupported expression {text!r}")
    return int(number) if number == number.to_integral_value() else float(number)


def _number(value: Any) -> Decimal | None:
    if isinstance(value, bool):
        return None
    try:
        return Decimal(str(value))
    except ArithmeticError:
        return None


def _plain(value: Any) -> Any:
    """Decimals become floats for the engine (rules compare amounts, they don't calculate money)."""
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, Decimal):
        return float(value)
    return value
