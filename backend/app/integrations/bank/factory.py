"""Picks the bank verification provider from settings (BANK_VERIFICATION_PROVIDER)."""

from app.core.config import Settings
from app.integrations.bank.base import BankVerifier
from app.integrations.bank.fake import FakeBankVerifier


def get_bank_verifier(settings: Settings) -> BankVerifier:
    if settings.bank_verification_provider == "fake":
        return FakeBankVerifier()
    raise ValueError(f"Unknown BANK_VERIFICATION_PROVIDER: {settings.bank_verification_provider}")
