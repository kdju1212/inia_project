from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from pipeline.clients.mock.images import MockImageClient
from pipeline.clients.mock.llm import MockLLMClient
from pipeline.core.db import init_db
from pipeline.core.episode_io import create_episode_dir, load_episode, save_episode
from pipeline.core.settings import Settings
from pipeline.flow import run_episode_stages
from pipeline.schemas.episode import Chapter, Episode, Sentence
from pipeline.stages import s01_topic, s05_tts, s06_images
from pipeline.core.assets import load_style
from pipeline.stages.s06_images import compose_prompt, group_sentences

from conftest import FIXTURES_DIR, ScriptedLLM


def _sentence(sid: str, start: float, end: float, prompt: str | None = None) -> Sentence:
    return Sentence(
        id=sid, text=f"Sentence {sid}.", fact_ids=[], image_prompt=prompt or f"scene {sid}",
        emphasis=None, short_candidate=None, start=start, end=end,
    )


def _timed_episode(settings: Settings, chapters: list[Chapter]) -> Path:
    episode_id = "20261213_timed"
    episode_dir = create_episode_dir(settings.repo_root, episode_id)
    save_episode(
        Episode(id=episode_id, topic_slug="amazon-fc-associate", job_title="Amazon Warehouse Associate",
                company="Amazon", created_at=datetime.now(timezone.utc), config_version="x",
                chapters=chapters, stages={}),
        episode_dir,
    )
    return episode_dir


class CountingImages(MockImageClient):
    def __init__(self) -> None:
        self.generated: list[str] = []
        self.batches = 0

    def generate(self, prompt, out_path, model, aspect="16:9", reference_images=None):  # type: ignore[override]
        self.generated.append(out_path.name)
        return super().generate(prompt, out_path, model, aspect, reference_images)

    def generate_batch(self, requests):  # type: ignore[override]
        self.batches += 1
        return super().generate_batch(requests)


# ---------- s05 ----------


def test_s05_assigns_monotonic_sentence_timing_with_chapter_offsets(mock_settings):
    episode_dir = s01_topic.run(mock_settings, topic="amazon-fc-associate", today=date(2026, 12, 13))
    episode = run_episode_stages(episode_dir, mock_settings, stop="s05_tts")

    assert episode.stages["s05_tts"].status == "done"
    sentences = episode.all_sentences()
    assert sentences[0].start == 0.0
    for prev, cur in zip(sentences, sentences[1:]):
        assert prev.end == pytest.approx(cur.start)  # 빈틈 없이 이어짐 (챕터 경계 포함)
        assert cur.end > cur.start

    for chapter in episode.chapters:
        assert chapter.audio_path == f"audio/{chapter.id}.mp3"
        assert (episode_dir / chapter.audio_path).exists()
    second = episode.chapters[1]
    first_duration = json.loads((episode_dir / "audio" / "c01.alignment.json").read_text())["duration"]
    assert second.sentences[0].start == pytest.approx(first_duration, abs=1e-3)
    assert episode.total_duration() > 60


# ---------- s06: 이미지 공유 규칙 ----------


def test_group_sentences_shares_image_until_min_seconds():
    chapters = [
        Chapter(id="c01", title="A", sentences=[
            _sentence("a1", 0, 2), _sentence("a2", 2, 4), _sentence("a3", 4, 7),
            _sentence("a4", 7, 15), _sentence("a5", 15, 16),
        ]),
        Chapter(id="c02", title="B", sentences=[_sentence("b1", 16, 17), _sentence("b2", 17, 30)]),
    ]
    groups = group_sentences(chapters, min_seconds=6)
    assert [[s.id for s in g] for g in groups] == [
        ["a1", "a2", "a3"],  # 2초, 4초 → 6초 미만이라 계속 공유
        ["a4"],             # 8초짜리 문장 하나로 충분
        ["a5"],             # 챕터 끝: 짧아도 그대로
        ["b1", "b2"],       # 챕터가 바뀌면 새 이미지
    ]


def test_group_sentences_requires_timing():
    chapters = [Chapter(id="c01", title="A", sentences=[
        Sentence(id="a1", text="x", fact_ids=[], image_prompt="p", emphasis=None, short_candidate=None)
    ])]
    with pytest.raises(ValueError):
        group_sentences(chapters, 6)


