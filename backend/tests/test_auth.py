"""Microsoft Entra sign-in: the access-token check, with a locally made key (no Microsoft)."""

import time
import uuid
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app.core.auth import AuthError, EntraTokenValidator
from app.core.config import Settings

TENANT = "11111111-2222-3333-4444-555555555555"
API = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OID = "0f0e0d0c-0b0a-0908-0706-050403020100"


def _validator() -> EntraTokenValidator:
    settings = Settings(auth_mode="entra", entra_tenant_id=TENANT, entra_api_client_id=API,
                        entra_api_uri=f"api://{API}")  # fmt: skip
    return EntraTokenValidator(settings, keys=KEY.public_key())


def _token(key: Any = KEY, **changes: Any) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "aud": API, "iss": f"https://login.microsoftonline.com/{TENANT}/v2.0", "tid": TENANT,
        "sub": "subject", "oid": OID, "iat": now, "nbf": now, "exp": now + 3600,
        "preferred_username": "SP-Neha@NectarGlob.com", "name": "Neha (tax)",
        "scp": "access_as_user", "roles": ["tax", "approver", "unknown_role"],
    }  # fmt: skip
    claims.update(changes)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key, algorithm="RS256")


def test_a_valid_token_says_who_it_is_and_the_roles() -> None:
    user = _validator().validate(_token())
    assert user.object_id == uuid.UUID(OID)
    assert user.email == "sp-neha@nectarglob.com" and user.display_name == "Neha (tax)"
    assert user.roles == {"tax", "approver", "unknown_role"}  # unknown ones dropped later


def test_v1_tokens_with_the_application_id_uri_are_accepted_too() -> None:
    token = _token(aud=f"api://{API}", iss=f"https://sts.windows.net/{TENANT}/",
                   preferred_username=None, upn="sp-neha@nectarglob.com")  # fmt: skip
    assert _validator().validate(token).email == "sp-neha@nectarglob.com"


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"exp": int(time.time()) - 3600}, "expired"),
        ({"aud": "api://someone-else"}, "isn't for Smart Payables"),
        ({"iss": "https://login.microsoftonline.com/other/v2.0"}, "another organisation"),
        ({"tid": "99999999-0000-0000-0000-000000000000"}, "another organisation"),
        ({"scp": None}, "access_as_user"),
        ({"scp": "User.Read"}, "access_as_user"),
        ({"oid": None}, "no user ID"),
    ],
)
def test_bad_tokens_are_refused_with_a_reason(changes: dict[str, Any], message: str) -> None:
    with pytest.raises(AuthError, match=message):
        _validator().validate(_token(**changes))


def test_a_token_signed_by_someone_else_is_refused() -> None:
    with pytest.raises(AuthError, match="Invalid sign-in token"):
        _validator().validate(_token(key=OTHER_KEY))
    with pytest.raises(AuthError, match="Invalid sign-in token"):
        _validator().validate("not-a-token")


def test_missing_settings_say_what_to_set() -> None:
    with pytest.raises(AuthError, match="ENTRA_TENANT_ID"):
        EntraTokenValidator(Settings(auth_mode="entra", entra_api_client_id=API))
