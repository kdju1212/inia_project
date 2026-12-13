from __future__ import annotations

import pytest

from pipeline.core.script_rules import (
    has_first_person,
    has_specific_info,
    script_violations,
    target_word_count,
    unhedged_location_sentences,
)
from pipeline.schemas.episode import Chapter, Fact, Sentence
from pipeline.schemas.llm_outputs import ResearchOutput, ScriptOutput

from conftest import load_fixture


def _fact(fid: str, varies: bool = False) -> Fact:
    return Fact(
        id=fid,
        claim="claim",
        category="tasks",
        sources=["https://example.com"],
        source_count=1,
        confidence="high",
        varies_by_location=varies,
    )


def _sentence(sid: str, text: str, fact_ids: list[str] | None = None) -> Sentence:
    return Sentence(
        id=sid,
        text=text,
        fact_ids=fact_ids or [],
        image_prompt="scene",
        emphasis=None,
        short_candidate=None,
    )


def _chapters(*sentences: Sentence) -> list[Chapter]:
    filler = [Chapter(id=f"c{i:02d}", title="t", sentences=[_sentence(f"c{i:02d}_s01", "Welcome.")]) for i in range(2, 10)]
    return [Chapter(id="c01", title="Hook", sentences=list(sentences))] + filler


@pytest.mark.parametrize(
    "text",
    [
        "Shifts usually last 10 hours.",
        "You'll earn $18 to start.",
        "Arrive by 6 a.m. sharp.",
        "Expect two weeks of training.",
        "You'll get a thirty-minute lunch.",
        "Overtime is common in peak season.",
        "Pay is calculated per hour.",
    ],
)
def test_has_specific_info_detects_numbers_time_money_duration(text):
    assert has_specific_info(text)


@pytest.mark.parametrize(
    "text",
    [
        "Your first day can feel overwhelming.",
        "In the next few minutes, you'll see what to expect.",
        "Bring a water bottle and comfortable shoes.",
    ],
)
def test_has_specific_info_ignores_generic_sentences(text):
    assert not has_specific_info(text)


def test_has_first_person():
    assert has_first_person("When I started, it was hard.")
    assert has_first_person("On my first day the manager yelled.")
    assert not has_first_person("You'll meet your trainer in the break room.")


def test_target_word_count():
    assert target_word_count(12) == 1800


def test_violation_missing_fact_ids_for_specific_info():
    chapters = _chapters(_sentence("c01_s01", "Most shifts are 10 hours long."))
    violations = script_violations(chapters, [_fact("f01")])
    assert len(violations) == 1
    assert "c01_s01" in violations[0] and "fact_ids" in violations[0]


def test_violation_unknown_fact_id():
    chapters = _chapters(_sentence("c01_s01", "Bring water.", ["f99"]))
    violations = script_violations(chapters, [_fact("f01")])
    assert any("f99" in v for v in violations)


def test_violation_first_person():
    chapters = _chapters(_sentence("c01_s01", "When I started, nobody explained anything."))
    violations = script_violations(chapters, [])
    assert any("1인칭" in v for v in violations)


def test_violation_wrong_chapter_count_and_duplicate_ids():
    chapters = [
        Chapter(id="c01", title="t", sentences=[_sentence("s1", "Hi."), _sentence("s1", "Again.")])
    ]
    violations = script_violations(chapters, [])
    assert any("챕터 수" in v for v in violations)
    assert any("중복" in v for v in violations)


def test_specific_info_with_fact_ids_is_allowed():
    chapters = _chapters(_sentence("c01_s01", "Most shifts are 10 hours long.", ["f01"]))
    assert script_violations(chapters, [_fact("f01")]) == []


def test_fixture_script_has_no_violations():
    script = ScriptOutput.model_validate(load_fixture("script.json"))
    facts = ResearchOutput.model_validate(load_fixture("facts.json")).facts
    assert script_violations(script.chapters, facts) == []


def test_unhedged_location_sentences():
    chapters = _chapters(
        _sentence("c01_s01", "Start time is fixed.", ["f01"]),
        _sentence("c01_s02", "Start time can vary by site.", ["f01"]),
    )
    assert unhedged_location_sentences(chapters, [_fact("f01", varies=True)]) == ["c01_s01"]


def test_facts_prompt_json_drops_sources_and_whitespace():
    import json

    from pipeline.core.script_rules import facts_prompt_json
    from pipeline.schemas.episode import Fact

    fact = Fact(id="f1", claim="c", category="prep", sources=["https://a.test/long/url"], source_count=1,
                confidence="high", varies_by_location=True)
    text = facts_prompt_json([fact])
    assert "https://" not in text and " " not in text.replace('"c"', "")
    assert json.loads(text) == [{"id": "f1", "claim": "c", "category": "prep", "confidence": "high",
                                 "varies_by_location": True}]


@pytest.mark.parametrize(
    "text",
    ["Follow these basics and you'll finish day 1 feeling confident.", "Week one is about learning."],
)
def test_has_specific_info_ignores_day_one(text):
    assert not has_specific_info(text)


def test_has_specific_info_still_flags_numbers_next_to_day_one():
    assert has_specific_info("On day 1 you walk 10 miles.")
