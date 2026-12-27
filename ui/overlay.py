# SPDX-License-Identifier: GPL-3.0-or-later
"""XR overlay: brush ball + brush rings, selection highlight and the two-hand rotation gizmo.

Drawn as ordinary scene objects (curves / meshes / text), **not** via an XR draw
handler.

Why: on Blender 4.4.3 (Windows), registering and invoking a Python draw handler
for the ``"XR"`` region leaves ``bpy.context`` pointing at a dead draw context.
The next timer that touches ``context.window_manager`` then crashes Blender with
an access violation in ``rna_Context_manager_get`` (NULL + 8). See README 5.5.
"""
import math
import os

import bpy
from . import resources
from mathutils import Matrix, Vector

_AXES = (((1.0, 0.0, 0.0), (0.0, 1.0, 0.0)),
         ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
         ((0.0, 1.0, 0.0), (0.0, 0.0, 1.0)))

_SEGMENTS = 32
_ARC_POINTS = 17
_SPHERE_SEGMENTS = 24
_SPHERE_RINGS = 12
_SPHERE_ALPHA = 0.18

_MODE_COLORS = {
    "VERT": (1.0, 0.55, 0.1, 1.0),   # vertex: orange
    "EDGE": (0.2, 0.9, 0.3, 1.0),    # edge: green
    "FACE": (0.85, 0.3, 1.0, 1.0),   # face: purple
}

_HANDLE_COLOR = (1.0, 0.45, 0.05, 1.0)
_GRIP_COLOR = (1.0, 1.0, 1.0, 1.0)
_GRIP_COLOR_VERTICAL = (0.2, 0.8, 1.0, 1.0)
_SEL_LINE_COLOR = (0.0, 1.0, 1.0, 1.0)
_SEL_FACE_COLOR = (1.0, 0.85, 0.1, 0.35)
_AXIS_COLOR = (1.0, 0.9, 0.2, 1.0)
_ARC_COLOR = (1.0, 0.6, 0.1, 1.0)
_TEXT_COLOR = (1.0, 0.95, 0.4, 1.0)

# Status card floating next to the brush hand: shows whether the brush is latched
# (double-tap the trigger) and which radius the trigger dial currently selects.
_CARD_COLOR = (0.02, 0.02, 0.02, 1.0)
_CARD_ALPHA = 0.55
_CARD_SIZE = (0.090, 0.040)
_CARD_TEXT_SIZE = 0.0095
_LATCH_COLOR = (1.0, 0.42, 0.05, 1.0)
_IDLE_COLOR = (0.75, 0.78, 0.82, 1.0)
_CARD_TEXT_MAT = "vrtweak_card_text_mat"
_CARD_STATE = {}
# Same labels as core.session.BRUSH_MODE_LABEL; ui/ may not import core/, so the
# user-facing strings live twice on purpose. Keep the three names one family:
# 选择 / 推 / 鼓吸 (鼓 vs 吸 follows from where the tip sits, no fourth mode).
_BRUSH_MODE_TEXT = {
    "select": "选择 / Select",
    "push": "推 / Push",
    "bump": "鼓吸 / Bump",
}

# Putty knife shown in push mode: blade in the local XZ plane, front edge at the
# origin (the tip), body running back along +Z (the controller's backward axis).
_BLADE_WIDTH = 0.044
_BLADE_LENGTH = 0.090
_BLADE_THICKNESS = 0.005
_BLADE_EDGE = 0.003
_BLADE_COLOR = (0.85, 0.93, 1.0, 1.0)
_BLADE_EDGE_COLOR = (1.0, 0.62, 0.12, 1.0)
_BLADE_ALPHA = 0.45

_OBJECTS = {
    "grip": None,
    "brush": None,
    "brush_sphere": None,
    "fallback": None,
    "mask": None,
    "influence": None,
    "stabilized": None,
    "handle": None,
    "blade": None,
    "blade_edge": None,
    "sel_edges": None,
    "sel_faces": None,
    "rot_axis": None,
    "rot_arc": None,
    "rot_arrow": None,
    "rot_text": None,
    "card": None,
    "card_text": None,
}
_MATERIALS = {}
_FONT = None
_FRAME = {"tip": None, "grip": None, "radius": 0.02, "mode": "VERT",
          "vertical": False, "points": (), "lines": (), "tris": ()}


