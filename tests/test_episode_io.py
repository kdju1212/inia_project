from datetime import date, datetime, timezone
from pathlib import Path

from pipeline.core.episode_io import (
    EPISODE_SUBDIRS,
    create_episode_dir,
    load_episode,
    make_episode_id,
    save_episode,
)
from pipeline.schemas.episode import Episode


def test_make_episode_id_format():
    episode_id = make_episode_id("amazon-fc-associate", created=date(2026, 12, 13))
    assert episode_id == "20261213_amazon-fc-associate"


def test_create_episode_dir_makes_all_subdirs(tmp_path: Path):
    episode_dir = create_episode_dir(tmp_path, "20261213_amazon-fc-associate")
    for sub in EPISODE_SUBDIRS:
        assert (episode_dir / sub).is_dir()


def test_save_and_load_round_trip(tmp_path: Path):
    episode_id = "20261213_amazon-fc-associate"
    episode_dir = create_episode_dir(tmp_path, episode_id)

    episode = Episode(
        id=episode_id,
        topic_slug="amazon-fc-associate",
        job_title="Amazon Warehouse Associate",
        company="Amazon",
        created_at=datetime.now(timezone.utc),
        config_version="abcd1234",
        stages={},
    )

    save_episode(episode, episode_dir)
    assert (episode_dir / "episode.json").exists()
    assert not (episode_dir / "episode.json.tmp").exists()

    loaded = load_episode(episode_dir)
    assert loaded.id == episode.id
    assert loaded.job_title == episode.job_title
    assert loaded.config_version == episode.config_version


def test_save_overwrites_existing_file_atomically(tmp_path: Path):
    episode_id = "20261213_amazon-fc-associate"
    episode_dir = create_episode_dir(tmp_path, episode_id)
    episode = Episode(
        id=episode_id,
        topic_slug="amazon-fc-associate",
        job_title="Amazon Warehouse Associate",
        company="Amazon",
        created_at=datetime.now(timezone.utc),
        config_version="abcd1234",
        stages={},
    )
    save_episode(episode, episode_dir)

    episode.title = "Updated Title"
    save_episode(episode, episode_dir)

    loaded = load_episode(episode_dir)
    assert loaded.title == "Updated Title"
