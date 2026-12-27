"""World-space hit candidates. Index only during active sessions."""
from mathutils import kdtree
from mathutils.bvhtree import BVHTree


class Index:
    def __init__(self, obj, bm, kind):
        self.owner = bm
        self.matrix = obj.matrix_world.copy()
        self.kind = kind
        self.counts = (len(bm.verts), len(bm.edges), len(bm.faces))
        self.padding = 0.0
        matrix = self.matrix
        if kind == "FACE":
            bm.verts.index_update()
            bm.faces.index_update()
            vertices = [matrix @ v.co for v in bm.verts]
            triangles = bm.calc_loop_triangles()
            self.faces = [tri[0].face.index for tri in triangles]
            polygons = [tuple(loop.vert.index for loop in tri) for tri in triangles]
            self.tree = BVHTree.FromPolygons(vertices, polygons, all_triangles=True)
        else:
            items = bm.verts if kind == "VERT" else bm.edges
            self.tree = kdtree.KDTree(len(items))
            for i, item in enumerate(items):
                if kind == "VERT":
                    point = matrix @ item.co
                else:
                    a, b = (matrix @ v.co for v in item.verts)
                    point = (a + b) * 0.5
                    self.padding = max(self.padding, (a - b).length * 0.5)
                self.tree.insert(point, i)
            self.tree.balance()

    def valid(self, obj, bm, kind):
        return (self.owner.is_valid and self.kind == kind and self.matrix == obj.matrix_world
                and self.counts == (len(bm.verts), len(bm.edges), len(bm.faces)))

    def query(self, bm, point, radius, segment_distance):
        if self.kind == "FACE":
            bm.faces.ensure_lookup_table()
            best = {}
            for _, _, i, distance in self.tree.find_nearest_range(point, radius + 1e-6):
                face = self.faces[i]
                best[face] = min(best.get(face, float("inf")), distance)
            for i in sorted(best):
                if not bm.faces[i].hide:
                    yield i, bm.faces[i], best[i]
            return
        items = bm.verts if self.kind == "VERT" else bm.edges
        items.ensure_lookup_table()
        hits = self.tree.find_range(point, radius + self.padding + 1e-6)
        for _, i, distance in sorted(hits, key=lambda hit: hit[1]):
            item = items[i]
            if item.hide:
                continue
            if self.kind == "EDGE":
                a, b = (self.matrix @ v.co for v in item.verts)
                distance = segment_distance(point, a, b)
            yield i, item, distance


class Snap:
    """Frozen snap candidates excluding moving geometry."""

    def __init__(self, mode, targets, step):
        self.mode = mode
        self.step = step
        self.previous = None
        self.label = ""
        self.tree = None
        points = []
        faces = []
        self.labels = []
        for obj, bm, excluded in targets:
            m = obj.matrix_world
            bm.verts.index_update()
            if mode == "FACE":
                for tri in bm.calc_loop_triangles():
                    if tri[0].face.hide or any(l.vert.index in excluded for l in tri):
                        continue
                    faces.append(tuple(range(len(points), len(points) + 3)))
                    points.extend(m @ l.vert.co for l in tri)
                    self.labels.append(obj.name)
            elif mode in ("VERT", "EDGE"):
                for item in bm.verts if mode == "VERT" else bm.edges:
                    verts = (item,) if mode == "VERT" else item.verts
                    if item.hide or any(v.index in excluded for v in verts):
                        continue
                    points.append(m @ (item.co if mode == "VERT" else (verts[0].co + verts[1].co) * 0.5))
                    self.labels.append(obj.name)
        if points and mode == "FACE":
            self.tree = BVHTree.FromPolygons(points, faces, all_triangles=True)
        elif points:
            self.tree = kdtree.KDTree(len(points))
            for i, co in enumerate(points):
                self.tree.insert(co, i)
            self.tree.balance()

    def resolve(self, origin, delta, project):
        current = origin + delta
        self.label = ""
        if self.mode == "GRID":
            target = current.copy()
            for i, x in enumerate(current):
                target[i] = round(x / self.step) * self.step
            self.label = "Grid"
            return project(target - origin)
        if self.tree is None:
            return delta
        if self.mode == "FACE":
            hit = self.tree.find_nearest(current, self.step)
            if not hit or hit[0] is None:
                return delta
            target, _, index, _ = hit
        else:
            target, index, distance = self.tree.find(current)
            if self.previous and (self.previous[0] - current).length <= self.step * 1.25:
                target, index = self.previous
            elif distance > self.step:
                self.previous = None
                return delta
        candidate = target - origin
        if (project(candidate) - candidate).length > 1e-6:
            self.label = "× Axis"
            return delta
        if self.mode != "FACE":
            self.previous = (target, index)
        self.label = self.labels[index]
        return candidate
