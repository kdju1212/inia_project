from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from pipeline.clients.mock.llm import MockLLMClient
from pipeline.core.episode_io import load_episode
from pipeline.core.settings import Settings
from pipeline.flow import run_episode_stages as _run_episode_stages
from pipeline.schemas.episode import Chapter, Sentence
from pipeline.schemas.llm_outputs import SentenceVerdict
from pipeline.stages import s01_topic, s02_research, s03_script, s04_factcheck
from pipeline.stages.s04_factcheck import apply_verdicts, filter_titles

from conftest import FIXTURES_DIR, ScriptedLLM, edit_fixture, load_fixture

TODAY = date(2026, 12, 13)
BANNED = ["SHOCKING", "INSANE", "YOU WON'T BELIEVE", "SECRET", "EXPOSED"]


@pytest.fixture(autouse=True)
def _single_request(mock_settings):
    """이 파일은 대본/팩트체크를 한 번에 요청하는 흐름(Claude 등)을 검사한다.
    요청 나누기(무료 Groq용)는 tests/test_split_requests.py에서 검사한다."""
    mock_settings.config.setdefault("llm_provider", {})["split_requests"] = False


def run_episode_stages(episode_dir: Path, settings: Settings, **kwargs: object):
    kwargs.setdefault("stop", "s04_factcheck")
    return _run_episode_stages(episode_dir, settings, **kwargs)


def _new_episode(settings: Settings, topic: str = "amazon-fc-associate") -> Path:
    return s01_topic.run(settings, topic=topic, today=TODAY)


def _fixture_sentence_count() -> int:
    return sum(len(c["sentences"]) for c in load_fixture("script.json")["chapters"])


def _factcheck_removing(n: int) -> dict:
    sentence_ids = [s["id"] for c in load_fixture("script.json")["chapters"] for s in c["sentences"]]
    return {
        "sentence_verdicts": [
            {"sentence_id": sid, "verdict": "unsupported" if i < n else "supported", "reason": "test"}
            for i, sid in enumerate(sentence_ids)
        ],
        "removed_title_candidates": [],
    }


# ---------- 목 모드 s01~s04 연속 실행 ----------


def test_s01_to_s04_runs_end_to_end_in_mock_mode(mock_settings):
    episode_dir = _new_episode(mock_settings)
    episode = run_episode_stages(episode_dir, mock_settings)

    for stage in ("s01_topic", "s02_research", "s03_script", "s04_factcheck"):
        assert episode.stages[stage].status == "done", stage
    assert episode.hold_reason is None

    assert len(episode.facts) == 24
    assert len(episode.chapters) == 9
    # 픽스처 판정: soften 2, unsupported 1
    assert len(episode.all_sentences()) == _fixture_sentence_count() - 1
    with pytest.raises(KeyError):
        episode.sentence_by_id("c08_s06")
    assert "vary by location" in episode.sentence_by_id("c03_s01").text
    assert len(episode.title_candidates) == 5
    assert episode.description and 10 <= len(episode.tags) <= 15

    reloaded = load_episode(episode_dir)
    assert reloaded.model_dump() == episode.model_dump()
    for name in ("facts.json", "factcheck.json"):
        assert (episode_dir / "research" / name).exists()


def test_other_topic_reuses_fixture_with_retargeted_names(mock_settings):
    episode_dir = _new_episode(mock_settings, "walmart-fc-associate")
    episode = run_episode_stages(episode_dir, mock_settings)
    assert episode.stages["s04_factcheck"].status == "done"
    assert all("Amazon" not in t for t in episode.title_candidates)


def test_done_stages_are_skipped_without_force(mock_settings):
    episode_dir = _new_episode(mock_settings)
    llm = ScriptedLLM(MockLLMClient(FIXTURES_DIR))
    run_episode_stages(episode_dir, mock_settings, clients={"llm": llm})
    run_episode_stages(episode_dir, mock_settings, clients={"llm": llm})
    assert llm.calls == {"research": 1, "script": 1, "factcheck": 1}

    run_episode_stages(episode_dir, mock_settings, start="s03_script", force=True, clients={"llm": llm})
    assert llm.calls == {"research": 1, "script": 2, "factcheck": 2}


def test_s02_passes_research_settings_to_llm(mock_settings):
    episode_dir = _new_episode(mock_settings)
    llm = ScriptedLLM(MockLLMClient(FIXTURES_DIR))
    s02_research.run(episode_dir, mock_settings, clients={"llm": llm})
    assert llm.variables["research"][0]["max_searches"] == 25
    assert llm.variables["research"][0]["job_title"] == "Amazon Warehouse Associate"


# ---------- G1 ----------


