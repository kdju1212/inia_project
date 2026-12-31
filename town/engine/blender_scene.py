"""블렌더 안에서 실행되는 장면 스크립트: 블록 캐릭터 + 마을 세트 + 애니메이션 + 카메라 → 무음 mp4.

    blender -b --factory-startup -P town/engine/blender_scene.py -- --job job.json

job.json (town/engine/render.py가 만든다):
    {"plan": {...plan.json...}, "lines": [{"start": 0.0, "end": 2.4}, ...], "total": 12.3,
     "fps": 30, "width": 1080, "height": 1920, "engine": "EEVEE"|"CYCLES", "samples": 16,
     "out": "/abs/path/video.mp4", "frame_end": null}

캐릭터는 이 프로젝트에서 새로 만든 블록 캐릭터다 (다른 게임의 아바타·아이템은 쓰지 않는다).
블렌더의 bpy만 쓴다. 읽는 파일은 job.json, town/assets, 시스템 한글 폰트(현수막 글자)뿐이다.
"""

from __future__ import annotations

import json
import math
import random
import sys
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

# ---------- 공통 ----------


def hex_rgba(value: str) -> tuple[float, float, float, float]:
    value = value.lstrip("#")
    r, g, b = (int(value[i:i + 2], 16) / 255 for i in (0, 2, 4))
    # sRGB → 선형
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b)]
    return (lin[0], lin[1], lin[2], 1.0)


_MATS: dict[str, bpy.types.Material] = {}


def mat(color: str, rough: float = 0.6, emit: float = 0.0) -> bpy.types.Material:
    key = f"{color}-{rough}-{emit}"
    if key in _MATS:
        return _MATS[key]
    m = bpy.data.materials.new(key)
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = hex_rgba(color)
    bsdf.inputs["Roughness"].default_value = rough
    if STYLE == "avatar" and not emit:
        _matte(m, bsdf, color, rough)
    if emit:
        bsdf.inputs["Emission Color"].default_value = hex_rgba(color)
        bsdf.inputs["Emission Strength"].default_value = emit
    _MATS[key] = m
    return m


def _matte(m: bpy.types.Material, bsdf: bpy.types.Node, color: str, rough: float) -> None:
    """플라스틱 느낌을 줄인다: 반사 약하게, 무광, 고운 결(노이즈)로 색과 표면을 살짝 흔든다."""
    for key in ("Specular IOR Level", "Specular"):
        if key in bsdf.inputs:
            bsdf.inputs[key].default_value = 0.12
            break
    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = 0.0
    bsdf.inputs["Roughness"].default_value = max(rough, 0.82)
    nt = m.node_tree
    coord = nt.nodes.new("ShaderNodeTexCoord")
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 60.0
    noise.inputs["Detail"].default_value = 6.0
    nt.links.new(coord.outputs["Object"], noise.inputs["Vector"])
    base = hex_rgba(color)
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].color = tuple(c * 0.86 for c in base[:3]) + (1.0,)
    ramp.color_ramp.elements[1].color = tuple(min(1.0, c * 1.06) for c in base[:3]) + (1.0,)
    nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.12
    bump.inputs["Distance"].default_value = 0.02
    nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])


def box(name: str, size: tuple[float, float, float], loc: tuple[float, float, float], color: str,
        parent: bpy.types.Object | None = None, bevel: float = 0.06, rough: float = 0.6) -> bpy.types.Object:
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc)
    obj = bpy.context.active_object
    obj.name = name
    obj.scale = size
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    if bevel:
        mod = obj.modifiers.new("bevel", "BEVEL")
        mod.width = bevel
        mod.segments = 3
    obj.data.materials.append(mat(color, rough))
    if parent is not None:
        # loc는 부모 기준 좌표다
        obj.parent = parent
        obj.matrix_parent_inverse.identity()
        obj.location = loc
    for poly in obj.data.polygons:
        poly.use_smooth = True
    return obj


def _finish(obj: bpy.types.Object, loc: tuple[float, float, float], color: str,
            parent: bpy.types.Object | None, bevel: float, rough: float) -> bpy.types.Object:
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    if bevel:
        mod = obj.modifiers.new("bevel", "BEVEL")
        mod.width = bevel
        mod.segments = 3
    obj.data.materials.append(mat(color, rough))
    if parent is not None:
        rot = obj.rotation_euler.copy()
        obj.parent = parent
        obj.matrix_parent_inverse.identity()
        obj.location = loc
        obj.rotation_euler = rot
    for poly in obj.data.polygons:
        poly.use_smooth = True
    return obj


def cyl(name: str, radius: float, depth: float, loc: tuple[float, float, float], color: str,
        parent: bpy.types.Object | None = None, bevel: float = 0.0, rough: float = 0.6,
        rot: tuple[float, float, float] = (0, 0, 0), scale: tuple[float, float, float] = (1, 1, 1),
        verts: int = 32) -> bpy.types.Object:
    bpy.ops.mesh.primitive_cylinder_add(vertices=verts, radius=radius, depth=depth, location=loc, rotation=rot)
    obj = bpy.context.active_object
    obj.name = name
    obj.scale = scale
    return _finish(obj, loc, color, parent, bevel, rough)


def spike(name: str, base: Vector, direction: Vector, length: float, radius: float, color: str,
          parent: bpy.types.Object | None = None, soft: bool = False) -> bpy.types.Object:
    """뾰족한 머리카락 한 가닥: 밑면이 base에 있고 direction 쪽으로 뻗는다."""
    d = direction.normalized()
    center = base + d * (length / 2)
    bpy.ops.mesh.primitive_cone_add(vertices=10 if soft else 4, radius1=radius, radius2=0.0 if not soft else radius * 0.15,
                                    depth=length, location=tuple(center))
    obj = bpy.context.active_object
    obj.name = name
    obj.rotation_euler = d.to_track_quat("Z", "Y").to_euler()
    obj.scale = (1.0, 0.55 if not soft else 0.7, 1.0)
    o = _finish(obj, tuple(center), color, parent, 0.0, 0.55)
    if not soft:
        for poly in o.data.polygons:
            poly.use_smooth = False
    return o


def strand(name: str, base: Vector, d: Vector, n: Vector, length: float, width: float, color: str,
           parent: bpy.types.Object | None = None, curl: float = 0.35, flat: float = 0.32) -> bpy.types.Object:
    """납작하고 끝이 가는 머리 가닥. base에서 d 방향으로 뻗고, 넓은 면이 n(머리 바깥) 쪽을 본다.
    curl > 0이면 끝이 머리 쪽으로 말린다."""
    z = d.normalized()
    y = (n - z * n.dot(z)).normalized()
    x = y.cross(z)
    rot = Matrix((x, y, z)).transposed().to_euler()
    center = base + z * (length / 2)
    bpy.ops.mesh.primitive_cone_add(vertices=8, radius1=width / 2, radius2=width * 0.04, depth=length,
                                    location=tuple(center))
    obj = bpy.context.active_object
    obj.name = name
    obj.scale = (1.0, flat, 1.0)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    obj.rotation_euler = rot
    if curl:
        bend = obj.modifiers.new("curl", "SIMPLE_DEFORM")
        bend.deform_method = "BEND"
        bend.deform_axis = "X"
        bend.angle = -curl
    sub = obj.modifiers.new("smooth", "SUBSURF")
    sub.levels = 1
    sub.render_levels = 2
    obj.data.materials.append(mat(color, 0.5))
    if parent is not None:
        obj.parent = parent
        obj.matrix_parent_inverse.identity()
        obj.location = tuple(center)
        obj.rotation_euler = rot
    for poly in obj.data.polygons:
        poly.use_smooth = True
    return obj


_HAIR_MATS: dict[str, bpy.types.Material] = {}


HAIR_ASSETS = Path(__file__).resolve().parent.parent / "assets" / "hair"  # 머리 모델 파일

def hair_mat(color: str) -> bpy.types.Material:
    """머리카락 재질: 결 무늬(가는 줄)와 뿌리 쪽이 살짝 어두운 색."""
    if color in _HAIR_MATS:
        return _HAIR_MATS[color]
    m = bpy.data.materials.new(f"hair-{color}")
    m.use_nodes = True
    nt = m.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    bsdf.inputs["Roughness"].default_value = 0.72
    for key in ("Specular IOR Level", "Specular"):
        if key in bsdf.inputs:
            bsdf.inputs[key].default_value = 0.12
            break
    for key in ("Sheen Weight", "Sheen"):  # 가장자리에 부드러운 윤기
        if key in bsdf.inputs:
            bsdf.inputs[key].default_value = 0.05
            break
    coord = nt.nodes.new("ShaderNodeTexCoord")
    wave = nt.nodes.new("ShaderNodeTexWave")
    wave.wave_type = "BANDS"
    wave.bands_direction = "X"
    wave.inputs["Scale"].default_value = 9.0
    wave.inputs["Distortion"].default_value = 4.0
    wave.inputs["Detail"].default_value = 2.0
    nt.links.new(coord.outputs["Generated"], wave.inputs["Vector"])
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(coord.outputs["Generated"], sep.inputs["Vector"])
    base = hex_rgba(color)
    darker = tuple(c * 0.45 for c in base[:3]) + (1.0,)
    lighter = tuple(min(1.0, c * 1.18) for c in base[:3]) + (1.0,)
    ramp = nt.nodes.new("ShaderNodeValToRGB")  # 결 무늬
    ramp.color_ramp.elements[0].color = darker
    ramp.color_ramp.elements[1].color = lighter
    ramp.color_ramp.elements[0].position = 0.25
    nt.links.new(wave.outputs["Fac"], ramp.inputs["Fac"])
    mix = nt.nodes.new("ShaderNodeMixRGB")  # 결 무늬는 은은하게
    mix.inputs["Fac"].default_value = 0.08
    mix.inputs["Color1"].default_value = base
    nt.links.new(ramp.outputs["Color"], mix.inputs["Color2"])
    root = nt.nodes.new("ShaderNodeMixRGB")  # 뿌리(위) 쪽이 어둡게: 생성 좌표 z가 클수록 뿌리
    root.inputs["Color2"].default_value = darker
    rr = nt.nodes.new("ShaderNodeMapRange")
    rr.inputs["From Min"].default_value = 0.4
    rr.inputs["From Max"].default_value = 1.0
    rr.inputs["To Max"].default_value = 0.7
    nt.links.new(sep.outputs["Z"], rr.inputs["Value"])
    nt.links.new(rr.outputs["Result"], root.inputs["Fac"])
    nt.links.new(mix.outputs["Color"], root.inputs["Color1"])
    nt.links.new(root.outputs["Color"], bsdf.inputs["Base Color"])
    _HAIR_MATS[color] = m
    return m


def blade(name: str, base: Vector, d: Vector, n: Vector, length: float, width: float, color: str,
          parent: bpy.types.Object | None = None, curl: float = 0.0, thick: float = 0.12,
          hug=None, lift: float = 0.15, segs: int = 8, twist: float = 0.0, wave: float = 0.0,
          kink: bool = True) -> bpy.types.Object:
    """머리카락 덩어리 하나. 뿌리는 넓고 두껍고 끝으로 갈수록 가늘어지며 뾰족해진다.
    hug(점) -> (두상 표면 점, 바깥 방향)을 주면 덩어리가 두상을 따라 휘고, 끝만 lift만큼 뜬다.
    curl은 옆으로 휘는 정도. 단면은 렌즈 모양(가운데가 볼록)."""
    d = d.normalized()
    side0 = d.cross(n).normalized()
    spine: list[Vector] = []
    normals: list[Vector] = []
    spine_off: list[float] = []
    stack = random.uniform(0.0, 0.05)  # 덩어리마다 살짝 다른 높이 → 겹이 생긴다
    # ㄱ자 꺾임: 뿌리에서 머리 밖으로 뻗어 나가다가(ㅡ) 꺾여서 아래로 떨어진다(ㅣ)
    kink_at = random.uniform(0.28, 0.45) if kink else 2.0  # 뒤로 넘긴 가닥은 꺾지 않는다
    rise = min(0.5, 0.15 + lift * 1.3) if kink else min(0.6, lift * 1.2)  # 곧은 가닥은 lift만큼만 뜬다  # 앞부분이 머리에서 멀어지는 기울기
    kink_side = 0.0  # 꺾인 뒤에도 같은 방향으로 곧게 떨어진다
    down = Vector((0, 0, -1))
    pk = nk = None
    for i in range(segs + 1):
        t = i / segs
        raw = (base + d * (length * t) + side0 * (curl * 0.2 * length * t * t)
               + side0 * (wave * length * math.sin(math.pi * 1.5 * t) * t))
        base_off = thick * 0.5 + 0.012 + stack
        if t <= kink_at + 1e-6 or pk is None:
            if hug is not None:
                sp, sn = hug(raw)
                off = base_off + rise * length * t
                pt = sp + sn * off
            else:
                sn = n.normalized()
                off = 0.0
                pt = raw + sn * (rise * length * t)
            if t <= kink_at + 1e-6:
                pk, nk, dk = pt, sn, d
            spine.append(pt)
            normals.append(sn)
            spine_off.append(off)
            continue
        after = (t - kink_at) * length
        horiz = Vector((nk.x, nk.y, 0))
        horiz = horiz.normalized() if horiz.length > 1e-4 else Vector((0, 0, 0))
        fall = (down * 0.75 + dk * 0.25 + horiz * 0.2).normalized()
        pt = pk + fall * after + side0 * (after * kink_side) + nk * (after * 0.08)
        sn = nk
        off = 0.0
        if hug is not None:  # 떨어지는 부분이 머리 속으로 들어가지 않게
            sp, sn2 = hug(pt)
            off = (pt - sp).dot(sn2)
            if off < base_off:
                pt = sp + sn2 * base_off
                off = base_off
            sn = sn2
        spine.append(pt)
        normals.append(sn)
        spine_off.append(off)
    verts: list[tuple[float, float, float]] = []
    faces: list[tuple[int, ...]] = []
    ring = 4  # 양 끝 + 가운데 등선 → 각진 납작한 판
    for i in range(segs):
        t = i / segs
        tan = (spine[i + 1] - spine[i]).normalized()
        nn = (normals[i] - tan * normals[i].dot(tan)).normalized()
        bb = tan.cross(nn).normalized()
        # 뿌리에서 살짝 넓어졌다가 끝으로 뾰족하게 (잎 모양)
        w = width * 0.5 * (0.85 + 0.6 * t * (1 - t)) * (1.0 - t ** 1.3)
        th = thick * 0.5 * (1.0 - 0.7 * t)
        if twist:
            tw = twist * t
            bb, nn = (bb * math.cos(tw) + nn * math.sin(tw)), (nn * math.cos(tw) - bb * math.sin(tw))
        for k in range(ring):
            ang = 2 * math.pi * k / ring
            ridge = math.sin(ang) * th * (1.0 if math.sin(ang) > 0 else 0.35)
            v = spine[i] + bb * (math.cos(ang) * w) + nn * ridge
            if hug is not None and abs(math.cos(ang)) > 0.5:
                # 넓은 덩어리의 양 끝도 두상 곡면을 따라 감싸게 (가운데 등선과 같은 높이로)
                ep, en = hug(v)
                v = ep + en * (spine_off[i] + ridge)
            verts.append(tuple(v))
    tip = spine[-1] + (spine[-1] - spine[-2]) * 1.4
    verts.append(tuple(tip))
    tip_i = len(verts) - 1
    for i in range(segs - 1):
        for k in range(ring):
            a0, a1 = i * ring + k, i * ring + (k + 1) % ring
            faces.append((a0, a1, a1 + ring, a0 + ring))
    last = (segs - 1) * ring
    for k in range(ring):
        faces.append((last + k, last + (k + 1) % ring, tip_i))
    faces.append(tuple(range(ring - 1, -1, -1)))  # 뿌리 막기
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    obj.data.materials.append(hair_mat(color))
    # 끝은 뾰족하게 남기고 나머지만 부드럽게 (끝 꼭짓점에 주름 1.0)
    try:
        attr = mesh.attributes.get("crease_vert") or mesh.attributes.new("crease_vert", "FLOAT", "POINT")
        attr.data[tip_i].value = 1.0
    except (AttributeError, RuntimeError, TypeError):
        pass
    sub = obj.modifiers.new("smooth", "SUBSURF")  # 표면은 매끈하게
    sub.levels = 1
    sub.render_levels = 2
    for poly in obj.data.polygons:
        poly.use_smooth = True
    if parent is not None:
        obj.parent = parent
        obj.matrix_parent_inverse.identity()
        obj.location = (0, 0, 0)
    return obj


