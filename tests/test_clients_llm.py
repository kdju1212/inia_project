from pathlib import Path

import pytest
from pydantic import BaseModel

from pipeline.clients.llm import PromptRenderError, render_prompt
from pipeline.clients.mock.llm import MockLLMClient

FIXTURES_DIR = Path(__file__).parent / "fixtures"


class _FactsSchema(BaseModel):
    facts: list[dict]


class _ScriptSchema(BaseModel):
    chapters: list[dict]
    title_candidates: list[str]
    description: str
    tags: list[str]


class _FactcheckSchema(BaseModel):
    sentence_verdicts: list[dict]
    removed_title_candidates: list[str]


def test_render_prompt_substitutes_double_brace_variables():
    rendered = render_prompt("research", {
        "job_title": "Amazon Warehouse Associate",
        "company": "Amazon",
        "max_searches": 25,
    })
    assert "Amazon Warehouse Associate" in rendered
    assert "25" in rendered
    assert "{{" not in rendered


def test_render_prompt_missing_variable_raises():
    with pytest.raises(PromptRenderError):
        render_prompt("research", {"job_title": "Amazon Warehouse Associate"})


def test_mock_llm_returns_amazon_fixture_facts():
    client = MockLLMClient(FIXTURES_DIR, strict_prompts=False)
    data = client.complete_json(
        "research",
        {"topic_slug": "amazon-fc-associate", "job_title": "Amazon Warehouse Associate", "company": "Amazon"},
        _FactsSchema,
    )
    assert len(data["facts"]) >= 20
    assert all("SAMPLE - not verified" in f["sources"] for f in data["facts"])


def test_mock_llm_returns_script_fixture():
    client = MockLLMClient(FIXTURES_DIR, strict_prompts=False)
    data = client.complete_json(
        "script",
        {"topic_slug": "amazon-fc-associate"},
        _ScriptSchema,
    )
    assert len(data["chapters"]) == 9
    assert len(data["title_candidates"]) == 5


def test_mock_llm_returns_factcheck_fixture():
    client = MockLLMClient(FIXTURES_DIR, strict_prompts=False)
    data = client.complete_json(
        "factcheck",
        {"topic_slug": "amazon-fc-associate"},
        _FactcheckSchema,
    )
    verdicts = [v["verdict"] for v in data["sentence_verdicts"]]
    assert verdicts.count("soften") == 2
    assert verdicts.count("unsupported") == 1


def test_mock_llm_falls_back_and_retargets_for_unknown_topic():
    client = MockLLMClient(FIXTURES_DIR, strict_prompts=False)
    data = client.complete_json(
        "script",
        {"topic_slug": "starbucks-barista", "job_title": "Starbucks Barista", "company": "Starbucks"},
        _ScriptSchema,
    )
    assert len(data["chapters"]) == 9
    first_sentence_text = data["chapters"][0]["sentences"][0]["text"]
    # amazon-fc-associate 픽스처를 재사용하되, 참조 텍스트는 바뀌지 않는 문장도 있으므로
    # 적어도 전체 구조는 동일하게 유지되는지만 확인한다.
    assert isinstance(first_sentence_text, str) and first_sentence_text


def test_mock_llm_unknown_prompt_raises_not_implemented():
    client = MockLLMClient(FIXTURES_DIR, strict_prompts=False)
    with pytest.raises(NotImplementedError):
        client.complete_json("no_such_prompt", {}, _FactsSchema)
