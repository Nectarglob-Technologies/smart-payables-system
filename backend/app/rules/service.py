"""Loads published rules from pay.rule_set and evaluates them.

The company's own published version wins over the system default (company_id NULL).
Defaults come from backend/rule_templates/*.json and are seeded by scripts\\seed_local.ps1.
"""

import json
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import BACKEND_DIR
from app.db import platform_sql as q
from app.rules import engine

TEMPLATES_DIR = BACKEND_DIR / "rule_templates"
RULE_KEYS = (
    "approval_matrix",
    "exception_routing",
    "match_tolerance",
    "resolution_reasons",
    "reverse_charge_services",
    "tds_sections",
)


@dataclass(frozen=True)
class PublishedRule:
    id: uuid.UUID
    rule_key: str
    version: int
    is_default: bool
    content: dict[str, Any]


def load_template(rule_key: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(
        (TEMPLATES_DIR / f"{rule_key}.json").read_text(encoding="utf-8")
    )
    return data


def seed_default_rules(session: Session) -> None:
    """System defaults from rule_templates/: created if missing, and a new version published
    when a template changed (company versions are never touched)."""
    for rule_key in RULE_KEYS:
        params = {
            "rule_key": rule_key,
            "version": 1,
            "content": json.dumps(load_template(rule_key)),
            "notes": f"Default from rule_templates/{rule_key}.json",
        }
        session.execute(text(q.SEED_DEFAULT_RULE), params)
        session.execute(text(q.UPGRADE_DEFAULT_RULE), params)


def get_rule(session: Session, company_id: uuid.UUID, rule_key: str) -> PublishedRule:
    row = session.execute(
        text(q.GET_PUBLISHED_RULE), {"rule_key": rule_key, "company_id": company_id}
    ).first()
    if row is None:
        raise LookupError(f"No published rule '{rule_key}': run scripts\\seed_local.ps1")
    return PublishedRule(
        row.id, row.rule_key, row.version, row.company_id is None, dict(row.content)
    )


def list_rules(session: Session, company_id: uuid.UUID) -> list[PublishedRule]:
    rows = session.execute(text(q.LIST_PUBLISHED_RULES), {"company_id": company_id})
    return [
        PublishedRule(r.id, r.rule_key, r.version, r.company_id is None, dict(r.content))
        for r in rows
    ]


def decide(session: Session, company_id: uuid.UUID, rule_key: str, inputs: dict[str, Any]) -> Any:
    """e.g. decide(s, company, "approval_matrix", {"subjectType": "invoice", "amount": 127440,
    "cleanMatch": True}) -> {"approverRole": "approver", "label": "..."}"""
    return engine.evaluate(get_rule(session, company_id, rule_key).content, inputs)


def template_path(rule_key: str) -> Path:
    return TEMPLATES_DIR / f"{rule_key}.json"
