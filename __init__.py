# SPDX-License-Identifier: GPL-3.0-or-later
"""En-VR — P0 add-on entry point.

P0 scope: start an XR session, draw the controller tip + brush ring, and log
every action value so the real Pico mapping can be measured.
"""
import bpy
from bpy.props import IntProperty, BoolProperty, EnumProperty, FloatProperty, FloatVectorProperty, StringProperty
from bpy.types import Operator, Panel, PropertyGroup

from .core import mesh, modeling, practice, session, undo
from .ui import overlay, resources
from .xr import actions, tip


class VRTweakSettings(PropertyGroup):
    running: BoolProperty(name="Running", default=False, options={"SKIP_SAVE"})
    status: StringProperty(name="Status", default="idle")
    hand: EnumProperty(
        name="Hand",
        items=[("RIGHT", "Right", "Use the right controller"), ("LEFT", "Left", "Use the left controller")],
        default="RIGHT",
    )
    tip_offset: FloatVectorProperty(
        name="Tip Offset",
        description="Offset from the grip pose to the controller tip (grip space, meters)",
        size=3,
        default=(0.0, 0.0, -0.055),
        subtype="TRANSLATION",
    )
    tip_source: EnumProperty(
        name="Tip Source",
        description="Where the orange brush ring is anchored",
        items=[
            ("AIM", "Aim axis", "Follow Blender's aim pose (tri-color axis)"),
            ("GRIP", "Grip origin", "Follow the grip pose (white ring)"),
            ("OFFSET", "Grip + offset", "Follow the calibrated offset"),
        ],
        default="AIM",
    )
    vertical_move: BoolProperty(
        name="Vertical Move",
        description="Left stick up/down moves vertically instead of forward/back",
        default=False,
    )
    move_speed: FloatProperty(
        name="Move Speed",
        description="Left stick locomotion speed (m/s, scaled by the XR base/navigation scale)",
        default=0.5,
        min=0.1,
        max=3.0,
    )
    invert_stick_x: BoolProperty(
        name="Invert Stick X",
        description="Flip the thumbstick left/right axis (strafe + snap turn); use when they go the wrong way",
        default=False,
    )
    invert_stick_y: BoolProperty(
        name="Invert Stick Y",
        description="Flip the thumbstick forward/back axis",
        default=False,
    )
    invert_grab: BoolProperty(
        name="Invert Two-Hand View",
        description="Flip the translation/rotation direction of two-handed view navigation",
        default=False,
    )
    pinch_gain: FloatProperty(
        name="Pinch Gain",
        description="Scale change per meter of hand movement",
        default=2.0,
        min=0.2,
        max=10.0,
    )
    view_pinch_gain: FloatProperty(
        name="View Pinch Gain",
        description="Separate zoom gain for the scene view",
        default=0.25,
        min=0.05,
        max=5.0,
    )
    pinch_invert: BoolProperty(
        name="Invert View Pinch",
        description="Invert the view zoom direction when pinching",
        default=True,
    )
    turn_angle: FloatProperty(
        name="Turn Angle",
        description="Right stick snap turn (degrees)",
        default=30.0,
        min=10.0,
        max=90.0,
    )
    smooth_strength: FloatProperty(
        name="Smooth Strength",
        description="Laplacian smoothing strength while A is held",
        default=0.5,
        min=0.05,
        max=1.0,
    )
    keypad: BoolProperty(name="数字盘替换帮助页 / Keypad", default=False)
    numeric_mode: EnumProperty(name="输入单位 / Input", items=[
        ("MM", "位移 / mm", ""), ("DEG", "旋转 / °", ""), ("SCALE", "缩放 / ×", "")], default="MM")
    pivot: EnumProperty(name="枢轴 / Pivot", items=[
        ("CENTER", "各选区中心 / Centers", ""), ("CURSOR", "游标 / Cursor", ""),
        ("ACTIVE", "活动点 / Active", "")], default="CENTER")
    proportional: FloatProperty(name="影响半径 / Falloff", subtype="DISTANCE", min=0, default=0)
    linked_falloff: BoolProperty(name="仅相连 / Connected only", default=True)
    snap: EnumProperty(name="吸附 / Snap", items=[
        ("OFF", "关 / Off", ""), ("GRID", "格点 / Grid", ""), ("VERT", "顶点 / Vertex", ""),
        ("EDGE", "边中点 / Midpoint", ""), ("FACE", "表面 / Surface", "")], default="OFF")
    snap_base: EnumProperty(name="基点 / Base", items=[
        ("CENTER", "中心 / Center", ""), ("START", "笔尖 / Tip", ""),
        ("ACTIVE", "活动点 / Active", "")], default="CENTER")
    snap_step: FloatProperty(name="间距或阈值 / Step", subtype="DISTANCE", default=0.005, min=0.000001)
    select_action: EnumProperty(name="选区 / Selection", items=[
        ("CLASSIC", "原有刷选 / Classic", ""), ("ADD", "添加 / Add", ""),
        ("REMOVE", "减选 / Subtract", ""), ("REPLACE", "替换 / Replace", "")], default="CLASSIC")
    through: BoolProperty(name="穿透 / Through", default=False)
    record_input: BoolProperty(name="匿名输入回放 / Record inputs", default=False, options={"SKIP_SAVE"})
    haptics: BoolProperty(name="触觉反馈 / Haptics", default=True)
    quick_home: BoolProperty(name="快捷首页 / Quick home", default=False)
    mirror: EnumProperty(name="局部镜像 / Mirror", items=[
        ("OFF", "关闭 / Off", ""), ("X", "X", ""), ("Y", "Y", ""), ("Z", "Z", "")], default="OFF")
    detail: EnumProperty(name="推模式工具 / Push tool", items=[
        ("PUSH", "推 / Push", ""), ("SMOOTH", "局部平滑 / Smooth", ""),
        ("MASK", "涂遮罩 / Mask", ""), ("ERASE", "擦遮罩 / Erase", "")], default="PUSH")
    stabilize: FloatProperty(name="稳定距离 / Stabilize", subtype="DISTANCE", min=0, max=0.1, default=0)
    strength: FloatProperty(name="鼓吸强度 / Strength", min=0, max=2, default=1)
    time_strength: BoolProperty(name="按时间累计 / Time based", default=False)
    spacing: FloatProperty(name="鼓吸补点间距 / Radius spacing", min=0, max=2, default=0)
    plane_scrape: BoolProperty(name="推模式平面刮削 / Planar scrape", default=False)
    strict_radius: BoolProperty(name="严格球内 / Strict radius", default=False)
    connected_only: BoolProperty(name="仅连通表面 / Connected surface", default=False)
    same_facing: BoolProperty(name="过滤反面 / Same facing", default=False)
    constraint: EnumProperty(
        name="拖动约束 / Constraint",
        items=[("FREE", "自由 / Free", "")] + [(axis, axis, "") for axis in ("X", "Y", "Z", "XY", "XZ", "YZ")],
        default="FREE",
    )
    orientation: EnumProperty(
        name="方向 / Orientation",
        items=[("WORLD", "世界 / World", ""), ("LOCAL", "物体 / Local", "")],
        default="WORLD",
    )
    brush_radius: FloatProperty(
        name="Brush Radius",
        description="Radius of the orange brush ball at the right controller tip; "
                    "also the pick / brush-select / sculpt range (in VR: double tap the "
                    "right trigger to toggle, hold it to dial 3-20 mm)",
        default=0.006,
        min=0.003,
        max=0.020,
        subtype="DISTANCE",
    )


