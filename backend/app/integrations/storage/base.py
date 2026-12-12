"""The storage interface. The rest of the app only uses this, never a folder or Blob directly."""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class StoredFile:
    # storage path with "/" separators, e.g. "2026/12/3f…a1.pdf" (saved in document.blob_path)
    path: str
    sha256: str  # fingerprint of the content (document.sha256)
    size_bytes: int


class DocumentStorage(Protocol):
    def save(self, content: bytes, *, filename: str) -> StoredFile: ...

    def read(self, path: str) -> bytes: ...

    def exists(self, path: str) -> bool: ...
