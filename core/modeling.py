"""Detached modelling operations. Only mesh.model publishes results."""
import bmesh
from mathutils import Vector

TOOLS = [
    ('BOX', '底板 / Box', ''),
    ('CYLINDER', '圆柱 / Cylinder', ''),
    ('GRID', '网格 / Grid', ''),
    ('RING', '面环 / Ring', ''),
    ('LOOP', '边环 / Loop', ''),
    ('BOUNDARY', '边界 / Boundary', ''),
    ('REGION', '区域挤出 / Extrude', ''),
    ('RECESS', '凹槽 / Recess', ''),
    ('BEVEL', '倒角 / Bevel', ''),
    ('CUT', '环切滑移 / Slide', ''),
    ('WELD', '局部焊接 / Weld', ''),
    ('ACTIVE', '合到活动点 / Active', ''),
    ('FILL', '补面 / Fill', ''),
    ('CHECK', '体检 / Inspect', ''),
    ('OPEN', '体检允许开口 / Open', ''),
]


def build(bm, op, size, amount, depth, segments, axis, slide, profile):
    if op in ("BOX", "CYLINDER", "GRID"):
        if min(size) <= 0:
            raise ValueError("尺寸必须为正 / Positive dimensions required")
        if op == "BOX":
            bmesh.ops.create_cube(bm, size=1)
        elif op == "GRID":
            bmesh.ops.create_grid(bm, x_segments=segments, y_segments=segments, size=0.5)
        else:
            bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=max(3, segments),
                                 radius1=0.5, radius2=0.5, depth=1)
        bmesh.ops.scale(bm, vec=size, verts=list(bm.verts))
        return {"segments": segments}
    return _edit(bm, op, amount, depth, segments, axis, slide, profile)


def _edit(bm, op, amount, depth, segments, axis, slide, profile):
    edges = [e for e in bm.edges if e.select and not e.hide]
    if op in ("RING", "LOOP", "BOUNDARY"):
        if len(edges) != 1 or (op == "BOUNDARY" and not edges[0].is_boundary):
            raise ValueError("请选择一条有效边 / Select one valid edge")
        ring, stops = _walk(edges[0], op)
        for e in ring:
            e.select_set(True)
        return {"selected": len(ring), "stops": stops}
    faces = [f for f in bm.faces if f.select and not f.hide]
    if op == "REGION":
        if abs(amount) < 1e-9:
            return {"cancel": True}
        _extrude(bm, faces, amount, axis)
        return {"axis": axis}
    if op == "RECESS":
        if len(faces) != 1 or amount <= 0 or depth < 0:
            raise ValueError("选单面并检查偏移和深度 / Select one face and check values")
        face = faces[0]
        if not all(loop.is_convex for loop in face.loops):
            raise ValueError("凹面可能自交 / Use a convex face")
        normal = face.normal.copy()
        center = face.calc_center_median()
        clearance = min((center - e.verts[0].co).cross(
            (e.verts[1].co - e.verts[0].co).normalized()).length for e in face.edges)
        if amount >= clearance - 1e-8:
            raise ValueError("内插超限 / Inset too wide")
        bmesh.ops.inset_region(bm, faces=faces, thickness=amount, use_even_offset=True)
        bm.normal_update()
        if not face.is_valid or face.normal.dot(normal) < 0.99 or any(f.calc_area() < 1e-12 for f in bm.faces):
            raise ValueError("内插冲突 / Invalid inset")
        if depth:
            from mathutils.bvhtree import BVHTree
            tree = BVHTree.FromBMesh(bm)
            for point in [center, *(v.co for v in face.verts)]:
                hit = tree.ray_cast(point - normal * 1e-7, -normal, depth)
                if hit[0] is not None:
                    raise ValueError("深度穿透 / Depth crosses another face")
            _extrude(bm, [face], -depth, "NORMAL")
        return {"inset": True}
    if op == "BEVEL":
        if not edges or amount <= 0 or not 0 <= profile <= 1:
            raise ValueError("检查选边和宽度 / Select edges and check width")
        limit = min(link.calc_length() for edge in edges for v in edge.verts for link in v.link_edges)
        width = min(amount, limit * 0.49)
        bmesh.ops.bevel(bm, geom=edges, offset=width, segments=segments, profile=profile,
                        affect="EDGES", clamp_overlap=True)
        return {"offset_limit_bu": width, "clamped": width < amount}
    if op == "CUT":
        if len(edges) != 1 or abs(slide) >= 1:
            raise ValueError("选单边，滑移小于 1 / Select one edge and limit slide")
        ring, stops = _walk(edges[0], "RING")
        if stops or len(ring) < 2:
            raise ValueError("需要规则四边面 / Quad strip required")
        reference = edges[0].verts[1].co - edges[0].verts[0].co
        spans = []
        for edge in ring:
            a, b = (v.co.copy() for v in edge.verts)
            if (b-a).dot(reference) < 0:
                a, b = b, a
            if (b-a).length < 1e-8 or abs((b-a).normalized().dot(reference.normalized())) < 0.99:
                raise ValueError("只支持平行边环 / Parallel strip required")
            spans.append((a, b-a))
        original = set(bm.verts)
        bmesh.ops.subdivide_edges(bm, edges=list(ring), cuts=segments, use_grid_fill=True)
        for v in bm.verts:
            if v in original:
                continue
            for a, d in spans:
                t = (v.co - a).dot(d) / d.length_squared
                if 0 < t < 1 and (a+d*t-v.co).length < 1e-6:
                    v.co = a + d * (t + slide / (segments+1))
                    break
        return {"cuts": segments, "slide": slide}
    if op == "FILL":
        if not edges or not all(e.is_boundary for e in edges):
            raise ValueError("请选择封闭边界 / Select closed boundary")
        boundary = {v for e in edges for v in e.verts}
        if any(sum(e in edges for e in v.link_edges) != 2 for v in boundary):
            raise ValueError("边界未闭合 / Open boundary")
        added = bmesh.ops.holes_fill(bm, edges=edges, sides=0)["faces"]
        if not added:
            raise ValueError("未找到孔洞 / No hole")
        return {"filled": len(added)}
    if op in ("WELD", "ACTIVE"):
        selected = {v for v in bm.verts if v.select and not v.hide}
        count = len(bm.verts)
        if op == "ACTIVE":
            active = bm.select_history.active
            if active not in selected:
                raise ValueError("需要活动点 / Select active vertex last")
            bmesh.ops.pointmerge(bm, verts=list(selected), merge_co=active.co.copy())
        else:
            if amount < 0:
                raise ValueError("距离无效 / Invalid distance")
            while selected:
                pending = [selected.pop()]
                group = []
                while pending:
                    v = pending.pop()
                    group.append(v)
                    for e in v.link_edges:
                        other = e.other_vert(v)
                        if other in selected and not e.hide:
                            selected.remove(other)
                            pending.append(other)
                if len(group) > 1:
                    bmesh.ops.remove_doubles(bm, verts=group, dist=amount)
        return {"removed": count - len(bm.verts), "cancel": count == len(bm.verts)}
    if op in ("CHECK", "OPEN"):
        bm.verts.index_update()
        bm.edges.index_update()
        bm.faces.index_update()
        near = bmesh.ops.find_doubles(bm, verts=list(bm.verts), dist=1e-6)["targetmap"]
        return {"inspect": True, "duplicates": sorted(v.index for v in near),
                "zero_area": [f.index for f in bm.faces if f.calc_area() < 1e-12],
                "non_manifold": [e.index for e in bm.edges if not e.is_manifold
                                 and not (op == "OPEN" and e.is_boundary)],
                "inconsistent": [e.index for e in bm.edges if e.is_manifold and not e.is_contiguous]}
    raise ValueError("未知操作 / Unknown operation")


