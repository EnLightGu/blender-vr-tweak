# SPDX-License-Identifier: GPL-3.0-or-later
"""VR-local undo stack.

Snapshots are bmesh vertex coordinates, never obj.data.copy(): in edit mode
that copy is stale (P0 benchmark). Topology snapshots will use bm.to_mesh().
"""
import bpy

from . import mesh

_LIMIT = 50
_BUDGET = 128 * 1024 * 1024
# Conservative estimates for Python maps, handles and two copied vectors.
_VERTEX_BYTES = 512
_OBJECT_BYTES = 2048
_STATE = {"commits": 0}
_undo = []
_redo = []


def clear():
    _undo.clear()
    _redo.clear()


def history_bytes():
    return sum(entry[3] for stack in (_undo, _redo) for entry in stack)


def estimate_topology(bm):
    """Lower bound for a pair of plain geometry snapshots, excluding custom layers."""
    loops = sum(len(face.verts) for face in bm.faces)
    return 2 * (len(bm.verts) * 12 + len(bm.edges) * 8 + len(bm.faces) * 8 + loops * 8)


def push_base(context, base_map):
    """Store before/after coordinates for any vertex edit."""
    before = {}
    after = {}
    shapes = {}
    targets = base_map.targets(context)
    base_map.closed = True
    if not targets:
        return False
    for obj in targets:
        base = base_map.get(obj.name)
        if not base:
            continue
        bm = mesh.bm_for(obj)
        bm.verts.ensure_lookup_table()
        if any(i < 0 or i >= len(bm.verts) for i in base):
            clear()
            return
        changed = [i for i, v in base.items() if v != bm.verts[i].co]
        if not changed:
            continue
        before[obj.name] = {i: base[i].copy() for i in changed}
        # Never write through cached handles. They only detect deletion and index reuse.
        refs = {i: bm.verts[i] for i in before[obj.name]}
        shapes[obj.name] = (mesh.edit_version(obj, bm), bm, refs)
        after[obj.name] = {
            i: bm.verts[i].co.copy()
            for i in before[obj.name]
        }
    if any(before.values()):
        size = sum(_OBJECT_BYTES + _VERTEX_BYTES * len(coords) for coords in before.values())
        _redo.clear()
        _undo.append((shapes, before, after, size))
        _STATE["commits"] += 1
        total = history_bytes()
        while len(_undo) > 1 and (len(_undo) > _LIMIT or total > _BUDGET):
            total -= _undo.pop(0)[3]
        if total > _BUDGET:
            print("撤销预算不足，仅保留最新操作 / Undo budget exceeded, kept latest edit")
        return True
    return False


def push_translate(context, translate):
    return push_base(context, translate.base)


def _apply(data, shapes):
    pending = []
    changed = False
    for obj_name, coords in data.items():
        obj = bpy.data.objects.get(obj_name)
        if obj is None or obj.type != "MESH" or obj.mode != "EDIT":
            return False
        bm = mesh.bm_for(obj)
        bm.verts.ensure_lookup_table()
        version, owner, refs = shapes[obj_name]
        if not owner.is_valid or version != mesh.edit_version(obj, bm) or any(
            not ref.is_valid or bm.verts[i] != ref for i, ref in refs.items()
        ):
            clear()
            return False
        pending.append((obj, bm, coords))
    for obj, bm, coords in pending:
        for index, co in coords.items():
            vert = bm.verts[index]
            if vert.is_valid:
                vert.co = co.copy()
                changed = True
        mesh.update(obj)
    return changed


def undo(context):
    if not _undo:
        return False
    shapes, before, after, _size = _undo[-1]
    if _apply(before, shapes):
        _redo.append(_undo.pop())
        return True
    return False


def redo(context):
    if not _redo:
        return False
    shapes, before, after, _size = _redo[-1]
    if _apply(after, shapes):
        _undo.append(_redo.pop())
        return True
    return False


def can_undo():
    return bool(_undo)


def can_redo():
    return bool(_redo)
