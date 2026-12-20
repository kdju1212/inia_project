from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from pipeline.clients.llm import NO_COMPANY
from pipeline.clients.search import SearchResult
from pipeline.core.settings import Settings, prompt_name
from pipeline.schemas.episode import Episode, Fact
from pipeline.schemas.llm_outputs import CorroborationOutput, ResearchOutput
from pipeline.stages.base import (
    Clients,
    HoldError,
    cost_recorder,
    execute_stage,
    resolve_client,
)
from pipeline.stages.cli import stage_app

STAGE = "s02_research"
REQUIRED_CATEGORIES = (
    "prep",
    "arrival",
    "orientation",
    "tasks",
    "breaks",
    "end_of_shift",
    "mistakes",
)
G1_MAX_WEAK_CATEGORIES = 1  # 근거 있는(medium 이상) 사실이 없는 필수 카테고리가 2개 이상이면 보류
USABLE_CONFIDENCE = ("high", "medium")
DEFAULT_MIN_FACTS = 3  # 숏츠(주제 자유) 형식: 사실이 이보다 적으면 보류
DEFAULT_RESULTS_PER_REQUEST = 8  # 요청 나누기(llm_provider.split_requests)일 때 요청 하나에 넣는 검색 결과 수
MAX_CLAIM_CHARS = 400  # 원문 장문 인용 저장 방지

logger = logging.getLogger(__name__)


def validate_facts(facts: list[Fact]) -> list[Fact]:
    """중복 id는 오류, 출처가 없거나 장문 인용인 사실은 버리고 나머지를 돌려준다."""
    seen: set[str] = set()
    for fact in facts:
        if fact.id in seen:
            raise ValueError(f"리서치 결과에 중복된 fact id: {fact.id}")
        seen.add(fact.id)

    kept: list[Fact] = []
    for fact in facts:
        if not [s for s in fact.sources if s.strip()]:
            logger.warning("출처 없는 사실 제외: %s", fact.id)
            continue
        if len(fact.claim) > MAX_CLAIM_CHARS:
            logger.warning("요약되지 않은 장문 사실 제외: %s (%d자)", fact.id, len(fact.claim))
            continue
        kept.append(fact)
    return kept


def weak_categories(facts: list[Fact]) -> list[str]:
    """근거 있는(confidence high 또는 medium) 사실이 하나도 없는 필수 카테고리 목록.
    medium = 실제 검색 결과 1곳에서 확인한 사실. low는 세지 않는다."""
    covered = {f.category for f in facts if f.confidence in USABLE_CONFIDENCE}
    return [c for c in REQUIRED_CATEGORIES if c not in covered]


def unconfirmed_categories(facts: list[Fact]) -> list[str]:
    """서로 다른 사이트 2곳에서 확인한(high) 사실이 없는 필수 카테고리 목록 (경고용)."""
    strong = {f.category for f in facts if f.confidence == "high"}
    return [c for c in REQUIRED_CATEGORIES if c not in strong]


def check_gate_g1(facts: list[Fact], max_weak: int = G1_MAX_WEAK_CATEGORIES) -> None:
    weak = weak_categories(facts)
    if len(weak) > max_weak:
        raise HoldError(f"G1: 근거 있는 사실이 없는 필수 카테고리 {len(weak)}개 ({', '.join(weak)})")
    if weak:
        logger.warning("G1 통과, 단 근거 있는 사실이 없는 카테고리: %s", ", ".join(weak))
    unconfirmed = unconfirmed_categories(facts)
    if unconfirmed:
        logger.warning("사이트 2곳에서 확인한(high) 사실이 없는 카테고리 %d개: %s",
                       len(unconfirmed), ", ".join(unconfirmed))


def split_requests(settings: Settings) -> bool:
    """요청당 토큰 한도가 작은 무료 LLM(Groq 등)이면 큰 요청을 여러 번으로 나눈다 (config.yaml)."""
    return bool((settings.config.get("llm_provider") or {}).get("split_requests"))


def merge_facts(batches: list[list[dict]]) -> list[dict]:
    """여러 요청에서 나온 사실을 합친다. 같은 내용(대소문자·공백 무시)은 하나만 남기고 id를 f01부터 다시 매긴다."""
    seen: set[str] = set()
    merged: list[dict] = []
    for batch in batches:
        for fact in batch:
            key = " ".join(str(fact.get("claim", "")).casefold().split())
            if not key or key in seen:
                continue
            seen.add(key)
            merged.append({**fact, "id": f"f{len(merged) + 1:02d}"})
    return merged


def apply_supports(facts: list[dict], supports: list[dict], allowed_urls: set[str]) -> int:
    """교차 확인 응답의 URL을 사실의 출처에 더한다. 이 묶음의 검색 결과에 있는 URL만 받는다.
    새로 더한 출처 수를 돌려준다. 신뢰도(high/medium)는 나중에 출처 도메인 수로 다시 정한다."""
    by_id = {str(f.get("id")): f for f in facts}
    added = 0
    for support in supports:
        fact = by_id.get(str(support.get("fact_id")))
        if fact is None:
            continue
        sources = [str(u) for u in fact.get("sources") or []]
        for url in support.get("sources") or []:
            url = str(url).strip()
            if url in allowed_urls and url not in sources:
                sources.append(url)
                added += 1
        fact["sources"] = sources
    return added


