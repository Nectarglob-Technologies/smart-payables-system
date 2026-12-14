"""Shared FastAPI dependencies: database session, settings, company and the signed-in user.

Local sign-in (APP_ENV=local only): the browser sends the chosen demo user in the
X-User-Email header (the user switcher at the top of the web app). No header = admin.
Stage B replaces get_current_user with Microsoft Entra sign-in; nothing else changes,
because every endpoint only asks for "a CurrentUser" and "these roles".
"""

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Header, HTTPException
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.users import DEFAULT_LOCAL_USER, CompanyContext, CurrentUser, load_company, load_user
from app.db.session import get_session

SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


def get_company(session: SessionDep, settings: SettingsDep) -> CompanyContext:
    company = load_company(session, settings.sp_tenant_code, settings.sp_company_name)
    if company is None:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Company '{settings.sp_company_name}' isn't set up yet: "
                "run scripts\\seed_local.ps1"
            ),
        )
    return company


CompanyDep = Annotated[CompanyContext, Depends(get_company)]


def get_current_user(
    session: SessionDep,
    settings: SettingsDep,
    company: CompanyDep,
    x_user_email: Annotated[str | None, Header()] = None,
) -> CurrentUser:
    if settings.app_env != "local":
        # Stage B: Microsoft Entra sign-in goes here. Until then, refuse outside local.
        raise HTTPException(status_code=401, detail="Sign-in is not configured")
    email = (x_user_email or DEFAULT_LOCAL_USER).strip().lower()
    user = load_user(session, company, email)
    if user is None:
        raise HTTPException(
            status_code=401,
            detail=f"Unknown user {email}: run scripts\\seed_local.ps1 to create the demo users",
        )
    return user


UserDep = Annotated[CurrentUser, Depends(get_current_user)]


def require_roles(*roles: str) -> Callable[[CurrentUser], CurrentUser]:
    """Use as: user: Annotated[CurrentUser, Depends(require_roles("ap_manager"))].
    Admin always passes."""

    def check(user: UserDep) -> CurrentUser:
        if not user.has_any_role(*roles):
            raise HTTPException(
                status_code=403,
                detail=f"Needs one of these roles: {', '.join(roles)}",
            )
        return user

    return check