def test_style_is_extracted_from_code_block_and_prepended(mock_settings):
    assets = mock_settings.repo_root / "data" / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    (assets / "style.md").write_text("# 제목\n설명\n```\nflat 2D style\nno text\n```\n", encoding="utf-8")
    style = load_style(mock_settings.repo_root)
    assert style == "flat 2D style\nno text"
    assert compose_prompt(style, "worker at gate") == "flat 2D style\nno text\n\nScene: worker at gate"


def test_profile_style_overrides_default_style(mock_settings):
    assets = mock_settings.repo_root / "data" / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    (assets / "style.md").write_text("```\nflat 2D style\n```\n", encoding="utf-8")
    (assets / "style_ko_short.md").write_text("```\nmonochrome ink, Korea\n```\n", encoding="utf-8")
    assert load_style(mock_settings.repo_root, "ko_short") == "monochrome ink, Korea"
    assert load_style(mock_settings.repo_root) == "flat 2D style"
    assert load_style(mock_settings.repo_root, "other_profile") == "flat 2D style"  # 전용 파일이 없으면 기본


def test_repo_ko_short_style_is_korean_monochrome():
    from pathlib import Path as _Path
    style = load_style(_Path(__file__).resolve().parents[1], "ko_short")
    assert "monochrome" in style and "Korea" in style and "no on-image text" in style


@pytest.mark.parametrize("use_batch", [True, False])
def test_s06_assigns_shared_images_via_batch_or_sync_path(mock_settings, use_batch):
    mock_settings.config["images"]["use_batch"] = use_batch
    episode_dir = _timed_episode(mock_settings, [
        Chapter(id="c01", title="A", sentences=[_sentence("a1", 0, 3), _sentence("a2", 3, 10), _sentence("a3", 10, 20)]),
    ])
    images = CountingImages()
    episode = s06_images.run(episode_dir, mock_settings, clients={"images": images})

    assert episode.stages["s06_images"].status == "done"
    assert [s.image_path for s in episode.all_sentences()] == [
        "images/a1.png", "images/a1.png", "images/a3.png",
    ]
    assert sorted(images.generated) == ["a1.png", "a3.png"]
    assert images.batches == (1 if use_batch else 0)
    assert (episode_dir / "images" / "a1.png").exists()


def test_s06_skips_existing_images_unless_forced(mock_settings):
    episode_dir = _timed_episode(mock_settings, [
        Chapter(id="c01", title="A", sentences=[_sentence("a1", 0, 8), _sentence("a2", 8, 16)]),
    ])
    images = CountingImages()
    s06_images.run(episode_dir, mock_settings, clients={"images": images})
    s06_images.run(episode_dir, mock_settings, force=True, clients={"images": images})
    assert len(images.generated) == 4

    (episode_dir / "images" / "a1.png").unlink()
    episode = load_episode(episode_dir)
    episode.stages.pop("s06_images")
    save_episode(episode, episode_dir)
    s06_images.run(episode_dir, mock_settings, clients={"images": images})
    assert images.generated[-1] == "a1.png" and len(images.generated) == 5


# ---------- s06: QC 실패 → 재생성 → 직전 이미지 재사용 ----------


def test_s06_qc_failure_regenerates_twice_then_reuses_previous_image(mock_settings):
    episode_dir = _timed_episode(mock_settings, [
        Chapter(id="c01", title="A", sentences=[
            _sentence("a1", 0, 8), _sentence("a2", 8, 16), _sentence("a3", 16, 24),
        ]),
    ])
    fail = {"pass": False, "reason": "logo visible"}
    ok = {"pass": True, "reason": "ok"}
    # a1: 통과 / a2: 최초+재생성 2회 모두 불합격 / a3: 1회 불합격 후 재생성에서 통과
    qc = ScriptedLLM(MockLLMClient(FIXTURES_DIR), {"image_qc": [ok, fail, fail, fail, fail, ok]})
    images = CountingImages()
    episode = s06_images.run(episode_dir, mock_settings, clients={"images": images, "llm": qc})

    assert episode.stages["s06_images"].status == "done"
    assert [s.image_path for s in episode.all_sentences()] == [
        "images/a1.png", "images/a1.png", "images/a3.png",
    ]
    assert qc.calls["image_qc"] == 6
    assert images.generated.count("a2.png") == 3  # 최초 1 + 재생성 2
    assert images.generated.count("a3.png") == 2

    log = json.loads((episode_dir / "logs" / "image_qc.json").read_text(encoding="utf-8"))
    assert log[1] == {
        "image": "images/a2.png", "sentences": ["a2"], "passed": False,
        "reason": "logo visible", "regenerations": 2, "reused": "images/a1.png",
    }
    assert log[2]["passed"] is True and log[2]["regenerations"] == 1


