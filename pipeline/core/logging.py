from __future__ import annotations

import logging
from pathlib import Path


def get_episode_logger(episode_dir: Path, name: str = "pipeline") -> logging.Logger:
    """콘솔과 <episode_dir>/logs/run.log에 동시에 기록하는 로거를 돌려준다."""
    logger = logging.getLogger(f"{name}.{episode_dir.name}")

    if logger.handlers:
        return logger

    logger.setLevel(logging.INFO)
    logger.propagate = False

    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)

    log_path = episode_dir / "logs" / "run.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    return logger