def _font():
    global _FONT
    if _FONT is not None:
        return _FONT
    for path in (
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simhei.ttf",
        "/usr/share/fonts/noto-cjk/NotoSansCJK-Medium.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    ):
        if os.path.exists(path):
            try:
                _FONT = bpy.data.fonts.load(path)
                break
            except Exception:  # noqa: BLE001
                continue
    return _FONT


def _material(name, color, emission=2.0):
    mat = _MATERIALS.get(name)
    if mat is None:
        mat = bpy.data.materials.new(name)
        mat.use_nodes = True
        tree = mat.node_tree
        tree.nodes.clear()
        output = tree.nodes.new("ShaderNodeOutputMaterial")
        emit = tree.nodes.new("ShaderNodeEmission")
        emit.inputs["Strength"].default_value = emission
        tree.links.new(emit.outputs["Emission"], output.inputs["Surface"])
        try:
            mat.surface_render_method = "BLENDED"
        except Exception:  # noqa: BLE001
            try:
                mat.blend_method = "BLEND"
            except Exception:  # noqa: BLE001
                pass
        _MATERIALS[name] = mat
    mat.diffuse_color = color
    tree = mat.node_tree
    if tree is not None:
        emit = next((n for n in tree.nodes if n.bl_idname == "ShaderNodeEmission"), None)
        if emit is not None:
            emit.inputs["Color"].default_value = color
    return mat


def _link(context, obj):
    resources.own(obj)
    context.scene.collection.objects.link(obj)
    obj.hide_select = True
    obj.hide_render = True
    obj.show_in_front = True
    obj.hide_viewport = True
    return obj


def _new_ring(name, bevel, color):
    curve = bpy.data.curves.new(name, "CURVE")
    curve.dimensions = "3D"
    curve.bevel_depth = bevel
    curve.bevel_resolution = 0
    curve.resolution_u = 1
    for _axis in _AXES:
        spline = curve.splines.new("POLY")
        spline.points.add(_SEGMENTS)
    curve.materials.append(_material(name + "_mat", color))
    return bpy.data.objects.new(name, curve)


def _set_ring(obj, center, radius, color):
    if center is None or radius <= 0.0:
        obj.hide_viewport = True
        return
    obj.hide_viewport = False
    obj.location = Vector(center)
    _material(obj.data.materials[0].name, color)
    curve = obj.data
    for spline, (ax, ay) in zip(curve.splines, _AXES):
        points = spline.points
        for index in range(len(points)):
            angle = math.tau * index / _SEGMENTS
            px = (ax[0] * math.cos(angle) + ay[0] * math.sin(angle)) * radius
            py = (ax[1] * math.cos(angle) + ay[1] * math.sin(angle)) * radius
            pz = (ax[2] * math.cos(angle) + ay[2] * math.sin(angle)) * radius
            points[index].co = (px, py, pz, 1.0)
    curve.update_tag()


def _sphere_material(name, color, alpha):
    """Translucent emissive material for the brush ball.

    ``_material`` only wires an Emission node, which is always opaque; the ball
    needs its own Transparent/Emission mix so the mesh under the tip stays
    visible.
    """
    mat = _MATERIALS.get(name)
    rebuild = mat is None or not mat.use_nodes or mat.node_tree is None
    if not rebuild:
        rebuild = not any(node.bl_idname == "ShaderNodeEmission" for node in mat.node_tree.nodes)
    if rebuild:
        mat = mat if mat is not None else bpy.data.materials.new(name)
        mat.use_nodes = True
        tree = mat.node_tree
        tree.nodes.clear()
        output = tree.nodes.new("ShaderNodeOutputMaterial")
        mix = tree.nodes.new("ShaderNodeMixShader")
        transparent = tree.nodes.new("ShaderNodeBsdfTransparent")
        emit = tree.nodes.new("ShaderNodeEmission")
        emit.inputs["Strength"].default_value = 1.8
        tree.links.new(transparent.outputs[0], mix.inputs[1])
        tree.links.new(emit.outputs[0], mix.inputs[2])
        tree.links.new(mix.outputs[0], output.inputs["Surface"])
        try:
            mat.surface_render_method = "BLENDED"
        except Exception:  # noqa: BLE001
            try:
                mat.blend_method = "BLEND"
            except Exception:  # noqa: BLE001
                pass
        try:
            mat.use_backface_culling = False
            mat.show_transparent_back = True
        except Exception:  # noqa: BLE001
            pass
        _MATERIALS[name] = mat
    tree = mat.node_tree
    for node in tree.nodes:
        if node.bl_idname == "ShaderNodeEmission":
            node.inputs["Color"].default_value = color
        elif node.bl_idname == "ShaderNodeMixShader":
            node.inputs["Fac"].default_value = alpha
    mat.diffuse_color = (color[0], color[1], color[2], alpha)
    return mat


def _new_sphere(name, color, alpha):
    """Unit-radius UV sphere; the frame loop only scales the object."""
    verts = [(0.0, 0.0, 1.0)]
    for ring in range(1, _SPHERE_RINGS):
        phi = math.pi * ring / _SPHERE_RINGS
        z = math.cos(phi)
        radius = math.sin(phi)
        for segment in range(_SPHERE_SEGMENTS):
            angle = math.tau * segment / _SPHERE_SEGMENTS
            verts.append((radius * math.cos(angle), radius * math.sin(angle), z))
    verts.append((0.0, 0.0, -1.0))
    last = len(verts) - 1
    faces = []
    for segment in range(_SPHERE_SEGMENTS):
        faces.append((0, 1 + segment, 1 + (segment + 1) % _SPHERE_SEGMENTS))
    for ring in range(_SPHERE_RINGS - 2):
        base = 1 + ring * _SPHERE_SEGMENTS
        nxt = base + _SPHERE_SEGMENTS
        for segment in range(_SPHERE_SEGMENTS):
            following = (segment + 1) % _SPHERE_SEGMENTS
            faces.append((base + segment, nxt + segment, nxt + following, base + following))
    base = 1 + (_SPHERE_RINGS - 2) * _SPHERE_SEGMENTS
    for segment in range(_SPHERE_SEGMENTS):
        following = (segment + 1) % _SPHERE_SEGMENTS
        faces.append((last, base + following, base + segment))
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    mesh.materials.append(_sphere_material(name + "_mat", color, alpha))
    obj = bpy.data.objects.new(name, mesh)
    obj.color = color
    return obj


def _set_sphere(obj, center, radius, color, alpha=_SPHERE_ALPHA):
    if obj is None:
        return
    if center is None or radius <= 0.0:
        obj.hide_viewport = True
        return
    obj.hide_viewport = False
    obj.location = Vector(center)
    obj.scale = (radius, radius, radius)
    _sphere_material(obj.data.materials[0].name, color, alpha)


def _new_mesh(name, color, alpha=False):
    mesh = bpy.data.meshes.new(name)
    mesh.materials.append(_material(name + "_mat", color, 1.0 if alpha else 2.0))
    obj = bpy.data.objects.new(name, mesh)
    if alpha:
        try:
            obj.color = color
        except Exception:  # noqa: BLE001
            pass
    return obj


def _set_edges(obj, lines, color):
    mesh = obj.data
    mesh.clear_geometry()
    if lines:
        verts = [tuple(p) for p in lines]
        edges = [(i, i + 1) for i in range(0, len(verts) - 1, 2)]
        mesh.from_pydata(verts, edges, [])
        _material(mesh.materials[0].name, color)
        obj.hide_viewport = False
    else:
        obj.hide_viewport = True
    mesh.update()


def _set_faces(obj, tris, color):
    mesh = obj.data
    mesh.clear_geometry()
    if tris:
        verts = [tuple(p) for p in tris]
        faces = [(i, i + 1, i + 2) for i in range(0, len(verts) - 2, 3)]
        mesh.from_pydata(verts, [], faces)
        _material(mesh.materials[0].name, color)
        obj.hide_viewport = False
    else:
        obj.hide_viewport = True
    mesh.update()


def _new_poly_curve(name, points_count, bevel, color):
    curve = bpy.data.curves.new(name, "CURVE")
    curve.dimensions = "3D"
    curve.bevel_depth = bevel
    curve.bevel_resolution = 0
    curve.resolution_u = 1
    spline = curve.splines.new("POLY")
    spline.points.add(points_count - 1)
    curve.materials.append(_material(name + "_mat", color))
    return bpy.data.objects.new(name, curve)


def _new_blade(name):
    """Putty-knife blade: thin slab in the local XZ plane, cutting edge at the tip.

    Built once; the frame loop only moves the object. Local +Z runs back towards
    the controller, so the blade sits where the brush ball is. The slab has real
    thickness (and the edge a fat tube) so the knife never vanishes when it is
    seen edge-on, which a single flat quad would do.
    """
    half = _BLADE_WIDTH * 0.5
    thick = _BLADE_THICKNESS * 0.5
    length = _BLADE_LENGTH
    verts = [
        (-half, -thick, 0.0), (half, -thick, 0.0),
        (half, thick, 0.0), (-half, thick, 0.0),
        (-half, -thick, length), (half, -thick, length),
        (half, thick, length), (-half, thick, length),
    ]
    faces = [
        (0, 1, 2, 3), (4, 5, 6, 7),
        (0, 1, 5, 4), (1, 2, 6, 5),
        (2, 3, 7, 6), (3, 0, 4, 7),
    ]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.materials.append(_sphere_material(name + "_mat", _BLADE_COLOR, _BLADE_ALPHA))
    mesh.update()
    return bpy.data.objects.new(name, mesh)


def _new_blade_edge(name):
    """Bright tube along the cutting edge, so the knife reads at arm's length."""
    obj = _new_poly_curve(name, 3, _BLADE_EDGE, _BLADE_EDGE_COLOR)
    half = _BLADE_WIDTH * 0.5
    points = obj.data.splines[0].points
    for index, (x, z) in enumerate(((-half, 0.0), (0.0, -0.004), (half, 0.0))):
        points[index].co = (x, 0.0, z, 1.0)
    obj.data.update_tag()
    return obj


def _set_blade(tip, rotation, visible, grip=None):
    """Park the knife on the brush tip while push mode is active.

    ``rotation`` is the controller grip pose. When the runtime hands us none,
    fall back to pointing the blade from the tip towards the grip, so the knife
    still shows up instead of silently disappearing.
    """
    blade = _OBJECTS.get("blade")
    edge = _OBJECTS.get("blade_edge")
    if blade is None or edge is None:
        return
    if not visible or tip is None:
        blade.hide_viewport = True
        edge.hide_viewport = True
        return
    rot = rotation
    if rot is None and grip is not None:
        back = Vector(grip) - Vector(tip)
        if back.length > 1e-4:
            rot = back.normalized().to_track_quat("Z", "Y")
    if rot is None:
        blade.hide_viewport = True
        edge.hide_viewport = True
        return
    matrix = Matrix.Translation(Vector(tip)) @ rot.to_matrix().to_4x4()
    blade.matrix_world = matrix
    edge.matrix_world = matrix
    blade.hide_viewport = False
    edge.hide_viewport = False


def _new_arrow(name, color):
    verts = [(0.05, 0.0, 0.0), (0.0, 0.016, 0.0), (0.0, -0.008, 0.014), (0.0, -0.008, -0.014)]
    faces = [(0, 1, 2), (0, 2, 3), (0, 3, 1), (1, 3, 2)]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    mesh.materials.append(_material(name + "_mat", color))
    return bpy.data.objects.new(name, mesh)


def _new_text(name, color):
    curve = bpy.data.curves.new(name, "FONT")
    curve.body = ""
    curve.size = 0.045
    font = _font()
    if font is not None:
        try:
            curve.font = font
        except Exception:  # noqa: BLE001
            pass
    curve.materials.append(_material(name + "_mat", color))
    return bpy.data.objects.new(name, curve)


def _new_card(name, color, alpha):
    """Flat rounded-off rectangle in local XY; billboarded by update_card()."""
    half_w, half_h = _CARD_SIZE[0] * 0.5, _CARD_SIZE[1] * 0.5
    verts = [(-half_w, -half_h, 0.0), (half_w, -half_h, 0.0),
             (half_w, half_h, 0.0), (-half_w, half_h, 0.0)]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], [(0, 1, 2, 3)])
    mesh.update()
    mesh.materials.append(_sphere_material(name + "_mat", color, alpha))
    return bpy.data.objects.new(name, mesh)


