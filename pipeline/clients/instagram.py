from __future__ import annotations

from typing import Protocol


class InstagramClient(Protocol):
    def publish_reel(self, public_url: str, caption: str) -> str: ...
