"""요청당 토큰 한도가 작은 무료 LLM(Groq 8,000)용 요청 나누기 (llm_provider.split_requests)."""

from __future__ import annotations

import json
from datetime import date

import pytest

from pipeline.clients.mock.llm import MockLLMClient
from pipeline.clients.mock.search import MockSearchClient
from pipeline.core.script_rules import target_word_count
from pipeline.flow import run_episode_stages
from pipeline.stages import s01_topic, s02_research
from pipeline.clients.llm import LLMUsage
from pipeline.stages.s02_research import apply_supports, merge_facts
from pipeline.stages.s03_script import CHAPTER_PLAN, NO_PREVIOUS, chapter_words
from tests.conftest import FIXTURES_DIR, ScriptedLLM, load_fixture
from tests.test_search_research import _NoSearchLLM

TODAY = date(2026, 12, 13)


@pytest.fixture()
def split_settings(mock_settings):
    assert mock_settings.config["llm_provider"]["split_requests"] is True  # config.yaml 기본값
    return mock_settings


def test_merge_facts_dedupes_and_renumbers():
    a = [{"id": "f01", "claim": "Bring ID."}, {"id": "f02", "claim": "Wear boots."}]
    b = [{"id": "f01", "claim": "bring  id."}, {"id": "f02", "claim": "Ask questions."}]
    merged = merge_facts([a, b])
    assert [f["claim"] for f in merged] == ["Bring ID.", "Wear boots.", "Ask questions."]
    assert [f["id"] for f in merged] == ["f01", "f02", "f03"]


