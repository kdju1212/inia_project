from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


class MockTelegramClient:
    def __init__(self) -> None:
        self.sent: list[str] = []

    def send(self, text: str) -> None:
        self.sent.append(text)
        logger.info("[mock telegram] %s", text)
