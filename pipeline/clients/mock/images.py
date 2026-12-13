from __future__ import annotations

import hashlib
from pathlib import Path

from PIL import Image, ImageDraw

from pipeline.clients.images import ImageRequest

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


def _shade(color: tuple[int, int, int], delta: int) -> tuple[int, int, int]:
    return tuple(max(0, min(255, c + delta)) for c in color)  # type: ignore[return-value]


def _draw_shapes(draw: ImageDraw.ImageDraw, size: tuple[int, int], digest: bytes, background: tuple[int, int, int]) -> None:
    """실제 사진처럼 보이게 하려는 게 아니라, KenBurns 줌/패닝과 블러 배경 효과가
    화면에서 눈에 띄도록 단색 배경 위에 몇 개의 도형을 그려 텍스처를 준다."""
    width, height = size
    shapes = [
        (_shade(background, 60), (0.15, 0.2, 0.55, 0.75)),
        (_shade(background, -50), (0.45, 0.1, 0.9, 0.5)),
        (_shade(background, 90), (0.6, 0.45, 0.95, 0.95)),
    ]
    for index, (color, (x0, y0, x1, y1)) in enumerate(shapes):
        box = (width * x0, height * y0, width * x1, height * y1)
        if digest[index] % 2 == 0:
            draw.ellipse(box, fill=color)
        else:
            draw.rectangle(box, fill=color)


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
        digest = hashlib.sha256(prompt.encode("utf-8")).digest()

        image = Image.new("RGB", size, background)
        draw = ImageDraw.Draw(image)
        _draw_shapes(draw, size, digest, background)

        label = prompt[:80]
        draw.text((20, 20), label, fill=_text_color_for(background))

        out_path.parent.mkdir(parents=True, exist_ok=True)
        image.save(out_path)
        return out_path

    def generate_batch(self, requests: list[ImageRequest]) -> list[Path]:
        return [
            self.generate(r.prompt, r.out_path, r.model, r.aspect, r.reference_images)
            for r in requests
        ]
