from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Callable

from pipeline.core.episode_io import save_episode
from pipeline.core.logging import get_episode_logger
from pipeline.schemas.episode import Episode

StageFunc = Callable[[Episode, Path], None]


class HoldError(Exception):
    """단계가 품질 게이트에 걸려 해당 에피소드를 보류해야 할 때 발생시킨다."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _stage_cost(conn: sqlite3.Connection, episode_id: str, stage: str) -> float:
    row = conn.execute(
        "SELECT COALESCE(SUM(usd), 0) FROM costs WHERE episode_id = ? AND stage = ?",
        (episode_id, stage),
    ).fetchone()
    return float(row[0])


def run_stage(
    name: str,
    episode: Episode,
    episode_dir: Path,
    conn: sqlite3.Connection,
    fn: StageFunc,
    force: bool = False,
) -> Episode:
    """단계 하나를 실행하고 상태/비용/로그를 기록하는 공통 래퍼.

    fn은 (episode, episode_dir)을 받아 그 안에서 costs.log_cost()를 호출해가며
    실제 작업을 수행한다. 이미 done인 단계는 force 없이는 건너뛴다.
    """
    existing = episode.stages.get(name)
    if existing is not None and existing.status == "done" and not force:
        return episode

    logger = get_episode_logger(episode_dir)
    episode.set_stage(name, "running")
    save_episode(episode, episode_dir)
    logger.info("단계 시작: %s", name)

    try:
        fn(episode, episode_dir)
    except HoldError as exc:
        episode.set_stage(name, "held", error=exc.reason)
        episode.hold_reason = exc.reason
        episode.stages[name].cost_usd = _stage_cost(conn, episode.id, name)
        save_episode(episode, episode_dir)
        logger.warning("단계 보류: %s (%s)", name, exc.reason)
        return episode
    except Exception as exc:
        episode.set_stage(name, "failed", error=str(exc))
        episode.stages[name].cost_usd = _stage_cost(conn, episode.id, name)
        save_episode(episode, episode_dir)
        logger.exception("단계 실패: %s", name)
        raise

    episode.set_stage(name, "done")
    episode.stages[name].cost_usd = _stage_cost(conn, episode.id, name)
    save_episode(episode, episode_dir)
    logger.info("단계 완료: %s (비용 $%.4f)", name, episode.stages[name].cost_usd)
    return episode
