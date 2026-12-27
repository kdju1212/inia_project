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
              iris_down: float = 0.0, mirror: bool = False) -> Image.Image:
    """크고 동그란 눈: 흰자 없이 눈동자가 눈 전체. 위는 진하고 아래는 연한 노랑, 위쪽만 굵은 테두리.

    lid_drop = 윗눈꺼풀이 내려와 위를 가린 정도(0~1), lid_tilt = 안쪽(+)/바깥쪽(-) 끝을 올린 정도.
    """
    s = SS
    w, h = W * s, H * s
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    cx, cy = 0.5 * w, 0.54 * h
    rx, ry = 0.38 * w * iris_scale, 0.4 * h * iris_scale
    x0, y0, x1, y1 = cx - rx, cy - ry, cx + rx, cy + ry
    dark = _mix(eye, (30, 34, 6), 0.35)
    mid = tuple(min(255, round(c * 1.6 + 40)) for c in eye)
    pale = _mix(mid, (255, 252, 200), 0.6)
    body = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    bd = ImageDraw.Draw(body)
    steps = 60
    for i in range(steps):  # 위 진한 색 → 가운데 → 아래 연한 노랑
        t = i / (steps - 1)
        col = _mix(dark, mid, min(1.0, t / 0.5)) if t < 0.5 else _mix(mid, pale, (t - 0.5) / 0.5)
        bd.ellipse((x0, y0 + 2 * ry * 0.55 * t, x1, y1), fill=col + (255,))
    # 동공: 가운데보다 살짝 위, 진한 눈동자 색 동그라미
    pr = rx * 0.42
    bd.ellipse((cx - pr, cy - pr * 1.15 - ry * 0.08, cx + pr, cy + pr * 1.0 - ry * 0.08), fill=_mix(dark, (20, 24, 4), 0.4) + (255,))
    # 반짝이: 큰 하얀 타원(왼쪽 위) + 작은 점(오른쪽 아래)
    bd.ellipse((cx - rx * 0.62, cy - ry * 0.66, cx - rx * 0.06, cy - ry * 0.12), fill=(255, 255, 255, 255))
    bd.ellipse((cx + rx * 0.3, cy + ry * 0.3, cx + rx * 0.5, cy + ry * 0.5), fill=(255, 255, 255, 230))
    # 테두리: 얇은 진한 선 한 바퀴
    ow = int(0.024 * w)
    bd.ellipse((x0 - ow / 2, y0 - ow / 2, x1 + ow / 2, y1 + ow / 2), outline=_mix(dark, (40, 26, 20), 0.6) + (255,),
               width=ow)
    # 눈꺼풀: lid_drop만큼 위를 가린다 (기울기 포함)
    lid_y = y0 + 2 * ry * lid_drop
    outer, inner = lid_y + lid_tilt * 0.12 * h, lid_y - lid_tilt * 0.12 * h  # 바깥 끝은 그림 왼쪽
    if mirror:  # 오른쪽 눈: 바깥 끝이 그림 오른쪽
        outer, inner = inner, outer
    if lid_drop > 0 or lid_tilt:
        cover = [(0, 0), (w, 0), (w, inner), (0, outer)]
        ImageDraw.Draw(body).polygon(cover, fill=(0, 0, 0, 0))
    img.alpha_composite(body)
    d = ImageDraw.Draw(img)
    # 위쪽 굵은 갈색 선: 눈 윗부분을 따라 (눈꺼풀이 내려오면 그 선을 따라)
    if lid_drop > 0 or lid_tilt:
        top_line = [(x0 - 0.02 * w + (x1 - x0 + 0.04 * w) * t, outer + (inner - outer) * t) for t in (i / 120 for i in range(121))]
    else:
        top_line = [(cx + (rx + 0.01 * w) * math.cos(a), cy + (ry + 0.01 * h) * math.sin(a))
                    for a in (math.pi * (1.08 + 0.84 * i / 120) for i in range(121))]
    _thick(d, top_line, 0.07 * h, (70, 44, 30, 255))
    _flick(d, top_line, mirror, 0.04 * h, (70, 44, 30, 255))
    return img.resize((W, H), Image.LANCZOS)