def test_s06_first_image_failing_qc_is_kept_when_nothing_to_reuse(mock_settings):
    episode_dir = _timed_episode(mock_settings, [
        Chapter(id="c01", title="A", sentences=[_sentence("a1", 0, 8)]),
    ])
    fail = {"pass": False, "reason": "bad hands"}
    qc = ScriptedLLM(MockLLMClient(FIXTURES_DIR), {"image_qc": [fail, fail, fail]})
    episode = s06_images.run(episode_dir, mock_settings, clients={"images": CountingImages(), "llm": qc})
    assert episode.all_sentences()[0].image_path == "images/a1.png"


def test_qc_uses_cheap_model_and_passes_image(mock_settings):
    episode_dir = _timed_episode(mock_settings, [
        Chapter(id="c01", title="A", sentences=[_sentence("a1", 0, 8)]),
    ])
    seen: dict = {}

    class SpyLLM(MockLLMClient):
        def complete_json(self, prompt_name, variables, schema, model=None, web_search=False,
                          max_searches=0, images=None):
            seen.update(prompt=prompt_name, model=model, images=images)
            return super().complete_json(prompt_name, variables, schema, model, web_search, max_searches, images)

    s06_images.run(episode_dir, mock_settings, clients={"llm": SpyLLM(FIXTURES_DIR)})
    assert seen["prompt"] == "image_qc"
    assert seen["model"] == mock_settings.config["models"]["llm_cheap"]
    assert seen["images"] == [episode_dir / "images" / "a1.png"]


# ---------- 비용 기록 ----------


def test_costs_are_logged_for_real_clients_but_not_for_mocks(mock_settings):
    pricing = mock_settings.pricing_path
    pricing.write_text(
        "elevenlabs:\n  per_1k_chars_usd: 1.0\n"
        "gemini:\n  img-model:\n    per_image_usd: 0.5\n"
        "anthropic:\n  cheap:\n    input_per_mtok_usd: 1000000\n    output_per_mtok_usd: 0\n",
        encoding="utf-8",
    )
    mock_settings.config["models"].update(image_scene="img-model", llm_cheap="cheap")
    episode_dir = _timed_episode(mock_settings, [
        Chapter(id="c01", title="A", sentences=[_sentence("a1", 0, 8), _sentence("a2", 8, 16)]),
    ])

    episode = s06_images.run(episode_dir, mock_settings)
    assert episode.stages["s06_images"].cost_usd == 0.0  # 목 모드: 단가가 있어도 기록 안 함

    mock_settings.mock_all = False
    mock_settings.mock_providers = {"images": False, "llm": False}
    clients = {"images": CountingImages(), "llm": MockLLMClient(FIXTURES_DIR)}
    episode = s06_images.run(episode_dir, mock_settings, force=True, clients=clients)
    # 이미지 2장 x $0.5 + QC 입력 토큰(>0) x $1/token
    assert episode.stages["s06_images"].cost_usd > 1.0

    conn = init_db(mock_settings.db_path)
    units = {row[0] for row in conn.execute("SELECT unit FROM costs WHERE stage='s06_images'")}
    conn.close()
    assert units == {"images", "input_tokens", "output_tokens"}


def test_s06_skips_qc_when_llm_has_no_vision(mock_settings):
    import json as _json

    from pipeline.clients.mock.llm import MockLLMClient
    from pipeline.flow import run_episode_stages

    class _NoVision(MockLLMClient):
        supports_images = False

        def complete_json(self, prompt_name, *args, **kwargs):
            assert prompt_name != "image_qc", "QC를 건너뛰어야 한다"
            return super().complete_json(prompt_name, *args, **kwargs)

    from datetime import date as _date

    from pipeline.stages import s01_topic

    episode_dir = s01_topic.run(mock_settings, topic="amazon-fc-associate", today=_date(2026, 12, 13))
    llm = _NoVision(FIXTURES_DIR)
    episode = run_episode_stages(episode_dir, mock_settings, stop="s06_images", clients={"llm": llm})
    assert episode.stages["s06_images"].status == "done"
    log = _json.loads((episode_dir / "logs" / "image_qc.json").read_text(encoding="utf-8"))
    assert log and all(e["passed"] and "건너뜀" in e["reason"] for e in log)
    assert all(s.image_path for s in episode.all_sentences())
