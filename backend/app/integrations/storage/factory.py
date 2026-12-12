"""Picks the storage from settings (STORAGE_BACKEND in backend/.env)."""

from app.core.config import Settings
from app.integrations.storage.base import DocumentStorage
from app.integrations.storage.local import LocalFolderStorage


def get_storage(settings: Settings) -> DocumentStorage:
    if settings.storage_backend == "local":
        return LocalFolderStorage(settings.storage_root)
    raise ValueError(f"Unknown STORAGE_BACKEND: {settings.storage_backend}")
