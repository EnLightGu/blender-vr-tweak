# SPDX-License-Identifier: GPL-3.0-or-later
"""P0/P1 session: XR input, tip brush, select + move + undo.

All geometry writes go through bmesh (mesh.py); undo stores bmesh coordinates.
"""
from collections import deque
import math
import statistics
import os
import tempfile
import time

import bpy
from mathutils import Matrix, Quaternion, Vector

from ..ui import overlay, panel, resources
from ..xr import actions, tip
from . import mesh, practice, undo

LOG_PATH = os.path.join(tempfile.gettempdir(), "vrtweak-input.log")

# The brush has exactly two states: off (the tip never touches the mesh) and on
# (the tip works continuously, no trigger needed). A double tap of the right
# trigger flips it; while the trigger is held the radius dials instead.
BRUSH_TAP_ON = 0.70          # tap detection needs a decisive press ...
BRUSH_TAP_OFF = 0.35         # ... and a decisive release (hysteresis)
BRUSH_LATCH_TAP = 0.30       # a press shorter than this counts as a tap (seconds)
BRUSH_LATCH_GAP = 0.40       # two taps within this window toggle the brush
BRUSH_DIAL_DELAY = 0.30      # a press must outlive a tap before it dials the radius
BRUSH_DIAL_MIN = 0.003       # radius at zero travel (released)
BRUSH_DIAL_MAX = 0.020       # radius at full travel (pressed)
BRUSH_PAINT_STEP = 0.0015    # repaint a live stroke only after this much tip travel

# R3 cycles what the tip does. 鼓 and 吸 are one mode: the side of the surface the
# tip is on picks the direction, so there is nothing to switch by hand.
BRUSH_MODES = ("select", "push", "bump")
BRUSH_MODE_LABEL = {
    "select": "选择 / Select",
    "push": "推 / Push",
    "bump": "鼓吸 / Bump",
}
SCULPT_STEP = 0.0008         # metres of normal displacement per 20 Hz frame


_STATE = {
    "timer": None,
    "trace": deque(maxlen=1200),
    "samples": deque(maxlen=600),
    "sample_start": None,
    "last": 0.0,
    "brush_latch": False,
    "brush_mode": "select",
    "sculpt": None,
    "tap_armed": False,
    "trigger_down_at": 0.0,
    "last_tap_at": 0.0,
    "paint_tip": None,
    "paint_radius": 0.0,
    "squeeze_r": False,
    "squeeze_l": False,
    "grabbing": False,
    "grab_start": None,
    "translate": None,
    "turn_armed": True,
    "stick_click_l": False,
    "stick_click_r": False,
    "tracking_lost": False,
    "pinch": None,
    "smoothing": False,
    "smooth_base": None,
    "a_click": False,
    "b_click": False,
    "x_click": False,
    "hud": None,
    "preselect": None,
    "sel": ((), (), ()),
    "sel_t": 0.0,
    "mode_name": "VERT",
    "panel_visible": True,
    "ui_hover": False,
    "y_click": False,
    "view_placed": False,
    "ensure_t": 0.0,
    "ensure_tries": 0,
    "debug": None,
    "not_running": 0,
}



def _ensure_hud(context):
    if _STATE["hud"] is not None:
        return _STATE["hud"]
    try:
        curve = bpy.data.curves.new("vrtweak_hud", "FONT")
        curve.body = ""
        curve.size = 0.045
        for font_path in (
            "/usr/share/fonts/noto-cjk/NotoSansCJK-Medium.ttc",
            "C:/Windows/Fonts/msyh.ttc",
            "C:/Windows/Fonts/msyhbd.ttc",
            "C:/Windows/Fonts/simhei.ttf",
        ):
            if os.path.exists(font_path):
                try:
                    curve.font = bpy.data.fonts.load(font_path)
                    break
                except Exception:  # noqa: BLE001
                    continue
        obj = bpy.data.objects.new("vrtweak_hud", curve)
        obj.hide_select = True
        obj.hide_render = True
        resources.own(obj)
        context.scene.collection.objects.link(obj)
        _STATE["hud"] = obj
        return obj
    except Exception:  # noqa: BLE001
        return None


def _update_hud(context, text, tint=(1.0, 1.0, 1.0, 1.0)):
    obj = _STATE["hud"]
    if obj is None:
        return
    try:
        obj.data.body = text
        obj.data.materials.clear()
        mat = overlay._material("vrtweak_hud_mat", tint)
        obj.data.materials.append(mat)
        state = context.window_manager.xr_session_state
        loc = Vector(state.viewer_pose_location)
        rot = Quaternion(state.viewer_pose_rotation)
        forward = rot @ Vector((0.0, 0.0, -1.0))
        right = rot @ Vector((1.0, 0.0, 0.0))
        up = rot @ Vector((0.0, 1.0, 0.0))
        obj.location = loc + forward * 0.6 - right * 0.22 + up * 0.16
        obj.rotation_euler = (loc - obj.location).to_track_quat("Z", "Y").to_euler()
    except Exception:  # noqa: BLE001
        pass


def _remove_hud():
    obj, _STATE["hud"] = _STATE["hud"], None
    if obj is not None:
        try:
            resources.remove(obj)
        except Exception:  # noqa: BLE001
            pass


def _stick(context, hand):
    """Stick vector with the per-axis panel inversion applied."""
    x, y = actions.vector(context, "stick", hand)
    settings = context.scene.vrtweak
    if actions.session_pre not in bpy.app.handlers.xr_session_start_pre:
        bpy.app.handlers.xr_session_start_pre.append(actions.session_pre)
    if settings.invert_stick_x:
        x = -x
    if settings.invert_stick_y:
        y = -y
    return Vector((x, y))


def _move_speed(context, state):
    """User speed scaled like Blender's own VR fly navigation."""
    settings = context.scene.vrtweak
    scale = 1.0
    try:
        scale = float(state.navigation_scale)
    except Exception:  # noqa: BLE001
        pass
    try:
        scale *= float(context.window_manager.xr_session_settings.base_scale)
    except Exception:  # noqa: BLE001
        pass
    return settings.move_speed * max(0.05, min(10.0, scale))


def _stick_delta(rotation, stick, dt, speed):
    amount = Vector((stick[0], stick[1]))
    magnitude = amount.length
    if magnitude <= 0.15:
        return Vector()
    forward = rotation @ Vector((0.0, 0.0, -1.0))
    forward.z = 0.0
    if forward.length < 1e-6:
        right = rotation @ Vector((1.0, 0.0, 0.0))
        right.z = 0.0
        if right.length < 1e-6:
            return Vector()
        forward = Vector((0.0, 0.0, 1.0)).cross(right.normalized())
    forward.normalize()
    right = forward.cross(Vector((0.0, 0.0, 1.0)))
    strength = (min(magnitude, 1.0) - 0.15) / 0.85
    amount *= strength / magnitude
    return (right * amount.x + forward * amount.y) * min(max(dt, 0.0), 0.1) * speed


def _turn(state, angle_deg):
    turn = Quaternion(Vector((0.0, 0.0, 1.0)), math.radians(angle_deg))
    offset = Vector(state.navigation_location)
    pivot = Vector(state.viewer_pose_location)
    relative = pivot - offset
    state.navigation_location = offset + relative - turn @ relative
    state.navigation_rotation = turn @ Quaternion(state.navigation_rotation)


def _navigate(context, state, dt):
    settings = context.scene.vrtweak
    stick = _stick(context, 0)
    speed = _move_speed(context, state)
    rotation = Quaternion(state.viewer_pose_rotation)
    if settings.vertical_move:
        right = rotation @ Vector((1.0, 0.0, 0.0))
        right.z = 0.0
        if right.length > 1e-6:
            right.normalize()
        strength = min(stick.length, 1.0) - 0.15
        amount = (max(strength, 0.0) / 0.85) if stick.length > 0.15 else 0.0
        name = stick.normalized() if stick.length > 1e-6 else Vector((0.0, 0.0))
        delta = (right * name.x + Vector((0.0, 0.0, 1.0)) * name.y) * amount * dt * speed
    else:
        delta = _stick_delta(rotation, stick, dt, speed)
    if delta.length:
        state.navigation_location = Vector(state.navigation_location) + delta
    # Right stick Y: pitch the world around the right controller, not around the
    # head: w' = P + q * (w - P) with P = right hand grip position.
    pitch_stick = _stick(context, 1).y
    if abs(pitch_stick) > 0.15:
        angle = math.radians(settings.turn_angle) * pitch_stick * dt * 2.5
        pivot = Vector(actions.pose(context, 1)[0] or state.viewer_pose_location)
        right_axis = rotation @ Vector((1.0, 0.0, 0.0))
        pitch_q = Quaternion(right_axis, angle)
        nav_rot = Quaternion(state.navigation_rotation)
        nav_loc = Vector(state.navigation_location)
        state.navigation_rotation = pitch_q @ nav_rot
        state.navigation_location = pivot + pitch_q @ (nav_loc - pivot)
    turn_stick = _stick(context, 1).x
    if abs(turn_stick) > 0.65:
        if _STATE["turn_armed"]:
            _STATE["turn_armed"] = False
            _turn(state, -math.copysign(settings.turn_angle, turn_stick))
    else:
        _STATE["turn_armed"] = True


def _is_running(context):
    try:
        return bpy.types.XrSessionState.is_running(context)
    except Exception:  # noqa: BLE001
        return False