def blob(name: str, radius: float, loc: tuple[float, float, float], color: str,
         parent: bpy.types.Object | None = None, squash: float = 1.0) -> bpy.types.Object:
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2, radius=radius, location=loc)
    obj = bpy.context.active_object
    obj.name = name
    obj.scale = (1, 1, squash)
    o = _finish(obj, loc, color, parent, 0.0, 0.85)
    for poly in o.data.polygons:
        poly.use_smooth = False  # 각진 잎사귀 느낌
    return o


def soft_blob(name: str, radius: float, loc: tuple[float, float, float], color: str,
              parent: bpy.types.Object | None = None,
              scale: tuple[float, float, float] = (1.0, 1.0, 1.0)) -> bpy.types.Object:
    """말랑한 공: 매끈하게 다듬은 구, scale로 늘이고 줄인다 (인형 몸)."""
    bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=14, radius=radius, location=loc)
    obj = bpy.context.active_object
    obj.name = name
    obj.scale = scale
    o = _finish(obj, loc, color, parent, 0.0, 0.9)
    return o


def shade(color: str, k: float) -> str:
    r, g, b, _ = hex_rgba(color)
    to = lambda v: max(0, min(255, round((v ** (1 / 2.2)) * k * 255)))  # noqa: E731
    return f"#{to(r):02x}{to(g):02x}{to(b):02x}"


STYLE = "avatar"  # main()에서 plan의 style로 바꾼다
EYES_DIR: Path | None = None  # prepare 단계가 그린 눈 그림 폴더 (work/eyes/<캐릭터>/<표정>.png)
EYE_EXPRS = ("neutral", "happy", "sad", "angry", "surprised", "sleepy", "closed")
EYE_W, EYE_H = 0.24, 0.29
MOUTHS = ("cat", "open", "sad")
PLUSH_HEAD = (0.56, 0.5, 0.47, 0.48)  # 인형 머리 타원체: x, y, z 반지름, 중심 높이
MOUTH_SIZE = (0.15, 0.094, 1.0)  # 그린 눈 판 크기 (머리 지름 1.04)


def eye_mat(path: Path) -> bpy.types.Material:
    """눈 그림 한 장: 투명한 곳은 비치고, 살짝 스스로 빛나서 그늘에서도 또렷하게."""
    key = f"eye-{path}"
    if key in _MATS:
        return _MATS[key]
    m = bpy.data.materials.new(key)
    m.use_nodes = True
    nt = m.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = bpy.data.images.load(str(path), check_existing=True)
    tex.extension = "CLIP"
    nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(tex.outputs["Alpha"], bsdf.inputs["Alpha"])
    bsdf.inputs["Roughness"].default_value = 0.45
    for key_in in ("Specular IOR Level", "Specular"):
        if key_in in bsdf.inputs:
            bsdf.inputs[key_in].default_value = 0.2
            break
    emit = "Emission Color" if "Emission Color" in bsdf.inputs else "Emission"
    nt.links.new(tex.outputs["Color"], bsdf.inputs[emit])
    bsdf.inputs["Emission Strength"].default_value = 0.15
    if hasattr(m, "blend_method"):
        m.blend_method = "BLEND"
    if hasattr(m, "shadow_method"):
        m.shadow_method = "NONE"
    if hasattr(m, "surface_render_method"):
        m.surface_render_method = "BLENDED"
    m.use_backface_culling = False
    _MATS[key] = m
    return m

def empty(name: str, loc: tuple[float, float, float], parent: bpy.types.Object | None = None) -> bpy.types.Object:
    obj = bpy.data.objects.new(name, None)
    bpy.context.collection.objects.link(obj)
    obj.location = loc
    if parent is not None:
        obj.parent = parent
    return obj


# ---------- 캐릭터 ----------

DEFAULT_LOOK = {"skin": "#e8b38c", "shirt": "#f2b134", "pants": "#3a3f4b", "shoes": "#ffffff",
                "hair": "#3b2a1f", "hat": None, "cheek": None, "scale": 1.0, "inner": None,
                "hair_style": "short", "ears": None, "clip": None, "apron": None, "tail": None, "socks": None,
                "plush": None, "eye": "#151515", "turtle": None, "hair2": None, "scarf": None, "overalls": None}
SHADOW_COLOR = "#0f1016"


PROPS = ("cheese", "flower", "gift")


def make_prop(name: str, kind: str, parent: bpy.types.Object, loc: tuple[float, float, float]) -> bpy.types.Object:
    """손에 드는 소품. 손 자리의 빈 물체 아래에 만든다 (크기 0/1로 켜고 끈다)."""
    root = empty(name, loc, parent)
    if kind == "cheese":
        box(f"{name}_block", (0.34, 0.24, 0.2), (0, -0.04, 0), "#ffd23f", root, 0.03, 0.5)
        for i, (x, z) in enumerate(((-0.08, 0.03), (0.07, -0.04), (0.1, 0.05))):
            blob(f"{name}_hole{i}", 0.035, (x, -0.165, z), "#e0a91f", root)
        box(f"{name}_side", (0.02, 0.2, 0.16), (0.17, -0.04, 0), "#f6c22c", root, 0.01)
    elif kind == "flower":
        cyl(f"{name}_stem", 0.018, 0.42, (0, -0.04, 0.12), "#3f9a3a", root)
        leaf = soft_blob(f"{name}_leaf", 1.0, (0.05, -0.04, 0.08), "#4caf50", root, scale=(0.06, 0.02, 0.03))
        leaf.rotation_euler = (0, -0.6, 0)
        for i in range(6):
            a_ = i / 6 * 2 * math.pi
            soft_blob(f"{name}_petal{i}", 1.0, (0.07 * math.cos(a_), -0.06, 0.36 + 0.07 * math.sin(a_)), "#ff8fb8", root,
                      scale=(0.05, 0.02, 0.05))
        soft_blob(f"{name}_center", 1.0, (0, -0.08, 0.36), "#ffd23f", root, scale=(0.04, 0.025, 0.04))
    elif kind == "gift":
        box(f"{name}_box", (0.3, 0.26, 0.26), (0, -0.06, 0.05), "#5aa9e6", root, 0.02)
        box(f"{name}_band1", (0.06, 0.27, 0.27), (0, -0.06, 0.05), "#ff5c7a", root, 0.01)
        box(f"{name}_band2", (0.31, 0.27, 0.06), (0, -0.06, 0.05), "#ff5c7a", root, 0.01)
        for side, x in (("L", -0.06), ("R", 0.06)):
            soft_blob(f"{name}_bow{side}", 1.0, (x, -0.06, 0.22), "#ff5c7a", root, scale=(0.06, 0.03, 0.045))
    root.scale = (0, 0, 0)
    return root


def build_party(lines: list[dict], timings: list[dict], total: float, fps: int) -> None:
    """파티 장식: 깃발 줄, 풍선, 떨어지는 꽃가루. party가 켜진 줄에만 보인다."""
    if not any(l.get("party") for l in lines):
        return
    rnd = random.Random(11)
    root = empty("party", (0, 0, 0))
    colors = ["#ff5c7a", "#ffd23f", "#5aa9e6", "#7ed957", "#c08cff", "#ff9f43"]
    # 깃발 줄: 두 기둥 사이에 처진 줄
    for side, x in (("L", -4.2), ("R", 4.2)):
        cyl(f"party_pole{side}", 0.06, 3.6, (x, 3.2, 1.8), "#f3e3c8", root)
    n = 15
    for i in range(n):
        q = i / (n - 1)
        x = -4.0 + 8.0 * q
        z = 3.45 - 0.7 * (1 - (2 * q - 1) ** 2)
        bpy.ops.mesh.primitive_cone_add(vertices=3, radius1=0.22, radius2=0.0, depth=0.02, location=(x, 3.2, z - 0.22),
                                        rotation=(math.pi / 2, 0, math.pi))
        flag = bpy.context.active_object
        flag.name = f"party_flag{i}"
        flag.scale = (1.0, 1.4, 1.0)
        flag.data.materials.append(mat(colors[i % len(colors)], 0.5))
        flag.parent = root
    for i in range(n - 1):
        q0, q1 = i / (n - 1), (i + 1) / (n - 1)
        x0, x1 = -4.0 + 8.0 * q0, -4.0 + 8.0 * q1
        z0 = 3.45 - 0.7 * (1 - (2 * q0 - 1) ** 2)
        z1 = 3.45 - 0.7 * (1 - (2 * q1 - 1) ** 2)
        seg = cyl(f"party_rope{i}", 0.012, math.hypot(x1 - x0, z1 - z0), ((x0 + x1) / 2, 3.2, (z0 + z1) / 2),
                  "#ffffff", root)
        seg.rotation_euler = (0, math.atan2(x1 - x0, z1 - z0), 0)
    # 풍선 묶음 두 개
    for side, bx in (("L", -3.4), ("R", 3.4)):
        for k in range(4):
            bz = 2.4 + 0.45 * k + rnd.uniform(-0.1, 0.1)
            px = bx + rnd.uniform(-0.45, 0.45)
            soft_blob(f"party_balloon{side}{k}", 1.0, (px, 2.6 + rnd.uniform(-0.3, 0.3), bz),
                      colors[(k + (side == "R") * 2) % len(colors)], root, scale=(0.32, 0.32, 0.4))
            cyl(f"party_string{side}{k}", 0.008, bz - 0.9, (px, 2.6, (bz + 0.9) / 2 - 0.4), "#ffffff", root)
    root.scale = (0, 0, 0)
    pieces = []
    for i in range(120):
        bpy.ops.mesh.primitive_plane_add(size=0.09, location=(0, 0, 0))
        c = bpy.context.active_object
        c.name = f"confetti{i}"
        c.data.materials.append(mat(colors[i % len(colors)], 0.5, 0.2))
        pieces.append((c, rnd.uniform(-4.5, 4.5), rnd.uniform(-2.5, 3.5), rnd.uniform(0, 5.5), rnd.uniform(0.7, 1.4),
                       rnd.uniform(0, 6.28)))
    for i, line in enumerate(lines):
        on = 1.0 if line.get("party") else 0.0
        start = timings[i]["start"]
        end = timings[i + 1]["start"] if i + 1 < len(timings) else total
        f0, f1 = round(start * fps), round(end * fps)
        root.scale = (on, on, on)
        root.keyframe_insert("scale", frame=f0)
        for f in range(f0, f1, 1 if on else max(1, f1 - f0)):
            sec = f / fps
            for c, x, y, z0, speed, ph in pieces:
                z = 5.5 - ((5.5 - z0) + speed * sec) % 5.5
                c.location = (x + 0.15 * math.sin(sec * 2 + ph), y, z)
                c.rotation_euler = (sec * 3 + ph, sec * 2.3 + ph, 0)
                s = on
                c.scale = (s, s, s)
                c.keyframe_insert("location", frame=f)
                c.keyframe_insert("rotation_euler", frame=f)
                c.keyframe_insert("scale", frame=f)
    # 켜고 끄는 건 딱 끊기게 (보간하면 앞 줄에서 미리 보인다)
    for obj in [root, *(c for c, *_ in pieces)]:
        ad = obj.animation_data
        if ad and ad.action:
            for fc in ad.action.fcurves:
                for kp in fc.keyframe_points:
                    kp.interpolation = "CONSTANT"


