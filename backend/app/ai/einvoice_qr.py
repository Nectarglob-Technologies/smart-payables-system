"""Checks the signature of an e-invoice QR code (B1).

The QR on an e-invoice is a signed JWT: header.payload.signature, signed by the Invoice
Registration Portal (IRP) with RS256. Anyone can check it with the IRP's public key; a
changed value (say, the total) breaks the signature. The government may publish new keys,
and every IRP has its own, so the keys are a setting (EINVOICE_QR_KEYS): a file, or a folder
with one file per key. Accepted: PEM public keys or certificates, DER certificates (.cer,
.crt), or a text file holding the base64 key as published ("MIIBIjANBgkqh...").

    verify(token, keys) -> "verified" | "invalid" | "not_checked" | "not_signed"
"""

import base64
import binascii
import json
from pathlib import Path
from typing import Any, Literal

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

QrSignature = Literal["verified", "invalid", "not_checked", "not_signed"]
KEY_SUFFIXES = (".pem", ".cer", ".crt", ".der", ".key", ".pub", ".txt")


def load_keys(location: str) -> list[rsa.RSAPublicKey]:
    """The RSA public keys in a file or folder ([] if the setting is empty)."""
    if not location.strip():
        return []
    path = Path(location.strip())
    if not path.exists():
        raise FileNotFoundError(f"EINVOICE_QR_KEYS: {path} doesn't exist")
    files = (
        sorted(p for p in path.iterdir() if p.suffix.lower() in KEY_SUFFIXES)
        if path.is_dir()
        else [path]
    )
    keys = [key for f in files if (key := _read_key(f.read_bytes())) is not None]
    if not keys:
        raise ValueError(f"EINVOICE_QR_KEYS: no RSA public key found in {path}")
    return keys


def _read_key(data: bytes) -> rsa.RSAPublicKey | None:
    attempts: list[Any] = [
        lambda: serialization.load_pem_public_key(data),
        lambda: x509.load_pem_x509_certificate(data).public_key(),
        lambda: x509.load_der_x509_certificate(data).public_key(),
        lambda: serialization.load_der_public_key(data),
        lambda: serialization.load_der_public_key(_base64(data)),
        lambda: x509.load_der_x509_certificate(_base64(data)).public_key(),
    ]
    for attempt in attempts:
        try:
            key = attempt()
        except (ValueError, TypeError, binascii.Error):
            continue
        if isinstance(key, rsa.RSAPublicKey):
            return key
    return None


def _base64(data: bytes) -> bytes:
    text = b"".join(data.split()).strip(b'"')
    return base64.b64decode(text, validate=True)


def verify(token: str | None, keys: list[rsa.RSAPublicKey]) -> QrSignature:
    """Whether the QR's signature matches one of the IRP keys."""
    if not token:
        return "not_signed"
    parts = token.strip().split(".")
    if len(parts) != 3:
        return "not_signed"  # plain JSON (test samples): nothing to check
    if not keys:
        return "not_checked"
    try:
        header = json.loads(_b64url(parts[0]))
        signature = _b64url(parts[2])
    except (ValueError, binascii.Error):
        return "invalid"
    if str(header.get("alg", "")).upper() != "RS256":
        return "invalid"
    signed = f"{parts[0]}.{parts[1]}".encode("ascii")
    for key in keys:
        try:
            key.verify(signature, signed, padding.PKCS1v15(), hashes.SHA256())
            return "verified"
        except InvalidSignature:
            continue
    return "invalid"


def _b64url(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))