def diagnostics(context):
    """Read-only preflight repeated on each panel redraw, including after reconnect."""
    issues = []
    active = context.view_layer.objects.active
    if not active or active.type != "MESH" or not active.select_get() or resources.owned(active):
        issues.append("选中网格 / Select a mesh")
    elif not mesh.editable_target(active):
        issues.append("只读，请建立本地副本 / Make local copy")
    if not getattr(bpy.app.build_options, "xr_openxr", True):
        issues.append("需支持 OpenXR 的 Blender / OpenXR build required")
    elif not _is_running(context):
        issues.append("请先连接头显并打开运行时 / Start XR runtime")
    else:
        if not actions.ready():
            issues.append("输入未就绪 / Reconnect controllers")
        for hand, label in enumerate(("左手 / Left", "右手 / Right")):
            if actions.pose(context, hand)[0] is None or actions.aim_pose(context, hand)[0] is None:
                issues.append(label + " · 检查追踪 / Check tracking")
    return issues


def _toggle(context):
    area = getattr(context, "area", None)
    if area is None or area.type != "VIEW_3D":
        area = next((a for a in context.screen.areas if a.type == "VIEW_3D"), None)
    if area is None:
        raise RuntimeError("Open a 3D view first")
    region = next((r for r in area.regions if r.type == "WINDOW"), None)
    window = getattr(context, "window", None) or bpy.context.window
    result = None
    try:
        with bpy.context.temp_override(window=window, area=area, region=region):
            result = bpy.ops.wm.xr_session_toggle()
            if "CANCELLED" in result:
                raise RuntimeError("检查头显和运行时 / Check headset and OpenXR runtime")
    except Exception as exc:  # noqa: BLE001
        result = f"EXC {exc!r}"
        raise
    finally:
        try:
            with open(LOG_PATH + ".toggle", "a", encoding="utf-8") as fh:
                fh.write("%.1f result=%s running=%s mode=%s\n" % (
                    time.time(), result, _is_running(bpy.context), bpy.context.mode))
        except Exception:  # noqa: BLE001
            pass
    return result


def _cleanup(context):
    mesh.cache_queries(False)
    if _STATE["grabbing"] and _STATE["translate"] is not None:
        try:
            _STATE["translate"].cancel(context)
        except Exception:  # noqa: BLE001
            pass
    pinch = _STATE.get("pinch")
    if pinch and pinch["handler"] is not None:
        pinch["handler"].base.cancel(context)
    if _STATE.get("smooth_base"):
        _STATE["smooth_base"].cancel(context)
    _STATE.update(grabbing=False, translate=None, pinch=None, smoothing=False, smooth_base=None)
    if _STATE["timer"] is not None:
        try:
            bpy.app.timers.unregister(_STATE["timer"])
        except Exception:  # noqa: BLE001
            pass
        _STATE["timer"] = None
    _end_sculpt(context)
    invalidate_edits()
    panel.remove()
    overlay.remove()
    _remove_hud()
    _remove_debug()
    _remove_axis_cube()
    resources.clear()
    overlay.release_materials()
    actions.reset()
    try:
        context.scene.vrtweak.running = False
    except Exception:  # noqa: BLE001
        pass


def _purge_stale_objects():
    """Only delete marked helpers left by an earlier session."""
    for obj in list(bpy.data.objects):
        if resources.owned(obj):
            try:
                resources.remove(obj)
            except Exception:  # noqa: BLE001
                pass
    # A deleted object can still be the active one, which breaks mode_set and XR ops.
    try:
        active = bpy.context.view_layer.objects.active
        if active is None or resources.owned(active):
            candidate = next(
                (o for o in bpy.context.scene.objects
                 if o.type == "MESH" and not resources.owned(o)),
                None,
            )
            bpy.context.view_layer.objects.active = candidate
    except Exception:  # noqa: BLE001
        pass




def _remove_debug():
    obj = _STATE.get("debug")
    _STATE["debug"] = None
    if obj is None:
        return
    try:
        data = obj.data
        resources.remove(obj)
        if data is not None and data.users == 0:
            bpy.data.curves.remove(data)
    except Exception:  # noqa: BLE001
        pass


def _ensure_debug(context):
    if _STATE.get("debug") is not None:
        return _STATE["debug"]
    try:
        curve = bpy.data.curves.new("vrtweak_debug", "FONT")
        curve.size = 0.010
        curve.align_x = "LEFT"
        curve.align_y = "TOP"
        curve.space_line = 0.9
        for font_path in ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf"):
            if os.path.exists(font_path):
                try:
                    curve.font = bpy.data.fonts.load(font_path)
                except Exception:  # noqa: BLE001
                    pass
                break
        curve.materials.append(overlay._material("vrtweak_debug_mat", (1.0, 1.0, 1.0, 1.0), 1.0))
        obj = bpy.data.objects.new("vrtweak_debug", curve)
        resources.own(obj)
        context.scene.collection.objects.link(obj)
        obj.hide_select = True
        obj.hide_render = False
        obj.show_in_front = True
        obj.rotation_mode = "QUATERNION"
        _STATE["debug"] = obj
        return obj
    except Exception:  # noqa: BLE001
        return None


def _update_debug(context, lines, state):
    """Pin the debug text to the top-left of the viewer's field of view."""
    obj = _STATE.get("debug") or _ensure_debug(context)
    if obj is None or state is None:
        return
    try:
        rot = Quaternion(state.viewer_pose_rotation)
        loc = Vector(state.viewer_pose_location)
        forward = rot @ Vector((0.0, 0.0, -1.0))
        right = rot @ Vector((1.0, 0.0, 0.0))
        up = rot @ Vector((0.0, 1.0, 0.0))
        obj.data.body = "\n".join(lines)
        obj.location = loc + forward * 1.0 + right * (-0.55) + up * 0.32
        obj.rotation_quaternion = rot
        obj.hide_viewport = False
    except Exception:  # noqa: BLE001
        pass

def _register_xr_handler():
    """Loading a .blend clears Python XR handlers, so register it again on start."""
    try:
        if actions.session_pre not in bpy.app.handlers.xr_session_start_pre:
            bpy.app.handlers.xr_session_start_pre.append(actions.session_pre)
    except Exception:  # noqa: BLE001
        pass


def _begin(context):
    settings = context.scene.vrtweak
    try:
        context.window_manager.xr_session_settings.controller_draw_style = "LIGHT"
    except Exception:  # noqa: BLE001
        pass
    for suffix in (".hb", ".err"):
        try:
            os.remove(LOG_PATH + suffix)
        except OSError:
            pass
    # panel.add() first: it purges marked helper objects (stale data
    # from an earlier session). Running it after overlay.add() used to delete the
    # brush ring / highlight that had just been created, so nothing was ever
    # drawn at the controller tip.
    panel.add(context)
    overlay.add(context)
    _ensure_hud(context)
    _ensure_debug(context)
    _ensure_axis_cube(context)
    _STATE.update({
        "last": 0.0,
        "brush_latch": False,
        "brush_mode": "select",
        "sculpt": None,
        "tap_armed": False,
        "trigger_down_at": 0.0,
        "last_tap_at": 0.0,
        "stick_click_l": False,
        "stick_click_r": False,
        "paint_tip": None,
        "paint_radius": 0.0,
        "squeeze_r": False,
        "squeeze_l": False,
        "grabbing": False,
        "grab_start": None,
        "translate": None,
        "view_placed": False,
        "ensure_tries": 0,
        "started_at": time.time(),
    })
    _STATE["tracking_lost"] = False
    _STATE["trigger_owner"] = None
    _STATE["trace"].clear()
    _STATE["samples"].clear()
    _STATE["sample_start"] = None
    mesh.cache_queries(True)
    _STATE["timer"] = tick
    bpy.app.timers.register(tick, first_interval=0.05)
    settings.running = True
    settings.status = "运行中 / running"


def _restart_session():
    """Reopen the XR session so that xr_session_start_pre runs again."""
    context = bpy.context
    try:
        _register_xr_handler()
        actions.reset()
        _toggle(context)
        _begin(context)
    except Exception as exc:  # noqa: BLE001
        context.scene.vrtweak.status = f"重启失败 / restart failed: {exc}"
    return None


def start(context):
    if bpy.app.timers.is_registered(tick) or bpy.app.timers.is_registered(_restart_session):
        return
    overlay.remove()
    panel.remove()
    _purge_stale_objects()
    settings = context.scene.vrtweak
    undo.clear()
    with open(LOG_PATH, "w", encoding="utf-8") as handle:
        handle.write("# vrtweak input log\n")
    actions.reset()
    _register_xr_handler()
    running = _is_running(context)
    if running and actions.ready():
        _begin(context)          # already healthy: just attach
        if not mesh.try_enter_edit(context):
            settings.status = "view only / 仅查看（左Y → 编辑）"
        return
    if running:
        # A stale session was opened by something else: the action set can only be
        # built in xr_session_start_pre, so close and reopen it (about half a second).
        settings.status = "重启连接 / reopening session"
        try:
            _toggle(context)
        except Exception:  # noqa: BLE001
            pass
        bpy.app.timers.register(_restart_session, first_interval=0.6)
        return
    _toggle(context)
    _begin(context)
    # Edit mode only after the session exists: switching mode first made the XR
    # toggle return without opening a session.
    if not mesh.try_enter_edit(context):
        settings.status = "view only / 仅查看（左Y → 编辑）"


