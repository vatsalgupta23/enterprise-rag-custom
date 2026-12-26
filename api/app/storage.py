"""Where original files and page images are kept. A local folder for now."""

import re
import shutil
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol

from app.settings import get_settings

PART = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]*")


class Storage(Protocol):
    def put(self, key: str, data: bytes) -> None: ...
    def get(self, key: str) -> bytes: ...
    def delete_folder(self, key: str) -> None: ...


class LocalStorage:
    def __init__(self, root: Path) -> None:
        self._root = root

    def _path(self, key: str) -> Path:
        parts = key.split("/")
        if not all(PART.fullmatch(part) for part in parts):
            raise ValueError("Not a valid storage key")
        return self._root.joinpath(*parts)

    def put(self, key: str, data: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".part")
        temporary.write_bytes(data)
        temporary.replace(path)

    def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def delete_folder(self, key: str) -> None:
        """Deletes everything under a key. Fine if it is already gone, an OSError if it stays."""

        def unless_gone(_: Any, __: str, error: BaseException) -> None:
            if not isinstance(error, FileNotFoundError):
                raise error

        shutil.rmtree(self._path(key), onexc=unless_gone)


@lru_cache
def get_storage() -> Storage:
    return LocalStorage(get_settings().storage_dir)
