from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path

from pipeline.clients.images import image_cost_key
from pipeline.clients.llm import render_prompt
from pipeline.core.assets import reference_images
from pipeline.core.settings import Settings
from pipeline.core.thumbnail import compose_thumbnail, find_font, save_jpeg_under, thumbnail_text
from pipeline.schemas.episode import Episode
from pipeline.schemas.llm_outputs import TitleThumbOutput
from pipeline.stages.base import Clients, HoldError, cost_recorder, execute_stage, resolve_client
from pipeline.stages.cli import stage_app

STAGE = "s08_thumbnail"
BACKGROUND_COUNT = 3
FINAL_THUMBNAIL = "thumbs/thumbnail.jpg"
VARIANTS = (
    "close-up of the mascot with a confident, encouraging expression",
    "wide shot of the workplace with the mascot in the foreground",
    "the mascot reacting with pleasant surprise while holding a helpful item",
)

logger = logging.getLogger(__name__)


def pick_scenes(episode: Episode, count: int = BACKGROUND_COUNT) -> list[str]:
    """강조 문장의 장면을 우선, 모자라면 대본 전체에서 고르게 골라 서로 다른 장면 count개를 만든다."""
    sentences = episode.all_sentences()
    ordered = [s for s in sentences if s.emphasis] + [
        sentences[i] for i in range(0, len(sentences), max(1, len(sentences) // max(count, 1)))
    ]
    scenes: list[str] = []
    for sentence in ordered:
        if sentence.image_prompt not in scenes:
            scenes.append(sentence.image_prompt)
        if len(scenes) == count:
            break
    while scenes and len(scenes) < count:
        scenes.append(scenes[-1])
    return scenes or [f"a new {episode.job_title} arriving for the first day"] * count


def valid_titles(candidates: list[str], banned: list[str], max_chars: int) -> list[str]:
    return [
        t for t in candidates
        if len(t) <= max_chars and not any(w.casefold() in t.casefold() for w in banned)
    ]


def run(
    episode_dir: Path,
    settings: Settings,
    *,
    force: bool = False,
    clients: Clients | None = None,
) -> Episode:
    images = resolve_client("images", settings, clients)
    llm = resolve_client("llm", settings, clients)
    models = settings.config.get("models", {})
    thumb_model = str(models.get("image_thumb") or "")
    cost_provider, cost_model = image_cost_key(settings.config, thumb_model)
    style = str(settings.config.get("thumbnail", {}).get("text_style", "bold_yellow_black_outline"))
    banned = list(settings.rules.get("banned_title_words", []))
    max_chars = int(settings.rules.get("title_max_chars", 70))

    def work(episode: Episode, ep_dir: Path, conn: sqlite3.Connection) -> None:
        titles = valid_titles(episode.title_candidates, banned, max_chars)
        if not titles:
            raise HoldError("규칙을 통과한 제목 후보가 없음")
        if episode.is_short:
            # 숏츠는 유튜브가 영상에서 썸네일을 고르므로 만들지 않는다. 제목만 정한다.
            episode.title = titles[0]
            logger.info("숏츠라 썸네일 생략, 제목 확정: %s", episode.title)
            return

        image_costs = cost_recorder(conn, settings, episode, STAGE, "images")
        llm_costs = cost_recorder(conn, settings, episode, STAGE, "llm")
        refs = reference_images(settings.repo_root)
        font = find_font(settings.repo_root)
        if font is None:
            logger.warning("굵은 폰트를 찾지 못해 Pillow 기본 폰트 사용 (data/assets/fonts/ 참고)")

        backgrounds: list[Path] = []
        candidates: list[Path] = []
        texts: dict[str, str] = {}
        for index, scene in enumerate(pick_scenes(episode)):
            prompt = render_prompt("thumbnail_bg", {
                "job_title": episode.job_title, "scene": scene, "variant": VARIANTS[index % len(VARIANTS)],
            })
            background = images.generate(prompt, ep_dir / "thumbs" / f"bg_{index}.png", thumb_model,
                                         "16:9", refs)
            image_costs.record(cost_provider, cost_model, "images", 1)
            text = thumbnail_text(titles[index % len(titles)])
            candidate = save_jpeg_under(compose_thumbnail(background, text, style, font),
                                        ep_dir / "thumbs" / f"thumb_{index}.jpg")
            backgrounds.append(background)
            candidates.append(candidate)
            texts[str(index)] = text

        sees_images = getattr(llm, "supports_images", True)
        if not sees_images:
            logger.warning("LLM이 이미지 입력을 지원하지 않아 썸네일 이미지는 보지 않고 제목/문구만으로 고릅니다.")
        raw = llm.complete_json(
            "title_thumb",
            {
                "topic_slug": episode.topic_slug,
                "job_title": episode.job_title,
                "title_candidates_json": json.dumps(titles, ensure_ascii=False, indent=2),
                "thumbnail_text_by_index_json": json.dumps(texts, ensure_ascii=False, indent=2),
            },
            TitleThumbOutput,
            model=models.get("llm"),
            images=candidates if sees_images else None,
        )
        llm_costs.record_llm(getattr(llm, "last_usage", None))
        choice = TitleThumbOutput.model_validate(raw)

        title = choice.title if choice.title in titles else titles[0]
        if title != choice.title:
            logger.warning("선택된 제목이 후보에 없어 첫 후보로 대체: %r", choice.title)
        index = choice.thumbnail_index if 0 <= choice.thumbnail_index < len(backgrounds) else 0

        # 최종 썸네일 문구는 확정된 제목에서 다시 뽑아, 제목과 썸네일 문구가 어긋나지 않게 한다.
        final_text = thumbnail_text(title)
        save_jpeg_under(compose_thumbnail(backgrounds[index], final_text, style, font), ep_dir / FINAL_THUMBNAIL)
        episode.title = title
        episode.thumbnail_path = FINAL_THUMBNAIL
        logger.info("제목 확정: %s / 썸네일 배경 %d, 문구 %r (%s)", title, index, final_text, choice.reason)

    return execute_stage(STAGE, episode_dir, settings, work, force=force)


app = stage_app(STAGE, run)

if __name__ == "__main__":
    app()
