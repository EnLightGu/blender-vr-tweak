"""Sculpt brush geometry check (needs Blender, no XR):

    blender --background --factory-startup --python tests/sculpt_test.py

Builds a grid, enters edit mode and drives `core.mesh.Sculpt` the way
`core.session` does: one `grip()` per frame while the tip stays put, and a few
`bump()` frames. Verifies the falloff, that nothing outside the brush moves, that
the brush works on a moved/rotated object (it used to look dead there), that a
coarse mesh still bites, that bump picks 鼓/吸 from the tip's side of the surface,
and that a stroke becomes exactly one undo step. Exit code 0 = all checks held.
"""

import importlib
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(_ROOT))
sys.modules["blender_vr_tweak"] = importlib.import_module(os.path.basename(_ROOT))

import bpy  # noqa: E402
from mathutils import Euler, Quaternion, Vector  # noqa: E402

from blender_vr_tweak.core import mesh as mesh_mod  # noqa: E402
from blender_vr_tweak.core import undo as undo_mod  # noqa: E402

_FAILED = []
RADIUS = 0.02


def check(name, condition, detail=""):
    if condition:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name} {detail}")
        _FAILED.append(name)


def close(a, b, tol=1e-7):
    return abs(a - b) <= tol


def fresh_grid(size=0.1, location=None, rotation=None, scale=None):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=12, y_subdivisions=12, size=size)
    obj = bpy.context.active_object
    if location is not None:
        obj.location = location
    if rotation is not None:
        obj.rotation_euler = Euler(rotation, "XYZ")
    if scale is not None:
        obj.scale = scale
    bpy.context.view_layer.update()
    bpy.ops.object.mode_set(mode="EDIT")
    undo_mod.clear()
    return obj


def coords_of(obj):
    bm = mesh_mod.bm_for(obj)
    bm.verts.ensure_lookup_table()
    return {v.index: v.co.copy() for v in bm.verts}


def normal_matrix(obj):
    return obj.matrix_world.inverted().to_3x3().transposed()


def world_normal(obj, up=(0.0, 0.0, 1.0)):
    return (normal_matrix(obj) @ Vector(up)).normalized()


def at_distance(coods, point, low, high):
    """First vertex whose distance from `point` falls in [low, high)."""
    for index, co in coods.items():
        distance = (co - point).length
        if low <= distance < high:
            return index, distance
    return None, None


def nearest(coods, point):
    best, best_dist = None, 1e9
    for index, co in coods.items():
        distance = (co - point).length
        if distance < best_dist:
            best, best_dist = index, distance
    return best, best_dist


def grip_test():
    print("grip: vertices follow the tip with a smooth falloff")
    obj = fresh_grid()
    before = coords_of(obj)
    centre, centre_dist = nearest(before, Vector((0.0, 0.0, 0.0)))
    check("found a vertex near the origin", centre_dist < 0.01, centre_dist)
    tip = before[centre].copy()          # brush sits exactly on that vertex

    sculpt = mesh_mod.Sculpt()
    check("begin() succeeds in edit mode", sculpt.begin(bpy.context) is True)
    check("first grip picks up vertices", sculpt.grip(tip, RADIUS) is True)

    sculpt.grip(tip + Vector((0.0, 0.0, 0.01)), RADIUS)   # hand moved 1 cm up
    after = coords_of(obj)

    moved = after[centre] - before[centre]
    check("centre follows the hand", close(moved.z, 0.01, 1e-6), moved.z)
    check("centre does not drift sideways",
          close(moved.x, 0.0, 1e-6) and close(moved.y, 0.0, 1e-6), moved)

    rim, rim_dist = at_distance(before, tip, RADIUS * 1.05, 10.0)
    check("a vertex outside the radius exists", rim is not None, rim_dist)
    check("outside the radius nothing moves", (after[rim] - before[rim]).length < 1e-7,
          after[rim] - before[rim])

    part_index, part_dist = at_distance(before, tip, RADIUS * 0.55, RADIUS * 0.95)
    check("a vertex in the falloff band exists", part_index is not None, part_dist)
    part = (after[part_index] - before[part_index]).z
    check("falloff vertex moves less than the centre", 0.0 < part < 0.01, (part_dist, part))

    sculpt.strict = True
    check("new location hits", centre in dict(sculpt._hits(after[centre], 0.002)))
    check("old location misses", centre not in dict(sculpt._hits(before[centre], 0.002)))
    check("sparse stroke", len(sculpt.base[obj.name]) < len(before))
    undo_mod.push_base(bpy.context, sculpt.base)
    check("one undo step recorded", undo_mod.can_undo() is True)
    undo_mod.undo(bpy.context)
    restored = coords_of(obj)
    check("undo restores the untouched grid",
          close(restored[centre].z, before[centre].z, 1e-6), restored[centre].z)
    bpy.ops.object.mode_set(mode="OBJECT")


