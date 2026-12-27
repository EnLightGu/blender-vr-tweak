# SPDX-License-Identifier: GPL-3.0-or-later
"""Edit-mode mesh helpers.

All geometry writes go through bmesh: writing mesh.vertices while in edit mode
is silently discarded (verified by the P0 benchmark).
"""
from itertools import product
from math import floor

import bpy
import bmesh
from mathutils import Vector, kdtree

from . import spatial

_STATE = {"cache": False, "indices": {}, "revision": 0}


def cache_queries(enabled):
    _STATE["cache"] = enabled
    _STATE["indices"].clear()
    _STATE["revision"] += 1


def invalidate(obj):
    _STATE["indices"].pop(obj.data.session_uid, None)
    _STATE["revision"] += 1


def selection_revision(context):
    return (_STATE["revision"], tuple(
        (obj.session_uid, obj.data.session_uid, obj.matrix_world.copy().freeze())
        for obj in objects_in_edit(context)
    ))


def external_updates(scene, depsgraph):
    """Native edits bypass update(). Ignore XR helper geometry and transforms."""
    if not _STATE["cache"] or not depsgraph.id_type_updated("MESH"):
        return
    for change in depsgraph.updates:
        data = change.id
        if isinstance(data, bpy.types.Mesh) and data.is_editmode:
            _STATE["indices"].pop(data.original.session_uid, None)
            _STATE["revision"] += 1


def _query(obj, bm, point, radius, kind):
    if not _STATE["cache"]:
        yield from _distances(bm, obj.matrix_world, point, kind)
        return
    key = obj.data.session_uid
    index = _STATE["indices"].get(key)
    if index is None or not index.valid(obj, bm, kind):
        index = spatial.Index(obj, bm, kind)
        _STATE["indices"][key] = index
    yield from index.query(bm, point, radius, _segment_distance)


def objects_in_edit(context):
    try:
        objs = list(context.objects_in_mode)
    except Exception:  # noqa: BLE001
        objs = []
    if not objs:
        active = context.view_layer.objects.active
        if active is not None and active.mode == "EDIT":
            objs = [active]
    return [o for o in objs if o.type == "MESH"]


def ensure_edit(context):
    active = context.view_layer.objects.active
    if active is None or active.type != "MESH":
        raise RuntimeError("Select a mesh object first")
    if active.mode != "EDIT":
        bpy.ops.object.mode_set(mode="EDIT")
    if not objects_in_edit(context):
        raise RuntimeError("No mesh in edit mode")


def leave_edit(context):
    try:
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
    except Exception:  # noqa: BLE001
        pass


def bm_for(obj):
    return bmesh.from_edit_mesh(obj.data)


def update(obj):
    invalidate(obj)
    bmesh.update_edit_mesh(obj.data, loop_triangles=True, destructive=True)


def _segment_distance(point, a, b):
    ab = b - a
    length2 = ab.length_squared
    if length2 < 1e-12:
        return (point - a).length
    t = max(0.0, min(1.0, (point - a).dot(ab) / length2))
    return (point - (a + ab * t)).length


def _distances(bm, matrix, point, kind):
    """Measure in world space, including nonuniform scale, shear and concave faces."""
    from mathutils.geometry import closest_point_on_tri

    if kind == "VERT":
        for i, vert in enumerate(bm.verts):
            if not vert.hide:
                yield i, vert, (matrix @ vert.co - point).length
    elif kind == "EDGE":
        for i, edge in enumerate(bm.edges):
            if not edge.hide:
                a, b = edge.verts
                yield i, edge, _segment_distance(point, matrix @ a.co, matrix @ b.co)
    else:
        bm.faces.index_update()
        nearest = {}
        for tri in bm.calc_loop_triangles():
            face = tri[0].face
            if face.hide:
                continue
            a, b, c = (matrix @ loop.vert.co for loop in tri)
            distance = (closest_point_on_tri(point, a, b, c) - point).length
            if face not in nearest or distance < nearest[face]:
                nearest[face] = distance
        for face, distance in nearest.items():
            yield face.index, face, distance


def pick_element(context, center, radius):
    """Return the nearest visible element inside the world-space brush sphere."""
    mode = context.tool_settings.mesh_select_mode
    kind = "VERT" if mode[0] else ("EDGE" if mode[1] else "FACE")
    best = (None, None, None, 1e9)
    for obj in objects_in_edit(context):
        for index, _, distance in _query(obj, bm_for(obj), Vector(center), radius, kind):
            if distance < best[3]:
                best = (obj, kind, index, distance)
    return best if best[3] <= radius else (None, None, None, best[3])


def select_element(context, obj, kind, index, additive=True):
    bm = bm_for(obj)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.select_mode = {kind}
    if kind == "VERT":
        vert = bm.verts[index]
        vert.select = additive
    elif kind == "EDGE":
        edge = bm.edges[index]
        edge.select = additive
        for vert in edge.verts:
            vert.select = additive
    else:
        face = bm.faces[index]
        face.select = additive
        for vert in face.verts:
            vert.select = additive
    bm.select_flush_mode()
    update(obj)


