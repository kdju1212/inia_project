from __future__ import annotations

import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)

_FENCED_BLOCK = re.compile(r"```[^\n]*\n(.*?)```", re.DOTALL)


def load_style(repo_root: Path) -> str:
    """data/assets/style.md에서 코드블록 안의 스타일 프롬프트만 꺼낸다 (없으면 파일 전체)."""
    path = repo_root / "data" / "assets" / "style.md"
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
