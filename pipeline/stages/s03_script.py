from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path

from pydantic import ValidationError

from pipeline.clients.llm import NO_COMPANY
from pipeline.core.costs import CostRecorder
from pipeline.core.script_rules import (
    facts_prompt_json,
    script_violations,
    spoken_chars,
    target_word_count,
    unhedged_location_sentences,
)
from pipeline.core.settings import Settings, prompt_name
from pipeline.schemas.episode import Episode
from pipeline.schemas.episode import Chapter
from pipeline.schemas.llm_outputs import ScriptMetaOutput, ScriptOutput
from pipeline.stages.base import (
    Clients,
    HoldError,
    cost_recorder,
    execute_stage,
    resolve_client,
)
from pipeline.stages.cli import stage_app

STAGE = "s03_script"
NO_VIOLATIONS = "없음"
NO_PREVIOUS = "없음 (첫 챕터)"

# 롱폼 고정 구조 (prompts/script.md와 같은 순서): (이름, 할 일, 전체 분량 중 비율)
CHAPTER_PLAN: tuple[tuple[str, str, float], ...] = (
    ("Hook", "first 10-20 seconds that make the viewer want to keep watching; preview what they'll learn", 0.05),
    ("Night before (prep)", "what to prepare, pack and check the night before", 0.11),
    ("Arrival", "getting there, where to go, checking in", 0.11),
    ("Orientation", "what orientation or training usually looks like", 0.13),
    ("First tasks", "the first real tasks and how they are taught", 0.15),
    ("Breaks & food", "breaks, food and water", 0.10),
    ("End of shift", "how the shift ends and clocking out", 0.10),
    ("Top 5 first-day mistakes", "five common first-day mistakes and how to avoid each", 0.18),
    ("Outro", "short encouraging wrap-up and reminder that details vary by location", 0.07),
)

logger = logging.getLogger(__name__)


def _format_violations(violations: list[str]) -> str:
    return "\n".join(f"- {v}" for v in violations)


def chapter_plan_text() -> str:
    return "\n".join(f"{i}. {name}: {goal}" for i, (name, goal, _) in enumerate(CHAPTER_PLAN, start=1))


def chapter_words(target_words: int) -> list[int]:
    return [max(20, round(target_words * weight)) for _, _, weight in CHAPTER_PLAN]


def renumber_chapter(chapter: Chapter, chapter_id: str) -> Chapter:
    """모델이 id를 잘못 매겨도 cNN / cNN_sMM 순서로 맞춘다 (챕터를 나눠 받으므로 중복을 막는다)."""
    sentences = [s.model_copy(update={"id": f"{chapter_id}_s{i:02d}"})
                 for i, s in enumerate(chapter.sentences, start=1)]
    return chapter.model_copy(update={"id": chapter_id, "sentences": sentences})


def script_text(chapters: list[Chapter]) -> str:
    return "\n\n".join(f"## {c.title}\n" + "\n".join(s.text for s in c.sentences) for c in chapters)


