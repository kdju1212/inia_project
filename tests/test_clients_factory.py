import pytest

from pipeline.clients import get_client
from pipeline.clients.mock.llm import MockLLMClient
from pipeline.clients.mock.telegram import MockTelegramClient
from pipeline.core.settings import Settings


def _settings(mock_all: bool, mock_providers: dict[str, bool] | None = None) -> Settings:
    return Settings(
        repo_root=__import__("pathlib").Path("."),
        config={},
        rules={},
        config_version="abcd1234",
        mock_all=mock_all,
        mock_providers=mock_providers or {},
    )


def test_get_client_returns_mock_when_mock_all():
    settings = _settings(mock_all=True)
    client = get_client("llm", settings)
    assert isinstance(client, MockLLMClient)


def test_get_client_returns_mock_for_specific_provider():
    settings = _settings(mock_all=False, mock_providers={"telegram": True})
    client = get_client("telegram", settings)
    assert isinstance(client, MockTelegramClient)


def test_get_client_builds_real_client_when_key_present(monkeypatch):
    from pipeline.clients.llm import AnthropicLLMClient
    from pipeline.clients.telegram import TelegramBotClient

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:fake")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    settings = _settings(mock_all=False, mock_providers={"llm": False, "telegram": False})
    settings.config = {"models": {"llm": "claude-sonnet-5-5"}}
    llm = get_client("llm", settings)
    assert isinstance(llm, AnthropicLLMClient)
    assert llm.default_model == "claude-sonnet-5-5"
    assert isinstance(get_client("telegram", settings), TelegramBotClient)


def test_get_client_unknown_name_raises_value_error():
    settings = _settings(mock_all=True)
    with pytest.raises(ValueError):
        get_client("not-a-real-client", settings)