def moved_object_test():
    """Regression: the brush used to only work with the object at the origin."""
    print("grip: works on a moved / rotated / scaled object")
    obj = fresh_grid(location=(0.3, -0.2, 0.15), rotation=(0.0, 0.0, 0.6), scale=(2.0, 2.0, 2.0))
    before = coords_of(obj)
    centre, _dist = nearest(before, obj.matrix_world.inverted() @ Vector((0.3, -0.2, 0.15)))
    tip = obj.matrix_world @ before[centre]

    sculpt = mesh_mod.Sculpt()
    check("begin() on a transformed object", sculpt.begin(bpy.context) is True)
    check("first grip bites", sculpt.grip(tip, RADIUS * 2.0) is True)
    sculpt.grip(tip + Vector((0.0, 0.0, 0.02)), RADIUS * 2.0)
    after = coords_of(obj)
    moved = (obj.matrix_world @ after[centre]) - (obj.matrix_world @ before[centre])
    check("vertex follows the hand in world space", close(moved.z, 0.02, 1e-5), moved.z)
    bpy.ops.object.mode_set(mode="OBJECT")


def coarse_mesh_test():
    """A 3 mm sphere holds no vertex of a box; the nearest-vertex fallback bites."""
    print("bump: a coarse mesh still reacts")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_cube_add(size=0.1)
    obj = bpy.context.active_object
    bpy.ops.object.mode_set(mode="EDIT")
    undo_mod.clear()
    before = coords_of(obj)
    corner_index, _dist = nearest(before, Vector((0.05, 0.05, 0.05)))
    corner = before[corner_index]
    # Tip 3 cm from the corner: nothing inside the 2 cm sphere, within 3 radii.
    tip = corner + Vector((0.0, 0.0, 0.03))

    sculpt = mesh_mod.Sculpt()
    sculpt.begin(bpy.context)
    check("no vertex inside the sphere", sculpt._kd.find_range(tip, RADIUS) == [])
    check("the fallback still finds a vertex", len(sculpt._hits(tip, RADIUS)) == 1)
    assert sculpt.fallback_point() is not None
    sculpt.strict = True
    assert not sculpt._hits(tip, RADIUS)
    sculpt.strict = False
    touched, _sign = sculpt.bump(tip, RADIUS, 0.0008)
    check("bump still bites through the fallback", touched is True)
    check("the corner vertex moved", (coords_of(obj)[corner_index] - corner).length > 1e-6)
    bpy.ops.object.mode_set(mode="OBJECT")


def scrape_test():
    for angle in (0.0, 1.57079632679):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        rot = Quaternion((1, 0, 0), angle)
        points = [rot @ Vector(p) for p in ((0, 0.002, 0), (0, -0.002, 0), (0.012, 0.002, 0))]
        data = bpy.data.meshes.new("blade")
        data.from_pydata(points, [], [])
        obj = bpy.data.objects.new("blade", data)
        bpy.context.scene.collection.objects.link(obj)
        bpy.context.view_layer.objects.active = obj
        obj.select_set(True)
        bpy.ops.object.mode_set(mode="EDIT")
        tool = mesh_mod.Sculpt()
        assert tool.begin(bpy.context)
        assert tool.scrape(Vector(), rot, RADIUS, 0.02)
        result = coords_of(obj)
        assert result[0].length < 1e-6
        assert result[1] == points[1] and result[2] == points[2]
        bpy.ops.object.mode_set(mode="OBJECT")