def _new_card_text(name, color):
    obj = _new_text(name, color)
    curve = obj.data
    curve.size = _CARD_TEXT_SIZE
    curve.align_x = "CENTER"
    curve.align_y = "CENTER"
    return obj


def update_card(position, viewer, latched, radius, brush="select", hint=""):
    """Place the brush card next to the brush hand and face it to the viewer."""
    card = _OBJECTS.get("card")
    text = _OBJECTS.get("card_text")
    if card is None or text is None or position is None:
        return
    position = Vector(position)
    direction = (Vector(viewer) - position) if viewer is not None else Vector((0.0, 0.0, 1.0))
    if direction.length < 1e-5:
        direction = Vector((0.0, 0.0, 1.0))
    rotation = direction.to_track_quat("Z", "Y").to_euler()
    card.location = position
    card.rotation_euler = rotation
    text.location = position + rotation.to_matrix() @ Vector((0.0, 0.0, 0.0012))
    text.rotation_euler = rotation
    card.hide_viewport = False
    text.hide_viewport = False
    # Rebuilding the text body / material every frame would dirty the depsgraph at
    # 20 Hz; only touch them when the state actually changes.
    key = (bool(latched), brush, round(radius * 1000.0, 1), hint)
    if _CARD_STATE.get("key") == key:
        return
    _CARD_STATE["key"] = key
    label = _BRUSH_MODE_TEXT.get(brush, _BRUSH_MODE_TEXT["select"])
    if latched:
        text.data.body = f"{label}\n{radius * 1000.0:.1f} mm"
    else:
        text.data.body = "笔刷关 / OFF"
    if hint:
        text.data.body += "\n" + hint
    _material(_CARD_TEXT_MAT, _LATCH_COLOR if latched else _IDLE_COLOR)


