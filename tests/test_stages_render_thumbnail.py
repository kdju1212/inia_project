from __future__ import annotations

import random
from datetime import date

import pytest
from PIL import Image

from pipeline.core.media import probe_duration
from pipeline.core.thumbnail import (
    MAX_THUMB_BYTES,
    THUMB_SIZE,
    compose_thumbnail,
    save_jpeg_under,
    thumbnail_text,
)
from pipeline.flow import run_episode_stages
from pipeline.schemas.episode import Chapter, Sentence
from pipeline.stages import s01_topic
from pipeline.stages.s07_render import (
    Bundle,
    candidate_bundles,
    chapter_timestamps,
    format_timestamp,
    select_bundles,
    trim_bundle,
    with_chapter_block,
)

# ---------- 챕터 타임스탬프 ----------


def test_format_timestamp():
    assert format_timestamp(0) == "0:00"
    assert format_timestamp(65.9) == "1:05"
    assert format_timestamp(600) == "10:00"
    assert format_timestamp(3725) == "1:02:05"


def test_chapter_timestamps_start_at_zero_and_use_mss():
    chapters = [("Intro", 0.4), ("Night Before", 31.2), ("Arrival", 95.0), ("Outro", 610.0)]
    assert chapter_timestamps(chapters, 640) == [
        "0:00 Intro", "0:31 Night Before", "1:35 Arrival", "10:10 Outro",
    ]


def test_chapter_timestamps_merge_chapters_shorter_than_10_seconds():
    chapters = [("A", 0), ("B", 30), ("Tiny", 60), ("C", 65), ("D", 120)]
    lines = chapter_timestamps(chapters, 200)
    assert lines == ["0:00 A", "0:30 B", "1:05 C", "2:00 D"]  # Tiny(5초)는 B에 합쳐짐


def test_chapter_timestamps_short_first_and_last_chapters():
    chapters = [("Hook", 0), ("Prep", 4), ("Arrival", 40), ("Tasks", 80), ("Outro", 115)]
    lines = chapter_timestamps(chapters, 120)
    # 첫 챕터가 4초뿐이면 다음 챕터를 첫 챕터(0:00)에 합침, 5초짜리 마지막 챕터는 앞에 합침
    assert lines == ["0:00 Hook", "0:40 Arrival", "1:20 Tasks"]
    for line in lines:
        assert line.split(" ")[0].count(":") == 1


def test_chapter_timestamps_empty_when_fewer_than_three_chapters():
    assert chapter_timestamps([("A", 0), ("B", 30)], 60) == []


def test_with_chapter_block_is_idempotent():
    once = with_chapter_block("About this video.", ["0:00 A", "0:30 B", "1:00 C"])
    twice = with_chapter_block(once, ["0:00 A", "0:40 B", "1:00 C"])
    assert twice == "About this video.\n\nChapters:\n0:00 A\n0:40 B\n1:00 C"
    assert with_chapter_block(once, []) == "About this video."


# ---------- 숏폼 선택과 자르기 ----------


def _s(sid: str, start: float, end: float, kind: str | None = None) -> Sentence:
    return Sentence(id=sid, text=sid, fact_ids=[], image_prompt="p", emphasis=None,
                    short_candidate=kind, start=start, end=end)  # type: ignore[arg-type]


def test_candidate_bundles_run_until_next_candidate_or_chapter_end():
    chapters = [
        Chapter(id="c1", title="A", sentences=[
            _s("a1", 0, 5), _s("a2", 5, 10, "tip"), _s("a3", 10, 15), _s("a4", 15, 20, "mistake"),
        ]),
        Chapter(id="c2", title="B", sentences=[_s("b1", 20, 25), _s("b2", 25, 30, "packing_list"), _s("b3", 30, 35)]),
    ]
    bundles = candidate_bundles(chapters)
    assert [(b.type, [s.id for s in b.sentences]) for b in bundles] == [
        ("tip", ["a2", "a3"]), ("mistake", ["a4"]), ("packing_list", ["b2", "b3"]),
    ]


def test_trim_bundle_cuts_from_the_end_to_fit_max_seconds():
    bundle = Bundle("tip", [_s("x1", 100, 120), _s("x2", 120, 140), _s("x3", 140, 160)])
    assert [s.id for s in trim_bundle(bundle, 50).sentences] == ["x1", "x2"]
    assert [s.id for s in trim_bundle(bundle, 10).sentences] == ["x1"]  # 최소 1문장
    assert trim_bundle(bundle, 60).duration == 60


def test_select_bundles_prefers_distinct_types_and_respects_weights():
    bundles = [Bundle("tip", [_s(f"t{i}", 0, 1)]) for i in range(5)] + [
        Bundle("mistake", [_s("m1", 0, 1)]), Bundle("packing_list", [_s("p1", 0, 1)]),
    ]
    weights = {"tip": 1.0, "mistake": 1.0, "packing_list": 0.0}
    for seed in range(30):
        chosen = select_bundles(bundles, weights, 2, random.Random(seed))
        assert sorted(b.type for b in chosen) == ["mistake", "tip"]


def test_select_bundles_reuses_types_when_needed_and_caps_at_available():
    bundles = [Bundle("tip", [_s("t1", 0, 1)]), Bundle("tip", [_s("t2", 0, 1)])]
    chosen = select_bundles(bundles, {"tip": 1.0}, 3, random.Random(0))
    assert sorted(b.sentences[0].id for b in chosen) == ["t1", "t2"]


# ---------- 썸네일 ----------