def _flick(d: ImageDraw.ImageDraw, line: list[tuple[float, float]], mirror: bool, width: float, color) -> None:
    """눈꼬리 속눈썹 하나 (왼쪽 눈은 그림 왼쪽 끝, 오른쪽 눈은 오른쪽 끝)."""
    w, h = W * SS, H * SS
    sx = -1 if mirror else 1
    ox, oy = line[-1] if mirror else line[0]
    _thick(d, _bezier((ox + sx * 0.05 * w, oy + 0.01 * h), (ox - sx * 0.02 * w, oy), (ox - sx * 0.06 * w, oy - 0.07 * h), 60),
           width, color)


def draw_mouth(kind: str) -> Image.Image:
    """입: cat = 고양이 입(ω), open = 말할 때 살짝 벌린 입, sad = 작은 ㅅ 모양."""
    s = SS
    w, h = 256 * s, 160 * s
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    line = (70, 40, 34, 255)
    if kind == "cat":
        left = _bezier((0.2 * w, 0.35 * h), (0.32 * w, 0.85 * h), (0.5 * w, 0.4 * h), 80)
        right = _bezier((0.5 * w, 0.4 * h), (0.68 * w, 0.85 * h), (0.8 * w, 0.35 * h), 80)
        _thick(d, left + right, 0.09 * h, line, taper=False)
    elif kind == "open":
        d.chord((0.3 * w, 0.05 * h, 0.7 * w, 0.95 * h), 0, 180, fill=(150, 50, 60, 255), outline=line, width=int(0.06 * h))
        d.chord((0.38 * w, 0.5 * h, 0.62 * w, 0.92 * h), 0, 180, fill=(235, 120, 130, 255))
        d.line((0.3 * w, 0.5 * h, 0.7 * w, 0.5 * h), fill=line, width=int(0.07 * h))
    else:
        _thick(d, _bezier((0.32 * w, 0.7 * h), (0.5 * w, 0.25 * h), (0.68 * w, 0.7 * h), 80), 0.08 * h, line, taper=False)
    return img.resize((256, 160), Image.LANCZOS)


def _arc_eye(happy: bool, mirror: bool = False) -> Image.Image:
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
    _flick(d, pts, mirror, 0.045 * h, LASH)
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


def draw(expression: str, eye_color: str, style: str = "anime", mirror: bool = False) -> Image.Image:
    eye = _rgb(eye_color)
    if eye == (21, 21, 21) or sum(eye) < 90:  # 거의 까만 눈은 짙은 갈색으로 (빛이 보이게)
        eye = (78, 46, 36)
    if style == "bead":
        if expression == "happy":
            return _arc_eye(True, mirror)
        if expression == "closed":
            return _arc_eye(False, mirror)
        return _bead_eye(eye, squash={"surprised": 1.12, "sad": 0.92}.get(expression, 1.0),
                         half=expression in ("sleepy", "angry"))
    if expression == "happy":
        return _arc_eye(True, mirror)
    if expression == "closed":
        return _arc_eye(False, mirror)
    params = {
        "neutral": {},
        "sad": {"lid_drop": 0.08, "lid_tilt": 0.6},
        "angry": {"lid_drop": 0.18, "lid_tilt": -0.7},
        "surprised": {"iris_scale": 0.9},
        "sleepy": {"lid_drop": 0.5},
    }[expression]
    return _open_eye(eye, mirror=mirror, **params)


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
    """표정마다 왼쪽 눈(<표정>.png)과 오른쪽 눈(<표정>_R.png), 볼터치, 입 그림을 만든다."""
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for expr in EXPRESSIONS:
        path = out_dir / f"{expr}.png"
        draw(expr, eye_color, style).save(path)
        draw(expr, eye_color, style, mirror=True).save(out_dir / f"{expr}_R.png")  # 오른쪽 눈 (반짝이는 같은 쪽)
        paths.append(path)
    if cheek:
        draw_blush(cheek).save(out_dir / "blush.png")
    for kind in ("cat", "open", "sad"):
        draw_mouth(kind).save(out_dir / f"mouth_{kind}.png")
    return paths
