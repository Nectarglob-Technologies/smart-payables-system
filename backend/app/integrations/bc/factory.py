"""Picks the BC client from settings (BC_MODE in backend/.env)."""

from pathlib import Path

from app.core.config import Settings
from app.integrations.bc.base import BcClient, BcPostingError, BcWriter
from app.integrations.bc.fake import FakeBcClient


def fake_changes_file(settings: Settings) -> Path:
    """Where the fake BC keeps changes made with scripts\\fake_bc.ps1 (reset_local deletes it)."""
    return settings.storage_root / "fake_bc_changes.json"


def get_bc_client(settings: Settings) -> BcClient:
    if settings.bc_mode == "fake":
        return FakeBcClient(changes_file=fake_changes_file(settings))
    if settings.bc_mode == "sandbox":
        from app.integrations.bc.http import HttpBcClient  # needs httpx only in this mode

        return HttpBcClient(settings)
    raise ValueError(f"Unknown BC_MODE: {settings.bc_mode}")


def get_bc_writer(settings: Settings) -> BcWriter:
    """Where approved invoices and debit notes are posted (A7)."""
    if settings.bc_mode == "fake":
        return FakeBcClient(changes_file=fake_changes_file(settings))
    if settings.bc_mode == "sandbox":  # B6a: connector 1.4 creates (and posts) in BC
        from app.integrations.bc.http import HttpBcClient

        return HttpBcClient(settings)
    raise BcPostingError(f"Unknown BC_MODE: {settings.bc_mode}")
