"""World-space precision checks on factory geometry."""
import importlib
from pathlib import Path
import sys
from random import Random

import bpy
import bmesh
from mathutils import Matrix, Vector

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root.parent))
addon = importlib.import_module(root.name)
addon.register()
mesh = addon.mesh
ctx = bpy.context
obj = ctx.object
obj.scale = (4, 0.5, 2)
obj.location = (1, 2, 3)
ctx.view_layer.update()


def probe():
    mesh.ensure_edit(ctx)
    for kind, point in (("VERT", (5, 2.504, 5)), ("EDGE", (1, 2.504, 5)), ("FACE", (1, 2.504, 3))):
        mesh.set_select_mode(ctx, kind)
        mesh.deselect_all(ctx)
        target, mode, idx, distance = mesh.pick_element(ctx, point, 0.005)
        assert target == obj and mode == kind and abs(distance - 0.004) < 1e-6
        assert mesh.brush_select(ctx, point, 0.005) == 1
        bm = mesh.bm_for(obj)
        seq = {"VERT": bm.verts, "EDGE": bm.edges, "FACE": bm.faces}[kind]
        seq.ensure_lookup_table()
        assert seq[idx].select
        seq[idx].hide_set(True)
        assert mesh.pick_element(ctx, point, 0.005)[0] is None
        bpy.ops.mesh.reveal()
    mesh.leave_edit(ctx)


probe()
mesh.cache_queries(True)
probe()
bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
probe()
obj.rotation_euler.z = 0.8
ctx.view_layer.update()
mesh.ensure_edit(ctx)
mesh.select_all(ctx)
move = mesh.Translate()
assert move.begin(ctx, "X", "LOCAL")
frame = obj.matrix_world.to_quaternion()
delta = frame @ Vector((0.01, 0.03, 0.05))
move.apply(ctx, delta)
for i, co in move.base[obj.name].items():
    shift = mesh.bm_for(obj).verts[i].co - co
    assert (shift - Vector((0.01, 0, 0))).length < 0.0001
assert move.cancel(ctx)
assert move.begin(ctx, "XZ", "WORLD")
assert move.project(obj, (1, 2, 3)) == Vector((1, 0, 3))
rng = Random(42)
bm = mesh.bm_for(obj)
for kind in ("VERT", "EDGE", "FACE"):
    for sample in range(334):
        point = Vector((rng.uniform(-4, 6), rng.uniform(1, 3), rng.uniform(0, 6)))
        radius = rng.uniform(0.01, 2.0)
        exact = {i: d for i, _, d in mesh._distances(bm, obj.matrix_world, point, kind) if d <= radius}
        fast = {i: d for i, _, d in mesh._query(obj, bm, point, radius, kind) if d <= radius}
        assert exact.keys() == fast.keys(), (kind, point, exact, fast)
        assert all(abs(fast[i] - d) < 1e-5 for i, d in exact.items())
cached = addon.session._refresh_selection(ctx)
for _ in range(200):
    assert addon.session._refresh_selection(ctx) is cached
mesh.deselect_all(ctx)
assert addon.session._refresh_selection(ctx) == ([], [], [])
assert addon.session._refresh_selection(ctx) is not cached
ctx.scene.unit_settings.scale_length = 0.01
obj.rotation_euler.z = 0
ctx.view_layer.update()
bm = mesh.bm_for(obj)
bm.verts.ensure_lookup_table()
bm.select_history.clear()
v = bm.verts[0]
a, c = [edge.other_vert(v) for edge in v.link_edges][:2]
for vert in (a, v):
    vert.select_set(True)
    bm.select_history.add(vert)
result = mesh.measurements(ctx)
assert abs(result["distance_m"] - (a.co - v.co).length * 0.01) < 1e-6
c.select_set(True)
bm.select_history.add(c)
assert abs(mesh.measurements(ctx)["angle_deg"] - 90) < 1e-4
mesh.select_all(ctx)
assert all(abs(x-y) < 1e-6 for x, y in zip(mesh.measurements(ctx)["size_m"], (0.08, 0.01, 0.04)))
print("PRECISION_OK")

