from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Callable

from pipeline.clients import get_client
from pipeline.core.costs import CostRecorder
from pipeline.core.db import init_db
from pipeline.core.episode_io import load_episode, save_episode
from pipeline.core.logging import get_episode_logger
from pipeline.core.settings import Settings
from pipeline.schemas.episode import Episode

StageFunc = Callable[[Episode, Path], None]
# 테스트나 실행기가 특정 클라이언트를 주입할 때 쓰는 {클라이언트 이름: 인스턴스}
Clients = dict[str, Any]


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
    episode.hold_reason = None  # 보류됐던 단계를 다시 돌리는 중이면 이전 보류 사유는 더 이상 유효하지 않다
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


def cost_recorder(
    conn: sqlite3.Connection, settings: Settings, episode: Episode, stage: str, client_name: str
) -> CostRecorder:
    return CostRecorder(
        conn=conn,
        pricing_path=settings.pricing_path,
        episode_id=episode.id,
        stage=stage,
        enabled=not settings.is_mock(client_name),
    )


def resolve_client(name: str, settings: Settings, clients: Clients | None) -> Any:
    if clients and name in clients:
        return clients[name]
    return get_client(name, settings)


def execute_stage(
    name: str,
    episode_dir: Path,
    settings: Settings,
    fn: Callable[[Episode, Path, sqlite3.Connection], None],
    force: bool = False,
) -> Episode:
    """episode.json을 읽고 DB를 연 뒤 run_stage로 fn을 실행한다 (s02 이후 단계 공통 진입점)."""
    episode = load_episode(episode_dir)
    conn = init_db(settings.db_path)
    try:
        return run_stage(
            name,
            episode,
            episode_dir,
            conn,
            lambda ep, ep_dir: fn(ep, ep_dir, conn),
            force=force,
        )
    finally:
        conn.close()