def brush_select(context, center, radius, additive=True, through=True, replace=False):
    """Select mesh elements within a world-space sphere, by current mode."""
    mode = tuple(bool(v) for v in context.tool_settings.mesh_select_mode)
    if mode[0]:
        kind = "VERT"
    elif mode[1]:
        kind = "EDGE"
    else:
        kind = "FACE"
    count = 0
    nearest = None
    if not through:
        nearest = pick_element(context, center, radius)
        if nearest[0] is None:
            return 0
    for obj in objects_in_edit(context):
        if nearest and nearest[0] != obj:
            continue
        bm = bm_for(obj)
        bm.verts.ensure_lookup_table()
        bm.verts.index_update()
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        bm.select_mode = {kind}
        hits = {i: el for i, el, d in _query(obj, bm, Vector(center), radius, kind) if d <= radius}
        if not hits:
            continue
        if nearest:
            seed = hits[nearest[2]]
            def vertices(element):
                return (element,) if kind == "VERT" else element.verts
            candidates = {v for element in hits.values() for v in vertices(element)}
            pending = list(vertices(seed))
            reached = set()
            while pending:
                v = pending.pop()
                if v not in candidates or v in reached:
                    continue
                reached.add(v)
                pending.extend(edge.other_vert(v) for edge in v.link_edges if not edge.hide)
            hits = {i: el for i, el in hits.items() if all(v in reached for v in vertices(el))}
        if replace:
            if nearest:
                pending = list(reached)
                while pending:
                    v = pending.pop()
                    for edge in v.link_edges:
                        adjacent = edge.other_vert(v)
                        if not edge.hide and not adjacent.hide and adjacent not in reached:
                            reached.add(adjacent)
                            pending.append(adjacent)
            for v in reached if nearest else bm.verts:
                if not v.hide:
                    v.select_set(False)
        for element in hits.values():
            element.select_set(additive)
            count += 1
        bm.select_flush_mode()
        update(obj)
    return count


def clear_selection(context):
    for obj in objects_in_edit(context):
        bm = bm_for(obj)
        for vert in bm.verts:
            vert.select = False
        for edge in bm.edges:
            edge.select = False
        for face in bm.faces:
            face.select = False
        bm.select_flush_mode()
        update(obj)


def edit_version(obj, bm):
    return (obj.session_uid, obj.data.session_uid, len(bm.verts), len(bm.edges), len(bm.faces))


class EditBase(dict):
    """Single-use coordinate transaction shared by live tools and API edits."""

    def __init__(self):
        super().__init__()
        self.versions = {}
        self.closed = False

    def capture(self, obj, bm, coords):
        self[obj.name] = coords
        self.versions[obj.name] = (edit_version(obj, bm), bm)

    def targets(self, context):
        if self.closed:
            return []
        objects = {obj.name: obj for obj in objects_in_edit(context)}
        pending = []
        for name, (version, owner) in self.versions.items():
            obj = objects.get(name)
            if obj is None or not owner.is_valid or edit_version(obj, bm_for(obj)) != version:
                self.closed = True
                return []
            pending.append(obj)
        return pending

    def cancel(self, context):
        targets = self.targets(context)
        self.closed = True
        for obj in targets:
            bm = bm_for(obj)
            bm.verts.ensure_lookup_table()
            for index, co in self[obj.name].items():
                bm.verts[index].co = co
            update(obj)
        return bool(targets)


def capture_selection(context):
    """Copy selected vertex coordinates for undo, keyed by object name."""
    base = EditBase()
    for obj in objects_in_edit(context):
        bm = bm_for(obj)
        bm.verts.ensure_lookup_table()
        bm.verts.index_update()
        coords = {v.index: v.co.copy() for v in bm.verts if v.select and not v.hide}
        if coords:
            base.capture(obj, bm, coords)
    return base


def cycle_select_mode(context):
    modes = [(True, False, False), (False, True, False), (False, False, True)]
    current = tuple(bool(v) for v in context.tool_settings.mesh_select_mode)
    index = modes.index(current) if current in modes else 0
    index = (index + 1) % len(modes)
    context.tool_settings.mesh_select_mode = modes[index]
    names = ("VERT", "EDGE", "FACE")
    for obj in objects_in_edit(context):
        bm = bm_for(obj)
        bm.select_mode = {names[index]}
        bm.select_flush_mode()
        update(obj)
    return names[index]


def smooth_selection(context, strength=0.5, iterations=1):
    strength = max(0.0, min(1.0, strength))
    for obj in objects_in_edit(context):
        bm = bm_for(obj)
        bm.verts.ensure_lookup_table()
        for _ in range(max(1, iterations)):
            updates = {}
            for vert in bm.verts:
                if not vert.select or vert.hide:
                    continue
                neighbours = [e.other_vert(vert) for e in vert.link_edges]
                neighbours = [n for n in neighbours if n.is_valid and not n.hide]
                if not neighbours:
                    continue
                average = Vector((0.0, 0.0, 0.0))
                for n in neighbours:
                    average += n.co
                average /= len(neighbours)
                weight = 0.5 if any(not n.select for n in neighbours) else 1.0
                updates[vert.index] = vert.co.lerp(average, strength * weight)
            for index, co in updates.items():
                vert = bm.verts[index]
                if vert.is_valid:
                    vert.co = co
        update(obj)


def selection(context):
    """Return {object_name: set(vertex_index)} for selected vertices."""
    result = {}
    for obj in objects_in_edit(context):
        bm = bm_for(obj)
        bm.verts.ensure_lookup_table()
        bm.verts.index_update()
        idx = {v.index for v in bm.verts if v.select and not v.hide}
        if idx:
            result[obj.name] = idx
    return result


def measurements(context):
    """Use world coordinates and scene units. For angles prefer selection history."""
    from math import degrees
    points = []
    for obj in objects_in_edit(context):
        bm = bm_for(obj)
        vertices = [v for v in bm.verts if v.select and not v.hide]
        history = [v for v in bm.select_history if isinstance(v, bmesh.types.BMVert)
                   and v.select and not v.hide]
        if len(history) == len(vertices):
            vertices = history
        points.extend(obj.matrix_world @ v.co for v in vertices)
    if not points:
        return {}
    scale = context.scene.unit_settings.scale_length
    size = tuple((max(axis) - min(axis)) * scale for axis in zip(*points))
    result = {"size_m": size, "count": len(points)}
    if len(points) == 2:
        result["distance_m"] = (points[1] - points[0]).length * scale
    if len(points) == 3:
        a, b, c = points
        if (a - b).length and (c - b).length:
            result["angle_deg"] = degrees((a - b).angle(c - b))
    return result


