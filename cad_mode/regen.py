"""Regeneration: rebuild every part from the ordered feature list.

Like a Part Studio, the feature list is the source of truth.  Each part object
stores its geometry in its own "design space" (its mesh's local coordinates), so
moving a part with Blender's Move tool is kept across rebuilds.
"""

import math
import time
import traceback

import bmesh
import bpy
from mathutils import Euler, Matrix, Quaternion, Vector

from . import fasteners, geom, printers, regions, resolution, units
from . import sketchgeom as sg
from .geom import CADError

FEAT_ATTR = "cadm_feature"   # face attribute: uid of the feature that made each face
PART_COLOR = (0.70, 0.73, 0.78, 1.0)
HW_COLOR = (0.22, 0.22, 0.24, 1.0)

last_ms = [0.0]
_pending = set()
_state = {'running': False, 'suspend': 0}


# ----------------------------------------------------------------------------
# lookups
# ----------------------------------------------------------------------------

def find_feature(sc, uid):
    for f in sc.features:
        if f.uid == uid:
            return f
    return None


def feature_index(sc, uid):
    for i, f in enumerate(sc.features):
        if f.uid == uid:
            return i
    return -1


def part_objects(scene, include_hidden=True, hardware=None):
    out = []
    for ob in scene.objects:
        if ob.type == 'MESH' and ob.cadm.is_part and not ob.cadm.orphan:
            if hardware is not None and ob.cadm.hardware != hardware:
                continue
            out.append(ob)
    return out


def active_fits(scene):
    sc = scene.cadm
    pid = sc.printer_id
    custom = None
    if pid.startswith('CUSTOM_'):
        from .prefs import get_prefs
        p = get_prefs()
        try:
            c = p.custom_printers[int(pid.split('_')[1])]
            custom = (c.name, c.tech, c.press, c.snug, c.slide, c.loose, c.pip, c.tap_adjust)
        except (AttributeError, IndexError, ValueError):
            custom = None
    return printers.fits_for(pid, sc.material, custom)


# ----------------------------------------------------------------------------
# regeneration context
# ----------------------------------------------------------------------------

class Part:
    __slots__ = ('key', 'name', 'bm', 'space', 'hardware')

    def __init__(self, key, name, bm, space, hardware):
        self.key, self.name, self.bm, self.space, self.hardware = key, name, bm, space, hardware


class OpRec:
    __slots__ = ('op', 'tools', 'explicit', 'key', 'name', 'hardware')

    def __init__(self, op, tools, explicit, key, name, hardware):
        self.op, self.tools, self.explicit, self.key, self.name, self.hardware = \
            op, tools, explicit, key, name, hardware


class Regen:
    def __init__(self, scene):
        self.scene = scene
        self.sc = scene.cadm
        self.parts = {}
        self.records = {}
        self.sketches = {}
        self.consumed = set()
        self.existing = {}
        for ob in scene.objects:
            if ob.type == 'MESH' and ob.cadm.is_part and ob.cadm.part_key:
                self.existing.setdefault(ob.cadm.part_key, ob)
        self.fits = active_fits(scene)
        self.k = 1.0 / units.mm_per_unit(scene)   # mm -> BU
        self.eps = 0.001 * self.k

    # -- helpers --------------------------------------------------------------
    def seg(self, r, arc=2 * math.pi, round_to=4):
        return resolution.segments(self.scene, r, arc, round_to)

    def space_of(self, key, default):
        ob = self.existing.get(key)
        return ob.matrix_world.copy() if ob is not None else default.copy()

    def part_bbox(self, part):
        return geom.bbox(part.bm, part.space)

    def get_sketch(self, uid):
        f = self.sketches.get(uid)
        if f is None:
            raise CADError("Choose a sketch (it must come before this feature)")
        return f

    def through_len(self):
        ext = 100.0 * self.k
        for p in self.parts.values():
            bb = self.part_bbox(p)
            if bb:
                ext = max(ext, *(abs(c) for c in bb[0]), *(abs(c) for c in bb[1]))
        return ext * 4.0

    def keys_of(self, obs):
        keys = []
        for ob in obs:
            if ob is not None and ob.cadm.part_key in self.parts and ob.cadm.part_key not in keys:
                keys.append(ob.cadm.part_key)
        return keys

    def resolve_targets(self, tools, explicit):
        if explicit:
            keys = self.keys_of(explicit)
            if keys:
                return keys
        boxes = [geom.bbox(t) for t in tools if t.verts]
        keys = []
        for key, part in self.parts.items():
            if part.hardware or key in self.consumed:
                continue
            pb = self.part_bbox(part)
            if any(geom.bbox_overlap(pb, tb, self.eps) for tb in boxes):
                keys.append(key)
        return keys

    def new_part(self, key, name, bm_world, space, hardware=False):
        space = self.space_of(key, space)
        bm = geom.transformed(bm_world, space.inverted())
        self.parts[key] = Part(key, name, bm, space, hardware)
        return key

    def exec_op(self, f, op, tools, key, name="Part", hardware=False, explicit=None):
        tools = [t for t in tools if t is not None and t.faces]
        if not tools:
            raise CADError("Nothing to build (empty profile)")
        if op == 'NEW':
            bm = geom.union_all(self.scene, tools)
            self.new_part(key, name, bm, sg.space_matrix(f), hardware)
            return [key]
        keys = self.resolve_targets(tools, explicit)
        if not keys:
            if op == 'ADD':
                return self.exec_op(f, 'NEW', tools, key, name, hardware)
            raise CADError("Doesn't touch any part")
        boolop = {'ADD': 'UNION', 'REMOVE': 'DIFFERENCE', 'INTERSECT': 'INTERSECT'}[op]
        for k in keys:
            part = self.parts[k]
            inv = part.space.inverted()
            local = [geom.transformed(t, inv) for t in tools]
            if boolop == 'INTERSECT' and len(local) > 1:
                local = [geom.union_all(self.scene, local)]
            part.bm = geom.boolean(self.scene, part.bm, local, boolop)
        return keys

    def apply(self, f, op, tools, key=None, name="Part", hardware=False, explicit=None):
        key = key or str(f.uid)
        for t in tools:
            if t is not None:
                tag_faces(t, t.faces, f.uid)
        self.records.setdefault(f.uid, []).append(OpRec(op, tools, explicit, key, name, hardware))
        return self.exec_op(f, op, tools, key, name, hardware, explicit)

    def explicit_target(self, f):
        return [f.target_ob] if f.target_ob is not None else None

    # -- run --------------------------------------------------------------------
    def run(self):
        sc = self.sc
        for i, f in enumerate(sc.features):
            if sc.rollback >= 0 and i > sc.rollback:
                break
            if f.suppressed:
                _set(f, 'error', "")
                continue
            try:
                HANDLERS[f.kind](self, f)
                _set(f, 'error', "")
            except CADError as e:
                _set(f, 'error', str(e))
            except Exception as e:  # keep going, show the problem on the feature
                traceback.print_exc()
                _set(f, 'error', f"Internal error: {e}")
        self.sync()

    # -- write results to objects ------------------------------------------------
    def sync(self):
        scene, sc = self.scene, self.sc
        coll = _collection(scene, "CAD Parts", scene.collection)
        hw_coll = None
        uids = {f.uid for f in sc.features}
        for key, part in self.parts.items():
            ob = self.existing.get(key)
            if ob is None:
                name = part.name
                if name == "Part":
                    sc.part_counter += 1
                    name = f"Part {sc.part_counter}"
                me = bpy.data.meshes.new(name)
                ob = bpy.data.objects.new(name, me)
                if part.hardware:
                    hw_coll = hw_coll or _collection(scene, "CAD Hardware", coll)
                    hw_coll.objects.link(ob)
                else:
                    coll.objects.link(ob)
                ob.matrix_world = part.space
                ob.cadm.is_part = True
                ob.cadm.part_key = key
                ob.cadm.hardware = part.hardware
                me.materials.append(_material(part.hardware))
                self.existing[key] = ob
            geom.write_mesh(part.bm, ob.data)
            if ob.cadm.orphan:
                ob.cadm.orphan = False
                ob.hide_viewport = False
                ob.hide_render = False
        for key, ob in list(self.existing.items()):
            if key in self.parts:
                continue
            try:
                creator = int(key.split('.')[0])
            except ValueError:
                creator = -1
            if creator in uids:
                if not ob.cadm.orphan:
                    ob.cadm.orphan = True
                    ob.hide_viewport = True
                    ob.hide_render = True
            else:
                me = ob.data
                bpy.data.objects.remove(ob, do_unlink=True)
                if me is not None and me.users == 0:
                    bpy.data.meshes.remove(me)
        for b in self.parts.values():
            b.bm.free()


