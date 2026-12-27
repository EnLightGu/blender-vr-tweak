"""Factory-startup Blender regression checks."""
import importlib
from pathlib import Path
import sys

import bpy
import bmesh
from mathutils import Matrix, Vector, Quaternion

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root.parent))
addon = importlib.import_module(root.name)
addon.register()
api = importlib.import_module(root.name + ".api")
ctx = bpy.context
mesh = addon.mesh
session = addon.session
obj = ctx.object

import time

mesh.leave_edit(ctx)
bpy.ops.mesh.primitive_grid_add(x_subdivisions=60, y_subdivisions=60, size=0.12)
mesh.ensure_edit(ctx)
bm = mesh.bm_for(ctx.object)
for frames in (5, 20):
    tool = mesh.Sculpt()
    assert tool.begin(ctx)
    tool.strict = True
    start = time.perf_counter()
    for i in range(frames+1):
        center = Vector((-0.04+0.08*i/frames, 0, 0.002))
        points = tool.stroke_points(center, i * 0.5 / frames, 0.006, 0.5)
        assert len(points) <= 16
        tool.bump(center, 0.006, 0.0001, points)
    line = [v.co.z for v in bm.verts if abs(v.co.y)<1e-5 and abs(v.co.x)<0.039]
    assert line and min(line) > 0
    print("STROKE", frames, min(line), max(line), time.perf_counter()-start)
    assert len(tool.stroke_points(Vector((1, 0, 0)), 2, 0.006, 0.5)) == 1
    assert tool.base.cancel(ctx)
print("SPACING_OK")

for moving in (False, True):
    peaks = []
    for frames in (10, 20):
        tool = mesh.Sculpt()
        assert tool.begin(ctx)
        for i in range(frames + 1):
            p = Vector((0.04*i/frames if moving else 0, 0, 0.002))
            now = i * 0.5 / frames
            amount = tool.stroke_amount(now, 0.0001, True)
            points = tool.stroke_points(p, now, 0.006, 0.5)
            tool.bump(p, 0.006, amount, points)
        peaks.append(max(v.co.z for v in bm.verts))
        assert tool.stabilize(p+Vector((0.001, 0, 0)), 0.55, 0.003) == p
        tool.base.cancel(ctx)
    assert abs(peaks[0]-peaks[1]) < 1e-5, peaks
print("STRENGTH_OK")

tool = mesh.Sculpt()
tool.begin(ctx)
bm.verts.ensure_lookup_table()
v = min(bm.verts, key=lambda v: v.co.length)
tool.paint_mask(v.co.copy(), 0.003)
assert tool.mask[v.index] == 1
p = v.co.copy()
tool.bump(p + Vector((0, 0, 0.002)), 0.008, 0.001)
assert v.co == p
before = [v.co.copy() for v in bm.verts]
tool.smooth(p, 0.01, 0.9)
assert v.co == p and any(u.co != old for u, old in zip(bm.verts, before))
assert mesh.mask_lines(ctx)
mesh.mask_action(ctx, "INVERT")
assert v.index not in tool.mask
mesh.mask_action(ctx, "CLEAR")
assert not tool.mask
print("MASK_OK")

tool.base.cancel(ctx)
obj = ctx.object
obj.location = (1, 2, 3)
obj.rotation_euler.z = 0.6
ctx.view_layer.update()
tool = mesh.Sculpt()
tool.mirror = "X"
tool.strict = True
assert tool.begin(ctx)
m = obj.matrix_world
tip = m @ Vector((0.02, 0, 0))
tool.grip(tip, 0.004)
tool.grip(tip + m.to_3x3() @ Vector((0.001, 0, 0.002)), 0.004)
for x in (-1, 1):
    expected = Vector((x * 0.021, 0, 0.002))
    assert min((v.co-expected).length for v in bm.verts) < 1e-5
assert tool.base.cancel(ctx)
tool = mesh.Sculpt()
tool.mirror = "X"
assert tool.begin(ctx)
middle = min(bm.verts, key=lambda v: v.co.length)
tool.bump(m @ Vector((0, 0, 0.002)), 0.006, 0.001)
assert abs(middle.co.x) < 1e-7 and abs(middle.co.z-0.001) < 1e-5
print("SYMMETRY_OK")

# Vessel with an open rim. Protect the lip and pull a pair of symmetric tabs.
from math import cos, sin, tau

mesh.leave_edit(ctx)
data = bpy.data.meshes.new("Cup")
cup = bpy.data.objects.new("Cup", data)
ctx.scene.collection.objects.link(cup)
bpy.ops.object.select_all(action="DESELECT")
ctx.view_layer.objects.active = cup
cup.select_set(True)
n = 64
verts = [(0.04*cos(i*tau/n), 0.04*sin(i*tau/n), 0.004*j) for j in range(21) for i in range(n)]
faces = [(j*n+i, j*n+(i+1)%n, (j+1)*n+(i+1)%n, (j+1)*n+i)
         for j in range(20) for i in range(n)]
data.from_pydata(verts, [], faces)
mesh.ensure_edit(ctx)
bm = mesh.bm_for(cup)
bm.verts.ensure_lookup_table()
tool = mesh.Sculpt()
tool.mirror = "X"
tool.strict = True
assert tool.begin(ctx)
for i in range(n):
    tool.paint_mask(Vector(verts[20*n+i]), 0.003)
tool.bump(Vector((0.042, 0, 0.078)), 0.012, 0.001)
tool.smooth(Vector((0.04, 0, 0.073)), 0.012, 0.7)
assert all((bm.verts[i].co - Vector(verts[i])).length < 1e-6 for i in range(20*n, 21*n))
assert addon.undo.push_base(ctx, tool.base)
tool = mesh.Sculpt()
tool.mirror = "X"
tool.begin(ctx)
tool.grip(Vector((0.04, 0, 0.04)), 0.009)
tool.grip(Vector((0.052, 0, 0.04)), 0.009)
assert abs(bm.verts[10*n].co.x - 0.052) < 1e-6
assert abs(bm.verts[10*n+n//2].co.x + 0.052) < 1e-6
assert addon.undo.push_base(ctx, tool.base)
assert api.undo_once()
assert abs(bm.verts[10*n].co.x - 0.04) < 1e-6
assert api.redo_once()
print("VESSEL_OK")
