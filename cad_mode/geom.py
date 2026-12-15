"""Solid builders on bmesh plus mesh booleans.

All builders return closed, consistently oriented bmeshes (watertight solids) so
the boolean step can use Blender's Manifold solver.
"""

import math

import bmesh
import bpy
from mathutils import Matrix, Vector
from mathutils.geometry import tessellate_polygon

AXIS_EPS = 1e-7


class CADError(Exception):
    """Feature-level error shown in the feature list."""


# ----------------------------------------------------------------------------
# 2D helpers
# ----------------------------------------------------------------------------

def signed_area(loop):
    a = 0.0
    n = len(loop)
    for i in range(n):
        x1, y1 = loop[i]
        x2, y2 = loop[(i + 1) % n]
        a += x1 * y2 - x2 * y1
    return a * 0.5


def ccw(loop):
    return loop if signed_area(loop) >= 0 else list(reversed(loop))


def cw(loop):
    return loop if signed_area(loop) < 0 else list(reversed(loop))


def point_in_poly(pt, loop):
    x, y = pt
    inside = False
    n = len(loop)
    j = n - 1
    for i in range(n):
        xi, yi = loop[i]
        xj, yj = loop[j]
        if (yi > y) != (yj > y):
            xc = (xj - xi) * (y - yi) / (yj - yi + 1e-300) + xi
            if x < xc:
                inside = not inside
        j = i
    return inside


def clean_loop(loop, tol=1e-7):
    out = []
    for p in loop:
        if out and abs(out[-1][0] - p[0]) < tol and abs(out[-1][1] - p[1]) < tol:
            continue
        out.append((float(p[0]), float(p[1])))
    while len(out) > 1 and abs(out[0][0] - out[-1][0]) < tol and abs(out[0][1] - out[-1][1]) < tol:
        out.pop()
    return out


def interior_point(loop):
    """A point strictly inside a simple polygon (for nesting tests)."""
    lp = ccw(loop)
    n = len(lp)
    for i in range(n):
        a, b = Vector(lp[i]), Vector(lp[(i + 1) % n])
        mid = (a + b) * 0.5
        d = b - a
        if d.length < 1e-12:
            continue
        nrm = Vector((-d.y, d.x)).normalized()
        for s in (1e-4, 1e-3, 1e-2):
            scale = max(d.length, 1e-6) * s
            p = mid + nrm * scale
            if point_in_poly((p.x, p.y), lp):
                return (p.x, p.y)
    return lp[0]


def nest_loops(loops):
    """Return [(outer, [holes])] regions using even/odd nesting depth."""
    loops = [clean_loop(l) for l in loops]
    loops = [l for l in loops if len(l) >= 3 and abs(signed_area(l)) > 1e-12]
    areas = [abs(signed_area(l)) for l in loops]
    pts = [interior_point(l) for l in loops]
    parent = [-1] * len(loops)
    depth = [0] * len(loops)
    for i, li in enumerate(loops):
        best = -1
        for j, lj in enumerate(loops):
            if i == j or areas[j] <= areas[i]:
                continue
            if point_in_poly(pts[i], lj):
                depth[i] += 1
                if best < 0 or areas[j] < areas[best]:
                    best = j
        parent[i] = best
    regions = []
    for i, l in enumerate(loops):
        if depth[i] % 2 == 0:
            holes = [loops[j] for j in range(len(loops)) if parent[j] == i and depth[j] == depth[i] + 1]
            regions.append((l, holes))
    return regions, depth


# ----------------------------------------------------------------------------
# bmesh utilities
# ----------------------------------------------------------------------------

def _face(bm, verts):
    vs = []
    for v in verts:
        if not vs or vs[-1] is not v:
            vs.append(v)
    while len(vs) > 1 and vs[0] is vs[-1]:
        vs.pop()
    if len(vs) < 3 or len(set(vs)) != len(vs):
        return None
    try:
        return bm.faces.new(vs)
    except ValueError:
        return None


