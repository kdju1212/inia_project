from datetime import datetime, timezone
from pathlib import Path

import pytest

from pipeline.schemas.episode import Chapter, Episode, Sentence, ShortClip
from pipeline.stages.render_helpers import (
    build_landscape_props,
    build_shorts_props,
    episode_relative_to_repo,
)


def make_sentence(id_, text, start, end, image_path="images/placeholder.png", emphasis=None):
    return Sentence(
        id=id_, text=text, fact_ids=[], image_prompt="placeholder",
        emphasis=emphasis, short_candidate=None,
        start=start, end=end, image_path=image_path,
    )


def make_episode() -> Episode:
    chapter1 = Chapter(
        id="c01",
        title="Intro",
        sentences=[
            make_sentence("c01_s01", "Hello.", 0.0, 1.0),
            make_sentence("c01_s02", "World.", 1.0, 2.0, emphasis="world"),
        ],
        audio_path="audio/c01.mp3",
    )
    chapter2 = Chapter(
        id="c02",
        title="Next",
        sentences=[
            make_sentence("c02_s01", "More text here.", 2.0, 4.0),
        ],
        audio_path="audio/c02.mp3",
    )
    return Episode(
        id="20261213_amazon-fc-associate",
        topic_slug="amazon-fc-associate",
        job_title="Amazon Warehouse Associate",
        company="Amazon",
        created_at=datetime.now(timezone.utc),
        config_version="abcd1234",
        chapters=[chapter1, chapter2],
        stages={},
    )


def test_episode_relative_to_repo_prefixes_episode_path():
    episode = make_episode()
    assert episode_relative_to_repo(episode, "images/c01_s01.png") == (
        "episodes/20261213_amazon-fc-associate/images/c01_s01.png"
    )


def test_build_landscape_props_flattens_sentences_and_chapters(tmp_path: Path):
    episode = make_episode()
    props = build_landscape_props(episode, tmp_path)

    assert [s["id"] for s in props["sentences"]] == ["c01_s01", "c01_s02", "c02_s01"]
    assert props["sentences"][1]["emphasis"] == "world"
    assert props["chapters"] == [
        {"id": "c01", "title": "Intro", "start": 0.0},
        {"id": "c02", "title": "Next", "start": 2.0},
    ]
    assert props["audioTracks"] == [
        {"path": "episodes/20261213_amazon-fc-associate/audio/c01.mp3", "offset": 0.0},
        {"path": "episodes/20261213_amazon-fc-associate/audio/c02.mp3", "offset": 2.0},
    ]
    assert props["hook"] is None
    assert props["bgmPath"] is None  # data/assets/bgm가 없는 tmp_path
    assert props["watermarkPath"] is None
    assert props["fps"] == 30


def test_build_landscape_props_raises_when_timing_missing(tmp_path: Path):
    episode = make_episode()
    episode.chapters[0].sentences[0].start = None

    with pytest.raises(ValueError):
        build_landscape_props(episode, tmp_path)


def test_build_landscape_props_finds_bgm_when_present(tmp_path: Path):
    episode = make_episode()
    bgm_dir = tmp_path / "data" / "assets" / "bgm"
    bgm_dir.mkdir(parents=True)
    (bgm_dir / "track1.mp3").write_bytes(b"fake")

    props = build_landscape_props(episode, tmp_path)
    assert props["bgmPath"] == "data/assets/bgm/track1.mp3"


def test_build_shorts_props_rebases_timing_to_zero(tmp_path: Path):
    episode = make_episode()
    short = ShortClip(
        id="short_1", type="tip", hook="Here's a quick tip.",
        sentence_ids=["c02_s01"], caption="caption {LONG_URL}",
    )

    props = build_shorts_props(
        short, episode, tmp_path,
        hook_audio_relpath="episodes/20261213_amazon-fc-associate/audio/short_1_hook.mp3",
        hook_duration=1.5,
    )

    assert props["sentences"] == [{
        "id": "c02_s01",
        "text": "More text here.",
        "start": 0.0,
        "end": 2.0,
        "imagePath": "episodes/20261213_amazon-fc-associate/images/placeholder.png",
        "emphasis": None,
    }]
    assert props["chapters"] == []
    assert props["hook"] == {
        "text": "Here's a quick tip.",
        "audioPath": "episodes/20261213_amazon-fc-associate/audio/short_1_hook.mp3",
        "duration": 1.5,
    }


def test_build_shorts_props_raises_for_unknown_sentence_id(tmp_path: Path):
    episode = make_episode()
    short = ShortClip(
        id="short_1", type="tip", hook="hook", sentence_ids=["does-not-exist"], caption="c",
    )
    with pytest.raises(KeyError):
        build_shorts_props(short, episode, tmp_path, "audio/hook.mp3", 1.0)