def stop(context):
    was_active = _STATE["timer"] is not None or _is_running(context)
    if bpy.app.timers.is_registered(_restart_session):
        bpy.app.timers.unregister(_restart_session)
    _cleanup(context)
    if _is_running(context):
        try:
            _toggle(context)
        except Exception:  # noqa: BLE001
            pass
    if was_active:
        mesh.leave_edit(context)
    try:
        context.scene.vrtweak.status = "stopped"
    except Exception:  # noqa: BLE001
        pass


def _toast(text):
    """Spawn a short-lived text object in front of the viewer."""
    try:
        context = bpy.context
        scene = context.scene
        curve = bpy.data.curves.new("vrtweak_toast", "FONT")
        curve.body = text
        curve.size = 0.06
        obj = bpy.data.objects.new("vrtweak_toast", curve)
        resources.own(obj)
        scene.collection.objects.link(obj)
        state = context.window_manager.xr_session_state
        loc = Vector(state.viewer_pose_location)
        rot = Quaternion(state.viewer_pose_rotation)
        forward = rot @ Vector((0.0, 0.0, -1.0))
        up = rot @ Vector((0.0, 1.0, 0.0))
        obj.location = loc + forward * 0.55 + up * 0.12
        obj.rotation_euler = (loc - obj.location).to_track_quat("Z", "Y").to_euler()

        resources.expire(obj)
    except Exception:  # noqa: BLE001
        pass


def _dial_radius(travel):
    """Map trigger travel (0 = released, 1 = pressed) to a brush radius.

    Linear across the 3-20 mm band; values snap to 0.5 mm so the card and the
    debug HUD do not jitter on analog noise.
    """
    travel = min(max(float(travel), 0.0), 1.0)
    value = BRUSH_DIAL_MIN + (BRUSH_DIAL_MAX - BRUSH_DIAL_MIN) * travel
    return round(value / 0.0005) * 0.0005


def _drag_offset(tip_loc, fine):
    """Apply the current speed only to motion since the previous sample."""
    delta = tip_loc - _STATE["grab_start"]
    _STATE["grab_delta"] += delta * (0.1 if fine else 1.0)
    _STATE["grab_start"] = tip_loc.copy()
    return _STATE["grab_delta"]


def _active_radius(analog):
    """Map the usable trigger interval above the release threshold to the full dial."""
    return _dial_radius((analog - BRUSH_TAP_OFF) / (1.0 - BRUSH_TAP_OFF))


def _update_brush_toggle(context, settings, analog, now):
    """Double tap the right trigger to switch the brush on or off.

    A press that outlives BRUSH_LATCH_TAP is the radius dial gesture, not a tap, so
    it never toggles. Press and release use separate thresholds: an analog trigger
    resting near the middle of its travel jitters, and without hysteresis every
    wobble would count as another tap.
    """
    armed = _STATE["tap_armed"]
    if analog > BRUSH_TAP_ON and not armed:
        _STATE["tap_armed"] = True
        _STATE["trigger_down_at"] = now
    elif armed and analog < BRUSH_TAP_OFF:
        _STATE["tap_armed"] = False
        if now - _STATE["trigger_down_at"] <= BRUSH_LATCH_TAP:
            gap = now - _STATE["last_tap_at"] if _STATE["last_tap_at"] else BRUSH_LATCH_GAP + 1.0
            if gap <= BRUSH_LATCH_GAP:
                _STATE["last_tap_at"] = 0.0
                _STATE["brush_latch"] = not _STATE["brush_latch"]
                _STATE["paint_tip"] = None
                _STATE["paint_radius"] = 0.0
                on = _STATE["brush_latch"]
                if on:
                    # A live brush outside edit mode would do nothing, so turn the
                    # double tap into "enter edit mode and start".
                    if not mesh.objects_in_edit(context):
                        try:
                            mesh.try_enter_edit(context)
                        except Exception:  # noqa: BLE001  (no mesh selected: the HUD says so)
                            pass
                    try:
                        if getattr(settings, "select_action", "CLASSIC") == "CLASSIC":
                            mesh.clear_selection(context)
                    except Exception:  # noqa: BLE001
                        pass
                else:
                    _end_sculpt(context)
                settings.status = "笔刷开 / brush on" if on else "笔刷关 / brush off"
                _toast("笔刷开 / Brush ON" if on else "笔刷关 / Brush OFF")
                _haptic(context, 1, 0.40 if on else 0.25)
            else:
                _STATE["last_tap_at"] = now
    return _STATE["brush_latch"]


def history_step(context, redo=False):
    """Never replay a snapshot underneath a live coordinate writer."""
    if _STATE["grabbing"] or _STATE["smoothing"] or _STATE["pinch"] is not None:
        return False
    if _STATE.get("sculpt") is not None:
        if redo:
            return False
        return cancel_stroke(context)
    return undo.redo(context) if redo else undo.undo(context)


def cancel_stroke(context):
    sculpt = _STATE.get("sculpt")
    if sculpt is None:
        return False
    _STATE.update(sculpt=None, brush_latch=False, paint_tip=None, tap_armed=False, last_tap_at=0.0)
    return sculpt.base.cancel(context)


def smooth_once(context, strength, iterations):
    base = mesh.capture_selection(context)
    if not base:
        return False
    try:
        mesh.smooth_selection(context, strength, iterations)
    except Exception:  # noqa: BLE001
        # Restore partial edits before reporting an operator failure.
        base.cancel(context)
        raise
    return undo.push_base(context, base)


def _end_sculpt(context):
    """Close the sculpt stroke: its vertex snapshot becomes one undo step."""
    sculpt = _STATE.get("sculpt")
    _STATE["sculpt"] = None
    if sculpt is not None:
        try:
            undo.push_base(context, sculpt.base)
        except Exception:  # noqa: BLE001
            pass


def _cycle_brush_mode(context, settings):
    """R3: select -> push -> bump -> select."""
    index = BRUSH_MODES.index(_STATE["brush_mode"]) if _STATE["brush_mode"] in BRUSH_MODES else 0
    _end_sculpt(context)
    _STATE["brush_mode"] = BRUSH_MODES[(index + 1) % len(BRUSH_MODES)]
    _STATE["paint_tip"] = None
    _STATE["paint_radius"] = 0.0
    label = BRUSH_MODE_LABEL[_STATE["brush_mode"]]
    settings.status = f"笔刷模式 / mode: {label}"
    return label


def _brush_apply(context, settings, tip, now, blade_rot=None):
    """Run one frame of whatever R3 selected at the brush tip."""
    mode = _STATE["brush_mode"]
    radius = settings.brush_radius
    if mode == "select":
        last = _STATE["paint_tip"]
        moved = last is None or (tip - last).length > BRUSH_PAINT_STEP
        if moved or abs(radius - _STATE["paint_radius"]) > 1e-6:
            _STATE["paint_tip"] = tip.copy()
            _STATE["paint_radius"] = radius
            try:
                action = getattr(settings, "select_action", "CLASSIC")
                mesh.brush_select(context, tip, radius, additive=action != "REMOVE",
                                  through=action == "CLASSIC" or settings.through, replace=action == "REPLACE")
                settings.status = f"刷选 / select {radius * 1000.0:.1f} mm"
            except Exception as exc:  # noqa: BLE001
                settings.status = f"select error: {exc}"
        return

    sculpt = _STATE["sculpt"]
    if sculpt is None:
        if not mesh.objects_in_edit(context):
            return
        sculpt = mesh.Sculpt()
        if not sculpt.begin(context):
            return
        _STATE["sculpt"] = sculpt
    sculpt.mirror = getattr(settings, "mirror", "OFF")
    sculpt.strict = getattr(settings, "strict_radius", False)
    sculpt.connected = getattr(settings, "connected_only", False)
    sculpt.same_facing = getattr(settings, "same_facing", False)
    _STATE["paint_tip"] = tip.copy()
    try:
        detail = getattr(settings, "detail", "PUSH")
        if mode == "push" and detail in ("MASK", "ERASE"):
            sculpt.paint_mask(tip, radius, detail == "ERASE")
        elif mode == "push" and detail == "SMOOTH":
            sculpt.smooth(tip, radius, settings.smooth_strength)
        elif mode == "push" and getattr(settings, "plane_scrape", False):
            sculpt.scrape(tip, blade_rot, radius, overlay._BLADE_WIDTH)
            settings.status = "刮削 / Scrape" if blade_rot else "缺少朝向 / No grip rotation"
        elif mode == "push":
            sculpt.grip(tip, radius)
            settings.status = f"推 / push {radius * 1000.0:.1f} mm"
        else:
            # 鼓 or 吸 follows from the tip's side of the surface, shown in the HUD.
            center = sculpt.stabilize(tip, now, getattr(settings, "stabilize", 0))
            amount = sculpt.stroke_amount(now, SCULPT_STEP * getattr(settings, "strength", 1),
                                          getattr(settings, "time_strength", False))
            points = sculpt.stroke_points(center, now, radius, getattr(settings, "spacing", 0))
            _touched, sign = sculpt.bump(center, radius, amount, points)
            name = "鼓 / inflate" if sign > 0.0 else "吸 / deflate"
            settings.status = f"{name} {radius * 1000.0:.1f} mm"
    except Exception as exc:  # noqa: BLE001
        invalidate_edits()
        settings.status = f"雕塑中断 / Sculpt stopped: {exc}"


def _haptic(context, hand=1, amplitude=0.6):
    if not getattr(getattr(context.scene, "vrtweak", None), "haptics", True):
        return
    try:
        state = context.window_manager.xr_session_state
        state.haptic_action_apply(context, actions.SET, "haptic",
                                  actions.HANDS[hand], 0.05, 0.0, amplitude)
    except Exception:  # noqa: BLE001
        pass


