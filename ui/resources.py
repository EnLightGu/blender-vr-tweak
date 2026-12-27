"""Session-local ownership. Duplicated ID properties do not grant ownership."""
import bpy

_STATE = {"objects": set(), "data": {}, "timers": set()}


def own(obj):
    obj["_en_vr_helper"] = True
    _STATE["objects"].add(obj.session_uid)
    if obj.data is not None:
        _STATE["data"][obj.data.session_uid] = obj.data


def owned(obj):
    return not obj.library and obj.session_uid in _STATE["objects"]


def remove(obj):
    if owned(obj):
        _STATE["objects"].discard(obj.session_uid)
        bpy.data.objects.remove(obj, do_unlink=True)


def expire(obj):
    def finish():
        _STATE["timers"].discard(finish)
        try:
            remove(obj)
        except ReferenceError:
            # The user may already have deleted the temporary object.
            pass

    _STATE["timers"].add(finish)
    bpy.app.timers.register(finish, first_interval=2.0)


def clear():
    for callback in _STATE["timers"]:
        if bpy.app.timers.is_registered(callback):
            bpy.app.timers.unregister(callback)
    for obj in list(bpy.data.objects):
        remove(obj)
    for data in _STATE["data"].values():
        try:
            if not data.users and not data.library:
                collection = bpy.data.meshes if isinstance(data, bpy.types.Mesh) else bpy.data.curves
                collection.remove(data)
        except ReferenceError:
            # Some panel objects release their data during removal.
            continue
    reset()


def refresh():
    """Re-point cached data blocks after native undo/redo replaced wrappers."""
    for obj in bpy.data.objects:
        if owned(obj) and obj.data is not None:
            _STATE["data"][obj.data.session_uid] = obj.data
    for key in list(_STATE["data"]):
        try:
            _STATE["data"][key].name
        except ReferenceError:
            del _STATE["data"][key]


def reset():
    for value in _STATE.values():
        value.clear()