def selection_center(context):
    total = Vector((0.0, 0.0, 0.0))
    n = 0
    for obj in objects_in_edit(context):
        bm = bm_for(obj)
        for vert in bm.verts:
            if vert.select and not vert.hide:
                total += obj.matrix_world @ vert.co
                n += 1
    return (total / n) if n else None


class Scale:
    """Scale selected vertices around their local center."""

    def __init__(self):
        self.base = EditBase()
        self.center = {}

    def begin(self, context):
        self.base = EditBase()
        self.center = {}
        for obj in objects_in_edit(context):
            bm = bm_for(obj)
            bm.verts.ensure_lookup_table()
            bm.verts.index_update()
            coords = {v.index: v.co.copy() for v in bm.verts if v.select and not v.hide}
            if not coords:
                continue
            center = Vector((0.0, 0.0, 0.0))
            for co in coords.values():
                center += co
            center /= len(coords)
            self.base.capture(obj, bm, coords)
            self.center[obj.name] = center
        return bool(self.base)

    def apply(self, context, factor):
        for obj in self.base.targets(context):
            coords = self.base.get(obj.name)
            if not coords:
                continue
            center = self.center[obj.name]
            bm = bm_for(obj)
            bm.verts.ensure_lookup_table()
            for index, base in coords.items():
                vert = bm.verts[index]
                if vert.is_valid:
                    vert.co = center + (base - center) * factor
            update(obj)


class Pinch:
    """Two-hand grab: translate + scale selected vertices around their center."""

    def __init__(self):
        self.base = EditBase()
        self.center = {}

    def begin(self, context, pivot="CENTER"):
        self.base = capture_selection(context)
        self.center = {}
        if not self.base:
            return False
        anchor = None
        if pivot == "CURSOR":
            anchor = context.scene.cursor.location.copy()
        elif pivot == "ACTIVE":
            obj = context.object
            active = bm_for(obj).select_history.active
            if isinstance(active, bmesh.types.BMVert) and active.select:
                anchor = obj.matrix_world @ active.co
        for obj in self.base.targets(context):
            coords = self.base[obj.name]
            center = sum(coords.values(), Vector()) / len(coords)
            self.center[obj.name] = obj.matrix_world @ center if anchor is None else anchor.copy()
        return True

    def apply(self, context, world_delta, factor, rotation=None):
        for obj in self.base.targets(context):
            matrix = obj.matrix_world
            inv = matrix.inverted()
            center = self.center[obj.name]
            bm = bm_for(obj)
            bm.verts.ensure_lookup_table()
            for index, base in self.base[obj.name].items():
                offset = (matrix @ base - center) * factor
                if rotation is not None:
                    offset = rotation @ offset
                bm.verts[index].co = inv @ (center + offset + Vector(world_delta))
            update(obj)


class Translate:
    """Baseline coordinates for a live translate, all in bmesh space."""

    def __init__(self):
        self.base = EditBase()  # obj.name -> {index: Vector}

    def begin(self, context, constraint="FREE", orientation="WORLD"):
        self.base = EditBase()
        self.constraint = constraint
        self.orientation = orientation
        self.weights = {}
        self.snap = None
        self.frames = {}
        for obj in objects_in_edit(context):
            bm = bm_for(obj)
            bm.verts.ensure_lookup_table()
            bm.verts.index_update()
            coords = {v.index: v.co.copy() for v in bm.verts if v.select and not v.hide}
            if coords:
                self.base.capture(obj, bm, coords)
                self.frames[obj.name] = obj.matrix_world.to_quaternion()
        return bool(self.base)

    def proportional(self, context, radius, connected):
        """Freeze weights once. Use edge path distance for connected-only falloff."""
        import heapq
        if radius <= 0:
            return
        for obj in self.base.targets(context):
            bm = bm_for(obj)
            matrix = obj.matrix_world
            coords = self.base[obj.name]
            distances = dict.fromkeys(coords, 0.0)
            if connected:
                queue = [(0.0, i) for i in coords]
                heapq.heapify(queue)
                while queue:
                    distance, i = heapq.heappop(queue)
                    if distance > distances[i]:
                        continue
                    vertex = bm.verts[i]
                    for edge in vertex.link_edges:
                        other = edge.other_vert(vertex)
                        if edge.hide or other.hide:
                            continue
                        d = distance + (matrix @ other.co - matrix @ vertex.co).length
                        if d < distances.get(other.index, radius):
                            distances[other.index] = d
                            heapq.heappush(queue, (d, other.index))
            else:
                tree = kdtree.KDTree(len(coords))
                for i, co in coords.items():
                    tree.insert(matrix @ co, i)
                tree.balance()
                for v in bm.verts:
                    if not v.hide:
                        distance = tree.find(matrix @ v.co)[2]
                        if distance < radius:
                            distances[v.index] = distance
            weights = {}
            for i, distance in distances.items():
                t = 1 - distance / radius
                weights[i] = t * t * (3 - 2 * t)
                coords[i] = bm.verts[i].co.copy()
            self.weights[obj.name] = weights

    def configure_snap(self, context, settings, tip):
        if settings.snap == "OFF":
            return
        targets = [(o, bm_for(o), self.base.get(o.name, {})) for o in objects_in_edit(context)]
        self.snap = spatial.Snap(settings.snap, targets, settings.snap_step)
        self.snap_origin = selection_center(context)
        if settings.snap_base == "START":
            self.snap_origin = tip.copy()
        elif settings.snap_base == "ACTIVE":
            obj = context.object
            active = bm_for(obj).select_history.active
            if isinstance(active, bmesh.types.BMVert) and active.select:
                self.snap_origin = obj.matrix_world @ active.co

    def project(self, obj, delta):
        if self.constraint == "FREE":
            return Vector(delta)
        frame = self.frames[obj.name] if self.orientation == "LOCAL" else None
        local = frame.inverted() @ Vector(delta) if frame else Vector(delta)
        for axis in "XYZ":
            if axis not in self.constraint:
                local["XYZ".index(axis)] = 0
        return frame @ local if frame else local

    def apply(self, context, world_delta):
        for obj in self.base.targets(context):
            coords = self.base.get(obj.name)
            if not coords:
                continue
            bm = bm_for(obj)
            bm.verts.ensure_lookup_table()
            inv = obj.matrix_world.inverted().to_3x3()
            delta = self.project(obj, world_delta)
            if self.snap:
                delta = self.snap.resolve(self.snap_origin, delta, lambda d: self.project(obj, d))
                self.snap_label = self.snap.label
            local_delta = inv @ delta
            for index, base in coords.items():
                vert = bm.verts[index]
                if vert.is_valid:
                    vert.co = base + local_delta * self.weights.get(obj.name, {}).get(index, 1.0)
            update(obj)

    def cancel(self, context):
        return self.base.cancel(context)