def thin_test():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_plane_add(size=0.01)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.primitive_plane_add(size=0.01, location=(0, 0, -0.002))
    sculpt = mesh_mod.Sculpt()
    assert sculpt.begin(bpy.context)
    point = Vector((0, 0, 0.001))
    assert len(sculpt._hits(point, RADIUS)) == 8
    mesh_mod.set_select_mode(bpy.context, "VERT")
    mesh_mod.deselect_all(bpy.context)
    assert mesh_mod.brush_select(bpy.context, point, RADIUS, through=False) == 4
    assert mesh_mod.brush_select(bpy.context, point, RADIUS, through=True) == 8
    assert mesh_mod.brush_select(bpy.context, point, RADIUS, additive=False, through=False) == 4
    assert len(mesh_mod.selection(bpy.context)[bpy.context.object.name]) == 4
    mesh_mod.deselect_all(bpy.context)
    bm = mesh_mod.bm_for(bpy.context.object)
    bm.verts.ensure_lookup_table()
    bm.verts[0].select_set(True)
    tool = mesh_mod.Translate()
    assert tool.begin(bpy.context)
    tool.proportional(bpy.context, 0.03, True)
    assert len(next(iter(tool.weights.values()))) == 4
    old = [v.co.copy() for v in bm.verts]
    tool.apply(bpy.context, Vector((0, 0, 0.001)))
    assert sum(v.co != p for v, p in zip(bm.verts, old)) == 4
    assert tool.cancel(bpy.context)
    sculpt.connected = True
    assert len(sculpt._hits(point, RADIUS)) == 4
    sculpt.bump(point, RADIUS, 0.0001)
    assert len(next(iter(sculpt.base.values()))) == 4
    bpy.ops.object.mode_set(mode="OBJECT")


def bump_test():
    print("bump: the tip's side of the surface picks 鼓 or 吸")
    amount = 0.001

    obj = fresh_grid()
    before = coords_of(obj)
    centre, _dist = nearest(before, Vector((0.0, 0.0, 0.0)))
    up = world_normal(obj)
    outside = mesh_mod.Sculpt()
    outside.begin(bpy.context)
    touched, sign = outside.bump(before[centre] + up * 0.01, RADIUS, amount)
    check("hand outside touches", touched is True)
    check("hand outside pushes out (鼓)", sign > 0.0, sign)
    lifted = coords_of(obj)[centre].z - before[centre].z
    check("surface rose", close(lifted, amount, 1e-6), lifted)
    outside._pushed[centre] = RADIUS * 2
    outside.bump(before[centre] - up * 0.015, RADIUS, amount)
    check("can reverse at the cap", outside._pushed[centre] < RADIUS * 2)
    bpy.ops.object.mode_set(mode="OBJECT")

    obj = fresh_grid()
    before = coords_of(obj)
    centre, _dist = nearest(before, Vector((0.0, 0.0, 0.0)))
    up = world_normal(obj)
    inside = mesh_mod.Sculpt()
    inside.begin(bpy.context)
    touched, sign = inside.bump(before[centre] - up * 0.01, RADIUS, amount)
    check("hand inside touches", touched is True)
    check("hand inside pulls in (吸)", sign < 0.0, sign)
    sunk = coords_of(obj)[centre].z - before[centre].z
    check("surface sank", close(sunk, -amount, 1e-6), sunk)

    # Staying right on the surface must not flap: the first stroke keeps its sign.
    on_surface = mesh_mod.Sculpt()
    on_surface.begin(bpy.context)
    signs = []
    for _frame in range(5):
        _touched, sign = on_surface.bump(before[centre], RADIUS, amount)
        signs.append(sign)
    check("no flapping while riding the surface", len(set(signs)) == 1, signs)
    bpy.ops.object.mode_set(mode="OBJECT")


