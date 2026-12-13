"""성과 수집 (매일). SPEC 8 — analytics/collect.py.

업로드된 영상(episodes/*/episode.json의 uploads + 이미 DB에 있는 영상)을 모아
YouTube Analytics에서 누적 지표, 시청 지속 곡선, 유입 경로, 검색어를 받아 저장한다.

- metrics_daily의 한 행은 '수집일(date) 기준 누적값'이다. 같은 날 다시 돌리면 덮어쓴다.
- 공개(예정)일로부터 3일이 안 된 영상은 수집은 하되 judgeable=0 (개선 판단에서 제외).
- 아직 공개 전(예약)인 영상은 건너뛴다.
- 노출수/노출 클릭률은 API로 받을 수 없어 저장하지 않는다 (리포트에 '스튜디오에서 수동 확인').

    python -m pipeline.analytics.collect [--mock]
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

import typer

from pipeline.clients import get_client
from pipeline.core.db import init_db
from pipeline.core.episode_io import load_episode
from pipeline.core.settings import Settings, load_settings

logger = logging.getLogger(__name__)

JUDGEABLE_AFTER_DAYS = 3
METRIC_COLUMNS = (
    "views",
    "estimated_minutes_watched",
    "average_view_duration",
    "average_view_percentage",
    "subscribers_gained",
    "likes",
    "comments",
)


@dataclass(frozen=True)
class UploadedVideo:
    video_id: str
    episode_id: str | None
    config_version: str | None
    kind: str  # long / short
    publish_date: date


@dataclass
class CollectResult:
    collected: int = 0
    judgeable: int = 0
    skipped_unpublished: int = 0


def videos_from_episodes(episodes_root: Path) -> list[UploadedVideo]:
    videos: list[UploadedVideo] = []
    for path in sorted(episodes_root.glob("*/episode.json")):
        episode = load_episode(path.parent)
        for key, record in episode.uploads.items():
            if key.startswith("instagram_") or not record.get("video_id"):
                continue
            slot = record.get("slot_date")
            publish_date = date.fromisoformat(slot) if slot else episode.created_at.date()
            videos.append(UploadedVideo(
                video_id=record["video_id"],
                episode_id=episode.id,
                config_version=episode.config_version,
                kind="long" if key == "long" else "short",
                publish_date=publish_date,
            ))
    return videos


def videos_from_db(conn: sqlite3.Connection) -> list[UploadedVideo]:
    """에피소드 폴더를 지운 뒤에도 DB에 남은 영상은 계속 수집한다."""
    rows = conn.execute(
        "SELECT video_id, episode_id, config_version, kind, publish_date FROM metrics_daily "
        "WHERE publish_date IS NOT NULL GROUP BY video_id"
    ).fetchall()
    return [
        UploadedVideo(video_id, episode_id, config_version, kind or "long", date.fromisoformat(publish_date))
        for video_id, episode_id, config_version, kind, publish_date in rows
    ]


def find_uploaded_videos(settings: Settings, conn: sqlite3.Connection) -> list[UploadedVideo]:
    by_id: dict[str, UploadedVideo] = {v.video_id: v for v in videos_from_db(conn)}
    by_id.update({v.video_id: v for v in videos_from_episodes(settings.repo_root / "episodes")})
    return sorted(by_id.values(), key=lambda v: (v.publish_date, v.video_id))


def _save_daily(conn: sqlite3.Connection, video: UploadedVideo, metrics: dict, today: date) -> bool:
    judgeable = (today - video.publish_date).days >= JUDGEABLE_AFTER_DAYS
    conn.execute(
        "INSERT OR REPLACE INTO metrics_daily (ts, video_id, episode_id, config_version, date, "
        + ", ".join(METRIC_COLUMNS)
        + ", judgeable, kind, publish_date) VALUES ("
        + ", ".join("?" for _ in range(5 + len(METRIC_COLUMNS) + 3))
        + ")",
        (
            datetime.now(timezone.utc).isoformat(),
            video.video_id,
            video.episode_id,
            video.config_version,
            today.isoformat(),
            *(metrics.get(column) for column in METRIC_COLUMNS),
            int(judgeable),
            video.kind,
            video.publish_date.isoformat(),
        ),
    )
    return judgeable


def _replace_curves(conn: sqlite3.Connection, analytics: object, video: UploadedVideo) -> None:
    retention = analytics.retention(video.video_id)  # type: ignore[attr-defined]
    conn.execute("DELETE FROM metrics_retention WHERE video_id = ?", (video.video_id,))
    conn.executemany(
        "INSERT INTO metrics_retention (video_id, elapsed_video_time_ratio, audience_watch_ratio) VALUES (?, ?, ?)",
        [(video.video_id, p["elapsed_video_time_ratio"], p["audience_watch_ratio"]) for p in retention],
    )

    traffic = analytics.traffic(video.video_id)  # type: ignore[attr-defined]
    rows = [(video.video_id, t["traffic_source_type"], None, t["views"]) for t in traffic]
    if video.kind == "long":
        # 롱폼의 검색 유입 검색어. 쇼츠 → 롱폼 유입은 롱폼의 SHORTS/관련 동영상 유입으로 추정한다.
        rows += [(video.video_id, "YT_SEARCH", s["term"], s["views"])
                 for s in analytics.search_terms(video.video_id)]  # type: ignore[attr-defined]
    conn.execute("DELETE FROM metrics_traffic WHERE video_id = ?", (video.video_id,))
    conn.executemany(
        "INSERT INTO metrics_traffic (video_id, traffic_source_type, traffic_source_detail, views) VALUES (?, ?, ?, ?)",
        rows,
    )


def collect(settings: Settings, analytics: object | None = None, today: date | None = None) -> CollectResult:
    today = today or date.today()
    analytics = analytics or get_client("analytics", settings)
    conn = init_db(settings.db_path)
    result = CollectResult()
    try:
        videos = find_uploaded_videos(settings, conn)
        published = [v for v in videos if v.publish_date <= today]
        result.skipped_unpublished = len(videos) - len(published)
        if not published:
            logger.info("수집할 공개 영상이 없습니다 (예약 대기 %d개).", result.skipped_unpublished)
            return result

        start = min(v.publish_date for v in published)
        metrics = analytics.video_metrics([v.video_id for v in published], start, today)  # type: ignore[attr-defined]
        for video in published:
            result.judgeable += int(_save_daily(conn, video, metrics.get(video.video_id, {}), today))
            _replace_curves(conn, analytics, video)
            result.collected += 1
        conn.commit()
    finally:
        conn.close()
    logger.info("성과 수집 완료: %d개 (판단 가능 %d개, 공개 전 %d개)",
                result.collected, result.judgeable, result.skipped_unpublished)
    return result


app = typer.Typer(add_completion=False, help="업로드된 영상의 성과 지표를 수집한다.")


@app.command()
def main(mock: bool = typer.Option(False, "--mock", help="Analytics를 목으로 대체")) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    settings = load_settings()
    if mock:
        settings.mock_all = True
    collect(settings)


if __name__ == "__main__":
    app()