def test_thumbnail_text_is_three_to_five_words():
    assert thumbnail_text("Your First Day as an Amazon Warehouse Associate") == "FIRST DAY AMAZON WAREHOUSE ASSOCIATE"
    assert thumbnail_text("5 Mistakes to Avoid on Your First Day at Amazon") == "5 MISTAKES AVOID FIRST DAY"
    assert len(thumbnail_text("Starting? Watch This First").split()) >= 3


def test_save_jpeg_under_respects_size_limit(tmp_path):
    noisy = Image.effect_noise(THUMB_SIZE, 60).convert("RGB").resize((320, 180)).resize(THUMB_SIZE)
    first_try = save_jpeg_under(noisy, tmp_path / "q92.jpg").stat().st_size
    limit = int(first_try * 0.6)
    out = save_jpeg_under(noisy, tmp_path / "t.jpg", max_bytes=limit)
    assert out.stat().st_size <= limit
    with pytest.raises(ValueError):
        save_jpeg_under(noisy, tmp_path / "t2.jpg", max_bytes=1_000)


def test_compose_thumbnail_is_1280x720_and_under_2mb(tmp_path):
    bg = tmp_path / "bg.png"
    Image.effect_noise((1600, 900), 90).convert("RGB").save(bg)
    out = save_jpeg_under(compose_thumbnail(bg, "FIRST DAY AMAZON WAREHOUSE", "bold_yellow_black_outline", None),
                          tmp_path / "thumb.jpg")
    with Image.open(out) as image:
        assert image.size == THUMB_SIZE and image.format == "JPEG"
    assert out.stat().st_size <= MAX_THUMB_BYTES


# ---------- s07 + s08 (렌더는 가짜, 나머지는 목 모드 실제 동작) ----------


def test_s07_s08_produce_long_shorts_thumbnail(mock_settings, fake_render):
    episode_dir = s01_topic.run(mock_settings, topic="amazon-fc-associate", today=date(2026, 12, 13))
    episode = run_episode_stages(episode_dir, mock_settings, stop="s08_thumbnail")

    assert episode.stages["s07_render"].status == "done"
    assert episode.stages["s08_thumbnail"].status == "done"

    long_mp4 = episode_dir / "renders" / "long.mp4"
    assert long_mp4.exists()
    assert probe_duration(long_mp4) == pytest.approx(episode.total_duration(), abs=0.5)

    assert episode.description and "\n\nChapters:\n0:00 " in episode.description
    assert [s.id for s in episode.shorts] == ["short_1", "short_2"]
    assert len({s.type for s in episode.shorts}) == 2
    for short in episode.shorts:
        assert short.render_path == f"renders/{short.id}.mp4"
        assert (episode_dir / short.render_path).exists()
        assert "{LONG_URL}" in short.caption
        assert (episode_dir / "audio" / f"{short.id}_hook.mp3").exists()
        first = episode.sentence_by_id(short.sentence_ids[0])
        last = episode.sentence_by_id(short.sentence_ids[-1])
        assert last.end - first.start <= mock_settings.config["shorts"]["max_seconds"] + 1e-6 or len(short.sentence_ids) == 1
        body = probe_duration(episode_dir / "audio" / f"{short.id}_body.mp3")
        assert body == pytest.approx(last.end - first.start, abs=0.15)

    compositions = [c["composition"] for c in fake_render]
    assert compositions == ["Landscape", "Vertical", "Vertical"]
    vertical = fake_render[1]["props"]
    assert vertical["hook"]["text"] == episode.shorts[0].hook
    assert vertical["sentences"][0]["start"] == 0
    assert vertical["audioTracks"][0]["offset"] == 0

    assert episode.title == episode.title_candidates[0]
    thumb = episode_dir / episode.thumbnail_path
    assert thumb.exists() and thumb.stat().st_size <= MAX_THUMB_BYTES
    with Image.open(thumb) as image:
        assert image.size == (1280, 720)
    for i in range(3):
        assert (episode_dir / "thumbs" / f"thumb_{i}.jpg").exists()


def test_s07_rerun_does_not_duplicate_chapter_block(mock_settings, fake_render):
    episode_dir = s01_topic.run(mock_settings, topic="amazon-fc-associate", today=date(2026, 12, 13))
    run_episode_stages(episode_dir, mock_settings, stop="s07_render")
    episode = run_episode_stages(episode_dir, mock_settings, start="s07_render", stop="s07_render", force=True)
    assert episode.description is not None
    assert episode.description.count("Chapters:") == 1


def test_s08_does_not_send_images_to_llm_without_vision(mock_settings, fake_render):
    from datetime import date as _date

    from pipeline.clients.mock.llm import MockLLMClient
    from pipeline.flow import run_episode_stages
    from pipeline.stages import s01_topic

    from conftest import FIXTURES_DIR

    sent: list[object] = []

    class _NoVision(MockLLMClient):
        supports_images = False

        def complete_json(self, prompt_name, variables, schema, model=None, web_search=False,
                          max_searches=0, images=None):
            if prompt_name == "title_thumb":
                sent.append(images)
            return super().complete_json(prompt_name, variables, schema, model=model,
                                         web_search=web_search, max_searches=max_searches, images=images)

    episode_dir = s01_topic.run(mock_settings, topic="amazon-fc-associate", today=_date(2026, 12, 13))
    episode = run_episode_stages(episode_dir, mock_settings, stop="s08_thumbnail",
                                 clients={"llm": _NoVision(FIXTURES_DIR)})
    assert episode.stages["s08_thumbnail"].status == "done"
    assert sent == [None]
    assert episode.title and episode.thumbnail_path
