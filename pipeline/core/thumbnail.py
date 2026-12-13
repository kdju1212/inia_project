from __future__ import annotations

import io
import logging
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

logger = logging.getLogger(__name__)

THUMB_SIZE = (1280, 720)
MAX_THUMB_BYTES = 2 * 1024 * 1024
MIN_WORDS, MAX_WORDS = 3, 5

# config.yaml thumbnail.text_style 에 쓸 수 있는 값 (자동 개선도 이 목록 안에서만 바꾼다)
TEXT_STYLES: dict[str, dict[str, tuple[int, int, int]]] = {
    "bold_yellow_black_outline": {"fill": (255, 214, 0), "stroke": (0, 0, 0)},
    "bold_white_black_outline": {"fill": (255, 255, 255), "stroke": (0, 0, 0)},
    "bold_black_white_outline": {"fill": (15, 15, 15), "stroke": (255, 255, 255)},
}

_STOPWORDS = {
    "a", "an", "the", "as", "at", "on", "in", "to", "of", "for", "and", "or", "your", "you",
    "is", "are", "be", "this", "that", "with", "from", "by", "what", "how", "watch", "step",
}
_SYSTEM_FONTS = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/Library/Fonts/Arial Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
)


def thumbnail_text(title: str) -> str:
    """제목에서 썸네일 문구 3~5단어를 뽑는다 (불용어를 빼고, 모자라면 원래 순서대로 채움)."""
    words = re.findall(r"[A-Za-z0-9][A-Za-z0-9'&-]*", title)
    content = [w for w in words if w.lower() not in _STOPWORDS]
    picked = content[:MAX_WORDS]
    if len(picked) < MIN_WORDS:
        picked = words[:MAX_WORDS]
    return " ".join(picked).upper()


def find_font(repo_root: Path) -> Path | None:
    fonts_dir = repo_root / "data" / "assets" / "fonts"
    if fonts_dir.is_dir():
        for pattern in ("*.ttf", "*.otf"):
            found = sorted(fonts_dir.glob(pattern))
            if found:
                return found[0]
    for candidate in _SYSTEM_FONTS:
        if Path(candidate).exists():
            return Path(candidate)
    return None


def _load_font(font_path: Path | None, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if font_path:
        return ImageFont.truetype(str(font_path), size)
    return ImageFont.load_default(size=size)


def _wrap(text: str, draw: ImageDraw.ImageDraw, font: object, max_width: int, stroke: int) -> list[str]:
    lines: list[str] = []
    for word in text.split():
        trial = f"{lines[-1]} {word}" if lines else word
        width = draw.textlength(trial, font=font) + stroke * 2  # type: ignore[arg-type]
        if lines and width <= max_width:
            lines[-1] = trial
        else:
            lines.append(word)
    return lines


def _dark_gradient(size: tuple[int, int]) -> Image.Image:
    """왼쪽이 어둡고 오른쪽으로 갈수록 투명해지는 가독성용 그라디언트."""
    width, height = size
    alpha_row = [int(200 * max(0.0, 1 - x / (width * 0.75))) for x in range(width)]
    mask = Image.new("L", (width, 1))
    mask.putdata(alpha_row)
    mask = mask.resize(size)
    overlay = Image.new("RGBA", size, (0, 0, 0, 255))
    overlay.putalpha(mask)
    return overlay


def compose_thumbnail(
    background: Path, text: str, style: str, font_path: Path | None
) -> Image.Image:
    colors = TEXT_STYLES.get(style) or TEXT_STYLES["bold_yellow_black_outline"]
    base = Image.open(background).convert("RGB")
    base = _cover(base, THUMB_SIZE).convert("RGBA")
    base = Image.alpha_composite(base, _dark_gradient(THUMB_SIZE))
    draw = ImageDraw.Draw(base)

    max_width = int(THUMB_SIZE[0] * 0.62)
    size = 150
    while True:
        font = _load_font(font_path, size)
        stroke = max(4, size // 14)
        lines = _wrap(text, draw, font, max_width, stroke)
        line_height = int(size * 1.08)
        too_wide = any(draw.textlength(l, font=font) + stroke * 2 > max_width for l in lines)  # type: ignore[arg-type]
        if (not too_wide and line_height * len(lines) <= THUMB_SIZE[1] * 0.8) or size <= 48:
            break
        size -= 8

    y = (THUMB_SIZE[1] - line_height * len(lines)) // 2
    for line in lines:
        draw.text((56, y), line, font=font, fill=colors["fill"], stroke_width=stroke,
                  stroke_fill=colors["stroke"])
        y += line_height
    return base.convert("RGB")


def _cover(image: Image.Image, size: tuple[int, int]) -> Image.Image:
    scale = max(size[0] / image.width, size[1] / image.height)
    resized = image.resize((round(image.width * scale), round(image.height * scale)))
    left = (resized.width - size[0]) // 2
    top = (resized.height - size[1]) // 2
    return resized.crop((left, top, left + size[0], top + size[1]))


def save_jpeg_under(image: Image.Image, out_path: Path, max_bytes: int = MAX_THUMB_BYTES) -> Path:
    """품질을 낮춰가며 max_bytes 이하가 될 때까지 JPEG로 저장한다."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    for quality in range(92, 19, -8):
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=quality, optimize=True)
        if buffer.tell() <= max_bytes:
            out_path.write_bytes(buffer.getvalue())
            return out_path
    raise ValueError(f"썸네일을 {max_bytes}바이트 이하로 줄이지 못함: {out_path}")
