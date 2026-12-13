from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Protocol


class YouTubeClient(Protocol):
    def upload_video(
        self,
        path: Path,
        title: str,
        description: str,
        tags: list[str],
        privacy: str,
        publish_at: datetime | None,
        made_for_kids: bool = False,
    ) -> str: ...

    def set_thumbnail(self, video_id: str, path: Path) -> None: ...


# ---------------------------------------------------------------------------
# 실제 구현: YouTube Data API v3
# ---------------------------------------------------------------------------

import logging  # noqa: E402
from datetime import timezone  # noqa: E402
from typing import Any  # noqa: E402

from pipeline.clients._retry import PermanentAPIError, api_retry  # noqa: E402

logger = logging.getLogger(__name__)

CATEGORY_HOWTO_STYLE = "26"
UPLOAD_CHUNK_BYTES = 8 * 1024 * 1024
MAX_TITLE_CHARS = 100
MAX_DESCRIPTION_BYTES = 5000


def video_body(title: str, description: str, tags: list[str], privacy: str,
               publish_at: datetime | None, made_for_kids: bool) -> dict:
    """videos.insert 요청 본문. 예약 공개(publishAt)는 privacyStatus가 private일 때만 유효하다."""
    status: dict[str, Any] = {"privacyStatus": privacy, "selfDeclaredMadeForKids": made_for_kids}
    if publish_at is not None:
        status["privacyStatus"] = "private"
        status["publishAt"] = publish_at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    # 태그 전체 길이 제한(약 500자)을 넘지 않게 앞에서부터 담는다
    kept: list[str] = []
    total = 0
    for tag in tags:
        cost = len(tag) + (2 if " " in tag else 0) + 1
        if total + cost > 480:
            break
        kept.append(tag)
        total += cost
    return {
        "snippet": {
            "title": title[:MAX_TITLE_CHARS],
            "description": description.encode("utf-8")[:MAX_DESCRIPTION_BYTES].decode("utf-8", "ignore"),
            "tags": kept,
            "categoryId": CATEGORY_HOWTO_STYLE,
            "defaultLanguage": "en",
            "defaultAudioLanguage": "en",
        },
        "status": status,
    }


class YouTubeDataClient:
    """YouTubeClient의 실제 구현. resumable 업로드 + 예약 공개 + 썸네일."""

    def __init__(self, service: Any = None, interactive_auth: bool = False):
        if service is None:
            from pipeline.clients.google_auth import build_service

            service = build_service("youtube", "v3", interactive=interactive_auth)
        self._yt = service

    @api_retry
    def _next_chunk(self, request: Any) -> Any:
        return request.next_chunk()

    def upload_video(
        self,
        path: Path,
        title: str,
        description: str,
        tags: list[str],
        privacy: str,
        publish_at: datetime | None,
        made_for_kids: bool = False,
    ) -> str:
        from googleapiclient.http import MediaFileUpload

        media = MediaFileUpload(str(path), mimetype="video/mp4", chunksize=UPLOAD_CHUNK_BYTES, resumable=True)
        request = self._yt.videos().insert(
            part="snippet,status",
            body=video_body(title, description, tags, privacy, publish_at, made_for_kids),
            media_body=media,
            notifySubscribers=publish_at is None and privacy == "public",
        )
        response = None
        while response is None:
            status, response = self._next_chunk(request)
            if status is not None:
                logger.info("업로드 진행 %s: %d%%", path.name, int(status.progress() * 100))
        video_id = response.get("id")
        if not video_id:
            raise PermanentAPIError(f"업로드 응답에 video id가 없습니다: {response}")
        logger.info("업로드 완료 %s -> %s (%s)", path.name, video_id, response.get("status", {}).get("privacyStatus"))
        return video_id

    @api_retry
    def set_thumbnail(self, video_id: str, path: Path) -> None:
        from googleapiclient.http import MediaFileUpload

        media = MediaFileUpload(str(path), mimetype="image/jpeg")
        self._yt.thumbnails().set(videoId=video_id, media_body=media).execute()

    @api_retry
    def channel_info(self) -> dict:
        response = self._yt.channels().list(part="snippet,statistics", mine=True).execute()
        items = response.get("items") or []
        if not items:
            raise PermanentAPIError("인증한 계정에 YouTube 채널이 없습니다.")
        return items[0]


def _selftest() -> str:
    from pipeline.clients.selftest import require_env

    require_env("YOUTUBE_CLIENT_SECRET_PATH")
    client = YouTubeDataClient(interactive_auth=True)  # 최초 1회 브라우저 인증
    channel = client.channel_info()
    stats = channel.get("statistics", {})
    return f"채널 '{channel['snippet']['title']}' (구독자 {stats.get('subscriberCount', '?')}, 영상 {stats.get('videoCount', '?')})"


if __name__ == "__main__":
    from pipeline.clients.selftest import selftest_main

    selftest_main("youtube", _selftest)
