from __future__ import annotations

from datetime import date
from pathlib import Path

from pipeline.schemas.episode import Episode

EPISODE_SUBDIRS = ("research", "audio", "images", "renders", "thumbs", "logs")


def make_episode_id(topic_slug: str, created: date | None = None) -> str:
    created = created or date.today()
    return f"{created.strftime('%Y%m%d')}_{topic_slug}"


def episode_dir_for(repo_root: Path, episode_id: str) -> Path:
    return repo_root / "episodes" / episode_id


def create_episode_dir(repo_root: Path, episode_id: str) -> Path:
    episode_dir = episode_dir_for(repo_root, episode_id)
    for sub in EPISODE_SUBDIRS:
        (episode_dir / sub).mkdir(parents=True, exist_ok=True)
    return episode_dir


def episode_json_path(episode_dir: Path) -> Path:
    return episode_dir / "episode.json"


def save_episode(episode: Episode, episode_dir: Path) -> Path:
    """episode.json을 원자적으로 저장한다 (임시 파일에 쓰고 rename)."""
    target = episode_json_path(episode_dir)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(episode.model_dump_json(indent=2), encoding="utf-8")
    tmp.replace(target)
    return target


def load_episode(episode_dir: Path) -> Episode:
    target = episode_json_path(episode_dir)
    return Episode.model_validate_json(target.read_text(encoding="utf-8"))