def _hide_rotation():
    for name in ("rot_axis", "rot_arc", "rot_arrow", "rot_text"):
        obj = _OBJECTS.get(name)
        if obj is not None:
            obj.hide_viewport = True


def show_rotation(center, axis, angle_deg, viewer=None):
    """Show the two-hand rotation axis, the swept arc with an arrow, and the angle.

    Call every tick while the two-hand view transform is active; pass
    ``axis=None`` (or a tiny angle) to hide the gizmo again.
    """
    axis_obj = _OBJECTS["rot_axis"]
    if axis_obj is None:
        return
    if axis is None or abs(angle_deg) < 1.0:
        _hide_rotation()
        return

    axis = Vector(axis).normalized()
    center = Vector(center)

    half = 0.19
    line = axis_obj.data.splines[0].points
    line[0].co = tuple(center - axis * half) + (1.0,)
    line[1].co = tuple(center + axis * half) + (1.0,)
    axis_obj.data.update_tag()
    axis_obj.hide_viewport = False

    radius = 0.10
    sweep = math.radians(min(max(abs(angle_deg), 12.0), 160.0))
    u = axis.orthogonal().normalized()
    v = axis.cross(u).normalized()
    arc = _OBJECTS["rot_arc"].data.splines[0].points
    steps = len(arc) - 1
    for index, point in enumerate(arc):
        t = sweep * index / steps
        point.co = tuple(center + (u * math.cos(t) + v * math.sin(t)) * radius) + (1.0,)
    _OBJECTS["rot_arc"].data.update_tag()
    _OBJECTS["rot_arc"].hide_viewport = False

    end = center + (u * math.cos(sweep) + v * math.sin(sweep)) * radius
    tangent = (u * -math.sin(sweep) + v * math.cos(sweep)).normalized()
    arrow = _OBJECTS["rot_arrow"]
    arrow.matrix_world = Matrix.Translation(end) @ tangent.to_track_quat("X", "Z").to_matrix().to_4x4()
    arrow.hide_viewport = False

    text = _OBJECTS["rot_text"]
    text.data.body = f"旋转 {angle_deg:.0f}°"
    anchor = center + Vector((0.0, 0.0, 0.11))
    if viewer is not None:
        anchor = anchor + (Vector(viewer) - center).normalized() * 0.08
        text.rotation_euler = (Vector(viewer) - anchor).to_track_quat("Z", "Y").to_euler()
    text.location = anchor
    text.hide_viewport = False