def finish(bm, dissolve=True):
    bm.verts.ensure_lookup_table()
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-7)
    if dissolve:
        dissolve_flat(bm)
    if bm.faces:
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    return bm


def dissolve_flat(bm, angle_deg=0.05):
    if not bm.faces:
        return
    bmesh.ops.dissolve_limit(bm, angle_limit=math.radians(angle_deg), use_dissolve_boundaries=False,
                             verts=list(bm.verts), edges=list(bm.edges))


def transformed(bm, mat):
    out = bm.copy()
    transform(out, mat)
    return out


def transform(bm, mat):
    bmesh.ops.transform(bm, matrix=mat, verts=bm.verts)
    if mat.to_3x3().determinant() < 0:
        bmesh.ops.reverse_faces(bm, faces=bm.faces)
    return bm


def merge(bms):
    """Join bmeshes without a boolean (only for disjoint solids)."""
    out = bmesh.new()
    me = bpy.data.meshes.new("_cadm_merge")
    try:
        for b in bms:
            b.to_mesh(me)
            out.from_mesh(me)
    finally:
        bpy.data.meshes.remove(me)
    return out


def is_closed(bm):
    if not bm.faces:
        return False
    for e in bm.edges:
        if len(e.link_faces) != 2:
            return False
    return True


def bbox(bm, mat=None):
    if not bm.verts:
        return None
    if mat is None:
        cos = [v.co for v in bm.verts]
    else:
        cos = [mat @ v.co for v in bm.verts]
    mn = Vector((min(c.x for c in cos), min(c.y for c in cos), min(c.z for c in cos)))
    mx = Vector((max(c.x for c in cos), max(c.y for c in cos), max(c.z for c in cos)))
    return mn, mx


def bbox_overlap(a, b, pad=0.0):
    if a is None or b is None:
        return False
    return all(a[0][i] - pad <= b[1][i] and b[0][i] - pad <= a[1][i] for i in range(3))


def volume(bm):
    return bm.calc_volume(signed=False) if bm.faces else 0.0


# ----------------------------------------------------------------------------
# Solid builders
# ----------------------------------------------------------------------------

def prism(regions, z0, z1, mat=Matrix.Identity(4), bm=None):
    """Extrude 2D regions [(outer, [holes])] from z0 to z1 in the frame `mat`."""
    if bm is None:
        bm = bmesh.new()
    if z1 < z0:
        z0, z1 = z1, z0
    for outer, holes in regions:
        loops = [ccw(clean_loop(outer))] + [cw(clean_loop(h)) for h in holes]
        loops = [l for l in loops if len(l) >= 3]
        if not loops:
            continue
        bots, tops = [], []
        for lp in loops:
            bots.append([bm.verts.new(mat @ Vector((x, y, z0))) for x, y in lp])
            tops.append([bm.verts.new(mat @ Vector((x, y, z1))) for x, y in lp])
        for bv, tv in zip(bots, tops):
            n = len(bv)
            for i in range(n):
                j = (i + 1) % n
                _face(bm, (bv[i], bv[j], tv[j], tv[i]))
        flat_b = [v for lp in bots for v in lp]
        flat_t = [v for lp in tops for v in lp]
        tris = tessellate_polygon([[(x, y, 0.0) for x, y in lp] for lp in loops])
        for a, b, c in tris:
            _face(bm, (flat_b[c], flat_b[b], flat_b[a]))
            _face(bm, (flat_t[a], flat_t[b], flat_t[c]))
    return finish(bm)