class VRTWEAK_OT_mask(Operator):
    bl_idname = "vrtweak.mask"
    bl_label = "遮罩 / Mask"
    invert: BoolProperty(default=False)

    def execute(self, context):
        session._end_sculpt(context)
        mesh.mask_action(context, "INVERT" if self.invert else "CLEAR")
        return {"FINISHED"}


class VRTWEAK_OT_model(Operator):
    bl_idname = "vrtweak.model"
    bl_label = "创建编辑副本 / Create editable copy"
    bl_options = {"REGISTER", "UNDO"}
    operation: EnumProperty(name="工具 / Tool", items=modeling.TOOLS)
    size: FloatVectorProperty(name="尺寸 / mm", default=(100, 60, 10), min=0.001)
    amount: FloatProperty(name="距离 / mm", default=2)
    depth: FloatProperty(name="深度 / mm", default=0)
    segments: IntProperty(name="段数 / Cuts", default=3, min=1, max=256)
    slide: FloatProperty(name="滑移 / Slide", default=0, min=-0.95, max=0.95)
    profile: FloatProperty(name="轮廓 / Profile", default=0.5, min=0, max=1)
    axis: EnumProperty(name="方向 / Axis", items=[(a, a, "") for a in ("NORMAL", "X", "Y", "Z")])

    def build(self, context, apply=False):
        return mesh.model(context, self.operation, apply=apply, size=self.size, amount=self.amount,
                          depth=self.depth, axis=self.axis, segments=self.segments, slide=self.slide,
                          profile=self.profile)

    def invoke(self, context, event):
        self.check(context)
        return context.window_manager.invoke_props_dialog(self, width=420)

    def check(self, context):
        try:
            self.summary = str(self.build(context))
        except (RuntimeError, ValueError) as exc:
            self.summary = str(exc)
        return True

    def draw(self, context):
        layout = self.layout
        for name in ("operation", "size", "axis", "amount", "depth", "segments", "profile", "slide"):
            layout.prop(self, name)
        for i in range(0, min(300, len(self.summary)), 48):
            layout.label(text=self.summary[i:i+48])

    def execute(self, context):
        try:
            result = self.build(context, True)
        except (RuntimeError, ValueError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        if "object" in result:
            session.invalidate_edits()
        return {"CANCELLED"} if result.get("cancel") else {"FINISHED"}


class VRTWEAK_OT_focus(Operator):
    bl_idname = "vrtweak.focus"
    bl_label = "聚焦 / Focus"
    seated: BoolProperty(default=False)

    def execute(self, context):
        if not session._is_running(context) or not session._focus(context, self.seated):
            return {"CANCELLED"}
        return {"FINISHED"}


class VRTWEAK_OT_practice(Operator):
    bl_idname = "vrtweak.practice"
    bl_label = "练习 / Practice"
    action: EnumProperty(items=[(s, s, "") for s in ("START", "CHECK", "SKIP", "EXIT")])

    def execute(self, context):
        try:
            if self.action == "START":
                practice.start(context)
            elif self.action == "EXIT":
                practice.finish(context)
            elif not practice.advance(context, self.action == "SKIP"):
                self.report({"WARNING"}, "请重试 / Retry")
        except (RuntimeError, OSError, ReferenceError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


class VRTWEAK_OT_safe_remove(Operator):
    bl_idname = "vrtweak.safe_remove"
    bl_label = "备份并执行 / Back up and apply"
    operation: EnumProperty(items=[("delete", "删除 / Delete", ""), ("merge", "合并 / Merge", "")])

    def invoke(self, context, event):
        self.identity = mesh.removal_identity(context)
        self.preview = mesh.preview_removal(context, self.operation)
        return context.window_manager.invoke_props_dialog(self, width=380)

    def draw(self, context):
        self.layout.label(text=f"移除顶点 / Vertices removed: {self.preview['removed']}")
        self.layout.label(text="无法在 VR 撤销 / No VR undo", icon="ERROR")

    def execute(self, context):
        try:
            if getattr(self, "identity", None) != mesh.removal_identity(context):
                raise RuntimeError("请重新预览 / Preview again")
            session.safe_removal(context, self.operation, identity=self.identity)
        except (RuntimeError, OSError, ValueError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


class VRTWEAK_OT_measure(Operator):
    bl_idname = "vrtweak.measure"
    bl_label = "测量选区 / Measure selection"

    def execute(self, context):
        result = mesh.measurements(context)
        if not result:
            self.report({"WARNING"}, "请先选择顶点 / Select vertices")
            return {"CANCELLED"}
        size = " × ".join(f"{x * 1000:.3f}" for x in result["size_m"])
        text = f"尺寸 / XYZ: {size} mm"
        if "distance_m" in result:
            text += f" · 距离 / D: {result['distance_m'] * 1000:.3f} mm"
        if "angle_deg" in result:
            text += f" · 夹角 / Angle: {result['angle_deg']:.2f}°"
        context.scene.vrtweak.status = text
        self.report({"INFO"}, text)
        return {"FINISHED"}


class VRTWEAK_OT_cancel_stroke(Operator):
    bl_idname = "vrtweak.cancel_stroke"
    bl_label = "取消雕塑笔画 / Cancel stroke"

    def execute(self, context):
        return {"FINISHED"} if session.cancel_stroke(context) else {"CANCELLED"}


class VRTWEAK_OT_calibrate(Operator):
    bl_idname = "vrtweak.calibrate"
    bl_label = "笔尖校准 / Calibrate tip"
    reset: BoolProperty(default=False)

    def execute(self, context):
        settings = context.scene.vrtweak
        if self.reset:
            settings.property_unset("tip_offset")
            settings.property_unset("tip_source")
            return {"FINISHED"}
        if not session._is_running(context):
            self.report({"ERROR"}, "请先启动 VR / Start VR first")
            return {"CANCELLED"}
        hand = 1 if settings.hand == "RIGHT" else 0
        loc, rotation = actions.pose(context, hand)
        try:
            scale = context.window_manager.xr_session_state.navigation_scale
            offset = tip.calibrate(loc, rotation, context.scene.cursor.location, scale)
        except ValueError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        settings.tip_offset = offset
        settings.tip_source = "OFFSET"
        return {"FINISHED"}


class VRTWEAK_OT_start(Operator):
    bl_idname = "vrtweak.start"
    bl_label = "Start En-VR (P0)"
    bl_description = "Start XR, draw the controller tip and log all inputs"

    @classmethod
    def poll(cls, context):
        try:
            return not bpy.types.XrSessionState.is_running(context)
        except Exception:  # noqa: BLE001
            return False

    def execute(self, context):
        try:
            session.start(context)
        except Exception as exc:  # noqa: BLE001
            self.report({"ERROR"}, f"En-VR start failed: {exc}")
            return {"CANCELLED"}
        self.report({"INFO"}, f"En-VR P0 started, log: {session.LOG_PATH}")
        return {"FINISHED"}


class VRTWEAK_OT_stop(Operator):
    bl_idname = "vrtweak.stop"
    bl_label = "Stop En-VR"
    bl_description = "Stop the XR session and clean up the P0 overlay"

    @classmethod
    def poll(cls, context):
        try:
            return bpy.types.XrSessionState.is_running(context)
        except Exception:  # noqa: BLE001
            return False

    def execute(self, context):
        session.stop(context)
        self.report({"INFO"}, "En-VR stopped")
        return {"FINISHED"}


class VRTWEAK_OT_undo(Operator):
    bl_idname = "vrtweak.undo"
    bl_label = "Undo (En-VR)"
    bl_description = "Undo the last VR translate"

    @classmethod
    def poll(cls, context):
        return bool(mesh.objects_in_edit(context))

    def execute(self, context):
        ok = session.history_step(context)
        self.report({"INFO"} if ok else {"WARNING"}, "Undone" if ok else "Nothing to undo")
        return {"FINISHED"}


class VRTWEAK_OT_redo(Operator):
    bl_idname = "vrtweak.redo"
    bl_label = "Redo (En-VR)"
    bl_description = "Redo the last undone VR translate"

    @classmethod
    def poll(cls, context):
        return bool(mesh.objects_in_edit(context))

    def execute(self, context):
        ok = session.history_step(context, redo=True)
        self.report({"INFO"} if ok else {"WARNING"}, "Redone" if ok else "Nothing to redo")
        return {"FINISHED"}


class VRTWEAK_OT_save(Operator):
    bl_idname = "vrtweak.save"
    bl_label = "Save"
    bl_description = "Save the current .blend file"

    def execute(self, context):
        try:
            path = session.save_project()
        except Exception as exc:  # noqa: BLE001
            self.report({"ERROR"}, f"Save failed: {exc}")
            return {"CANCELLED"}
        self.report({"INFO"}, f"已保存 / Saved: {path}")
        return {"FINISHED"}


class VRTWEAK_PT_panel(Panel):
    bl_label = "En-VR (P0)"
    bl_idname = "VRTWEAK_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "En-VR"

    def draw(self, context):
        layout = self.layout
        settings = context.scene.vrtweak
        if not settings.running:
            col = layout.column(align=True)
            col.label(text="1. 选中一个网格物体（可多选）", icon="INFO")
            col.label(text="2. 点下面按钮进入 VR", icon="INFO")
            col.label(text="3. 头显里：右扳机刷选，右握把拖动", icon="INFO")
            layout.operator("vrtweak.start", text="开始 En-VR 微调", icon="PLAY")
        else:
            layout.operator("vrtweak.stop", text="停止 VR", icon="PAUSE")
        if practice.active(context):
            step = practice._STATE["step"]
            if step < len(practice.STEPS):
                layout.label(text=practice.STEPS[step])
                row = layout.row(align=True)
                row.operator("vrtweak.practice", text="检查 / Retry").action = "CHECK"
                row.operator("vrtweak.practice", text="跳过 / Skip").action = "SKIP"
            else:
                layout.label(text=practice._STATE["saved"] or "结束 / Done")
            layout.operator("vrtweak.practice", text="返回原场景 / Return").action = "EXIT"
        elif not settings.running and context.mode == "OBJECT":
            layout.operator("vrtweak.practice", text="五分钟练习 / Practice").action = "START"
        for issue in session.diagnostics(context):
            layout.label(text=issue, icon="INFO")
        layout.label(text=f"Status: {settings.status}")
        try:
            sel = mesh.selection(context)
            layout.label(text=f"Selected: {sum(len(v) for v in sel.values())} verts / {len(sel)} objects")
        except Exception:  # noqa: BLE001
            pass
        box = layout.box()
        box.label(text="手柄与笔尖 / Controller")
        box.prop(settings, "hand")
        tool_hand = "左 / Left" if settings.hand == "LEFT" else "右 / Right"
        box.label(text=f"笔尖 / Tip: {tool_hand}")
        box.label(text="左手面板 · 右手射线 / L panel · R aim")
        box.prop(settings, "tip_source")
        box.label(text="笔尖对准 3D 游标 / Touch 3D cursor")
        row = box.row(align=True)
        row.operator("vrtweak.calibrate", text="校准 / Set")
        row.operator("vrtweak.calibrate", text="重置 / Reset").reset = True
        box.prop(settings, "tip_offset")
        box = layout.box()
        box.label(text="选区与笔刷 / Selection & brush")
        box.prop(settings, "brush_radius")
        box.label(text=f"刷半径 / Brush: {settings.brush_radius * 1000.0:.1f} mm"
                       f"（VR 内：双击右扳机开关，按住调 3–20 mm，R3 换模式）")
        if session._STATE.get("sculpt") is not None:
            box.operator("vrtweak.cancel_stroke")
        box.prop(settings, "select_action")
        if settings.select_action != "CLASSIC":
            box.prop(settings, "through")
        box.prop(settings, "record_input")
        box.prop(settings, "haptics")
        box.prop(settings, "quick_home")
        box = layout.box()
        box.label(text="雕塑与保护 / Sculpt")
        box.prop(settings, "mirror")
        box.prop(settings, "detail")
        row = box.row(align=True)
        row.operator("vrtweak.mask", text="反转 / Invert").invert = True
        row.operator("vrtweak.mask", text="清空 / Clear")
        box.prop(settings, "stabilize")
        box.prop(settings, "strength")
        box.prop(settings, "time_strength")
        box.prop(settings, "spacing")
        box.prop(settings, "plane_scrape")
        box.prop(settings, "strict_radius")
        box.prop(settings, "connected_only")
        box.prop(settings, "same_facing")
        box = layout.box()
        box.label(text="网格与精度 / Modeling")
        row = box.row(align=True)
        row.operator("vrtweak.safe_remove", text="预览删除 / Delete").operation = "delete"
        row.operator("vrtweak.safe_remove", text="预览合并 / Merge").operation = "merge"
        box.operator("vrtweak.measure")
        if not settings.running:
            box.operator("vrtweak.model", text="建模预览 / Model preview")
        if not settings.quick_home:
            box.prop(settings, "keypad")
            if settings.keypad:
                box.prop(settings, "numeric_mode")
        box.prop(settings, "pivot")
        box.prop(settings, "proportional")
        if settings.proportional:
            box.prop(settings, "linked_falloff")
        box.prop(settings, "snap")
        if settings.snap != "OFF":
            box.prop(settings, "snap_base")
            box.prop(settings, "snap_step")
        box.prop(settings, "constraint")
        if settings.constraint != "FREE":
            box.prop(settings, "orientation")
        box.prop(settings, "smooth_strength")
        if settings.running:
            row = box.row(align=True)
            row.operator("vrtweak.focus", text="聚焦 / Focus")
            row.operator("vrtweak.focus", text="坐姿 / Seated").seated = True
        box = layout.box()
        box.label(text="视图与导航 / Navigation")
        box.prop(settings, "vertical_move")
        box.prop(settings, "move_speed")
        box.prop(settings, "turn_angle")
        box.prop(settings, "invert_stick_x")
        box.prop(settings, "invert_stick_y")
        box.prop(settings, "invert_grab")
        box.prop(settings, "pinch_gain")
        box.prop(settings, "view_pinch_gain")
        box.prop(settings, "pinch_invert")
        row = layout.row(align=True)
        row.operator("vrtweak.undo", icon="LOOP_BACK")
        row.operator("vrtweak.redo", icon="LOOP_FORWARDS")
        row.operator("vrtweak.save", icon="FILE_TICK")
        layout.label(text=f"Log: {session.LOG_PATH}")


_DETACHED = []


@bpy.app.handlers.persistent
def _before_save(*_args):
    for obj in list(bpy.data.objects):
        if not resources.owned(obj):
            continue
        for collection in tuple(obj.users_collection):
            if not collection.library:
                _DETACHED.append((collection, obj))
                collection.objects.unlink(obj)


@bpy.app.handlers.persistent
def _restore_helpers(*_args):
    while _DETACHED:
        collection, obj = _DETACHED.pop()
        try:
            if obj.name not in collection.objects:
                collection.objects.link(obj)
        except (ReferenceError, RuntimeError):
            # A different save handler may have removed this helper.
            continue


@bpy.app.handlers.persistent
def _before_load(*_args):
    if bpy.app.timers.is_registered(session._save_async):
        bpy.app.timers.unregister(session._save_async)
    if session._STATE["timer"] is not None:
        session._cleanup(bpy.context)
    session.invalidate_edits()
    _DETACHED.clear()


@bpy.app.handlers.persistent
def _on_native_history(*_args):
    session.invalidate_edits()


@bpy.app.handlers.persistent
def _on_native_history_done(*_args):
    # Undo/redo restores the helper objects but drops cached Python wrappers.
    try:
        session._refresh_ui(bpy.context)
    except Exception:  # noqa: BLE001
        pass


@bpy.app.handlers.persistent
def _on_load(*_args):
    """Re-register the XR start handler: loading a .blend can clear handlers."""
    if mesh.external_updates not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(mesh.external_updates)
    practice._STATE.clear()
    resources.reset()
    overlay.release_materials(discard=True)
    session.invalidate_edits()
    try:
        bpy.context.scene.vrtweak.running = False
    except Exception:  # noqa: BLE001
        # register() also runs under Blender's restricted context (extension install / startup).
        pass
    if actions.session_pre not in bpy.app.handlers.xr_session_start_pre:
        bpy.app.handlers.xr_session_start_pre.append(actions.session_pre)


def _header(self, context):
    self.layout.operator("vrtweak.start", text="En-VR", icon="VIEW_CAMERA")


def _menu(self, context):
    self.layout.separator()
    self.layout.operator("vrtweak.start", text="En-VR (微调)")


classes = (
    VRTweakSettings,
    VRTWEAK_OT_mask,
    VRTWEAK_OT_model,
    VRTWEAK_OT_focus,
    VRTWEAK_OT_practice,
    VRTWEAK_OT_safe_remove,
    VRTWEAK_OT_measure,
    VRTWEAK_OT_cancel_stroke,
    VRTWEAK_OT_calibrate,
    VRTWEAK_OT_start,
    VRTWEAK_OT_stop,
    VRTWEAK_OT_undo,
    VRTWEAK_OT_redo,
    VRTWEAK_OT_save,
    VRTWEAK_PT_panel,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.vrtweak = bpy.props.PointerProperty(type=VRTweakSettings)
    if actions.session_pre not in bpy.app.handlers.xr_session_start_pre:
        bpy.app.handlers.xr_session_start_pre.append(actions.session_pre)
    bpy.app.handlers.depsgraph_update_post.append(mesh.external_updates)
    bpy.app.handlers.undo_pre.append(_on_native_history)
    bpy.app.handlers.redo_pre.append(_on_native_history)
    bpy.app.handlers.undo_post.append(_on_native_history_done)
    bpy.app.handlers.redo_post.append(_on_native_history_done)
    bpy.app.handlers.save_pre.append(_before_save)
    bpy.app.handlers.save_post.append(_restore_helpers)
    bpy.app.handlers.save_post_fail.append(_restore_helpers)
    bpy.app.handlers.load_pre.append(_before_load)
    bpy.app.handlers.load_post.append(_on_load)
    _on_load()
    bpy.types.VIEW3D_HT_header.append(_header)
    bpy.types.VIEW3D_MT_view.append(_menu)


def unregister():
    practice._STATE.clear()
    session._STATE["trace"].clear()
    if bpy.app.timers.is_registered(session._save_async):
        bpy.app.timers.unregister(session._save_async)
    for handlers, fn in ((bpy.app.handlers.depsgraph_update_post, mesh.external_updates),
                         (bpy.app.handlers.load_pre, _before_load),
                         (bpy.app.handlers.undo_pre, _on_native_history),
                         (bpy.app.handlers.redo_pre, _on_native_history),
                         (bpy.app.handlers.undo_post, _on_native_history_done),
                         (bpy.app.handlers.redo_post, _on_native_history_done),
                         (bpy.app.handlers.save_pre, _before_save),
                         (bpy.app.handlers.save_post, _restore_helpers),
                         (bpy.app.handlers.save_post_fail, _restore_helpers)):
        try:
            handlers.remove(fn)
        except ValueError:
            # Handlers may already have been cleared during reload.
            pass
    try:
        session.stop(bpy.context)
    except Exception:  # noqa: BLE001
        pass
    overlay.remove()
    if actions.session_pre in bpy.app.handlers.xr_session_start_pre:
        bpy.app.handlers.xr_session_start_pre.remove(actions.session_pre)
    try:
        if _on_load in bpy.app.handlers.load_post:
            bpy.app.handlers.load_post.remove(_on_load)
        bpy.types.VIEW3D_HT_header.remove(_header)
        bpy.types.VIEW3D_MT_view.remove(_menu)
    except Exception:  # noqa: BLE001
        pass
    del bpy.types.Scene.vrtweak
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
