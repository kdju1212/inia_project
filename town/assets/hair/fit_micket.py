"""Micket의 CC0 머리 모델(.blend)을 우리 둥근 원통 머리통에 맞춰 OBJ로 내보낸다.

blender -b --factory-startup -P town/assets/hair/fit_micket.py -- <원본.blend> <나갈.obj>

원본 머리통을 타원체로 어림잡고, 머리카락 점마다 그 타원체에서 바깥으로 떨어진 정도를 재서
같은 방향의 우리 머리통(반지름 0.52, 높이 0.92, 모서리 0.2) 바깥에 다시 놓는다.
"""
import math
import sys

import bmesh
import bpy
from mathutils import Vector

R, BOT, TOP, CORNER = 0.52, 0.04, 0.96, 0.2  # 우리 머리통 (머리 기준 좌표)
CENTER = Vector((0, 0, 0.55))


def sdf(p: Vector) -> float:
    """둥근 원통 머리통까지의 거리 (안이면 음수)."""
    q = Vector((math.hypot(p.x, p.y) - (R - CORNER), abs(p.z - (TOP + BOT) / 2) - ((TOP - BOT) / 2 - CORNER)))
    out = Vector((max(q.x, 0.0), max(q.y, 0.0))).length
    return out + min(max(q.x, q.y), 0.0) - CORNER


def surface(d: Vector) -> tuple[Vector, Vector]:
    """CENTER에서 d 방향으로 나가 머리통 표면에 닿는 점과 그 자리의 바깥 방향."""
    lo, hi = 0.0, 2.0
    for _ in range(40):
        mid = (lo + hi) / 2
        if sdf(CENTER + d * mid) < 0:
            lo = mid
        else:
            hi = mid
    p = CENTER + d * lo
    e = 1e-4
    n = Vector((sdf(p + Vector((e, 0, 0))) - sdf(p - Vector((e, 0, 0))),
                sdf(p + Vector((0, e, 0))) - sdf(p - Vector((0, e, 0))),
                sdf(p + Vector((0, 0, e))) - sdf(p - Vector((0, 0, e))))).normalized()
    return p, n


def main(src: str, dst: str) -> None:
    bpy.ops.wm.open_mainfile(filepath=src)
    hair = [o for o in bpy.data.objects if o.type == "MESH"][0]
    me = hair.data.copy()
    me.transform(hair.matrix_world)
    bm = bmesh.new()
    bm.from_mesh(me)
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    xs, ys, zs = ([v.co[i] for v in bm.verts] for i in range(3))
    # 원본 머리통 어림: 가로 폭의 86%, 정수리는 머리카락 꼭대기보다 조금 아래
    rx = (max(xs) - min(xs)) / 2 * 0.86
    ry = rx * 1.08
    rz = rx * 1.12
    c = Vector(((max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2 + 0.06 * rx, max(zs) - 0.08 * rx - rz))
    # 원본 머리 반지름 1이 우리 머리 0.52쯤이 되게 바깥 거리를 줄인다
    k = 0.52
    for v in bm.verts:
        u = Vector(((v.co.x - c.x) / rx, (v.co.y - c.y) / ry, (v.co.z - c.z) / rz))
        dist = u.length
        d = u.normalized()
        p, n = surface(Vector((d.x, d.y, d.z * 0.85)).normalized())
        v.co = p + n * (0.035 + max(0.0, dist - 1.0) * k)
    bm.to_mesh(me)
    bm.free()
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o)
    obj = bpy.data.objects.new("hair", me)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    bpy.ops.wm.obj_export(filepath=dst, export_selected_objects=True, export_materials=False, export_uv=False,
                          forward_axis="Y", up_axis="Z")


if __name__ == "__main__":
    a = sys.argv[sys.argv.index("--") + 1:]
    main(a[0], a[1])
