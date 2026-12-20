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
from pipeline.schemas.llm_outputs import ScriptOutput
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

logger = logging.getLogger(__name__)


def _format_violations(violations: list[str]) -> str:
    return "\n".join(f"- {v}" for v in violations)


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

    def work(episode: Episode, ep_dir: Path, conn: sqlite3.Connection) -> None:
        if not episode.facts:
            raise ValueError("facts가 비어 있습니다. s02_research를 먼저 실행하세요.")

        costs = cost_recorder(conn, settings, episode, STAGE, "llm")
        script = request(episode, NO_VIOLATIONS, costs)
        violations = check(episode, script)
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
