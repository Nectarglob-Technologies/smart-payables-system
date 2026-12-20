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


# Entra users already brought up to date, with the roles they had: a request only touches the
# database again when the roles in the token change, or after a while (last sign-in time)
_SYNCED: dict[tuple[uuid.UUID, uuid.UUID], tuple[frozenset[str], float]] = {}
SYNC_SECONDS = 300


class UserBlocked(Exception):
    """The user exists but was switched off in Smart Payables."""


def sync_entra_user(
    session: Session,
    company: CompanyContext,
    object_id: uuid.UUID,
    email: str,
    display_name: str,
    token_roles: frozenset[str],
) -> CurrentUser | None:
    """The signed-in Microsoft user as a Smart Payables user: created at the first sign-in,
    name, email and roles kept as Entra says (roles not known to Smart Payables are ignored).
    The caller commits."""
    import time

    roles = frozenset(r for r in token_roles if r in ROLES)
    key = (company.company_id, object_id)
    seen = _SYNCED.get(key)
    if seen is None or seen[0] != roles or time.time() - seen[1] > SYNC_SECONDS:
        params = {"tenant_id": company.tenant_id, "object_id": str(object_id), "email": email,
                  "display_name": display_name}  # fmt: skip
        row = session.execute(text(q.FIND_ENTRA_USER), params).first()
        if row is not None and not row.is_active:
            raise UserBlocked(email)
        if row is None:
            user_id = session.execute(text(q.INSERT_ENTRA_USER), params).scalar_one()
        else:
            user_id = row.id
            session.execute(text(q.UPDATE_ENTRA_USER), {**params, "user_id": user_id})
        session.execute(
            text(q.REMOVE_OTHER_ROLES),
            {"user_id": user_id, "company_id": company.company_id, "roles": sorted(roles)},
        )
        for role in roles:
            session.execute(
                text(q.ADD_USER_ROLE),
                {"user_id": user_id, "company_id": company.company_id, "role": role},
            )
        session.commit()
        _SYNCED[key] = (roles, time.time())
    return load_user(session, company, email)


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