def _walk(seed, mode):
    seen = set()
    pending = [seed]
    stops = set()
    while pending:
        edge = pending.pop()
        if edge in seen or edge.hide:
            continue
        seen.add(edge)
        if len(edge.link_faces) > 2:
            stops.add("非流形 / Non-manifold")
            continue
        if mode == "RING":
            for face in edge.link_faces:
                if len(face.edges) != 4 or face.hide:
                    stops.add("非四边面 / Non-quad")
                    continue
                pending.extend(e for e in face.edges if not set(e.verts).intersection(edge.verts))
        else:
            for v in edge.verts:
                if mode == "BOUNDARY":
                    choices = [e for e in v.link_edges if e != edge and e.is_boundary]
                else:
                    choices = [e for e in v.link_edges if e != edge and len(v.link_edges) == 4
                               and not set(edge.link_faces).intersection(e.link_faces)]
                if len(choices) == 1:
                    pending.extend(choices)
                else:
                    stops.add("极点或分叉 / Pole or fork")
    return seen, sorted(stops)


def _extrude(bm, faces, amount, axis):
    if not faces:
        raise ValueError("请选择面 / Select faces")
    normal = sum((f.normal * f.calc_area() for f in faces), Vector())
    if axis in ("X", "Y", "Z"):
        normal = Vector(tuple(float(a == axis) for a in "XYZ"))
    if normal.length < 1e-12:
        raise ValueError("无统一方向 / Choose an axis")
    edges = {edge for face in faces for edge in face.edges}
    verts = {v for face in faces for v in face.verts}
    region = bmesh.ops.extrude_face_region(bm, geom=[*faces, *edges, *verts])
    moved = [v for v in region["geom"] if isinstance(v, bmesh.types.BMVert)]
    bmesh.ops.translate(bm, verts=moved, vec=normal.normalized() * amount)
    for f in bm.faces:
        f.select_set(False)
    for f in region["geom"]:
        if isinstance(f, bmesh.types.BMFace):
            f.select_set(True)
