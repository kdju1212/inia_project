from __future__ import annotations

import logging
import sqlite3
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from pipeline.core.episode_io import load_episode
from pipeline.core.schedule import (
    EASTERN,
    decide_privacy,
    eastern_to_utc,
    first_publish_day,
    parse_hhmm,
    to_iso_z,
)
from pipeline.core.settings import Settings
from pipeline.core.topics import read_topics, topics_path, write_topics
from pipeline.schemas.episode import Episode
from pipeline.stages.base import Clients, HoldError, cost_recorder, execute_stage, resolve_client
from pipeline.stages.cli import stage_app

STAGE = "s09_upload"
LONG_URL_PLACEHOLDER = "{LONG_URL}"
SHORT_TITLE_MAX = 100
MAX_DAYS_AHEAD = 30

logger = logging.getLogger(__name__)


def youtube_url(video_id: str) -> str:
    return f"https://youtu.be/{video_id}"


def short_title(hook: str, max_chars: int) -> str:
    title = f"{hook.strip()} #shorts"
    if len(title) <= max_chars:
        return title
    words = hook.split()
    while words and len(" ".join(words)) + 1 > max_chars:
        words.pop()
    return " ".join(words) + "…"


def short_description(caption: str, long_url: str) -> str:
    """설명란 첫 줄은 롱폼 링크, 캡션의 {LONG_URL}은 실제 링크로 바꾼다."""
    return f"Full first-day guide: {long_url}\n\n{caption.replace(LONG_URL_PLACEHOLDER, long_url)}"


def existing_slot_counts(episodes_root: Path, exclude_id: str) -> Counter[tuple[str, str]]:
    """다른 에피소드들이 이미 잡아둔 (동부 날짜, long|short) 업로드 수."""
    counts: Counter[tuple[str, str]] = Counter()
    for path in episodes_root.glob("*/episode.json"):
        if path.parent.name == exclude_id:
            continue
        for key, record in load_episode(path.parent).uploads.items():
            if key.startswith("instagram") or not record.get("slot_date"):
                continue
            counts[(record["slot_date"], "long" if key == "long" else "short")] += 1
    return counts


def next_free_day(start: date, kind: str, counts: Counter[tuple[str, str]], limit: int) -> date:
    day = start
    for _ in range(MAX_DAYS_AHEAD):
        if counts[(day.isoformat(), kind)] < limit:
            return day
        day += timedelta(days=1)
    raise HoldError(f"앞으로 {MAX_DAYS_AHEAD}일 안에 {kind} 업로드 자리가 없음 (uploads_per_day_max)")