class Character:
    """뿌리(root) → 엉덩이(hip) → 몸통, 다리 / 어깨 → 팔 / 목 → 머리(+얼굴). 앞은 -Y 방향."""

    def __init__(self, name: str, look: dict, pos: tuple[float, float]):
        lk = {**DEFAULT_LOOK, **(look or {})}
        self.shadow = lk.get("body") == "shadow"
        if self.shadow:  # 새까만 그림자: 몸 전체를 한 색으로, 장식은 없이, 눈만 빛난다
            lk.update(skin=SHADOW_COLOR, shirt=SHADOW_COLOR, pants=SHADOW_COLOR, shoes=SHADOW_COLOR,
                      hair=SHADOW_COLOR if lk.get("hair") else None,
                      hat=SHADOW_COLOR if lk.get("hat") else None, cheek=None, inner=None, apron=None,
                      outfit=None, hair2=None, scarf=None, overalls=None, eye_style="dot", body="person")
        self.name = name
        self.seed = sum(ord(c) for c in name)
        self.root = empty(f"{name}_root", (pos[0], pos[1], 0.0))
        s = float(lk["scale"])
        self.root.scale = (s, s, s)
        self.base_scale = s
        # 넘어질 때 발끝을 축으로 돌도록 한 단계 더 둔다
        self.tilt = empty(f"{name}_tilt", (0, 0, 0), self.root)
        self.plush = lk.get("body") == "plush"  # 인형 몸 (통통한 몸통, 짧은 팔다리, 동물 귀, 큰 꼬리, 리본)
        self.hip = empty(f"{name}_hip", (0, 0, 0.42 if self.plush else 0.9), self.tilt)
        if self.plush:
            self._plush_body(name, lk)
        else:
            self._person_body(name, lk)
        self.neck = empty(f"{name}_neck", (0, 0, 0.5 if self.plush else 0.95), self.torso)
        if lk.get("scarf") and not self.plush:
            self._scarf(name, lk["scarf"])
        self.head = empty(f"{name}_head", (0, 0, 0.0), self.neck)
        if STYLE == "avatar":
            if self.plush:
                # 인형 머리: 말랑한 둥근 공 (살짝 납작)
                soft_blob(f"{name}_headmesh", 1.0, (0, 0, PLUSH_HEAD[3]), lk["skin"], self.head,
                          scale=PLUSH_HEAD[:3])
            else:
                # 둥근 원통 머리
                cyl(f"{name}_headmesh", 0.52, 0.92, (0, 0, 0.5), lk["skin"], self.head, bevel=0.2)
            if lk.get("hair"):
                style = lk.get("hair_style") or "spiky"
                asset = HAIR_ASSETS / f"{style}.obj"
                if asset.exists():  # 손으로 만든 머리 모델이 있으면 그걸 쓴다 (town/assets/hair/README.md)
                    self._asset_hair(name, lk["hair"], asset)
                else:
                    {"bob": self._bob_hair, "slick": self._slick_hair, "ponytail": self._tail_hair,
                     "pigtails": self._tail_hair, "messy": self._messy_hair}.get(style, self._spiky_hair)(name, lk)
                if lk.get("hair2"):  # 앞머리 한쪽 브릿지
                    for az, ln in ((-0.4, 0.9), (-0.52, 0.8)):
                        self._lay(name, az, 0.95, ln, 0.34, lk["hair2"], sweep=0.04, out=0.03, curl=0.0, kink=False)
        else:
            box(f"{name}_headmesh", (0.98, 0.9, 0.9), (0, 0, 0.5), lk["skin"], self.head, 0.18)
            if lk.get("hair"):
                box(f"{name}_hair", (1.04, 0.96, 0.26), (0, 0.03, 0.92), lk["hair"], self.head, 0.1)
                if lk.get("hair_style") == "bob":
                    # 턱까지 오는 단발: 뒷머리, 옆머리, 앞머리
                    box(f"{name}_hairback", (1.08, 0.36, 0.92), (0, 0.33, 0.5), lk["hair"], self.head, 0.12)
                    for side, x in (("L", -0.53), ("R", 0.53)):
                        box(f"{name}_hairside{side}", (0.16, 0.86, 0.78), (x, 0.0, 0.48), lk["hair"], self.head, 0.07)
                    box(f"{name}_bangs", (1.0, 0.1, 0.13), (0, -0.46, 0.9), lk["hair"], self.head, 0.05)
                else:
                    box(f"{name}_hairback", (1.04, 0.3, 0.55), (0, 0.36, 0.7), lk["hair"], self.head, 0.08)
        if lk.get("ears") and not self.plush:
            # 곰돌이 귀 헤드폰: 머리 위 귀 + 양옆 이어컵
            ez = 1.12 if STYLE == "avatar" else 1.24  # 아바타는 머리카락이 낮아서 귀도 내려 앉힌다
            for side, x in (("L", -0.36), ("R", 0.36)):
                box(f"{name}_ear{side}", (0.3, 0.18, 0.28), (x, 0.0, ez), lk["ears"], self.head, 0.1)
                box(f"{name}_earin{side}", (0.16, 0.04, 0.14), (x, -0.09, ez - 0.02), "#fff4ea", self.head, 0.04)
                box(f"{name}_cup{side}", (0.16, 0.44, 0.44), (x * 1.75, 0.02, 0.5), lk["ears"], self.head, 0.08)
        if lk.get("clip") and not self.plush:  # 인형 몸은 clip 색을 목 리본에 쓴다
            box(f"{name}_clip", (0.14, 0.05, 0.14), (-0.3, -0.5, 0.86), lk["clip"], self.head, 0.04, 0.3)
            box(f"{name}_clipleaf", (0.1, 0.05, 0.05), (-0.3, -0.5, 0.95), "#4caf50", self.head, 0.02)
        if lk.get("hat"):
            box(f"{name}_hat", (1.1, 1.02, 0.36), (0, 0.02, 1.12), lk["hat"], self.head, 0.08)
            box(f"{name}_brim", (1.12, 0.4, 0.07), (0, -0.55, 0.96), lk["hat"], self.head, 0.03)
        if self.plush:
            self._plush_head(name, lk)
        if STYLE == "avatar":
            # 그려 넣은 듯한 얼굴: 세로로 긴 까만 눈, 굵은 눈썹, 가는 입
            self.eye_pivots, self.eyes, self.brows = [], [], []
            self.eye_sets: list[dict[str, bpy.types.Object]] = []
            r = 0.52
            eye_dir = EYES_DIR / name if EYES_DIR is not None else None
            drawn = eye_dir is not None and all((eye_dir / f"{e}{sfx}.png").exists() for e in EYE_EXPRS for sfx in ("", "_R"))
            for side, x in (("L", -0.19), ("R", 0.19)):
                fy = -math.sqrt(r * r - x * x) - 0.004
                pivot = empty(f"{name}_eyep{side}", (x, fy, 0.56), self.head)
                if drawn:
                    # 그린 애니메이션 눈: 표정마다 판 하나, 지금 표정만 보인다. 머리 곡면을 따라 살짝 돈다
                    sy, rot = self.front(x, 0.45)
                    pivot.location = (x, sy - 0.01, 0.45)
                    pivot.rotation_euler = rot
                    planes = {}
                    for expr in EYE_EXPRS:
                        bpy.ops.mesh.primitive_plane_add(size=1, location=(0, 0, 0), rotation=(math.pi / 2, 0, 0))
                        pl = bpy.context.active_object
                        pl.name = f"{name}_eye{side}_{expr}"
                        pl.data.materials.append(eye_mat(eye_dir / (f"{expr}_R.png" if side == "R" else f"{expr}.png")))
                        pl.parent = pivot
                        pl.scale = (EYE_W, EYE_H, 1.0)
                        planes[expr] = pl
                    self.eye_sets.append(planes)
                else:
                    eye = cyl(f"{name}_eye{side}", 0.07, 0.03, (0, 0, 0), lk["eye"], pivot, rough=0.3,
                              rot=(math.pi / 2, 0, 0), scale=(1.0, 1.75, 1.0), verts=20)
                    if self.shadow:  # 그림자 눈: 하얗게 빛나는 눈
                        eye.data.materials[0] = mat(lk["eye"] if lk["eye"] != "#151515" else "#f4f1ff", 0.3, 6.0)
                    self.eyes.append(eye)
                self.eye_pivots.append(pivot)
                brow = empty(f"{name}_browp{side}", (x, fy - 0.004, 0.76), self.head)
                if drawn and self.plush:  # 인형은 눈썹 없이
                    pass
                elif drawn:  # 가늘고 짧은 눈썹, 머리색을 어둡게
                    brow.location = (x * 1.0, fy - 0.012, 0.63)
                    brow.rotation_euler = (0, 0, math.asin(x / r))
                    box(f"{name}_brow{side}", (0.13, 0.02, 0.018), (0, 0, 0), shade(lk.get("hair") or lk["skin"], 0.6),
                        brow, 0.008, 0.6)
                else:
                    box(f"{name}_brow{side}", (0.21, 0.03, 0.055), (0, 0, 0), "#141414", brow, 0.012, 0.5)
                self.brows.append(brow)
            if lk.get("cheek") and drawn and (eye_dir / "blush.png").exists():
                for side, x in (("L", -0.33), ("R", 0.33)):
                    bpy.ops.mesh.primitive_plane_add(size=1, location=(0, 0, 0), rotation=(math.pi / 2, 0, 0))
                    pl = bpy.context.active_object
                    pl.name = f"{name}_cheek{side}"
                    pl.data.materials.append(eye_mat(eye_dir / "blush.png"))
                    pl.parent = self.head
                    sy, rot = self.front(x, 0.3)
                    pl.location = (x, sy - 0.012, 0.3)
                    pl.rotation_euler = (rot[0] + math.pi / 2, 0, rot[2])
                    pl.scale = (0.3, 0.19, 1.0)
            elif lk.get("cheek"):
                for side, x in (("L", -0.32), ("R", 0.32)):
                    box(f"{name}_cheek{side}", (0.13, 0.02, 0.06), (x, -math.sqrt(r * r - x * x) - 0.003, 0.4),
                        lk["cheek"], self.head, 0.02)
            self.mouth_set: dict[str, bpy.types.Object] = {}
            if drawn and all((eye_dir / f"mouth_{k}.png").exists() for k in MOUTHS):
                # 그린 입: 고양이 입(ω) / 벌린 입 / 슬픈 입 중 하나만 보인다
                self.mouth = empty(f"{name}_mouth", (0, -r - 0.012, 0.25), self.head)
                for k in MOUTHS:
                    bpy.ops.mesh.primitive_plane_add(size=1, location=(0, 0, 0), rotation=(math.pi / 2, 0, 0))
                    pl = bpy.context.active_object
                    pl.name = f"{name}_mouth_{k}"
                    pl.data.materials.append(eye_mat(eye_dir / f"mouth_{k}.png"))
                    pl.parent = self.mouth
                    pl.scale = MOUTH_SIZE if k == "cat" else (0.0, 0.0, 1.0)
                    self.mouth_set[k] = pl
            elif drawn:
                self.mouth = box(f"{name}_mouth", (0.09, 0.03, 0.022), (0, -r - 0.004, 0.25), "#8a3a40", self.head, 0.011,
                                 0.4)
            else:
                self.mouth = box(f"{name}_mouth", (0.17, 0.03, 0.028), (0, -r - 0.004, 0.3), "#2a1c1c", self.head, 0.01,
                                 0.4)
            if self.plush:  # 볼록한 입 주변 앞으로
                self.mouth.location = (0, -0.565, 0.25)
        else:
            face_y = -0.455
            # 눈은 위아래 크기로 표정을 낸다. 눈썹은 기울기로 화남/슬픔을 낸다
            self.eye_pivots, self.eyes, self.brows = [], [], []
            for side, x in (("L", -0.2), ("R", 0.2)):
                pivot = empty(f"{name}_eyep{side}", (x, face_y, 0.56), self.head)
                self.eyes.append(box(f"{name}_eye{side}", (0.13, 0.03, 0.2), (0, 0, 0), lk["eye"], pivot, 0.03, 0.3))
                self.eye_pivots.append(pivot)
                brow = empty(f"{name}_browp{side}", (x, face_y - 0.005, 0.76), self.head)
                box(f"{name}_brow{side}", (0.2, 0.03, 0.045), (0, 0, 0), lk.get("hair") or "#2a2a2a", brow, 0.015, 0.5)
                self.brows.append(brow)
            for side, x in (("L", -0.32), ("R", 0.32)):
                box(f"{name}_cheek{side}", (0.14, 0.02, 0.07), (x, face_y, 0.38), lk["cheek"], self.head, 0.02)
            self.mouth = box(f"{name}_mouth", (0.24, 0.03, 0.06), (0, face_y, 0.3), "#5a2222", self.head, 0.02, 0.4)
        # 머리 위 말풍선 (평소엔 크기 0)
        self.emotes: dict[str, bpy.types.Object] = {}
        for key, text, color in (("!", "!", "#ff4d4d"), ("?", "?", "#4d8dff"), ("zzz", "zzz", "#8a7dff"),
                                 ("...", "...", "#555555")):
            bpy.ops.object.text_add(location=(0, 0, 0))
            obj = bpy.context.active_object
            obj.name = f"{name}_emote{key}"
            obj.data.body = text
            obj.data.align_x = "CENTER"
            obj.data.extrude = 0.06
            obj.data.bevel_depth = 0.015
            obj.data.materials.append(mat(color, 0.4, 0.6))
            obj.parent = self.head
            obj.matrix_parent_inverse.identity()
            obj.location = (0.5, -0.1, 1.45)
            obj.rotation_euler = (math.radians(90), 0, 0)
            obj.scale = (0, 0, 0)
            self.emotes[key] = obj
        # 오른손 소품 (평소엔 크기 0)
        hand = self.arms[1]
        hand_z = -0.34 if self.plush else -0.98
        self.props = {k: make_prop(f"{name}_prop{k}", k, hand, (0, -0.1, hand_z)) for k in PROPS}
        # 상태 (줄이 바뀌어도 이어진다)
        self.x, self.y = float(pos[0]), float(pos[1])
        self.z = 0.0
        self.face = 0.0  # 몸 방향 (라디안, 0 = 카메라 쪽)
        if not hasattr(self, "eye_sets"):
            self.eye_sets = []
        self.down = False  # 넘어져 있는지
        if lk.get("no_shadow"):
            self._drop_shadow()

    def _drop_shadow(self) -> None:
        """땅에 그림자를 드리우지 않게: 이 캐릭터 재료만 따로 복사해서 그림자를 끈다."""
        copies: dict[str, bpy.types.Material] = {}
        stack = [self.root]
        while stack:
            obj = stack.pop()
            stack.extend(obj.children)
            if hasattr(obj, "visible_shadow"):
                obj.visible_shadow = False
            data = getattr(obj, "data", None)
            for i, m in enumerate(getattr(data, "materials", None) or []):
                if m is None:
                    continue
                if m.name not in copies:
                    c = m.copy()
                    if hasattr(c, "shadow_method"):
                        c.shadow_method = "NONE"
                    copies[m.name] = c
                data.materials[i] = copies[m.name]

    def front(self, x: float, z: float) -> tuple[float, tuple[float, float, float]]:
        """머리 앞면에서 (x, z) 자리의 y와, 그 자리에 붙일 판의 회전(곡면을 따라). 판은 rot 안에서 -Y를 본다."""
        if self.plush:
            a, b, c, hc = PLUSH_HEAD
            q = max(0.05, 1 - (x / a) ** 2 - ((z - hc) / c) ** 2)
            y = -b * math.sqrt(q)
            yaw = math.atan2(x / a ** 2, -y / b ** 2)
            pitch = math.atan2(-(z - hc) / c ** 2, -y / b ** 2)
            return y, (pitch, 0.0, yaw)
        r = 0.52
        return -math.sqrt(r * r - x * x) - 0.004, (0.0, 0.0, math.asin(x / r))

    def _decal(self, name: str, path: Path, parent: bpy.types.Object, loc: tuple[float, float, float],
               size: tuple[float, float]) -> bpy.types.Object:
        """블록 앞면(-Y)에 붙이는 그림 판."""
        bpy.ops.mesh.primitive_plane_add(size=1, location=(0, 0, 0), rotation=(math.pi / 2, 0, 0))
        pl = bpy.context.active_object
        pl.name = name
        pl.data.materials.append(eye_mat(path))
        pl.parent = parent
        pl.location = loc
        pl.scale = (size[0], size[1], 1.0)
        return pl

    def _person_body(self, name: str, lk: dict) -> None:
        """사람 몸: 네모난 다리·몸통·팔과 옷 장식."""
        outfit_dir = EYES_DIR / name if EYES_DIR is not None else None
        if lk.get("outfit") in ("cardigan", "blazer", "apron") and outfit_dir is not None and (outfit_dir / "outfit_front.png").exists():
            self._cardigan_body(name, lk, outfit_dir)
            return
        self.legs = []
        for side, x in (("L", -0.24), ("R", 0.24)):
            pivot = empty(f"{name}_leg{side}", (x, 0, 0), self.hip)
            box(f"{name}_legmesh{side}", (0.44, 0.46, 0.82), (0, 0, -0.43), lk.get("overalls") or lk["pants"], pivot, 0.05)
            box(f"{name}_shoe{side}", (0.46, 0.52, 0.14), (0, -0.02, -0.83), lk["shoes"], pivot, 0.05)
            if lk.get("socks"):
                box(f"{name}_sock{side}", (0.5, 0.5, 0.36), (0, 0, -0.6), lk["socks"], pivot, 0.08)
            self.legs.append(pivot)
        self.torso = empty(f"{name}_torso", (0, 0, 0.0), self.hip)
        box(f"{name}_body", (1.0, 0.52, 0.95), (0, 0, 0.48), lk["shirt"], self.torso, 0.08)
        if lk.get("inner"):
            # 앞이 열린 재킷 안의 셔츠 (V자) + 지퍼선 + 깃
            box(f"{name}_inner", (0.34, 0.03, 0.4), (0, -0.265, 0.72), lk["inner"], self.torso, 0.02)
            for side, x, ang in (("L", -0.13, -0.32), ("R", 0.13, 0.32)):
                lap = box(f"{name}_lapel{side}", (0.16, 0.035, 0.46), (x, -0.272, 0.7), shade(lk["shirt"], 0.8),
                          self.torso, 0.02)
                lap.rotation_euler = (0, ang, 0)
            box(f"{name}_zip", (0.025, 0.03, 0.5), (0.0, -0.268, 0.25), "#b8b8b8", self.torso, 0.005, 0.3)
            box(f"{name}_collar", (1.02, 0.56, 0.12), (0, 0.02, 0.93), shade(lk["shirt"], 0.85), self.torso, 0.05)
        if lk.get("apron"):
            box(f"{name}_apron", (0.66, 0.04, 0.95), (0, -0.28, 0.2), lk["apron"], self.torso, 0.03)
            box(f"{name}_apronstrap", (0.66, 0.04, 0.08), (0, -0.28, 0.72), lk["apron"], self.torso, 0.02)
        if lk.get("overalls"):
            self._overalls(name, lk["overalls"])
        if lk.get("turtle"):
            cyl(f"{name}_turtle", 0.36, 0.22, (0, 0, 1.0), lk["turtle"], self.torso, bevel=0.06)
        if lk.get("plush"):
            strap = box(f"{name}_strap", (0.07, 0.03, 1.15), (0.08, -0.275, 0.5), shade(lk["plush"], 0.85), self.torso, 0.01)
            strap.rotation_euler = (0, -0.62, 0)
            box(f"{name}_plush", (0.3, 0.24, 0.34), (0.42, -0.34, 0.12), lk["plush"], self.torso, 0.1)
            for side, x in (("L", 0.34), ("R", 0.5)):
                box(f"{name}_plushear{side}", (0.08, 0.06, 0.08), (x, -0.34, 0.31), lk["plush"], self.torso, 0.03)
        self.tail = None
        if lk.get("tail"):
            # 다람쥐 꼬리: 엉덩이 뒤에서 위로 말려 올라간다
            self.tail = empty(f"{name}_tail", (0, 0.32, 0.05), self.hip)
            box(f"{name}_tail1", (0.42, 0.36, 0.7), (0, 0.22, 0.25), lk["tail"], self.tail, 0.15)
            box(f"{name}_tail2", (0.56, 0.48, 0.85), (0, 0.42, 0.95), lk["tail"], self.tail, 0.2)
            box(f"{name}_tail3", (0.5, 0.42, 0.4), (0, 0.3, 1.45), lk["tail"], self.tail, 0.17)
        self.arms = []
        for side, x in (("L", -0.66), ("R", 0.66)):
            pivot = empty(f"{name}_arm{side}", (x, 0, 0.9), self.torso)
            box(f"{name}_armmesh{side}", (0.34, 0.38, 0.88), (0, 0, -0.42), lk["shirt"], pivot, 0.06)
            box(f"{name}_hand{side}", (0.32, 0.34, 0.2), (0, 0, -0.9), lk["skin"], pivot, 0.06)
            self.arms.append(pivot)

    def _overalls(self, name: str, color: str) -> None:
        """멜빵바지: 허리, 가슴판, 어깨 멜빵, 단추, 주머니."""
        dark = shade(color, 0.8)
        box(f"{name}_ovwaist", (1.03, 0.55, 0.3), (0, 0, 0.13), color, self.torso, 0.05)
        box(f"{name}_ovbib", (0.56, 0.04, 0.42), (0, -0.272, 0.42), color, self.torso, 0.03)
        box(f"{name}_ovpocket", (0.26, 0.02, 0.16), (0, -0.296, 0.42), dark, self.torso, 0.02)
        for side, x in (("L", -0.22), ("R", 0.22)):
            box(f"{name}_ovstrap{side}", (0.11, 0.04, 0.38), (x, -0.272, 0.78), color, self.torso, 0.015)
            box(f"{name}_ovstrapb{side}", (0.11, 0.54, 0.05), (x, 0, 0.965), color, self.torso, 0.015)
            box(f"{name}_ovback{side}", (0.11, 0.04, 0.6), (x, 0.272, 0.68), color, self.torso, 0.015)
            box(f"{name}_ovbtn{side}", (0.07, 0.03, 0.07), (x, -0.3, 0.6), "#e8c35a", self.torso, 0.02, 0.3)

    def _scarf(self, name: str, color: str) -> None:
        """끝이 해진 긴 목도리: 목에 두른 고리, 앞으로 늘어진 끝, 뒤로 날리는 끝."""
        dark = shade(color, 0.78)
        cyl(f"{name}_scarf", 0.44, 0.24, (0, 0, 0.98), color, self.torso, bevel=0.08, scale=(1.08, 0.86, 1.0))
        cyl(f"{name}_scarfband", 0.445, 0.05, (0, 0, 1.03), dark, self.torso, bevel=0.02, scale=(1.08, 0.86, 1.0))
        box(f"{name}_scarftail", (0.22, 0.07, 0.56), (0.24, -0.33, 0.66), color, self.torso, 0.03)
        box(f"{name}_scarfstripe", (0.225, 0.075, 0.05), (0.24, -0.33, 0.46), dark, self.torso, 0.01)
        for i, (dx, ln) in enumerate(((-0.07, 0.1), (0.0, 0.07), (0.07, 0.12))):  # 해진 끝 술 (꼬리 끝에 붙여서)
            box(f"{name}_scarffringe{i}", (0.06, 0.06, ln + 0.03), (0.24 + dx, -0.33, 0.39 - ln / 2), dark, self.torso,
                0.01)
        back = box(f"{name}_scarfback", (0.18, 0.06, 0.55), (-0.2, 0.36, 0.78), color, self.torso, 0.03)
        back.rotation_euler = (0.7, -0.15, 0)

    def _cardigan_body(self, name: str, lk: dict, tex: Path) -> None:
        """블록 몸 + 그린 옷: 니트 가디건(앞면 그림: 셔츠 깃·리본·단추·고무단), 고무단 소매, 주름치마, 무릎 양말."""
        knit = lk["shirt"]
        cuff = shade(knit, 1.08) if lk.get("outfit") == "cardigan" else (lk.get("inner") or "#ffffff")
        self.legs = []
        for side, x in (("L", -0.22), ("R", 0.22)):
            pivot = empty(f"{name}_leg{side}", (x, 0, 0), self.hip)
            box(f"{name}_legmesh{side}", (0.4, 0.42, 0.8), (0, 0, -0.42), lk["skin"], pivot, 0.05)
            box(f"{name}_sock{side}", (0.43, 0.45, 0.34), (0, 0, -0.66), lk.get("socks") or "#2b3550", pivot, 0.05)
            box(f"{name}_shoe{side}", (0.46, 0.54, 0.16), (0, -0.03, -0.84), lk["shoes"], pivot, 0.06)
            self.legs.append(pivot)
        self.torso = empty(f"{name}_torso", (0, 0, 0.0), self.hip)
        box(f"{name}_body", (1.0, 0.52, 0.95), (0, 0, 0.48), knit, self.torso, 0.06)
        self._decal(f"{name}_cardigan", tex / "outfit_front.png", self.torso, (0, -0.266, 0.48), (0.98, 0.93))
        # 치마: 몸통 아래로 살짝 넓게
        box(f"{name}_skirt", (1.08, 0.6, 0.42), (0, 0, -0.12), lk.get("skirt") or "#4b4d47", self.torso, 0.04)
        self._decal(f"{name}_skirtfront", tex / "outfit_skirt.png", self.torso, (0, -0.306, -0.12), (1.06, 0.41))
        if lk.get("outfit") == "apron":
            self._apron(name, lk.get("inner") or "#ffffff", tex)
        self.tail = None
        if lk.get("tail"):  # 작은 곰 꼬리
            self.tail = empty(f"{name}_tail", (0, 0.32, 0.05), self.hip)
            soft_blob(f"{name}_tail1", 1.0, (0, 0.06, 0.0), lk["tail"], self.tail, scale=(0.14, 0.12, 0.14))
        self.arms = []
        for side, x in (("L", -0.66), ("R", 0.66)):
            pivot = empty(f"{name}_arm{side}", (x, 0, 0.9), self.torso)
            box(f"{name}_armmesh{side}", (0.34, 0.38, 0.8), (0, 0, -0.38), knit, pivot, 0.06)
            box(f"{name}_cuff{side}", (0.37, 0.41, 0.14), (0, 0, -0.76), cuff, pivot, 0.04)
            box(f"{name}_hand{side}", (0.3, 0.32, 0.18), (0, 0, -0.9), lk["skin"], pivot, 0.06)
            self.arms.append(pivot)

    def _apron(self, name: str, color: str, tex: Path) -> None:
        """입체 앞치마: 가슴판, 어깨를 넘어 등으로 가는 끈, 허리끈과 등 뒤 리본, 치마 앞에 늘어진 자락, 가장자리 프릴."""
        t = self.torso
        line = shade(color, 0.82)

        def frill(prefix: str, a: tuple[float, float, float], b: tuple[float, float, float], n: int,
                  r: float = 0.034) -> None:
            for k in range(n + 1):
                q = k / n
                soft_blob(f"{name}_{prefix}{k}", 1.0, tuple(a[i] + (b[i] - a[i]) * q for i in range(3)), color, t,
                          scale=(r, r * 0.55, r))

        # 가슴판
        box(f"{name}_apronbib", (0.46, 0.03, 0.4), (0, -0.282, 0.58), color, t, 0.012)
        frill("bibfrL", (-0.245, -0.284, 0.4), (-0.245, -0.284, 0.78), 6)
        frill("bibfrR", (0.245, -0.284, 0.4), (0.245, -0.284, 0.78), 6)
        frill("bibfrT", (-0.2, -0.284, 0.79), (0.2, -0.284, 0.79), 6)
        if (tex / "apron_pocket.png").exists():
            self._decal(f"{name}_apronpocket", tex / "apron_pocket.png", t, (0, -0.3, 0.56), (0.2, 0.2))
        # 어깨끈: 앞 → 어깨 위 → 등
        for side, x in (("L", -0.19), ("R", 0.19)):
            box(f"{name}_strapF{side}", (0.07, 0.03, 0.2), (x, -0.28, 0.87), color, t, 0.01)
            box(f"{name}_strapT{side}", (0.07, 0.56, 0.03), (x, 0.0, 0.965), color, t, 0.01)
            strap = box(f"{name}_strapB{side}", (0.07, 0.03, 0.62), (x * 0.7, 0.28, 0.65), color, t, 0.01)
            strap.rotation_euler = (0, -0.25 if side == "L" else 0.25, 0)
        # 허리끈 (몸을 한 바퀴 감는다) + 등 뒤 리본
        box(f"{name}_apronwaist", (1.03, 0.57, 0.08), (0, 0, 0.34), color, t, 0.02)
        for side, x, ang in (("L", -0.11, 0.5), ("R", 0.11, -0.5)):
            loop = soft_blob(f"{name}_apronbow{side}", 1.0, (x, 0.31, 0.36), color, t, scale=(0.11, 0.04, 0.07))
            loop.rotation_euler = (0, ang, 0)
            tail = box(f"{name}_aprontail{side}", (0.06, 0.02, 0.3), (x * 0.7, 0.305, 0.18), color, t, 0.01)
            tail.rotation_euler = (0, ang * 0.4, 0)
        soft_blob(f"{name}_apronknot", 1.0, (0, 0.32, 0.36), line, t, scale=(0.04, 0.035, 0.045))
        # 치마 앞 자락: 허리에서 내려와 아래로 살짝 퍼진다
        skirt = box(f"{name}_apronskirt", (0.66, 0.03, 0.62), (0, -0.33, 0.0), color, t, 0.012)
        skirt.rotation_euler = (-0.06, 0, 0)
        frill("skfrB", (-0.33, -0.36, -0.31), (0.33, -0.36, -0.31), 9, 0.04)
        frill("skfrL", (-0.345, -0.345, -0.27), (-0.345, -0.33, 0.27), 7)
        frill("skfrR", (0.345, -0.345, -0.27), (0.345, -0.33, 0.27), 7)

    def _plush_body(self, name: str, lk: dict) -> None:
        """인형 몸: 말랑한 둥근 몸통, 짧고 동글동글한 팔다리, 엉덩이 뒤로 크게 말려 올라간 꼬리, 목에 빨간 리본."""
        fur = lk["shirt"]
        light = shade(fur, 1.22)
        self.legs = []
        for side, x in (("L", -0.2), ("R", 0.2)):
            pivot = empty(f"{name}_leg{side}", (x, 0, 0), self.hip)
            soft_blob(f"{name}_legmesh{side}", 1.0, (0, -0.02, -0.24), fur, pivot, scale=(0.17, 0.19, 0.2))
            soft_blob(f"{name}_paw{side}", 1.0, (0, -0.1, -0.36), light, pivot, scale=(0.13, 0.08, 0.07))
            self.legs.append(pivot)
        self.torso = empty(f"{name}_torso", (0, 0, 0.0), self.hip)
        soft_blob(f"{name}_body", 1.0, (0, 0, 0.18), fur, self.torso, scale=(0.42, 0.36, 0.4))
        soft_blob(f"{name}_belly", 1.0, (0, -0.25, 0.14), light, self.torso, scale=(0.26, 0.14, 0.27))
        # 목: 몸통 위와 머리 아래를 잇는 짧은 공 (머리가 떠 보이지 않게)
        soft_blob(f"{name}_neckmesh", 1.0, (0, 0, 0.52), fur, self.torso, scale=(0.27, 0.24, 0.14))
        bow = lk.get("clip") or "#d8303c"  # 목 리본
        for side, x, ang in (("L", -0.11, 0.35), ("R", 0.11, -0.35)):
            wing = soft_blob(f"{name}_bow{side}", 1.0, (x, -0.31, 0.47), bow, self.torso, scale=(0.1, 0.04, 0.075))
            wing.rotation_euler = (0, ang, 0)
        soft_blob(f"{name}_bowknot", 1.0, (0, -0.34, 0.47), shade(bow, 0.85), self.torso, scale=(0.045, 0.04, 0.05))
        self.tail = None
        if lk.get("tail"):
            # 몸보다 큰 꼬리: 엉덩이 뒤에서 위로 크게 말려 올라간다
            self.tail = empty(f"{name}_tail", (0, 0.3, 0.02), self.hip)
            for i, (y, z, r) in enumerate(((0.12, 0.08, 0.2), (0.32, 0.38, 0.27), (0.42, 0.76, 0.3),
                                           (0.3, 1.06, 0.25), (0.1, 1.15, 0.16))):
                soft_blob(f"{name}_tail{i}", r, (0, y, z), lk["tail"], self.tail)
            soft_blob(f"{name}_tailtip", 0.13, (0, 0.0, 1.1), shade(lk["tail"], 0.7), self.tail)
        self.arms = []
        for side, x in (("L", -0.4), ("R", 0.4)):
            pivot = empty(f"{name}_arm{side}", (x, 0, 0.38), self.torso)
            soft_blob(f"{name}_armmesh{side}", 1.0, (0, 0, -0.14), fur, pivot, scale=(0.12, 0.13, 0.2))
            soft_blob(f"{name}_hand{side}", 1.0, (0, -0.02, -0.3), light, pivot, scale=(0.11, 0.11, 0.08))
            self.arms.append(pivot)

    def _plush_head(self, name: str, lk: dict) -> None:
        """인형 머리 장식: 머리 위 둥근 동물 귀 두 개(안쪽은 밝은 색)와 볼록한 입 주변."""
        fur = lk["skin"]
        for side, x in (("L", -0.36), ("R", 0.36)):
            soft_blob(f"{name}_ear{side}", 1.0, (x, 0.02, 0.86), fur, self.head, scale=(0.17, 0.1, 0.16))
            soft_blob(f"{name}_earin{side}", 1.0, (x, -0.05, 0.85), shade(fur, 1.35), self.head, scale=(0.1, 0.05, 0.1))
        soft_blob(f"{name}_snout", 1.0, (0, -0.47, 0.3), shade(fur, 1.3), self.head, scale=(0.19, 0.08, 0.12))
        soft_blob(f"{name}_nose", 1.0, (0, -0.55, 0.35), "#3a2418", self.head, scale=(0.045, 0.025, 0.033))

    def _smooth_blob(self, name: str, r: float, loc: tuple[float, float, float], color: str,
                     squash: float = 1.0, scale_x: float = 1.0, scale_y: float = 1.0) -> bpy.types.Object:
        obj = blob(name, r, loc, color, self.head, squash=squash)
        obj.scale = (scale_x, scale_y, 1.0)
        obj.data.materials[0] = hair_mat(color)
        sub = obj.modifiers.new("smooth", "SUBSURF")
        sub.levels = 1
        sub.render_levels = 1
        for poly in obj.data.polygons:
            poly.use_smooth = True
        return obj

    # 머리를 덮는 바탕 껍질 (얼굴 앞은 머리통 안으로 숨는다)
    # 머리통: 반지름 0.52, 높이 0.04~0.96 원통, 모서리는 반지름 0.2로 둥글다(모서리 원 중심 r 0.32, z 0.76).
    HEAD_R, HEAD_TOP, CORNER_R = 0.52, 0.96, 0.2
    BASE_OFF = 0.035   # 헤어 베이스가 두피에서 떨어진 거리
    SHELL_C = Vector((0.0, 0.0, 0.55))  # 방위각·높이각을 잴 때의 중심

    def _profile(self, r: float, z: float, off: float) -> tuple[float, float, float, float]:
        """(r, z) 단면에서 머리통 표면을 off만큼 띄운 곡선 위 가장 가까운 점과 바깥 방향 (r, z, nr, nz)."""
        cr, cz = self.HEAD_R - self.CORNER_R, self.HEAD_TOP - self.CORNER_R
        ra, top, side = self.CORNER_R + off, self.HEAD_TOP + off, self.HEAD_R + off
        if r <= cr:                       # 윗면
            return r, top, 0.0, 1.0
        if z <= cz:                       # 옆면
            return side, z, 1.0, 0.0
        dr, dz = r - cr, z - cz           # 둥근 모서리
        ln = math.hypot(dr, dz) or 1.0
        return cr + dr / ln * ra, cz + dz / ln * ra, dr / ln, dz / ln

    def _hug(self, q: Vector) -> tuple[Vector, Vector]:
        """점 q를 헤어 베이스 표면(머리통 모양 + BASE_OFF)으로 옮기고 바깥 방향을 준다."""
        xy = Vector((q.x, q.y))
        r = xy.length
        dirxy = xy / r if r > 1e-6 else Vector((0.0, 1.0))
        pr, pz, nr, nz = self._profile(r, q.z, self.BASE_OFF)
        return (Vector((dirxy.x * pr, dirxy.y * pr, pz)),
                Vector((dirxy.x * nr, dirxy.y * nr, nz)).normalized())

    def _on_shell(self, az: float, el: float, lift: float = 0.02) -> tuple[Vector, Vector]:
        """방위각 az(0 = 얼굴 앞, +는 오른쪽), 높이각 el 방향에서 베이스 위 점과 바깥 방향."""
        u = Vector((math.sin(az) * math.cos(el), -math.cos(az) * math.cos(el), math.sin(el)))
        p, n = self._hug(self.SHELL_C + u)
        return p + n * lift, n

    def _hairline(self, az: float) -> float:
        """방위각별 머리선 높이: 이마는 눈썹 위, 귀 쪽은 중간, 뒤통수는 목덜미까지."""
        a = abs(math.atan2(math.sin(az), math.cos(az)))
        if a < 0.75:
            return 0.84
        if a < 1.6:
            return 0.84 - (a - 0.75) / 0.85 * 0.36
        return max(0.2, 0.48 - (a - 1.6) / 0.8 * 0.28)

    def _shell(self, name: str, hair: str, back_z: float = 1.0) -> None:
        """1층: 두피를 빈틈없이 덮는 헤어 베이스. 머리통 모양을 따라가고 아래 끝은 톱니 머리선."""
        cr, cz = self.HEAD_R - self.CORNER_R, self.HEAD_TOP - self.CORNER_R
        lb, la = cr, math.pi / 2 * self.CORNER_R       # 윗면 길이, 모서리 호 길이 (단면 기준)
        n_az, n_row = 56, 16
        rnd = random.Random(self.seed + 7)
        verts: list[tuple[float, float, float]] = [(0.0, 0.0, self.HEAD_TOP + self.BASE_OFF)]
        for i in range(n_az):
            az = 2 * math.pi * i / n_az
            dx, dy = math.sin(az), -math.cos(az)
            s_end = lb + la + (cz - self._hairline(az))
            s_end += (0.07 if i % 2 else -0.02) + rnd.uniform(-0.02, 0.02)  # 톱니 머리선
            for j in range(1, n_row + 1):
                sv = s_end * j / n_row
                if sv <= lb:
                    r, z = sv, self.HEAD_TOP
                elif sv <= lb + la:
                    ang = (sv - lb) / self.CORNER_R
                    r, z = cr + math.sin(ang) * self.CORNER_R, cz + math.cos(ang) * self.CORNER_R
                else:
                    r, z = self.HEAD_R, cz - (sv - lb - la)
                pr, pz, _, _ = self._profile(r, z, self.BASE_OFF)
                verts.append((dx * pr, dy * pr, pz))
        faces: list[tuple[int, ...]] = []
        for i in range(n_az):
            a0, a1 = 1 + i * n_row, 1 + ((i + 1) % n_az) * n_row
            faces.append((0, a0, a1))
            for j in range(n_row - 1):
                faces.append((a0 + j, a0 + j + 1, a1 + j + 1, a1 + j))
        mesh = bpy.data.meshes.new(f"{name}_shell")
        mesh.from_pydata(verts, [], faces)
        mesh.update()
        obj = bpy.data.objects.new(f"{name}_shell", mesh)
        bpy.context.collection.objects.link(obj)
        obj.data.materials.append(hair_mat(hair))  # 베이스도 머리색 그대로 (어두우면 구멍처럼 보인다)
        for poly in obj.data.polygons:
            poly.use_smooth = True
        sol = obj.modifiers.new("solid", "SOLIDIFY")
        sol.thickness = 0.02
        obj.parent = self.head
        obj.matrix_parent_inverse.identity()

    def _lay(self, name: str, az: float, el: float, length: float, width: float, color: str,
             sweep: float = 0.0, out: float = 0.12, curl: float = 0.35, back: float = 0.0,
             sharp: bool = True, twist: float | None = None, kink: bool | None = None) -> None:
        """두상 표면을 따라 내려오는 머리 덩어리. sweep은 옆으로 흐르는 정도, back은 뒤로 넘기는 정도,
        out은 끝이 뜨는 정도(lift)."""
        p, n = self._on_shell(az, el)
        down = Vector((0, 0, -1))
        t = (down - n * down.dot(n))
        if t.length < 1e-4:  # 정수리 꼭대기
            t = Vector((0, 1, 0)) - n * n.y
        t.normalize()
        side = n.cross(t).normalized()
        d = (t + side * sweep).normalized()
        if back:
            to_back = Vector((0, 1, 0))
            tb = (to_back - n * to_back.dot(n)).normalized()
            d = (tb * back + d * (1 - back)).normalized()
        self._strand_n = getattr(self, "_strand_n", 0) + 1
        if sharp:
            blade(f"{name}_blade{self._strand_n}", p, d, n, length, width * 1.25, color, self.head,
                  curl=curl, thick=min(0.075, width * 0.1), hug=self._hug, lift=out,
                  twist=0.0 if twist is None else twist,
                  wave=0.0, kink=(back < 0.8) if kink is None else kink)
        else:
            st = strand(f"{name}_strand{self._strand_n}", p, d, n, length, width, color, self.head, curl=curl)
            st.data.materials[0] = hair_mat(color)

    def _fringe(self, name: str, hair: str, dark: str, rnd: random.Random, count: int = 7, length: float = 0.42,
                sweep: float = 0.25, spread: float = 0.95) -> None:
        for i in range(count):
            az = -spread / 2 + spread * i / (count - 1) + rnd.uniform(-0.04, 0.04)
            self._lay(name, az, 0.62, length * rnd.uniform(0.9, 1.1), 0.26, hair if i % 2 else dark,
                      sweep=sweep + rnd.uniform(-0.08, 0.08), out=0.18, curl=0.25)

    def _tones(self, hair: str, rnd: random.Random):
        """은은한 명암 4가지 중 하나를 고르는 함수."""
        tones = [hair, shade(hair, 0.93)]
        return lambda: rnd.choices(tones, weights=(3, 1))[0]

    def _ring(self, name: str, rnd: random.Random, pick, count: int, a0: float, a1: float,
              el: tuple[float, float], ln: tuple[float, float], wd: tuple[float, float],
              lift: tuple[float, float], sweep: float, back: tuple[float, float] = (0.0, 0.0),
              curl: float = 0.5) -> None:
        """a0~a1도 사이를 count구역으로 나눠, 구역마다 무작위 위치·길이·폭·방향으로 넓은 덩어리를 놓는다."""
        for i in range(count):
            az = math.radians(a0 + (i + rnd.random()) * ((a1 - a0) / count))
            self._lay(name, az, rnd.uniform(*el), rnd.uniform(*ln), rnd.uniform(*wd), pick(),
                      sweep=rnd.uniform(-sweep, sweep), out=rnd.uniform(*lift), curl=rnd.uniform(-curl, curl),
                      back=rnd.uniform(*back))

    # 머리카락은 "큰 덩어리 몇 개"로 깔끔하게 짓는다.
    #  1층 _shell : 두피를 빈틈없이 덮는 베이스 (머리통 모양 그대로)
    #  2층 _clumps: 정수리·가운데·아래 줄에 큰 덩어리를 고르게 (위치는 살짝만 흔든다), 같은 방향으로 흐른다
    #  3층        : 앞머리·옆머리 (스타일마다 다르다)
    #  4층        : 정수리 가시 같은 포인트 (뾰족 머리만, 몇 개)

    def _clumps(self, name: str, rnd: random.Random, pick, rows, back: float = 0.0, kink: bool | None = None) -> None:
        """rows: (높이각, 개수, 시작각, 끝각, 길이, 폭, 뜨는 정도). 구역 가운데에 놓고 아주 조금만 흔든다."""
        for el, count, a0, a1, ln, wd, lift in rows:
            for i in range(count):
                t = (i + 0.5 + rnd.uniform(-0.12, 0.12)) / count
                az = math.radians(a0 + (a1 - a0) * t)
                self._lay(name, az, el + rnd.uniform(-0.04, 0.04), ln * rnd.uniform(0.94, 1.06),
                          wd * rnd.uniform(0.95, 1.05), pick(), sweep=0.0, out=lift, curl=0.0, back=back, kink=kink)

    def _asset_hair(self, name: str, hair: str, path: Path) -> None:
        """머리 모델 파일(OBJ, 이미 이 머리통 크기에 맞춰 둔 것)을 불러와 머리에 붙이고 머리색을 입힌다."""
        self._shell(name, hair)  # 모델 아래에 두피를 덮는 베이스
        before = set(bpy.data.objects)
        bpy.ops.wm.obj_import(filepath=str(path), forward_axis="Y", up_axis="Z")
        for obj in [o for o in bpy.data.objects if o not in before]:
            obj.name = f"{name}_hairmodel"
            obj.data.materials.clear()
            obj.data.materials.append(hair_mat(hair))
            for poly in obj.data.polygons:
                poly.use_smooth = True
            obj.parent = self.head
            obj.matrix_parent_inverse.identity()
            obj.location = (0, 0, 0)
            obj.rotation_euler = (0, 0, 0)

    def _bob_hair(self, name: str, lk: dict) -> None:
        """둥근 단발: 큰 덩어리가 턱 근처까지 둥글게 내려오고, 앞머리가 눈썹 위를 덮는다."""
        rnd = random.Random(self.seed)
        hair = lk["hair"]
        pick = self._tones(hair, rnd)
        self._shell(name, hair)
        self._clumps(name, rnd, pick, [
            (1.25, 6, -180, 180, 0.7, 0.85, 0.05),    # 정수리
            (0.6, 8, 52, 308, 0.95, 0.92, 0.04),      # 옆·뒤 (얼굴 앞은 비움)
            (0.15, 6, 80, 280, 0.8, 0.95, 0.03),      # 뒤 아래
        ])
        for side in (-1, 1):  # 얼굴 옆을 감싸는 머리
            self._lay(name, side * 1.05, 0.6, 0.95, 0.6, pick(), out=0.02, curl=0.0, kink=False)
        for i in range(5):  # 앞머리: 눈썹 위에서 끝난다
            az = -0.72 + (i + 0.5) * (1.44 / 5)
            self._lay(name, az, 1.0, 0.4, 0.62, pick(), out=0.02, curl=0.0, kink=False)
        p, n = self._on_shell(0.15, 1.3, 0.0)  # 바보털
        strand(f"{name}_ahoge", p, Vector((0.35, -0.3, 1.0)), Vector((0, -1, 0)), 0.34, 0.08, hair, self.head,
               curl=-0.9).data.materials[0] = hair_mat(hair)

    def _spiky_hair(self, name: str, lk: dict) -> None:
        """보라 레이어드 머리: 큰 덩어리가 머리 밖으로 뻗다가 꺾여 떨어지고(ㄱ자), 정수리 가시는 한쪽으로 솟는다.
        앞머리는 큰 삼각 덩어리가 눈썹 아래까지 곧게, 한 가닥은 한쪽 눈에 살짝 걸친다."""
        rnd = random.Random(self.seed)
        hair = lk["hair"]
        pick = self._tones(hair, rnd)
        self._shell(name, hair)
        self._clumps(name, rnd, pick, [
            (1.2, 7, -180, 180, 0.78, 0.9, 0.16),     # 정수리: 머리 밖으로 뻗어 볼륨
            (0.6, 8, 56, 304, 1.05, 0.95, 0.14),      # 옆·뒤 가운데
            (0.15, 6, 80, 280, 0.95, 0.95, 0.1),      # 뒤 아래
        ])
        lean = rnd.choice((-1, 1))
        for i in range(4):  # 앞머리: 큰 삼각 덩어리 4개
            az = -0.66 + (i + 0.5) * (1.32 / 4)
            self._lay(name, az, 0.98, 0.68, 0.72, pick(), sweep=-lean * 0.12, out=0.03, curl=0.0, kink=False)
        self._lay(name, -0.3 * lean, 0.95, 0.88, 0.6, pick(), sweep=-lean * 0.08, out=0.01, curl=0.0,
                  kink=False)  # 한쪽 눈에 살짝 걸치는 가닥
        for side in (-1, 1):  # 턱선까지 옆머리
            self._lay(name, side * 1.05, 0.62, 1.15, 0.6, pick(), out=0.1, curl=0.0)
        for i in range(3):  # 정수리 가시: 한쪽으로 몰려 솟는다
            az = lean * (1.0 + i * 0.6)
            self._lay(name, az, 1.1, 0.58, 0.48, pick(), out=0.42, curl=0.0, kink=False)

    def _messy_hair(self, name: str, lk: dict) -> None:
        """헝클어진 머리: 덩어리마다 뻗는 방향이 제각각이고, 정수리와 옆이 부스스하게 뜬다."""
        rnd = random.Random(self.seed + 11)
        hair = lk["hair"]
        pick = self._tones(hair, rnd)
        self._shell(name, hair)
        self._ring(name, rnd, pick, 8, -180, 180, (1.05, 1.3), (0.6, 0.78), (0.8, 0.95), (0.12, 0.24), 0.35, curl=0.25)
        self._ring(name, rnd, pick, 9, 56, 304, (0.5, 0.75), (0.85, 1.0), (0.85, 0.95), (0.08, 0.16), 0.3, curl=0.2)
        self._ring(name, rnd, pick, 6, 80, 280, (0.1, 0.3), (0.75, 0.9), (0.9, 0.95), (0.05, 0.1), 0.2, curl=0.1)
        for i in range(5):  # 앞머리: 길이와 방향이 들쭉날쭉
            az = -0.7 + (i + 0.5) * (1.4 / 5) + rnd.uniform(-0.05, 0.05)
            self._lay(name, az, 0.98, rnd.uniform(0.55, 0.8), 0.6, pick(), sweep=rnd.uniform(-0.3, 0.3),
                      out=rnd.uniform(0.03, 0.08), curl=0.0, kink=False)
        for side in (-1, 1):
            self._lay(name, side * 1.05, 0.62, 0.95, 0.6, pick(), sweep=side * 0.2, out=0.1, curl=0.1)
        for i in range(4):  # 위로 뻗친 가시 몇 개 (제각각 방향)
            az = rnd.uniform(-2.6, 2.6)
            self._lay(name, az, rnd.uniform(1.1, 1.3), rnd.uniform(0.4, 0.52), 0.5, pick(),
                      sweep=rnd.uniform(-0.5, 0.5), out=rnd.uniform(0.25, 0.38), curl=0.0, kink=False)

    def _slick_hair(self, name: str, lk: dict) -> None:
        """뒤로 빗어 넘긴 머리: 큰 덩어리가 이마에서 뒤로 눕고, 옆·뒤는 짧고 단정하게."""
        rnd = random.Random(self.seed)
        hair = lk["hair"]
        pick = self._tones(hair, rnd)
        self._shell(name, hair)
        self._clumps(name, rnd, pick, [
            (0.62, 5, -60, 60, 1.05, 0.85, 0.04),     # 이마 위에서 뒤로
            (1.05, 5, -75, 75, 0.95, 0.85, 0.04),
        ], back=1.0, kink=False)
        self._clumps(name, rnd, pick, [
            (0.35, 9, 60, 300, 0.55, 0.9, 0.02),      # 옆·뒤 짧게
            (1.1, 5, 80, 280, 0.75, 0.88, 0.03),
        ], kink=False)

    def _tail_hair(self, name: str, lk: dict) -> None:
        """포니테일(뒤로 하나) 또는 양갈래(옆으로 둘). 머리는 묶는 쪽으로 쓸리고, 다발은 큰 덩어리가 흘러내린다."""
        rnd = random.Random(self.seed)
        hair = lk["hair"]
        pick = self._tones(hair, rnd)
        tie = lk.get("clip") or "#ff5d8f"
        pony = lk.get("hair_style") == "ponytail"
        self._shell(name, hair)
        self._clumps(name, rnd, pick, [
            (1.2, 6, -180, 180, 0.72, 0.88, 0.03),
            (0.5, 8, 56, 304, 0.62, 0.92, 0.02),
        ], back=0.5 if pony else 0.0, kink=False)
        for i in range(5):  # 앞머리
            az = -0.72 + (i + 0.5) * (1.44 / 5)
            self._lay(name, az, 1.0, 0.45, 0.62, pick(), out=0.02, curl=0.0, kink=False)
        for side in (-1, 1):  # 얼굴 옆 머리
            self._lay(name, side * 1.0, 0.6, 0.85, 0.42, pick(), out=0.02, curl=0.0, kink=False)
        if pony:
            roots = [(Vector((0.0, 0.62, 0.98)), Vector((0.0, 0.45, -1.0)))]
        else:
            roots = [(Vector((-0.6, 0.12, 0.9)), Vector((-0.4, 0.1, -1.0))),
                     (Vector((0.6, 0.12, 0.9)), Vector((0.4, 0.1, -1.0)))]
        for k, (root, d) in enumerate(roots):
            box(f"{name}_tie{k}", (0.18, 0.18, 0.12), tuple(root), tie, self.head, 0.05)
            out_n = Vector((root.x, root.y, 0)).normalized()
            for j in range(6):  # 묶은 다발: 넓은 덩어리가 겹쳐 흘러내린다
                ang = 2 * math.pi * j / 6 + rnd.uniform(-0.3, 0.3)
                rad = Vector((math.cos(ang), math.sin(ang), 0))
                dj = (d.normalized() + rad * rnd.uniform(0.06, 0.16)).normalized()
                blade(f"{name}_bunch{k}_{j}", root + rad * 0.07 - Vector((0, 0, 0.04)), dj, rad,
                      rnd.uniform(0.85, 1.05), rnd.uniform(0.6, 0.7), pick(), self.head, thick=0.045,
                      curl=0.0, twist=0.0, wave=0.0)

    def head_world(self) -> Vector:
        return Vector((self.x, self.y, self.z + 2.4 * self.root.scale[2]))