def corroboration_facts_json(facts: list[dict]) -> str:
    """교차 확인 요청에 넣을 사실 목록 (토큰을 아끼려고 id, 카테고리, 문장만)."""
    return json.dumps(
        [{"id": f.get("id"), "category": f.get("category"), "claim": f.get("claim")} for f in facts],
        ensure_ascii=False,
    )


def check_gate_short(facts: list[Fact], min_facts: int = DEFAULT_MIN_FACTS) -> None:
    """숏츠는 정해진 카테고리가 없으므로, 쓸 만한(low가 아닌) 사실 수만 본다."""
    usable = [f for f in facts if f.confidence != "low"]
    if len(usable) < min_facts:
        raise HoldError(f"G1: 근거 있는 사실이 {len(usable)}개뿐 (최소 {min_facts}개)")


def build_queries(templates: list[str], job_title: str, company: str | None) -> list[str]:
    """config의 검색어 템플릿에 직무/회사명을 넣고, 공백 정리와 중복 제거를 한다."""
    if company and company.lower() in job_title.lower():
        company = None  # "Amazon Warehouse Associate"처럼 직무명에 회사명이 이미 있으면 한 번만 쓴다
    queries: list[str] = []
    for template in templates:
        query = " ".join(template.format(job=job_title, company=company or "").split())
        if query and query not in queries:
            queries.append(query)
    return queries


def gather_search_results(
    search: Any, queries: list[str], per_query: int
) -> list[SearchResult]:
    """검색어마다 검색하고 URL 기준으로 중복을 없앤 결과 목록을 돌려준다."""
    seen: set[str] = set()
    results: list[SearchResult] = []
    for query in queries:
        for result in search.search(query, max_results=per_query):
            if result.url in seen:
                continue
            seen.add(result.url)
            results.append(result)
    return results


def format_search_results(results: list[SearchResult], max_chars: int = 1200) -> str:
    return "\n\n".join(
        f"[{i}] {r.title}\n{r.url}\n{r.content[:max_chars]}" for i, r in enumerate(results, start=1)
    )


