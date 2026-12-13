from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path

from pipeline.core.alignment import Span, sentence_spans, validate_monotonic
from pipeline.core.settings import Settings
from pipeline.schemas.episode import Episode
from pipeline.stages.base import Clients, cost_recorder, execute_stage, resolve_client
from pipeline.stages.cli import stage_app

STAGE = "s05_tts"

logger = logging.getLogger(__name__)


def chapter_text(sentence_texts: list[str]) -> str:
    return " ".join(t.strip() for t in sentence_texts)


def run(
    episode_dir: Path,
    settings: Settings,
    *,
    force: bool = False,
    clients: Clients | None = None,
) -> Episode:
    tts = resolve_client("tts", settings, clients)
    models = settings.config.get("models", {})
    voice_id = str(models.get("tts_voice_id") or "")
    tts_model = str(models.get("tts_model") or "")

    def work(episode: Episode, ep_dir: Path, conn: sqlite3.Connection) -> None:
        if not episode.chapters:
            raise ValueError("대본이 비어 있습니다. s03/s04를 먼저 실행하세요.")
        costs = cost_recorder(conn, settings, episode, STAGE, "tts")

        offset = 0.0
        for chapter in episode.chapters:
            texts = [s.text for s in chapter.sentences]
            text = chapter_text(texts)
            relpath = f"audio/{chapter.id}.mp3"
            alignment = tts.synthesize(text, ep_dir / relpath, voice_id, tts_model)
            costs.record("elevenlabs", tts_model, "chars", len(text))

            spans = sentence_spans(texts, alignment)
            for sentence, span in zip(chapter.sentences, spans):
                sentence.start = round(offset + span.start, 3)
                sentence.end = round(offset + span.end, 3)
            chapter.audio_path = relpath
            (ep_dir / "audio" / f"{chapter.id}.alignment.json").write_text(
                json.dumps(
                    {"chars": alignment.chars, "starts": alignment.starts, "ends": alignment.ends,
                     "duration": alignment.duration},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            offset += alignment.duration

        validate_monotonic(
            [Span(s.start or 0.0, s.end or 0.0) for s in episode.all_sentences()]
        )
        logger.info("내레이션 완료: 챕터 %d개, 총 %.1f초", len(episode.chapters), offset)

    return execute_stage(STAGE, episode_dir, settings, work, force=force)


app = stage_app(STAGE, run)

if __name__ == "__main__":
    app()