# ---------- 세트 ----------


TIME_RIG: dict = {}  # 낮/밤을 줄마다 바꿀 때 쓰는 것들 (build_town이 채운다)
NIGHT_SKY = "#141c3a"


def build_town(seed: int, palette: dict, night: bool = False, mixed: bool = False) -> None:
    """night = 밤 장면이 있다. mixed = 낮과 밤이 섞여 있어서 줄마다 바꾼다 (set_time)."""
    rnd = random.Random(seed)
    if night and not mixed:  # 밤만: 기본 색을 어둡고 푸르게
        palette = {"ground": "#2f5a3c", "road": "#5d6270", "sky": NIGHT_SKY, **palette}
    win_mat = None
    if night:  # 창문은 한 재료를 같이 써서 낮(하늘색)과 밤(불빛)을 한 번에 바꾼다
        win_mat = mat("#ffd27a", 0.5, 3.0).copy() if not mixed else mat("#9fd6ff", 0.2, 0.001).copy()
        win_mat.name = "window_shared"
    clouds = []
    bpy.ops.mesh.primitive_plane_add(size=120, location=(0, 0, 0))
    ground = bpy.context.active_object
    ground.data.materials.append(mat(palette.get("ground", "#7cc96b"), 0.9))
    box("road", (120, 4.5, 0.04), (0, 2.5, 0.02), palette.get("road", "#c9c3b6"), bevel=0, rough=0.9)
    house_colors = ["#f6d6a8", "#bfe3f2", "#f7b7a3", "#d8c7f0", "#fff1a8", "#c8ebc0"]
    roof_colors = ["#d9574a", "#4f7fd1", "#8c5a3c", "#e08a3a"]
    for i, x in enumerate(range(-24, 25, 6)):
        w, d, h = rnd.uniform(3.6, 4.8), rnd.uniform(3.2, 4.2), rnd.uniform(2.6, 4.2)
        y = 9 + rnd.uniform(-0.6, 1.2)
        box(f"house{i}", (w, d, h), (x, y, h / 2), rnd.choice(house_colors), bevel=0.12)
        roof = box(f"roof{i}", (w + 0.5, d + 0.5, 0.5), (x, y, h + 0.25), rnd.choice(roof_colors), bevel=0.15)
        roof.scale = (1, 1, 1)
        box(f"door{i}", (0.9, 0.08, 1.6), (x + rnd.uniform(-0.8, 0.8), y - d / 2 - 0.02, 0.8), "#7a4b2a", bevel=0.04)
        for wx in (-w / 4, w / 4):
            win = box(f"win{i}_{wx:.1f}", (0.8, 0.06, 0.8), (x + wx, y - d / 2 - 0.03, h * 0.62), "#9fd6ff",
                      bevel=0.03, rough=0.2)
            if win_mat is not None:  # 불 켜지는 창문
                win.data.materials[0] = win_mat
    for i in range(16):
        x = rnd.uniform(-26, 26)
        y = rnd.choice([rnd.uniform(-9, -5), rnd.uniform(13, 18)])
        if y < 0 and abs(x) < 11:  # 카메라 앞을 가리지 않게 앞쪽 나무는 화면 밖 옆으로
            x = math.copysign(rnd.uniform(11, 26), x or 1.0)
        trunk_h = rnd.uniform(0.8, 1.3)
        box(f"trunk{i}", (0.35, 0.35, trunk_h), (x, y, trunk_h / 2), "#8b5a35", bevel=0.04)
        size = rnd.uniform(1.4, 2.2)
        if STYLE == "avatar":
            for k in range(4):
                blob(f"leaves{i}_{k}", size * rnd.uniform(0.45, 0.62),
                     (x + rnd.uniform(-0.5, 0.5), y + rnd.uniform(-0.4, 0.4), trunk_h + size * rnd.uniform(0.35, 0.8)),
                     rnd.choice(["#3f8f3a", "#4f9e45", "#356f30", "#5aa84c"]))
        else:
            box(f"leaves{i}", (size, size, size), (x, y, trunk_h + size / 2 - 0.1),
                rnd.choice(["#4caf50", "#5cbf60", "#3e9e48"]), bevel=0.25)
    if STYLE == "avatar":
        # 집 앞 덤불 줄: 가까운 컷에서 뒤로 흐릿한 초록이 보이게
        x = -26.0
        while x < 26:
            r = rnd.uniform(0.55, 0.95)
            blob(f"hedge{x:.1f}", r, (x, rnd.uniform(5.6, 6.6), r * 0.7),
                 rnd.choice(["#3f8f3a", "#4a9a40", "#356f30", "#57a34a"]), squash=0.85)
            x += rnd.uniform(0.7, 1.2)
        for i in range(12):
            r = rnd.uniform(1.6, 2.6)
            blob(f"bigtree{i}", r, (rnd.uniform(-24, 24), rnd.uniform(14, 20), rnd.uniform(3.5, 5.5)),
                 rnd.choice(["#2f6f2a", "#3a7f34", "#2a5f26"]))
    for i in range(0 if night and not mixed else 10):
        x = rnd.uniform(-20, 20)
        y = rnd.uniform(25, 40)
        z = rnd.uniform(9, 14)
        for j in range(3):
            clouds.append(box(f"cloud{i}_{j}", (rnd.uniform(2, 3.5), 1.4, rnd.uniform(1, 1.6)),
                              (x + j * 1.6, y, z + rnd.uniform(-0.3, 0.3)), "#ffffff", bevel=0.4, rough=1.0))
    world = bpy.context.scene.world or bpy.data.worlds.new("World")
    bpy.context.scene.world = world
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs["Color"].default_value = hex_rgba(palette.get("sky", "#8fd3ff"))
    world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.9
    bpy.ops.object.light_add(type="SUN", location=(5, -8, 12))
    sun = bpy.context.active_object
    sun.data.energy = 3.2
    if STYLE == "avatar":
        sun.data.energy = 3.0
        sun.data.angle = math.radians(8)  # 그림자 가장자리를 부드럽게
    sun.rotation_euler = (math.radians(50), math.radians(10), math.radians(25))
    if night:
        TIME_RIG.update(bg=world.node_tree.nodes["Background"], sun=sun, clouds=clouds, win=win_mat, stars=[],
                        day_sky=palette.get("sky", "#8fd3ff"), day_sun=(sun.data.energy, tuple(sun.rotation_euler)))
        sun.data.energy = 1.4  # 달빛: 푸르고 약하게
        sun.data.color = (0.62, 0.72, 1.0)
        sun.rotation_euler = (math.radians(50), math.radians(-20), math.radians(-30))
        moon = blob("moon", 2.4, (-7, 34, 17), "#fff6d8")
        moon.data.materials[0] = mat("#fff6d8", 0.5, 4.0)
        for poly in moon.data.polygons:
            poly.use_smooth = True
        for k in range(70):  # 별
            star = box(f"star{k}", (0.12, 0.05, 0.12), (rnd.uniform(-30, 30), 40, rnd.uniform(9, 30)), "#ffffff", bevel=0)
            star.data.materials[0] = mat("#ffffff", 0.5, rnd.uniform(2.0, 5.0))
            TIME_RIG["stars"].append(star)
        bpy.ops.object.light_add(type="AREA", location=(0, -6, 5))  # 캐릭터 얼굴이 보이게 은은한 앞빛
        fill = bpy.context.active_object
        fill.data.energy = 220
        fill.data.size = 8
        fill.data.color = (0.75, 0.8, 1.0)
        fill.rotation_euler = (math.radians(60), 0, 0)
        TIME_RIG.update(moon=moon, fill=fill)
        if mixed:
            TIME_RIG["night_sky"] = palette.get("night_sky", NIGHT_SKY)