def run(
    episode_dir: Path,
    settings: Settings,
    *,
    force: bool = False,
    clients: Clients | None = None,
) -> Episode:
    llm = resolve_client("llm", settings, clients)
    script_cfg = settings.config.get("script", {})
    model = settings.config.get("models", {}).get("llm")
    target_minutes = float(script_cfg.get("target_minutes", 12))
    split = bool((settings.config.get("llm_provider") or {}).get("split_requests"))

    def check(episode: Episode, script: ScriptOutput) -> list[str]:
        if episode.is_short:
            return script_violations(
                script.chapters, episode.facts,
                section_range=(int(script_cfg.get("min_sections", 3)), int(script_cfg.get("max_sections", 6))),
                char_range=(int(script_cfg.get("min_chars", 170)), int(script_cfg.get("max_chars", 320))),
            )
        return script_violations(script.chapters, episode.facts)

    def request(episode: Episode, previous_violations: str, costs: CostRecorder) -> ScriptOutput:
        name = prompt_name("script", episode.profile)
        variables: dict[str, object] = {
            "topic_slug": episode.topic_slug,
            "job_title": episode.job_title,
            "company": episode.company or NO_COMPANY,
            "target_minutes": script_cfg.get("target_minutes", 12),
            "target_word_count": target_word_count(target_minutes),
            "hook_seconds": script_cfg.get("hook_seconds", 15),
            "tone": script_cfg.get("tone", ""),
            "facts_json": facts_prompt_json(episode.facts),
            "previous_violations": previous_violations,
        }
        if episode.is_short:
            variables.update({
                key: script_cfg.get(key, default)
                for key, default in (("target_seconds", 45), ("min_chars", 170), ("max_chars", 320),
                                     ("min_sections", 3), ("max_sections", 6))
            })
        try:
            raw = llm.complete_json(name, variables, ScriptOutput, model=model)
        except (ValidationError, ValueError) as exc:
            costs.record_llm(getattr(llm, "last_usage", None))
            logger.warning("대본 응답 파싱 실패, 1회 재시도: %s", exc)
            raw = llm.complete_json(name, variables, ScriptOutput, model=model)
        costs.record_llm(getattr(llm, "last_usage", None))
        return ScriptOutput.model_validate(raw)

    def request_chapter(episode: Episode, index: int, previous_text: str, previous_violations: str,
                        costs: CostRecorder) -> Chapter:
        name, goal, _ = CHAPTER_PLAN[index]
        chapter_id = f"c{index + 1:02d}"
        variables: dict[str, object] = {
            "topic_slug": episode.topic_slug,
            "job_title": episode.job_title,
            "company": episode.company or NO_COMPANY,
            "target_minutes": script_cfg.get("target_minutes", 12),
            "tone": script_cfg.get("tone", ""),
            "chapter_plan": chapter_plan_text(),
            "chapter_number": index + 1,
            "chapter_name": name,
            "chapter_goal": goal,
            "chapter_id": chapter_id,
            "chapter_words": chapter_words(target_word_count(target_minutes))[index],
            "previous_text": previous_text,
            "facts_json": facts_prompt_json(episode.facts),
            "previous_violations": previous_violations,
        }
        try:
            raw = llm.complete_json("script_chapter", variables, Chapter, model=model)
        except (ValidationError, ValueError) as exc:
            costs.record_llm(getattr(llm, "last_usage", None))
            logger.warning("%s 응답 파싱 실패, 1회 재시도: %s", chapter_id, exc)
            raw = llm.complete_json("script_chapter", variables, Chapter, model=model)
        costs.record_llm(getattr(llm, "last_usage", None))
        return renumber_chapter(Chapter.model_validate(raw), chapter_id)

    def request_split(episode: Episode, ep_dir: Path, costs: CostRecorder) -> ScriptOutput:
        """요청당 토큰 한도가 작은 무료 LLM용: 챕터마다 따로 쓰고, 규칙 위반이 있는 챕터만 한 번 다시 쓴다."""
        chapters: list[Chapter] = []
        for index in range(len(CHAPTER_PLAN)):
            previous = " ".join(s.text for s in chapters[-1].sentences[-2:]) if chapters else NO_PREVIOUS
            chapter = request_chapter(episode, index, previous, NO_VIOLATIONS, costs)
            violations = script_violations([chapter], episode.facts, section_range=(1, 1))
            if violations:
                logger.warning("%s 규칙 위반 %d건, 위반 목록을 붙여 1회 재요청", chapter.id, len(violations))
                chapter = request_chapter(episode, index, previous, _format_violations(violations), costs)
                violations = script_violations([chapter], episode.facts, section_range=(1, 1))
                if violations:
                    (ep_dir / "research" / "script_violations.txt").write_text(
                        _format_violations(violations), encoding="utf-8"
                    )
                    raise HoldError(f"대본 규칙 위반이 재요청 후에도 {len(violations)}건 남음: {violations[0]}")
            logger.info("%s 완료: 문장 %d개, %d단어", chapter.id, len(chapter.sentences),
                        sum(len(s.text.split()) for s in chapter.sentences))
            chapters.append(chapter)

        raw = llm.complete_json(
            "script_meta",
            {"topic_slug": episode.topic_slug, "job_title": episode.job_title,
             "company": episode.company or NO_COMPANY, "script_text": script_text(chapters)},
            ScriptMetaOutput,
            model=model,
        )
        costs.record_llm(getattr(llm, "last_usage", None))
        meta = ScriptMetaOutput.model_validate(raw)
        return ScriptOutput(chapters=chapters, title_candidates=meta.title_candidates,
                            description=meta.description, tags=meta.tags)

    def work(episode: Episode, ep_dir: Path, conn: sqlite3.Connection) -> None:
        if not episode.facts:
            raise ValueError("facts가 비어 있습니다. s02_research를 먼저 실행하세요.")

        costs = cost_recorder(conn, settings, episode, STAGE, "llm")
        if split and not episode.is_short:
            script = request_split(episode, ep_dir, costs)
        else:
            script = request(episode, NO_VIOLATIONS, costs)
        violations = check(episode, script)
        if violations and split and not episode.is_short:
            # 챕터별로 이미 한 번씩 고쳐 받았다. 전체를 한 번에 다시 요청하면 무료 한도를 넘으므로 보류한다.
            raise HoldError(f"대본 규칙 위반 {len(violations)}건: {violations[0]}")
        if violations:
            logger.warning("대본 규칙 위반 %d건, 위반 목록을 붙여 1회 재요청", len(violations))
            script = request(episode, _format_violations(violations), costs)
            violations = check(episode, script)
            if violations:
                (ep_dir / "research" / "script_violations.txt").write_text(
                    _format_violations(violations), encoding="utf-8"
                )
                raise HoldError(
                    f"대본 규칙 위반이 재요청 후에도 {len(violations)}건 남음: {violations[0]}"
                )

        unhedged = unhedged_location_sentences(script.chapters, episode.facts)
        if unhedged:
            logger.warning("지점별 차이 완화 표현이 없는 문장(팩트체크에서 확인): %s", ", ".join(unhedged))

        episode.chapters = script.chapters
        episode.title_candidates = script.title_candidates
        episode.description = script.description
        episode.tags = script.tags

        if episode.is_short:
            logger.info("대본 완료: 구간 %d개, 문장 %d개, %d자 (공백 제외)",
                        len(script.chapters), len(episode.all_sentences()), spoken_chars(script.chapters))
            return
        words = sum(len(s.text.split()) for s in episode.all_sentences())
        logger.info(
            "대본 완료: 챕터 %d개, 문장 %d개, %d단어 (목표 %d단어)",
            len(script.chapters),
            len(episode.all_sentences()),
            words,
            target_word_count(target_minutes),
        )

    return execute_stage(STAGE, episode_dir, settings, work, force=force)


app = stage_app(STAGE, run)

if __name__ == "__main__":
    app()