def hide_rotation():
    _hide_rotation()



def _prune():
    """Forget objects that a file load / cleanup removed from bpy.data."""
    for key, obj in list(_OBJECTS.items()):
        if obj is None:
            continue
        try:
            obj.name
        except ReferenceError:
            _OBJECTS[key] = None


def add(context):
    """Create the overlay objects (called from session.start)."""
    _prune()
    if _OBJECTS["grip"] is not None:
        return
    _OBJECTS["grip"] = _link(context, _new_ring("vrtweak_grip_ring", 0.0011, _GRIP_COLOR))
    _OBJECTS["stabilized"] = _link(context, _new_ring("vrtweak_stable", 0.0004, _GRIP_COLOR))
    _OBJECTS["mask"] = _link(context, _new_mesh("vrtweak_mask", (0.4, 0.1, 1, 1)))
    _OBJECTS["influence"] = _link(context, _new_ring("vrtweak_influence", 0.0005, _GRIP_COLOR))
    _OBJECTS["fallback"] = _link(
        context, _new_sphere("vrtweak_fallback", (0.1, 1, 0.8, 1), 0.9))
    _OBJECTS["fallback"].hide_viewport = True
    _OBJECTS["brush_sphere"] = _link(
        context, _new_sphere("vrtweak_brush_sphere", _MODE_COLORS["VERT"], _SPHERE_ALPHA))
    _OBJECTS["brush"] = _link(context, _new_ring("vrtweak_brush_ring", 0.0016, _MODE_COLORS["VERT"]))
    _OBJECTS["handle"] = _link(context, _new_ring("vrtweak_handle_ring", 0.0009, _HANDLE_COLOR))
    _OBJECTS["blade"] = _link(context, _new_blade("vrtweak_blade"))
    _OBJECTS["blade_edge"] = _link(context, _new_blade_edge("vrtweak_blade_edge"))
    _OBJECTS["sel_edges"] = _link(context, _new_mesh("vrtweak_sel_edges", _SEL_LINE_COLOR))
    _OBJECTS["sel_faces"] = _link(context, _new_mesh("vrtweak_sel_faces", _SEL_FACE_COLOR, alpha=True))
    _OBJECTS["rot_axis"] = _link(context, _new_poly_curve("vrtweak_rot_axis", 2, 0.0018, _AXIS_COLOR))
    _OBJECTS["rot_arc"] = _link(context, _new_poly_curve("vrtweak_rot_arc", _ARC_POINTS, 0.0015, _ARC_COLOR))
    _OBJECTS["rot_arrow"] = _link(context, _new_arrow("vrtweak_rot_arrow", _ARC_COLOR))
    _OBJECTS["rot_text"] = _link(context, _new_text("vrtweak_rot_text", _TEXT_COLOR))
    _OBJECTS["card"] = _link(context, _new_card("vrtweak_brush_card", _CARD_COLOR, _CARD_ALPHA))
    _OBJECTS["card_text"] = _link(
        context, _new_card_text("vrtweak_card_text", _IDLE_COLOR))
    _CARD_STATE.clear()