def selection_geometry(context, max_points=4000, max_lines=8000, max_tris=12000):
    """World-space points / edge segments / face triangles for the selection.

    Computed by the 20 Hz timer (session.tick) and cached for the XR draw
    handler: draw callbacks must not touch bpy.context on Windows (see
    overlay.py), and rebuilding the batches once per tick is cheaper than
    once per eye per frame.
    """
    points = []
    lines = []
    tris = []
    for obj in objects_in_edit(context):
        bm = bm_for(obj)
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        matrix = obj.matrix_world
        for vert in bm.verts:
            if vert.select and not vert.hide:
                points.append(tuple(matrix @ vert.co))
                if len(points) >= max_points:
                    break
        for edge in bm.edges:
            if edge.select and not edge.hide:
                lines.append(tuple(matrix @ edge.verts[0].co))
                lines.append(tuple(matrix @ edge.verts[1].co))
                if len(lines) >= max_lines:
                    break
        for face in bm.faces:
            if not face.select or face.hide:
                continue
            verts = [tuple(matrix @ v.co) for v in face.verts]
            for i in range(1, len(verts) - 1):
                tris.extend((verts[0], verts[i], verts[i + 1]))
            for edge in face.edges:
                lines.append(tuple(matrix @ edge.verts[0].co))
                lines.append(tuple(matrix @ edge.verts[1].co))
            if len(tris) >= max_tris or len(lines) >= max_lines:
                break
    return points, lines, tris

# ---------------------------------------------------------------------------
# Floating-panel / view-only helpers
# ---------------------------------------------------------------------------

def editable_target(obj):
    return bool(obj and obj.type == "MESH" and obj.is_editable and obj.data.is_editable)


def try_enter_edit(context):
    """Enter edit mode on a sensible mesh; return False instead of raising."""
    active = context.view_layer.objects.active
    meshes = []
    if editable_target(active):
        meshes = [active]
    if not meshes:
        meshes = [o for o in context.selected_objects if editable_target(o)]
    if not meshes:
        candidates = [o for o in context.scene.objects if editable_target(o) and not o.hide_select]
        if len(candidates) == 1:
            meshes = candidates
    if not meshes:
        return False
    target = meshes[0]
    try:
        context.view_layer.objects.active = target
        target.select_set(True)
        if target.mode != "EDIT":
            bpy.ops.object.mode_set(mode="EDIT")
    except Exception:  # noqa: BLE001
        return False
    return bool(objects_in_edit(context))


def toggle_edit_mode(context):
    if context.mode == "EDIT_MESH":
        leave_edit(context)
        return False
    return try_enter_edit(context)


def select_all(context):
    for obj in objects_in_edit(context):
        bm = bm_for(obj)
        for vert in bm.verts:
            vert.select = True
        for edge in bm.edges:
            edge.select = True
        for face in bm.faces:
            face.select = True
        bm.select_flush_mode()
        update(obj)


def deselect_all(context):
    for obj in objects_in_edit(context):
        bm = bm_for(obj)
        for vert in bm.verts:
            vert.select = False
        for edge in bm.edges:
            edge.select = False
        for face in bm.faces:
            face.select = False
        bm.select_flush_mode()
        update(obj)


def invert_selection(context):
    for obj in objects_in_edit(context):
        bm = bm_for(obj)
        for vert in bm.verts:
            if not vert.hide:
                vert.select = not vert.select
        for edge in bm.edges:
            if not edge.hide:
                edge.select = not edge.select
        for face in bm.faces:
            if not face.hide:
                face.select = not face.select
        bm.select_flush_mode()
        update(obj)


def select_linked(context):
    """Select the whole connected component of every selected vertex."""
    for obj in objects_in_edit(context):
        bm = bm_for(obj)
        bm.verts.ensure_lookup_table()
        stack = [v for v in bm.verts if v.select and not v.hide]
        if not stack:
            continue
        visited = set(stack)
        while stack:
            vert = stack.pop()
            for edge in vert.link_edges:
                other = edge.other_vert(vert)
                if other not in visited and not other.hide:
                    visited.add(other)
                    other.select = True
                    stack.append(other)
        bm.select_flush_mode()
        update(obj)


