from __future__ import annotations

from pathlib import Path
from typing import Protocol


class ImageClient(Protocol):
    def generate(
        self,
        prompt: str,
        out_path: Path,
        model: str,
        aspect: str = "16:9",
        reference_images: list[Path] | None = None,
    ) -> Path: ...
