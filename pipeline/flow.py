from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable

from pipeline.core.episode_io import load_episode, save_episode
from pipeline.core.settings import Settings
from pipeline.schemas.episode import Episode
from pipeline.stages import (
    s02_research,
    s03_script,
    s04_factcheck,
    s05_tts,
    s06_images,
    s07_render,
    s08_thumbnail,
    s09_upload,
    s10_report,
)
from pipeline.stages.base import Clients

logger = logging.getLogger(__name__)

StageRun = Callable[..., Episode]

# s01_topic은 에피소드 폴더를 새로 만드는 단계라 여기서는 다루지 않는다.
EPISODE_STAGES: list[tuple[str, StageRun]] = [
    (s02_research.STAGE, s02_research.run),
    (s03_script.STAGE, s03_script.run),
    (s04_factcheck.STAGE, s04_factcheck.run),
    (s05_tts.STAGE, s05_tts.run),
    (s06_images.STAGE, s06_images.run),
    (s07_render.STAGE, s07_render.run),
    (s08_thumbnail.STAGE, s08_thumbnail.run),
    (s09_upload.STAGE, s09_upload.run),
    (s10_report.STAGE, s10_report.run),
]
STAGE_NAMES = [name for name, _ in EPISODE_STAGES]


def run_episode_stages(
    episode_dir: Path,
    settings: Settings,
    *,
    start: str | None = None,
    stop: str | None = None,
    force: bool = False,
    clients: Clients | None = None,
    skip: set[str] | None = None,
    before_stage: Callable[[str, Episode], None] | None = None,
) -> Episode:
    """단계들을 순서대로 실행한다. 게이트가 episode.rerun_request로 앞 단계 재실행을 요청하면
    그 단계부터 --force로 다시 돌린다. 재실행 횟수 상한은 각 게이트가 episode.gate_retries로 관리한다.

    skip에 든 단계는 실행하지 않고 넘어간다 (예: --no-upload). before_stage는 각 단계 직전에
    불리며, 예외를 던지면 그 단계를 실행하지 않고 그대로 전파된다 (예: 예산 초과)."""
    names = STAGE_NAMES
    index = names.index(start) if start else 0
    last = names.index(stop) if stop else len(names) - 1
    forced_until = last if force else -1
    episode = load_episode(episode_dir)
    # 한국어 숏츠 등 에피소드 형식에 맞는 설정(config.yaml의 profiles.<이름>)으로 바꾼다.
    settings = settings.with_profile(episode.profile)

    while index <= last:
        name, stage_run = EPISODE_STAGES[index]
        if skip and name in skip:
            logger.info("%s 건너뜀", name)
            index += 1
            continue
        if before_stage:
            before_stage(name, episode)
        episode = stage_run(
            episode_dir, settings, force=index <= forced_until, clients=clients
        )
        status = episode.stages[name].status
        if status == "done":
            index += 1
            continue

        if status == "held" and episode.rerun_request in names:
            target = episode.rerun_request
            logger.warning("%s 보류 → %s부터 재실행: %s", name, target, episode.hold_reason)
            episode.rerun_request = None
            episode.hold_reason = None
            save_episode(episode, episode_dir)
            forced_until = max(forced_until, index)
            index = names.index(target)
            continue

        logger.warning("%s 단계에서 멈춤 (상태: %s, 사유: %s)", name, status, episode.hold_reason)
        break

    return episode
