"""Isolated onboarding with explicit checks and a single-object export."""
from pathlib import Path
import tempfile
import time

import bpy

from . import mesh, undo

_STATE = {}
STEPS = ("选一个点 / Select one", "拖动 / Drag", "撤销 / Undo", "保存副本 / Save copy")


def active(context):
    return context.scene == _STATE.get("scene")


def start(context):
    if _STATE or context.mode != "OBJECT" or context.scene.vrtweak.running:
        raise RuntimeError("先停止 VR 并进入物体模式 / Stop VR and enter Object Mode")
    original = context.scene
    scene = bpy.data.scenes.new("En-VR 练习 / Practice")
    obj = mesh.practice_cube(scene)
    context.window.scene = scene
    context.view_layer.objects.active = obj
    obj.select_set(True)
    _STATE.update(scene=scene, original=original, obj=obj, step=0, started=time.monotonic(),
                  attempts=[], saved=None, base=[v.co.copy() for v in obj.data.vertices])
    undo.clear()
    mesh.ensure_edit(context)
    mesh.deselect_all(context)


def export(context, path=None):
    if not active(context):
        raise RuntimeError("请先进入练习 / Start practice")
    obj = _STATE["obj"]
    obj.update_from_editmode()
    target = Path(path or Path(tempfile.gettempdir()) / f"EnVR-practice-{time.time_ns()}.blend")
    if target.exists():
        raise FileExistsError(str(target))
    scene = bpy.data.scenes.new("En-VR sample")
    try:
        scene.collection.objects.link(obj)
        bpy.data.libraries.write(str(target), {scene})
    finally:
        bpy.data.scenes.remove(scene)
    _STATE["saved"] = str(target)
    return str(target)


def advance(context, skip=False):
    step = _STATE["step"]
    if not active(context) or step >= len(STEPS):
        return False
    if step == 3 and not skip and not _STATE["saved"]:
        export(context)
    obj = _STATE["obj"]
    verts = list(mesh.bm_for(obj).verts) if obj.mode == "EDIT" else list(obj.data.vertices)
    same = len(verts) == 8 and all((v.co - p).length < 1e-6 for v, p in zip(verts, _STATE["base"]))
    passed = (sum(v.select for v in verts) == 1, not same, same and undo.can_redo(),
              bool(_STATE["saved"]))[step]
    _STATE["attempts"].append((step, round(time.monotonic() - _STATE["started"], 2), passed, skip))
    if passed or skip:
        _STATE["step"] += 1
    return passed or skip


def finish(context):
    if context.scene.vrtweak.running or not active(context):
        raise RuntimeError("请先停止练习 VR / Stop practice VR")
    mesh.leave_edit(context)
    context.window.scene = _STATE["original"]
    undo.clear()
    _STATE.clear()
