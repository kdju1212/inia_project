"""서비스가 직접 알려 주는 남은 사용량 조회 (무료, 웹 사용량 표에 쓴다).

- ElevenLabs: GET /v1/user/subscription (키에 user_read 권한이 있어야 한다)
- Tavily: GET /usage
조회에 실패하면 그 서비스는 건너뛰고, 웹 페이지는 파이프라인 기록으로 추정한 값을 보여 준다.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping

from pipeline.clients._retry import check_response

logger = logging.getLogger(__name__)

ELEVENLABS_SUBSCRIPTION_URL = "https://api.elevenlabs.io/v1/user/subscription"
TAVILY_USAGE_URL = "https://api.tavily.com/usage"


@dataclass
class LiveQuota:
    service: str  # free_tiers의 키와 같은 이름 (elevenlabs, tavily)
    used: float
    limit: float
    unit: str
    resets_at: str | None = None  # ISO 날짜

    @property
    def remaining(self) -> float:
        return max(self.limit - self.used, 0.0)


def _session(session: Any) -> Any:
    if session is not None:
        return session
    import requests

    return requests.Session()


def elevenlabs_quota(api_key: str, session: Any = None) -> LiveQuota:
    response = _session(session).get(ELEVENLABS_SUBSCRIPTION_URL, headers={"xi-api-key": api_key}, timeout=30)
    data = check_response(response, redact=(api_key,)).json()
    reset = data.get("next_character_count_reset_unix")
    resets_at = datetime.fromtimestamp(int(reset), tz=timezone.utc).date().isoformat() if reset else None
    return LiveQuota("elevenlabs", float(data["character_count"]), float(data["character_limit"]), "chars", resets_at)


def tavily_quota(api_key: str, session: Any = None) -> LiveQuota:
    response = _session(session).get(TAVILY_USAGE_URL, headers={"Authorization": f"Bearer {api_key}"}, timeout=30)
    data = check_response(response, redact=(api_key,)).json()
    key = data.get("key") or {}
    account = data.get("account") or {}
    if key.get("limit") is not None:
        used, limit = key.get("usage") or 0, key["limit"]
    else:
        used, limit = account.get("plan_usage") or 0, account.get("plan_limit")
    if limit is None:
        raise ValueError("Tavily 사용량 응답에 한도가 없습니다.")
    return LiveQuota("tavily", float(used), float(limit), "credits")


def fetch_live_quotas(env: Mapping[str, str], session: Any = None) -> list[LiveQuota]:
    """키가 있는 서비스만 조회한다. 목 모드(MOCK=1)면 아무것도 부르지 않는다."""
    if env.get("MOCK") == "1":
        return []
    checks = [("ELEVENLABS_API_KEY", elevenlabs_quota), ("TAVILY_API_KEY", tavily_quota)]
    out: list[LiveQuota] = []
    for env_key, fetch in checks:
        api_key = env.get(env_key)
        if not api_key:
            continue
        try:
            out.append(fetch(api_key, session))
        except Exception as exc:  # noqa: BLE001 - 사용량 표시는 부가 기능이라 실패해도 페이지는 만든다
            logger.warning("%s 남은 사용량 조회 실패, 추정값으로 표시: %s", env_key, str(exc)[:200])
    return out