def revolve(loops_ra, angle, n, to3d, bm=None):
    """Revolve closed (r, a) loops around the a-axis.

    to3d(r, a, theta) -> Vector.  Points with r ~ 0 lie on the axis and are shared.
    """
    if bm is None:
        bm = bmesh.new()
    full = angle >= 2.0 * math.pi - 1e-6
    count = n if full else n + 1
    thetas = [angle * k / n for k in range(count)]
    all_rings = []
    for lp in loops_ra:
        lp = clean_loop(lp)
        rings = []
        for r, a in lp:
            if abs(r) < AXIS_EPS:
                v = bm.verts.new(to3d(0.0, a, 0.0))
                rings.append([v] * count)
            else:
                rings.append([bm.verts.new(to3d(r, a, t)) for t in thetas])
        all_rings.append((lp, rings))
        m = len(rings)
        for i in range(m):
            A, B = rings[i], rings[(i + 1) % m]
            if A[0] is A[-1] and B[0] is B[-1] and count > 1:
                continue  # edge lies on the axis
            for k in range(count if full else count - 1):
                k2 = (k + 1) % count
                _face(bm, (A[k], B[k], B[k2], A[k2]))
    if not full:
        loops = [lp for lp, _ in all_rings]
        tris = tessellate_polygon([[(r, a, 0.0) for r, a in lp] for lp in loops])
        first = [rings[i][0] for _, rings in all_rings for i in range(len(rings))]
        last = [rings[i][-1] for _, rings in all_rings for i in range(len(rings))]
        for a, b, c in tris:
            _face(bm, (first[a], first[b], first[c]))
            _face(bm, (last[c], last[b], last[a]))
    return finish(bm)


def revolve_z(profile_rz, n, mat=Matrix.Identity(4), circum=False, bm=None):
    """Revolve an (r, z) outline (closed via the axis) around local Z."""
    k = 1.0 / math.cos(math.pi / n) if circum else 1.0

    def to3d(r, a, t):
        rr = r * k
        return mat @ Vector((rr * math.cos(t), rr * math.sin(t), a))

    return revolve([profile_rz], 2.0 * math.pi, n, to3d, bm=bm)


def cylinder(r, z0, z1, n, mat=Matrix.Identity(4), circum=False, bm=None):
    if bm is None:
        bm = bmesh.new()
    rr = r / math.cos(math.pi / n) if circum else r
    ring0, ring1 = [], []
    for i in range(n):
        t = 2.0 * math.pi * i / n
        c, s = math.cos(t) * rr, math.sin(t) * rr
        ring0.append(bm.verts.new(mat @ Vector((c, s, z0))))
        ring1.append(bm.verts.new(mat @ Vector((c, s, z1))))
    for i in range(n):
        j = (i + 1) % n
        _face(bm, (ring0[i], ring0[j], ring1[j], ring1[i]))
    _face(bm, list(reversed(ring0)))
    _face(bm, ring1)
    return finish(bm, dissolve=False)


def frustum(r0, r1, z0, z1, n, mat=Matrix.Identity(4), bm=None):
    prof = [(0.0, z0), (r0, z0), (r1, z1), (0.0, z1)]
    return revolve_z(prof, n, mat, bm=bm)


def box(sx, sy, sz, mat=Matrix.Identity(4), bm=None):
    if bm is None:
        bm = bmesh.new()
    hx, hy = sx / 2.0, sy / 2.0
    reg = [([(-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy)], [])]
    return prism(reg, 0.0, sz, mat, bm=bm)


