"""외부 API 재시도 정책 (CLAUDE.md: tenacity, 지수 백오프, 최대 3회, 인증 오류는 재시도 안 함).

SDK마다 예외 모양이 달라서 HTTP 상태 코드를 최대한 꺼내 판단한다.
- 429, 408, 5xx: 재시도
- 그 밖의 4xx(401/403 인증 오류 포함): 즉시 실패
- 상태 코드가 없는 연결/타임아웃 오류: 재시도
"""

from __future__ import annotations

import logging
from typing import Any, Callable, TypeVar

from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

logger = logging.getLogger(__name__)

F = TypeVar("F", bound=Callable[..., Any])

MAX_ATTEMPTS = 3
_RETRY_STATUSES = {408, 429}
_TRANSIENT_NAME_HINTS = ("Connection", "Timeout", "Timedout", "TimedOut", "Temporary")


class PermanentAPIError(Exception):
    """재시도해도 소용없는 오류 (인증 실패, 잘못된 요청, 처리 실패 상태 등)."""


class TransientAPIError(Exception):
    """잠시 뒤 다시 시도하면 될 수 있는 오류 (폴링 중 미완료, 일시적 서버 상태 등)."""


def status_of(exc: BaseException) -> int | None:
    """예외에서 HTTP 상태 코드를 꺼낸다. 못 찾으면 None."""
    for attr in ("status_code", "code", "status"):
        value = getattr(exc, attr, None)
        if isinstance(value, int) and 100 <= value < 600:
            return value
    for resp_attr in ("response", "resp"):
        resp = getattr(exc, resp_attr, None)
        if resp is None:
            continue
        for attr in ("status_code", "status"):
            value = getattr(resp, attr, None)
            if isinstance(value, int) and 100 <= value < 600:
                return value
            if isinstance(value, str) and value.isdigit():
                return int(value)
    return None


def is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, PermanentAPIError):
        return False
    if isinstance(exc, TransientAPIError):
        return True
    status = status_of(exc)
    if status is not None:
        return status in _RETRY_STATUSES or status >= 500
    if isinstance(exc, (ConnectionError, TimeoutError)):
        return True
    name = type(exc).__name__
    return any(hint in name for hint in _TRANSIENT_NAME_HINTS)


def api_retry(func: F) -> F:
    """외부 API를 부르는 함수에 붙이는 데코레이터."""
    return retry(  # type: ignore[return-value]
        retry=retry_if_exception(is_retryable),
        stop=stop_after_attempt(MAX_ATTEMPTS),
        wait=wait_exponential(multiplier=2, min=2, max=30),
        before_sleep=before_sleep_log(logger, logging.WARNING),
        reraise=True,
    )(func)


class HTTPStatusError(Exception):
    """requests 응답 오류. URL(토큰이 들어 있을 수 있음)은 메시지에 넣지 않는다."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(f"HTTP {status_code}: {detail}")
        self.status_code = status_code


def check_response(response: Any, redact: tuple[str, ...] = ()) -> Any:
    """requests.Response가 2xx가 아니면 HTTPStatusError를 던진다. 본문의 비밀 값은 가린다."""
    if 200 <= response.status_code < 300:
        return response
    detail = (response.text or "")[:500]
    for secret in redact:
        if secret:
            detail = detail.replace(secret, "***")
    raise HTTPStatusError(response.status_code, detail)
