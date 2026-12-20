from __future__ import annotations

import json
import logging
import re
import sqlite3
from pathlib import Path

from pipeline.clients.llm import NO_COMPANY
from pipeline.core.script_rules import facts_prompt_json, has_first_person
from pipeline.core.settings import Settings, prompt_name
from pipeline.schemas.episode import Chapter, Episode
from pipeline.schemas.llm_outputs import FactcheckOutput, SentenceVerdict
from pipeline.stages.base import (
    Clients,
    HoldError,
    cost_recorder,
    execute_stage,
    resolve_client,
)
from pipeline.stages.cli import stage_app

STAGE = "s04_factcheck"
RERUN_FROM = "s03_script"
GATE = "G2"
MAX_G2_RERUNS = 1
DEFAULT_SENTENCES_PER_REQUEST = 25  # 요청 나누기(llm_provider.split_requests)일 때 팩트체크 요청 하나의 문장 수

logger = logging.getLogger(__name__)

_NUMBER_TOKEN = re.compile(r"\d+(?:\.\d+)?")


def apply_verdicts(
    chapters: list[Chapter], verdicts: list[SentenceVerdict]
) -> tuple[list[Chapter], int, int]:
    """판정을 대본에 반영한다. (새 챕터 목록, 삭제 문장 수, 전체 문장 수)를 돌려준다.

    판정이 빠진 문장, 수정문 없는 soften, 수정문에 1인칭이 남은 soften은 보수적으로 삭제한다.
    """
    by_id = {v.sentence_id: v for v in verdicts}
    total = sum(len(c.sentences) for c in chapters)
    removed = 0
    new_chapters: list[Chapter] = []

    for chapter in chapters:
        kept = []
        for sentence in chapter.sentences:
            verdict = by_id.get(sentence.id)
            if verdict is None:
                logger.warning("판정 누락 문장 삭제: %s", sentence.id)
                removed += 1
                continue
            if verdict.verdict == "unsupported":
                logger.info("삭제: %s (%s)", sentence.id, verdict.reason or "")
                removed += 1
                continue
            if verdict.verdict == "soften":
                revised = (verdict.revised_text or "").strip()
                if not revised or has_first_person(revised):
                    logger.warning("사용할 수 없는 수정문이라 삭제: %s", sentence.id)
                    removed += 1
                    continue
                sentence = sentence.model_copy(update={"text": revised})
            kept.append(sentence)

        if kept:
            new_chapters.append(chapter.model_copy(update={"sentences": kept}))
        else:
            logger.warning("모든 문장이 삭제되어 챕터 제거: %s", chapter.id)

    unknown = set(by_id) - {s.id for c in chapters for s in c.sentences}
    if unknown:
        logger.warning("대본에 없는 문장 id 판정은 무시: %s", ", ".join(sorted(unknown)))
    return new_chapters, removed, total


def filter_titles(
    candidates: list[str],
    removed_by_llm: list[str],
    chapters: list[Chapter],
    banned_words: list[str],
    max_chars: int,
) -> list[str]:
    """금지어/길이 초과/팩트체커가 지적한 제목, 본문에 없는 숫자를 약속하는 제목을 뺀다."""
    removed_set = {t.strip().casefold() for t in removed_by_llm}
    body = " ".join([c.title for c in chapters] + [s.text for c in chapters for s in c.sentences])
    body_numbers = set(_NUMBER_TOKEN.findall(body))

    kept: list[str] = []
    for title in candidates:
        folded = title.casefold()
        if title.strip().casefold() in removed_set:
            reason = "팩트체커가 본문에 없는 약속으로 판정"
        elif any(word.casefold() in folded for word in banned_words):
            reason = "금지어 포함"
        elif len(title) > max_chars:
            reason = f"{max_chars}자 초과"
        elif not set(_NUMBER_TOKEN.findall(title)) <= body_numbers:
            reason = "본문에 없는 숫자를 약속"
        else:
            kept.append(title)
            continue
        logger.info("제목 후보 제거 (%s): %s", reason, title)
    return kept


