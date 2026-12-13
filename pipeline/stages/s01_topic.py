from __future__ import annotations

import csv
import logging
import random
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

import typer

from pipeline.core.db import init_db
from pipeline.core.episode_io import (
    create_episode_dir,
    episode_json_path,
    load_episode,
    make_episode_id,
)
from pipeline.core.settings import Settings
from pipeline.schemas.episode import Episode
from pipeline.stages.base import run_stage
from pipeline.stages.cli import load_cli_settings

STAGE = "s01_topic"
MAX_CONSECUTIVE_DAYS = 2  # 같은 카테고리는 최대 2일 연속까지만 (3일 연속 금지)
TOPIC_FIELDS = ("slug", "job_title", "company", "category", "priority", "status")

logger = logging.getLogger(__name__)


@dataclass
class TopicRow:
    slug: str
    job_title: str
    company: str
    category: str
    priority: int
    status: str


def topics_path(settings: Settings) -> Path:
    return settings.repo_root / "data" / "topics.csv"


def read_topics(path: Path) -> list[TopicRow]:
    with path.open(encoding="utf-8", newline="") as f:
        return [
            TopicRow(
                slug=row["slug"],
                job_title=row["job_title"],
                company=row["company"],
                category=row["category"],
                priority=int(row["priority"] or 0),
                status=row["status"],
            )
            for row in csv.DictReader(f)
        ]


def write_topics(path: Path, rows: list[TopicRow]) -> None:
    tmp = path.with_suffix(".csv.tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=TOPIC_FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: getattr(row, field) for field in TOPIC_FIELDS})
    tmp.replace(path)


def recent_categories(
    episodes_root: Path, topics: list[TopicRow], today: date
) -> list[str | None]:
    """어제부터 거꾸로 MAX_CONSECUTIVE_DAYS일 동안, 날마다 실제로 진행된(보류되지 않은)
    에피소드의 카테고리를 돌려준다. 그날 에피소드가 없으면 None."""
    category_by_slug = {t.slug: t.category for t in topics}
    result: list[str | None] = []
    for days_ago in range(1, MAX_CONSECUTIVE_DAYS + 1):
        prefix = (today - timedelta(days=days_ago)).strftime("%Y%m%d")
        category: str | None = None
        for path in sorted(episodes_root.glob(f"{prefix}_*/episode.json")):
            episode = load_episode(path.parent)
            if episode.hold_reason is None:
                category = category_by_slug.get(episode.topic_slug)
        result.append(category)
    return result


def banned_category(recent: list[str | None]) -> str | None:
    if len(recent) >= MAX_CONSECUTIVE_DAYS and recent[0] is not None and len(set(recent)) == 1:
        return recent[0]
    return None


def choose_topic(
    topics: list[TopicRow],
    category_weights: dict[str, float],
    banned: str | None,
    rng: random.Random,
) -> TopicRow:
    """status=todo 중 (카테고리 가중치 × priority)로 가중 랜덤 선택. banned 카테고리는 제외."""
    candidates = [t for t in topics if t.status == "todo"]
    if not candidates:
        raise ValueError("topics.csv에 status=todo인 주제가 없습니다.")

    allowed = [t for t in candidates if t.category != banned]
    if not allowed:
        logger.warning("남은 todo 주제가 모두 '%s' 카테고리라 연속 금지 규칙을 적용하지 못함", banned)
        allowed = candidates

    weights = [float(category_weights.get(t.category, 1.0)) * t.priority for t in allowed]
    if sum(weights) <= 0:
        raise ValueError("선택 가능한 주제의 가중치 합이 0입니다 (category_weights/priority 확인).")
    return rng.choices(allowed, weights=weights, k=1)[0]


def run(
    settings: Settings,
    *,
    topic: str | None = None,
    force: bool = False,
    rng: random.Random | None = None,
    today: date | None = None,
) -> Path:
    """주제를 골라 에피소드 폴더와 episode.json을 만들고 그 폴더 경로를 돌려준다."""
    today = today or date.today()
    path = topics_path(settings)
    topics = read_topics(path)

    if topic:
        matches = [t for t in topics if t.slug == topic]
        if not matches:
            raise ValueError(f"topics.csv에 없는 주제: {topic}")
        chosen = matches[0]
        if chosen.status != "todo":
            logger.warning("강제 지정한 주제의 상태가 todo가 아님: %s (%s)", chosen.slug, chosen.status)
    else:
        recent = recent_categories(settings.repo_root / "episodes", topics, today)
        chosen = choose_topic(
            topics,
            settings.config.get("topics", {}).get("category_weights", {}),
            banned_category(recent),
            rng or random.Random(),
        )

    episode_id = make_episode_id(chosen.slug, today)
    episode_dir = create_episode_dir(settings.repo_root, episode_id)
    if episode_json_path(episode_dir).exists():
        episode = load_episode(episode_dir)
    else:
        episode = Episode(
            id=episode_id,
            topic_slug=chosen.slug,
            job_title=chosen.job_title,
            company=chosen.company or None,
            created_at=datetime.now().astimezone(),
            config_version=settings.config_version,
            stages={},
        )

    def mark_in_progress(ep: Episode, ep_dir: Path) -> None:
        if settings.mock_all:
            # 목 실행이 커밋된 topics.csv를 바꾸지 않도록 상태 기록은 건너뛴다.
            logger.info("목 모드: topics.csv 상태 갱신 생략 (%s)", ep.topic_slug)
            return
        rows = read_topics(path)
        for row in rows:
            if row.slug == ep.topic_slug:
                row.status = "in_progress"
        write_topics(path, rows)

    conn = init_db(settings.db_path)
    try:
        run_stage(STAGE, episode, episode_dir, conn, mark_in_progress, force=force)
    finally:
        conn.close()
    return episode_dir


app = typer.Typer(add_completion=False, help="s01_topic: 오늘 주제를 골라 에피소드를 만든다.")


@app.command()
def main(
    topic: str | None = typer.Option(None, "--topic", help="주제 slug 강제 지정"),
    force: bool = typer.Option(False, "--force"),
    mock: bool = typer.Option(False, "--mock"),
) -> None:
    logging.basicConfig(level=logging.INFO)
    episode_dir = run(load_cli_settings(mock), topic=topic, force=force)
    logger.info("에피소드 폴더: %s", episode_dir)


if __name__ == "__main__":
    app()