def save_project(copy_path=None):
    """Return the actual destination only after Blender confirms success."""
    if practice.active(bpy.context):
        return practice.export(bpy.context, copy_path)
    path = bpy.data.filepath
    if copy_path is not None or not path:
        path = copy_path or os.path.expanduser(f"~/Desktop/vr-tweak-{time.time_ns()}.blend")
        path = os.path.abspath(path)
        result = bpy.ops.wm.save_as_mainfile(filepath=path, copy=True)
    else:
        result = bpy.ops.wm.save_mainfile()
    if "FINISHED" not in result:
        raise RuntimeError("保存取消 / Save cancelled")
    return path


def _save_async():
    settings = bpy.context.scene.vrtweak
    try:
        path = save_project()
    except Exception as exc:  # noqa: BLE001
        # A failed timer save must not interrupt a live XR edit.
        settings.status = f"保存失败 / Save failed: {exc}"
        print(settings.status)
        _toast("保存失败 / Save failed")
        return None
    settings.status = f"已保存 / Saved: {path}"
    print(settings.status)
    _toast(settings.status)
    _haptic(bpy.context, 1, 0.8)
    return None


def _fmt(value):
    return f"{value:+.3f}"


def _log_line(context, hand, label):
    settings = context.scene.vrtweak
    tip_loc, grip_loc = tip.read(context, hand, settings.tip_offset, settings.tip_source)
    sel = mesh.selection(context)
    count = sum(len(v) for v in sel.values())
    parts = [
        label,
        f"grip={tuple(round(v, 3) for v in grip_loc) if grip_loc else None}",
        f"tip={tuple(round(v, 3) for v in tip_loc) if tip_loc else None}",
        f"trg={_fmt(actions.value(context, 'trigger', hand))}",
        f"sq={_fmt(actions.value(context, 'squeeze', hand))}",
        f"stick={tuple(round(v, 2) for v in actions.vector(context, 'stick', hand))}",
        f"sel={count}",
        f"grab={_STATE['grabbing']}",
        f"pinch={(_STATE['pinch'].get('angle', 0.0) if _STATE['pinch'] else 0.0):.1f}",
    ]
    return " ".join(parts)


def _queue_save():
    if not bpy.app.timers.is_registered(_save_async):
        bpy.app.timers.register(_save_async, first_interval=0.01)




_AXIS = {}


def _axis_label(name, body, x, y, z, rot):
    cu = bpy.data.curves.new(name, "FONT")
    cu.body = body
    cu.size = 0.020
    cu.align_x = "CENTER"
    cu.align_y = "CENTER"
    for font_path in ("C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/msyh.ttc"):
        if os.path.exists(font_path):
            try:
                cu.font = bpy.data.fonts.load(font_path)
            except Exception:  # noqa: BLE001
                pass
            break
    cu.materials.append(overlay._material("vrtweak_axistext_mat", (1.0, 1.0, 1.0, 1.0), 1.5))
    obj = bpy.data.objects.new(name, cu)
    obj.color = (1.0, 1.0, 1.0, 1.0)
    obj.location = (x, y, z)
    return obj


def _make_hand_box(context, name, color, size=(0.032, 0.032, 0.070)):
    sx, sy, sz = size
    mesh = bpy.data.meshes.new(name)
    verts = [(x * sx, y * sy, z * sz) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]
    faces = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    mesh.materials.append(overlay._material(name + "_mat", color, 1.0))
    obj = bpy.data.objects.new(name, mesh)
    obj.color = color
    obj.hide_select = True
    obj.hide_render = False
    resources.own(obj)
    context.scene.collection.objects.link(obj)
    return obj


def _ensure_axis_cube(context):
    return None


def _update_axis_cube(context, hand=0):
    """Draw a solid box on both controllers (covers Blender's fallback spheres)."""
    if _AXIS.get("left") is None:
        _ensure_axis_cube(context)
    try:
        state = context.window_manager.xr_session_state
        if state is None:
            return
        for index, key in ((0, "left"), (1, "right")):
            obj = _AXIS.get(key)
            if obj is None:
                continue
            loc = Vector(state.controller_grip_location_get(context, index))
            rot = state.controller_grip_rotation_get(context, index)
            if rot is None or loc.length < 1e-4:
                pose = actions.pose(context, index)
                if pose[0] is None or pose[1] is None:
                    obj.hide_viewport = True
                    continue
                loc = Vector(pose[0])
                rot = pose[1]
            quat = Quaternion(rot)
            world = Matrix.Translation(loc) @ quat.to_matrix().to_4x4()
            obj.matrix_world = world
            obj.hide_viewport = False
            if key == "left" and (time.time() - _STATE.get("started_at", time.time())) < 20.0:
                billboard = Quaternion(state.viewer_pose_rotation).to_matrix().to_4x4()
                for index in range(6):
                    item = _AXIS.get("lbl_%d" % index)
                    if item is None:
                        continue
                    label, offset = item
                    label.matrix_world = Matrix.Translation(world @ offset) @ billboard
                    label.hide_viewport = False
    except Exception as exc:  # noqa: BLE001
        import traceback
        _axis_log("EXC %r\n%s" % (exc, traceback.format_exc()))


def _hide_axis_labels():
    return


def _remove_axis_cube():
    for key in ("left", "right"):
        obj = _AXIS.pop(key, None)
        if obj is None:
            continue
        data = getattr(obj, "data", None)
        try:
            resources.remove(obj)
        except Exception:  # noqa: BLE001
            pass
        try:
            if data is not None and data.users == 0:
                bpy.data.meshes.remove(data)
        except Exception:  # noqa: BLE001
            pass


def _axis_log(text):
    try:
        with open(LOG_PATH + ".axis", "a", encoding="utf-8") as fh:
            fh.write(text + "\n")
    except Exception:  # noqa: BLE001
        pass



def _place_view(context):
    """Put the viewer 2 m in front of the origin, looking at it (once per session)."""
    try:
        state = context.window_manager.xr_session_state
        if state is None:
            return False
        view_loc = Vector(state.viewer_pose_location)
        if view_loc.length < 0.1:
            # Tracking has not produced a real pose yet: retry on the next frame,
            # otherwise the navigation gets a bogus offset and the view ends up far.
            return False
        view_rot = Quaternion(state.viewer_pose_rotation)
        nav_loc = Vector(state.navigation_location)
        nav_rot = Quaternion(state.navigation_rotation)
        base_rot = nav_rot.inverted() @ view_rot
        target_loc = Vector((0.0, -2.0, 1.7))
        target_rot = (Vector((0.0, 0.0, 0.0)) - target_loc).to_track_quat("-Z", "Y")
        new_nav_rot = target_rot @ base_rot.inverted()
        offset = nav_rot.inverted() @ (view_loc - nav_loc)
        state.navigation_rotation = new_nav_rot
        state.navigation_location = target_loc - new_nav_rot @ offset
        state.navigation_scale = 1.0
        context.scene.vrtweak.status = "视角已归位 / view placed"
        return True
    except Exception:  # noqa: BLE001
        return False


def _focus(context, seated=False):
    state = context.window_manager.xr_session_state
    if state is None:
        return False
    center = mesh.selection_center(context)
    if center is None:
        center = context.scene.cursor.location.copy()
    forward = Quaternion(state.viewer_pose_rotation) @ Vector((0, 0, -1))
    if seated:
        forward.z = 0
        if forward.length < 1e-5:
            forward = Vector((0, 1, 0))
        forward.normalize()
    distance = 0.55 * max(state.navigation_scale, 1e-5)
    target = center - forward * distance
    shift = target - Vector(state.viewer_pose_location)
    state.navigation_location = Vector(state.navigation_location) + shift
    return True


def _reset_view(context):
    state = context.window_manager.xr_session_state
    if state is None:
        return False
    state.navigation_location = Vector((0.0, 0.0, 0.0))
    state.navigation_rotation = Quaternion()
    state.navigation_scale = 1.0
    return True


def _set_panel_visible(visible):
    _STATE["panel_visible"] = bool(visible)
    if not visible:
        panel.hide()
    return _STATE["panel_visible"]


def invalidate_edits():
    """Drop live handles without touching objects invalidated by native history."""
    undo.clear()
    mesh._STATE.pop("masks", None)
    mesh.cache_queries(_STATE["timer"] is not None)
    _STATE.update(digits="", trigger_owner=None, tracking_lost=False, grabbing=False, translate=None, pinch=None, smoothing=False,
                  smooth_base=None,
                  sculpt=None, brush_latch=False, preselect=None, tap_armed=False, grab_start=None)


def _ui_handles_stale():
    for obj in (panel._OBJECTS.get("root"), panel._OBJECTS.get("tip"),
                overlay._OBJECTS.get("grip"), overlay._OBJECTS.get("brush_sphere"),
                _STATE.get("hud"), _STATE.get("debug")):
        if obj is None:
            continue
        try:
            obj.name
        except ReferenceError:
            return True
    return False