def tag_faces(bm, faces, uid):
    lay = bm.faces.layers.int.get(FEAT_ATTR) or bm.faces.layers.int.new(FEAT_ATTR)
    for fc in faces:
        fc[lay] = uid


def face_feature(ob, poly_index):
    """uid of the feature that made a face of a part object (0 if unknown)."""
    me = getattr(ob, "data", None)
    at = me.attributes.get(FEAT_ATTR) if me is not None else None
    if at is None or at.domain != 'FACE' or not (0 <= poly_index < len(at.data)):
        return 0
    return at.data[poly_index].value


def _set(f, attr, val):
    if getattr(f, attr) != val:
        setattr(f, attr, val)


def _collection(scene, name, parent):
    c = bpy.data.collections.get(name)
    if c is None:
        c = bpy.data.collections.new(name)
    if c.name not in parent.children and c not in scene.collection.children_recursive:
        parent.children.link(c)
    return c


def _material(hardware):
    name = "CAD Hardware" if hardware else "CAD Part"
    m = bpy.data.materials.get(name)
    if m is None:
        m = bpy.data.materials.new(name)
        col = HW_COLOR if hardware else PART_COLOR
        m.diffuse_color = col
        m.metallic = 0.8 if hardware else 0.0
        m.roughness = 0.35 if hardware else 0.55
        try:
            if m.node_tree is None and hasattr(m, "use_nodes"):
                m.use_nodes = True
            bsdf = next(n for n in m.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
            bsdf.inputs['Base Color'].default_value = col
            bsdf.inputs['Metallic'].default_value = m.metallic
            bsdf.inputs['Roughness'].default_value = m.roughness
        except Exception:
            pass
    return m


# ----------------------------------------------------------------------------
# feature handlers
# ----------------------------------------------------------------------------

def h_sketch(rg, f):
    rg.sketches[f.uid] = f
    arr = regions.get(rg.scene, f)
    n_pts = sum(1 for e in f.entities if e.kind == 'POINT')
    ne, nl = len(f.entities), len(arr.faces)
    _set(f, 'info', f"{ne} item{'s' if ne != 1 else ''}, {nl} region{'s' if nl != 1 else ''}"
         + (f", {n_pts} point{'s' if n_pts != 1 else ''}" if n_pts else ""))


def sketch_profile(rg, f, sk, invert=False):
    """Merged outline [(outer, holes)] of the regions an Extrude / Revolve uses."""
    arr = regions.get(rg.scene, sk)
    if not arr.faces:
        raise CADError(f"'{sk.name}' has no closed region - close the shape")
    ids, missing = regions.picked_faces(arr, f)
    if not ids:
        if f.region_pick and missing:
            raise CADError("The picked regions changed - pick them again")
        raise CADError("Pick at least one region of the sketch")
    if missing:
        _set(f, 'info', f"{missing} picked region(s) no longer exist")
    else:
        _set(f, 'info', f"{len(ids)} region{'s' if len(ids) != 1 else ''}"
             + ("" if f.region_pick else " (all closed areas)"))
    out = arr.union(ids, invert)
    if not out:
        raise CADError("The regions could not be outlined")
    return out


def _extrude_range(rg, f):
    d = f.depth
    if f.extent == 'SYMMETRIC':
        a, b = -d / 2.0, d / 2.0
    elif f.extent == 'TWO_SIDED':
        a, b = -f.depth2, d
    elif f.extent == 'THROUGH':
        a, b = 0.0, rg.through_len()
    else:
        a, b = 0.0, d
    if f.flip:
        a, b = -b, -a
    if abs(b - a) < 1e-9:
        raise CADError("Depth is zero")
    if f.operation != 'NEW':
        a -= rg.eps
        b += rg.eps
    return a, b


def h_extrude(rg, f):
    sk = rg.get_sketch(f.sketch_uid)
    prof = sketch_profile(rg, f, sk, invert=(f.operation == 'REMOVE'))
    a, b = _extrude_range(rg, f)
    tool = geom.prism(prof, a, b, sg.sketch_world(sk))
    rg.apply(f, f.operation, [tool], explicit=rg.explicit_target(f))


def _revolve_region_tools(rg, f, sk, regions):
    M = sg.sketch_world(sk)
    if f.axis == 'LINE':
        ln = sg.construction_line(sk)
        if ln is None:
            raise CADError("Add a construction line to the sketch for the axis")
        o, d = ln[0], (ln[1] - ln[0])
    elif f.axis == 'U':
        o, d = Vector((0, 0)), Vector((1, 0))
    else:
        o, d = Vector((0, 0)), Vector((0, 1))
    if d.length < 1e-12:
        raise CADError("Axis line has no length")
    d.normalize()
    perp = Vector((-d.y, d.x))
    sides = set()
    for outer, holes in regions:
        for lp in [outer] + holes:
            for p in lp:
                s = (Vector(p) - o).dot(perp)
                if s > 1e-7:
                    sides.add(1)
                elif s < -1e-7:
                    sides.add(-1)
    if len(sides) > 1:
        raise CADError("The profile crosses the revolve axis")
    side = sides.pop() if sides else 1
    pv = perp * side

    def ra(lp):
        return [((Vector(p) - o).dot(pv), (Vector(p) - o).dot(d)) for p in lp]

    rmax = max(max(abs(r) for r, _ in ra(outer)) for outer, _ in regions)
    n = rg.seg(rmax, f.angle, round_to=4 if f.angle > 6.28 else 1)

    def to3d(r, a, t):
        p2 = o + d * a + pv * (r * math.cos(t))
        return M @ Vector((p2.x, p2.y, r * math.sin(t)))

    tools = []
    for outer, holes in regions:
        solid = geom.revolve([ra(outer)], f.angle, n, to3d)
        if holes:
            cuts = [geom.revolve([ra(h)], f.angle, n, to3d) for h in holes]
            solid = geom.boolean(rg.scene, solid, cuts, 'DIFFERENCE')
        tools.append(solid)
    return tools


def h_revolve(rg, f):
    sk = rg.get_sketch(f.sketch_uid)
    prof = sketch_profile(rg, f, sk)
    if f.angle < 1e-4:
        raise CADError("Angle is zero")
    tools = _revolve_region_tools(rg, f, sk, prof)
    rg.apply(f, f.operation, tools, explicit=rg.explicit_target(f))


def _largest_loop_3d(rg, sk):
    prof = regions.auto_union(rg.scene, sk)
    if not prof:
        raise CADError(f"'{sk.name}' has no closed region")
    outer = max((r[0] for r in prof), key=lambda l: abs(geom.signed_area(l)))
    M = sg.sketch_world(sk)
    pts = [M @ Vector((x, y, 0.0)) for x, y in geom.ccw(outer)]
    return pts, (M.to_3x3() @ Vector((0, 0, 1))).normalized()


def _resample(pts, n):
    segs = [(pts[i] - pts[i - 1]).length for i in range(1, len(pts))] + [(pts[0] - pts[-1]).length]
    total = sum(segs)
    out = []
    i, acc = 0, 0.0
    for k in range(n):
        target = total * k / n
        while i < len(segs) - 1 and acc + segs[i] < target:
            acc += segs[i]
            i += 1
        a = pts[i]
        b = pts[(i + 1) % len(pts)]
        t = 0.0 if segs[i] < 1e-12 else (target - acc) / segs[i]
        out.append(a.lerp(b, t))
    return out


def _ring_faces(bm, rings, closed_loop=True, caps=True):
    m = len(rings[0])
    for j in range(len(rings) - 1):
        a, b = rings[j], rings[j + 1]
        for i in range(m if closed_loop else m - 1):
            k = (i + 1) % m
            geom._face(bm, (a[i], a[k], b[k], b[i]))
    if caps:
        geom._face(bm, list(reversed(rings[0])))
        geom._face(bm, rings[-1])


def h_loft(rg, f):
    s1 = rg.get_sketch(f.sketch_uid)
    s2 = rg.get_sketch(f.sketch2_uid)
    if s1 is s2:
        raise CADError("Choose two different sketches")
    l1, n1 = _largest_loop_3d(rg, s1)
    l2, n2 = _largest_loop_3d(rg, s2)
    if n1.dot(n2) < 0:
        l2 = list(reversed(l2))
    n = max(len(l1), len(l2), 32)
    r1, r2 = _resample(l1, n), _resample(l2, n)
    c1 = sum(r1, Vector()) / n
    c2 = sum(r2, Vector()) / n
    step = max(1, n // 64)
    best, best_s = 0, None
    for off in range(n):
        s = sum(((r1[i] - c1) - (r2[(i + off) % n] - c2)).length_squared for i in range(0, n, step))
        if best_s is None or s < best_s:
            best, best_s = off, s
    r2 = r2[best:] + r2[:best]
    bm = bmesh.new()
    rings = [[bm.verts.new(p) for p in r1], [bm.verts.new(p) for p in r2]]
    _ring_faces(bm, rings)
    geom.finish(bm)
    rg.apply(f, f.operation, [bm], explicit=rg.explicit_target(f))


def h_sweep(rg, f):
    prof = rg.get_sketch(f.sketch_uid)
    path_sk = rg.get_sketch(f.sketch2_uid)
    if prof is path_sk:
        raise CADError("Profile and path must be different sketches")
    pts, _ = _largest_loop_3d(rg, prof)
    chains = sg.open_chains(rg.scene, path_sk)
    if not chains or len(chains[0]) < 2:
        raise CADError("The path sketch needs connected lines / arcs")
    Mp = sg.sketch_world(path_sk)
    path = [Mp @ Vector((x, y, 0.0)) for x, y in chains[0]]
    clean = [path[0]]
    for p in path[1:]:
        if (p - clean[-1]).length > 1e-9:
            clean.append(p)
    path = clean
    tans = []
    for i in range(len(path)):
        a = path[max(i - 1, 0)]
        b = path[min(i + 1, len(path) - 1)]
        tans.append((b - a).normalized())
    q = Quaternion()
    bm = bmesh.new()
    rings = []
    for i, p in enumerate(path):
        if i > 0:
            q = tans[i - 1].rotation_difference(tans[i]) @ q
        rings.append([bm.verts.new(p + q @ (v - path[0])) for v in pts])
    _ring_faces(bm, rings)
    geom.finish(bm, dissolve=False)
    rg.apply(f, f.operation, [bm], explicit=rg.explicit_target(f))


# --- fillet / chamfer -------------------------------------------------------

def _edge_angle(e):
    f1, f2 = e.link_faces
    return f1.normal.angle(f2.normal, 0.0)


def _convex(e):
    f1, f2 = e.link_faces
    m = (e.verts[0].co + e.verts[1].co) * 0.5
    return (f2.calc_center_median() - m).dot(f1.normal) < 0


def sharp_edges(bm, min_deg=30.0):
    lim = math.radians(min_deg)
    out = []
    for e in bm.edges:
        if len(e.link_faces) == 2 and _edge_angle(e) >= lim:
            out.append(e)
    return out


def _dist_point_seg(p, a, b):
    ab = b - a
    t = 0.0 if ab.length_squared < 1e-20 else max(0.0, min(1.0, (p - a).dot(ab) / ab.length_squared))
    return (a + ab * t - p).length


def edge_chain(e, sharp_set, max_turn_deg=30.0):
    """Grow along tangent-continuous sharp edges (a whole hole rim, a rounded outline...)."""
    lim = math.cos(math.radians(max_turn_deg))
    chain = {e}
    stack = [e]
    while stack:
        cur = stack.pop()
        for v in cur.verts:
            d0 = (cur.other_vert(v).co - v.co).normalized()
            best, best_dot = None, -2.0
            for e2 in v.link_edges:
                if e2 is cur or e2 not in sharp_set or e2 in chain:
                    continue
                d1 = (e2.other_vert(v).co - v.co).normalized()
                dot = -d0.dot(d1)  # 1 = straight continuation
                if dot > best_dot:
                    best, best_dot = e2, dot
            if best is not None and best_dot >= lim:
                chain.add(best)
                stack.append(best)
    return chain


def select_edges(bm, rule, picks, tol):
    sharp = sharp_edges(bm)
    if rule == 'ALL':
        return sharp
    if rule == 'CONVEX':
        return [e for e in sharp if _convex(e)]
    if rule == 'CONCAVE':
        return [e for e in sharp if not _convex(e)]
    if rule == 'PARALLEL_Z':
        return [e for e in sharp if abs((e.verts[1].co - e.verts[0].co).normalized().z) > 0.99]
    if rule in {'FACE_PZ', 'FACE_NZ'}:
        s = 1.0 if rule == 'FACE_PZ' else -1.0
        return [e for e in sharp if any(fc.normal.z * s > 0.99 for fc in e.link_faces)]
    # picked
    sset = set(sharp)
    chosen = set()
    for p in picks:
        best, bd = None, None
        for e in sharp:
            d = _dist_point_seg(p, e.verts[0].co, e.verts[1].co)
            if bd is None or d < bd:
                best, bd = e, d
        if best is None or bd > tol:
            raise CADError("A picked edge no longer exists - re-pick the edges")
        chosen |= edge_chain(best, sset)
    return list(chosen)


def _picks_local(rg, f, part):
    S = sg.space_matrix(f)
    inv = part.space.inverted()
    return [inv @ (S @ Vector(p.co)) for p in f.picks]


def _targets_for_modify(rg, f, needs_target):
    if f.target_ob is not None:
        keys = rg.keys_of([f.target_ob])
        if not keys:
            raise CADError("The chosen part isn't built at this point")
        return keys
    if needs_target:
        raise CADError("Choose the part (or pick edges / faces on it)")
    return [k for k, p in rg.parts.items() if not p.hardware and k not in rg.consumed]


def h_bevel(rg, f, chamfer):
    if f.radius <= 0:
        raise CADError("Size must be more than 0")
    keys = _targets_for_modify(rg, f, f.edge_rule == 'PICKED')
    if f.edge_rule == 'PICKED' and not f.picks:
        raise CADError("Pick edges in the viewport")
    total = 0
    for k in keys:
        part = rg.parts[k]
        bm = part.bm
        bb = geom.bbox(bm)
        tol = max((bb[1] - bb[0]).length * 0.02, 0.2 * rg.k) if bb else 1.0
        edges = select_edges(bm, f.edge_rule, _picks_local(rg, f, part), tol)
        if not edges:
            continue
        verts = list({v for e in edges for v in e.verts})
        segs = 1 if chamfer else max(2, rg.seg(f.radius, math.pi / 2, round_to=1))
        try:
            res = bmesh.ops.bevel(bm, geom=list(edges) + verts, offset=f.radius, offset_type='OFFSET',
                                  profile_type='SUPERELLIPSE', segments=segs, profile=0.5, affect='EDGES',
                                  clamp_overlap=True, miter_outer='SHARP', miter_inner='SHARP')
        except Exception as e:
            raise CADError(f"Bevel failed: {e}")
        tag_faces(bm, res.get('faces', []), f.uid)
        geom.finish(bm, dissolve=False)
        total += len(edges)
    if total == 0:
        raise CADError("No edges matched")
    _set(f, 'info', f"{total} edge(s)")


def h_fillet(rg, f):
    h_bevel(rg, f, False)


def h_chamfer(rg, f):
    h_bevel(rg, f, True)


def h_shell(rg, f):
    keys = _targets_for_modify(rg, f, f.remove_rule == 'PICKED')
    if len(keys) > 1 and f.target_ob is None:
        raise CADError("Choose which part to shell")
    for k in keys:
        part = rg.parts[k]
        bm = part.bm.copy()
        bm.faces.ensure_lookup_table()
        kill = []
        if f.remove_rule in {'PZ', 'NZ'}:
            s = 1.0 if f.remove_rule == 'PZ' else -1.0
            cand = [fc for fc in bm.faces if fc.normal.z * s > 0.99]
            if cand:
                ext = max(fc.calc_center_median().z * s for fc in cand)
                bb = geom.bbox(bm)
                tol = (bb[1] - bb[0]).length * 1e-4
                kill = [fc for fc in cand if fc.calc_center_median().z * s >= ext - tol]
        elif f.remove_rule == 'PICKED':
            from mathutils.bvhtree import BVHTree
            tree = BVHTree.FromBMesh(bm)
            for p in _picks_local(rg, f, part):
                hit = tree.find_nearest(p)
                if hit and hit[2] is not None:
                    kill.append(bm.faces[hit[2]])
            if not kill:
                raise CADError("Pick the face(s) to open")
        if kill:
            bmesh.ops.delete(bm, geom=list(set(kill)), context='FACES')
        out = geom.solidify(rg.scene, bm, f.thickness, 1.0 if f.shell_outward else -1.0)
        bm.free()
        if not out.faces:
            raise CADError("Shell failed - try a thinner wall")
        part.bm = out


# --- hole -------------------------------------------------------------------

def hole_design(rg, f, through_mm=1000.0):
    return fasteners.design_hole(
        f.size, f.screw_length, f.head, f.hole_type, f.fit, f.sizing, f.hole_end, f.hole_depth, f.grip,
        f.extra_depth, f.recess, f.head_pocket, f.entry_chamfer, rg.fits, through_mm, f.insert_d, f.insert_len,
        tech=rg.fits['tech'])


def hole_positions(rg, f):
    out = []
    if f.sketch_uid:
        sk = rg.get_sketch(f.sketch_uid)
        M = sg.sketch_world(sk)
        n = (M.to_3x3() @ Vector((0, 0, 1))).normalized()
        for x, y in sg.sketch_points(sk):
            out.append((M @ Vector((x, y, 0.0)), n))
        if not out:
            raise CADError(f"'{sk.name}' has no points or circles for hole positions")
    else:
        S = sg.space_matrix(f)
        R = S.to_3x3()
        for p in f.points:
            nv = R @ Vector(p.no)
            if nv.length < 1e-9:
                continue
            out.append((S @ Vector(p.co), nv.normalized()))
    return out


def _hole_xhint(rg, n):
    return Vector((1, 0, 0)) if abs(n.x) < 0.9 else Vector((0, 1, 0))


def h_hole(rg, f):
    k = rg.k
    through_mm = rg.through_len() / k
    try:
        hd = hole_design(rg, f, through_mm)
    except (KeyError, ValueError) as e:
        raise CADError(f"Bad hole settings: {e}")
    lines = list(hd.lines)
    for label, gap, note in hd.checks:
        if gap is None:
            lines.append(f"{label}: {note}")
        elif label == "Thread bite":
            lines.append(f"{label}: {-gap:.2f} mm/side into plastic")
        else:
            cls = printers.classify(gap, rg.fits)
            lines.append(f"{label}: {gap:.2f} mm/side → {printers.FIT_LABELS[cls][0]}")
    for w in hd.warnings:
        lines.append("⚠ " + w)
    _set(f, 'info', "\n".join(lines))
    positions = hole_positions(rg, f)
    if not positions:
        raise CADError("Click on a face to place the hole (Place Holes)")
    rmax = max(r for r, _ in hd.profile)
    n = rg.seg(rmax * k)
    cutters = []
    frames = []
    for P, N in positions:
        fr = geom.frame_from_normal(P, N, _hole_xhint(rg, N))
        frames.append(fr)
        prof = [(r * k, -d * k) for r, d in hd.profile]
        cut = geom.revolve_z(prof, n, fr, circum=True)
        if hd.hex_pocket:
            s, d0, d1 = hd.hex_pocket
            hexb = geom.hex_prism(s * k, -d1 * k, -d0 * k, fr)
            cut = geom.union_all(rg.scene, [cut, hexb])
        if hd.thread:
            R, r, p, z0, z1 = hd.thread
            nt = rg.seg(R * k, round_to=1)
            rod = geom.thread_rod(R * k, r * k, p * k, -z1 * k + rg.eps, -max(z0, 0.0) * k + rg.eps, nt, fr)
            cut = geom.boolean(rg.scene, cut, [rod], 'UNION')
        cutters.append(cut)
    rg.apply(f, 'REMOVE', cutters, explicit=rg.explicit_target(f))
    if f.show_hardware:
        for i, fr in enumerate(frames):
            if hd.screw:
                sc = hd.screw
                prof = [(r * k, -d * k) for r, d in fasteners.screw_profile(sc)]
                nb = rg.seg(max(r for r, _ in prof))
                body = geom.revolve_z(prof, nb, fr)
                name = f"{sc['key']}x{sc['L']:g} {dict((a, b) for a, b, _ in fasteners.HEADS)[sc['head']]}"
                rg.apply(f, 'NEW', [body], key=f"{f.uid}.hw{i}", name=name, hardware=True)
            if hd.nut:
                nt = hd.nut
                outer = [((nt['s'] / math.sqrt(3)) * k * math.cos(math.pi / 3 * j),
                          (nt['s'] / math.sqrt(3)) * k * math.sin(math.pi / 3 * j)) for j in range(6)]
                rn = nt['d'] / 2.0 * k
                nh = rg.seg(rn)
                inner = [(rn * math.cos(2 * math.pi * j / nh), rn * math.sin(2 * math.pi * j / nh)) for j in range(nh)]
                nut = geom.prism([(outer, [inner])], -(nt['top'] + nt['m']) * k, -nt['top'] * k, fr)
                rg.apply(f, 'NEW', [nut], key=f"{f.uid}.nut{i}", name=f"{f.size} Hex Nut", hardware=True)


# --- patterns / mirror / boolean -------------------------------------------------

AX = {'X': Vector((1, 0, 0)), 'Y': Vector((0, 1, 0)), 'Z': Vector((0, 0, 1))}


def parse_refs(s):
    out = []
    for t in s.replace(';', ',').split(','):
        t = t.strip()
        if t.isdigit():
            out.append(int(t))
    return out


def _replay(rg, f, transforms):
    if f.pattern_parts:
        keys = rg.keys_of([r.ob for r in f.bool_tools]) or \
            [k for k, p in rg.parts.items() if not p.hardware and k not in rg.consumed]
        if not keys:
            raise CADError("No parts to repeat")
        for key in keys:
            part = rg.parts[key]
            world = geom.transformed(part.bm, part.space)
            for ti, T in enumerate(transforms):
                rg.new_part(f"{f.uid}.{key}.{ti}", part.name if part.name != "Part" else "Part",
                            geom.transformed(world, T), Matrix.Identity(4), part.hardware)
            world.free()
        return
    refs = parse_refs(f.pattern_refs)
    if not refs:
        raise CADError("Choose the features to repeat")
    for uid in refs:
        if uid not in rg.records:
            src = find_feature(rg.sc, uid)
            nm = src.name if src else f"#{uid}"
            raise CADError(f"'{nm}' can't be repeated here (it must be an earlier body feature)")
    for ti, T in enumerate(transforms):
        for uid in refs:
            for ri, rec in enumerate(rg.records[uid]):
                tools = [geom.transformed(t, T) for t in rec.tools]
                rg.exec_op(f, rec.op, tools, key=f"{f.uid}.{uid}.{ti}.{ri}", name=rec.name,
                           hardware=rec.hardware, explicit=rec.explicit if rec.op != 'NEW' else None)


def h_pattern_linear(rg, f):
    d1 = AX[f.direction] * f.distance
    d2 = AX[f.direction2] * f.distance2
    transforms = []
    for i in range(f.count):
        for j in range(f.count2):
            if i == 0 and j == 0:
                continue
            transforms.append(Matrix.Translation(d1 * i + d2 * j))
    if not transforms:
        raise CADError("Count must be at least 2")
    _replay(rg, f, transforms)


def h_pattern_circular(rg, f):
    if f.count < 2:
        raise CADError("Count must be at least 2")
    full = f.angle >= 2 * math.pi - 1e-4
    step = f.angle / (f.count if full else f.count - 1)
    c = Vector(f.center)
    transforms = [Matrix.Translation(c) @ Matrix.Rotation(step * k, 4, AX[f.direction]) @ Matrix.Translation(-c)
                  for k in range(1, f.count)]
    _replay(rg, f, transforms)


def _mirror_matrix(plane):
    s = {'YZ': (-1, 1, 1, 1), 'XZ': (1, -1, 1, 1), 'XY': (1, 1, -1, 1)}[plane]
    return Matrix.Diagonal(s)


def h_mirror(rg, f):
    T = _mirror_matrix(f.mirror_plane)
    if f.pattern_parts:
        keys = rg.keys_of([r.ob for r in f.bool_tools]) or \
            [k for k, p in rg.parts.items() if not p.hardware and k not in rg.consumed]
        for key in keys:
            part = rg.parts[key]
            world = geom.transformed(part.bm, part.space)
            mir = geom.transformed(world, T)
            if f.merge_mirror:
                local = geom.transformed(mir, part.space.inverted())
                part.bm = geom.boolean(rg.scene, part.bm, [local], 'UNION')
            else:
                rg.new_part(f"{f.uid}.{key}", "Part", mir, Matrix.Identity(4), part.hardware)
            world.free()
        return
    _replay(rg, f, [T])


def h_boolean(rg, f):
    targets = rg.keys_of([r.ob for r in f.bool_targets])
    tools = [k for k in rg.keys_of([r.ob for r in f.bool_tools]) if k not in targets]
    if not targets or not tools:
        raise CADError("Choose target and tool parts (select tools, then the target, then Boolean)")
    for tk in targets:
        tpart = rg.parts[tk]
        inv = tpart.space.inverted()
        local = []
        for k in tools:
            p = rg.parts[k]
            local.append(geom.transformed(p.bm, inv @ p.space))
        if f.bool_op == 'INTERSECT' and len(local) > 1:
            local = [geom.union_all(rg.scene, local)]
        tpart.bm = geom.boolean(rg.scene, tpart.bm, local, f.bool_op)
    if not f.keep_tools:
        for k in tools:
            gone = rg.parts.pop(k, None)
            if gone is not None:
                gone.bm.free()
            rg.consumed.add(k)


def h_primitive(rg, f):
    M = sg.space_matrix(f) @ Matrix.Translation(Vector(f.location)) @ \
        Euler(f.rotation).to_matrix().to_4x4()
    s = f.size3
    r, r2, h = f.radius, f.radius2, f.height
    zoff = 0.0
    if f.prim == 'BOX':
        if min(s) <= 0:
            raise CADError("Size must be more than 0")
        if f.centered:
            zoff = -s[2] / 2.0
        bm = geom.box(s[0], s[1], s[2], M @ Matrix.Translation((0, 0, zoff)))
    elif f.prim in {'CYLINDER', 'TUBE', 'CONE'}:
        if r <= 0 or h <= 0:
            raise CADError("Radius and height must be more than 0")
        if f.centered:
            zoff = -h / 2.0
        Mz = M @ Matrix.Translation((0, 0, zoff))
        n = rg.seg(r)
        cut = f.operation == 'REMOVE'   # holes are circumscribed so they never print undersized
        if f.prim == 'CYLINDER':
            bm = geom.cylinder(r, 0.0, h, n, Mz, circum=cut)
        elif f.prim == 'CONE':
            nc = rg.seg(max(r, r2))
            kc = 1.0 / math.cos(math.pi / nc) if cut else 1.0
            bm = geom.frustum(r * kc, r2 * kc, 0.0, h, nc, Mz)
        else:
            if r2 >= r:
                raise CADError("Inner radius must be smaller than the outer radius")
            outer = [(r * math.cos(2 * math.pi * i / n), r * math.sin(2 * math.pi * i / n)) for i in range(n)]
            ni = rg.seg(r2)
            ri = resolution.circumscribe(r2, ni)
            inner = [(ri * math.cos(2 * math.pi * i / ni), ri * math.sin(2 * math.pi * i / ni)) for i in range(ni)]
            bm = geom.prism([(outer, [inner])], 0.0, h, Mz)
    else:
        if r <= 0:
            raise CADError("Radius must be more than 0")
        zoff = 0.0 if f.centered else r
        bm = geom.sphere(r, rg.seg(r), M @ Matrix.Translation((0, 0, zoff)))
    rg.apply(f, f.operation, [bm], explicit=rg.explicit_target(f))


# --- fit test coupons ------------------------------------------------------------

def _gaps(f):
    lo, hi, st = f.cl_min, max(f.cl_max, f.cl_min), max(f.cl_step, 0.01)
    n = min(int(round((hi - lo) / st)) + 1, 24)
    return [round(lo + st * i, 3) for i in range(n)]


def _label(g):
    return f"{g:.2f}"


def _engrave(rg, bm, labels, size_mm, depth_mm, top_z):
    k = rg.k
    cuts = []
    for text, x, y in labels:
        t = geom.text_mesh(rg.scene, text, size_mm * k, (depth_mm + 1.0) * k)
        bmesh.ops.translate(t, verts=t.verts, vec=Vector((x, y, top_z - depth_mm * k)))
        cuts.append(t)
    if not cuts:
        return bm
    return geom.boolean(rg.scene, bm, cuts, 'DIFFERENCE')


def h_coupon(rg, f):
    k = rg.k
    gaps = _gaps(f)
    gmax = max(max(gaps), 0.0)
    if f.coupon == 'FIT':
        D = f.coupon_d
        cols = min(len(gaps), 6)
        rows = int(math.ceil(len(gaps) / cols))
        px = D + 2 * gmax + 6.0
        py = D + 2 * gmax + 11.0
        W, H, T = cols * px + 4.0, rows * py + 2.0, 6.0
        M = sg.space_matrix(f) @ Matrix.Translation(Vector(f.location))
        plate = geom.box(W * k, H * k, T * k, M @ Matrix.Translation((0, (H / 2.0) * k, 0)))
        cuts, labels = [], []
        for i, g in enumerate(gaps):
            cx = (-W / 2.0 + 2.0 + px * (i % cols + 0.5))
            cy = H - 1.0 - py * (i // cols) - (D / 2 + gmax + 2.0)
            r = D / 2.0 + g
            n = rg.seg(r * k)
            cuts.append(geom.cylinder(r * k, -1.0 * k, (T + 1.0) * k, n,
                                      M @ Matrix.Translation((cx * k, cy * k, 0)), circum=True))
            labels.append((_label(g), cx * k, (cy - D / 2.0 - gmax - 3.6) * k))
        plate = geom.boolean(rg.scene, plate, cuts, 'DIFFERENCE')
        plate = _engrave(rg, plate, labels, 3.2, 0.6, T * k)
        rg.apply(f, 'NEW', [plate], key=f"{f.uid}.plate", name=f"Fit Coupon Plate Ø{D:g}")
        # peg: handle disc + accurate pin (inscribed polygon so it is never oversized)
        base_r = D / 2.0 + 4.0
        pm = M @ Matrix.Translation((0, -(base_r + 4.0) * k, 0))
        peg = geom.cylinder(base_r * k, 0.0, 3.0 * k, rg.seg(base_r * k), pm)
        pin = geom.cylinder(D / 2.0 * k, 2.9 * k, (3.0 + T + 3.0) * k, rg.seg(D / 2.0 * k), pm)
        peg = geom.boolean(rg.scene, peg, [pin], 'UNION')
        rg.apply(f, 'NEW', [peg], key=f"{f.uid}.peg", name=f"Fit Coupon Peg Ø{D:g}")
        _set(f, 'info', f"{len(gaps)} holes for a Ø{D:g} peg, gaps {gaps[0]:.2f}–{gaps[-1]:.2f} mm per side.\n"
             "Print both, push the peg into each hole: note the gap that gives press, snug, sliding and loose.")
        return
    # print-in-place: pin with 45° flare + cap, captive ring with matching chamfers
    rp = max(f.coupon_d * 0.25, 1.5)
    fl, ct, H, wall = 1.2, 1.4, 7.0, 2.4
    cols = min(len(gaps), 6)
    pitch = 2 * (rp + fl + gmax * 1.5 + wall) + 3.0
    M = sg.space_matrix(f) @ Matrix.Translation(Vector(f.location))
    pins, rings, labels = [], [], []
    s2 = math.sqrt(2.0)
    for i, g in enumerate(gaps):
        cx = pitch * (i % cols) - pitch * (cols - 1) / 2.0
        cy = -pitch * (i // cols)
        fr = M @ Matrix.Translation((cx * k, cy * k, 0))
        pin_prof = [(0.0, 0.0), (rp + fl, 0.0), (rp, fl), (rp, H), (rp + fl, H + fl), (rp + fl, H + fl + ct),
                    (0.0, H + fl + ct)]
        ro = rp + g + wall + fl
        rt = H - g * (s2 - 1.0)
        ring_prof = [(rp + fl + g * s2, 0.0), (ro, 0.0), (ro, rt), (rp + g, rt),
                     (rp + g, fl + g * (s2 - 1.0))]
        n = rg.seg(ro * k)
        pins.append(geom.revolve_z([(r * k, z * k) for r, z in pin_prof], n, fr))
        rb = geom.revolve([[(r * k, z * k) for r, z in ring_prof]], 2 * math.pi, n,
                          lambda r, a, t, fr=fr: fr @ Vector((r * math.cos(t), r * math.sin(t), a)))
        rings.append(rb)
        labels.append((_label(g), cx * k, cy * k))
    pin_bm = geom.merge(pins)
    pin_bm = _engrave(rg, pin_bm, [(t, x, y) for t, x, y in labels], 1.9, 0.4, (H + fl + ct) * k)
    rg.apply(f, 'NEW', [pin_bm], key=f"{f.uid}.pins", name="PIP Coupon Pins")
    rg.apply(f, 'NEW', [geom.merge(rings)], key=f"{f.uid}.rings", name="PIP Coupon Rings")
    _set(f, 'info', f"{len(gaps)} pin + ring cells, gaps {gaps[0]:.2f}–{gaps[-1]:.2f} mm (number on each cap).\n"
         "Print as is: the smallest gap whose ring spins freely is your print-in-place clearance.")


HANDLERS = {
    'SKETCH': h_sketch, 'EXTRUDE': h_extrude, 'REVOLVE': h_revolve, 'LOFT': h_loft, 'SWEEP': h_sweep,
    'FILLET': h_fillet, 'CHAMFER': h_chamfer, 'SHELL': h_shell, 'HOLE': h_hole,
    'PATTERN_LINEAR': h_pattern_linear, 'PATTERN_CIRCULAR': h_pattern_circular, 'MIRROR': h_mirror,
    'BOOLEAN': h_boolean, 'PRIMITIVE': h_primitive, 'COUPON': h_coupon,
}


# ----------------------------------------------------------------------------
# public API
# ----------------------------------------------------------------------------

def regenerate(scene):
    if scene is None or _state['running']:
        return
    _state['running'] = True
    t0 = time.perf_counter()
    try:
        Regen(scene).run()
    finally:
        _state['running'] = False
        last_ms[0] = (time.perf_counter() - t0) * 1000.0
    from . import overlay
    overlay.invalidate()
    overlay.tag_redraw()


def schedule(scene):
    if _state['suspend'] or scene is None:
        return
    _pending.add(scene.name)
    if not bpy.app.timers.is_registered(_tick):
        bpy.app.timers.register(_tick, first_interval=0.05)


def _tick():
    if _state['running']:
        return 0.05
    names = list(_pending)
    _pending.clear()
    for name in names:
        sc = bpy.data.scenes.get(name)
        if sc is not None:
            regenerate(sc)
    return None


class suspended:
    def __enter__(self):
        _state['suspend'] += 1

    def __exit__(self, *a):
        _state['suspend'] -= 1
        return False


def new_uid(sc):
    sc.uid_counter += 1
    return sc.uid_counter


def unique_name(sc, kind_label):
    n = 1
    names = {f.name for f in sc.features}
    while f"{kind_label} {n}" in names:
        n += 1
    return f"{kind_label} {n}"


def add_feature(scene, kind, index=None):
    """Add a feature after the active one (or at the end / rollback bar)."""
    from .props import KIND_LABEL
    sc = scene.cadm
    with suspended():
        f = sc.features.add()
        f.uid = new_uid(sc)
        f.kind = kind
        f.name = unique_name(sc, KIND_LABEL[kind])
        pos = len(sc.features) - 1
        if index is None and sc.rollback >= 0:
            index = sc.rollback + 1
        if index is not None and 0 <= index < pos:
            sc.features.move(pos, index)
            pos = index
            if sc.rollback >= 0:
                sc.rollback = pos
        sc.active_index = pos
    return sc.features[pos]


@bpy.app.handlers.persistent
def _on_undo(*_):
    try:
        scene = bpy.context.scene
    except AttributeError:
        return
    if scene is not None and getattr(scene, "cadm", None) and len(scene.cadm.features):
        schedule(scene)


def register():
    bpy.app.handlers.undo_post.append(_on_undo)
    bpy.app.handlers.redo_post.append(_on_undo)


def unregister():
    for h in (bpy.app.handlers.undo_post, bpy.app.handlers.redo_post):
        if _on_undo in h:
            h.remove(_on_undo)
    if bpy.app.timers.is_registered(_tick):
        bpy.app.timers.unregister(_tick)
