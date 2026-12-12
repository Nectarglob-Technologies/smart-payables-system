"""Local folder storage."""

from pathlib import Path

import pytest

from app.integrations.storage.local import LocalFolderStorage


def test_save_and_read_back(tmp_path: Path) -> None:
    storage = LocalFolderStorage(tmp_path)
    stored = storage.save(b"%PDF-1.7 test", filename="INV_778.pdf")
    assert stored.path.endswith(".pdf")
    assert "\\" not in stored.path  # "/" only, valid for Azure Blob later
    assert stored.size_bytes == 13
    assert len(stored.sha256) == 64
    assert storage.exists(stored.path)
    assert storage.read(stored.path) == b"%PDF-1.7 test"


def test_same_content_same_path(tmp_path: Path) -> None:
    storage = LocalFolderStorage(tmp_path)
    first = storage.save(b"same", filename="a.pdf")
    second = storage.save(b"same", filename="b.pdf")
    assert first.path == second.path
    assert first.sha256 == second.sha256


def test_refuses_paths_outside_root(tmp_path: Path) -> None:
    storage = LocalFolderStorage(tmp_path / "store")
    with pytest.raises(ValueError):
        storage.read("../secret.txt")


@pytest.mark.parametrize("filename", ["virus.exe", "no_extension"])
def test_refuses_unknown_file_types(tmp_path: Path, filename: str) -> None:
    with pytest.raises(ValueError):
        LocalFolderStorage(tmp_path).save(b"x", filename=filename)


def test_refuses_empty_file(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        LocalFolderStorage(tmp_path).save(b"", filename="a.pdf")
