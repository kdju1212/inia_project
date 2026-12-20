"""웹 검색 도구가 없는 LLM + search 클라이언트 리서치 경로. 네트워크 호출과 과금은 없다."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from pipeline.clients import get_client
from pipeline.clients._retry import HTTPStatusError
from pipeline.clients.llm import LLMUsage
from pipeline.clients.mock.search import MockSearchClient
from pipeline.clients.search import TAVILY_URL, SearchResult, TavilySearchClient
from pipeline.core.costs import _compute_usd
from pipeline.core.episode_io import load_episode
from pipeline.stages import s01_topic, s02_research
from pipeline.stages.s02_research import build_queries, drop_unknown_sources, gather_search_results

from conftest import load_fixture

TODAY = date(2026, 12, 13)


# ---------- Tavily 클라이언트 ----------


class _Resp:
    def __init__(self, status: int, body: dict):
        self.status_code = status
        self._body = body
        self.text = json.dumps(body)

    def json(self) -> dict:
        return self._body


class _Session:
    def __init__(self, *responses: _Resp):
        self.responses = list(responses)
        self.calls: list[dict] = []

    def post(self, url, headers=None, json=None, timeout=None):  # noqa: A002
        self.calls.append({"url": url, "headers": headers, "json": json})
        return self.responses.pop(0)


def test_tavily_search_parses_results_and_counts_searches():
    session = _Session(_Resp(200, {"results": [
        {"title": " A ", "url": "https://a.test/x", "content": "x" * 5000},
        {"title": "no url", "url": "", "content": "skip"},
    ]}))
    client = TavilySearchClient("tvly-secret", session=session)
    results = client.search("amazon first day", max_results=3)
    assert results == [SearchResult(title="A", url="https://a.test/x", content="x" * 1200)]
    assert client.searches == 1
    call = session.calls[0]
    assert call["url"] == TAVILY_URL
    assert call["headers"]["Authorization"] == "Bearer tvly-secret"
    assert call["json"] == {"query": "amazon first day", "max_results": 3, "search_depth": "basic"}


def test_tavily_auth_error_not_retried_and_key_hidden():
    session = _Session(_Resp(401, {"detail": "invalid key tvly-secret"}))
    with pytest.raises(HTTPStatusError) as err:
        TavilySearchClient("tvly-secret", session=session).search("q")
    assert len(session.calls) == 1
    assert "tvly-secret" not in str(err.value)


def test_search_factory_and_cost(mock_settings, monkeypatch):
    assert isinstance(get_client("search", mock_settings), MockSearchClient)
    pricing = {"tavily": {"per_search_usd": 0.01}}
    assert _compute_usd(pricing, "tavily", None, "searches", 8) == pytest.approx(0.08)


# ---------- 검색어와 결과 정리 ----------


def test_build_queries_fills_placeholders_and_dedupes():
    templates = ["{company} {job} first day", "{company} {job} first day", "{job} breaks"]
    assert build_queries(templates, "CNA", None) == ["CNA first day", "CNA breaks"]
    assert build_queries(templates[:1], "Associate", "Amazon") == ["Amazon Associate first day"]
    assert build_queries(templates[:1], "Amazon Warehouse Associate", "Amazon") == ["Amazon Warehouse Associate first day"]


def test_gather_dedupes_by_url():
    class _S:
        searches = 0

        def search(self, query, max_results=5):
            self.searches += 1
            return [SearchResult("t", "https://same.test", "c"), SearchResult("t", f"https://{query}.test", "c")]

    results = gather_search_results(_S(), ["a", "b"], 5)
    assert [r.url for r in results] == ["https://same.test", "https://a.test", "https://b.test"]


def test_drop_unknown_sources_removes_invented_urls():
    from pipeline.schemas.episode import Fact

    facts = [
        Fact(id="f1", claim="ok", category="prep", sources=["https://a.test/", "https://made-up.test"],
             source_count=2, confidence="high", varies_by_location=False),
        Fact(id="f2", claim="bad", category="prep", sources=["https://made-up.test"],
             source_count=1, confidence="high", varies_by_location=False),
    ]
    kept = drop_unknown_sources(facts, {"https://a.test"})
    assert [f.id for f in kept] == ["f1"]
    assert kept[0].sources == ["https://a.test/"] and kept[0].source_count == 1


# ---------- s02 단계: 검색 도구 없는 LLM ----------


class _NoSearchLLM:
    """웹 검색 도구가 없는 LLM 흉내. 받은 검색 결과 URL을 출처로 쓰는 픽스처 사실을 돌려준다."""

    supports_web_search = False

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict, dict]] = []
        self.last_usage: LLMUsage | None = None

    def complete_json(self, prompt_name, variables, schema, model=None, web_search=False, max_searches=0, images=None):
        self.calls.append((prompt_name, variables, {"web_search": web_search}))
        data = load_fixture("facts.json")
        if prompt_name == "research_from_results":
            urls = [line for line in str(variables["search_results"]).splitlines() if line.startswith("https://")]
            for i, fact in enumerate(data["facts"]):
                fact["sources"] = [urls[i % len(urls)], urls[(i + 1) % len(urls)]]
                fact["source_count"] = 2
        self.last_usage = LLMUsage(model="groq-model", input_tokens=10, output_tokens=10)
        schema.model_validate(data)
        return data


def test_s02_uses_search_client_when_llm_has_no_web_search(mock_settings):
    episode_dir = s01_topic.run(mock_settings, topic="amazon-fc-associate", today=TODAY)
    llm, search = _NoSearchLLM(), MockSearchClient()
    episode = s02_research.run(episode_dir, mock_settings, clients={"llm": llm, "search": search})

    assert episode.stages["s02_research"].status == "done"
    prompt_name, variables, opts = llm.calls[0]
    assert prompt_name == "research_from_results"
    assert opts["web_search"] is False
    assert "https://source1.example.com/mock/1" in variables["search_results"]
    assert len(search.queries) == len(mock_settings.config["research"]["search_queries"])
    assert all("Amazon" in q and "Amazon Amazon" not in q for q in search.queries)
    saved = json.loads((episode_dir / "research" / "search_results.json").read_text(encoding="utf-8"))
    assert saved["queries"] == search.queries and saved["results"]
    assert load_episode(episode_dir).facts  # 출처가 모두 검색 결과 URL이라 사실이 남는다


def test_s02_holds_when_search_returns_nothing(mock_settings):
    class _Empty(MockSearchClient):
        def search(self, query, max_results=5):
            self.searches += 1
            return []

    episode_dir = s01_topic.run(mock_settings, topic="amazon-fc-associate", today=TODAY)
    episode = s02_research.run(episode_dir, mock_settings, clients={"llm": _NoSearchLLM(), "search": _Empty()})
    assert episode.stages["s02_research"].status == "held"


def test_s02_skips_mock_search_when_llm_is_real(mock_settings):
    """실제 LLM인데 검색 키가 없으면 가짜 검색 결과를 넣지 않고 기존 경로(경고)로 간다."""
    mock_settings.mock_all = False
    mock_settings.mock_providers = {**mock_settings.mock_providers, "llm": False, "search": True}
    llm = _NoSearchLLM()
    episode_dir = s01_topic.run(mock_settings, topic="amazon-fc-associate", today=TODAY)
    s02_research.run(episode_dir, mock_settings, clients={"llm": llm, "search": MockSearchClient()})
    assert llm.calls[0][0] == "research"
    assert llm.calls[0][2]["web_search"] is True


def test_mock_llm_keeps_native_research_path(mock_settings):
    search = MockSearchClient()
    episode_dir = s01_topic.run(mock_settings, topic="amazon-fc-associate", today=TODAY)
    episode = s02_research.run(episode_dir, mock_settings, clients={"search": search})
    assert episode.stages["s02_research"].status == "done"
    assert search.queries == []


def test_format_search_results_truncates_content():
    from pipeline.stages.s02_research import format_search_results

    text = format_search_results([SearchResult("t", "https://a.test", "x" * 50)], max_chars=10)
    assert "x" * 10 in text and "x" * 11 not in text


def test_confidence_recomputed_from_distinct_domains():
    from pipeline.schemas.episode import Fact

    def fact(fid, sources, conf):
        return Fact(id=fid, claim="c", category="prep", sources=sources, source_count=len(sources),
                    confidence=conf, varies_by_location=False)

    known = {"https://www.a.test/1", "https://a.test/2", "https://b.test/1"}
    kept = drop_unknown_sources([
        fact("two_domains", ["https://www.a.test/1", "https://b.test/1"], "medium"),
        fact("same_domain", ["https://www.a.test/1", "https://a.test/2"], "high"),
        fact("model_low", ["https://www.a.test/1", "https://b.test/1"], "low"),
    ], known)
    assert {f.id: f.confidence for f in kept} == {"two_domains": "high", "same_domain": "medium", "model_low": "low"}


def test_g1_threshold_is_configurable():
    from pipeline.schemas.episode import Fact
    from pipeline.stages.base import HoldError
    from pipeline.stages.s02_research import check_gate_g1

    facts = [Fact(id="f1", claim="c", category="prep", sources=["https://a.test"], source_count=1,
                  confidence="medium", varies_by_location=False)]
    with pytest.raises(HoldError):
        check_gate_g1(facts)
    check_gate_g1(facts, max_weak=7)