def removal_identity(context):
    """Reject stale confirmations even when the selected count stays constant."""
    return tuple((edit_version(obj, bm_for(obj)),
                  tuple((i, tuple(v.co)) for i, v in enumerate(bm_for(obj).verts)
                        if v.select and not v.hide)) for obj in objects_in_edit(context))


def preview_removal(context, operation, dist=1e-4):
    """Count affected vertices on a detached copy. Never mutate selection or history."""
    if operation not in ("merge", "delete"):
        raise ValueError("无效预览 / Invalid preview")
    result = {}
    for obj in objects_in_edit(context):
        bm = bm_for(obj)
        if operation == "delete":
            count = sum(1 for v in bm.verts if v.select and not v.hide)
        else:
            probe = bm.copy()
            try:
                verts = [v for v in probe.verts if v.select and not v.hide]
                initial = len(probe.verts)
                if len(verts) > 1:
                    bmesh.ops.remove_doubles(probe, verts=verts, dist=dist)
                count = initial - len(probe.verts)
            finally:
                probe.free()
        result[obj.name] = count
    return {"operation": operation, "objects": result, "removed": sum(result.values()), "undoable": False}


def merge_selected(context, dist=1e-4):
    removed = 0
    for obj in objects_in_edit(context):
        bm = bm_for(obj)
        verts = [v for v in bm.verts if v.select and not v.hide]
        if len(verts) < 2:
            continue
        before = len(bm.verts)
        try:
            bmesh.ops.remove_doubles(bm, verts=verts, dist=dist)
        except Exception:  # noqa: BLE001
            continue
        removed += before - len(bm.verts)
        bm.select_flush_mode()
        update(obj)
    return removed


def delete_selected(context):
    removed = 0
    for obj in objects_in_edit(context):
        bm = bm_for(obj)
        verts = [v for v in bm.verts if v.select and not v.hide]
        if not verts:
            continue
        removed += len(verts)
        try:
            bmesh.ops.delete(bm, geom=verts, context="VERTS")
        except Exception:  # noqa: BLE001
            continue
        update(obj)
    return removed


def set_select_mode(context, mode):
    modes = {"VERT": (True, False, False), "EDGE": (False, True, False), "FACE": (False, False, True)}
    if mode not in modes:
        return False
    context.tool_settings.mesh_select_mode = modes[mode]
    for obj in objects_in_edit(context):
        bm = bm_for(obj)
        bm.select_mode = {mode}
        bm.select_flush_mode()
        update(obj)
    return True


def subdivide_selected(context, cuts=1):
    changed = 0
    for obj in objects_in_edit(context):
        bm = bm_for(obj)
        edges = [e for e in bm.edges if e.select]
        if not edges:
            verts = {v for v in bm.verts if v.select}
            edges = [e for e in bm.edges if e.verts[0] in verts and e.verts[1] in verts]
        if not edges:
            continue
        try:
            bmesh.ops.subdivide_edges(bm, edges=edges, cuts=cuts, use_grid_fill=True)
        except Exception:  # noqa: BLE001
            continue
        changed += 1
        update(obj)
    return changed


def extrude_selected(context, distance=0.02):
    changed = 0
    for obj in objects_in_edit(context):
        bm = bm_for(obj)
        faces = [f for f in bm.faces if f.select]
        if not faces:
            continue
        normal = Vector((0.0, 0.0, 0.0))
        for face in faces:
            normal += face.normal
        if normal.length < 1e-6:
            normal = Vector((0.0, 0.0, 1.0))
        normal.normalize()
        try:
            result = bmesh.ops.extrude_face_region(bm, geom=faces)
            verts = [v for v in result["geom"] if isinstance(v, bmesh.types.BMVert)]
            bmesh.ops.translate(bm, verts=verts, vec=normal * distance)
        except Exception:  # noqa: BLE001
            continue
        changed += 1
        update(obj)
    return changed


def flip_normals_selected(context):
    changed = 0
    for obj in objects_in_edit(context):
        bm = bm_for(obj)
        faces = [f for f in bm.faces if f.select]
        if not faces:
            continue
        try:
            bmesh.ops.reverse_faces(bm, faces=faces)
        except Exception:  # noqa: BLE001
            continue
        changed += 1
        update(obj)
    return changed


def brush_weight(distance, radius):
    """Falloff of the sculpt brushes: full strength in the core, 0 at the rim."""
    if radius <= 1e-9:
        return 0.0
    t = 1.0 - distance / radius
    if t <= 0.0:
        return 0.0
    if t >= 0.5:
        return 1.0
    s = t * 2.0          # 0 at the rim, 1 at half the radius
    return s * s * (3.0 - 2.0 * s)



def mask_action(context, action):
    for obj in objects_in_edit(context):
        key = obj.data.session_uid
        mask = _STATE.setdefault("masks", {}).setdefault(key, {})
        if action == "INVERT":
            bm = bm_for(obj)
            bm.verts.index_update()
            values = {v.index: 1.0 - mask.get(v.index, 0.0) for v in bm.verts if not v.hide}
            mask.clear()
            mask.update({i: w for i, w in values.items() if w > 0})
        elif action == "CLEAR":
            mask.clear()
    _STATE["revision"] += 1


