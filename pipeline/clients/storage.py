from __future__ import annotations

from pathlib import Path
from typing import Protocol


class StorageClient(Protocol):
    def upload_public(self, path: Path) -> str: ...
