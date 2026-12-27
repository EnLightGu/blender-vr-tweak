"""Factory-only headless baseline. Timing excludes rendering and XR transport."""
import importlib
from pathlib import Path
import platform
import statistics
import sys
import tempfile
from time import perf_counter

import bpy
from mathutils import Vector

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root.parent))
session = importlib.import_module(root.name + ".core.session")
mesh = importlib.import_module(root.name + ".core.mesh")
ctx = bpy.context
assert bpy.app.background and not bpy.data.filepath
print("BASELINE", bpy.app.version_string, platform.processor(), "headless CPU, XR/GPU excluded")


def measure(label, action):
    action(0)
    samples = []
    for i in range(3):
        start = perf_counter()
        action(i)
        samples.append(round(1000 * (perf_counter() - start), 3))
    print("BENCH", count, label, samples, "median_ms", statistics.median(samples), flush=True)


with tempfile.TemporaryDirectory() as temp:
    for x, y in ((100, 100), (400, 250), (1000, 1000)):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=x-1, y_subdivisions=y-1, size=2)
        obj = ctx.object
        mesh.ensure_edit(ctx)
        mesh.deselect_all(ctx)
        bm = mesh.bm_for(obj)
        count = len(bm.verts)
        bm.verts.ensure_lookup_table()
        v = bm.verts[count // 2]
        v.select_set(True)
        move = mesh.Translate()
        assert move.begin(ctx)
        measure("pick", lambda i: mesh.pick_element(ctx, (0.01 * i, 0, 0), 0.006))
        mesh.cache_queries(True)
        start = perf_counter()
        mesh.pick_element(ctx, (0, 0, 0), 0.006)
        print("BENCH", count, "cold_ms", 1000 * (perf_counter() - start))
        measure("indexed", lambda i: mesh.pick_element(ctx, (0.01 * i, 0, 0), 0.006))
        mesh.cache_queries(False)
        measure("highlight", lambda i: mesh.selection_geometry(ctx))
        measure("idle_highlight", lambda i: session._refresh_selection(ctx))
        measure("write", lambda i: move.apply(ctx, Vector((0, 0, 0.001 * i))))
        measure("normals", lambda i: bm.normal_update())
        measure("save", lambda i: bpy.ops.wm.save_as_mainfile(
            filepath=str(Path(temp) / "baseline.blend"), copy=True))
        mesh.leave_edit(ctx)
print("BENCHMARK_OK")