def mask_lines(context):
    lines = []
    for obj in objects_in_edit(context):
        mask = _STATE.get("masks", {}).get(obj.data.session_uid)
        if not mask:
            continue
        bm = bm_for(obj)
        bm.verts.ensure_lookup_table()
        for i, weight in mask.items():
            if i >= len(bm.verts) or bm.verts[i].hide:
                continue
            p = obj.matrix_world @ bm.verts[i].co
            dx = Vector((0.001 * weight, 0, 0))
            dz = Vector((0, 0, 0.001 * weight))
            lines.extend((p-dx, p+dx, p-dz, p+dz))
            if len(lines) >= 16000:
                return lines
    return lines


class Sculpt:
    """One live sculpt stroke over the edit-mode vertices.

    The brush sphere lives in world space (the tip is a world position), so the
    stroke keeps a world-space KDTree and rest positions and converts on every
    write. Doing this in object space makes the brush miss every vertex as soon as
    the object is not at the world origin (0.0.4 bug: sculpting looked dead).

    Unlike a one-shot op this re-applies every frame while the brush is on, so it
    keeps the stroke's rest positions and a vertex snapshot. The snapshot is handed
    to `undo.push_base` when the stroke ends, making a held stroke one undo step.
    """

    def __init__(self):
        self.base = None      # {object name: {vertex index: Vector}} local, for undo
        self.obj = None
        self._kd = None       # KDTree over the world-space rest positions
        self._cells = {}
        self._moved = {}
        self.mirror = "OFF"
        self._reflected = set()
        self.strict = False
        self.connected = False
        self.same_facing = False
        self.fallback = None
        self._pushed = {}     # vertex index -> accumulated world-space displacement
        self._grip = None     # (origin_world, [(vertex index, weight, anchor_world)])
        self.sign = 1.0       # +1 pushes out (鼓), -1 pulls in (吸)
        self._sign_ready = False
        self._matrix = None
        self._inv = None
        self._inv3 = None

    def begin(self, context):
        objs = objects_in_edit(context)
        if not objs:
            return False
        self.obj = objs[0]
        self.mask = _STATE.setdefault("masks", {}).setdefault(self.obj.data.session_uid, {})
        self._matrix = self.obj.matrix_world.copy()
        self._inv = self._matrix.inverted()
        self._inv3 = self._inv.to_3x3()
        bm = bm_for(self.obj)
        bm.verts.ensure_lookup_table()
        bm.verts.index_update()
        self.base = EditBase()
        self.base.capture(self.obj, bm, {})
        self._cells.clear()
        self._moved.clear()
        self._kd = kdtree.KDTree(len(bm.verts))
        for vert in bm.verts:
            self._kd.insert(self._matrix @ vert.co, vert.index)
        self._kd.balance()
        return True

    def _bm(self):
        if self.base.closed or self.obj.mode != "EDIT":
            raise RuntimeError("笔画已失效 / Stroke expired")
        bm = bm_for(self.obj)
        version, owner = self.base.versions[self.obj.name]
        if not owner.is_valid or edit_version(self.obj, bm) != version:
            self.base.closed = True
            raise RuntimeError("网格已改变 / Mesh changed")
        bm.verts.ensure_lookup_table()
        return bm

    @staticmethod
    def _cell(co):
        return tuple(floor(x / 0.02) for x in co)

    def _write(self, vert, co):
        index = vert.index
        base = self.base[self.obj.name]
        if index not in base:
            base[index] = vert.co.copy()
        if self.mirror != "OFF":
            axis = "XYZ".index(self.mirror)
            if abs(base[index][axis]) < 1e-7:
                co[axis] = 0.0
        vert.co = co
        cell = self._cell(self._matrix @ co)
        old = self._moved.get(index)
        if old == cell:
            return
        if old is not None:
            self._cells[old].remove(index)
            if not self._cells[old]:
                del self._cells[old]
        self._cells.setdefault(cell, set()).add(index)
        self._moved[index] = cell

    def _nearby(self, bm, center, radius):
        for _, index, distance in self._kd.find_range(center, radius):
            if index not in self._moved and not bm.verts[index].hide:
                yield index, distance
        ranges = [range(floor((x-radius)/0.02), floor((x+radius)/0.02)+1) for x in center]
        for cell in product(*ranges):
            for index in self._cells.get(cell, ()):
                vert = bm.verts[index]
                distance = (self._matrix @ vert.co - center).length
                if not vert.hide and distance <= radius:
                    yield index, distance

    def _hits(self, center, radius):
        return [(i, w * (1 - self.mask.get(i, 0))) for i, w in self._raw_hits(center, radius)
                if self.mask.get(i, 0) < 1]

    def paint_mask(self, center, radius, erase=False):
        for i, weight in self._raw_hits(center, radius):
            old = self.mask.get(i, 0.0)
            self.mask[i] = max(0, old - weight) if erase else min(1, old + weight)
            if not self.mask[i]:
                del self.mask[i]
        _STATE["revision"] += 1

    def smooth(self, center, radius, strength):
        bm = self._bm()
        pending = {}
        for i, weight in self._hits(center, radius):
            v = bm.verts[i]
            if v.is_boundary or not v.is_manifold:
                continue
            neighbors = [e.other_vert(v).co for e in v.link_edges if not e.hide and not e.other_vert(v).hide]
            if neighbors:
                target = sum(neighbors, Vector()) / len(neighbors)
                pending[i] = v.co.lerp(target, strength * weight)
        for i, co in pending.items():
            self._write(bm.verts[i], co)
        if pending:
            update(self.obj)

    def _reflect(self, vector, point=False):
        local = (self._inv if point else self._inv3) @ vector
        axis = "XYZ".index(self.mirror)
        local[axis] *= -1
        return (self._matrix if point else self._matrix.to_3x3()) @ local

    def _raw_hits(self, center, radius):
        hits = dict(self._single_hits(center, radius))
        self._reflected.clear()
        if self.mirror != "OFF":
            fallback = self.fallback
            for i, weight in self._single_hits(self._reflect(center, True), radius):
                if weight > hits.get(i, 0):
                    hits[i] = weight
                    self._reflected.add(i)
            self.fallback = fallback
        return list(hits.items())

    def _single_hits(self, center, radius):
        """[(vertex index, weight)] under the sphere, in world space.

        A coarse mesh can hold no vertex inside a 3 mm sphere at all, which made
        every sculpt mode feel dead; in that case grab the nearest vertex within
        three radii so the brush still bites.
        """
        if self._kd is None or radius <= 0.0:
            return []
        self.fallback = None
        bm = self._bm()
        hits = [(i, brush_weight(d, radius)) for i, d in self._nearby(bm, center, radius) if d < radius]
        if hits and (self.connected or self.same_facing):
            anchor = min(hits, key=lambda pair: (self._matrix @ bm.verts[pair[0]].co - center).length)[0]
            allowed = {i for i, _ in hits}
            if self.same_facing:
                normals = self._inv3.transposed()
                axis = normals @ bm.verts[anchor].normal
                allowed = {i for i in allowed if axis.dot(normals @ bm.verts[i].normal) > 0}
            if self.connected:
                reached = set()
                pending = [anchor]
                while pending:
                    i = pending.pop()
                    if i in reached or i not in allowed:
                        continue
                    reached.add(i)
                    vert = bm.verts[i]
                    pending.extend(e.other_vert(vert).index for e in vert.link_edges if not e.hide)
                allowed = reached
            return [(i, weight) for i, weight in hits if i in allowed]
        if hits or self.strict:
            return hits
        nearest = min(self._nearby(bm, center, radius * 3), key=lambda pair: pair[1], default=None)
        if nearest is None:
            return []
        self.fallback = nearest[0]
        return [(self.fallback, 0.5)]

    def fallback_point(self):
        if self.fallback is None:
            return None
        return self._matrix @ self._bm().verts[self.fallback].co

    def grip(self, center, radius):
        """Drag the vertices under the tip so they follow the hand."""
        center = Vector(center)
        if self._grip is not None and (center - self._grip[0]).length > radius * 4.0:
            # The hand walked away from where it picked the vertices up, so this is a
            # new stroke of the knife; regrab at the current spot. The stroke snapshot
            # still covers the whole thing (one undo step).
            self._grip = None
        bm = self._bm()
        if self._grip is None:
            # Anchor in world space: a regrab inside one stroke must not snap
            # already-displaced vertices back to their rest spot.
            picked = [(index, weight, self._matrix @ bm.verts[index].co)
                      for index, weight in self._hits(center, radius)]
            if not picked:
                return False
            self._grip = (center.copy(), picked)
        origin, picked = self._grip
        delta = center - origin
        # Full 4x4 inverse: the anchor is a world position, so the translation has to
        # be removed as well (using only the 3x3 part offsets the mesh by the object
        # location, which made the brush miss on moved objects).
        inv = self._inv
        for index, weight, anchor in picked:
            shift = self._reflect(delta) if index in self._reflected else delta
            self._write(bm.verts[index], inv @ (anchor + shift * weight))
        update(self.obj)
        return True

    def scrape(self, center, rotation, radius, width):
        """Clip protrusions on the local +Y side of the blade. Never fill depressions."""
        if rotation is None or radius <= 0 or width <= 0:
            return False
        bm = self._bm()
        normal = rotation @ Vector((0, 1, 0))
        across = rotation @ Vector((1, 0, 0))
        half = width * 0.5
        touched = False
        for index, weight in self._hits(center, radius):
            vert = bm.verts[index]
            world = self._matrix @ vert.co
            reflected = index in self._reflected
            delta = (self._reflect(world, True) if reflected else world) - center
            height = delta.dot(normal)
            if height <= 0 or delta.length >= radius:
                continue
            falloff = brush_weight(abs(delta.dot(across)), half)
            if falloff > 0:
                direction = self._reflect(normal) if reflected else normal
                self._write(vert, self._inv @ (world - direction * (height * weight * falloff)))
                touched = True
        if touched:
            update(self.obj)
        return touched

    def stabilize(self, center, now, distance):
        last = getattr(self, "_sample", None)
        if not distance or last is None or not 0 < now - last[1] <= 0.2:
            return center.copy()
        delta = center - last[0]
        if delta.length <= distance:
            return last[0].copy()
        return center - delta.normalized() * distance

    def stroke_amount(self, now, amount, normalized):
        last = getattr(self, "_sample", None)
        if not normalized:
            return amount
        if last is None or not 0 < now - last[1] <= 0.2:
            return 0.0
        return amount * (now - last[1]) / 0.05

    def stroke_points(self, center, now, radius, spacing):
        """Bound work on slow frames and break paths across tracking interruptions."""
        previous = getattr(self, "_sample", None)
        self._sample = center.copy(), now
        if not spacing or previous is None or not 0 < now - previous[1] <= 0.2:
            return [center]
        last = previous[0]
        distance = (center - last).length
        if distance > max(0.15, 24 * radius):
            return [center]
        from math import ceil
        count = min(16, max(1, ceil(distance / max(radius * spacing, 1e-6))))
        return [last.lerp(center, i / count) for i in range(1, count + 1)]

    def bump(self, center, radius, amount, points=None):
        """Push or pull the surface along its normals, direction from the geometry.

        The hand outside the surface pulls the material out (``+``), the hand pushed
        into it presses the material in (``-``): no mode to switch, the tip's side of
        the surface decides. A hysteresis band keeps it from flapping while the tip
        rides exactly on the surface.

        Returns ``(touched, sign)`` so the caller can show 鼓 or 吸.
        """
        center = Vector(center)
        bm = self._bm()
        bm.normal_update()
        normals = self._inv3.transposed()   # local normal direction -> world
        if points and len(points) > 1:
            weights = {}
            for point in points:
                for index, weight in self._hits(point, radius):
                    weights[index] = weights.get(index, 0.0) + weight / len(points)
            hits = list(weights.items())
        else:
            hits = self._hits(center, radius)
        if not hits:
            return False, self.sign
        band = 0.0 if not self._sign_ready else radius * 0.4
        self.sign = self._side(center, bm, normals, hits, band)
        self._sign_ready = True
        sign = self.sign
        limit = radius * 2.0   # a vertex may not run away from its rest position
        touched = False
        for index, weight in hits:
            vert = bm.verts[index]
            pushed = self._pushed.get(index, 0.0)
            normal = normals @ vert.normal
            if normal.length <= 1e-9:
                continue
            step = amount * weight * sign
            if not step:
                continue
            if pushed * step >= 0 and abs(pushed) >= limit:
                continue
            step = max(-max(limit, abs(pushed)), min(max(limit, abs(pushed)), pushed + step)) - pushed
            self._write(vert, vert.co + self._inv3 @ (normal.normalized() * step))
            self._pushed[index] = pushed + step
            touched = True
        if touched:
            update(self.obj)
        return touched, sign

    def _side(self, center, bm, normals, hits, band):
        """+1 when the tip is outside the surface, -1 when it is inside it."""
        centroid = Vector((0.0, 0.0, 0.0))
        normal_sum = Vector((0.0, 0.0, 0.0))
        weight_sum = 0.0
        for index, weight in hits:
            vert = bm.verts[index]
            normal = normals @ vert.normal
            if normal.length <= 1e-9:
                continue
            normal.normalize()
            position = self._matrix @ vert.co
            if index in self._reflected:
                position = self._reflect(position, True)
                normal = self._reflect(normal).normalized()
            centroid += position * weight
            normal_sum += normal * weight
            weight_sum += weight
        if weight_sum <= 0.0 or normal_sum.length <= 1e-9:
            return self.sign
        centroid /= weight_sum
        normal_sum.normalize()
        distance = (center - centroid).dot(normal_sum)
        if abs(distance) <= band:
            return self.sign      # too close to call: keep the previous direction
        return 1.0 if distance > 0.0 else -1.0