def test_research_batches_search_results(split_settings):
    split_settings.config["research"]["results_per_request"] = 5
    episode_dir = s01_topic.run(split_settings, topic="amazon-fc-associate", today=TODAY)
    llm, search = _NoSearchLLM(), MockSearchClient()
    episode = s02_research.run(episode_dir, split_settings, clients={"llm": llm, "search": search})

    saved = json.loads((episode_dir / "research" / "search_results.json").read_text(encoding="utf-8"))
    total = len(saved["results"])
    extract = [c for c in llm.calls if c[0] == "research_from_results"]
    corroborate = [c for c in llm.calls if c[0] == "research_corroborate"]
    assert len(extract) == len(corroborate) == -(-total // 5) > 1
    for _, variables, _ in llm.calls:
        assert str(variables["search_results"]).count("\nhttps://") <= 5
    # 묶음마다 같은 사실이 와도 한 번만 남는다
    assert len(episode.facts) == len(load_fixture("facts.json")["facts"])
    assert [f.id for f in episode.facts] == [f"f{i:02d}" for i in range(1, len(episode.facts) + 1)]


def test_apply_supports_only_adds_urls_from_the_batch():
    facts = [{"id": "f01", "sources": ["https://a.com/1"]}, {"id": "f02", "sources": ["https://b.com/1"]}]
    supports = [
        {"fact_id": "f01", "sources": ["https://c.com/1", "https://a.com/1", "https://made-up.com/x"]},
        {"fact_id": "f99", "sources": ["https://c.com/1"]},
    ]
    assert apply_supports(facts, supports, {"https://a.com/1", "https://c.com/1"}) == 1
    assert facts[0]["sources"] == ["https://a.com/1", "https://c.com/1"]
    assert facts[1]["sources"] == ["https://b.com/1"]


class _SingleSourceLLM:
    """묶음마다 사실을 출처 1곳으로만 뽑고, 교차 확인에서 다른 묶음의 URL로 뒷받침하는 LLM 흉내."""

    supports_web_search = False

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.last_usage: LLMUsage | None = None

    def complete_json(self, prompt_name, variables, schema, model=None, web_search=False, max_searches=0, images=None):
        self.calls.append(prompt_name)
        urls = [line for line in str(variables["search_results"]).splitlines() if line.startswith("https://")]
        self.last_usage = LLMUsage(model="groq-model", input_tokens=10, output_tokens=10)
        if prompt_name == "research_from_results":
            data = load_fixture("facts.json")
            for fact in data["facts"]:
                fact["sources"], fact["source_count"], fact["confidence"] = [urls[0]], 1, "medium"
            if len(self.calls) > 1:  # 두 번째 묶음부터는 새 사실 없음
                data["facts"] = []
        else:
            facts = json.loads(str(variables["facts_json"]))
            assert set(facts[0]) == {"id", "category", "claim"}
            data = {"supports": [{"fact_id": f["id"], "sources": [urls[-1], "https://made-up.example.org/x"]}
                                 for f in facts]}
        schema.model_validate(data)
        return data


def test_research_corroborates_facts_across_batches(split_settings):
    split_settings.config["research"]["results_per_request"] = 5
    episode_dir = s01_topic.run(split_settings, topic="amazon-fc-associate", today=TODAY)
    llm = _SingleSourceLLM()
    episode = s02_research.run(episode_dir, split_settings, clients={"llm": llm, "search": MockSearchClient()})

    batches = llm.calls.count("research_from_results")
    assert llm.calls.count("research_corroborate") == batches > 1
    assert episode.stages["s02_research"].status == "done"  # 교차 확인 덕분에 G1 통과
    for fact in episode.facts:
        assert all("made-up" not in url for url in fact.sources)
        assert fact.confidence == "high" and fact.source_count >= 2


def test_chapter_words_follow_target():
    words = chapter_words(target_word_count(5))
    assert len(words) == len(CHAPTER_PLAN) == 9
    assert abs(sum(words) - target_word_count(5)) <= 9
    assert sum(w for _, _, w in CHAPTER_PLAN) == pytest.approx(1.0)


def test_script_is_written_chapter_by_chapter(split_settings):
    fixture = load_fixture("script.json")
    wrong_ids = json.loads(json.dumps(fixture["chapters"][1]))
    wrong_ids["id"] = "c99"
    for sentence in wrong_ids["sentences"]:
        sentence["id"] = "c01_s01"  # 모델이 id를 잘못 매긴 경우
    bad = json.loads(json.dumps(fixture["chapters"][2]))
    bad["sentences"][0]["text"] = "When I started, my first day was long."  # 1인칭 → 이 챕터만 다시 요청
    llm = ScriptedLLM(MockLLMClient(FIXTURES_DIR),
                      {"script_chapter": [None, wrong_ids, bad]})

    episode_dir = s01_topic.run(split_settings, topic="amazon-fc-associate", today=TODAY)
    episode = run_episode_stages(episode_dir, split_settings, stop="s04_factcheck", clients={"llm": llm})

    assert episode.stages["s03_script"].status == "done"
    assert "script" not in llm.calls
    assert llm.calls["script_chapter"] == 10 and llm.calls["script_meta"] == 1
    calls = llm.variables["script_chapter"]
    assert [c["chapter_number"] for c in calls] == [1, 2, 3, 3, 4, 5, 6, 7, 8, 9]
    assert calls[0]["previous_text"] == NO_PREVIOUS
    last_two = " ".join(s["text"] for s in fixture["chapters"][0]["sentences"][-2:])
    assert calls[1]["previous_text"] == last_two
    assert calls[2]["previous_violations"] == "없음" and "1인칭" in calls[3]["previous_violations"]

    assert [c.id for c in episode.chapters] == [f"c{i:02d}" for i in range(1, 10)]
    ids = [s.id for s in episode.all_sentences()]
    assert len(ids) == len(set(ids)) and all(s.id.startswith(c.id + "_s") for c in episode.chapters for s in c.sentences)
    assert episode.title_candidates == fixture["title_candidates"]
    # 메타 요청에는 완성된 대본 글이 들어간다
    assert fixture["chapters"][0]["sentences"][0]["text"] in llm.variables["script_meta"][0]["script_text"]


def test_script_holds_when_a_chapter_keeps_breaking_rules(split_settings):
    bad = json.loads(json.dumps(load_fixture("script.json")["chapters"][0]))
    bad["sentences"][0]["text"] = "I remember my first day."
    llm = ScriptedLLM(MockLLMClient(FIXTURES_DIR), {"script_chapter": [bad, bad]})
    episode_dir = s01_topic.run(split_settings, topic="amazon-fc-associate", today=TODAY)
    episode = run_episode_stages(episode_dir, split_settings, stop="s03_script", clients={"llm": llm})
    assert episode.stages["s03_script"].status == "held"
    assert llm.calls["script_chapter"] == 2  # 첫 챕터에서 멈춘다


def test_factcheck_is_chunked_with_cited_facts_only(split_settings):
    split_settings.rules.setdefault("factcheck", {})["sentences_per_request"] = 10
    llm = ScriptedLLM(MockLLMClient(FIXTURES_DIR))
    episode_dir = s01_topic.run(split_settings, topic="amazon-fc-associate", today=TODAY)
    episode = run_episode_stages(episode_dir, split_settings, stop="s04_factcheck", clients={"llm": llm})

    assert episode.stages["s04_factcheck"].status == "done"
    total = sum(len(c["sentences"]) for c in load_fixture("script.json")["chapters"])
    calls = llm.variables["factcheck"]
    assert len(calls) == -(-total // 10)
    for call in calls:
        sentences = json.loads(call["script_sentences_json"])
        assert len(sentences) <= 10
        cited = {fid for s in sentences for fid in s["fact_ids"]}
        assert {f["id"] for f in json.loads(call["facts_json"])} == cited
    assert all(json.loads(c["title_candidates_json"]) == [] for c in calls[:-1])
    assert json.loads(calls[-1]["title_candidates_json"])
    saved = json.loads((episode_dir / "research" / "factcheck.json").read_text(encoding="utf-8"))
    assert len(saved["sentence_verdicts"]) == total