def test_g1_holds_when_two_required_categories_lack_usable_facts(mock_settings, fixtures_copy):
    def weaken(data: dict) -> None:
        for fact in data["facts"]:
            if fact["category"] in ("breaks", "end_of_shift"):
                fact["confidence"] = "low"

    edit_fixture(fixtures_copy, "facts.json", weaken)
    episode_dir = _new_episode(mock_settings)
    episode = run_episode_stages(
        episode_dir, mock_settings, clients={"llm": MockLLMClient(fixtures_copy)}
    )

    assert episode.stages["s02_research"].status == "held"
    assert episode.hold_reason and episode.hold_reason.startswith("G1")
    assert "breaks" in episode.hold_reason and "end_of_shift" in episode.hold_reason
    assert "s03_script" not in episode.stages
    assert len(episode.facts) == 24  # 보류여도 수집한 사실은 기록


def test_g1_passes_when_categories_have_only_single_source_facts(mock_settings, fixtures_copy, caplog):
    def weaken(data: dict) -> None:
        for fact in data["facts"]:
            fact["confidence"] = "medium"  # 모든 사실이 사이트 1곳에서만 확인됨

    edit_fixture(fixtures_copy, "facts.json", weaken)
    episode_dir = _new_episode(mock_settings)
    with caplog.at_level("WARNING"):
        episode = s02_research.run(
            episode_dir, mock_settings, clients={"llm": MockLLMClient(fixtures_copy)}
        )
    assert episode.stages["s02_research"].status == "done"
    assert "high) 사실이 없는 카테고리 7개" in caplog.text


def test_g1_passes_with_only_one_weak_category(mock_settings, fixtures_copy):
    def weaken(data: dict) -> None:
        for fact in data["facts"]:
            if fact["category"] == "breaks":
                fact["confidence"] = "low"

    edit_fixture(fixtures_copy, "facts.json", weaken)
    episode_dir = _new_episode(mock_settings)
    episode = s02_research.run(
        episode_dir, mock_settings, clients={"llm": MockLLMClient(fixtures_copy)}
    )
    assert episode.stages["s02_research"].status == "done"


def test_s02_drops_facts_without_sources_and_rejects_duplicate_ids(mock_settings, fixtures_copy):
    edit_fixture(fixtures_copy, "facts.json", lambda d: d["facts"][0].update(sources=[]))
    episode_dir = _new_episode(mock_settings)
    episode = s02_research.run(episode_dir, mock_settings, clients={"llm": MockLLMClient(fixtures_copy)})
    assert len(episode.facts) == 23

    edit_fixture(fixtures_copy, "facts.json", lambda d: d["facts"][2].update(id=d["facts"][1]["id"]))
    with pytest.raises(ValueError, match="중복"):
        s02_research.run(
            episode_dir, mock_settings, force=True, clients={"llm": MockLLMClient(fixtures_copy)}
        )
    assert load_episode(episode_dir).stages["s02_research"].status == "failed"


# ---------- s03 검증과 재요청 ----------


def _script_with_bad_sentence() -> dict:
    script = load_fixture("script.json")
    first = script["chapters"][1]["sentences"][0]
    first["text"] = "When I started, my shift was 10 hours and paid $25 an hour."
    first["fact_ids"] = []
    script["chapters"][1]["sentences"][1]["fact_ids"] = ["f999"]
    return script


def test_s03_detects_violations_and_retries_once_with_feedback(mock_settings):
    episode_dir = _new_episode(mock_settings)
    llm = ScriptedLLM(MockLLMClient(FIXTURES_DIR), {"script": [_script_with_bad_sentence()]})
    s02_research.run(episode_dir, mock_settings, clients={"llm": llm})
    episode = s03_script.run(episode_dir, mock_settings, clients={"llm": llm})

    assert episode.stages["s03_script"].status == "done"
    assert llm.calls["script"] == 2
    first, second = llm.variables["script"]
    assert first["previous_violations"] == "없음"
    feedback = second["previous_violations"]
    assert "fact_ids가 비어" in feedback
    assert "f999" in feedback
    assert "1인칭" in feedback
    assert first["target_word_count"] == mock_settings.config["script"]["target_minutes"] * 150


def test_s03_holds_when_violations_remain_after_retry(mock_settings):
    episode_dir = _new_episode(mock_settings)
    bad = _script_with_bad_sentence()
    llm = ScriptedLLM(MockLLMClient(FIXTURES_DIR), {"script": [bad, bad]})
    s02_research.run(episode_dir, mock_settings, clients={"llm": llm})
    episode = s03_script.run(episode_dir, mock_settings, clients={"llm": llm})

    assert episode.stages["s03_script"].status == "held"
    assert llm.calls["script"] == 2
    assert episode.chapters == []
    assert (episode_dir / "research" / "script_violations.txt").exists()


# ---------- s04, G2 ----------


def test_g2_reruns_s03_once_then_holds(mock_settings):
    episode_dir = _new_episode(mock_settings)
    over = _factcheck_removing(20)  # 20/62 > 0.2
    llm = ScriptedLLM(MockLLMClient(FIXTURES_DIR), {"factcheck": [over, over]})
    episode = run_episode_stages(episode_dir, mock_settings, clients={"llm": llm})

    assert llm.calls == {"research": 1, "script": 2, "factcheck": 2}
    assert episode.stages["s04_factcheck"].status == "held"
    assert episode.hold_reason and "재실행 후에도" in episode.hold_reason
    assert episode.gate_retries == {"G2": 1}
    assert episode.rerun_request is None
    assert len(episode.all_sentences()) == _fixture_sentence_count()  # 보류 시 대본은 그대로


