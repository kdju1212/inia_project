"""애니메이션 눈 그림(PNG) 만들기. 블렌더 밖(prepare 단계)에서 Pillow로 그린다.

이 프로젝트에서 새로 그린 눈이다 (다른 작품의 그림을 쓰지 않는다).
캐릭터마다 눈동자 색이 달라서 렌더할 때마다 work/eyes/<캐릭터>/<표정>.png 로 만든다.

표정: neutral, happy, sad, angry, surprised, sleepy, closed(깜빡임)
눈 모양: anime = 속눈썹이 있는 큰 눈, bead = 인형용 동그랗고 반짝이는 단추 눈
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

W, H = 256, 320  # 눈 한 쪽 그림 크기 (왼쪽 눈 기준, 오른쪽은 좌우 뒤집기)
SS = 3  # 계단 현상을 줄이려고 크게 그린 뒤 줄인다
EXPRESSIONS = ("neutral", "happy", "sad", "angry", "surprised", "sleepy", "closed")
LASH = (34, 24, 30, 255)


def _rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def _mix(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))  # type: ignore[return-value]


def _bezier(p0, p1, p2, n: int = 120) -> list[tuple[float, float]]:
    return [((1 - t) ** 2 * p0[0] + 2 * (1 - t) * t * p1[0] + t * t * p2[0],
             (1 - t) ** 2 * p0[1] + 2 * (1 - t) * t * p1[1] + t * t * p2[1]) for t in (i / n for i in range(n + 1))]


def _thick(draw: ImageDraw.ImageDraw, pts: list[tuple[float, float]], width: float, color, taper: bool = True) -> None:
    """굵기가 양 끝으로 갈수록 가늘어지는 선."""
    n = len(pts)
    for i, (x, y) in enumerate(pts):
        k = 1.0 if not taper else 0.35 + 0.65 * (1 - abs(2 * i / (n - 1) - 1)) ** 0.6
        r = width * k / 2
        draw.ellipse((x - r, y - r, x + r, y + r), fill=color)


def _iris_layer(size: tuple[int, int], box: tuple[float, float, float, float], eye: tuple[int, int, int],
                pupil_scale: float = 1.0) -> Image.Image:
    """위는 어둡고 아래는 밝게 빛나는 눈동자 + 동공 + 하이라이트."""
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    x0, y0, x1, y1 = box
    dark = _mix(eye, (10, 6, 12), 0.7)
    light = tuple(min(255, round(c * 1.9 + 40)) for c in eye)  # 아래쪽은 같은 색을 밝게
    steps = 40
    for i in range(steps):  # 세로 그라데이션: 바깥 큰 타원부터 안쪽으로
        t = i / (steps - 1)
        col = _mix(dark, eye, min(1.0, t * 1.6)) if t < 0.6 else _mix(eye, light, (t - 0.6) / 0.4)
        inset = (x1 - x0) * 0.02 * i / steps
        top = y0 + (y1 - y0) * 0.55 * t
        ImageDraw.Draw(layer).ellipse((x0 + inset, top, x1 - inset, y1 - inset * 0.5), fill=col + (255,))
    d = ImageDraw.Draw(layer)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    pw, ph = (x1 - x0) * 0.3 * pupil_scale, (y1 - y0) * 0.34 * pupil_scale
    d.ellipse((cx - pw, cy - ph * 1.1, cx + pw, cy + ph * 0.8), fill=_mix(dark, (0, 0, 0), 0.5) + (255,))
    # 아래쪽 빛 테두리
    d.arc((x0 + (x1 - x0) * 0.12, y0 + (y1 - y0) * 0.45, x1 - (x1 - x0) * 0.12, y1 - (y1 - y0) * 0.05),
          20, 160, fill=_mix(light, (255, 255, 255), 0.4) + (255,), width=int((x1 - x0) * 0.05))
    # 하이라이트: 큰 것 하나(왼쪽 위), 작은 것 하나(오른쪽 아래)
    hw = (x1 - x0)
    d.ellipse((x0 + hw * 0.18, y0 + (y1 - y0) * 0.14, x0 + hw * 0.5, y0 + (y1 - y0) * 0.4), fill=(255, 255, 255, 255))
    d.ellipse((x0 + hw * 0.62, y0 + (y1 - y0) * 0.58, x0 + hw * 0.78, y0 + (y1 - y0) * 0.7), fill=(255, 255, 255, 235))
    return layer


def _sparkle(d: ImageDraw.ImageDraw, cx: float, cy: float, r: float, color=(255, 255, 255, 255)) -> None:
    """네 갈래 별 반짝이."""
    pts = []
    for k in range(8):
        ang = math.pi / 4 * k - math.pi / 2
        rr = r if k % 2 == 0 else r * 0.28
        pts.append((cx + rr * math.cos(ang), cy + rr * math.sin(ang)))
    d.polygon(pts, fill=color)


def _open_eye(eye: tuple[int, int, int], lid_drop: float = 0.0, lid_tilt: float = 0.0, iris_scale: float = 1.0,
              iris_down: float = 0.0) -> Image.Image:
    """뜬 눈: 동그란 눈동자가 윗눈썹 선 바로 아래 꽉 차고, 흰자는 양옆에만 조금. 아랫선은 없다.

    lid_drop = 윗눈꺼풀이 내려온 정도(0~1), lid_tilt = 안쪽(+)/바깥쪽(-) 끝을 올린 정도.
    """
    s = SS
    w, h = W * s, H * s
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    left, right = 0.14 * w, 0.88 * w
    top, bottom = 0.2 * h + lid_drop * 0.45 * h, 0.9 * h
    outer_y = top + 0.1 * h + lid_tilt * 0.1 * h  # 바깥 끝(왼쪽)
    inner_y = top + 0.14 * h - lid_tilt * 0.1 * h  # 안쪽 끝(오른쪽, 코 쪽)
    upper = _bezier((left, outer_y), (0.48 * w, top - 0.1 * h * (1 - lid_drop)), (right, inner_y))
    lower = _bezier((right, inner_y), (0.52 * w, bottom + 0.1 * h), (left, outer_y))
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).polygon(upper + lower, fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(0.004 * h))
    img.paste(Image.new("RGBA", (w, h), (250, 247, 250, 255)), (0, 0), mask)
    # 눈동자: 거의 동그랗고, 위가 윗선 밑으로 들어간다
    iw, ih = 0.6 * w * iris_scale, 0.62 * h * iris_scale
    cx, cy = 0.51 * w, max(top, 0.2 * h) + 0.36 * h + iris_down * h
    x0, y0, x1, y1 = cx - iw / 2, cy - ih / 2, cx + iw / 2, cy + ih / 2
    rich = tuple(min(255, round(c * 1.35 + 18)) for c in eye)
    dark, light = _mix(rich, (20, 8, 14), 0.62), _mix(rich, (255, 236, 220), 0.45)
    iris = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    idraw = ImageDraw.Draw(iris)
    steps = 48
    for i in range(steps):  # 위는 어둡고 아래로 갈수록 밝아진다
        t = i / (steps - 1)
        col = _mix(dark, rich, min(1.0, t * 1.8)) if t < 0.55 else _mix(rich, light, (t - 0.55) / 0.45)
        idraw.ellipse((x0, y0 + ih * 0.5 * t, x1, y1), fill=col + (255,))
    idraw.ellipse((x0, y0, x1, y1), outline=_mix(dark, (0, 0, 0), 0.3) + (255,), width=int(0.018 * w))
    pw, ph = iw * 0.22, ih * 0.26  # 동공은 작고, 까맣지 않고 짙은 눈동자 색
    idraw.ellipse((cx - pw, cy - ph * 1.05, cx + pw, cy + ph * 0.75), fill=_mix(dark, (0, 0, 0), 0.35) + (235,))
    _sparkle(idraw, cx, cy - ih * 0.05, iw * 0.2)
    idraw.ellipse((x0 + iw * 0.12, y0 + ih * 0.2, x0 + iw * 0.3, y0 + ih * 0.38), fill=(255, 255, 255, 240))
    idraw.ellipse((x1 - iw * 0.28, y1 - ih * 0.3, x1 - iw * 0.16, y1 - ih * 0.18), fill=(255, 255, 255, 200))
    img.paste(iris, (0, 0), Image.composite(iris.split()[3], Image.new("L", (w, h), 0), mask))
    # 윗선 그늘을 눈동자 위에 살짝
    shadow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    _thick(ImageDraw.Draw(shadow), [(x, y + 0.04 * h) for x, y in upper], 0.09 * h, (40, 16, 30, 90), taper=False)
    shadow = shadow.filter(ImageFilter.GaussianBlur(0.02 * h))
    img.paste(shadow, (0, 0), Image.composite(shadow.split()[3], Image.new("L", (w, h), 0), mask))
    d = ImageDraw.Draw(img)
    # 윗선: 가운데가 조금 굵고, 바깥 끝은 살짝 위로 올라간 날개
    _thick(d, upper, 0.05 * h, LASH)
    ox, oy = upper[0]
    _thick(d, _bezier((ox + 0.06 * w, oy - 0.01 * h), (ox - 0.02 * w, oy - 0.01 * h), (ox - 0.07 * w, oy - 0.06 * h), 60),
           0.035 * h, LASH)
    # 아래쪽은 아주 옅은 선만 (바깥쪽 절반)
    _thick(d, lower[70:], 0.012 * h, (110, 70, 80, 110))
    return img.resize((W, H), Image.LANCZOS)


def _arc_eye(happy: bool) -> Image.Image:
    """감은 눈: happy = 위로 볼록한 ^ 모양 웃는 눈, 아니면 아래로 볼록한 깜빡임 선."""
    s = SS
    w, h = W * s, H * s
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if happy:
        pts = _bezier((0.14 * w, 0.66 * h), (0.5 * w, 0.18 * h), (0.88 * w, 0.62 * h))
    else:
        pts = _bezier((0.14 * w, 0.56 * h), (0.5 * w, 0.74 * h), (0.88 * w, 0.54 * h))
    _thick(d, pts, 0.085 * h, LASH)
    ox, oy = pts[0]
    _thick(d, _bezier((ox + 0.03 * w, oy), (ox - 0.05 * w, oy + 0.0), (ox - 0.09 * w, oy - 0.07 * h), 60), 0.045 * h,
           LASH)
    return img.resize((W, H), Image.LANCZOS)


def _bead_eye(eye: tuple[int, int, int], squash: float = 1.0, half: bool = False) -> Image.Image:
    """인형 단추 눈: 동그랗고 까만 눈에 큰 하이라이트 두 개."""
    s = SS
    w, h = W * s, H * s
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    cx, cy, r = 0.5 * w, 0.55 * h, 0.36 * w
    rh = r * 1.12 * squash
    box = (cx - r, cy - rh, cx + r, cy + rh)
    layer = _iris_layer((w, h), box, _mix(eye, (90, 60, 50), 0.35), pupil_scale=1.3)
    img.alpha_composite(layer)
    if half:  # 졸린 눈: 위쪽 절반을 눈꺼풀(투명)로 가린다
        ImageDraw.Draw(img).rectangle((0, 0, w, cy - rh * 0.1), fill=(0, 0, 0, 0))
        _thick(ImageDraw.Draw(img), _bezier((cx - r, cy - rh * 0.1), (cx, cy - rh * 0.2), (cx + r, cy - rh * 0.1)),
               0.05 * h, LASH, taper=False)
    return img.resize((W, H), Image.LANCZOS)


def draw(expression: str, eye_color: str, style: str = "anime") -> Image.Image:
    eye = _rgb(eye_color)
    if eye == (21, 21, 21) or sum(eye) < 90:  # 거의 까만 눈은 짙은 갈색으로 (빛이 보이게)
        eye = (78, 46, 36)
    if style == "bead":
        if expression == "happy":
            return _arc_eye(True)
        if expression == "closed":
            return _arc_eye(False)
        return _bead_eye(eye, squash={"surprised": 1.12, "sad": 0.92}.get(expression, 1.0),
                         half=expression in ("sleepy", "angry"))
    if expression == "happy":
        return _arc_eye(True)
    if expression == "closed":
        return _arc_eye(False)
    params = {
        "neutral": {},
        "sad": {"lid_drop": 0.1, "lid_tilt": 0.7, "iris_down": 0.02},
        "angry": {"lid_drop": 0.18, "lid_tilt": -0.8},
        "surprised": {"iris_scale": 0.8, "lid_drop": -0.12},
        "sleepy": {"lid_drop": 0.55},
    }[expression]
    return _open_eye(eye, **params)


def draw_blush(color: str) -> Image.Image:
    """볼터치: 가장자리가 넓게 번진 분홍 타원."""
    s = SS
    w, h = 256 * s, 160 * s
    col = _rgb(color)
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(img).ellipse((0.12 * w, 0.18 * h, 0.88 * w, 0.82 * h), fill=col + (120,))
    img = img.filter(ImageFilter.GaussianBlur(0.14 * h))
    return img.resize((256, 160), Image.LANCZOS)


def write_eye_set(out_dir: Path, eye_color: str, style: str = "anime", cheek: str | None = None) -> list[Path]:
    """표정마다 왼쪽 눈 PNG를 만든다 (오른쪽은 블렌더에서 좌우로 뒤집는다)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for expr in EXPRESSIONS:
        path = out_dir / f"{expr}.png"
        draw(expr, eye_color, style).save(path)
        paths.append(path)
    if cheek:
        draw_blush(cheek).save(out_dir / "blush.png")
    return paths
