from __future__ import annotations

import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)

_FENCED_BLOCK = re.compile(r"```[^\n]*\n(.*?)```", re.DOTALL)


def style_path(repo_root: Path, profile: str | None = None) -> Path:
    """프로필 전용 스타일(예: style_ko_short.md)이 있으면 그것, 없으면 기본 style.md."""
    assets = repo_root / "data" / "assets"
    if profile:
        candidate = assets / f"style_{profile}.md"
        if candidate.exists():
            return candidate
    return assets / "style.md"


def load_style(repo_root: Path, profile: str | None = None) -> str:
    """스타일 파일에서 코드블록 안의 스타일 프롬프트만 꺼낸다 (없으면 파일 전체)."""
    path = style_path(repo_root, profile)
    if not path.exists():
        logger.warning("style.md가 없어 스타일 없이 생성: %s", path)
        return ""
    text = path.read_text(encoding="utf-8")
    match = _FENCED_BLOCK.search(text)
    return (match.group(1) if match else text).strip()


def reference_images(repo_root: Path) -> list[Path]:
    path = repo_root / "data" / "assets" / "character_ref.png"
    if path.exists():
        return [path]
    logger.warning("캐릭터 기준 이미지가 없음 (%s): 캐릭터 일관성이 떨어질 수 있음", path)
    return []
