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

panel = session.panel
ctx.scene.vrtweak.quick_home = True
panel.add(ctx)
assert panel.page_key() == "home"
for key, _, items in panel.PAGES:
    for name, *_ in items:
        point = panel._FACES[key]["buttons"][name][0].location
        assert abs(point.y) + panel.BTN_H / 2 <= panel.FACE_H / 2
        assert panel._button_at(key, point)[0] == name
        assert not panel._arrow_at(key, point)
        assert name in session._panel_dispatch(ctx)
    for side in ("prev", "next"):
        assert panel._arrow_at(key, panel._ARROWS[key, side][0].location) == side
    assert panel.go_to_page(key)
    index = panel.page_key()
    assert index == key
assert panel._hit_face(Matrix.Identity(4), Vector((0, 0, -1)), Vector((0, 0, 1)))[0] is None
assert panel._hit_face(Matrix.Identity(4), Vector((0, 0, 1)), Vector((0, 0, -1)))[0] is not None

# B04: four faces face outward without mirroring, every button/arrow hit box stays
# inside its card, rays hit only the front face, and holding the trigger while
# moving off a button never fires a second click.
grip_loc = Vector((0.25, -0.40, 1.10))
grip_rot = Quaternion((0.0, 1.0, 0.0), 0.35)
clicks = []


def _recorder(name):
    def run(_ctx):
        clicks.append(name)
        return True
    return run


dispatch = {name: _recorder(name) for _key, _title, items in panel.PAGES for name, *_ in items}


def _aim(matrix, local, distance=0.2):
    normal = (matrix.to_3x3() @ Vector((0, 0, 1))).normalized()
    return matrix @ local + normal * distance, normal.to_track_quat("Z", "Y")


def _update(aim=None, trigger=False, visible=True):
    return panel.update(ctx, Vector((0, 0, 1.5)), grip_loc, grip_rot,
                        aim[0] if aim else None, aim[1] if aim else None,
                        trigger, visible, dispatch)


_update()
for key, _title, items in panel.PAGES:
    matrix = panel._FACES[key]["face"].matrix_world.copy()
    basis = matrix.to_3x3()
    normal = (basis @ Vector((0, 0, 1))).normalized()
    offset = matrix.translation - grip_loc
    assert abs(offset.length - 0.036) < 1e-6
    assert offset.normalized().dot(normal) > 0.9999
    assert basis.determinant() > 0
    cols, _rows, _x0, _y0 = panel._layout(len(items))
    for name, *_ in items:
        x, y = panel._FACES[key]["buttons"][name][0].location.xy
        half_x, half_y = panel.BTN_W / (2 * cols), panel.BTN_H / 2
        assert abs(x) + half_x <= panel.FACE_W / 2 + 1e-9
        assert abs(y) + half_y <= panel.FACE_H / 2 + 1e-9
        for dx in (-half_x + 1e-4, 0.0, half_x - 1e-4):
            for dy in (-half_y + 1e-4, 0.0, half_y - 1e-4):
                assert panel._button_at(key, Vector((x + dx, y + dy, 0.0)))[0] == name
        gap = panel._button_at(key, Vector((x, y + half_y + 0.0005, 0.0)))
        assert gap is None or gap[0] != name
    for side in ("prev", "next"):
        x, y = panel._ARROWS[key, side][0].location.xy
        assert abs(x) + panel.ARROW_W / 2 <= panel.FACE_W / 2 + 1e-9
        assert abs(y) + panel.ARROW_W / 2 <= panel.FACE_H / 2 + 1e-9
        for dx in (-panel.ARROW_W / 2 + 1e-4, panel.ARROW_W / 2 - 1e-4):
            for dy in (-panel.ARROW_W / 2 + 1e-4, panel.ARROW_W / 2 - 1e-4):
                assert panel._arrow_at(key, Vector((x + dx, y + dy, 0.0))) == side
    names = [item[0] for item in items]
    first = panel._FACES[key]["buttons"][names[0]][0].location.xy
    second = panel._FACES[key]["buttons"][names[-1]][0].location.xy
    base = len(clicks)
    _update(aim=_aim(matrix, Vector((first.x, first.y, 0.0))))
    assert panel._HOVER == (key, names[0])
    result = _update(aim=_aim(matrix, Vector((first.x, first.y, 0.0))), trigger=True)
    assert result["clicked"] == names[0] and clicks[base:] == [names[0]]
    result = _update(aim=_aim(matrix, Vector((second.x, second.y, 0.0))), trigger=True)
    assert result["clicked"] is None and clicks[base:] == [names[0]]
    assert panel._HOVER == (key, names[-1])
    outside = _aim(matrix, Vector((0.0, panel.FACE_H, 0.02)))
    result = _update(aim=outside, trigger=True)
    assert not result["hover"] and result["clicked"] is None and clicks[base:] == [names[0]]
    result = _update(aim=outside, trigger=False)
    assert not result["hover"] and result["clicked"] is None
    result = _update(aim=_aim(matrix, Vector((second.x, second.y, 0.0))), trigger=True)
    assert result["clicked"] == names[-1] and clicks[base:] == [names[0], names[-1]]
    _update(aim=outside, trigger=False)
    back = matrix @ Vector((first.x, first.y, 0.0)) - normal * 0.2
    result = _update(aim=(back, (-normal).to_track_quat("Z", "Y")), trigger=False)
    assert result["clicked"] is None
    assert panel._HOVER is None or panel._HOVER[0] != key
    away = _update(aim=(back, normal.to_track_quat("Z", "Y")), trigger=False)
    assert not away["hover"] and away["clicked"] is None