def _refresh_ui(context):
    """Re-point session UI caches after native undo/redo replaced RNA wrappers.

    The helper objects survive inside the undo snapshot, but Blender hands out
    fresh RNA wrappers for them, so every cached handle (panel, overlay, HUD,
    materials and data blocks) becomes a dead StructRNA and would raise
    ReferenceError on the next tick. Rebind in place instead of recreating so
    later undo/redo steps do not duplicate helper objects.
    """
    if not _ui_handles_stale():
        return False
    had_panel = panel._OBJECTS.get("root") is not None
    had_overlay = overlay._OBJECTS.get("grip") is not None
    had_hud = _STATE.get("hud") is not None
    had_debug = _STATE.get("debug") is not None
    if had_panel and not panel.rebind():
        panel.remove()
        panel.add(context)
    if had_overlay and not overlay.rebind():
        overlay.remove()
        overlay.add(context)
    if had_hud:
        hud = bpy.data.objects.get("vrtweak_hud")
        if hud is None:
            _STATE["hud"] = None
            _ensure_hud(context)
        else:
            _STATE["hud"] = hud
    if had_debug:
        debug = bpy.data.objects.get("vrtweak_debug")
        if debug is None:
            _STATE["debug"] = None
            _ensure_debug(context)
        else:
            _STATE["debug"] = debug
    resources.refresh()
    return True


def safe_removal(context, operation, backup_path=None, identity=None):
    """Back up the current file before a destructive panel command."""
    expected = mesh.removal_identity(context) if identity is None else identity
    if mesh.removal_identity(context) != expected:
        raise RuntimeError("请重新预览 / Preview again")
    preview = mesh.preview_removal(context, operation)
    if not preview["removed"]:
        return 0
    if _STATE["grabbing"] or _STATE["smoothing"] or _STATE["pinch"] or _STATE["sculpt"]:
        raise RuntimeError("请先结束操作 / Finish current edit")
    directory = os.path.dirname(bpy.data.filepath) or os.path.expanduser("~/Desktop")
    path = backup_path or os.path.join(directory, f"vr-before-{operation}-{time.time_ns()}.blend")
    if os.path.exists(path):
        raise FileExistsError("备份已存在 / Backup exists")
    save_project(path)
    if not os.path.isfile(path) or mesh.removal_identity(context) != expected:
        raise RuntimeError("备份失败或选区已改变 / Backup failed or selection changed")
    action = mesh.delete_selected if operation == "delete" else mesh.merge_selected
    return topology_edit(context, action)


def topology_edit(context, action, *args):
    """Shared topology boundary for panel commands and automation."""
    if _STATE["grabbing"] or _STATE["smoothing"] or _STATE["pinch"] is not None:
        raise RuntimeError("请先结束操作 / Finish current edit")
    _end_sculpt(context)
    undo.clear()
    mesh._STATE.pop("masks", None)
    return action(context, *args)


def _tool_hint(settings):
    if _STATE.get("digits"):
        return _STATE.get("numeric_preview") or f"{settings.constraint} {_STATE['digits']} {settings.numeric_mode}"
    tool = _STATE.get("translate")
    if tool and _STATE["grabbing"]:
        target = getattr(tool, "snap_label", "")
        return f"↔ {tool.constraint} {target}".strip()
    if _STATE["brush_mode"] == "select" and settings.select_action != "CLASSIC":
        return settings.select_action + (" 穿透 / THROUGH" if settings.through else " 近侧 / NEAR")
    if _STATE["brush_mode"] == "push" and settings.detail != "PUSH":
        return settings.detail
    if _STATE["brush_mode"] == "push" and settings.plane_scrape:
        return "刮削 / Scrape"
    return _STATE.get("feedback", "") if time.monotonic() < _STATE.get("feedback_until", 0) else ""


def _feedback(text):
    _STATE.update(feedback=text, feedback_until=time.monotonic() + 1.25)


def _number_key(context, key):
    settings = context.scene.vrtweak
    _STATE["numeric_preview"] = ""
    value = _STATE.get("digits", "")
    if key == "×":
        _STATE["digits"] = ""
        return True
    if key == "←":
        value = value[:-1]
    elif key == "-":
        value = value[1:] if value.startswith("-") else "-" + value
    elif key in ("?", "✓"):
        if _STATE["grabbing"] or _STATE["pinch"] or _STATE["smoothing"] or _STATE["brush_latch"]:
            raise ValueError("请先结束操作 / Finish edit first")
        number = float(value)
        mode = settings.numeric_mode
        if not math.isfinite(number) or (mode == "SCALE" and number == 0):
            raise ValueError("数值无效 / Invalid value")
        if mode != "SCALE" and settings.constraint not in ("X", "Y", "Z"):
            raise ValueError("请选择单轴 / Choose one axis")
        tool = mesh.Pinch()
        if not tool.begin(context, settings.pivot):
            return False
        axis = Vector((1, 0, 0))
        if mode != "SCALE":
            axis = Matrix.Identity(3)["XYZ".index(settings.constraint)]
            if settings.orientation == "LOCAL":
                axis = context.object.matrix_world.to_quaternion() @ axis
        distance = number / (1000 * context.scene.unit_settings.scale_length) if mode == "MM" else 0
        rotation = Quaternion(axis, math.radians(number)) if mode == "DEG" else None
        if key == "?":
            points = []
            for obj in tool.base.targets(context):
                center = tool.center[obj.name]
                for co in tool.base[obj.name].values():
                    offset = obj.matrix_world @ co - center
                    if rotation:
                        offset = rotation @ offset
                    points.append(center + offset * (number if mode == "SCALE" else 1) + axis * distance)
            if not points:
                return False
            mm = context.scene.unit_settings.scale_length * 1000
            size = "×".join(f"{(max(a)-min(a))*mm:.1f}" for a in zip(*points))
            _STATE["numeric_preview"] = f"Δ {number} mm" if mode == "MM" else size + " mm"
            return True
        tool.apply(context, axis * distance, number if mode == "SCALE" else 1.0, rotation)
        _STATE["digits"] = ""
        return undo.push_base(context, tool.base)
    elif len(value) < 12 and (key != "." or "." not in value):
        value += key
    _STATE["digits"] = value
    return True


def _cycle_axis(settings):
    axes = ("FREE", "X", "Y", "Z", "XY", "XZ", "YZ")
    settings.constraint = axes[(axes.index(settings.constraint) + 1) % len(axes)]
    return settings.constraint


def _panel_dispatch(context):
    """Map floating-panel button ids to mesh operations."""
    settings = context.scene.vrtweak

    def wrap(action, label):
        def _run(ctx):
            try:
                if action in (mesh.merge_selected, mesh.delete_selected, mesh.extrude_selected,
                              mesh.subdivide_selected, mesh.flip_normals_selected, mesh.toggle_edit_mode):
                    result = topology_edit(ctx, action)
                else:
                    result = action(ctx)
                marker = "×" if result is False or result is None else "✓"
                _feedback(f"{marker} {label}")
                settings.status = f"{marker} 面板 / Panel: {label}"
                return result
            except Exception as exc:  # noqa: BLE001
                _feedback(f"! {label}")
                settings.status = f"面板失败 / Panel error {label}: {exc}"
                return None
        return _run

    return {
        **{f"key{i}": wrap(lambda ctx, key=key: _number_key(ctx, key), key)
           for i, key in enumerate(panel.KEYS)},
        "to_select": wrap(lambda ctx: panel.go_to_page("select"), "选择 / Select"),
        "axis": wrap(lambda ctx: _cycle_axis(settings), "约束 / Axis"),
        "brush": wrap(lambda ctx: _cycle_brush_mode(ctx, settings), "笔刷 / Brush"),
        "focus": wrap(_focus, "聚焦 / Focus"),
        "select_all": wrap(mesh.select_all, "全选"),
        "deselect": wrap(mesh.deselect_all, "取消选择"),
        "invert": wrap(mesh.invert_selection, "反选"),
        "linked": wrap(mesh.select_linked, "选择相连"),
        "merge": wrap(mesh.merge_selected, "合并顶点"),
        "delete": wrap(mesh.delete_selected, "删除顶点"),
        "smooth": wrap(lambda ctx: smooth_once(ctx, settings.smooth_strength, 2), "平滑"),
        "redo": wrap(lambda ctx: history_step(ctx, redo=True), "重做"),
        "undo": wrap(history_step, "撤销"),
        "save": wrap(lambda ctx: _queue_save(), "保存"),
        "editmode": wrap(mesh.toggle_edit_mode, "编辑模式"),
        "mode_vert": wrap(lambda ctx: mesh.set_select_mode(ctx, "VERT"), "顶点模式"),
        "mode_edge": wrap(lambda ctx: mesh.set_select_mode(ctx, "EDGE"), "边模式"),
        "mode_face": wrap(lambda ctx: mesh.set_select_mode(ctx, "FACE"), "面模式"),
        "subdivide": wrap(mesh.subdivide_selected, "细分"),
        "extrude": wrap(mesh.extrude_selected, "挤出"),
        "flip_normals": wrap(mesh.flip_normals_selected, "法线翻转"),
        "reset_view": wrap(_reset_view, "重置视角"),
        "hide_panel": wrap(lambda ctx: _set_panel_visible(False), "隐藏面板"),
        "help": wrap(lambda ctx: panel.go_to_page("home" if settings.quick_home else "help"), "帮助"),
    }


