from __future__ import annotations

from pathlib import Path
from typing import Any

from pipeline.core.settings import Settings

DEFAULT_FIXTURES_DIR = Path(__file__).resolve().parent.parent.parent / "tests" / "fixtures"

_CLIENT_NAMES = (
    "llm",
    "images",
    "tts",
    "youtube",
    "analytics",
    "instagram",
    "storage",
    "telegram",
)


def _build_mock(name: str) -> Any:
    from pipeline.clients.mock.analytics import MockAnalyticsClient
    from pipeline.clients.mock.images import MockImageClient
    from pipeline.clients.mock.instagram import MockInstagramClient
    from pipeline.clients.mock.llm import MockLLMClient
    from pipeline.clients.mock.storage import MockStorageClient
    from pipeline.clients.mock.telegram import MockTelegramClient
    from pipeline.clients.mock.tts import MockTTSClient
    from pipeline.clients.mock.youtube import MockYouTubeClient

    if name == "llm":
        return MockLLMClient(DEFAULT_FIXTURES_DIR)
    if name == "images":
        return MockImageClient()
    if name == "tts":
        return MockTTSClient()
    if name == "youtube":
        return MockYouTubeClient()
    if name == "analytics":
        return MockAnalyticsClient()
    if name == "instagram":
        return MockInstagramClient()
    if name == "storage":
        return MockStorageClient()
    if name == "telegram":
        return MockTelegramClient()
    raise ValueError(f"알 수 없는 클라이언트 이름: {name}")  # pragma: no cover


def get_client(name: str, settings: Settings) -> Any:
    """name(llm/images/tts/youtube/analytics/instagram/storage/telegram)에 맞는
    클라이언트를 돌려준다. settings.is_mock(name)이 참이면 목 구현, 아니면 실제 구현."""
    if name not in _CLIENT_NAMES:
        raise ValueError(f"알 수 없는 클라이언트 이름: {name}")

    if settings.is_mock(name):
        return _build_mock(name)

    raise NotImplementedError(
        f"'{name}' 클라이언트의 실제 구현은 아직 없습니다 (Phase 8에서 추가 예정)."
    )