def run(
    episode_dir: Path,
    settings: Settings,
    *,
    force: bool = False,
    clients: Clients | None = None,
) -> Episode:
    llm = resolve_client("llm", settings, clients)
    research_cfg = settings.config.get("research", {})
    max_searches = int(research_cfg.get("max_searches", 25))
    model = settings.config.get("models", {}).get("llm")

    # 웹 검색 도구가 없는 LLM이면 search 클라이언트로 먼저 검색한다.
    # 단, 검색 키가 없어 목 검색이 될 상황에서 실제 LLM에 가짜 결과를 넣으면 안 되므로 그때는 검색을 생략한다.
    use_search_client = not getattr(llm, "supports_web_search", True)
    if use_search_client and settings.is_mock("search") and not settings.is_mock("llm"):
        logger.warning(
            "LLM에 웹 검색 도구가 없고 TAVILY_API_KEY도 없습니다. 검색 없이 모델 지식으로만 리서치하므로 "
            "facts.json을 직접 확인해야 합니다."
        )
        use_search_client = False

    def work(episode: Episode, ep_dir: Path, conn: sqlite3.Connection) -> None:
        if use_search_client:
            search = resolve_client("search", settings, clients)
            queries = build_queries(
                list(research_cfg.get("search_queries") or []), episode.job_title, episode.company
            )[:max_searches]
            per_query = int(research_cfg.get("results_per_query", 5))
            before = getattr(search, "searches", 0)
            try:
                results = gather_search_results(search, queries, per_query)
            finally:
                cost_recorder(conn, settings, episode, STAGE, "search").record(
                    "tavily", None, "searches", getattr(search, "searches", 0) - before
                )
            (ep_dir / "research").mkdir(parents=True, exist_ok=True)
            (ep_dir / "research" / "search_results.json").write_text(
                json.dumps({"queries": queries, "results": [r.to_dict() for r in results]},
                           ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            if not results:
                raise HoldError("G1: 검색 결과가 하나도 없습니다")
            per_request = (int(research_cfg.get("results_per_request", DEFAULT_RESULTS_PER_REQUEST))
                           if split_requests(settings) else len(results))
            batches = [results[i:i + per_request] for i in range(0, len(results), per_request)]
            logger.info("검색 %d회, 결과 %d개를 리서치 요청 %d번에 나눠 넣음", len(queries), len(results), len(batches))
            llm_costs = cost_recorder(conn, settings, episode, STAGE, "llm")
            fact_batches: list[list[dict]] = []
            for batch in batches:
                part = llm.complete_json(
                    prompt_name("research_from_results", episode.profile),
                    {
                        "topic_slug": episode.topic_slug,
                        "job_title": episode.job_title,
                        "company": episode.company or NO_COMPANY,
                        "search_results": format_search_results(
                            batch, int(research_cfg.get("result_chars", 1200))
                        ),
                    },
                    ResearchOutput,
                    model=model,
                )
                llm_costs.record_llm(getattr(llm, "last_usage", None))
                fact_batches.append(list(part.get("facts") or []))  # type: ignore[union-attr]
            merged = merge_facts(fact_batches)
            if len(batches) > 1 and not episode.is_short and merged:
                # 묶음마다 따로 뽑으면 다른 사이트의 같은 내용이 서로 이어지지 않아 high 사실이 거의 안 나온다.
                # 모든 사실을 각 묶음의 검색 결과와 다시 대조해, 뒷받침하는 URL을 출처에 더한다.
                facts_json = corroboration_facts_json(merged)
                added = 0
                for batch in batches:
                    found = llm.complete_json(
                        "research_corroborate",
                        {
                            "job_title": episode.job_title,
                            "company": episode.company or NO_COMPANY,
                            "facts_json": facts_json,
                            "search_results": format_search_results(
                                batch, int(research_cfg.get("result_chars", 1200))
                            ),
                        },
                        CorroborationOutput,
                        model=model,
                    )
                    llm_costs.record_llm(getattr(llm, "last_usage", None))
                    added += apply_supports(
                        merged, list(found.get("supports") or []),  # type: ignore[union-attr]
                        {r.url for r in batch},
                    )
                logger.info("교차 확인: 사실 %d개에 출처 %d개 추가", len(merged), added)
            raw = {"facts": merged}
        else:
            raw = llm.complete_json(
                prompt_name("research", episode.profile),
                {
                    "topic_slug": episode.topic_slug,
                    "job_title": episode.job_title,
                    "company": episode.company or NO_COMPANY,
                    "max_searches": max_searches,
                },
                ResearchOutput,
                model=model,
                web_search=True,
                max_searches=max_searches,
            )
        if not use_search_client:
            cost_recorder(conn, settings, episode, STAGE, "llm").record_llm(getattr(llm, "last_usage", None))
        (ep_dir / "research").mkdir(parents=True, exist_ok=True)
        (ep_dir / "research" / "facts.json").write_text(
            json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        facts = validate_facts(ResearchOutput.model_validate(raw).facts)
        if use_search_client:
            facts = drop_unknown_sources(facts, {r.url for r in results})
        episode.facts = facts
        logger.info("사실 %d개 확보", len(facts))
        if episode.is_short:
            check_gate_short(facts, int(research_cfg.get("min_facts", DEFAULT_MIN_FACTS)))
            return
        for category in REQUIRED_CATEGORIES:
            in_cat = [f for f in facts if f.category == category]
            logger.info("  %s: %d개 (high %d개)", category, len(in_cat),
                        sum(f.confidence == "high" for f in in_cat))
        max_weak = int(research_cfg.get("g1_max_weak_categories", G1_MAX_WEAK_CATEGORIES))
        if max_weak != G1_MAX_WEAK_CATEGORIES:
            logger.warning("G1 기준이 기본값(%d)이 아닌 %d로 설정되어 있습니다 (테스트용).", G1_MAX_WEAK_CATEGORIES, max_weak)
        check_gate_g1(facts, max_weak)

    return execute_stage(STAGE, episode_dir, settings, work, force=force)


def _norm_url(url: str) -> str:
    return url.strip().rstrip("/")


def drop_unknown_sources(facts: list[Fact], known_urls: set[str]) -> list[Fact]:
    """검색 결과에 없던 URL(모델이 지어낸 출처)을 지우고, 남은 출처가 없는 사실은 버린다."""
    known = {_norm_url(u) for u in known_urls}
    kept: list[Fact] = []
    for fact in facts:
        sources = [s for s in fact.sources if _norm_url(s) in known]
        if not sources:
            logger.warning("검색 결과에 없는 출처만 가진 사실 제외: %s", fact.id)
            continue
        if len(sources) != len(fact.sources):
            logger.warning("검색 결과에 없는 출처 제거: %s", fact.id)
        fact = fact.model_copy(update={"sources": sources, "source_count": len(sources)})
        kept.append(_confidence_from_sources(fact))
    return kept


def _domain(url: str) -> str:
    host = urlparse(url.strip()).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def _confidence_from_sources(fact: Fact) -> Fact:
    """출처가 모두 실제 검색 결과일 때 프롬프트 규칙을 코드로 적용한다:
    서로 다른 사이트 2곳 이상이면 high, 1곳이면 medium. 모델이 low로 본 것은 그대로 둔다."""
    if fact.confidence == "low":
        return fact
    domains = {_domain(s) for s in fact.sources if _domain(s)}
    confidence = "high" if len(domains) >= 2 else "medium"
    if confidence != fact.confidence:
        fact = fact.model_copy(update={"confidence": confidence})
    return fact


app = stage_app(STAGE, run)

if __name__ == "__main__":
    app()
