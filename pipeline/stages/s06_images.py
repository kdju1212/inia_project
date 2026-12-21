from __future__ import annotations

import json
import logging
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from pipeline.clients.images import ImageRequest, image_cost_key
from pipeline.core.assets import load_style, reference_images
from pipeline.core.costs import CostRecorder
from pipeline.core.settings import Settings
from pipeline.schemas.episode import Chapter, Episode, Sentence
from pipeline.schemas.llm_outputs import ImageQCOutput
from pipeline.stages.base import Clients, cost_recorder, execute_stage, resolve_client
from pipeline.stages.cli import stage_app

STAGE = "s06_images"
MAX_QC_REGENERATIONS = 2
DEFAULT_CONCURRENCY = 4

logger = logging.getLogger(__name__)


def compose_prompt(style: str, scene: str) -> str:
    return f"{style}\n\nScene: {scene}".strip() if style else scene


def group_sentences(chapters: list[Chapter], min_seconds: float) -> list[list[Sentence]]:
    """챕터 안에서, 이미지 하나가 최소 min_seconds 동안 보이도록 짧은 문장을 앞 이미지에 묶는다.
    챕터가 바뀌면 항상 새 이미지로 시작한다 (챕터 카드와 장면 전환을 맞추기 위해)."""
    groups: list[list[Sentence]] = []
    for chapter in chapters:
        current: list[Sentence] = []
        for sentence in chapter.sentences:
            if sentence.start is None or sentence.end is None:
                raise ValueError(f"{sentence.id}에 start/end가 없습니다. s05_tts를 먼저 실행하세요.")
            if current and (current[-1].end - current[0].start) < min_seconds:  # type: ignore[operator]
                current.append(sentence)
            else:
                if current:
                    groups.append(current)
                current = [sentence]
        if current:
            groups.append(current)
    return groups


def _qc(llm: object, request: ImageRequest, scene: str, model: str | None, costs: CostRecorder) -> ImageQCOutput:
    raw = llm.complete_json(  # type: ignore[attr-defined]
        "image_qc", {"image_prompt": scene}, ImageQCOutput, model=model, images=[request.out_path]
    )
    costs.record_llm(getattr(llm, "last_usage", None))
    return ImageQCOutput.model_validate(raw)


def run(
    episode_dir: Path,
    settings: Settings,
    *,
    force: bool = False,
    clients: Clients | None = None,
) -> Episode:
    images = resolve_client("images", settings, clients)
    llm = resolve_client("llm", settings, clients)
    images_cfg = settings.config.get("images", {})
    models = settings.config.get("models", {})
    image_model = str(models.get("image_scene") or "")
    cost_provider, cost_model = image_cost_key(settings.config, image_model)
    qc_model = models.get("llm_cheap")
    min_seconds = float(images_cfg.get("min_seconds_per_image", 6))
    use_batch = bool(images_cfg.get("use_batch", False))
    concurrency = max(1, int(images_cfg.get("max_concurrency", DEFAULT_CONCURRENCY)))

    def generate_sync(requests: list[ImageRequest]) -> None:
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            list(pool.map(
                lambda r: images.generate(r.prompt, r.out_path, r.model, r.aspect, r.reference_images),
                requests,
            ))

    def work(episode: Episode, ep_dir: Path, conn: sqlite3.Connection) -> None:
        image_costs = cost_recorder(conn, settings, episode, STAGE, "images")
        qc_costs = cost_recorder(conn, settings, episode, STAGE, "llm")
        style = load_style(settings.repo_root, episode.profile)
        refs = reference_images(settings.repo_root)

        groups = group_sentences(episode.chapters, min_seconds)
        requests = [
            ImageRequest(
                prompt=compose_prompt(style, group[0].image_prompt),
                out_path=ep_dir / "images" / f"{group[0].id}.png",
                model=image_model,
                aspect="9:16" if episode.is_short else "16:9",
                reference_images=refs,
            )
            for group in groups
        ]
        pending = [r for r in requests if force or not r.out_path.exists()]
        logger.info(
            "문장 %d개 → 이미지 %d장 (새로 생성 %d장, %s 경로)",
            len(episode.all_sentences()), len(requests), len(pending), "배치" if use_batch else "동기",
        )
        if pending:
            if use_batch:
                images.generate_batch(pending)
            else:
                generate_sync(pending)
            image_costs.record(cost_provider, cost_model, "images", len(pending))

        qc_log: list[dict] = []
        previous_ok: str | None = None
        qc_enabled = getattr(llm, "supports_images", True)
        if not qc_enabled:
            logger.warning("LLM이 이미지 입력을 지원하지 않아 이미지 검수(QC)를 건너뜁니다. 이미지를 직접 확인하세요.")
        for group, request in zip(groups, requests):
            scene = group[0].image_prompt
            if not qc_enabled:
                relpath = request.out_path.relative_to(ep_dir).as_posix()
                qc_log.append({"image": relpath, "sentences": [s.id for s in group], "passed": True,
                               "reason": "QC 건너뜀 (이미지 입력 미지원 LLM)", "regenerations": 0})
                for sentence in group:
                    sentence.image_path = relpath
                continue
            result = _qc(llm, request, scene, qc_model, qc_costs)
            attempts = 0
            while not result.passed and attempts < MAX_QC_REGENERATIONS:
                attempts += 1
                logger.info("QC 불합격 → 재생성 %d/%d: %s (%s)", attempts, MAX_QC_REGENERATIONS,
                            request.out_path.name, result.reason)
                images.generate(request.prompt, request.out_path, request.model, request.aspect,
                                request.reference_images)
                image_costs.record(cost_provider, cost_model, "images", 1)
                result = _qc(llm, request, scene, qc_model, qc_costs)

            relpath = request.out_path.relative_to(ep_dir).as_posix()
            entry = {"image": relpath, "sentences": [s.id for s in group], "passed": result.passed,
                     "reason": result.reason, "regenerations": attempts}
            if result.passed:
                previous_ok = relpath
            elif previous_ok:
                logger.warning("QC 최종 불합격 → 직전 장면 이미지 재사용: %s → %s", relpath, previous_ok)
                entry["reused"] = previous_ok
                relpath = previous_ok
            else:
                logger.warning("QC 최종 불합격, 재사용할 직전 이미지가 없어 그대로 사용: %s", relpath)
            qc_log.append(entry)
            for sentence in group:
                sentence.image_path = relpath

        (ep_dir / "logs" / "image_qc.json").write_text(
            json.dumps(qc_log, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    return execute_stage(STAGE, episode_dir, settings, work, force=force)


app = stage_app(STAGE, run)

if __name__ == "__main__":
    app()
