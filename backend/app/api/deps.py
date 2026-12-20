"""Shared FastAPI dependencies: database session, settings, company and the signed-in user.

Two sign-in modes (AUTH_MODE in backend/.env, docs\\sign_in.md):
- "entra": Microsoft Entra ID. The web app sends the user's access token
  ("Authorization: Bearer ..."); it's checked (app/core/auth.py), the user is created or
  updated from it, with the roles assigned in Entra.
- "local" (APP_ENV=local only): the browser sends the chosen demo user in the X-User-Email
  header (the "Signed in as" dropdown). No header = admin. Used by the automated tests.
Either way every endpoint only asks for "a CurrentUser" and "these roles", so nothing else
depends on how people sign in.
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
    authorization: Annotated[str | None, Header()] = None,
) -> CurrentUser:
    if settings.auth_mode == "entra":
        return _entra_user(session, settings, company, authorization)
    if settings.app_env != "local":
        # the demo-user dropdown is for development only: outside it, AUTH_MODE=entra
        raise HTTPException(status_code=401, detail="Sign-in is not configured (AUTH_MODE=entra)")
    email = (x_user_email or DEFAULT_LOCAL_USER).strip().lower()
    user = load_user(session, company, email)
    if user is None:
        raise HTTPException(
            status_code=401,
            detail=f"Unknown user {email}: run scripts\\seed_local.ps1 to create the demo users",
        )
    return user


def _entra_user(
    session: Session, settings: Settings, company: CompanyContext, authorization: str | None
) -> CurrentUser:
    from app.core.auth import AuthError, get_validator
    from app.core.users import UserBlocked, sync_entra_user

    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(
            status_code=401, detail="Not signed in", headers={"WWW-Authenticate": "Bearer"}
        )
    try:
        who = get_validator(settings).validate(token.strip())
    except AuthError as exc:
        raise HTTPException(
            status_code=401, detail=str(exc), headers={"WWW-Authenticate": "Bearer"}
        ) from exc
    try:
        user = sync_entra_user(
            session, company, who.object_id, who.email, who.display_name, who.roles
        )
    except UserBlocked as exc:
        raise HTTPException(
            status_code=403, detail=f"{exc} is switched off in Smart Payables"
        ) from exc
    if user is None or not user.roles:
        raise HTTPException(
            status_code=403,
            detail=(
                f"{who.email} has no role in Smart Payables: ask your administrator to assign "
                "one (Entra: Enterprise applications -> Smart Payables API -> Users and groups)"
            ),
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
