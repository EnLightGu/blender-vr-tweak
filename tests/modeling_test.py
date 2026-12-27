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

original_count = len(bpy.data.objects)
for op in ("BOX", "GRID", "CYLINDER"):
    assert api.model(op, segments=16)["faces"] > 0
assert len(bpy.data.objects) == original_count
box = api.model("BOX", apply=True)
assert box["size_mm"] == (100., 60., 10.)
assert ctx.object.mode == "EDIT"
print("BOX_OK")

def select_edge():
    mesh.deselect_all(ctx)
    bm = mesh.bm_for(ctx.object)
    bm.edges.ensure_lookup_table()
    bm.edges[0].select_set(True)
    return bm


bm = select_edge()
assert api.model("RING")["selected"] == 4
assert api.model("LOOP")["stops"]
print("RING_OK")

def select_top():
    mesh.deselect_all(ctx)
    bm = mesh.bm_for(ctx.object)
    bm.normal_update()
    max(bm.faces, key=lambda f: f.calc_center_median().z).select_set(True)
    return bm


bm = select_top()
for i in range(10):
    assert api.model("REGION", amount=i+1)["faces"] == 10
assert api.model("REGION", amount=0, apply=True)["cancel"]
assert len(bm.faces) == 6
assert abs(api.model("REGION", amount=40, axis="Z")["size_mm"][2]-50) < 0.001
print("REGION_OK")

assert api.model("RECESS", amount=4, depth=2)["faces"] == 14
for width, depth in ((31, 2), (4, 11)):
    try:
        api.model("RECESS", amount=width, depth=depth)
    except ValueError:
        pass
    else:
        raise AssertionError("unsafe recess accepted")
assert len(bm.faces) == 6
print("RECESS_OK")

bm = select_edge()
assert api.model("BEVEL", amount=2, segments=3)["faces"] > 6
assert api.model("BEVEL", amount=50)["clamped"]
assert len(bm.faces) == 6
print("BEVEL_OK")

for slide in (-0.95, 0, 0.95):
    result = api.model("CUT", segments=2, slide=slide)
    assert result["vertices"] == 16 and result["faces"] == 14
assert len(bm.verts) == 8
print("CUT_OK")

bm.select_history.clear()
bm.select_history.add(bm.edges[0].verts[0])
assert api.model("ACTIVE")["removed"] == 1
assert api.model("WELD", amount=0.01)["removed"] == 0
bm = select_top()
face = next(f for f in bm.faces if f.select)
rim = list(face.edges)
bmesh.ops.delete(bm, geom=[face], context="FACES_ONLY")
mesh.deselect_all(ctx)
for edge in rim:
    edge.select_set(True)
assert api.model("FILL")["faces"] == 6
assert len(bm.faces) == 5
print("FILL_OK")

assert len(api.model("CHECK")["non_manifold"]) == 4
assert not api.model("OPEN")["non_manifold"]
bm.verts.ensure_lookup_table()
bm.verts.new(bm.verts[0].co)
bm.faces.ensure_lookup_table()
bm.faces[0].normal_flip()
assert api.model("CHECK")["duplicates"]
assert api.model("CHECK")["inconsistent"]
print("INSPECT_OK")

budget = addon.undo._BUDGET
addon.undo._BUDGET = 1
count = len(bpy.data.objects)
try:
    api.model("CHECK", apply=True)
except ValueError as exc:
    assert "budget" in str(exc)
else:
    raise AssertionError("Expected budget rejection")
finally:
    addon.undo._BUDGET = budget
assert len(bpy.data.objects) == count
print("BUDGET_OK")