def set_time(frame: int, night: bool) -> None:
    """이 프레임부터 낮/밤 (딱 끊기게 바뀐다)."""
    r = TIME_RIG
    bg, sun, fill = r["bg"], r["sun"], r["fill"]
    bg.inputs["Color"].default_value = hex_rgba(r.get("night_sky", NIGHT_SKY) if night else r["day_sky"])
    bg.inputs["Strength"].default_value = 1.6 if night else 0.9
    bg.inputs["Color"].keyframe_insert("default_value", frame=frame)
    bg.inputs["Strength"].keyframe_insert("default_value", frame=frame)
    sun.data.energy = 1.4 if night else r["day_sun"][0]
    sun.data.color = (0.62, 0.72, 1.0) if night else (1.0, 1.0, 1.0)
    sun.rotation_euler = (math.radians(50), math.radians(-20), math.radians(-30)) if night else r["day_sun"][1]
    sun.data.keyframe_insert("energy", frame=frame)
    sun.data.keyframe_insert("color", frame=frame)
    sun.keyframe_insert("rotation_euler", frame=frame)
    fill.data.energy = 220 if night else 0.0
    fill.data.keyframe_insert("energy", frame=frame)
    for obj, on in [(r["moon"], night), *((s, night) for s in r["stars"]), *((c, not night) for c in r["clouds"])]:
        obj.hide_render = not on
        obj.keyframe_insert("hide_render", frame=frame)
    bsdf = r["win"].node_tree.nodes["Principled BSDF"]
    color = hex_rgba("#ffd27a" if night else "#9fd6ff")
    bsdf.inputs["Base Color"].default_value = color
    bsdf.inputs["Emission Color"].default_value = color
    bsdf.inputs["Emission Strength"].default_value = 3.0 if night else 0.0
    for key in ("Base Color", "Emission Color", "Emission Strength"):
        bsdf.inputs[key].keyframe_insert("default_value", frame=frame)
    for fc_owner in (bg.id_data, sun.data, sun, fill.data, r["win"].node_tree, r["moon"], *r["stars"], *r["clouds"]):
        ad = getattr(fc_owner, "animation_data", None)
        if ad and ad.action:
            for fc in ad.action.fcurves:
                for kp in fc.keyframe_points:
                    kp.interpolation = "CONSTANT"


