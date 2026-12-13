from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol


@dataclass
class ImageRequest:
    prompt: str
    out_path: Path
    model: str
    aspect: str = "16:9"
    reference_images: list[Path] = field(default_factory=list)


class ImageClient(Protocol):
    def generate(
        self,
        prompt: str,
        out_path: Path,
        model: str,
        aspect: str = "16:9",
        reference_images: list[Path] | None = None,
    ) -> Path: ...

    def generate_batch(self, requests: list[ImageRequest]) -> list[Path]:
        """여러 장을 배치 API로 생성한다 (지원하지 않는 구현은 순차 생성)."""
        ...
