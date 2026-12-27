"""Exercise ten UI lifecycle loops in factory Blender without starting XR."""
import importlib
from pathlib import Path
import sys

import bpy
from mathutils import Quaternion, Vector

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root.parent))
addon = importlib.import_module(root.name)
addon.register()
session = addon.session
ctx = bpy.context


def counts():
    return tuple(len(items) for items in (
        bpy.data.objects, bpy.data.meshes, bpy.data.curves, bpy.data.materials,
    ))


for side in (-1, 1):
    rot = Quaternion((0, 0, 1), side * 0.8)
    loc = Vector((side, 0, 0))
    for x, y in ((0, 0), (-1, 1), (1, 1), (1, -1), (-1, -1)):
        target = Vector((x, y, 0.1))
        offset = addon.tip.calibrate(loc, rot, target, 2.5)
        assert (addon.tip.tip_from_grip(loc, rot, offset * 2.5) - target).length < 1e-6
session._STATE["samples"].extend((i, i + 50) for i in range(1, 101))
assert session.timings()["work_ms"] == dict(count=100, median=50.5, p95=95, peak=100)
assert session.timings()["interval_ms"]["p95"] == 145
user_mat = bpy.data.materials.new("vrtweak_brush_sphere_mat")
original = tuple(user_mat.diffuse_color)
ctx.object.select_set(False)
assert any("Select a mesh" in msg for msg in session.diagnostics(ctx))
ctx.object.select_set(True)
assert not any("Select a mesh" in msg for msg in session.diagnostics(ctx))
running, pose, aim = session._is_running, session.actions.pose, session.actions.aim_pose
try:
    session._is_running = lambda context: True
    session.actions.pose = lambda context, hand: (None, None) if hand else (1, 1)
    session.actions.aim_pose = lambda context, hand: (1, 1)
    assert any("Right" in msg for msg in session.diagnostics(ctx))
    session.actions.pose = session.actions.aim_pose
    assert not any("Right" in msg for msg in session.diagnostics(ctx))
finally:
    session._is_running, session.actions.pose, session.actions.aim_pose = running, pose, aim
baseline = counts()
for i in range(10):
    session.panel.add(ctx)
    session.overlay.add(ctx)
    session._ensure_hud(ctx)
    session._ensure_debug(ctx)
    session.resources.expire(session._STATE["hud"])
    callbacks = list(session.resources._STATE["timers"])
    session._cleanup(ctx)
    assert all(not bpy.app.timers.is_registered(fn) for fn in callbacks)
    assert counts() == baseline, (i, counts(), baseline)
    assert tuple(user_mat.diffuse_color) == original

session.panel.add(ctx)
session.overlay.add(ctx)
other = bpy.data.scenes.new("other")
duplicate = session.overlay._OBJECTS["brush_sphere"].copy()
other.collection.objects.link(duplicate)
assert not session.resources.owned(duplicate)
session._cleanup(ctx)
session._purge_stale_objects()
assert duplicate.name in other.objects and duplicate.data.materials[0]
addon.unregister()
for _ in range(3):
    addon.register()
    assert bpy.app.handlers.undo_pre.count(addon._on_native_history) == 1
    assert bpy.app.handlers.undo_post.count(addon._on_native_history_done) == 1
    assert bpy.app.handlers.redo_post.count(addon._on_native_history_done) == 1
    assert bpy.app.handlers.depsgraph_update_post.count(addon.mesh.external_updates) == 1
    addon.unregister()
    assert addon._on_native_history not in bpy.app.handlers.undo_pre
    assert addon._on_native_history_done not in bpy.app.handlers.undo_post
    assert addon._on_native_history_done not in bpy.app.handlers.redo_post
    assert addon.mesh.external_updates not in bpy.app.handlers.depsgraph_update_post
    assert addon._before_load not in bpy.app.handlers.load_pre
    assert addon._before_save not in bpy.app.handlers.save_pre
print("LIFECYCLE_OK")
