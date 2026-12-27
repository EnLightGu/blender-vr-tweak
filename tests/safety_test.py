"""Run in factory-startup Blender only. Exercise save isolation and stale history."""
import importlib
from pathlib import Path
import sys
import tempfile

import bpy
from mathutils import Vector

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root.parent))
addon = importlib.import_module(root.name)
addon.register()
session = addon.session
mesh = session.mesh
undo = session.undo
ctx = bpy.context
session._STATE.update(grab_start=Vector(), grab_delta=Vector())
for pos, fine, expected in [(0.1, False, 0.1), (0.1, True, 0.1), (0.2, True, 0.11), (0.2, False, 0.11)]:
    offset = session._drag_offset(Vector((pos, 0, 0)), fine)
    assert abs(offset.x - expected) < 1e-6
obj = ctx.object
obj.name = "vrtweak_user_cube"
session._purge_stale_objects()
assert ctx.object == obj
mesh.ensure_edit(ctx)
move = mesh.Translate()
assert move.begin(ctx)
origin = [v.co.copy() for v in mesh.bm_for(obj).verts]
move.apply(ctx, Vector((0.1, 0, 0)))
last = [v.co.copy() for v in mesh.bm_for(obj).verts]
session._STATE.update(grabbing=True, translate=move, squeeze_r=True, tap_armed=True)
assert not session._tracking_ready(ctx, Vector(), None, 1)
read = session.actions.value
try:
    session.actions.value = lambda *args: 1.0
    assert not session._tracking_ready(ctx, Vector(), Vector((1, 0, 0)), 1)
    assert session._STATE["tracking_lost"]
    session.actions.value = lambda *args: 0.0
    assert not session._tracking_ready(ctx, Vector(), Vector((1, 0, 0)), 1)
    assert session._tracking_ready(ctx, Vector(), Vector((1, 0, 0)), 1)
finally:
    session.actions.value = read
assert not session._STATE["grabbing"] and not session._STATE["tap_armed"]
assert last == [v.co for v in mesh.bm_for(obj).verts]
assert undo.undo(ctx)
assert move.begin(ctx)
for frame in range(1, 101):
    move.apply(ctx, Vector((frame / 100, 0, 0)))
assert undo.push_translate(ctx, move)
assert not undo.push_translate(ctx, move)
dispatch = session._panel_dispatch(ctx)
assert dispatch["undo"](ctx)
assert not undo.can_undo()
assert origin == [v.co for v in mesh.bm_for(obj).verts]
assert move.begin(ctx)
move.apply(ctx, Vector((3, 0, 0)))
assert move.cancel(ctx)
assert not undo.push_translate(ctx, move)
assert origin == [v.co for v in mesh.bm_for(obj).verts]
assert move.begin(ctx)
assert not undo.push_translate(ctx, move)
assert dispatch["redo"](ctx)
assert all(v.co == co + Vector((1, 0, 0)) for v, co in zip(mesh.bm_for(obj).verts, origin))
undo.clear()
budget = undo._BUDGET
undo._BUDGET = 3 * (undo._OBJECT_BYTES + 8 * undo._VERTEX_BYTES)
peak = 0
for step in range(50):
    assert move.begin(ctx)
    move.apply(ctx, Vector((1, 0, 0)))
    assert undo.push_translate(ctx, move)
    peak = max(peak, undo.history_bytes())
    assert undo.history_bytes() <= undo._BUDGET
print("HISTORY_ESTIMATED_PEAK", peak)
for step in (50, 49, 48):
    assert undo.undo(ctx)
    assert all(v.co.x == co.x + step for v, co in zip(mesh.bm_for(obj).verts, origin))