mesh.deselect_all(ctx)
bm.verts[0].select_set(True)
settings = ctx.scene.vrtweak
settings.snap_step = 0.1
for mode in ("VERT", "EDGE", "FACE", "GRID"):
    settings.snap = mode
    assert move.begin(ctx)
    move.configure_snap(ctx, settings, Vector())
    origin = move.snap_origin
    delta = Vector((0.02, 0, 0))
    resolved = move.snap.resolve(origin, delta, lambda d: d)
    if mode == "VERT":
        assert resolved == delta
        target = obj.matrix_world @ bm.verts[1].co
        near = target - origin + delta
        assert (move.snap.resolve(origin, near, lambda d: d) - (target-origin)).length < 1e-5
        assert move.snap.resolve(origin, near, lambda d: Vector()) == near
        assert "Axis" in move.snap.label
    if mode == "GRID":
        assert resolved.length < 1e-5
    assert move.cancel(ctx)
print("SNAP_OK")

pinch = mesh.Pinch()
ctx.scene.cursor.location = (0.1, 0.2, 0.3)
assert pinch.begin(ctx, "CURSOR")
p = ctx.scene.cursor.location.copy()
pinch.apply(ctx, Vector(), 1.25)
for i, co in pinch.base[obj.name].items():
    expected = p + 1.25 * (obj.matrix_world @ co - p)
    assert (obj.matrix_world @ bm.verts[i].co - expected).length < 1e-5
assert pinch.base.cancel(ctx)
state = {"last_axis": Vector((0.1, 0, 0))}
assert not addon.session._stable_span(state, Vector((0.001, 0, 0)), 1)
assert not addon.session._stable_span(state, Vector((-0.1, 0, 0)), 1)
print("PIVOT_OK")

# C04: deterministic slow trajectories between adjacent snap targets.
spatial = importlib.import_module(f"{root.name}.core.spatial")
step = 0.1
hold = step * 1.25


class SnapObject:
    def __init__(self, name, matrix):
        self.name = name
        self.matrix_world = matrix


def snap_target(name, point):
    bm = bmesh.new()
    bm.verts.new(point)
    bm.verts.index_update()
    return SnapObject(name, Matrix.Identity(4)), bm, set()


def project_free(delta):
    return delta.copy()


def project_x(delta):
    return Vector((delta.x, 0.0, 0.0))


def run_trajectory(snap, origin, cursors, project):
    trace = []
    for cursor in cursors:
        delta = project(cursor - origin)
        resolved = snap.resolve(origin, delta, project)
        trace.append((cursor.copy(), snap.label, resolved.copy()))
    return trace


# a) Target hold across two adjacent vertex targets, step 0.1, A to B 0.2 apart.
target_a = Vector((0.0, 0.0, 0.0))
target_b = Vector((0.2, 0.0, 0.0))
obj_a, bm_a, ex_a = snap_target("SnapA", target_a)
obj_b, bm_b, ex_b = snap_target("SnapB", target_b)
snap = spatial.Snap("VERT", [(obj_a, bm_a, ex_a), (obj_b, bm_b, ex_b)], step)
origin = Vector((0.0, 0.0, 0.0))
approach = [Vector((0.02 * i, 0.0, 0.0)) for i in range(11)]
trace = run_trajectory(snap, origin, approach, project_free)
by_label = {"SnapA": target_a, "SnapB": target_b}
for cursor, label, resolved in trace:
    assert label in by_label, (cursor, label, resolved)
    assert (resolved - (by_label[label] - origin)).length < 1e-9
    if (cursor - target_a).length <= hold - 1e-9:
        assert label == "SnapA", (cursor, label)
