from __future__ import annotations

import logging
import sqlite3
from datetime import date
from pathlib import Path

from pipeline.core.report import build_daily_report
from pipeline.core.settings import Settings
from pipeline.schemas.episode import Episode
from pipeline.stages.base import Clients, execute_stage, resolve_client
from pipeline.stages.cli import stage_app

STAGE = "s10_report"

logger = logging.getLogger(__name__)


def run(
    episode_dir: Path,
    settings: Settings,
    *,
    force: bool = False,
    clients: Clients | None = None,
) -> Episode:
    telegram = resolve_client("telegram", settings, clients)

    def work(episode: Episode, ep_dir: Path, conn: sqlite3.Connection) -> None:
        message = build_daily_report(episode, conn, settings.repo_root / "episodes", date.today())
        (ep_dir / "logs" / "report.txt").write_text(message, encoding="utf-8")
        telegram.send(message)

    return execute_stage(STAGE, episode_dir, settings, work, force=force)


app = stage_app(STAGE, run)

if __name__ == "__main__":
    app()
