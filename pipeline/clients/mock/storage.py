from __future__ import annotations

from pathlib import Path


class MockStorageClient:
    def upload_public(self, path: Path) -> str:
        return f"https://mock-storage.local/{path.name}"
