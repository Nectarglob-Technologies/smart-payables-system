"""Users, roles and the company this installation works for. No web framework here, so the
worker and the CLI can use it too; the FastAPI dependencies are in app/api/deps.py."""

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db import platform_sql as q

ROLES = (
    "admin", "ap_clerk", "ap_manager", "approver", "purchase", "stores",
    "vendor_master", "tax", "finance_head", "viewer",
)  # fmt: skip

# The demo team from docs\platform.md (seeded by scripts\seed_local.ps1).
DEMO_USERS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("admin@example.com", "Admin", ("admin",)),
    ("priya@example.com", "Priya (AP clerk)", ("ap_clerk",)),
    ("kavita@example.com", "Kavita (AP manager)", ("ap_manager",)),
    ("rahul@example.com", "Rahul (vendor master)", ("vendor_master",)),
    ("anita@example.com", "Anita (purchase manager)", ("purchase",)),
    ("ravi@example.com", "Ravi (stores)", ("stores",)),
    ("neha@example.com", "Neha (tax)", ("tax",)),
    ("suresh@example.com", "Suresh (department head)", ("approver",)),
    ("meera@example.com", "Meera (finance head)", ("finance_head", "approver")),
)
DEFAULT_LOCAL_USER = "admin@example.com"


@dataclass(frozen=True)
class CompanyContext:
    tenant_id: uuid.UUID
    company_id: uuid.UUID
    company_name: str


@dataclass(frozen=True)
class CurrentUser:
    id: uuid.UUID
    email: str
    display_name: str
    roles: frozenset[str]
    company: CompanyContext

    def has_any_role(self, *roles: str) -> bool:
        """Admin may do everything."""
        return "admin" in self.roles or any(role in self.roles for role in roles)


def load_company(session: Session, tenant_code: str, company_name: str) -> CompanyContext | None:
    row = session.execute(
        text(q.GET_COMPANY), {"tenant_code": tenant_code, "company_name": company_name}
    ).first()
    if row is None:
        return None
    return CompanyContext(row.tenant_id, row.company_id, row.company_name)


def load_user(session: Session, company: CompanyContext, email: str) -> CurrentUser | None:
    row = session.execute(
        text(q.GET_USER),
        {"tenant_id": company.tenant_id, "company_id": company.company_id, "email": email},
    ).first()
    if row is None:
        return None
    return CurrentUser(row.id, row.email, row.display_name, frozenset(row.roles), company)


def seed_demo_users(session: Session, company: CompanyContext) -> int:
    for email, name, roles in DEMO_USERS:
        user_id = session.execute(
            text(q.UPSERT_USER),
            {"tenant_id": company.tenant_id, "email": email, "display_name": name},
        ).scalar_one()
        for role in roles:
            session.execute(
                text(q.ADD_USER_ROLE),
                {"user_id": user_id, "company_id": company.company_id, "role": role},
            )
    return len(DEMO_USERS)
