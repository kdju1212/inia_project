from __future__ import annotations

import base64
import json
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, ValidationError

from pipeline.clients._retry import PermanentAPIError, api_retry

logger = logging.getLogger(__name__)

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"
# 특정 회사가 없는 직무(예: CNA)일 때 프롬프트의 {{company}} 자리에 넣는 값
NO_COMPANY = "(no specific employer - describe the role in general)"


class PromptRenderError(Exception):
    """prompts/<name>.md 템플릿에 필요한 변수가 없을 때 발생한다."""


def render_prompt(prompt_name: str, variables: dict[str, object]) -> str:
    """prompts/<prompt_name>.md를 읽어 {{variable}} 자리표시자를 치환한다."""
    template_path = PROMPTS_DIR / f"{prompt_name}.md"
    template = template_path.read_text(encoding="utf-8")

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in variables:
            raise PromptRenderError(f"프롬프트 템플릿 변수 누락: {key} ({prompt_name}.md)")
        return str(variables[key])

    return re.sub(r"\{\{\s*(\w+)\s*\}\}", _replace, template)


@dataclass
class LLMUsage:
    """마지막 complete_json 호출의 사용량. 단계가 이 값으로 log_cost()를 호출한다."""

    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    searches: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0
    # 비용 기록용 서비스 이름 ("anthropic", "groq" 등). 웹 사용량 표가 서비스별로 묶을 때 쓴다.
    provider: str = "anthropic"


class LLMClient(Protocol):
    last_usage: LLMUsage | None

    def complete_json(
        self,
        prompt_name: str,
        variables: dict[str, object],
        schema: type[BaseModel],
        model: str | None = None,
        web_search: bool = False,
        max_searches: int = 0,
        images: list[Path] | None = None,
    ) -> dict: ...


# ---------------------------------------------------------------------------
# 실제 구현: Anthropic Messages API
# ---------------------------------------------------------------------------

# 웹 검색 서버 도구. Claude 4.6 이후 모델용 현재 버전(동적 필터링 포함).
WEB_SEARCH_TOOL_TYPE = "web_search_20260318"
# 거절(refusal) 시 서버가 대체 모델로 다시 시도하게 하는 베타 기능
FALLBACK_BETA = "server-side-fallback-2026-07-01"
SYSTEM_PROMPT_NAME = "_system"
DEFAULT_MAX_TOKENS = 32000
MAX_PAUSE_CONTINUATIONS = 5
JSON_REPAIR_ATTEMPTS = 1
_MEDIA_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


class LLMResponseError(PermanentAPIError):
    """응답이 거절됐거나, 잘렸거나, JSON 스키마를 끝내 맞추지 못했을 때."""


def extract_json(text: str) -> Any:
    """모델 응답 텍스트에서 JSON 값 하나를 꺼낸다 (```json 펜스, 앞뒤 잡담 허용)."""
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.DOTALL)
    candidates = [fenced.group(1)] if fenced else []
    candidates.append(text)
    decoder = json.JSONDecoder()
    for candidate in candidates:
        for index, char in enumerate(candidate):
            if char not in "{[":
                continue
            try:
                value, _ = decoder.raw_decode(candidate[index:])
                return value
            except json.JSONDecodeError:
                continue
    raise ValueError("응답에서 JSON을 찾지 못했습니다.")