assert not undo.undo(ctx)
assert undo.redo(ctx)
undo._BUDGET = 1
assert move.begin(ctx)
move.apply(ctx, Vector((1, 0, 0)))
assert undo.push_translate(ctx, move)
assert not undo.can_redo()
assert undo.undo(ctx)
assert not undo.undo(ctx)
undo._BUDGET = budget
assert undo.redo(ctx)
mesh.deselect_all(ctx)
bm = mesh.bm_for(obj)
bm.verts.ensure_lookup_table()
bm.verts[0].select_set(True)
assert mesh.preview_removal(ctx, "delete")["removed"] == 1
assert mesh.preview_removal(ctx, "merge")["removed"] == 0
assert undo.can_undo() and len(bm.verts) == 8
assert mesh.delete_selected(ctx) == 1
before = [v.co.copy() for v in bm.verts]
assert not undo.undo(ctx)
assert before == [v.co for v in bm.verts]
# A07: preview, then reselect a different vertex with the same count; confirming must cancel.
bm = mesh.bm_for(obj)
bm.verts.ensure_lookup_table()
mesh.deselect_all(ctx)
bm.verts[0].select_set(True)
assert mesh.preview_removal(ctx, "delete")["removed"] == 1
stale = mesh.removal_identity(ctx)
mesh.deselect_all(ctx)
bm.verts[1].select_set(True)
assert mesh.preview_removal(ctx, "delete")["removed"] == 1
assert mesh.removal_identity(ctx) != stale
count_before = len(bm.verts)
coords_before = [v.co.copy() for v in bm.verts]
with tempfile.TemporaryDirectory() as tmp:
    stale_backup = str(Path(tmp) / "stale-selection.blend")
    try:
        session.safe_removal(ctx, "delete", stale_backup, identity=stale)
    except RuntimeError:
        pass
    else:
        raise AssertionError("Same-count reselection accepted")
    assert not Path(stale_backup).exists()
assert len(bm.verts) == count_before
assert coords_before == [v.co for v in bm.verts]
assert [v.select for v in bm.verts] == [i == 1 for i in range(len(bm.verts))]
print("STALE_SELECTION_OK")
mesh.leave_edit(ctx)
# Change the last object's vertex identity without changing topology counts.
bpy.ops.mesh.primitive_cube_add()
other = ctx.object
obj.select_set(True)
mesh.ensure_edit(ctx)
mesh.select_all(ctx)
targets = mesh.objects_in_edit(ctx)
assert len(targets) == 2
bm = mesh.bm_for(targets[-1])
loose = bm.verts.new((4, 5, 6))
loose.select_set(True)
mesh.update(targets[-1])
assert move.begin(ctx)
move.apply(ctx, Vector((1, 0, 0)))
assert undo.push_translate(ctx, move)
bm.verts.remove(loose)
bm.verts.new((8, 9, 10))
mesh.update(targets[-1])
snapshot = [[v.co.copy() for v in mesh.bm_for(o).verts] for o in targets]
assert not undo.undo(ctx)
assert snapshot == [[v.co for v in mesh.bm_for(o).verts] for o in targets]
assert not undo.can_undo()
mesh.select_all(ctx)
assert move.begin(ctx)
move.apply(ctx, Vector((1, 0, 0)))
assert undo.push_translate(ctx, move)
mesh.leave_edit(ctx)
mesh.ensure_edit(ctx)
assert not undo.undo(ctx)
mesh.leave_edit(ctx)
session.panel.add(ctx)
session.overlay.add(ctx)
names = {o.name for o in ctx.scene.objects if o.get("_en_vr_helper")}
assert names
with tempfile.TemporaryDirectory() as tmp:
    path = str(Path(tmp) / "check.blend")
    blocked = Path(tmp) / "not_a_directory"
    blocked.write_text("fixture", encoding="utf8")
    mesh.ensure_edit(ctx)
    before = [v.co.copy() for v in mesh.bm_for(ctx.object).verts]
    try:
        session.save_project(str(blocked / "failed.blend"))
    except (RuntimeError, OSError):
        assert not addon._DETACHED
        assert names.issubset(ctx.scene.objects.keys())
        assert before == [v.co for v in mesh.bm_for(ctx.object).verts]
    else:
        raise AssertionError("Invalid path accepted")
    mesh.select_all(ctx)
    try:
        session.safe_removal(ctx, "delete", str(blocked / "blocked.blend"))
    except (RuntimeError, OSError):
        assert before == [v.co for v in mesh.bm_for(ctx.object).verts]
    else:
        raise AssertionError("Edit ran without backup")
    mesh.leave_edit(ctx)
    assert session.save_project(path) == path
    assert names.issubset(ctx.scene.objects.keys())
    session.panel.remove()
    session.overlay.remove()
    bpy.ops.wm.open_mainfile(filepath=path)
    assert "vrtweak_user_cube" in ctx.scene.objects
    assert names.isdisjoint(bpy.data.objects.keys())
addon.unregister()
print("SAFETY_OK")