def apply_two_hand_view(pinch, left_tip, right_tip, state, invert=False):
    """Apply the two-hand view transform, measured in base space.

    Controller poses come back world-space (navigation applied), so the hand
    transform is derived in base space to avoid feeding our own navigation
    back in (that caused the endless spin, see README 5.5 6).

    Updates ``state.navigation_rotation`` / ``state.navigation_location`` and
    returns the base-space hand rotation (or None). The caller handles scale.
    """
    nav_rot_now = Quaternion(state.navigation_rotation)
    nav_loc_now = Vector(state.navigation_location)
    scale_now = max(float(state.navigation_scale), 1e-6)
    inv_rot = nav_rot_now.inverted()
    inv_scale = 1.0 / scale_now
    left_base = inv_rot @ (left_tip - nav_loc_now) * inv_scale
    right_base = inv_rot @ (right_tip - nav_loc_now) * inv_scale
    base_mid_now = (left_base + right_base) * 0.5
    delta_base = base_mid_now - pinch["base_mid"]
    base_axis_now = None
    if (right_base - left_base).length > 1e-5:
        base_axis_now = (right_base - left_base).normalized()
    hand_rot = None
    if pinch.get("base_axis") is not None and base_axis_now is not None:
        hand_rot = pinch["base_axis"].rotation_difference(base_axis_now)
    if invert:
        delta_base = -delta_base
        if hand_rot is not None:
            hand_rot = hand_rot.inverted()
    if hand_rot is not None:
        new_rot = (pinch["nav_rot"] @ hand_rot.inverted()).normalized()
    else:
        new_rot = pinch["nav_rot"].copy()
    if pinch["base_viewer"] is not None:
        new_loc = pinch["viewer"] - (new_rot @ (pinch["base_viewer"] + delta_base)) * pinch["nav_scale"]
    else:
        new_loc = nav_loc_now
    state.navigation_rotation = new_rot
    state.navigation_location = new_loc
    return hand_rot


def tick():
    """Timer entry point: never let one bad frame unregister the timer."""
    start = time.perf_counter()
    try:
        return _tick_body()
    except Exception:  # noqa: BLE001
        try:
            import traceback
            with open(LOG_PATH + ".err", "a", encoding="utf-8") as fh:
                fh.write(time.strftime("%H:%M:%S ") + traceback.format_exc() + "\n")
        except Exception:  # noqa: BLE001
            pass
        return 0.05
    finally:
        previous = _STATE["sample_start"]
        _STATE["sample_start"] = start
        elapsed = 1000 * (time.perf_counter() - start)
        interval = None if previous is None else 1000 * (start - previous)
        _STATE["samples"].append((elapsed, interval))


def timings():
    """Summarize the last 600 timer samples on demand, outside the frame loop."""
    result = {}
    for i, key in enumerate(("work_ms", "interval_ms")):
        values = sorted(pair[i] for pair in _STATE["samples"] if pair[i] is not None)
        if values:
            result[key] = dict(count=len(values), median=statistics.median(values),
                               p95=values[math.ceil(len(values) * 0.95) - 1], peak=values[-1])
    return result


def _record(context, tracked, left=0.0, right=0.0, clicked=False):
    if not context.scene.vrtweak.record_input:
        return
    _STATE["trace"].append((tracked, round(left, 4), round(right, 4), bool(clicked),
                            _STATE["brush_mode"], _STATE["grabbing"], bool(_STATE["pinch"]), undo._STATE["commits"]))


def replay_inputs(samples):
    """Replay anonymous routing without changing the live tool or writing mesh data."""
    state = {}
    result = []
    last_mode = None
    changes = commits = 0
    active = False
    first = last = None
    for tracked, left, right, clicked, mode, grabbing, pinch, serial in samples:
        first = serial if first is None else first
        last = serial
        if not tracked:
            state.clear()
            result.append("lost")
            continue
        result.append(_route_trigger(left, right, clicked, state))
        changes += int(last_mode is not None and last_mode != mode)
        last_mode = mode
        commits += int(active and not (grabbing or pinch))
        active = grabbing or pinch
    return dict(owners=result, mode_changes=changes, gesture_ends=commits, commits=last-first if result else 0)


def _stable_span(pinch, axis, scale):
    if axis.length < 0.025 * max(scale, 1e-5):
        if pinch is not None:
            pinch["crossed"] = True
        return False
    if pinch is not None:
        previous = pinch.get("last_axis")
        if previous is not None and previous.dot(axis) < 0:
            pinch["crossed"] = True
        pinch["last_axis"] = axis.copy()
        return not pinch.get("crossed", False)
    return True


def _route_trigger(left, right, clicked, state=None):
    """Keep ownership through release, including the tail of a two-hand gesture."""
    state = _STATE if state is None else state
    owner = state.get("trigger_owner")
    if owner is None:
        if clicked:
            owner = "panel"
        elif left > 0.55 and right > 0.55:
            owner = "pinch"
        elif right > 0.55:
            owner = "brush"
    elif owner == "brush" and left > 0.55 and right > 0.55:
        owner = "pinch"
    released = right < BRUSH_TAP_OFF and (owner != "pinch" or left < BRUSH_TAP_OFF)
    state["trigger_owner"] = None if released else owner
    if owner in ("panel", "pinch"):
        state.update(tap_armed=False, last_tap_at=0.0)
    return owner


def _tracking_ready(context, left, right, hand):
    """Freeze on loss, then close at the last valid sample after all controls release."""
    required = (left, right) if _STATE["pinch"] else ((left, right)[hand],)
    if any(pos is None or not all(math.isfinite(x) for x in pos) for pos in required):
        _STATE["tracking_lost"] = True
        context.scene.vrtweak.status = "追踪中断 / Tracking lost"
        return False
    if not _STATE.get("tracking_lost"):
        return True
    context.scene.vrtweak.status = "请松开按键 / Release controls"
    for side, keys in enumerate((("trigger", "squeeze", "stick_click", "x_click", "y_click"),
                                  ("trigger", "squeeze", "stick_click", "a_click", "b_click"))):
        if any(actions.value(context, key, side) > BRUSH_TAP_OFF for key in keys):
            return False
    if _STATE["grabbing"]:
        undo.push_translate(context, _STATE["translate"])
    pinch = _STATE["pinch"]
    if pinch and pinch["handler"] is not None:
        undo.push_base(context, pinch["handler"].base)
    if _STATE["smooth_base"]:
        undo.push_base(context, _STATE["smooth_base"])
    _end_sculpt(context)
    panel.hide()
    overlay.hide_rotation()
    _STATE.update(digits="", trigger_owner=None, tracking_lost=False, grabbing=False, translate=None, grab_start=None,
                  pinch=None, smoothing=False, smooth_base=None, brush_latch=False, tap_armed=False,
                  last_tap_at=0.0, squeeze_l=False, squeeze_r=False, a_click=False, b_click=False,
                  x_click=False, y_click=False, stick_click_l=False, stick_click_r=False)
    context.scene.vrtweak.status = "追踪恢复 / Tracking restored"
    return False


def _refresh_selection(context):
    revision = mesh.selection_revision(context)
    if revision != _STATE.get("sel_revision"):
        _STATE["sel"] = mesh.selection_geometry(context)
        _STATE["mask_lines"] = mesh.mask_lines(context)
        _STATE["sel_revision"] = revision
    return _STATE["sel"]