def limit_test():
    print("bump: the surface leaves the brush instead of running away")
    obj = fresh_grid()
    before = coords_of(obj)
    centre, _dist = nearest(before, Vector((0.0, 0.0, 0.0)))
    up = world_normal(obj)

    sculpt = mesh_mod.Sculpt()
    sculpt.begin(bpy.context)
    for _frame in range(200):        # far more than the brush can lift
        sculpt.bump(before[centre] + up * 0.01, RADIUS, 0.001)
    lifted = coords_of(obj)[centre].z - before[centre].z
    # Once the vertex is a full radius away it is out of reach and stops moving; one
    # step of overshoot at the rim is expected.
    # The fixed tip is 10 mm above the original plane. Measure from the tip.
    distance = lifted - 0.01
    check("stops at brush rim", RADIUS * 0.9 < distance <= RADIUS + 2 * 0.001, lifted)
    check("respects absolute displacement cap", lifted <= RADIUS * 2, lifted)
    bpy.ops.object.mode_set(mode="OBJECT")


def session_integration_test():
    """Drive session._brush_apply the way tick() does, with a stubbed settings."""
    print("session: _brush_apply wires the sculpt brush up correctly")
    from blender_vr_tweak.core import session

    class _Settings:
        brush_radius = RADIUS
        status = ""

    obj = fresh_grid()
    before = coords_of(obj)
    centre, _dist = nearest(before, Vector((0.0, 0.0, 0.0)))
    tip = before[centre].copy()
    up = world_normal(obj)

    session._STATE.update({
        "brush_mode": "push", "sculpt": None,
        "paint_tip": None, "paint_radius": 0.0,
    })
    settings = _Settings()
    session._brush_apply(bpy.context, settings, tip + up * 0.01, 1.0)
    session._brush_apply(bpy.context, settings, tip + up * 0.015, 1.1)
    after = coords_of(obj)
    lifted = (after[centre] - before[centre]).z
    check("push mode moves the vertex", close(lifted, 0.005, 1e-6), (lifted, settings.status))
    check("a stroke was opened", session._STATE["sculpt"] is not None)

    session._end_sculpt(bpy.context)
    check("closing the stroke leaves one undo step", undo_mod.can_undo() is True)
    check("stroke state cleared", session._STATE["sculpt"] is None)

    session._STATE["brush_mode"] = "bump"
    session._brush_apply(bpy.context, settings, tip + up * 0.01, 2.0)
    check("bump outside reports 鼓", "鼓" in settings.status, settings.status)
    session._end_sculpt(bpy.context)
    raised = (coords_of(obj)[centre] - after[centre]).z
    check("bump outside raises along +Z", close(raised, session.SCULPT_STEP, 1e-6), raised)

    base_z = coords_of(obj)[centre].z
    now = coords_of(obj)[centre].copy()      # the vertex has already been lifted
    session._brush_apply(bpy.context, settings, now - up * 0.01, 3.0)
    check("bump inside reports 吸", "吸" in settings.status, settings.status)
    session._end_sculpt(bpy.context)
    sunk = coords_of(obj)[centre].z - base_z
    check("bump inside sinks along +Z", close(sunk, -session.SCULPT_STEP, 1e-6), sunk)
    undo_mod.clear()
    snapshot = coords_of(obj)
    session._brush_apply(bpy.context, settings, now - up * 0.01, 4.0)
    assert session.cancel_stroke(bpy.context)
    assert coords_of(obj) == snapshot and not undo_mod.can_undo()
    session._brush_apply(bpy.context, settings, Vector((100, 100, 100)), 5.0)
    session._end_sculpt(bpy.context)
    assert not undo_mod.can_undo()
    session._STATE["brush_mode"] = "select"
    bpy.ops.object.mode_set(mode="OBJECT")


def main():
    grip_test()
    moved_object_test()
    coarse_mesh_test()
    thin_test()
    scrape_test()
    bump_test()
    limit_test()
    session_integration_test()
    if _FAILED:
        print(f"SCULPT_FAILED: {len(_FAILED)} -> {_FAILED}")
        return 1
    print("SCULPT_OK")
    return 0


sys.exit(main())
