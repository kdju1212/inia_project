from __future__ import annotations

from datetime import date
from typing import Protocol


class AnalyticsClient(Protocol):
    def video_metrics(self, video_ids: list[str], start: date, end: date) -> dict[str, dict]: ...

    def retention(self, video_id: str) -> list[dict]: ...

    def traffic(self, video_id: str) -> list[dict]: ...

    def search_terms(self, video_id: str) -> list[dict]:
        """유튜브 검색(YT_SEARCH) 유입 검색어별 조회수: [{"term": str, "views": int}]"""
        ...


# ---------------------------------------------------------------------------
# 실제 구현: YouTube Analytics API v2 (reports.query)
# ---------------------------------------------------------------------------

import logging  # noqa: E402
import re  # noqa: E402
from datetime import timedelta  # noqa: E402
from typing import Any  # noqa: E402

from pipeline.clients._retry import api_retry  # noqa: E402

logger = logging.getLogger(__name__)

# API 지표 이름 -> metrics_daily 컬럼 이름
VIDEO_METRICS = {
    "views": "views",
    "estimatedMinutesWatched": "estimated_minutes_watched",
    "averageViewDuration": "average_view_duration",
    "averageViewPercentage": "average_view_percentage",
    "subscribersGained": "subscribers_gained",
    "likes": "likes",
    "comments": "comments",
}
# 노출수/노출 클릭률은 YouTube Analytics API(reports.query)의 지표 목록에 없다
# (YouTube Studio 화면에서만 볼 수 있음). 그래서 항상 None으로 채운다.
UNAVAILABLE_METRICS = ("impressions", "impressions_ctr")
FILTER_BATCH = 200
RETENTION_LOOKBACK_DAYS = 400


def _snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def rows_as_dicts(response: dict) -> list[dict]:
    headers = [_snake(h["name"]) for h in response.get("columnHeaders", [])]
    return [dict(zip(headers, row)) for row in response.get("rows") or []]


class YouTubeAnalyticsClient:
    """AnalyticsClient의 실제 구현."""

    def __init__(self, service: Any = None):
        if service is None:
            from pipeline.clients.google_auth import build_service

            service = build_service("youtubeAnalytics", "v2")
        self._yta = service

    @api_retry
    def _query(self, **params: Any) -> dict:
        return self._yta.reports().query(ids="channel==MINE", **params).execute()

    def video_metrics(self, video_ids: list[str], start: date, end: date) -> dict[str, dict]:
        result: dict[str, dict] = {}
        for i in range(0, len(video_ids), FILTER_BATCH):
            batch = video_ids[i:i + FILTER_BATCH]
            response = self._query(
                startDate=start.isoformat(),
                endDate=end.isoformat(),
                metrics=",".join(VIDEO_METRICS),
                dimensions="video",
                filters="video==" + ",".join(batch),
                maxResults=len(batch),
            )
            for row in rows_as_dicts(response):
                video_id = row.pop("video")
                metrics = {VIDEO_METRICS_SNAKE[key]: value for key, value in row.items() if key in VIDEO_METRICS_SNAKE}
                metrics.update({name: None for name in UNAVAILABLE_METRICS})
                result[video_id] = metrics
        # 기간 안에 데이터가 없는 영상은 0이 아니라 '데이터 없음'으로 남긴다
        for video_id in video_ids:
            result.setdefault(video_id, {**{col: None for col in VIDEO_METRICS.values()},
                                         **{name: None for name in UNAVAILABLE_METRICS}})
        return result

    def retention(self, video_id: str) -> list[dict]:
        end = date.today()
        response = self._query(
            startDate=(end - timedelta(days=RETENTION_LOOKBACK_DAYS)).isoformat(),
            endDate=end.isoformat(),
            metrics="audienceWatchRatio",
            dimensions="elapsedVideoTimeRatio",
            filters=f"video=={video_id}",
        )
        return [
            {"elapsed_video_time_ratio": row["elapsed_video_time_ratio"], "audience_watch_ratio": row["audience_watch_ratio"]}
            for row in rows_as_dicts(response)
        ]

    def traffic(self, video_id: str) -> list[dict]:
        end = date.today()
        response = self._query(
            startDate=(end - timedelta(days=RETENTION_LOOKBACK_DAYS)).isoformat(),
            endDate=end.isoformat(),
            metrics="views",
            dimensions="insightTrafficSourceType",
            filters=f"video=={video_id}",
            sort="-views",
        )
        return [
            {"traffic_source_type": row["insight_traffic_source_type"], "views": row["views"]}
            for row in rows_as_dicts(response)
        ]


    def search_terms(self, video_id: str) -> list[dict]:
        end = date.today()
        response = self._query(
            startDate=(end - timedelta(days=RETENTION_LOOKBACK_DAYS)).isoformat(),
            endDate=end.isoformat(),
            metrics="views",
            dimensions="insightTrafficSourceDetail",
            filters=f"video=={video_id};insightTrafficSourceType==YT_SEARCH",
            sort="-views",
            maxResults=25,
        )
        return [{"term": row["insight_traffic_source_detail"], "views": row["views"]} for row in rows_as_dicts(response)]


VIDEO_METRICS_SNAKE = {_snake(api): column for api, column in VIDEO_METRICS.items()}


def _selftest() -> str:
    from pipeline.clients.selftest import require_env

    require_env("YOUTUBE_CLIENT_SECRET_PATH")
    client = YouTubeAnalyticsClient()
    end = date.today()
    response = client._query(startDate=(end - timedelta(days=28)).isoformat(), endDate=end.isoformat(), metrics="views")
    rows = response.get("rows") or [[0]]
    return f"최근 28일 채널 조회수 {rows[0][0]}"


if __name__ == "__main__":
    from pipeline.clients.selftest import selftest_main

    selftest_main("analytics", _selftest)
