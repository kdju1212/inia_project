from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent.parent

# client 이름(pipeline/clients/<name>.py) -> 존재 여부로 mock을 판단할 .env 키
PROVIDER_ENV_KEYS: dict[str, str] = {
    "llm": "ANTHROPIC_API_KEY",
    "images": "GEMINI_API_KEY",
    "tts": "ELEVENLABS_API_KEY",
    "youtube": "YOUTUBE_CLIENT_SECRET_PATH",
    "analytics": "YOUTUBE_CLIENT_SECRET_PATH",
    "instagram": "IG_ACCESS_TOKEN",
    "storage": "STORAGE_ACCESS_KEY",
    "telegram": "TELEGRAM_BOT_TOKEN",
    "search": "TAVILY_API_KEY",
}


def llm_env_key(config: dict) -> str:
    """LLM 호출에 쓸 API 키의 .env 이름. config.yaml의 llm_provider로 정한다."""
    provider = config.get("llm_provider") or {}
    if provider.get("name", "anthropic") == "openai_compat":
        return str(provider.get("api_key_env") or "GROQ_API_KEY")
    return PROVIDER_ENV_KEYS["llm"]


def images_env_key(config: dict) -> str:
    """이미지 생성에 쓸 API 키의 .env 이름. config.yaml의 images.provider로 정한다."""
    provider = (config.get("images") or {}).get("provider")
    if provider == "cloudflare":
        return "CLOUDFLARE_API_TOKEN"
    if provider == "replicate":
        return "REPLICATE_API_TOKEN"
    return PROVIDER_ENV_KEYS["images"]


TTS_ENV_KEYS: dict[str, str] = {"google": "GOOGLE_TTS_API_KEY", "elevenlabs": "ELEVENLABS_API_KEY"}


def tts_providers(config: dict) -> list[str]:
    """config.yaml의 tts.providers (앞에서부터 1순위). 없으면 ElevenLabs만."""
    providers = (config.get("tts") or {}).get("providers") or ["elevenlabs"]
    unknown = [p for p in providers if p not in TTS_ENV_KEYS]
    if unknown:
        raise ValueError(f"알 수 없는 tts.providers 값: {unknown} (가능: {list(TTS_ENV_KEYS)})")
    return [str(p) for p in providers]


def available_tts_providers(config: dict) -> list[str]:
    """tts.providers 중 키가 등록된 것만, 순서 그대로."""
    return [p for p in tts_providers(config) if os.getenv(TTS_ENV_KEYS[p])]


@dataclass
class Settings:
    repo_root: Path
    config: dict
    rules: dict
    config_version: str
    mock_all: bool
    mock_providers: dict[str, bool] = field(default_factory=dict)

    @property
    def db_path(self) -> Path:
        return self.repo_root / "data" / "app.db"

    @property
    def pricing_path(self) -> Path:
        return self.repo_root / "data" / "pricing.yaml"

    def is_mock(self, provider: str) -> bool:
        if self.mock_all:
            return True
        return self.mock_providers.get(provider, True)


def _config_version(config_path: Path) -> str:
    digest = hashlib.sha256(config_path.read_bytes()).hexdigest()
    return digest[:8]


def load_settings(repo_root: Path | None = None) -> Settings:
    root = repo_root or REPO_ROOT
    load_dotenv(root / ".env")

    config_path = root / "config.yaml"
    rules_path = root / "rules.yaml"
    config = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    rules = yaml.safe_load(rules_path.read_text(encoding="utf-8")) or {}

    mock_all = os.getenv("MOCK", "0") == "1"
    env_keys = {**PROVIDER_ENV_KEYS, "llm": llm_env_key(config), "images": images_env_key(config)}
    mock_providers = {
        provider: not bool(os.getenv(env_key))
        for provider, env_key in env_keys.items()
    }
    # 음성은 tts.providers 중 키가 하나라도 있으면 실제로 만든다
    mock_providers["tts"] = not available_tts_providers(config)
    # images.provider: placeholder 이면 키가 있어도 이미지는 임시(단색+글자) 이미지로 만든다 (테스트용, 비용 없음)
    if (config.get("images") or {}).get("provider") == "placeholder":
        mock_providers["images"] = True

    return Settings(
        repo_root=root,
        config=config,
        rules=rules,
        config_version=_config_version(config_path),
        mock_all=mock_all,
        mock_providers=mock_providers,
    )