before_hidden = len(clicks)
result = _update(aim=_aim(matrix, Vector((first.x, first.y, 0.0))), trigger=True, visible=False)
assert not result["hover"] and result["clicked"] is None and len(clicks) == before_hidden
_update(aim=outside, trigger=False)
_update(aim=_aim(matrix, Vector((first.x, first.y, 0.0))))
page_before = panel.page_key()
arrow = panel._ARROWS[page_before, "next"][0].location.xy
result = _update(aim=_aim(matrix, Vector((arrow.x, arrow.y, 0.0))), trigger=True)
assert result["clicked"] == "arrow_next" and panel.page_key() != page_before
_update(aim=outside, trigger=False)
panel.go_to_page("home")
_update()
print("PANEL_RAY_OK")

panel.hide()
assert all(o.hide_viewport for o in panel._ALL_OBJECTS)
session._cleanup(ctx)
print("PANEL_OK")

ctx.scene.vrtweak.haptics = False
session._haptic(ctx)
for marker in ("✓", "×", "!"):
    session._feedback(marker)
    assert session._tool_hint(ctx.scene.vrtweak) == marker
print("FEEDBACK_OK")

import tempfile

original = ctx.scene
practice = addon.practice
practice.start(ctx)
assert not practice.advance(ctx)
bm = mesh.bm_for(ctx.object)
bm.verts.ensure_lookup_table()
bm.verts[0].select_set(True)
assert practice.advance(ctx)
api.translate_selection((0, 0, 0.01))
assert practice.advance(ctx)
assert api.undo_once() and practice.advance(ctx)
with tempfile.TemporaryDirectory() as tmp:
    path = session.save_project(str(Path(tmp) / "practice.blend"))
    assert Path(path).is_file() and practice.advance(ctx)
    with bpy.data.libraries.load(path) as (src, dst):
        assert len(src.objects) == 1 and original.name not in src.scenes
practice.finish(ctx)
assert ctx.scene == original and ctx.object == obj
print("PRACTICE_OK")

from types import SimpleNamespace

state = SimpleNamespace(viewer_pose_rotation=Quaternion(), navigation_scale=2,
                        viewer_pose_location=Vector((1, 2, 3)), navigation_location=Vector())
sim = SimpleNamespace(window_manager=SimpleNamespace(xr_session_state=state), scene=ctx.scene,
                      objects_in_mode=[], view_layer=ctx.view_layer)
assert session._focus(sim, True)
assert abs((state.viewer_pose_location + state.navigation_location).z - ctx.scene.cursor.location.z) < 1e-6
print("SEATED_OK")

session._record(ctx, True)
assert not api.input_trace()
ctx.scene.vrtweak.record_input = True
for t in (0, 0.56, 0.54, 0.56, 0.34):
    session._record(ctx, True, 0, t)
session._record(ctx, False)
session._STATE.update(brush_mode="push", grabbing=True)
session._record(ctx, True)
session._STATE.update(grabbing=False)
session._record(ctx, True)
trace = api.input_trace()
result = api.replay_inputs(trace)
assert result == api.replay_inputs(trace)
assert result["mode_changes"] == result["gesture_ends"] == 1
assert "lost" in result["owners"]
print("REPLAY_OK")

settings = ctx.scene.vrtweak
settings.quick_home = False
settings.keypad = True
panel.add(ctx)
for name, (quad, *_) in panel._FACES["digits"]["buttons"].items():
    assert panel._button_at("digits", quad.location)[0] == name
session._cleanup(ctx)
mesh.ensure_edit(ctx)
mesh.select_all(ctx)
settings.constraint = "X"
before = [v.co.copy() for v in mesh.bm_for(obj).verts]
for mode, number in (("MM", "12.5"), ("DEG", "90"), ("SCALE", "1.25")):
    settings.numeric_mode = mode
    for key in number + "?":
        session._number_key(ctx, key)
    assert before == [v.co for v in mesh.bm_for(obj).verts]
    assert session._number_key(ctx, "✓")
    for v, p in zip(mesh.bm_for(obj).verts, before):
        expected = {"MM": p + Vector((0.0125, 0, 0)), "DEG": Quaternion((1,0,0), 1.57079633) @ p,
                    "SCALE": p * 1.25}[mode]
        assert (v.co - expected).length < 1e-5
    assert api.undo_once()
for key in "-2←×":
    session._number_key(ctx, key)
assert before == [v.co for v in mesh.bm_for(obj).verts]
print("KEYPAD_OK")