def practice_cube(scene):
    data = bpy.data.meshes.new("En-VR practice")
    bm = bmesh.new()
    try:
        bmesh.ops.create_cube(bm, size=0.12)
        bm.to_mesh(data)
    finally:
        bm.free()
    obj = bpy.data.objects.new("En-VR practice", data)
    scene.collection.objects.link(obj)
    return obj


def model(context, operation, *, apply=False, size=(100, 60, 10), amount=2.0, depth=0.0,
          segments=3, axis="NORMAL", slide=0.0, profile=0.5):
    """Build on a disposable world-space BMesh. Only confirmation publishes a new object."""
    from . import modeling
    from math import isfinite
    if not all(isfinite(v) for v in (*size, amount, depth, slide, profile)) or not 1 <= segments <= 256:
        raise ValueError("参数无效 / Invalid parameters")
    scale = 0.001 / context.scene.unit_settings.scale_length
    source = None
    if operation in ("BOX", "GRID", "CYLINDER"):
        bm = bmesh.new()
        matrix = context.scene.cursor.matrix.copy()
    else:
        source = context.object
        if not editable_target(source) or source.mode != "EDIT" or len(objects_in_edit(context)) != 1:
            raise ValueError("请编辑单个网格 / Edit one mesh")
        if source.data.shape_keys:
            raise ValueError("暂不支持形态键 / Shape keys unsupported")
        matrix = source.matrix_world.copy()
        from . import undo
        original = bm_for(source)
        if undo.estimate_topology(original) > undo._BUDGET:
            raise ValueError("网格过大，请分区处理 / Mesh exceeds preview budget")
        bm = original.copy()
    try:
        if source:
            bm.transform(matrix)
            bm.normal_update()
        report = modeling.build(bm, operation, Vector(size) * scale, amount * scale, depth * scale,
                                segments, axis, slide, profile)
        bm.normal_update()
        report.update(vertices=len(bm.verts), edges=len(bm.edges), faces=len(bm.faces))
        if source and undo.estimate_topology(bm) > undo._BUDGET:
            raise ValueError("超出预览预算 / Preview exceeds budget")
        report["size_mm"] = tuple(round((max(a) - min(a)) / scale, 5)
                                  for a in zip(*(v.co for v in bm.verts)))
        if not apply or report.get("cancel") or report.get("inspect"):
            return report
        if context.scene.vrtweak.running:
            raise RuntimeError("先停止 VR 再建立副本 / Stop VR before publishing")
        if source:
            bm.transform(matrix.inverted())
        data = bpy.data.meshes.new("En-VR " + operation)
        try:
            if source:
                for material in source.data.materials:
                    data.materials.append(material)
            bm.to_mesh(data)
        except Exception:  # noqa: BLE001
            # Release only this unlinked draft when conversion fails.
            bpy.data.meshes.remove(data)
            raise
        leave_edit(context)
        for obj in context.selected_objects:
            obj.select_set(False)
        obj = bpy.data.objects.new(data.name, data)
        context.collection.objects.link(obj)
        obj.matrix_world = matrix
        context.view_layer.objects.active = obj
        obj.select_set(True)
        ensure_edit(context)
        report["object"] = obj.name
        return report
    finally:
        bm.free()
