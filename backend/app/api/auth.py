"""What the web app needs to sign people in (public: read before anyone is signed in).

None of it is secret: the same values are visible in the browser anyway.
"""

from typing import Any

from fastapi import APIRouter

from app.api.deps import SettingsDep

router = APIRouter(prefix="/api/v1", tags=["auth"])


@router.get("/auth/config")
def auth_config(settings: SettingsDep) -> dict[str, Any]:
    if settings.auth_mode != "entra":
        return {"mode": "local"}
    api_uri = settings.entra_api_uri or f"api://{settings.entra_api_client_id}"
    return {
        "mode": "entra",
        "tenant_id": settings.entra_tenant_id,
        "client_id": settings.entra_web_client_id,
        "authority": f"https://login.microsoftonline.com/{settings.entra_tenant_id}",
        "scope": f"{api_uri.rstrip('/')}/access_as_user",
        "configured": bool(
            settings.entra_tenant_id
            and settings.entra_web_client_id
            and settings.entra_api_client_id
        ),
    }
