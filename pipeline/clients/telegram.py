from __future__ import annotations

from typing import Protocol


class TelegramClient(Protocol):
    def send(self, text: str) -> None: ...
