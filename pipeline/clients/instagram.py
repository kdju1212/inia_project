from __future__ import annotations

from typing import Protocol


class InstagramClient(Protocol):
    def publish_reel(self, public_url: str, caption: str) -> str: ...


# ---------------------------------------------------------------------------
# 실제 구현: Instagram Graph API (Reels 게시)
# ---------------------------------------------------------------------------

import logging  # noqa: E402
import os  # noqa: E402
import time  # noqa: E402
from typing import Any  # noqa: E402

from pipeline.clients._retry import PermanentAPIError, TransientAPIError, api_retry, check_response  # noqa: E402

logger = logging.getLogger(__name__)

# Facebook 로그인으로 발급한 토큰은 graph.facebook.com, Instagram 로그인 토큰은 graph.instagram.com을 쓴다.
DEFAULT_GRAPH_BASE_URL = "https://graph.facebook.com/v24.0"
POLL_SECONDS = 10
POLL_TIMEOUT_SECONDS = 15 * 60


class InstagramGraphClient:
    """InstagramClient의 실제 구현: 컨테이너 생성(REELS) → status_code FINISHED 폴링 → media_publish.
    토큰은 URL이 아니라 Authorization 헤더로 보낸다 (오류 메시지/로그에 남지 않게)."""

    def __init__(self, user_id: str, access_token: str, session: Any = None, base_url: str | None = None,
                 poll_seconds: float = POLL_SECONDS, poll_timeout: float = POLL_TIMEOUT_SECONDS):
        if session is None:
            import requests

            session = requests.Session()
        self._session = session
        self._token = access_token
        self.user_id = user_id
        self.base_url = (base_url or os.getenv("IG_GRAPH_BASE_URL") or DEFAULT_GRAPH_BASE_URL).rstrip("/")
        self.poll_seconds = poll_seconds
        self.poll_timeout = poll_timeout

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"}

    @api_retry
    def _post(self, path: str, data: dict) -> dict:
        response = self._session.post(f"{self.base_url}/{path}", data=data, headers=self._headers(), timeout=60)
        return check_response(response, redact=(self._token,)).json()

    @api_retry
    def _get(self, path: str, params: dict) -> dict:
        response = self._session.get(f"{self.base_url}/{path}", params=params, headers=self._headers(), timeout=60)
        return check_response(response, redact=(self._token,)).json()

    def publish_reel(self, public_url: str, caption: str) -> str:
        container = self._post(
            f"{self.user_id}/media",
            {"media_type": "REELS", "video_url": public_url, "caption": caption, "share_to_feed": "true"},
        )
        container_id = container["id"]
        self._wait_finished(container_id)
        published = self._post(f"{self.user_id}/media_publish", {"creation_id": container_id})
        logger.info("인스타그램 릴스 게시 완료: %s", published["id"])
        return published["id"]

    def _wait_finished(self, container_id: str) -> None:
        deadline = time.monotonic() + self.poll_timeout
        while True:
            status = self._get(container_id, {"fields": "status_code,status"})
            code = status.get("status_code")
            if code == "FINISHED":
                return
            if code in ("ERROR", "EXPIRED"):
                raise PermanentAPIError(f"인스타그램 컨테이너 처리 실패: {code} ({status.get('status')})")
            if time.monotonic() > deadline:
                raise TransientAPIError(f"인스타그램 컨테이너 처리 시간 초과 (마지막 상태 {code})")
            time.sleep(self.poll_seconds)

    def account_info(self) -> dict:
        return self._get(self.user_id, {"fields": "username,media_count"})


def _selftest() -> str:
    from pipeline.clients.selftest import require_env

    env = require_env("IG_USER_ID", "IG_ACCESS_TOKEN")
    info = InstagramGraphClient(env["IG_USER_ID"], env["IG_ACCESS_TOKEN"]).account_info()
    return f"계정 @{info.get('username')} (게시물 {info.get('media_count')}개) — 게시는 하지 않음"


if __name__ == "__main__":
    from pipeline.clients.selftest import selftest_main

    selftest_main("instagram", _selftest)
