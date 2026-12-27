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

import tempfile

with tempfile.TemporaryDirectory() as tmp:
    path = str(Path(tmp) / "linked.blend")
    obj["_en_vr_helper"] = True
    bpy.data.libraries.write(path, {obj})
    with bpy.data.libraries.load(path, link=True) as (data, linked):
        linked.objects = data.objects
    target = linked.objects[0]
    ctx.scene.collection.objects.link(target)
    ctx.view_layer.update()
    ctx.view_layer.objects.active = target
    target.select_set(True)
    assert any("Make local copy" in issue for issue in api.diagnostics())
    session._purge_stale_objects()
    assert target.library and target.name in ctx.scene.objects
    ctx.view_layer.objects.active = obj
    target.select_set(False)
    assert not any("Make local copy" in issue for issue in api.diagnostics())
    print("LINKED_OK")

    assert bpy.ops.vrtweak.model(operation="BOX") == {"FINISHED"}
    base = ctx.object
    bm = mesh.bm_for(base)
    bm.loops.layers.uv.new("UVMap")
    base.data.materials.append(bpy.data.materials.new("metal"))
    mesh.deselect_all(ctx)
    next(e for e in bm.edges if abs(e.calc_length()-0.1)<1e-6).select_set(True)

    session.panel.add(ctx)
    session.overlay.add(ctx)
    session._ensure_hud(ctx)
    assert session.panel._OBJECTS["root"] is not None
    assert session.panel._ALL_OBJECTS
    assert session.overlay._OBJECTS["brush_sphere"] is not None
    assert session._STATE["hud"] is not None
    bpy.ops.ed.undo_push(message="Box")
    api.model("CUT", segments=1, slide=0.6, apply=True)
    mesh.deselect_all(ctx)
    bm = mesh.bm_for(ctx.object)
    top = [f for f in bm.faces if f.normal.z > 0.9]
    assert len(top) == 2
    min(top, key=lambda f: f.calc_area()).select_set(True)
    bpy.ops.ed.undo_push(message="Cut")
    api.model("REGION", amount=40, apply=True)
    mesh.deselect_all(ctx)
    bm = mesh.bm_for(ctx.object)
    max(bm.faces, key=lambda f: f.calc_center_median().z).select_set(True)
    bpy.ops.ed.undo_push(message="Raise")
    result = api.model("RECESS", amount=4, depth=2, apply=True)
    assert all(abs(x-y)<0.001 for x,y in zip(result["size_mm"], (100,60,50)))
    report = api.model("CHECK")
    print(report)
    assert not any(report[k] for k in ("duplicates","zero_area","non_manifold","inconsistent"))
    name = ctx.object.name
    base_name = base.name
    bpy.ops.ed.undo_push(message="Recess")

    protected_object = ctx.object
    protected_bm = mesh.bm_for(protected_object)
    protected_counts = (len(protected_bm.verts), len(protected_bm.faces))
    protected_scene = {item.name: item.as_pointer() for item in ctx.scene.objects}
    ctx.scene.vrtweak.running = True
    try:
        preview = api.model("CHECK")
        assert isinstance(preview, dict) and preview.get("inspect") is True
        try:
            api.model("RECESS", amount=4, depth=2, apply=True)
        except RuntimeError as exc:
            assert "先停止 VR 再建立副本 / Stop VR before publishing" in str(exc)
        else:
            raise AssertionError("Publishing while VR is running must be rejected")
        assert ctx.object == protected_object
        after_bm = mesh.bm_for(ctx.object)
        assert (len(after_bm.verts), len(after_bm.faces)) == protected_counts
        assert {item.name: item.as_pointer() for item in ctx.scene.objects} == protected_scene
    finally:
        ctx.scene.vrtweak.running = False
    assert ctx.scene.vrtweak.running is False

    def _check_ui_alive():
        panel_root = session.panel._OBJECTS["root"]
        brush_sphere = session.overlay._OBJECTS["brush_sphere"]
        assert panel_root is not None
        assert session.panel._ALL_OBJECTS
        assert brush_sphere is not None
        ui_objects = [panel_root, brush_sphere]
        ui_objects.extend(session.panel._ALL_OBJECTS)
        ui_objects.extend(item for item in session.panel._OBJECTS.values() if item is not None)
        ui_objects.extend(item for item in session.overlay._OBJECTS.values() if item is not None)
        for item in ui_objects:
            assert item is not None
            assert item.name in ctx.scene.objects
            assert session.resources.owned(item)
        hud = session._STATE["hud"]
        assert hud is not None
        assert hud.name in ctx.scene.objects
        assert session.panel.update(ctx, Vector((0, 0, 1.5)), Vector((0, 0, 1)), Quaternion(),
                                    None, None, False, False, {}) == {"hover": False, "clicked": None}
        assert session.overlay.update(tip=Vector((0, 0, 0)), grip=Vector((0, 0, 0)),
                                      radius=0.01, mode="VERT", brush="select") is None
        selection = session._refresh_selection(ctx)
        assert len(selection) == 3
        assert all(isinstance(part, list) for part in selection)
        assert isinstance(api.status(), dict)
        assert isinstance(api.diagnostics(), list)

    def _check_history_state(expected_vertices):
        assert ctx.object is not None
        assert ctx.object.data is not None
        assert mesh.objects_in_edit(ctx) == [ctx.object]
        assert len(mesh.bm_for(ctx.object).verts) == expected_vertices
        _check_ui_alive()
        assert ctx.window_manager.xr_session_state is None
        assert addon.actions.session_pre in bpy.app.handlers.xr_session_start_pre
        assert bpy.app.handlers.xr_session_start_pre.count(addon.actions.session_pre) == 1
        assert addon.mesh.external_updates in bpy.app.handlers.depsgraph_update_post
        assert bpy.app.handlers.depsgraph_update_post.count(addon.mesh.external_updates) == 1
        assert addon._on_native_history in bpy.app.handlers.undo_pre
        assert bpy.app.handlers.undo_pre.count(addon._on_native_history) == 1
        assert addon._on_native_history in bpy.app.handlers.redo_pre
        assert bpy.app.handlers.redo_pre.count(addon._on_native_history) == 1
        assert addon.actions.ready() is False
        assert session.actions is addon.actions
        assert addon.undo.can_undo() is False
        assert session._STATE["grabbing"] is False
        assert session._STATE["sculpt"] is None

    for count in (16, 12, 8):
        assert "FINISHED" in bpy.ops.ed.undo()
        _check_history_state(count)
    for count in (12, 16, 24):
        assert "FINISHED" in bpy.ops.ed.redo()
        _check_history_state(count)
    print("HISTORY_OK")
    session._cleanup(ctx)
    assert not any(item.name.startswith("vrtweak_") for item in ctx.scene.objects)
    base = bpy.data.objects[base_name]
    mesh.leave_edit(ctx)
    assert len(base.data.vertices) == 8
    assert ctx.object.data.materials[0].name == "metal" and ctx.object.data.uv_layers.get("UVMap")
    saved = str(Path(tmp) / "bracket.blend")
    session.save_project(saved)
    bpy.ops.wm.open_mainfile(filepath=saved)
    assert ctx.object.name == name
    assert all(abs(a-b)<1e-6 for a,b in zip(ctx.object.dimensions, (0.1,0.06,0.05)))
    assert ctx.object.data.materials[0].name == "metal" and ctx.object.data.uv_layers.get("UVMap")
    assert not any(item.name.startswith("vrtweak_") for item in bpy.data.objects)

    source = ctx.object
    source.modifiers.new("Bevel", "BEVEL")
    source.constraints.new("LIMIT_LOCATION")
    source.keyframe_insert("location", frame=1)
    assert len(source.modifiers) == 1 and source.modifiers[0].type == "BEVEL"
    assert len(source.constraints) == 1 and source.constraints[0].type == "LIMIT_LOCATION"
    assert source.animation_data is not None and source.animation_data.action is not None
    mesh.ensure_edit(ctx)
    mesh.deselect_all(ctx)
    bm = mesh.bm_for(ctx.object)
    bm.faces.ensure_lookup_table()
    max((face for face in bm.faces if not face.hide), key=lambda face: face.calc_area()).select_set(True)
    published = api.model("REGION", amount=1, apply=True)
    assert "object" in published
    copy = ctx.object
    assert copy is not None and copy != source
    assert len(copy.modifiers) == 0
    assert len(copy.constraints) == 0
    assert copy.animation_data is None or copy.animation_data.action is None
    assert [mat.name for mat in copy.data.materials] == [mat.name for mat in source.data.materials]
    assert any(mat.name == "metal" for mat in copy.data.materials)
    assert len(source.modifiers) == 1 and source.modifiers[0].type == "BEVEL"
    assert len(source.constraints) == 1 and source.constraints[0].type == "LIMIT_LOCATION"
    assert source.animation_data is not None and source.animation_data.action is not None
    print("ISOLATION_OK")
print("BRACKET_OK")
