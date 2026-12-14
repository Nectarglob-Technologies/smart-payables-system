"""Picks the BC client from settings (BC_MODE in backend/.env)."""

from app.core.config import Settings
from app.integrations.bc.base import BcClient
from app.integrations.bc.fake import FakeBcClient


def get_bc_client(settings: Settings) -> BcClient:
    if settings.bc_mode == "fake":
        return FakeBcClient()
    if settings.bc_mode == "sandbox":
        from app.integrations.bc.http import HttpBcClient  # needs httpx only in this mode

        return HttpBcClient(settings)
    raise ValueError(f"Unknown BC_MODE: {settings.bc_mode}")