def test_g2_passes_after_s03_rerun(mock_settings):
    episode_dir = _new_episode(mock_settings)
    llm = ScriptedLLM(MockLLMClient(FIXTURES_DIR), {"factcheck": [_factcheck_removing(20)]})
    episode = run_episode_stages(episode_dir, mock_settings, clients={"llm": llm})

    assert llm.calls == {"research": 1, "script": 2, "factcheck": 2}
    assert episode.stages["s03_script"].status == "done"
    assert episode.stages["s04_factcheck"].status == "done"
    assert episode.hold_reason is None
    assert len(episode.all_sentences()) == _fixture_sentence_count() - 1


def test_g2_ratio_at_threshold_is_allowed(mock_settings):
    episode_dir = _new_episode(mock_settings)
    total = _fixture_sentence_count()
    allowed = int(total * 0.2)  # 12/62 ≈ 0.19
    llm = ScriptedLLM(MockLLMClient(FIXTURES_DIR), {"factcheck": [_factcheck_removing(allowed)]})
    episode = run_episode_stages(episode_dir, mock_settings, clients={"llm": llm})
    assert episode.stages["s04_factcheck"].status == "done"
    assert llm.calls["script"] == 1


def _sentence(sid: str, text: str = "Text.") -> Sentence:
    return Sentence(id=sid, text=text, fact_ids=[], image_prompt="x", emphasis=None, short_candidate=None)


def test_apply_verdicts_handles_soften_unsupported_missing_and_empty_chapters():
    chapters = [
        Chapter(id="c01", title="A", sentences=[_sentence("a1"), _sentence("a2"), _sentence("a3")]),
        Chapter(id="c02", title="B", sentences=[_sentence("b1")]),
    ]
    verdicts = [
        SentenceVerdict(sentence_id="a1", verdict="supported"),
        SentenceVerdict(sentence_id="a2", verdict="soften", revised_text="Softer text."),
        SentenceVerdict(sentence_id="b1", verdict="unsupported", reason="no fact"),
        SentenceVerdict(sentence_id="zz", verdict="supported"),
    ]  # a3은 판정 누락
    new_chapters, removed, total = apply_verdicts(chapters, verdicts)
    assert (removed, total) == (2, 4)
    assert [c.id for c in new_chapters] == ["c01"]
    assert [s.text for s in new_chapters[0].sentences] == ["Text.", "Softer text."]
    assert chapters[0].sentences[1].text == "Text."  # 원본은 변경하지 않는다


def test_apply_verdicts_drops_soften_without_usable_revision():
    chapters = [Chapter(id="c01", title="A", sentences=[_sentence("a1"), _sentence("a2")])]
    verdicts = [
        SentenceVerdict(sentence_id="a1", verdict="soften"),
        SentenceVerdict(sentence_id="a2", verdict="soften", revised_text="When I started it was fine."),
    ]
    new_chapters, removed, _ = apply_verdicts(chapters, verdicts)
    assert removed == 2 and new_chapters == []


def test_filter_titles():
    chapters = [Chapter(id="c08", title="Top 5 First-Day Mistakes", sentences=[_sentence("s1")])]
    candidates = [
        "Your First Day, Step by Step",
        "The SECRET Rules of Day One",
        "5 Mistakes to Avoid on Day One",
        "10 Things Nobody Tells You",
        "Promised Bonus Info",
        "A" * 71,
    ]
    kept = filter_titles(candidates, ["promised bonus info"], chapters, BANNED, 70)
    assert kept == ["Your First Day, Step by Step", "5 Mistakes to Avoid on Day One"]


def test_s04_removes_titles_flagged_by_factchecker(mock_settings):
    episode_dir = _new_episode(mock_settings)
    factcheck = load_fixture("factcheck.json")
    script = load_fixture("script.json")
    factcheck["removed_title_candidates"] = [script["title_candidates"][4]]
    script["title_candidates"][0] = "INSANE First Day Hacks"
    llm = ScriptedLLM(MockLLMClient(FIXTURES_DIR), {"factcheck": [factcheck], "script": [script]})
    episode = run_episode_stages(episode_dir, mock_settings, clients={"llm": llm})

    assert episode.stages["s04_factcheck"].status == "done"
    assert episode.title_candidates == script["title_candidates"][1:4]


def test_s04_holds_when_no_title_survives(mock_settings):
    episode_dir = _new_episode(mock_settings)
    factcheck = load_fixture("factcheck.json")
    factcheck["removed_title_candidates"] = load_fixture("script.json")["title_candidates"]
    llm = ScriptedLLM(MockLLMClient(FIXTURES_DIR), {"factcheck": [factcheck]})
    episode = run_episode_stages(episode_dir, mock_settings, clients={"llm": llm})
    assert episode.stages["s04_factcheck"].status == "held"
    assert "제목" in (episode.hold_reason or "")