def sphere(r, n, mat=Matrix.Identity(4), bm=None):
    rings = max(4, n // 2)
    prof = [(0.0, -r)]
    for i in range(1, rings):
        phi = -math.pi / 2 + math.pi * i / rings
        prof.append((r * math.cos(phi), r * math.sin(phi)))
    prof.append((0.0, r))
    return revolve_z(prof, n, mat, bm=bm)


def hex_prism(across_flats, z0, z1, mat=Matrix.Identity(4), rot=0.0, bm=None):
    R = across_flats / math.sqrt(3.0)
    pts = [(R * math.cos(rot + math.pi / 3 * i), R * math.sin(rot + math.pi / 3 * i)) for i in range(6)]
    return prism([(pts, [])], z0, z1, mat, bm=bm)


def iso_thread_radius(s, pitch, R, r):
    """ISO 68-1 basic profile radius at axial position s (crest centred at s = 0)."""
    p = pitch
    s = s % p
    a, b, c, d = p / 16.0, 6 * p / 16.0, 10 * p / 16.0, 15 * p / 16.0
    if s <= a or s >= d:
        return R
    if s <= b:
        return R - (R - r) * (s - a) / (b - a)
    if s <= c:
        return r
    return r + (R - r) * (s - c) / (d - c)


def thread_rod(R, r, pitch, z0, z1, n_turn, mat=Matrix.Identity(4), left=False, bm=None, rows_per_pitch=16):
    """Threaded rod between z0 and z1 (planar end caps)."""
    if bm is None:
        bm = bmesh.new()
    length = z1 - z0
    rows = max(2, int(math.ceil(length / (pitch / rows_per_pitch))) + 1)
    sign = -1.0 if left else 1.0
    rings = []
    for j in range(rows):
        z = z0 + length * j / (rows - 1)
        ring = []
        for i in range(n_turn):
            t = 2.0 * math.pi * i / n_turn
            rad = iso_thread_radius(z - sign * pitch * i / n_turn, pitch, R, r)
            ring.append(bm.verts.new(mat @ Vector((rad * math.cos(t), rad * math.sin(t), z))))
        rings.append(ring)
    for j in range(rows - 1):
        a, b = rings[j], rings[j + 1]
        for i in range(n_turn):
            k = (i + 1) % n_turn
            _face(bm, (a[i], a[k], b[k], b[i]))
    _face(bm, list(reversed(rings[0])))
    _face(bm, rings[-1])
    return finish(bm, dissolve=False)


def frame_from_normal(origin, normal, xhint=None):
    """4x4 frame with Z = normal at origin."""
    z = Vector(normal).normalized()
    if xhint is None or abs(Vector(xhint).normalized().dot(z)) > 0.99:
        xhint = Vector((1, 0, 0)) if abs(z.x) < 0.9 else Vector((0, 1, 0))
    x = (Vector(xhint) - z * Vector(xhint).dot(z)).normalized()
    y = z.cross(x)
    m = Matrix.Identity(4)
    m.col[0][:3] = x
    m.col[1][:3] = y
    m.col[2][:3] = z
    m.col[3][:3] = origin
    return m


# ----------------------------------------------------------------------------
# Booleans and modifier evaluation through temporary objects
# ----------------------------------------------------------------------------

_HAS_MANIFOLD = None


def _has_manifold():
    global _HAS_MANIFOLD
    if _HAS_MANIFOLD is None:
        items = bpy.types.BooleanModifier.bl_rna.properties['solver'].enum_items.keys()
        _HAS_MANIFOLD = 'MANIFOLD' in items
    return _HAS_MANIFOLD


def _view_layer(scene):
    ctx = bpy.context
    try:
        if ctx.scene == scene and ctx.view_layer is not None:
            return ctx.view_layer
    except AttributeError:
        pass
    return scene.view_layers[0]


class _TempScope:
    """Temporary objects linked into the scene for depsgraph evaluation."""

    def __init__(self, scene):
        self.scene = scene
        self.objs = []
        self.meshes = []
        self.colls = []

    def __enter__(self):
        self.coll = bpy.data.collections.new("_cadm_tmp")
        self.scene.collection.children.link(self.coll)
        self.colls.append(self.coll)
        return self

    def obj(self, bm, coll=None):
        me = bpy.data.meshes.new("_cadm_tmp")
        bm.to_mesh(me)
        ob = bpy.data.objects.new("_cadm_tmp", me)
        (coll or self.coll).objects.link(ob)
        self.objs.append(ob)
        self.meshes.append(me)
        return ob

    def subcoll(self):
        c = bpy.data.collections.new("_cadm_tmp_tools")
        self.coll.children.link(c)
        self.colls.append(c)
        return c

    def evaluate(self, ob):
        vl = _view_layer(self.scene)
        dg = vl.depsgraph
        dg.update()
        ev = ob.evaluated_get(dg)
        me = ev.to_mesh()
        out = bmesh.new()
        out.from_mesh(me)
        ev.to_mesh_clear()
        return out

    def __exit__(self, *exc):
        for ob in self.objs:
            bpy.data.objects.remove(ob, do_unlink=True)
        for me in self.meshes:
            if me.users == 0:
                bpy.data.meshes.remove(me)
        for c in reversed(self.colls):
            bpy.data.collections.remove(c)
        return False


def boolean(scene, target, tools, op):
    """op in UNION / DIFFERENCE / INTERSECT.  Returns a new bmesh."""
    tools = [t for t in tools if t is not None and t.faces]
    if not tools:
        if op == 'INTERSECT':
            return bmesh.new()
        return target.copy()
    if not target.faces:
        if op == 'UNION':
            return union_all(scene, tools)
        return target.copy()
    manifold_ok = _has_manifold() and is_closed(target) and all(is_closed(t) for t in tools)
    solvers = (['MANIFOLD'] if manifold_ok else []) + ['EXACT']
    result = None
    for solver in solvers:
        with _TempScope(scene) as tmp:
            ob = tmp.obj(target)
            mod = ob.modifiers.new("cadm_bool", 'BOOLEAN')
            mod.operation = op
            mod.solver = solver
            if solver == 'EXACT':
                mod.use_self = False
                mod.use_hole_tolerant = True
            if len(tools) == 1:
                mod.operand_type = 'OBJECT'
                mod.object = tmp.obj(tools[0])
            else:
                sub = tmp.subcoll()
                for t in tools:
                    tmp.obj(t, coll=sub)
                mod.operand_type = 'COLLECTION'
                mod.collection = sub
            result = tmp.evaluate(ob)
        ok = bool(result.faces) or op == 'INTERSECT'
        if op == 'DIFFERENCE' and not result.faces:
            # Removing everything is legitimate only if tools swallow the target.
            ok = False
        if ok:
            break
    finish(result)
    return result


def union_all(scene, bms):
    bms = [b for b in bms if b is not None and b.faces]
    if not bms:
        return bmesh.new()
    if len(bms) == 1:
        return bms[0].copy()
    # Disjoint pieces can be merged directly; overlapping ones need a boolean.
    boxes = [bbox(b) for b in bms]
    overlapping = any(bbox_overlap(boxes[i], boxes[j], 1e-6)
                      for i in range(len(bms)) for j in range(i + 1, len(bms)))
    if not overlapping:
        return merge(bms)
    return boolean(scene, bms[0], bms[1:], 'UNION')


def solidify(scene, bm, thickness, offset=-1.0):
    with _TempScope(scene) as tmp:
        ob = tmp.obj(bm)
        mod = ob.modifiers.new("cadm_shell", 'SOLIDIFY')
        mod.thickness = thickness
        mod.offset = offset
        mod.use_even_offset = True
        mod.use_quality_normals = True
        mod.use_rim = True
        out = tmp.evaluate(ob)
    return finish(out)


def text_mesh(scene, text, size, depth, align='CENTER'):
    """Extruded text solid, baseline centred on the origin, from z = 0 to z = depth."""
    cu = bpy.data.curves.new("_cadm_txt", 'FONT')
    cu.body = text
    cu.size = size
    cu.extrude = depth / 2.0
    cu.align_x = align
    cu.align_y = 'CENTER'
    cu.resolution_u = 4
    ob = bpy.data.objects.new("_cadm_txt", cu)
    try:
        with _TempScope(scene) as tmp:
            tmp.coll.objects.link(ob)
            out = tmp.evaluate(ob)
    finally:
        bpy.data.objects.remove(ob, do_unlink=True)
        bpy.data.curves.remove(cu)
    bmesh.ops.translate(out, verts=out.verts, vec=Vector((0, 0, depth / 2.0)))
    bmesh.ops.remove_doubles(out, verts=out.verts, dist=1e-6)
    if out.faces:
        bmesh.ops.recalc_face_normals(out, faces=out.faces)
    return out


def write_mesh(bm, me, sharp_deg=30.0):
    bm.to_mesh(me)
    me.update()
    try:
        me.shade_smooth()
        me.set_sharp_from_angle(angle=math.radians(sharp_deg))
    except (AttributeError, TypeError):
        for p in me.polygons:
            p.use_smooth = False
