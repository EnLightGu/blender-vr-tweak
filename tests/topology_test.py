"""Compare native history and detached topology snapshots on factory data only."""
import importlib
from pathlib import Path
import sys

import bpy
import bmesh

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root.parent))
undo = importlib.import_module(root.name + ".core.undo")
mesh = importlib.import_module(root.name + ".core.mesh")
ctx = bpy.context


def signature(bm):
    bm.verts.index_update()
    uv = bm.loops.layers.uv.active
    weight = bm.verts.layers.float["test_weight"]
    return (
        [(tuple(v.co), v[weight]) for v in bm.verts],
        sorted(tuple(sorted(v.index for v in e.verts)) for e in bm.edges),
        [(f.material_index, [(l.vert.index, tuple(l[uv].uv)) for l in f.loops]) for f in bm.faces],
    )


def capture():
    obj = ctx.object
    if obj.data.shape_keys:
        raise ValueError("暂不支持形态键 / Shape keys unsupported")
    bm = mesh.bm_for(obj)
    assert undo.estimate_topology(bm) > 0
    data = bpy.data.meshes.new("history_probe")
    copy = bm.copy()
    try:
        copy.to_mesh(data)
    finally:
        copy.free()
    return data, signature(bm)


def restore(snapshot):
    data, expected = snapshot
    # Validate off-scene before considering a live replacement.
    probe = bmesh.new()
    try:
        probe.from_mesh(data)
        assert signature(probe) == expected
    finally:
        probe.free()


assert bpy.app.background and not bpy.data.filepath
obj = ctx.object
obj.data.materials.append(bpy.data.materials.new("second"))
mesh.ensure_edit(ctx)
bm = mesh.bm_for(obj)
weight = bm.verts.layers.float.new("test_weight")
for i, v in enumerate(bm.verts):
    v[weight] = i / 10
for i, f in enumerate(bm.faces):
    f.material_index = i % 2
mesh.deselect_all(ctx)
bm.verts.ensure_lookup_table()
bm.verts[0].select_set(True)
mesh.update(obj)
states = [capture()]
bpy.ops.ed.undo_push(message="Baseline")
assert mesh.delete_selected(ctx) == 1
states.append(capture())
bpy.ops.ed.undo_push(message="Delete")
bm = mesh.bm_for(ctx.object)
bm.faces.ensure_lookup_table()
bm.faces[0].select_set(True)
assert mesh.extrude_selected(ctx) == 1
states.append(capture())
bpy.ops.ed.undo_push(message="Extrude")
for i in (1, 0, 1, 2):
    restore(states[i])
print("SNAPSHOT_OK")
if bpy.ops.ed.undo.poll():
    for op, i in zip((bpy.ops.ed.undo, bpy.ops.ed.undo, bpy.ops.ed.redo, bpy.ops.ed.redo), (1, 0, 1, 2)):
        assert "FINISHED" in op()
        assert signature(mesh.bm_for(ctx.object)) == states[i][1]
    print("NATIVE_OK")
else:
    print("NATIVE_UNAVAILABLE")
for data in list(bpy.data.meshes):
    if data.name.startswith("history_probe") and not data.users:
        bpy.data.meshes.remove(data)
mesh.leave_edit(ctx)
ctx.object.shape_key_add(name="Basis")
mesh.ensure_edit(ctx)
try:
    capture()
except ValueError:
    print("SHAPE_GUARD_OK")
else:
    raise AssertionError("shape key guard")
print("TOPOLOGY_OK")