def run(
    episode_dir: Path,
    settings: Settings,
    *,
    force: bool = False,
    clients: Clients | None = None,
) -> Episode:
    llm = resolve_client("llm", settings, clients)
    model = settings.config.get("models", {}).get("llm")
    rules = settings.rules
    max_ratio = float(rules.get("factcheck", {}).get("max_removed_ratio", 0.2))
    split = bool((settings.config.get("llm_provider") or {}).get("split_requests"))

    def work(episode: Episode, ep_dir: Path, conn: sqlite3.Connection) -> None:
        if not episode.chapters:
            raise ValueError("대본이 비어 있습니다. s03_script를 먼저 실행하세요.")

        sentences = [
            {"id": s.id, "text": s.text, "fact_ids": s.fact_ids} for s in episode.all_sentences()
        ]
        # 요청당 토큰 한도가 작은 무료 LLM이면 문장을 묶음으로 나눠 검사하고, 묶음마다 인용한 사실만 넣는다.
        chunk_size = int(rules.get("factcheck", {}).get("sentences_per_request", DEFAULT_SENTENCES_PER_REQUEST)) \
            if split else max(1, len(sentences))
        chunks = [sentences[i:i + chunk_size] for i in range(0, len(sentences), chunk_size)]
        llm_costs = cost_recorder(conn, settings, episode, STAGE, "llm")
        verdicts: list[dict] = []
        removed_titles: list[str] = []
        for number, chunk in enumerate(chunks, start=1):
            last = number == len(chunks)
            if split:
                cited = {fid for item in chunk for fid in item["fact_ids"]}
                facts = [f for f in episode.facts if f.id in cited]
            else:
                facts = episode.facts
            part = llm.complete_json(
                prompt_name("factcheck", episode.profile),
                {
                    "topic_slug": episode.topic_slug,
                    "job_title": episode.job_title,
                    "company": episode.company or NO_COMPANY,
                    "facts_json": facts_prompt_json(facts),
                    "script_sentences_json": json.dumps(chunk, ensure_ascii=False, separators=(",", ":")),
                    # 제목 후보는 마지막 묶음에서 한 번만 본다
                    "title_candidates_json": json.dumps(episode.title_candidates if last else [],
                                                        ensure_ascii=False),
                },
                FactcheckOutput,
                model=model,
            )
            llm_costs.record_llm(getattr(llm, "last_usage", None))
            ids = {item["id"] for item in chunk}
            verdicts += [v for v in part.get("sentence_verdicts") or [] if v.get("sentence_id") in ids]  # type: ignore[union-attr]
            if last:
                removed_titles = list(part.get("removed_title_candidates") or [])  # type: ignore[union-attr]
        if len(chunks) > 1:
            logger.info("팩트체크를 요청 %d번에 나눠 함", len(chunks))
        raw = {"sentence_verdicts": verdicts, "removed_title_candidates": removed_titles}
        (ep_dir / "research" / "factcheck.json").write_text(
            json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        result = FactcheckOutput.model_validate(raw)

        chapters, removed, total = apply_verdicts(episode.chapters, result.sentence_verdicts)
        ratio = removed / total if total else 1.0
        logger.info("팩트체크: %d/%d 문장 삭제 (비율 %.3f, 한도 %.3f)", removed, total, ratio, max_ratio)

        if ratio > max_ratio:
            retries = episode.gate_retries.get(GATE, 0)
            if retries < MAX_G2_RERUNS:
                episode.gate_retries[GATE] = retries + 1
                episode.rerun_request = RERUN_FROM
                raise HoldError(
                    f"{GATE}: 삭제 비율 {ratio:.2f} > {max_ratio:.2f}, {RERUN_FROM}부터 재실행 요청"
                )
            raise HoldError(f"{GATE}: 재실행 후에도 삭제 비율 {ratio:.2f} > {max_ratio:.2f}")

        titles = filter_titles(
            episode.title_candidates,
            result.removed_title_candidates,
            chapters,
            list(rules.get("banned_title_words", [])),
            int(rules.get("title_max_chars", 70)),
        )
        if not titles:
            raise HoldError("팩트체크 후 남은 제목 후보가 없음")

        episode.chapters = chapters
        episode.title_candidates = titles

    return execute_stage(STAGE, episode_dir, settings, work, force=force)


app = stage_app(STAGE, run)

if __name__ == "__main__":
    app()
