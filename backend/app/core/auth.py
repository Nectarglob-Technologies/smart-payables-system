"""Microsoft Entra ID sign-in (AUTH_MODE=entra): checks the access token the web app sends.

The web app signs the user in with Microsoft (MSAL) and asks for a token for our API
(scope <ENTRA_API_URI>/access_as_user). Every request carries it as "Authorization: Bearer".
Here we check that the token:
- is signed by Microsoft (the tenant's public keys, downloaded and cached),
- is for our API (audience = the API's client ID or its Application ID URI),
- comes from our tenant (issuer and tid), has not expired, and
- was given to a signed-in person for "access_as_user" (scp).
What comes out: who it is (object ID, email, name) and their roles from the app roles
assigned in Entra (Enterprise applications -> Smart Payables API -> Users and groups).
"""

import uuid
from dataclasses import dataclass
from typing import Any

import jwt
from jwt import PyJWKClient

from app.core.config import Settings

SCOPE = "access_as_user"
KEYS_URL = "https://login.microsoftonline.com/{tenant}/discovery/v2.0/keys"
LEEWAY_SECONDS = 60  # clocks a little apart


class AuthError(Exception):
    """The token can't be accepted; the message says why (shown to the user)."""


@dataclass(frozen=True)
class EntraUser:
    object_id: uuid.UUID
    email: str
    display_name: str
    roles: frozenset[str]


class EntraTokenValidator:
    def __init__(self, settings: Settings, keys: Any = None) -> None:
        missing = [
            name
            for name, value in (
                ("ENTRA_TENANT_ID", settings.entra_tenant_id),
                ("ENTRA_API_CLIENT_ID", settings.entra_api_client_id),
            )
            if not value
        ]
        if missing:
            raise AuthError(f"Sign-in isn't configured: set {', '.join(missing)} in backend\\.env")
        tenant = settings.entra_tenant_id.strip()
        self.tenant = tenant
        self.audiences = [a for a in (settings.entra_api_client_id.strip(),
                                      settings.entra_api_uri.strip()) if a]  # fmt: skip
        self.issuers = [
            f"https://login.microsoftonline.com/{tenant}/v2.0",  # v2 tokens
            f"https://sts.windows.net/{tenant}/",  # v1 tokens
        ]
        # keys: tests pass a fixed key; normally Microsoft's published keys (cached)
        self._keys = keys or PyJWKClient(
            KEYS_URL.format(tenant=tenant), cache_keys=True, lifespan=6 * 3600
        )

    def validate(self, token: str) -> EntraUser:
        try:
            key = self._signing_key(token)
            claims: dict[str, Any] = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=self.audiences,
                issuer=self.issuers,
                leeway=LEEWAY_SECONDS,
                options={"require": ["exp", "iat", "aud", "iss", "sub"]},
            )
        except jwt.ExpiredSignatureError as exc:
            raise AuthError("Your sign-in has expired: sign in again") from exc
        except jwt.InvalidAudienceError as exc:
            raise AuthError("The token isn't for Smart Payables (check ENTRA_API_URI)") from exc
        except jwt.InvalidIssuerError as exc:
            raise AuthError("The token is from another organisation") from exc
        except (jwt.PyJWTError, ValueError) as exc:
            raise AuthError(f"Invalid sign-in token: {exc}") from exc
        if str(claims.get("tid", "")).lower() != self.tenant.lower():
            raise AuthError("The token is from another organisation")
        if SCOPE not in str(claims.get("scp", "")).split():
            raise AuthError(
                "The token wasn't given for a signed-in user (scope access_as_user missing)"
            )
        if "oid" not in claims:
            raise AuthError("The token has no user ID")
        email = str(
            claims.get("preferred_username") or claims.get("upn") or claims.get("email") or ""
        ).lower()
        if not email:
            raise AuthError("The token has no user name")
        return EntraUser(
            object_id=uuid.UUID(str(claims["oid"])),
            email=email,
            display_name=str(claims.get("name") or email),
            roles=frozenset(str(r) for r in claims.get("roles") or []),
        )

    def _signing_key(self, token: str) -> Any:
        if hasattr(self._keys, "get_signing_key_from_jwt"):
            return self._keys.get_signing_key_from_jwt(token).key
        return self._keys  # a fixed public key (tests)


_validators: dict[tuple[str, str, str], EntraTokenValidator] = {}


def get_validator(settings: Settings) -> EntraTokenValidator:
    """One validator per configuration, so Microsoft's keys are downloaded once and cached."""
    key = (settings.entra_tenant_id, settings.entra_api_client_id, settings.entra_api_uri)
    if key not in _validators:
        _validators[key] = EntraTokenValidator(settings)
    return _validators[key]