def _tick_body():
    context = bpy.context
    if not _is_running(context):
        # A freshly requested session needs a few frames before is_running() flips
        # to True. Cleaning up on the first frame used to kill the timer, which left
        # the panel invisible and every button dead.
        _STATE["not_running"] = _STATE.get("not_running", 0) + 1
        if _STATE["not_running"] > 80:
            _cleanup(context)
            return None
        return 0.05
    _STATE["not_running"] = 0
    try:
        _refresh_ui(context)
    except Exception:  # noqa: BLE001
        # Never let a UI repair stop the 20 Hz session loop.
        pass

    settings = context.scene.vrtweak
    settings.running = True
    state = context.window_manager.xr_session_state

    _update_axis_cube(context, 0)
    if state is not None and not _STATE.get("view_placed"):
        if _place_view(context):
            _STATE["view_placed"] = True
    if state is not None and not actions.ready():
        now_e = time.time()
        if now_e - _STATE.get("ensure_t", 0.0) > 0.5 and _STATE.get("ensure_tries", 0) < 20:
            _STATE["ensure_t"] = now_e
            _STATE["ensure_tries"] = _STATE.get("ensure_tries", 0) + 1
            try:
                if actions.ensure(context):
                    settings.status = "动作集就绪 / action set ready"
            except Exception:  # noqa: BLE001
                pass

    _STATE["frames"] = _STATE.get("frames", 0) + 1
    if time.time() - _STATE.get("hb", 0.0) > 0.5:
        _STATE["hb"] = time.time()
        try:
            with open(LOG_PATH + ".hb", "a", encoding="utf-8") as fh:
                fh.write(
                    "frames=%d ready=%s trigger=%s y=%s panel_vis=%s panel_objs=%s gripL=%s box=%s "
                    "brush=%s\n" % (
                        _STATE["frames"], actions.ready(),
                        actions.value(context, "trigger", 1),
                        actions.value(context, "y_click", 0),
                        _STATE.get("panel_visible"),
                        sum(1 for o in getattr(panel, "_ALL_OBJECTS", []) if not o.hide_viewport)
                        if getattr(panel, "_ALL_OBJECTS", None) else -1,
                        tuple(round(v, 2) for v in actions.pose(context, 0)[0]) if actions.pose(context, 0)[0] else None,
                        tuple(round(v, 2) for v in _AXIS["root"].matrix_world.translation) if _AXIS.get("root") else None,
                        _STATE.get("brush_mode"),
                    )
                )
        except Exception:  # noqa: BLE001
            pass

    hand = 1 if settings.hand == "RIGHT" else 0
    tip_loc, grip_loc = tip.read(context, hand, settings.tip_offset, settings.tip_source)
    left_tip, _ = tip.read(context, 0, settings.tip_offset, settings.tip_source)
    right_tip, _ = tip.read(context, 1, settings.tip_offset, settings.tip_source)

    if not _tracking_ready(context, left_tip, right_tip, hand):
        _record(context, False)
        return 0.05

    # The putty-knife blade follows the brush hand's grip rotation.
    blade_rot = None
    if state is not None:
        try:
            blade_rot = Quaternion(state.controller_grip_rotation_get(context, hand))
        except Exception:  # noqa: BLE001  (pose reads can be empty on the first frames)
            blade_rot = None

    # Publish draw data for the XR draw handler. It must not touch bpy.context
    # itself (Blender 4.4.3 on Windows crashes on context.window_manager there).
    now = time.time()
    analog = actions.value(context, "trigger", hand)
    latched = _STATE["brush_latch"]
    card_pos = None
    card_viewer = None
    if state is not None:
        try:
            card_viewer = Vector(state.viewer_pose_location)
            grip_world = Vector(state.controller_grip_location_get(context, hand))
            card_pos = (grip_world + Vector((0.0, 0.0, 0.035))
                        + (card_viewer - grip_world).normalized() * 0.045)
        except Exception:  # noqa: BLE001
            # A card is cosmetic: XR pose reads can be empty on the first frames.
            card_pos = None
    if now - _STATE["sel_t"] >= 0.1:
        _STATE["sel_t"] = now
        try:
            _refresh_selection(context)
        except Exception:  # noqa: BLE001
            _STATE["sel"] = ((), (), ())
    _STATE["mode_name"] = (
        "VERT" if context.tool_settings.mesh_select_mode[0]
        else ("EDGE" if context.tool_settings.mesh_select_mode[1] else "FACE")
    )
    points, lines, tris = _STATE["sel"]
    try:
        overlay._prune()
    except Exception:  # noqa: BLE001
        pass
    fallback = None
    if _STATE["sculpt"] is not None:
        try:
            fallback = _STATE["sculpt"].fallback_point()
        except (ReferenceError, RuntimeError, KeyError):
            # A desktop edit may have invalidated the live VR stroke.
            invalidate_edits()
    overlay.update(
        tip=tip_loc,
        grip=grip_loc,
        radius=settings.brush_radius,
        mode=_STATE["mode_name"],
        vertical=settings.vertical_move,
        points=points,
        lines=lines,
        tris=tris,
        latch=latched,
        brush=_STATE["brush_mode"],
        fallback=fallback,
        hint=_tool_hint(settings),
        mask_lines=_STATE.get("mask_lines", ()),
        influence=settings.proportional if _STATE["grabbing"] else 0.0,
        stabilized=getattr(_STATE["sculpt"], "_sample", None) if settings.stabilize else None,
        tip_rot=blade_rot,
        tip_grip=grip_loc,
        card=card_pos,
        viewer=card_viewer,
    )

    analog_l = actions.value(context, "trigger", 0)
    analog_r = actions.value(context, "trigger", 1)
    trigger_l, trigger_r = analog_l > 0.55, analog_r > 0.55

    # Floating panel (left hand) + right aim ray picking.
    y_click = actions.value(context, "y_click", 0) > 0.55
    if y_click and not _STATE["y_click"]:
        _STATE["panel_visible"] = not _STATE["panel_visible"]
        _toast("面板显示 / Panel on" if _STATE["panel_visible"] else "面板隐藏 / Panel off")
    _STATE["y_click"] = y_click
    ui = {"hover": False, "clicked": None}
    if state is not None and not (trigger_l and trigger_r):
        try:
            grip_pose = actions.pose(context, 0)
            if grip_pose[0] is None or grip_pose[1] is None:
                # action-state read can be empty; the raw controller pose is reliable
                grip_pose = (
                    Vector(state.controller_grip_location_get(context, 0)),
                    Quaternion(state.controller_grip_rotation_get(context, 0)),
                )
            aim_pose = actions.aim_pose(context, 1)
            if aim_pose[0] is None or aim_pose[1] is None:
                aim_pose = (
                    Vector(state.controller_aim_location_get(context, 1)),
                    Quaternion(state.controller_aim_rotation_get(context, 1)),
                )
            try:
                panel._prune()
            except Exception:  # noqa: BLE001
                pass
            ui = panel.update(
                context,
                viewer=Vector(state.viewer_pose_location),
                grip_loc=grip_pose[0],
                grip_rot=grip_pose[1],
                aim_loc=aim_pose[0],
                aim_rot=aim_pose[1],
                trigger=trigger_r and _STATE.get("trigger_owner") is None,
                visible=_STATE["panel_visible"],
                dispatch=_panel_dispatch(context),
            )
        except Exception as exc:  # noqa: BLE001
            import traceback
            try:
                with open(LOG_PATH + ".err", "a", encoding="utf-8") as fh:
                    fh.write(traceback.format_exc() + "\n")
            except Exception:  # noqa: BLE001
                pass
            settings.status = f"panel error: {exc}"
            ui = {"hover": False, "clicked": None}
    else:
        panel.hide()
    _STATE["ui_hover"] = bool(ui.get("hover"))
    _record(context, True, analog_l, analog_r, ui.get("clicked"))
    owner = _route_trigger(analog_l, analog_r, ui.get("clicked"))
    if owner == "panel":
        return 0.05
    if owner != "pinch":
        latched = _update_brush_toggle(context, settings, analog, now)
    elif _STATE["pinch"] is None and not (trigger_l and trigger_r):
        return 0.05

    try:
        squeeze_l = actions.value(context, "squeeze", 0)
        squeeze_r = actions.value(context, "squeeze", 1)
        a_click = actions.value(context, "a_click", 1)
        b_click = actions.value(context, "b_click", 1)
        x_click = actions.value(context, "x_click", 0)
        panel_objects = getattr(panel, "_ALL_OBJECTS", None)
        panel_visible = sum(1 for o in panel_objects if not o.hide_viewport) if panel_objects else -1
        _update_debug(context, [
            "En-VR 调试 / debug",
            f"帧 / frames {_STATE.get('frames', 0)}  动作集 / set {actions.ready()}",
            f"扳机 / trigger L{trigger_l:.2f} R{trigger_r:.2f} 笔刷/bru"
            f"{'ON ' if _STATE['brush_latch'] else 'off'} {_STATE['brush_mode']}",
            f"握把 / grip L{squeeze_l:.2f} R{squeeze_r:.2f}",
            f"按钮 / buttons Y{int(y_click)} A{int(a_click)} B{int(b_click)} X{int(x_click)}",
            f"面板 / panel vis{int(bool(_STATE.get('panel_visible')))} objs{panel_visible} hover{int(bool(ui.get('hover')))}",
            f"左手 / gripL {tuple(round(v,2) for v in state.controller_grip_location_get(context, 0))}",
            f"方块 / box {tuple(round(v,2) for v in _AXIS['root'].matrix_world.translation) if _AXIS.get('root') else None}",
            f"状态 / status {settings.status}",
        ], state)
    except Exception:  # noqa: BLE001
        pass

    if _STATE["hud"] is not None and tip_loc is not None and not _STATE["grabbing"] and _STATE["pinch"] is None:
        if latched and _STATE["brush_mode"] != "select":
            _STATE["preselect"] = None
        elif time.time() - _STATE.get("last_pick", 0.0) > 0.1:
            _STATE["last_pick"] = time.time()
            try:
                obj, kind, index, _dist = mesh.pick_element(context, tip_loc, settings.brush_radius)
                _STATE["preselect"] = (obj, kind, index) if obj is not None else None
            except Exception:  # noqa: BLE001
                _STATE["preselect"] = None
        if not mesh.objects_in_edit(context):
            text = "未进入编辑模式（左Y 面板 → 编辑/物体）"
        else:
            mode = "顶点/Vertex" if context.tool_settings.mesh_select_mode[0] else ("边/Edge" if context.tool_settings.mesh_select_mode[1] else "面/Face")
            preselect = _STATE["preselect"]
            if preselect and preselect[0] is not None:
                text = f"预选 / Preview: {preselect[0].name} / {mode}"
            else:
                text = f"预选 / Preview: 无 / none ({mode})"
        text += f" · 视图 / View ×{state.navigation_scale:.2f}"
        _update_hud(context, f"{text}   刷半径 / brush {settings.brush_radius * 1000.0:.1f} mm"
                             f"   {BRUSH_MODE_LABEL.get(_STATE['brush_mode'], '')}"
                             f"   {'笔刷开/ON' if _STATE['brush_latch'] else '双击扳机/OFF'}")
    elif _STATE["hud"] is not None:
        tool = _STATE["translate"]
        if tool and _STATE["grabbing"]:
            _update_hud(context, f"拖动 / Move · {tool.orientation} · {tool.constraint}")
        else:
            _update_hud(context, "双手 / Two hands")
    if trigger_l and trigger_r and left_tip is not None and right_tip is not None:
        mid = (left_tip + right_tip) * 0.5
        distance = (left_tip - right_tip).length
        pinch = _STATE["pinch"]
        if not _stable_span(pinch, right_tip - left_tip, state.navigation_scale):
            settings.status = "双手过近，请松开再张开 / Release and spread hands"
            _update_hud(context, settings.status)
            return 0.05
        if pinch is None:
            _end_sculpt(context)
            handler = mesh.Pinch()
            grabbed = handler.begin(context, settings.pivot)
            nav_rot = Quaternion(state.navigation_rotation) if state is not None else Quaternion()
            nav_loc = Vector(state.navigation_location) if state is not None else Vector()
            nav_scale = float(state.navigation_scale) if state is not None else 1.0
            viewer = Vector(state.viewer_pose_location) if state is not None else None
            base_mid = base_axis = base_viewer = None
            if state is not None:
                # Controller poses are returned world-space (navigation applied), so undo
                # the current nav transform to measure the hands in base space. Measuring
                # in world space would feed our own navigation back in (endless spin).
                inv_rot = nav_rot.inverted()
                inv_scale = 1.0 / max(nav_scale, 1e-6)
                left_base = inv_rot @ (left_tip - nav_loc) * inv_scale
                right_base = inv_rot @ (right_tip - nav_loc) * inv_scale
                base_mid = (left_base + right_base) * 0.5
                if (right_base - left_base).length > 1e-5:
                    base_axis = (right_base - left_base).normalized()
                base_viewer = inv_rot @ (viewer - nav_loc) * inv_scale
            _STATE["pinch"] = {
                "handler": handler if grabbed else None,
                "last_axis": right_tip - left_tip,
                "start_dist": max(distance, 1e-4),
                "start_mid": mid.copy(),
                "nav_loc": nav_loc,
                "nav_scale": nav_scale,
                "nav_rot": nav_rot,
                "viewer": viewer,
                "axis": (right_tip - left_tip).normalized() if (right_tip - left_tip).length > 1e-5 else None,
                "base_mid": base_mid,
                "base_axis": base_axis,
                "base_viewer": base_viewer,
                "angle": 0.0,
            }
            settings.status = "双手-选中 / grab selection" if grabbed else "双手-视图 / grab view"
        else:
            shift = distance - pinch["start_dist"]
            factor = max(0.2, min(5.0, 1.0 + shift * settings.pinch_gain))
            delta = mid - pinch["start_mid"]
            rotation = None
            axis = (right_tip - left_tip)
            if pinch.get("axis") is not None and axis.length > 1e-5:
                rotation = pinch["axis"].rotation_difference(axis.normalized())
            if pinch["handler"] is not None:
                pinch["handler"].apply(context, delta, factor, rotation)
                overlay.hide_rotation()
            elif state is not None:
                view_factor = max(0.2, min(5.0, 1.0 + shift * settings.view_pinch_gain))
                nav_rot_before = Quaternion(state.navigation_rotation)
                hand_rot = apply_two_hand_view(pinch, left_tip, right_tip, state, settings.invert_grab)
                applied = (1.0 / view_factor) if settings.pinch_invert else view_factor
                state.navigation_scale = max(0.1, min(10.0, pinch["nav_scale"] * applied))

                angle_deg = math.degrees(hand_rot.angle) if hand_rot is not None else 0.0
                pinch["angle"] = angle_deg
                axis_world = None
                if hand_rot is not None and angle_deg >= 0.5:
                    axis_world = (nav_rot_before @ hand_rot.axis).normalized()
                overlay.show_rotation(mid, axis_world, angle_deg, pinch["viewer"])
        return 0.05
    if _STATE["pinch"] is not None:
        pinch, _STATE["pinch"] = _STATE["pinch"], None
        overlay.hide_rotation()
        if pinch["handler"] is not None:
            try:
                undo.push_base(context, pinch["handler"].base)
                settings.status = "已提交 / committed"
            except Exception as exc:  # noqa: BLE001
                settings.status = f"pinch commit error: {exc}"
        else:
            settings.status = "视图已移动 / view moved"
        return 0.05

    stick_click = actions.value(context, "stick_click", 0) > 0.55
    if stick_click and not _STATE["stick_click_l"]:
        settings.vertical_move = not settings.vertical_move
        settings.status = "move: vertical" if settings.vertical_move else "move: horizontal"
        _toast("垂直移动 / Vertical" if settings.vertical_move else "水平移动 / Horizontal")
    _STATE["stick_click_l"] = stick_click
    stick_click_r = actions.value(context, "stick_click", 1) > 0.55
    if stick_click_r and not _STATE["stick_click_r"]:
        label = _cycle_brush_mode(context, settings)
        _toast(f"笔刷模式 / {label}")
        _haptic(context, 1, 0.30)
    _STATE["stick_click_r"] = stick_click_r
    if state is not None and not _STATE["grabbing"]:
        try:
            _navigate(context, state, 0.05)
        except Exception as exc:  # noqa: BLE001
            settings.status = f"nav error: {exc}"

    squeeze_r = actions.value(context, "squeeze", 1) > 0.55
    squeeze_l = actions.value(context, "squeeze", 0) > 0.55
    fine = actions.value(context, "trigger", 0) > 0.55

    # 1) brush: the trigger only switches it on/off and dials the radius; the tip
    # does the work. Holding the trigger past the tap window means "dialing": the
    # radius follows the travel and nothing is applied, otherwise the growing brush
    # would smear a trail across whatever the tip happens to point at.
    if latched and not (_STATE["grabbing"] or _STATE["smoothing"]):
        dialing = _STATE["tap_armed"] and now - _STATE["trigger_down_at"] >= BRUSH_DIAL_DELAY
        if dialing:
            if _STATE["sculpt"]:
                _STATE["sculpt"]._sample = None
            dialed = _active_radius(analog)
            if abs(dialed - settings.brush_radius) > 1e-6:
                settings.brush_radius = dialed
                settings.status = f"调半径 / dialing {dialed * 1000.0:.1f} mm"
        elif tip_loc is not None and not _STATE["ui_hover"]:
            _brush_apply(context, settings, tip_loc, now, blade_rot)
    else:
        _end_sculpt(context)

    # 2) grab selected vertices with the right squeeze
    if squeeze_r and not _STATE["squeeze_r"] and tip_loc is not None and not _STATE["smoothing"]:
        sel = mesh.selection(context)
        if sel:
            _end_sculpt(context)
            _STATE["translate"] = mesh.Translate()
            if _STATE["translate"].begin(context, settings.constraint, settings.orientation):
                _STATE["translate"].proportional(context, settings.proportional, settings.linked_falloff)
                _STATE["translate"].configure_snap(context, settings, tip_loc)
                _STATE["grabbing"] = True
                _STATE["grab_start"] = tip_loc.copy()
                _STATE["grab_delta"] = Vector()
                settings.status = "拖动中 / grabbing"
    if not squeeze_r and _STATE["squeeze_r"] and _STATE["grabbing"]:
        try:
            undo.push_translate(context, _STATE["translate"])
            settings.status = "已移动 / moved"
        except Exception as exc:  # noqa: BLE001
            settings.status = f"undo push error: {exc}"
        _STATE["grabbing"] = False
        _STATE["translate"] = None
    if _STATE["grabbing"] and tip_loc is not None and _STATE["grab_start"] is not None:
        try:
            _STATE["translate"].apply(context, _drag_offset(tip_loc, fine))
        except Exception as exc:  # noqa: BLE001
            settings.status = f"move error: {exc}"
    _STATE["squeeze_r"] = squeeze_r

    # 3) right A = smooth selected, right B = save, left X = select mode
    a_click = actions.value(context, "a_click", 1) > 0.55
    b_click = actions.value(context, "b_click", 1) > 0.55
    x_click = actions.value(context, "x_click", 0) > 0.55

    if a_click and not _STATE["a_click"] and not _STATE["grabbing"] and _STATE["pinch"] is None:
        if mesh.selection(context):
            _end_sculpt(context)
            _STATE["smooth_base"] = mesh.capture_selection(context)
            _STATE["smoothing"] = True
            settings.status = "smoothing"
    if _STATE["smoothing"]:
        if a_click:
            try:
                mesh.smooth_selection(context, settings.smooth_strength, 1)
            except Exception as exc:  # noqa: BLE001
                settings.status = f"smooth error: {exc}"
        else:
            try:
                if _STATE["smooth_base"]:
                    undo.push_base(context, _STATE["smooth_base"])
                settings.status = "smoothed"
            except Exception as exc:  # noqa: BLE001
                settings.status = f"smooth commit error: {exc}"
            _STATE["smoothing"] = False
            _STATE["smooth_base"] = None
    _STATE["a_click"] = a_click

    if b_click and not _STATE["b_click"]:
        settings.status = "保存中 / saving..."
        _queue_save()
    _STATE["b_click"] = b_click

    if x_click and not _STATE["x_click"]:
        try:
            mode = mesh.cycle_select_mode(context)
            settings.status = f"select mode: {mode}"
            _toast({"VERT": "顶点 / Vertex", "EDGE": "边 / Edge", "FACE": "面 / Face"}.get(mode, mode))
        except Exception as exc:  # noqa: BLE001
            settings.status = f"mode error: {exc}"
    _STATE["x_click"] = x_click

    # 4) left squeeze = undo
    if squeeze_l and not _STATE["squeeze_l"]:
        try:
            settings.status = "undo" if history_step(context) else "nothing to undo"
        except Exception as exc:  # noqa: BLE001
            settings.status = f"undo error: {exc}"
    _STATE["squeeze_l"] = squeeze_l

    now = time.time()
    if now - _STATE["last"] >= 0.25:
        _STATE["last"] = now
        try:
            with open(LOG_PATH, "a", encoding="utf-8") as handle:
                handle.write(f"{now:.2f} " + _log_line(context, 0, "L") + "\n")
                handle.write(f"{now:.2f} " + _log_line(context, 1, "R") + "\n")
        except Exception:  # noqa: BLE001
            pass
    return 0.05