KO_FONT = [Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"),
           Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Black.ttc")]


def label(name: str, text: str, loc: tuple[float, float, float], size: float, color: str,
          emit: float = 0.0) -> bpy.types.Object | None:
    """앞(-Y)을 보는 글자. 한글 폰트가 없으면 건너뛴다."""
    font = next((p for p in KO_FONT if p.exists()), None)
    if font is None or not text:
        return None
    bpy.ops.object.text_add(location=loc, rotation=(math.radians(90), 0, 0))
    obj = bpy.context.active_object
    obj.name = name
    obj.data.body = text
    obj.data.font = bpy.data.fonts.load(str(font), check_existing=True)
    obj.data.size = size
    obj.data.extrude = 0.01
    obj.data.align_x = "CENTER"
    obj.data.align_y = "CENTER"
    obj.data.materials.append(mat(color, 0.7, emit))
    return obj


def banner(name: str, x: float, y: float, top: float, text: str, cloth: str, trim: str, w: float = 0.9,
           h: float = 2.6) -> None:
    """세로 현수막: 천 + 테두리 + 글자 한 자씩 세로로."""
    box(f"{name}_rod", (w + 0.25, 0.08, 0.08), (x, y, top + 0.05), "#3a2a2a", bevel=0.02)
    box(f"{name}_trim", (w + 0.08, 0.05, h + 0.08), (x, y + 0.03, top - h / 2), trim, bevel=0.01, rough=0.9)
    box(f"{name}_cloth", (w, 0.06, h), (x, y, top - h / 2), cloth, bevel=0.01, rough=0.95)
    chars = [c for c in text if not c.isspace()][:3]
    step = h / (len(chars) + 1) if chars else 0
    for k, c in enumerate(chars):
        label(f"{name}_t{k}", c, (x, y - 0.05, top - step * (k + 1)), w * 1.05, trim)


def gable_house(name: str, x: float, y: float, w: float, d: float, h: float, wall: str, roof: str, beam: str,
                face: float, rnd: random.Random) -> None:
    """뾰족 지붕 집. face는 정면이 보는 방향(라디안, 0 = -Y)."""
    root = empty(f"{name}_root", (x, y, 0))
    root.rotation_euler = (0, 0, face)
    box(f"{name}_wall", (w, d, h), (0, 0, h / 2), wall, parent=root, bevel=0.05, rough=0.95)
    pitch = math.radians(38)
    half = w / 2 + 0.25
    slope = half / math.cos(pitch)
    for side in (-1, 1):
        r = box(f"{name}_roof{side}", (slope, d + 0.5, 0.18),
                (side * half / 2, 0, h + math.tan(pitch) * half / 2), roof, parent=root, bevel=0.03, rough=0.9)
        r.rotation_euler = (0, -side * pitch, 0)
    # 앞쪽 박공 벽(세모)은 작은 상자를 쌓아 채운다
    rows = 5
    for k in range(rows):
        frac = 1 - (k + 0.5) / rows
        box(f"{name}_gab{k}", (w * frac, 0.1, math.tan(pitch) * half / rows),
            (0, -d / 2 + 0.05, h + math.tan(pitch) * half * (k + 0.5) / rows), wall, parent=root, bevel=0.0,
            rough=0.95)
    for bx in (-w / 2 + 0.08, w / 2 - 0.08):
        box(f"{name}_post{bx:.1f}", (0.14, 0.08, h), (bx, -d / 2 - 0.02, h / 2), beam, parent=root, bevel=0.0)
    box(f"{name}_mid", (w, 0.08, 0.14), (0, -d / 2 - 0.02, h * 0.55), beam, parent=root, bevel=0.0)
    for k, wx in enumerate((-w / 4, w / 4)):
        box(f"{name}_win{k}", (0.7, 0.05, 0.9), (wx, -d / 2 - 0.04, h * 0.75), "#ffcf7a", parent=root, bevel=0.02)
    box(f"{name}_door", (0.8, 0.06, 1.5), (rnd.uniform(-0.3, 0.3), -d / 2 - 0.04, 0.75), beam, parent=root,
        bevel=0.03)


def street_lamp(name: str, x: float, y: float, h: float = 3.4, light: bool = False) -> None:
    cyl(f"{name}_pole", 0.07, h, (x, y, h / 2), "#2c2326", verts=12)
    box(f"{name}_arm", (0.5, 0.06, 0.06), (x, y, h - 0.05), "#2c2326", bevel=0.0)
    box(f"{name}_cap", (0.42, 0.42, 0.12), (x, y, h + 0.28), "#2c2326", bevel=0.03)
    lamp = box(f"{name}_glass", (0.32, 0.32, 0.42), (x, y, h + 0.02), "#ffd890", bevel=0.03)
    lamp.data.materials.clear()
    lamp.data.materials.append(mat("#ffc870", 0.5, 1.6))
    if light:
        bpy.ops.object.light_add(type="POINT", location=(x, y - 0.3, h))
        pt = bpy.context.active_object
        pt.data.energy = 120
        pt.data.color = (1.0, 0.78, 0.5)
        pt.data.shadow_soft_size = 0.6


def build_plaza(seed: int, palette: dict, text: str) -> None:
    """현수막 광장: 자줏빛 바닥, 양옆 뾰족 지붕 집과 세로 현수막, 가로등, 끝에 돔 건물. 따뜻한 저녁빛."""
    rnd = random.Random(seed)
    cloth, trim = palette.get("banner", "#6e2438"), palette.get("banner_text", "#f3e3c8")
    bpy.ops.mesh.primitive_plane_add(size=160, location=(0, 0, 0))
    ground = bpy.context.active_object
    ground.data.materials.append(mat(palette.get("ground", "#7a4650"), 0.95))
    box("carpet", (5.2, 60, 0.03), (0, 22, 0.015), palette.get("road", "#5e2c3a"), bevel=0, rough=0.95)
    for i in range(40):  # 돌바닥 줄눈
        box(f"tile{i}", (14, 0.05, 0.035), (0, -6 + i * 1.2, 0.018), "#6a3a44", bevel=0, rough=0.95)
    walls = ["#efe0c4", "#e8d3b4", "#f2e6d0", "#e2c9a6"]
    roofs = ["#3d3540", "#4a3a44", "#353042"]
    for side in (-1, 1):
        for i in range(7):
            y = 3.5 + i * 4.2
            x = side * (6.2 + rnd.uniform(-0.2, 0.4))
            gable_house(f"h{side}_{i}", x, y, 3.8, 3.4, rnd.uniform(3.4, 4.4), rnd.choice(walls), rnd.choice(roofs),
                        "#4a3436", -side * math.radians(90), rnd)
            banner(f"b{side}_{i}", side * 4.1, y - 1.2, 4.4, text, cloth, trim)
            street_lamp(f"l{side}_{i}", side * 3.4, y + 1.0, light=(i < 2))
    # 끝의 돔 건물
    hy = 34
    box("hall", (22, 6, 8), (0, hy, 4), "#e9dcc2", bevel=0.1, rough=0.95)
    box("hall_top", (23, 6.4, 0.6), (0, hy, 8.3), "#d8c8aa", bevel=0.08)
    for k in range(13):
        cyl(f"col{k}", 0.38, 7.2, (-9 + k * 1.5, hy - 3.4, 3.6), "#f4ead6", verts=16)
    for k in range(4):
        box(f"step{k}", (12 - k, 1.2, 0.3), (0, hy - 4.6 + k * 0.4, 0.15 + k * 0.3), "#d8c8aa", bevel=0.03)
    cyl("drum", 6.5, 3.0, (0, hy + 1, 10), "#cfc2aa", verts=48)
    bpy.ops.mesh.primitive_uv_sphere_add(segments=48, ring_count=24, radius=6.3, location=(0, hy + 1, 11.4))
    dome = bpy.context.active_object
    dome.name = "dome"
    dome.scale = (1, 1, 0.8)
    _finish(dome, (0, hy + 1, 11.4), palette.get("dome", "#8e93a3"), None, 0.0, 0.8)
    for k in range(6):
        banner(f"hb{k}", -7.5 + k * 3, hy - 3.9, 7.4, text, cloth, trim, w=1.3, h=4.2)
    world = bpy.context.scene.world or bpy.data.worlds.new("World")
    bpy.context.scene.world = world
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs["Color"].default_value = hex_rgba(palette.get("sky", "#c9a9b6"))
    world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.75
    bpy.ops.object.light_add(type="SUN", location=(5, -8, 12))
    sun = bpy.context.active_object
    sun.data.energy = 2.6
    sun.data.color = (1.0, 0.84, 0.66)
    sun.data.angle = math.radians(12)
    sun.rotation_euler = (math.radians(55), math.radians(-15), math.radians(-20))
    bpy.ops.object.light_add(type="AREA", location=(0, -6, 5))
    fill = bpy.context.active_object
    fill.data.energy = 250
    fill.data.size = 8
    fill.data.color = (1.0, 0.88, 0.85)
    fill.rotation_euler = (math.radians(70), 0, 0)


# ---------- 애니메이션 ----------


ENERGY = 0.5  # main()에서 plan의 energy로 바꾼다


def ease(t: float) -> float:
    t = min(max(t, 0.0), 1.0)
    return t * t * (3 - 2 * t)


def overshoot(t: float) -> float:
    """0→1로 가다가 살짝 넘쳤다 돌아온다 (톡 튀어나오는 느낌)."""
    t = min(max(t, 0.0), 1.0)
    c = 2.2
    return 1 + (c + 1) * (t - 1) ** 3 + c * (t - 1) ** 2


def bounce_out(t: float) -> float:
    """바닥에 떨어져 통통 튀며 멈춘다."""
    t = min(max(t, 0.0), 1.0)
    n, d = 7.5625, 2.75
    if t < 1 / d:
        return n * t * t
    if t < 2 / d:
        t -= 1.5 / d
        return n * t * t + 0.75
    if t < 2.5 / d:
        t -= 2.25 / d
        return n * t * t + 0.9375
    t -= 2.625 / d
    return n * t * t + 0.984375


def hop(phase: float, height: float) -> tuple[float, float]:
    """웅크림 → 쭉 늘어나며 점프 → 착지하며 찌그러짐. (높이, 세로 늘림 비율)"""
    if phase < 0.18:
        return 0.0, 1.0 - 0.22 * ease(phase / 0.18)
    if phase < 0.82:
        q = (phase - 0.18) / 0.64
        arc = math.sin(q * math.pi)
        return height * arc, 1.0 + 0.16 * (1 - arc)
    k = (phase - 0.82) / 0.18
    return 0.0, 1.0 - 0.24 * math.sin(k * math.pi)


# 표정: 눈 세로 크기, 눈 높이 이동, 눈썹 안쪽 올림(+면 슬픔, -면 화남), 눈썹 높이 이동, 입 (가로, 세로)
FACES = {
    "neutral": (1.0, 0.0, 0.0, 0.0, (1.0, 1.0)),
    "happy": (0.28, 0.03, 0.1, 0.04, (1.6, 1.8)),
    "sad": (0.75, -0.02, 0.4, -0.01, (0.7, 0.7)),
    "angry": (0.8, 0.0, -0.45, -0.05, (1.3, 0.8)),
    "surprised": (1.45, 0.02, 0.0, 0.09, (0.9, 3.4)),
    "sleepy": (0.14, -0.03, 0.2, -0.02, (1.0, 1.0)),
}
FACE_BY_ACTION = {
    "jump": "happy", "dance": "happy", "laugh": "happy", "wave": "happy", "bounce": "happy", "spin": "happy",
    "surprised": "surprised", "float": "surprised", "fall": "surprised", "shake": "sad", "cry": "sad",
    "yawn": "sleepy", "run": "angry", "give": "happy", "hug": "happy", "wipe": "happy",
}
DIRECTIONS = {"left": -0.9, "right": 0.9, "back": math.pi, "front": 0.0}


def facing(ch: "Character", action: dict, targets: dict[str, tuple[float, float]]) -> float:
    if action.get("at") in targets:
        tx, ty = targets[action["at"]]
        if abs(tx - ch.x) + abs(ty - ch.y) > 0.01:
            return math.atan2(tx - ch.x, -(ty - ch.y))
    if action.get("look"):
        return DIRECTIONS.get(action["look"], ch.face)
    return ch.face


def pose(ch: "Character", action: dict, t: float, dur: float, frame: int, fps: int,
         targets: dict[str, tuple[float, float]], rest: float = 0.0) -> None:
    """한 프레임의 자세. t = 이 줄 안의 시간(초). 상태(x, y, z, 방향, 넘어짐)는 줄이 끝나면 확정된다.
    rest = 대사가 끝난 뒤 다음 줄까지 지난 시간(초). 그동안은 마지막 자세를 지키면서 숨쉬고 살짝 흔들려서
    화면이 멈춘 것처럼 보이지 않게 하고, 입은 다문다."""
    kind = action.get("do", "idle")
    sec = frame / fps
    p = t / max(dur, 0.01)
    w = ch.seed % 7  # 캐릭터마다 박자가 조금씩 다르게
    leg_l = leg_r = arm_l = arm_r = 0.0
    arm_l_side = arm_r_side = 0.0
    head_tilt = head_turn = head_roll = 0.0
    lean = 0.0  # 몸통 앞뒤 기울기
    sway = 0.0  # 엉덩이 좌우 흔들기
    stretch = 1.0
    tilt = 0.0  # 넘어짐 (뒤로 눕기 = -pi/2)
    x, y, z = ch.x, ch.y, ch.z
    turn = facing(ch, action, targets)
    face = action.get("face") or FACE_BY_ACTION.get(kind, "neutral")
    talk = 0.0

    if kind == "idle":
        # 숨쉬기 + 체중 옮기기 + 가끔 두리번
        z += 0.025 * math.sin(sec * 2 * math.pi * 0.9 + w)
        sway = 0.05 * math.sin(sec * 2 * math.pi * 0.35 + w)
        head_turn = 0.25 * math.sin(sec * 0.8 + w) * (1 if math.sin(sec * 0.31 + w) > 0.6 else 0.15)
        arm_l_side, arm_r_side = -0.06, 0.06
    elif kind in ("bounce", "jump"):
        rate, height = (1.7, 0.35) if kind == "bounce" else (1.2, 1.15)
        phase = (t * rate) % 1.0
        h, stretch = hop(phase, height)
        z += h
        up = h / height
        if kind == "jump":
            arm_l_side, arm_r_side = -2.7 * up, 2.7 * up
            leg_l, leg_r = 0.5 * up, 0.5 * up
            talk = 0.6
        else:
            arm_l_side, arm_r_side = -0.5 * up, 0.5 * up
    elif kind == "wave":
        arm_r_side = 2.6 + 0.1 * math.sin(t * 9)
        arm_r = 0.45 * math.sin(t * 2 * math.pi * 2.4)
        head_roll = 0.1 * math.sin(t * 2 * math.pi * 1.2)
        z += 0.04 * abs(math.sin(t * 2 * math.pi * 1.2))
        talk = 0.5
    elif kind == "shake":
        head_turn = 0.45 * math.sin(t * 2 * math.pi * 3) * (1 - 0.5 * p)
        arm_l_side, arm_r_side = -0.15, 0.15
        lean = 0.1
    elif kind == "nod":
        head_tilt = 0.28 * max(0.0, math.sin(t * 2 * math.pi * 2.2))
        z += 0.03 * max(0.0, math.sin(t * 2 * math.pi * 2.2))
        talk = 0.4
    elif kind == "yawn":
        k = math.sin(min(p / 0.75, 1.0) * math.pi)
        arm_l_side, arm_r_side = -2.9 * k, 2.9 * k
        head_tilt = -0.4 * k
        lean = -0.15 * k
        stretch = 1 + 0.08 * k
        face = "sleepy"
        talk = 0.0
        if not getattr(ch, "mouth_set", None):
            ch.mouth.scale = (1.0, 1.0, 1.0 + 5.0 * k)
    elif kind == "surprised":
        k = overshoot(p / 0.18)
        arm_l_side, arm_r_side = -1.4 * k, 1.4 * k
        arm_l, arm_r = -0.4 * k, -0.4 * k
        z += 0.35 * math.sin(min(p / 0.22, 1.0) * math.pi)
        lean = -0.12 * k
        stretch = 1 + 0.1 * math.sin(min(p / 0.22, 1.0) * math.pi)
    elif kind == "float":
        target = float(action.get("height", 3.0))
        k = ease(p)
        z = ch.z + (target - ch.z) * k
        turn += 0.2 * math.sin(t * 2.0)
        leg_l, leg_r = 0.35 * math.sin(t * 6), -0.35 * math.sin(t * 6)
        arm_l_side, arm_r_side = -1.2 - 0.4 * math.sin(t * 7), 1.2 + 0.4 * math.sin(t * 7)
        head_roll = 0.12 * math.sin(t * 2.5)
    elif kind == "land":
        k = bounce_out(p / 0.6)
        z = ch.z * (1 - k)
        stretch = 1 - 0.2 * max(0.0, 1 - abs(p - 0.35) / 0.15) if p < 0.6 else 1.0
        arm_l_side, arm_r_side = -0.8 * (1 - k), 0.8 * (1 - k)
    elif kind in ("walk", "run"):
        tx, ty = action.get("to", [ch.x, ch.y])
        fast = kind == "run"
        k = ease(p) if not fast else min(1.0, p * 1.1)
        x, y = ch.x + (tx - ch.x) * k, ch.y + (ty - ch.y) * k
        moving = 1.0 if k < 1 else 0.0
        cycle = t * 2 * math.pi * (3.0 if fast else 1.9)
        amp = 0.9 if fast else 0.6
        swing = amp * math.sin(cycle) * moving
        leg_l, leg_r, arm_l, arm_r = swing, -swing, -swing, swing
        if abs(tx - ch.x) + abs(ty - ch.y) > 0.01:
            turn = math.atan2(tx - ch.x, -(ty - ch.y))
        z += (0.12 if fast else 0.06) * abs(math.sin(cycle)) * moving
        lean = (0.3 if fast else 0.06) * moving
        sway = 0.06 * math.sin(cycle) * moving
    elif kind == "talk":
        talk = 1.0
        arm_r_side = 0.5 + 0.35 * math.sin(t * 4)
        arm_r = -0.4 - 0.2 * math.sin(t * 3)
        head_roll = 0.06 * math.sin(t * 3)
        z += 0.02 * abs(math.sin(t * 2 * math.pi * 2))
    elif kind == "spin":
        turn += 2 * math.pi * ease(p / 0.8) * float(action.get("turns", 1) or 1)
        h, stretch = hop(min(p / 0.8, 1.0), 0.4)
        z += h
        arm_l_side, arm_r_side = -1.5, 1.5
    elif kind == "dance":
        beat = t * 2 * math.pi * 2.0
        sway = 0.18 * math.sin(beat / 2)
        z += 0.12 * abs(math.sin(beat))
        arm_l_side = -1.2 - 1.0 * max(0.0, math.sin(beat / 2))
        arm_r_side = 1.2 + 1.0 * max(0.0, -math.sin(beat / 2))
        leg_l, leg_r = 0.3 * max(0.0, math.sin(beat / 2)), 0.3 * max(0.0, -math.sin(beat / 2))
        head_roll = 0.15 * math.sin(beat / 2)
        turn += 0.3 * math.sin(beat / 4)
    elif kind == "point":
        k = overshoot(p / 0.2)
        arm_r = -1.55 * k
        arm_r_side = 0.15
        lean = 0.08 * k
        talk = 0.8
    elif kind == "laugh":
        shake = math.sin(t * 2 * math.pi * 5)
        lean = -0.2 - 0.06 * shake
        head_tilt = -0.25 - 0.05 * shake
        z += 0.04 * abs(shake)
        arm_l, arm_r = -0.5, -0.5
        arm_l_side, arm_r_side = 0.35, -0.35
        if not getattr(ch, "mouth_set", None):
            ch.mouth.scale = (1.6, 1.0, 2.4 + 0.8 * abs(shake))
    elif kind == "cry":
        sob = math.sin(t * 2 * math.pi * 4)
        head_tilt = 0.25
        lean = 0.15
        z += 0.03 * abs(sob)
        arm_l, arm_r = -1.9, -1.9  # 손으로 눈가리기
        arm_l_side, arm_r_side = 0.35, -0.35
    elif kind == "fall":
        k = bounce_out(p / 0.55)
        tilt = -math.pi / 2 * k
        arm_l_side, arm_r_side = -1.6, 1.6
        leg_l, leg_r = 0.3 * k, -0.2 * k
    elif kind in ("give", "hug"):
        # 있으면 먼저 다가간다 (앞 40%), 그다음 건네거나 꼭 안는다
        tx, ty = action.get("to") or (ch.x, ch.y)
        k = ease(min(p / 0.4, 1.0))
        x, y = ch.x + (tx - ch.x) * k, ch.y + (ty - ch.y) * k
        moving = 1.0 if (k < 1 and abs(tx - ch.x) + abs(ty - ch.y) > 0.01) else 0.0
        if moving:
            cycle = t * 2 * math.pi * 2.4
            swing = 0.7 * math.sin(cycle)
            leg_l, leg_r, arm_l = swing, -swing, -swing
            z += 0.08 * abs(math.sin(cycle))
            if not action.get("at"):
                turn = math.atan2(tx - ch.x, -(ty - ch.y))
        q = max(0.0, (p - 0.4) / 0.6) if action.get("to") else p
        if kind == "give":
            r = overshoot(min(q / 0.25, 1.0)) if q > 0 else 0.0
            arm_r = -1.35 * r if not moving else -0.5
            arm_r_side = 0.1
            lean = 0.1 * r
            talk = 0.4
        else:
            r = overshoot(min(q / 0.25, 1.0)) if q > 0 else 0.0
            arm_l = arm_r = -1.25 * r if not moving else 0.0
            arm_l_side, arm_r_side = 0.55 * r, -0.55 * r
            lean = 0.14 * r
            sway = 0.1 * math.sin(t * 2 * math.pi * 0.9) * r
            z += 0.03 * abs(math.sin(t * 2 * math.pi * 1.2)) * r
    elif kind == "wipe":
        # 앞 절반: 손등으로 눈물 닦기, 뒤 절반: 팔 벌리고 활짝
        if p < 0.5:
            rub = math.sin(t * 2 * math.pi * 3)
            arm_l, arm_r = -1.9, -1.9
            arm_l_side, arm_r_side = 0.35 + 0.1 * rub, -0.35 - 0.1 * rub
            head_tilt = 0.18
            face = "sad"
        else:
            k = overshoot(min((p - 0.5) / 0.2, 1.0))
            arm_l_side, arm_r_side = -1.6 * k, 1.6 * k
            z += 0.25 * math.sin(min((p - 0.5) / 0.25, 1.0) * math.pi)
            head_tilt = -0.15 * k
            face = action.get("face") or "happy"
            talk = 0.5
    elif kind == "getup":
        k = overshoot(p / 0.5)
        tilt = -math.pi / 2 * (1 - k)
        if p > 0.5:
            h, stretch = hop(min((p - 0.5) / 0.4, 1.0), 0.3)
            z += h
        face = action.get("face") or "neutral"

    if ch.down and kind not in ("fall", "getup"):
        tilt = -math.pi / 2
        leg_l = 0.15 * math.sin(sec * 3)
        face = action.get("face") or "sleepy"
    if ch.z > 0.5 and kind not in ("float", "land"):
        # 떠 있는 동안에는 둥둥
        leg_l, leg_r = 0.35 * math.sin(sec * 6), -0.35 * math.sin(sec * 6)
        if not (arm_l_side or arm_r_side):
            arm_l_side, arm_r_side = -1.2, 1.2
        z = z + 0.18 * math.sin(sec * 2)

    if rest > 0 and kind != "idle":
        # 줄 사이 쉼: 마지막 자세 + 숨쉬기, 체중 옮기기, 고개 살짝
        k = min(1.0, rest / 0.25)
        talk = 0.0
        if not ch.down:
            z += k * 0.022 * math.sin(sec * 2 * math.pi * 0.9 + w)
            sway += k * 0.04 * math.sin(sec * 2 * math.pi * 0.35 + w)
            head_turn += k * 0.08 * math.sin(sec * 1.3 + w)
            head_tilt += k * 0.04 * math.sin(sec * 1.7 + w * 2)

    # --- 움직임 크기 (plan의 energy, 1 = 원래 크기) ---
    e = ENERGY
    leg_l, leg_r, arm_l, arm_r = leg_l * e, leg_r * e, arm_l * e, arm_r * e
    arm_l_side = -0.06 + (arm_l_side + 0.06) * e if arm_l_side else 0.0
    arm_r_side = 0.06 + (arm_r_side - 0.06) * e if arm_r_side else 0.0
    head_tilt, head_turn, head_roll = head_tilt * e, head_turn * e, head_roll * e
    lean, sway = lean * e, sway * e
    stretch = 1 + (stretch - 1) * e
    if kind not in ("float", "land"):
        z = ch.z + (z - ch.z) * e
    if kind in ("spin",):
        pass  # 도는 각도는 그대로
    elif kind not in ("walk", "run"):
        turn = facing(ch, action, targets) + (turn - facing(ch, action, targets)) * e

    # --- 적용 ---
    # 옆으로 눕는다 (얼굴은 카메라 쪽, 머리는 -x 쪽)
    ch.root.location = (x, y, z + 0.55 * min(1.0, -tilt / (math.pi / 2)))
    ch.root.rotation_euler = (0, 0, turn)
    ch.tilt.rotation_euler = (0, tilt, 0)
    ch.hip.scale = (1 / stretch ** 0.5, 1 / stretch ** 0.5, stretch)
    ch.hip.rotation_euler = (0, sway, 0)
    ch.torso.rotation_euler = (lean, 0, 0)
    ch.legs[0].rotation_euler = (leg_l, 0, 0)
    ch.legs[1].rotation_euler = (leg_r, 0, 0)
    ch.arms[0].rotation_euler = (arm_l, arm_l_side, 0)
    ch.arms[1].rotation_euler = (arm_r, arm_r_side, 0)
    ch.neck.rotation_euler = (head_tilt, head_roll, head_turn)

    if ch.tail is not None:
        wag = 0.18 + 0.35 * (kind in ("jump", "dance", "laugh", "wave", "bounce", "run", "spin"))
        ch.tail.rotation_euler = (-0.15 + 0.08 * math.sin(sec * 2.2 + w), 0, wag * e * math.sin(sec * 3.0 + w))
        ch.tail.keyframe_insert("rotation_euler", frame=frame)

    eye_z, eye_up, brow_in, brow_up, (mouth_x, mouth_z) = FACES.get(face, FACES["neutral"])
    blink = 0.1 if (sec + w * 0.37) % 3.3 < 0.11 and eye_z > 0.5 else 1.0
    if ch.eye_sets:
        expr = "closed" if blink < 1.0 else (face if face in EYE_EXPRS else "neutral")
        for planes in ch.eye_sets:
            for key, pl in planes.items():
                on = 1.0 if key == expr else 0.0
                pl.scale = (EYE_W * on, EYE_H * on, 1.0)
                pl.keyframe_insert("scale", frame=frame)
    else:
        for i, pivot in enumerate(ch.eye_pivots):
            pivot.scale = (1.0 + 0.15 * (eye_z > 1.2), 1.0, eye_z * blink)
            pivot.location.z = 0.56 + eye_up
    for i, brow in enumerate(ch.brows):
        brow.rotation_euler = (0, -brow_in if i == 0 else brow_in, 0)
        brow.location.z = (0.63 if ch.eye_sets else 0.76) + brow_up + (0.04 if eye_z > 1.2 else 0.0)
    if getattr(ch, "mouth_set", None):
        talking = talk * abs(math.sin(t * 2 * math.pi * 3.3)) > 0.45
        if kind in ("yawn", "laugh") or face == "surprised" or talking:
            mk = "open"
        elif face in ("sad", "angry"):
            mk = "sad"
        else:
            mk = "cat"
        for k, pl in ch.mouth_set.items():
            pl.scale = MOUTH_SIZE if k == mk else (0.0, 0.0, 1.0)
            pl.keyframe_insert("scale", frame=frame)
    elif kind not in ("yawn", "laugh"):
        open_ = 1.0 + 1.8 * talk * abs(math.sin(t * 2 * math.pi * 3.3))
        ch.mouth.scale = (mouth_x, 1.0, mouth_z * open_)

    held = action.get("hold")
    for key, obj in ch.props.items():
        s = 1.0 if key == held else 0.0
        obj.scale = (s, s, s)
        obj.keyframe_insert("scale", frame=frame)

    emote = action.get("emote")
    for key, obj in ch.emotes.items():
        if key == emote:
            k = overshoot(t / 0.3) * (1 - ease((t - (dur - 0.15)) / 0.15))
            obj.scale = (1.0 * k, 1.0 * k, 1.0 * k)
            obj.location.z = 1.45 + 0.06 * math.sin(t * 5)
        else:
            obj.scale = (0, 0, 0)

    for obj in (ch.root, ch.tilt, ch.hip, ch.torso, *ch.legs, *ch.arms, ch.neck, ch.mouth, *ch.eye_pivots,
                *ch.brows, *ch.emotes.values()):
        obj.keyframe_insert("location", frame=frame)
        obj.keyframe_insert("rotation_euler", frame=frame)
        obj.keyframe_insert("scale", frame=frame)


def settle(ch: "Character", action: dict, targets: dict[str, tuple[float, float]]) -> None:
    """줄이 끝날 때 상태를 확정한다."""
    kind = action.get("do", "idle")
    ch.face = facing(ch, action, targets)
    if kind in ("walk", "run") or (kind in ("give", "hug") and action.get("to")):
        tx, ty = action.get("to", [ch.x, ch.y])
        if abs(tx - ch.x) + abs(ty - ch.y) > 0.01 and not action.get("at"):
            ch.face = math.atan2(tx - ch.x, -(ty - ch.y))
        ch.x, ch.y = float(tx), float(ty)
    elif kind == "float":
        ch.z = float(action.get("height", 3.0))
    elif kind == "land":
        ch.z = 0.0
    elif kind == "fall":
        ch.down = True
    elif kind == "getup":
        ch.down = False
    if action.get("face_camera"):
        ch.face = 0.0


# ---------- 카메라 ----------

SHOTS = {
    # (뒤로 거리, 높이, 렌즈 mm, 바라보는 높이)
    "wide": (10.5, 2.4, 30, 1.9),
    "medium": (7.0, 2.3, 38, 1.9),
    "close": (4.6, 2.5, 50, 2.3),
}


def show(ch: "Character", frame: int, on: bool) -> None:
    """캐릭터를 이 프레임부터 보이게/안 보이게 (딱 끊기게)."""
    s = ch.base_scale if on else 0.0
    ch.root.scale = (s, s, s)
    ch.root.keyframe_insert("scale", frame=frame)
    for kp in ch.root.animation_data.action.fcurves.find("scale", index=0).keyframe_points:
        kp.interpolation = "CONSTANT"
    for idx in (1, 2):
        for kp in ch.root.animation_data.action.fcurves.find("scale", index=idx).keyframe_points:
            kp.interpolation = "CONSTANT"


def place_camera(cam: bpy.types.Object, shot: str, focus: Vector, t: float, t_norm: float, frame: int,
                 shake: bool, seed: int) -> None:
    back, height, lens, look_h = SHOTS.get(shot, SHOTS["medium"])
    push = 1.0 - 0.08 * ease(t_norm)  # 천천히 다가간다
    target = Vector((focus.x, focus.y, focus.z + look_h))
    loc = Vector((focus.x * 0.9, focus.y - back * push, focus.z + height))
    if shake and t < 0.45:
        amp = 0.18 * ENERGY * (1 - t / 0.45)
        loc.x += amp * math.sin(t * 95 + seed)
        loc.z += amp * math.sin(t * 77 + seed * 2)
    cam.location = loc
    cam.rotation_euler = (target - loc).to_track_quat("-Z", "Y").to_euler()
    if STYLE == "avatar":
        cam.data.dof.use_dof = True
        cam.data.dof.focus_distance = (target - loc).length
        cam.data.dof.aperture_fstop = {"close": 0.45, "medium": 0.8}.get(shot, 2.0)
        cam.data.keyframe_insert("dof.focus_distance", frame=frame)
        cam.data.keyframe_insert("dof.aperture_fstop", frame=frame)
    # 컷이 바뀌면 살짝 넓게 시작해서 확 다가간다
    punch = 0.14 * ENERGY
    cam.data.lens = lens * (1 - punch + punch * overshoot(t / 0.28))
    cam.keyframe_insert("location", frame=frame)
    cam.keyframe_insert("rotation_euler", frame=frame)
    cam.data.keyframe_insert("lens", frame=frame)


# ---------- 실행 ----------


def main(job_path: Path) -> None:
    job = json.loads(job_path.read_text(encoding="utf-8"))
    global ENERGY, STYLE, EYES_DIR
    ENERGY = float(job["plan"].get("energy", 0.5))
    STYLE = str(job["plan"].get("style", "avatar"))
    eyes = Path(job.get("eyes_dir") or job_path.parent / "eyes")
    EYES_DIR = eyes if eyes.is_dir() else None
    plan, timings = job["plan"], job["lines"]
    fps = int(job.get("fps", 30))
    scene = bpy.context.scene
    for obj in list(scene.objects):
        bpy.data.objects.remove(obj, do_unlink=True)

    if plan.get("place") == "plaza":
        build_plaza(int(plan.get("seed", 7)), plan.get("palette") or {}, str(plan.get("banner") or ""))
    else:
        times = [plan.get("time") or "day", *(ln.get("time") for ln in plan["lines"] if ln.get("time"))]
        build_town(int(plan.get("seed", 7)), plan.get("palette") or {}, "night" in times, len(set(times)) > 1)
    chars: dict[str, Character] = {}
    for name, spec in plan["characters"].items():
        chars[name] = Character(name, spec.get("look") or {}, tuple(spec.get("pos", [0, 0])))
    hidden = {name: bool(spec.get("hidden")) for name, spec in plan["characters"].items()}

    # 컷은 딱 끊기게: 새 키프레임을 보간 없이 (블렌더 4/5 모두 같은 방법)
    bpy.context.preferences.edit.keyframe_new_interpolation_type = "CONSTANT"
    build_party(plan["lines"], timings, float(job["total"]), fps)
    mixed = "night_sky" in TIME_RIG
    night_now = plan.get("time") == "night"
    toggles = {n for ln in plan["lines"] for n, a in (ln.get("actors") or {}).items() if a.get("hidden") is not None}
    for name in toggles | {n for n, h in hidden.items() if h}:
        show(chars[name], 0, not hidden[name])
    bpy.ops.object.camera_add()
    cam = bpy.context.active_object
    scene.camera = cam

    total_frames = max(1, round(float(job["total"]) * fps))
    frame_end = int(job.get("frame_end") or total_frames)
    for i, line in enumerate(plan["lines"]):
        start = timings[i]["start"]
        end = timings[i + 1]["start"] if i + 1 < len(timings) else float(job["total"])
        dur = timings[i]["end"] - start
        f0, f1 = round(start * fps), round(end * fps)
        acts = line.get("actors") or {}
        shake = bool(line.get("shake")) or line.get("sfx") in ("pop", "boing")
        targets = {n: (c.x, c.y) for n, c in chars.items()}
        if mixed and (i == 0 or line.get("time")):
            night_now = (line.get("time") or plan.get("time") or "day") == "night"
            set_time(f0, night_now)
        for name, act in acts.items():
            if act.get("hidden") is not None and act["hidden"] != hidden[name]:
                hidden[name] = bool(act["hidden"])
                show(chars[name], f0, not hidden[name])
        for f in range(f0, f1):
            if f >= frame_end + 1:
                break
            t = f / fps - start
            for name, ch in chars.items():
                pose(ch, acts.get(name, {"do": "idle"}), min(t, dur), dur, f, fps, targets, max(0.0, t - dur))
            focus_name = line.get("focus")
            if focus_name and focus_name in chars:
                fc = chars[focus_name]
                focus = Vector((fc.root.location.x, fc.root.location.y, max(0.0, fc.root.location.z - 0.55 * fc.down)))
                lying = min(1.0, max(0.0, -fc.tilt.rotation_euler.y / (math.pi / 2)))
                focus.z -= 1.4 * lying  # 넘어지면 카메라도 같이 낮추고 몸 가운데를 본다
                focus.x -= 1.1 * lying * fc.root.scale[0]
            else:
                focus = Vector((0, 0, 0))
            place_camera(cam, line.get("shot", "medium"), focus, t, (f - f0) / max(1, f1 - f0), f, shake, i)
        for name, ch in chars.items():
            settle(ch, acts.get(name, {"do": "idle"}), targets)

    scene.frame_start = int(job.get("frame_start") or 0)  # 나눠 그리기: 이 조각의 첫 프레임
    scene.frame_end = frame_end
    scene.render.fps = fps
    scene.render.resolution_x = int(job.get("width", 1080))
    scene.render.resolution_y = int(job.get("height", 1920))
    scene.render.resolution_percentage = 100
    engine = job.get("engine", "EEVEE")
    if engine == "CYCLES":
        scene.render.engine = "CYCLES"
        scene.cycles.device = "CPU"
        scene.cycles.samples = int(job.get("samples", 16))
        scene.cycles.use_denoising = bool(job.get("denoise", False))  # apt 블렌더에는 OIDN이 없다
    else:
        # 4.2~4.4는 BLENDER_EEVEE_NEXT, 그 밖은 BLENDER_EEVEE
        engines = {e.identifier for e in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items}
        scene.render.engine = "BLENDER_EEVEE_NEXT" if "BLENDER_EEVEE_NEXT" in engines else "BLENDER_EEVEE"
        scene.eevee.taa_render_samples = int(job.get("samples", 16))
        if hasattr(scene.eevee, "use_soft_shadows"):
            scene.eevee.use_soft_shadows = True
    scene.view_settings.view_transform = "Standard"
    if STYLE == "avatar":
        # 색은 그대로 두고(Standard) 살짝 대비만 (AgX는 피부가 잿빛이 된다)
        try:
            scene.view_settings.look = "Medium High Contrast"
        except TypeError:
            pass
        if hasattr(scene.eevee, "use_gtao"):
            scene.eevee.use_gtao = True  # 틈새 음영
            scene.eevee.gtao_distance = 0.8
            scene.eevee.gtao_factor = 1.2
    if hasattr(scene.render.image_settings, "media_type"):  # 블렌더 5: 영상 출력은 media_type부터
        scene.render.image_settings.media_type = "VIDEO"
    scene.render.image_settings.file_format = "FFMPEG"
    scene.render.ffmpeg.format = "MPEG4"
    scene.render.ffmpeg.codec = "H264"
    scene.render.ffmpeg.constant_rate_factor = "HIGH"
    if job.get("stills"):
        # 확인용: 정해진 프레임만 PNG로
        if hasattr(scene.render.image_settings, "media_type"):
            scene.render.image_settings.media_type = "IMAGE"
        scene.render.image_settings.file_format = "PNG"
        for f in job["stills"]:
            scene.frame_set(int(f))
            scene.render.filepath = str(Path(job["out"]).with_name(f"still_{int(f):04d}.png"))
            bpy.ops.render.render(write_still=True)
        return
    scene.render.filepath = str(job["out"])
    bpy.ops.render.render(animation=True)


if __name__ == "__main__":
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    if len(argv) != 2 or argv[0] != "--job":
        raise SystemExit("사용법: blender -b --factory-startup -P blender_scene.py -- --job job.json")
    main(Path(argv[1]))