def run(
    episode_dir: Path,
    settings: Settings,
    *,
    force: bool = False,
    clients: Clients | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> Episode:
    youtube = resolve_client("youtube", settings, clients)
    upload_cfg = settings.config.get("upload", {})
    limits = settings.rules.get("uploads_per_day_max", {})
    max_chars = int(settings.rules.get("title_max_chars", 70))

    def work(episode: Episode, ep_dir: Path, conn: sqlite3.Connection) -> None:
        if episode.profile is not None:
            # 지금 연결된 유튜브 채널은 영어 채널 하나뿐이라, 다른 언어/형식 영상은 올리지 않는다.
            logger.info("%s 형식은 업로드할 채널이 설정되지 않아 업로드를 건너뜁니다.", episode.profile)
            return
        if not episode.title or not episode.thumbnail_path:
            raise ValueError("제목/썸네일이 없습니다. s08_thumbnail을 먼저 실행하세요.")
        long_path = ep_dir / "renders" / "long.mp4"
        if not long_path.exists():
            raise ValueError("renders/long.mp4가 없습니다. s07_render를 먼저 실행하세요.")

        privacy = decide_privacy(settings.config, settings.rules)
        scheduled = privacy == "public"
        current = now()
        at = parse_hhmm(str(upload_cfg.get("long_publish_time_et", "18:00")))
        counts = existing_slot_counts(settings.repo_root / "episodes", episode.id)
        today_et = current.astimezone(EASTERN).date()
        logger.info("업로드 공개 설정: %s", "예약 공개" if scheduled else "비공개")

        def slot(kind: str, earliest: date) -> date:
            limit = int(limits.get("long" if kind == "long" else "shorts", 1 if kind == "long" else 3))
            if not scheduled:
                # 비공개 업로드는 지금 올라가므로 날짜를 미룰 수 없다: 한도를 넘으면 보류.
                if counts[(today_et.isoformat(), kind)] >= limit:
                    raise HoldError(f"오늘 {kind} 업로드 한도({limit}) 초과")
                return today_et
            return next_free_day(earliest, kind, counts, limit)

        # 롱폼
        long_day = slot("long", first_publish_day(current, at))
        long_publish = eastern_to_utc(long_day, at) if scheduled else None
        video_id = youtube.upload_video(
            long_path, episode.title, episode.description or "", episode.tags,
            privacy="private", publish_at=long_publish, made_for_kids=False,
        )
        youtube.set_thumbnail(video_id, ep_dir / episode.thumbnail_path)
        counts[(long_day.isoformat(), "long")] += 1
        long_url = youtube_url(video_id)
        episode.uploads["long"] = {
            "video_id": video_id, "url": long_url, "privacy": privacy, "slot_date": long_day.isoformat(),
            "publish_at": to_iso_z(long_publish) if long_publish else None,
        }
        logger.info("롱폼 업로드: %s (%s)", long_url, episode.uploads["long"]["publish_at"] or "비공개")

        # 쇼츠: 롱폼 다음 날부터 하루 간격
        earliest = long_day + timedelta(days=1)
        for short in episode.shorts:
            if not short.render_path:
                logger.warning("렌더되지 않은 숏폼 건너뜀: %s", short.id)
                continue
            day = slot("short", earliest)
            publish = eastern_to_utc(day, at) if scheduled else None
            description = short_description(short.caption, long_url)
            short_id = youtube.upload_video(
                ep_dir / short.render_path, short_title(short.hook, min(max_chars, SHORT_TITLE_MAX)),
                description, episode.tags, privacy="private", publish_at=publish, made_for_kids=False,
            )
            counts[(day.isoformat(), "short")] += 1
            short.caption = short.caption.replace(LONG_URL_PLACEHOLDER, long_url)
            short.publish_at = publish
            episode.uploads[short.id] = {
                "video_id": short_id, "url": youtube_url(short_id), "privacy": privacy,
                "slot_date": day.isoformat(), "publish_at": to_iso_z(publish) if publish else None,
            }
            earliest = day + timedelta(days=1)

        upload_instagram(episode, ep_dir, conn, privacy)

        if not settings.mock_all:
            rows = read_topics(topics_path(settings))
            for row in rows:
                if row.slug == episode.topic_slug:
                    row.status = "done"
            write_topics(topics_path(settings), rows)

    def upload_instagram(episode: Episode, ep_dir: Path, conn: sqlite3.Connection, privacy: str) -> None:
        configured = settings.mock_all or not (settings.is_mock("instagram") or settings.is_mock("storage"))
        if not configured:
            logger.info("인스타그램 또는 저장소 설정이 없어 릴스 업로드 건너뜀")
            return
        if privacy != "public":
            logger.info("비공개 업로드 모드라 인스타그램 릴스(항상 공개 게시)는 건너뜀")
            return
        storage = resolve_client("storage", settings, clients)
        instagram = resolve_client("instagram", settings, clients)
        storage_costs = cost_recorder(conn, settings, episode, STAGE, "storage")
        storage.cleanup()  # 7일 지난 공개 영상 파일 정리 (인스타그램이 이미 가져간 뒤라 필요 없음)
        for short in episode.shorts:
            if not short.render_path:
                continue
            path = ep_dir / short.render_path
            public_url = storage.upload_public(path)
            storage_costs.record("storage", None, "gb_months", path.stat().st_size / 1e9 * 7 / 30)
            media_id = instagram.publish_reel(public_url, short.caption)
            episode.uploads[f"instagram_{short.id}"] = {"media_id": media_id, "video_url": public_url}

    return execute_stage(STAGE, episode_dir, settings, work, force=force)


app = stage_app(STAGE, run)

if __name__ == "__main__":
    app()
