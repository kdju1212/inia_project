from __future__ import annotations

import hashlib
from pathlib import Path

from PIL import Image, ImageDraw

_ASPECT_SIZES = {
    "16:9": (1280, 720),
    "9:16": (720, 1280),
    "1:1": (960, 960),
}


def _color_from_prompt(prompt: str) -> tuple[int, int, int]:
    digest = hashlib.sha256(prompt.encode("utf-8")).digest()
    return (100 + digest[0] % 120, 100 + digest[1] % 120, 100 + digest[2] % 120)


def _text_color_for(background: tuple[int, int, int]) -> tuple[int, int, int]:
    brightness = sum(background) / 3
    return (20, 20, 20) if brightness > 150 else (240, 240, 240)


class MockImageClient:
    def generate(
        self,
        prompt: str,
        out_path: Path,
        model: str,
        aspect: str = "16:9",
        reference_images: list[Path] | None = None,
    ) -> Path:
        size = _ASPECT_SIZES.get(aspect, _ASPECT_SIZES["16:9"])
        background = _color_from_prompt(prompt)

        image = Image.new("RGB", size, background)
        draw = ImageDraw.Draw(image)
        label = prompt[:80]
        draw.text((20, 20), label, fill=_text_color_for(background))

        out_path.parent.mkdir(parents=True, exist_ok=True)
        image.save(out_path)
        return out_path