def _image_block(path: Path) -> dict:
    media_type = _MEDIA_TYPES.get(path.suffix.lower())
    if media_type is None:
        raise ValueError(f"지원하지 않는 이미지 형식: {path.suffix}")
    data = base64.standard_b64encode(path.read_bytes()).decode("ascii")
    return {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": data}}


def _final_text(content: list[Any]) -> str:
    """마지막 웹 검색 결과 뒤에 나온 text 블록들을 이어 붙인다 (인용 때문에 여러 블록으로 쪼개질 수 있음)."""
    last_tool_index = -1
    for index, block in enumerate(content):
        if getattr(block, "type", "") in ("web_search_tool_result", "server_tool_use"):
            last_tool_index = index
    texts = [
        block.text
        for block in content[last_tool_index + 1:]
        if getattr(block, "type", "") == "text"
    ]
    if not texts:
        texts = [block.text for block in content if getattr(block, "type", "") == "text"]
    return "".join(texts)


class AnthropicLLMClient:
    """LLMClient의 실제 구현.

    supports_web_search=True: 리서치 단계가 서버 웹 검색 도구를 그대로 쓴다.

    - system 프롬프트(prompts/_system.md)에 cache_control을 걸어 캐시한다. 다만 모델별 최소
      캐시 길이(수천 토큰)보다 짧으면 API가 조용히 캐시하지 않는다.
    - 웹 검색은 서버 도구(web_search_20260318)로, max_uses로 횟수를 제한한다.
    - usage에서 입력/출력/캐시 토큰과 검색 횟수를 읽어 last_usage에 담는다 (단계가 비용 기록).
    - SDK 자체 재시도는 끄고(max_retries=0) tenacity(api_retry)로 재시도한다.
    """

    def __init__(self, api_key: str, default_model: str, max_tokens: int = DEFAULT_MAX_TOKENS, sdk_client: Any = None):
        if sdk_client is None:
            import anthropic

            sdk_client = anthropic.Anthropic(api_key=api_key, max_retries=0, timeout=900.0)
        self._client = sdk_client
        self.supports_web_search = True
        self.default_model = default_model
        self.max_tokens = max_tokens
        self.last_usage: LLMUsage | None = None
        self._system = [
            {
                "type": "text",
                "text": render_prompt(SYSTEM_PROMPT_NAME, {}),
                "cache_control": {"type": "ephemeral"},
            }
        ]

    @api_retry
    def _request(self, **params: Any) -> Any:
        with self._client.beta.messages.stream(**params) as stream:
            return stream.get_final_message()

    def _run(self, model: str, messages: list[dict], tools: list[dict] | None, usage: LLMUsage) -> Any:
        params: dict[str, Any] = {
            "model": model,
            "max_tokens": self.max_tokens,
            "system": self._system,
            "messages": messages,
            "betas": [FALLBACK_BETA],
            "fallbacks": "default",
        }
        if tools:
            params["tools"] = tools

        for _ in range(MAX_PAUSE_CONTINUATIONS + 1):
            message = self._request(**params)
            self._add_usage(usage, message)
            if message.stop_reason != "pause_turn":
                break
            # 서버 도구 루프가 중간에 멈춤: 지금까지의 응답을 붙여 그대로 이어 간다
            messages = [*messages, {"role": "assistant", "content": message.content}]
            params["messages"] = messages
        else:
            raise LLMResponseError("pause_turn이 너무 많이 반복되었습니다.")

        if message.stop_reason == "refusal":
            details = getattr(message, "stop_details", None)
            category = getattr(details, "category", None)
            raise LLMResponseError(f"모델이 요청을 거절했습니다 (category={category}).")
        if message.stop_reason == "max_tokens":
            raise LLMResponseError(f"응답이 max_tokens({self.max_tokens})에서 잘렸습니다.")
        return message

    @staticmethod
    def _add_usage(usage: LLMUsage, message: Any) -> None:
        raw = getattr(message, "usage", None)
        usage.model = getattr(message, "model", None) or usage.model  # 대체 모델로 처리됐으면 그 모델 단가로
        if raw is None:
            return
        usage.input_tokens += getattr(raw, "input_tokens", 0) or 0
        usage.output_tokens += getattr(raw, "output_tokens", 0) or 0
        usage.cache_write_tokens += getattr(raw, "cache_creation_input_tokens", 0) or 0
        usage.cache_read_tokens += getattr(raw, "cache_read_input_tokens", 0) or 0
        server_tool_use = getattr(raw, "server_tool_use", None)
        usage.searches += getattr(server_tool_use, "web_search_requests", 0) or 0

    def complete_json(
        self,
        prompt_name: str,
        variables: dict[str, object],
        schema: type[BaseModel],
        model: str | None = None,
        web_search: bool = False,
        max_searches: int = 0,
        images: list[Path] | None = None,
    ) -> dict | list:
        model = model or self.default_model
        prompt = render_prompt(prompt_name, variables)
        content: list[dict] = [_image_block(path) for path in images or []]
        content.append({"type": "text", "text": prompt})
        messages: list[dict] = [{"role": "user", "content": content}]

        tools = None
        if web_search and max_searches > 0:
            tools = [{"type": WEB_SEARCH_TOOL_TYPE, "name": "web_search", "max_uses": max_searches}]

        usage = LLMUsage(model=model)
        self.last_usage = usage  # 실패해도 이미 쓴 토큰은 기록되도록 먼저 연결
        last_error: Exception | None = None
        for attempt in range(JSON_REPAIR_ATTEMPTS + 1):
            message = self._run(model, messages, tools, usage)
            text = _final_text(message.content)
            try:
                data = extract_json(text)
                schema.model_validate(data)
                logger.info(
                    "LLM %s 완료: model=%s in=%d out=%d cache_r=%d cache_w=%d searches=%d",
                    prompt_name, usage.model, usage.input_tokens, usage.output_tokens,
                    usage.cache_read_tokens, usage.cache_write_tokens, usage.searches,
                )
                return data
            except (ValueError, ValidationError) as exc:
                last_error = exc
                logger.warning("LLM %s 응답 JSON 검증 실패 (시도 %d): %s", prompt_name, attempt + 1, str(exc)[:500])
                # 같은 대화에 이어서 고쳐 달라고 한다. 검색은 다시 하지 않는다.
                messages = [
                    *messages,
                    {"role": "assistant", "content": message.content},
                    {
                        "role": "user",
                        "content": (
                            "Your previous reply did not match the required JSON schema. Error:\n"
                            f"{str(exc)[:2000]}\n"
                            "Reply again with only the corrected JSON value."
                        ),
                    },
                ]
                tools = None
        raise LLMResponseError(f"{prompt_name}: JSON 스키마를 맞추지 못했습니다: {last_error}")

    def ping(self, model: str) -> str:
        """selftest용 최소 호출."""
        message = self._request(
            model=model,
            max_tokens=256,
            output_config={"effort": "low"},
            messages=[{"role": "user", "content": "Reply with the single word OK."}],
        )
        usage = LLMUsage(model=model)
        self._add_usage(usage, message)
        self.last_usage = usage
        return f"model={message.model} text={_final_text(message.content)[:40]!r} in={usage.input_tokens} out={usage.output_tokens}"


# ---------------------------------------------------------------------------
# 실제 구현 2: OpenAI 호환 Chat Completions (Groq, OpenRouter, Gemini 호환 주소 등)
# ---------------------------------------------------------------------------


class OpenAICompatLLMClient:
    """`/chat/completions` 형식을 쓰는 서비스용 LLMClient.

    - 웹 검색 도구가 없다. web_search=True 요청은 검색 없이 모델 지식으로만 답하므로 경고를 남긴다.
    - 단계들은 config의 models.llm / models.llm_cheap 이름으로 모델을 요청한다. `model_aliases`로
      그 이름을 이 서비스의 모델 이름으로 바꿔 준다.
    - 재시도는 tenacity(api_retry)로 한다. 무료 요금제의 분당 한도(429)도 이 재시도에 걸린다.
    """

    def __init__(
        self,
        api_key: str,
        base_url: str,
        default_model: str,
        model_aliases: dict[str, str] | None = None,
        json_mode: bool = True,
        max_tokens: int = 8192,
        supports_images: bool = False,
        extra_body: dict | None = None,
        session: Any = None,
    ):
        if session is None:
            import requests

            session = requests.Session()
        self._session = session
        self.supports_web_search = False  # 리서치 단계가 search 클라이언트로 먼저 검색한다
        self.supports_images = supports_images  # False면 이미지 검수 단계를 건너뛴다
        self.extra_body = dict(extra_body or {})  # 서비스별 추가 요청 값 (예: reasoning_effort)
        self._api_key = api_key
        self._url = base_url.rstrip("/") + "/chat/completions"
        self.provider_name = "groq" if "groq.com" in base_url else "openai_compat"
        self.default_model = default_model
        self.model_aliases = model_aliases or {}
        self.json_mode = json_mode
        self.max_tokens = max_tokens
        self.last_usage: LLMUsage | None = None
        self._system = render_prompt(SYSTEM_PROMPT_NAME, {})
        self._warned_search = False
        self._sleep = time.sleep

    def resolve_model(self, model: str | None) -> str:
        if not model:
            return self.default_model
        return self.model_aliases.get(model, model)

    @api_retry
    def _post(self, payload: dict) -> dict:
        """분당 한도(429)는 서비스가 알려 주는 시간만큼 기다렸다가 다시 보낸다 (최대 RATE_LIMIT_RETRIES회).
        그 밖의 오류는 api_retry(지수 백오프 3회)가 처리한다."""
        from pipeline.clients._retry import PermanentAPIError, check_response

        for attempt in range(RATE_LIMIT_RETRIES + 1):
            response = self._session.post(
                self._url,
                headers={"Authorization": f"Bearer {self._api_key}"},
                json=payload,
                timeout=300,
            )
            if response.status_code != 429 or attempt == RATE_LIMIT_RETRIES:
                break
            if is_daily_limit(response):
                # 하루 한도는 몇 분 기다려도 풀리지 않으므로 바로 멈춘다.
                raise PermanentAPIError(
                    "LLM 하루 사용량 한도(429, per day)를 넘었습니다. 한도가 풀린 뒤 다시 실행하세요: "
                    + _redact((getattr(response, "text", "") or "")[:300], self._api_key)
                )
            wait = rate_limit_wait(response)
            logger.warning("LLM 분당 한도 초과(429) → %.0f초 기다렸다가 다시 시도 (%d/%d)", wait, attempt + 1, RATE_LIMIT_RETRIES)
            self._sleep(wait)
        return check_response(response, redact=(self._api_key,)).json()

    def available_models(self) -> list[str]:
        """서비스의 /models 목록. 모델 이름이 틀렸을 때 안내용이라 실패하면 빈 목록."""
        from pipeline.clients._retry import check_response

        try:
            response = self._session.get(
                self._url.rsplit("/chat/completions", 1)[0] + "/models",
                headers={"Authorization": f"Bearer {self._api_key}"},
                timeout=60,
            )
            data = check_response(response, redact=(self._api_key,)).json()
        except Exception:  # noqa: BLE001
            return []
        return sorted(str(m.get("id")) for m in data.get("data") or [] if m.get("id"))

    def _chat(self, model: str, messages: list[dict], usage: LLMUsage) -> str:
        from pipeline.clients._retry import HTTPStatusError

        payload: dict[str, Any] = {
            **self.extra_body, "model": model, "messages": messages, "max_tokens": self.max_tokens,
        }
        if self.json_mode:
            payload["response_format"] = {"type": "json_object"}
        try:
            data = self._post(payload)
        except HTTPStatusError as exc:
            if exc.status_code == 404 and "model" in str(exc):
                models = self.available_models()
                raise LLMResponseError(
                    f"모델 '{model}'을 쓸 수 없습니다. config.yaml의 llm_provider.model을 다음 중 하나로 바꾸세요: "
                    f"{', '.join(models) or '(목록을 가져오지 못함)'}"
                ) from exc
            raise
        raw_usage = data.get("usage") or {}
        usage.input_tokens += int(raw_usage.get("prompt_tokens") or 0)
        usage.output_tokens += int(raw_usage.get("completion_tokens") or 0)
        choices = data.get("choices") or []
        if not choices:
            raise LLMResponseError("응답에 choices가 없습니다")
        choice = choices[0]
        if choice.get("finish_reason") == "length":
            raise LLMResponseError("max_tokens에서 응답이 잘렸습니다")
        return str((choice.get("message") or {}).get("content") or "")

    def complete_json(
        self,
        prompt_name: str,
        variables: dict[str, object],
        schema: type[BaseModel],
        model: str | None = None,
        web_search: bool = False,
        max_searches: int = 0,
        images: list[Path] | None = None,
    ) -> dict | list:
        resolved = self.resolve_model(model)
        if web_search and not self._warned_search:
            self._warned_search = True
            logger.warning(
                "이 LLM 서비스는 웹 검색을 지원하지 않습니다. 검색 없이 모델 지식으로 답하므로 "
                "사실(facts)의 출처와 정확성을 직접 확인해야 합니다."
            )
        prompt = render_prompt(prompt_name, variables)
        user_content: Any = prompt
        if images and not self.supports_images:
            raise LLMResponseError(f"{prompt_name}: 이 모델은 이미지 입력을 지원하지 않습니다 (llm_provider.vision: false)")
        if images:
            user_content = [
                {"type": "image_url", "image_url": {"url": _data_uri(path)}} for path in images
            ] + [{"type": "text", "text": prompt}]
        messages: list[dict] = [
            {"role": "system", "content": self._system},
            {"role": "user", "content": user_content},
        ]

        usage = LLMUsage(model=resolved, provider=self.provider_name)
        self.last_usage = usage
        last_error: Exception | None = None
        for attempt in range(JSON_REPAIR_ATTEMPTS + 1):
            text = self._chat(resolved, messages, usage)
            try:
                data = extract_json(text)
                schema.model_validate(data)
                logger.info(
                    "LLM %s 완료: model=%s in=%d out=%d", prompt_name, resolved,
                    usage.input_tokens, usage.output_tokens,
                )
                return data
            except (ValueError, ValidationError) as exc:
                last_error = exc
                logger.warning("LLM %s 응답 JSON 검증 실패 (시도 %d): %s", prompt_name, attempt + 1, str(exc)[:500])
                messages = [
                    *messages,
                    {"role": "assistant", "content": text},
                    {
                        "role": "user",
                        "content": (
                            "Your previous reply did not match the required JSON schema. Error:\n"
                            f"{str(exc)[:2000]}\n"
                            "Reply again with only the corrected JSON value."
                        ),
                    },
                ]
        raise LLMResponseError(f"{prompt_name}: JSON 스키마를 맞추지 못했습니다: {last_error}")

    def ping(self, model: str) -> str:
        """selftest용 최소 호출."""
        resolved = self.resolve_model(model)
        usage = LLMUsage(model=resolved, provider=self.provider_name)
        payload = {
            "model": resolved,
            "max_tokens": 32,
            "messages": [{"role": "user", "content": "Reply with the single word OK."}],
        }
        data = self._post(payload)
        raw_usage = data.get("usage") or {}
        usage.input_tokens = int(raw_usage.get("prompt_tokens") or 0)
        usage.output_tokens = int(raw_usage.get("completion_tokens") or 0)
        self.last_usage = usage
        text = str(((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
        return f"model={data.get('model', resolved)} text={text[:40]!r} in={usage.input_tokens} out={usage.output_tokens}"


RATE_LIMIT_RETRIES = 6
RATE_LIMIT_DEFAULT_WAIT = 20.0
RATE_LIMIT_MAX_WAIT = 90.0


_DAILY_LIMIT_PATTERN = re.compile(r"per day|\(TPD\)|\(RPD\)|daily", re.IGNORECASE)


def is_daily_limit(response: Any) -> bool:
    """429 본문이 분당 한도가 아니라 하루 한도(tokens/requests per day)를 말하는지."""
    return bool(_DAILY_LIMIT_PATTERN.search(getattr(response, "text", "") or ""))


def _redact(text: str, secret: str) -> str:
    return text.replace(secret, "***") if secret else text


def rate_limit_wait(response: Any) -> float:
    """429 응답에서 기다릴 초를 구한다: retry-after 헤더 → 본문의 'try again in 16.4s' → 기본값."""
    headers = getattr(response, "headers", None) or {}
    value = headers.get("retry-after") or headers.get("Retry-After")
    wait: float | None = None
    try:
        wait = float(value) if value is not None else None
    except (TypeError, ValueError):
        wait = None
    if wait is None:
        match = re.search(r"try again in ([0-9.]+)\s*(ms|s)", getattr(response, "text", "") or "")
        if match:
            wait = float(match.group(1)) / (1000 if match.group(2) == "ms" else 1)
    if wait is None:
        wait = RATE_LIMIT_DEFAULT_WAIT
    return min(max(wait + 1.0, 1.0), RATE_LIMIT_MAX_WAIT)


def _data_uri(path: Path) -> str:
    media_type = _MEDIA_TYPES.get(path.suffix.lower(), "image/png")
    return f"data:{media_type};base64,{base64.standard_b64encode(path.read_bytes()).decode('ascii')}"


def build_llm_client(settings: Any, env: Any) -> Any:
    """config.yaml의 llm_provider 설정에 따라 실제 LLM 클라이언트를 만든다."""
    provider = (settings.config.get("llm_provider") or {})
    models = settings.config["models"]
    if provider.get("name", "anthropic") != "openai_compat":
        return AnthropicLLMClient(env["ANTHROPIC_API_KEY"], default_model=models["llm"])
    main = provider["model"]
    cheap = provider.get("model_cheap") or main
    return OpenAICompatLLMClient(
        env[provider["api_key_env"]],
        base_url=provider["base_url"],
        default_model=main,
        model_aliases={models["llm"]: main, models.get("llm_cheap", models["llm"]): cheap},
        json_mode=bool(provider.get("json_mode", True)),
        max_tokens=int(provider.get("max_tokens", 8192)),
        supports_images=bool(provider.get("vision", False)),
        extra_body=dict(provider.get("extra_body") or {}),
    )


def _selftest() -> str:
    from pipeline.clients.selftest import require_env
    from pipeline.core.settings import llm_env_key, load_settings

    settings = load_settings()
    env = require_env(llm_env_key(settings.config))
    cheap = settings.config.get("models", {}).get("llm_cheap") or settings.config["models"]["llm"]
    client = build_llm_client(settings, env)
    return client.ping(cheap)


if __name__ == "__main__":
    from pipeline.clients.selftest import selftest_main

    selftest_main("llm", _selftest)
