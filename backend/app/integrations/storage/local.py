"""Storage in a local folder (Stage A). Paths use "/" so they stay valid for Azure Blob later."""

import hashlib
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from app.integrations.storage.base import StoredFile

ALLOWED_SUFFIXES = {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".xml", ".json"}


class LocalFolderStorage:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def save(self, content: bytes, *, filename: str) -> StoredFile:
        if not content:
            raise ValueError("Empty file")
        suffix = PurePosixPath(filename.replace("\\", "/")).suffix.lower()
        if suffix not in ALLOWED_SUFFIXES:
            raise ValueError(f"File type not allowed: {suffix or '(none)'}")
        digest = hashlib.sha256(content).hexdigest()
        now = datetime.now(UTC)
        # Named by fingerprint: the same file saved twice lands on the same path.
        rel = PurePosixPath(f"{now:%Y}", f"{now:%m}", f"{digest}{suffix}")
        target = self._resolve(str(rel))
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            target.write_bytes(content)
        return StoredFile(path=str(rel), sha256=digest, size_bytes=len(content))

    def read(self, path: str) -> bytes:
        return self._resolve(path).read_bytes()

    def exists(self, path: str) -> bool:
        return self._resolve(path).is_file()

    def _resolve(self, path: str) -> Path:
        """Turns a storage path into a file path, refusing anything outside the root."""
        candidate = (self.root / PurePosixPath(path)).resolve()
        if not candidate.is_relative_to(self.root):
            raise ValueError(f"Path outside storage root: {path}")
        return candidate
