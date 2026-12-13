from datetime import datetime, timezone
from pathlib import Path

import pytest

from pipeline.core.costs import log_cost
from pipeline.core.db import init_db
from pipeline.core.episode_io import create_episode_dir, load_episode
from pipeline.schemas.episode import Episode
from pipeline.stages.base import HoldError, run_stage


def make_episode(tmp_path: Path) -> tuple[Episode, Path]:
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
    return episode, episode_dir


@pytest.fixture()
def conn(tmp_path: Path):
    connection = init_db(tmp_path / "app.db")
    yield connection
    connection.close()


def test_run_stage_marks_done_and_sums_logged_cost(tmp_path, conn):
    episode, episode_dir = make_episode(tmp_path)
    pricing_path = tmp_path / "pricing.yaml"
    pricing_path.write_text("elevenlabs:\n  per_1k_chars_usd: 0.1\n", encoding="utf-8")

    def fn(ep: Episode, ep_dir: Path) -> None:
        log_cost(conn, pricing_path, ep.id, "s05_tts", "elevenlabs", None, "chars", 2000)

    episode = run_stage("s05_tts", episode, episode_dir, conn, fn)

    stage = episode.stages["s05_tts"]
    assert stage.status == "done"
    assert stage.cost_usd == pytest.approx(0.2)

    reloaded = load_episode(episode_dir)
    assert reloaded.stages["s05_tts"].status == "done"


def test_run_stage_marks_failed_on_exception_and_reraises(tmp_path, conn):
    episode, episode_dir = make_episode(tmp_path)

    def fn(ep: Episode, ep_dir: Path) -> None:
        raise ValueError("boom")

    with pytest.raises(ValueError):
        run_stage("s02_research", episode, episode_dir, conn, fn)

    assert episode.stages["s02_research"].status == "failed"
    assert "boom" in episode.stages["s02_research"].error


def test_run_stage_marks_held_on_hold_error(tmp_path, conn):
    episode, episode_dir = make_episode(tmp_path)

    def fn(ep: Episode, ep_dir: Path) -> None:
        raise HoldError("필수 카테고리 부족")

    episode = run_stage("s02_research", episode, episode_dir, conn, fn)

    stage = episode.stages["s02_research"]
    assert stage.status == "held"
    assert episode.hold_reason == "필수 카테고리 부족"


def test_run_stage_skips_when_already_done_without_force(tmp_path, conn):
    episode, episode_dir = make_episode(tmp_path)
    calls = []

    def fn(ep: Episode, ep_dir: Path) -> None:
        calls.append(1)

    episode = run_stage("s01_topic", episode, episode_dir, conn, fn)
    assert calls == [1]

    episode = run_stage("s01_topic", episode, episode_dir, conn, fn)
    assert calls == [1]


def test_run_stage_force_reruns_done_stage(tmp_path, conn):
    episode, episode_dir = make_episode(tmp_path)
    calls = []

    def fn(ep: Episode, ep_dir: Path) -> None:
        calls.append(1)

    episode = run_stage("s01_topic", episode, episode_dir, conn, fn)
    episode = run_stage("s01_topic", episode, episode_dir, conn, fn, force=True)
    assert calls == [1, 1]
