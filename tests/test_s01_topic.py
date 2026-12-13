from __future__ import annotations

import random
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from pipeline.core.episode_io import create_episode_dir, load_episode, save_episode
from pipeline.schemas.episode import Episode
from pipeline.stages import s01_topic
from pipeline.stages.s01_topic import (
    TopicRow,
    banned_category,
    choose_topic,
    read_topics,
    recent_categories,
)

TODAY = date(2026, 12, 13)


def _row(slug: str, category: str, priority: int = 3, status: str = "todo") -> TopicRow:
    return TopicRow(slug, slug, "", category, priority, status)


def _past_episode(root: Path, day: date, slug: str, held: bool = False) -> None:
    episode_id = f"{day.strftime('%Y%m%d')}_{slug}"
    episode_dir = create_episode_dir(root, episode_id)
    save_episode(
        Episode(
            id=episode_id,
            topic_slug=slug,
            job_title=slug,
            company=None,
            created_at=datetime.now(timezone.utc),
            config_version="x",
            stages={},
            hold_reason="G1: test" if held else None,
        ),
        episode_dir,
    )


def test_choose_topic_only_picks_todo_and_respects_weights():
    topics = [
        _row("a", "warehouse", priority=1),
        _row("b", "retail", priority=1),
        _row("c", "retail", status="done"),
    ]
    rng = random.Random(0)
    picks = Counter(
        choose_topic(topics, {"warehouse": 9.0, "retail": 1.0}, None, rng).slug for _ in range(500)
    )
    assert "c" not in picks
    assert picks["a"] > picks["b"] * 4


def test_choose_topic_excludes_banned_category():
    topics = [_row("a", "warehouse", priority=5), _row("b", "retail", priority=1)]
    rng = random.Random(1)
    picks = {choose_topic(topics, {}, "warehouse", rng).slug for _ in range(50)}
    assert picks == {"b"}


def test_choose_topic_falls_back_when_only_banned_category_left():
    topics = [_row("a", "warehouse")]
    assert choose_topic(topics, {}, "warehouse", random.Random(0)).slug == "a"


def test_choose_topic_raises_without_todo():
    with pytest.raises(ValueError):
        choose_topic([_row("a", "retail", status="done")], {}, None, random.Random(0))


def test_banned_category_requires_two_consecutive_same_days():
    assert banned_category(["warehouse", "warehouse"]) == "warehouse"
    assert banned_category(["warehouse", "retail"]) is None
    assert banned_category(["warehouse", None]) is None
    assert banned_category([None, None]) is None


def test_recent_categories_ignores_held_episodes(tmp_path):
    topics = [_row("w1", "warehouse"), _row("w2", "warehouse"), _row("r1", "retail")]
    _past_episode(tmp_path, date(2026, 12, 12), "w1")
    _past_episode(tmp_path, date(2026, 12, 11), "r1", held=True)
    _past_episode(tmp_path, date(2026, 12, 11), "w2")
    assert recent_categories(tmp_path / "episodes", topics, TODAY) == ["warehouse", "warehouse"]


def test_run_blocks_third_consecutive_day_of_same_category(mock_settings):
    root = mock_settings.repo_root
    _past_episode(root, date(2026, 12, 12), "amazon-fc-associate")
    _past_episode(root, date(2026, 12, 11), "walmart-fc-associate")
    topics = {t.slug: t.category for t in read_topics(root / "data" / "topics.csv")}

    for seed in range(20):
        episode_dir = s01_topic.run(mock_settings, rng=random.Random(seed), today=TODAY)
        episode = load_episode(episode_dir)
        assert topics[episode.topic_slug] != "warehouse"


def test_run_with_forced_topic_creates_episode(mock_settings):
    episode_dir = s01_topic.run(mock_settings, topic="amazon-fc-associate", today=TODAY)
    episode = load_episode(episode_dir)
    assert episode.id == "20261213_amazon-fc-associate"
    assert episode.job_title == "Amazon Warehouse Associate"
    assert episode.company == "Amazon"
    assert episode.config_version == mock_settings.config_version
    assert episode.stages["s01_topic"].status == "done"
    for sub in ("research", "audio", "images", "renders", "thumbs", "logs"):
        assert (episode_dir / sub).is_dir()


def test_run_unknown_topic_raises(mock_settings):
    with pytest.raises(ValueError):
        s01_topic.run(mock_settings, topic="no-such-job", today=TODAY)


def test_run_marks_topic_in_progress_only_outside_mock(mock_settings):
    csv_path = mock_settings.repo_root / "data" / "topics.csv"

    s01_topic.run(mock_settings, topic="amazon-fc-associate", today=TODAY)
    assert {t.slug: t.status for t in read_topics(csv_path)}["amazon-fc-associate"] == "todo"

    mock_settings.mock_all = False
    s01_topic.run(mock_settings, topic="walmart-fc-associate", today=TODAY)
    statuses = {t.slug: t.status for t in read_topics(csv_path)}
    assert statuses["walmart-fc-associate"] == "in_progress"
    assert statuses["amazon-fc-associate"] == "todo"
    assert len(statuses) == 40