labels = [label for _, label, _ in trace]
assert labels == ["SnapA"] * 7 + ["SnapB"] * 4, labels
switches = sum(labels[i] != labels[i - 1] for i in range(1, len(labels)))
assert switches <= 1 and labels[-1] == "SnapB", switches
# Moving back holds B until leaving B's 1.25 * step radius, then returns to A.
back_cursors = [Vector((0.02 * i, 0.0, 0.0)) for i in range(10, 1, -1)]
back = run_trajectory(snap, origin, back_cursors, project_free)
for cursor, label, resolved in back:
    assert label in by_label, (cursor, label, resolved)
    assert (resolved - (by_label[label] - origin)).length < 1e-9
    if (cursor - target_b).length <= hold - 1e-9:
        assert label == "SnapB", (cursor, label)
back_labels = [label for _, label, _ in back]
assert back_labels == ["SnapB"] * 7 + ["SnapA"] * 2, back_labels
combined = labels + back_labels
assert sum(combined[i] != combined[i - 1] for i in range(1, len(combined))) <= 2
print("SNAP_HOLD_OK")

# b) Axis-lock conflict: caller projects delta first, resolve must preserve it.
obj_off, bm_off, ex_off = snap_target("AxisOff", Vector((0.02, 0.05, 0.0)))
obj_on, bm_on, ex_on = snap_target("AxisOn", Vector((0.30, 0.0, 0.0)))
axis_snap = spatial.Snap("VERT", [(obj_off, bm_off, ex_off), (obj_on, bm_on, ex_on)], step)
origin = Vector((0.0, 0.0, 0.0))
delta = project_x(Vector((0.02, 0.05, 0.0)))
resolved = axis_snap.resolve(origin, delta, project_x)
assert resolved == delta
assert abs(resolved.y) < 1e-12 and abs(resolved.z) < 1e-12
assert "Axis" in axis_snap.label, axis_snap.label
delta = project_x(Vector((0.30, 0.04, 0.02)))
resolved = axis_snap.resolve(origin, delta, project_x)
assert (resolved - Vector((0.30, 0.0, 0.0))).length < 1e-9
assert abs(resolved.y) < 1e-12 and abs(resolved.z) < 1e-12
assert axis_snap.label == "AxisOn", axis_snap.label
print("AXIS_LOCK_OK")

# c) Adjacent boundary: conflicting target -> valid target, slow 0.01 m steps.
obj_bad, bm_bad, ex_bad = snap_target("AxisConflict", Vector((0.02, 0.04, 0.0)))
obj_good, bm_good, ex_good = snap_target("AxisValid", Vector((0.16, 0.0, 0.0)))
boundary = spatial.Snap("VERT", [(obj_bad, bm_bad, ex_bad), (obj_good, bm_good, ex_good)], step)
origin = Vector((0.0, 0.0, 0.0))
path = [Vector((0.01 * i, 0.0, 0.0)) for i in range(17)]
trace = run_trajectory(boundary, origin, path, project_x)
labels = [label for _, label, _ in trace]
conflict_labels = labels[:9]
assert all("Axis" in label for label in conflict_labels), conflict_labels
assert len(set(conflict_labels)) == 1, conflict_labels
for cursor, _, resolved in trace[:9]:
    assert (resolved - cursor).length < 1e-9
    assert abs(resolved.y) < 1e-12 and abs(resolved.z) < 1e-12
assert labels[9:] == ["AxisValid"] * 8, labels
for _, label, resolved in trace[9:]:
    assert label == "AxisValid", label
    assert (resolved - Vector((0.16, 0.0, 0.0))).length < 1e-9
    assert abs(resolved.y) < 1e-12 and abs(resolved.z) < 1e-12
assert sum(labels[i] != labels[i - 1] for i in range(1, len(labels))) == 1
# A slight return inside the valid target's hold radius must not flash back.
back_path = [Vector((0.01 * i, 0.0, 0.0)) for i in range(15, 11, -1)]
for cursor, label, resolved in run_trajectory(boundary, origin, back_path, project_x):
    assert label == "AxisValid", (cursor, label)
    assert (resolved - Vector((0.16, 0.0, 0.0))).length < 1e-9
print("SNAP_BOUNDARY_OK")
