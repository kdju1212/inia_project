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
}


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
    mock_providers = {
        provider: not bool(os.getenv(env_key))
        for provider, env_key in PROVIDER_ENV_KEYS.items()
    }

    return Settings(
        repo_root=root,
        config=config,
        rules=rules,
        config_version=_config_version(config_path),
        mock_all=mock_all,
        mock_providers=mock_providers,
    )
