"""OpenAI 호환 LLM 클라이언트(Groq 등)를 가짜 세션으로 검증한다. 네트워크 호출과 과금은 없다."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from pipeline.clients import get_client
from pipeline.clients._retry import HTTPStatusError
from pipeline.clients.llm import AnthropicLLMClient, LLMResponseError, OpenAICompatLLMClient, build_llm_client
from pipeline.core.settings import llm_env_key, load_settings


class _Out(BaseModel):
    answer: str


class _Resp:
    def __init__(self, status: int = 200, body: dict | None = None):
        self.status_code = status
        self._body = body or {}
        self.text = json.dumps(self._body)

    def json(self) -> dict:
        return self._body


def _ok(content: str, finish: str = "stop") -> _Resp:
    return _Resp(200, {
        "choices": [{"message": {"content": content}, "finish_reason": finish}],
        "usage": {"prompt_tokens": 11, "completion_tokens": 7},
    })


class _Session:
    def __init__(self, *responses: _Resp):
        self.responses = list(responses)
        self.calls: list[dict] = []

    def post(self, url, headers=None, json=None, timeout=None):  # noqa: A002
        self.calls.append({"url": url, "headers": headers, "json": json})
        return self.responses.pop(0)


def _client(session: _Session, **kw) -> OpenAICompatLLMClient:
    return OpenAICompatLLMClient(
        "secret-key", "https://example.test/v1/", "main-model",
        model_aliases={"claude-x": "main-model", "claude-cheap": "cheap-model"}, session=session, **kw,
    )


def _prompt_vars() -> dict:
    return {"image_prompt": "x"}


def test_complete_json_sends_system_prompt_json_mode_and_records_usage():
    session = _Session(_ok('{"answer": "hi"}'))
    client = _client(session)
    data = client.complete_json("image_qc", _prompt_vars(), _Out, model="claude-cheap")
    assert data == {"answer": "hi"}
    call = session.calls[0]
    assert call["url"] == "https://example.test/v1/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer secret-key"
    assert call["json"]["model"] == "cheap-model"
    assert call["json"]["response_format"] == {"type": "json_object"}
    assert call["json"]["messages"][0]["role"] == "system"
    assert client.last_usage.model == "cheap-model"
    assert (client.last_usage.input_tokens, client.last_usage.output_tokens) == (11, 7)


def test_json_mode_can_be_disabled():
    session = _Session(_ok('{"answer": "hi"}'))
    _client(session, json_mode=False).complete_json("image_qc", _prompt_vars(), _Out)
    assert "response_format" not in session.calls[0]["json"]


def test_invalid_json_is_repaired_once_then_fails():
    session = _Session(_ok("not json"), _ok('```json\n{"answer": "fixed"}\n```'))
    client = _client(session)
    assert client.complete_json("image_qc", _prompt_vars(), _Out) == {"answer": "fixed"}
    assert client.last_usage.input_tokens == 22  # 두 번 호출한 토큰이 모두 합산된다

    session = _Session(_ok("bad"), _ok("still bad"))
    with pytest.raises(LLMResponseError):
        _client(session).complete_json("image_qc", _prompt_vars(), _Out)


def test_truncated_response_raises():
    with pytest.raises(LLMResponseError):
        _client(_Session(_ok('{"answer"', finish="length"))).complete_json("image_qc", _prompt_vars(), _Out)


def test_web_search_request_warns_once_and_sends_no_tools(caplog):
    session = _Session(_ok('{"answer": "a"}'), _ok('{"answer": "b"}'))
    client = _client(session)
    with caplog.at_level(logging.WARNING):
        client.complete_json("image_qc", _prompt_vars(), _Out, web_search=True, max_searches=5)
        client.complete_json("image_qc", _prompt_vars(), _Out, web_search=True, max_searches=5)
    assert sum("웹 검색을 지원하지 않습니다" in r.message for r in caplog.records) == 1
    assert all("tools" not in c["json"] for c in session.calls)
    assert client.last_usage.searches == 0


def test_images_are_sent_as_data_uris(tmp_path: Path):
    img = tmp_path / "a.png"
    img.write_bytes(b"\x89PNG-fake")
    session = _Session(_ok('{"answer": "a"}'))
    _client(session, supports_images=True).complete_json("image_qc", _prompt_vars(), _Out, images=[img])
    content = session.calls[0]["json"]["messages"][1]["content"]
    assert content[0]["image_url"]["url"].startswith("data:image/png;base64,")
    assert content[-1]["type"] == "text"


def test_auth_error_is_not_retried_and_hides_key():
    session = _Session(_Resp(401, {"error": "bad key secret-key"}))
    with pytest.raises(HTTPStatusError) as err:
        _client(session).complete_json("image_qc", _prompt_vars(), _Out)
    assert len(session.calls) == 1
    assert "secret-key" not in str(err.value)


def test_rate_limit_waits_for_the_time_the_service_asks():
    body = {"error": {"message": "Rate limit reached ... Please try again in 16.485s. Need more tokens?"}}
    session = _Session(_Resp(429, body), _Resp(429, body), _ok('{"answer": "a"}'))
    client = _client(session)
    waits: list[float] = []
    client._sleep = waits.append
    assert client.complete_json("image_qc", _prompt_vars(), _Out) == {"answer": "a"}
    assert len(session.calls) == 3
    assert waits == [pytest.approx(17.485), pytest.approx(17.485)]


def test_rate_limit_wait_parsing():
    from pipeline.clients.llm import rate_limit_wait

    class R:
        def __init__(self, headers=None, text=""):
            self.headers, self.text = headers or {}, text

    assert rate_limit_wait(R({"retry-after": "5"})) == 6.0
    assert rate_limit_wait(R(text="try again in 450ms")) == pytest.approx(1.45)
    assert rate_limit_wait(R()) == 21.0
    assert rate_limit_wait(R({"retry-after": "500"})) == 90.0


def test_rate_limit_gives_up_after_max_retries():
    from pipeline.clients.llm import RATE_LIMIT_RETRIES

    from pipeline.clients._retry import MAX_ATTEMPTS

    total = (RATE_LIMIT_RETRIES + 1) * MAX_ATTEMPTS  # 429 대기 재시도가 끝나면 api_retry가 전체를 최대 3번 더 시도
    session = _Session(*[_Resp(429, {"error": "x"}) for _ in range(total)])
    client = _client(session)
    client._sleep = lambda _s: None
    client._post.retry.sleep = lambda _s: None  # type: ignore[attr-defined]
    with pytest.raises(HTTPStatusError):
        client.complete_json("image_qc", _prompt_vars(), _Out)
    assert len(session.calls) == total


def _settings_with(tmp_path: Path, monkeypatch, provider: dict | None):
    import shutil

    import yaml

    root = Path(__file__).resolve().parent.parent
    for name in ("config.yaml", "rules.yaml"):
        shutil.copy(root / name, tmp_path / name)
    if provider is not None:
        cfg = yaml.safe_load((tmp_path / "config.yaml").read_text(encoding="utf-8"))
        cfg["llm_provider"].update(provider)
        (tmp_path / "config.yaml").write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
    monkeypatch.delenv("MOCK", raising=False)
    return load_settings(tmp_path)


def test_default_provider_is_anthropic(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    settings = _settings_with(tmp_path, monkeypatch, {"name": "anthropic"})
    assert llm_env_key(settings.config) == "ANTHROPIC_API_KEY"
    assert not settings.is_mock("llm")
    assert isinstance(build_llm_client(settings, {"ANTHROPIC_API_KEY": "k"}), AnthropicLLMClient)


def test_openai_compat_provider_uses_its_own_key_and_model_aliases(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "g")
    settings = _settings_with(tmp_path, monkeypatch, {"name": "openai_compat", "model": "m1", "model_cheap": "m2"})
    assert llm_env_key(settings.config) == "GROQ_API_KEY"
    assert not settings.is_mock("llm")  # Anthropic 키가 없어도 Groq 키가 있으면 실제 모드
    client = get_client("llm", settings)
    assert isinstance(client, OpenAICompatLLMClient)
    assert client.resolve_model(settings.config["models"]["llm"]) == "m1"
    assert client.resolve_model(settings.config["models"]["llm_cheap"]) == "m2"


def test_openai_compat_without_key_falls_back_to_mock(tmp_path, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    settings = _settings_with(tmp_path, monkeypatch, {"name": "openai_compat"})
    assert settings.is_mock("llm")


def test_unknown_model_error_lists_available_models():
    class _S(_Session):
        def get(self, url, headers=None, timeout=None):
            assert url == "https://example.test/v1/models"
            return _Resp(200, {"data": [{"id": "b-model"}, {"id": "a-model"}]})

    session = _S(_Resp(404, {"error": {"message": "The model `x` does not exist", "code": "model_not_found"}}))
    with pytest.raises(LLMResponseError) as err:
        _client(session).complete_json("image_qc", _prompt_vars(), _Out)
    assert "a-model, b-model" in str(err.value)


def test_images_rejected_when_vision_disabled(tmp_path: Path):
    img = tmp_path / "a.png"
    img.write_bytes(b"x")
    session = _Session()
    with pytest.raises(LLMResponseError):
        _client(session).complete_json("image_qc", _prompt_vars(), _Out, images=[img])
    assert session.calls == []


def test_extra_body_is_sent_with_each_request():
    session = _Session(_ok('{"answer": "a"}'))
    _client(session, extra_body={"reasoning_effort": "low"}).complete_json("image_qc", _prompt_vars(), _Out)
    assert session.calls[0]["json"]["reasoning_effort"] == "low"


def test_daily_limit_fails_fast_without_waiting():
    from pipeline.clients._retry import PermanentAPIError

    body = {"error": {"message": "Rate limit reached on tokens per day (TPD): Limit 200000. Please try again in 4m40s."}}
    session = _Session(_Resp(429, body), _Resp(429, body))
    client = _client(session)
    waits: list[float] = []
    client._sleep = waits.append
    with pytest.raises(PermanentAPIError, match="하루 사용량 한도"):
        client.complete_json("image_qc", _prompt_vars(), _Out)
    assert len(session.calls) == 1
    assert waits == []


def test_usage_names_the_provider_for_cost_records():
    session = _Session(_ok('{"answer": "a"}'))
    client = _client(session)
    client.complete_json("image_qc", _prompt_vars(), _Out)
    assert client.last_usage.provider == "openai_compat"
    groq = OpenAICompatLLMClient("k", "https://api.groq.com/openai/v1", "m", session=_Session(_ok('{"answer": "a"}')))
    groq.complete_json("image_qc", _prompt_vars(), _Out)
    assert groq.last_usage.provider == "groq"
