from __future__ import annotations

import os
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
    "search",
    "video",
)


def _build_mock(name: str) -> Any:
    from pipeline.clients.mock.analytics import MockAnalyticsClient
    from pipeline.clients.mock.images import MockImageClient
    from pipeline.clients.mock.instagram import MockInstagramClient
    from pipeline.clients.mock.llm import MockLLMClient
    from pipeline.clients.mock.search import MockSearchClient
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
    if name == "search":
        return MockSearchClient()
    if name == "video":
        from pipeline.clients.mock.video import MockVideoClient

        return MockVideoClient()
    raise ValueError(f"알 수 없는 클라이언트 이름: {name}")  # pragma: no cover


def get_client(name: str, settings: Settings) -> Any:
    """name(llm/images/tts/youtube/analytics/instagram/storage/telegram/search)에 맞는
    클라이언트를 돌려준다. settings.is_mock(name)이 참이면 목 구현, 아니면 실제 구현."""
    if name not in _CLIENT_NAMES:
        raise ValueError(f"알 수 없는 클라이언트 이름: {name}")

    if settings.is_mock(name):
        return _build_mock(name)
    return _build_real(name, settings)


def _build_tts(settings: Settings, env: Any) -> Any:
    """tts.providers 순서대로, 키가 있는 음성 서비스만 모은다. 둘 이상이면 실패 시 다음으로 넘어간다."""
    from pipeline.core.settings import TTS_ENV_KEYS, available_tts_providers

    tts_cfg = settings.config.get("tts") or {}
    clients: list[tuple[str, Any]] = []
    for provider in available_tts_providers(settings.config):
        key = env[TTS_ENV_KEYS[provider]]
        if provider == "google":
            from pipeline.clients.tts_google import DEFAULT_LANGUAGE, DEFAULT_VOICE, GoogleCloudTTSClient

            clients.append((provider, GoogleCloudTTSClient(
                key,
                voice=str(tts_cfg.get("google_voice") or DEFAULT_VOICE),
                language=str(tts_cfg.get("google_language") or DEFAULT_LANGUAGE),
            )))
        else:
            from pipeline.clients.tts import ElevenLabsTTSClient

            clients.append((provider, ElevenLabsTTSClient(key)))
    if len(clients) == 1:
        return clients[0][1]
    from pipeline.clients.tts import FallbackTTSClient

    return FallbackTTSClient(clients)


def _build_real(name: str, settings: Settings) -> Any:
    """실제 API 클라이언트. 키는 .env(환경 변수)에서만 읽는다."""
    env = os.environ
    if name == "llm":
        from pipeline.clients.llm import build_llm_client

        return build_llm_client(settings, env)
    if name == "images":
        images_cfg = settings.config.get("images") or {}
        if images_cfg.get("provider") == "replicate":
            from pipeline.clients.images_replicate import DEFAULT_MODEL as REPLICATE_MODEL
            from pipeline.clients.images_replicate import ReplicateImageClient

            return ReplicateImageClient(
                env["REPLICATE_API_TOKEN"], model=str(images_cfg.get("replicate_model") or REPLICATE_MODEL)
            )
        if images_cfg.get("provider") == "cloudflare":
            from pipeline.clients.images_cloudflare import DEFAULT_MODEL, CloudflareImageClient

            return CloudflareImageClient(
                env.get("CLOUDFLARE_ACCOUNT_ID", ""),
                env["CLOUDFLARE_API_TOKEN"],
                model=str(images_cfg.get("cloudflare_model") or DEFAULT_MODEL),
            )
        from pipeline.clients.images import GeminiImageClient

        return GeminiImageClient(env["GEMINI_API_KEY"])
    if name == "tts":
        return _build_tts(settings, env)
    if name == "video":
        from pipeline.clients.video_replicate import DEFAULT_MODEL as VIDEO_MODEL
        from pipeline.clients.video_replicate import ReplicateVideoClient

        video_cfg = settings.config.get("video") or {}
        return ReplicateVideoClient(env["REPLICATE_API_TOKEN"], model=str(video_cfg.get("replicate_model") or VIDEO_MODEL))
    if name == "youtube":
        from pipeline.clients.youtube import YouTubeDataClient

        return YouTubeDataClient()
    if name == "analytics":
        from pipeline.clients.analytics import YouTubeAnalyticsClient

        return YouTubeAnalyticsClient()
    if name == "instagram":
        from pipeline.clients.instagram import InstagramGraphClient

        return InstagramGraphClient(env.get("IG_USER_ID", ""), env["IG_ACCESS_TOKEN"])
    if name == "storage":
        from pipeline.clients.storage import S3StorageClient

        return S3StorageClient(
            env.get("STORAGE_ENDPOINT", ""),
            env.get("STORAGE_BUCKET", ""),
            env["STORAGE_ACCESS_KEY"],
            env.get("STORAGE_SECRET_KEY", ""),
            env.get("STORAGE_PUBLIC_BASE_URL", ""),
        )
    if name == "telegram":
        from pipeline.clients.telegram import TelegramBotClient

        return TelegramBotClient(env["TELEGRAM_BOT_TOKEN"], env.get("TELEGRAM_CHAT_ID", ""))
    if name == "search":
        from pipeline.clients.search import TavilySearchClient

        return TavilySearchClient(env["TAVILY_API_KEY"])
    raise ValueError(f"알 수 없는 클라이언트 이름: {name}")  # pragma: no cover
