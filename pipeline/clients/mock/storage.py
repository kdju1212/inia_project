from __future__ import annotations

from pathlib import Path


class MockStorageClient:
    def upload_public(self, path: Path) -> str:
        return f"https://mock-storage.local/{path.name}"

    def cleanup(self, older_than_days: int = 7) -> int:
        return 0
