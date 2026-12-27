"""Check of the latched-brush state machine and the radius dial.

Both pieces are pure math / edge detection, but they live in `core/session.py`,
which imports `bpy`, so the test has to run inside Blender:

    blender --background --factory-startup --python tests/latch_logic_test.py

Exit code 0 means every assertion held.
"""

import importlib
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(_ROOT))
sys.modules["blender_vr_tweak"] = importlib.import_module(os.path.basename(_ROOT))

import bpy  # noqa: E402  (only importable inside Blender)

from blender_vr_tweak.core import session  # noqa: E402

_FAILED = []


def check(name, condition, detail=""):
    if condition:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name} {detail}")
        _FAILED.append(name)


def dial():
    print("dial: trigger travel -> brush radius")
    check("minimum before release", session._active_radius(session.BRUSH_TAP_OFF) == 0.003)
    check("maximum at full travel", session._active_radius(1.0) == 0.020)
    radii = [session._dial_radius(t) for t in (0.0, 0.25, 0.5, 0.75, 1.0)]
    print(f"  radii mm = {[round(r * 1000.0, 2) for r in radii]}")
    check("released = 3 mm", abs(radii[0] - 0.003) < 1e-9, radii[0])
    check("pressed = 20 mm", abs(radii[-1] - 0.020) < 1e-9, radii[-1])
    check("monotonic", all(radii[i] < radii[i + 1] for i in range(len(radii) - 1)), radii)
    check("0.5 mm grid", all(abs(r / 0.0005 - round(r / 0.0005)) < 1e-6 for r in radii), radii)
    check("clamped low", session._dial_radius(-1.0) == 0.003)
    check("clamped high", session._dial_radius(4.0) == 0.020)


class _Settings:
    status = ""


def latch():
    print("latch: double tap toggles, a long press does not")
    settings = _Settings()
    context = bpy.context
    session._STATE.update({
        "brush_latch": False, "tap_armed": False,
        "trigger_down_at": 0.0, "last_tap_at": 0.0,
    })

    def feed(*pairs):
        for stamp, analog in pairs:
            session._update_brush_toggle(context, settings, analog, stamp)
        return session._STATE["brush_latch"]

    state = feed((100.0, 0.9), (100.1, 0.0))
    check("single tap keeps it off", state is False, state)

    state = feed((100.3, 0.9), (100.4, 0.0))
    check("second tap switches it on", state is True, state)

    state = feed((101.0, 0.9), (101.6, 0.0), (102.0, 0.9), (102.6, 0.0))
    check("two long presses do not toggle", state is True, state)

    state = feed((103.0, 0.9), (103.1, 0.0), (103.3, 0.9), (103.4, 0.0))
    check("double tap switches it off", state is False, state)

    state = feed((105.0, 0.9), (105.1, 0.0))
    check("lone tap keeps it off", state is False, state)
    state = feed((106.0, 0.9), (106.1, 0.0))
    check("two taps far apart do not toggle", state is False, state)
    state = feed((106.3, 0.9), (106.4, 0.0))
    check("re-armed after a gap", state is True, state)


def modes():
    print("modes: R3 cycles select -> push -> bump -> select (鼓/吸 are one mode)")
    settings = _Settings()
    context = bpy.context
    session._STATE.update({"brush_mode": "select", "sculpt": None})
    seen = [session._cycle_brush_mode(context, settings) for _step in range(3)]
    check("three distinct modes", len(set(seen)) == 3, seen)
    check("back to select after one round", session._STATE["brush_mode"] == "select",
          session._STATE["brush_mode"])
    again = session._cycle_brush_mode(context, settings)
    print(f"  cycle = {seen} then {again}")
    check("wraps back to push", again == seen[0], again)
    session._STATE["brush_mode"] = "select"


def falloff():
    print("sculpt: falloff is smooth, 1.0 in the core, 0 at the rim")
    from blender_vr_tweak.core import mesh as mesh_mod
    values = [mesh_mod.brush_weight(mm * 0.001, 0.006) for mm in range(0, 7)]
    print(f"  weights = {[round(v, 3) for v in values]}")
    check("centre = 1", abs(values[0] - 1.0) < 1e-9, values[0])
    check("rim = 0", abs(values[6]) < 1e-9, values[6])
    check("monotonic", all(values[i] >= values[i + 1] for i in range(len(values) - 1)), values)
    check("zero radius is safe", mesh_mod.brush_weight(0.0, 0.0) == 0.0)


def sloppy():
    print("latch: jitter below the press threshold must not double count")
    settings = _Settings()
    context = bpy.context
    session._STATE.update({
        "brush_latch": False, "tap_armed": False,
        "trigger_down_at": 0.0, "last_tap_at": 0.0,
    })
    for index, analog in enumerate((0.6, 0.5, 0.6, 0.5, 0.6, 0.5)):
        session._update_brush_toggle(context, settings, analog, 200.0 + index * 0.05)
    check("noise does not toggle", session._STATE["brush_latch"] is False)


def main():
    dial()
    route = session._route_trigger
    for _ in range(2):
        assert route(0, 1, "save") == "panel"
        assert route(1, 1, None) == "panel"
        assert route(0, 0, None) == "panel"
    for l, r in ((1, 0), (0, 1)):
        assert route(0, 1, None) == "brush"
        assert route(1, 1, None) == "pinch"
        assert route(l, r, None) == "pinch"
        assert route(0, 0, None) == "pinch"
        assert not session._STATE["tap_armed"] and not session._STATE["last_tap_at"]
    latch()
    modes()
    falloff()
    sloppy()
    if _FAILED:
        print(f"LATCH_LOGIC_FAILED: {len(_FAILED)} -> {_FAILED}")
        return 1
    print("LATCH_LOGIC_OK")
    return 0


sys.exit(main())
