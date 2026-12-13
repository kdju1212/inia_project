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


def test_get_client_raises_not_implemented_when_not_mock():
    settings = _settings(mock_all=False, mock_providers={"llm": False})
    with pytest.raises(NotImplementedError):
        get_client("llm", settings)


def test_get_client_unknown_name_raises_value_error():
    settings = _settings(mock_all=True)
    with pytest.raises(ValueError):
        get_client("not-a-real-client", settings)