def update(tip=None, grip=None, radius=0.02, mode="VERT", vertical=False,
           points=(), lines=(), tris=(), latch=False, brush="select",
           tip_rot=None, tip_grip=None, card=None, viewer=None, fallback=None, hint="", influence=0.0,
           stabilized=None, mask_lines=()):
    """Publish one frame (called from session.tick, 20 Hz)."""
    dirty = lines is not _FRAME["lines"] or tris is not _FRAME["tris"]
    _FRAME.update(tip=tip, grip=grip, radius=radius, mode=mode,
                  vertical=vertical, points=points, lines=lines, tris=tris)
    grip_obj = _OBJECTS["grip"]
    if grip_obj is None:
        return
    _set_ring(grip_obj, grip, 0.008, _GRIP_COLOR_VERTICAL if vertical else _GRIP_COLOR)
    mode_color = _MODE_COLORS.get(mode, _MODE_COLORS["VERT"])
    _set_sphere(_OBJECTS["brush_sphere"], tip, radius, mode_color)
    _set_ring(_OBJECTS["stabilized"], stabilized[0] if stabilized else None, radius, _GRIP_COLOR)
    _set_ring(_OBJECTS["influence"], tip if influence else None, influence, _GRIP_COLOR)
    _set_ring(_OBJECTS["brush"], tip, radius, mode_color)
    _set_ring(_OBJECTS["handle"], tip, 0.006, _HANDLE_COLOR)
    _set_blade(tip, tip_rot, brush == "push", tip_grip)
    _set_sphere(_OBJECTS["fallback"], fallback, 0.001, (0.1, 1, 0.8, 1), 0.9)
    if dirty:
        _set_edges(_OBJECTS["mask"], mask_lines, (0.4, 0.1, 1, 1))
        _set_edges(_OBJECTS["sel_edges"], lines, _SEL_LINE_COLOR)
        _set_faces(_OBJECTS["sel_faces"], tris, _SEL_FACE_COLOR)
    update_card(card, viewer, latch, radius, brush, hint)


