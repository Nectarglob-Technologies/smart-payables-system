"""Picks the extractor from settings (AI_PROVIDER in backend/.env)."""

from app.ai.base import InvoiceExtractor
from app.ai.fake import FakeInvoiceExtractor
from app.core.config import Settings


def get_extractor(settings: Settings) -> InvoiceExtractor:
    if settings.ai_provider == "fake":
        return FakeInvoiceExtractor()
    raise ValueError(f"Unknown AI_PROVIDER: {settings.ai_provider}")
