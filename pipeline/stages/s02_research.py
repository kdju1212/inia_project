from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path

from pipeline.clients.llm import NO_COMPANY
from pipeline.core.settings import Settings
from pipeline.schemas.episode import Episode, Fact
from pipeline.schemas.llm_outputs import ResearchOutput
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
G1_MAX_WEAK_CATEGORIES = 1  # high 사실이 없는 필수 카테고리가 2개 이상이면 보류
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
    """confidence=high 사실이 하나도 없는 필수 카테고리 목록."""
    strong = {f.category for f in facts if f.confidence == "high"}
    return [c for c in REQUIRED_CATEGORIES if c not in strong]


def check_gate_g1(facts: list[Fact]) -> None:
    weak = weak_categories(facts)
    if len(weak) > G1_MAX_WEAK_CATEGORIES:
        raise HoldError(f"G1: high 신뢰도 사실이 없는 필수 카테고리 {len(weak)}개 ({', '.join(weak)})")
    if weak:
        logger.warning("G1 통과, 단 high 사실이 없는 카테고리: %s", ", ".join(weak))


def run(
    episode_dir: Path,
    settings: Settings,
    *,
    force: bool = False,
    clients: Clients | None = None,
) -> Episode:
    llm = resolve_client("llm", settings, clients)
    max_searches = int(settings.config.get("research", {}).get("max_searches", 25))
    model = settings.config.get("models", {}).get("llm")

    def work(episode: Episode, ep_dir: Path, conn: sqlite3.Connection) -> None:
        raw = llm.complete_json(
            "research",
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
        cost_recorder(conn, settings, episode, STAGE, "llm").record_llm(getattr(llm, "last_usage", None))
        (ep_dir / "research" / "facts.json").write_text(
            json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        facts = validate_facts(ResearchOutput.model_validate(raw).facts)
        episode.facts = facts
        logger.info("사실 %d개 확보", len(facts))
        check_gate_g1(facts)

    return execute_stage(STAGE, episode_dir, settings, work, force=force)


app = stage_app(STAGE, run)

if __name__ == "__main__":
    app()