def reset():
    for obj in _OBJECTS.values():
        if obj is not None:
            obj.hide_viewport = True
    _CARD_STATE.clear()
    _FRAME.update(tip=None, grip=None, radius=0.02, mode="VERT", vertical=False,
                  points=(), lines=(), tris=())
    _hide_rotation()


_OBJECT_NAMES = {
    "grip": "vrtweak_grip_ring",
    "stabilized": "vrtweak_stable",
    "mask": "vrtweak_mask",
    "influence": "vrtweak_influence",
    "fallback": "vrtweak_fallback",
    "brush_sphere": "vrtweak_brush_sphere",
    "brush": "vrtweak_brush_ring",
    "handle": "vrtweak_handle_ring",
    "blade": "vrtweak_blade",
    "blade_edge": "vrtweak_blade_edge",
    "sel_edges": "vrtweak_sel_edges",
    "sel_faces": "vrtweak_sel_faces",
    "rot_axis": "vrtweak_rot_axis",
    "rot_arc": "vrtweak_rot_arc",
    "rot_arrow": "vrtweak_rot_arrow",
    "rot_text": "vrtweak_rot_text",
    "card": "vrtweak_brush_card",
    "card_text": "vrtweak_card_text",
}


def rebind():
    """Re-point cached objects and materials after native undo replaced wrappers."""
    global _FONT
    lookup = bpy.data.objects
    objects = {}
    for key, name in _OBJECT_NAMES.items():
        obj = lookup.get(name)
        if obj is None:
            return False
        objects[key] = obj
    _OBJECTS.update(objects)
    for name in list(_MATERIALS):
        mat = bpy.data.materials.get(name)
        if mat is None:
            del _MATERIALS[name]
        else:
            _MATERIALS[name] = mat
    try:
        if _FONT is not None:
            _FONT.name
    except ReferenceError:
        _FONT = None
    return True


def remove():
    """Delete the overlay objects (called from session cleanup/unregister)."""
    for key, obj in list(_OBJECTS.items()):
        if obj is not None:
            try:
                resources.remove(obj)
            except Exception:  # noqa: BLE001
                pass
            _OBJECTS[key] = None
    reset()


def release_materials(discard=False):
    """Forget shared materials without modifying user-owned copies."""
    if not discard:
        for mat in _MATERIALS.values():
            try:
                if not mat.users and not mat.library:
                    bpy.data.materials.remove(mat)
            except ReferenceError:
                # File reload can invalidate material handles.
                continue
    _MATERIALS.clear()
