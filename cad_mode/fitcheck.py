"""Fit check: measure how two parts will fit once printed.

For each pair of parts the check finds
  * overlap (Boolean intersect volume + how deep it goes),
  * the tightest clearance between surfaces that face each other,
  * flat faces that touch (seated, zero gap),
and grades the result with the active printer's clearances (press / snug /
slide / loose, plus whether a print-in-place gap would fuse).  A colour map
is drawn on the surfaces near each other.
"""

import math
from itertools import combinations

import bmesh
import bpy
from bpy.props import BoolProperty
from bpy.types import Operator
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from . import geom, printers, regen, units

CONTACT_MM = 0.005
MAX_SAMPLES = 250000

# runtime heat map data for the overlay
HEAT = {'items': [], 'overlap': []}
_xray_by_us = set()


def clear_heat():
    HEAT['items'] = []
    HEAT['overlap'] = []


def _world_bm(ob, depsgraph):
    ev = ob.evaluated_get(depsgraph)
    me = ev.to_mesh()
    bm = bmesh.new()
    bm.from_mesh(me)
    ev.to_mesh_clear()
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    geom.transform(bm, ob.matrix_world)
    bm.normal_update()
    bm.faces.ensure_lookup_table()
    return bm


def _bbox_gap(a, b):
    """Distance between two world bboxes (0 when they overlap)."""
    d = 0.0
    for i in range(3):
        g = max(a[0][i] - b[1][i], b[0][i] - a[1][i], 0.0)
        d += g * g
    return math.sqrt(d)


def _tri_grid(tri, spacing, max_n=16):
    """Barycentric grid on a triangle: (points, n).  Point (i, j) is at index _gi(i, j, n)."""
    a, b, c = (v.co for v in tri.verts)
    longest = max((b - a).length, (c - b).length, (a - c).length)
    n = max(1, min(max_n, int(math.ceil(longest / spacing))))
    pts = []
    for i in range(n + 1):
        for j in range(n + 1 - i):
            pts.append(a + (b - a) * (i / n) + (c - a) * (j / n))
    return pts, n


def _gi(i, j, n):
    # index of (i, j) in the order _tri_grid emits points
    return i * (n + 1) - (i * (i - 1)) // 2 + j


def _grid_tris(n):
    out = []
    for i in range(n):
        for j in range(n - i):
            out.append((_gi(i, j, n), _gi(i + 1, j, n), _gi(i, j + 1, n)))
            if i + j < n - 1:
                out.append((_gi(i + 1, j, n), _gi(i + 1, j + 1, n), _gi(i, j + 1, n)))
    return out


class Side:
    """Samples one part's surface against the other part.

    Every sample point gets a gap (facing surfaces only), 'inside' (it is
    inside the other part) or nothing.  The points are kept for the colour map.
    """

    def __init__(self, bm, other_tree, other_bb, reach, spacing, contact):
        self.contact = contact
        self.bm = bm
        self.tree = other_tree
        self.reach = reach
        self.spacing = spacing
        self.other_bb = other_bb

    def run(self, budget):
        reach, tree = self.reach, self.tree
        lo, hi = self.other_bb
        lo = lo - Vector((reach,) * 3)
        hi = hi + Vector((reach,) * 3)
        facing = []     # (gap, area)
        inside_area = 0.0
        grids = []      # (face normal, points, n, per-point state)
        used = 0
        clipped = False
        for fc in self.bm.faces:
            c = fc.calc_center_median()
            r = max((v.co - c).length for v in fc.verts)
            if (c.x + r < lo.x or c.y + r < lo.y or c.z + r < lo.z or
                    c.x - r > hi.x or c.y - r > hi.y or c.z - r > hi.z):
                continue
            probe = tree.find_nearest(c, reach + r)
            if probe[0] is None:
                continue
            n = fc.normal.copy()
            area = fc.calc_area()
            pts, gn = _tri_grid(fc, self.spacing)
            used += len(pts)
            if used > budget:
                clipped = True
                break
            w = area / len(pts)
            state = []
            hit = False
            for p in pts:
                q, nq, _i, d = tree.find_nearest(p, reach)
                st = None
                if q is not None:
                    if d < self.contact:
                        if n.dot(nq) < -0.7:
                            st = d
                    else:
                        v = (q - p).normalized()
                        if v.dot(nq) > 0.3:
                            st = 'IN'           # inside the other part
                        elif n.dot(nq) <= -0.7 and v.dot(n) >= 0.3:
                            st = d              # facing surface in front of this one
                if st == 'IN':
                    inside_area += w
                    hit = True
                elif st is not None:
                    facing.append((st, w))
                    hit = True
                state.append(st)
            if hit:
                grids.append((n, pts, gn, state))
        return facing, inside_area, grids, clipped


def _summary(facing, fits, mm):
    """Area share of each fit class among facing surfaces."""
    tot = sum(w for _, w in facing) or 1.0
    by = {}
    for d, w in facing:
        g = d * mm
        cls = 'CONTACT' if g < CONTACT_MM else printers.classify(g, fits)
        e = by.setdefault(cls, [0.0, g])
        e[0] += w
        e[1] = min(e[1], g)
    order = ['CONTACT', 'PRESS', 'SNUG', 'SLIDE', 'LOOSE', 'GAP']
    lines = []
    for cls in order:
        if cls in by:
            share, gmin = by[cls]
            if share / tot < 0.03 and len(by) > 1:
                continue            # edge noise
            lines.append(f"{printers.FIT_LABELS[cls][0]}: {100 * share / tot:.0f}% of the facing area"
                         + ("" if cls == 'CONTACT' else f" (from {gmin:.3f} mm)"))
    return lines


def check_pair(scene, ob_a, ob_b, depsgraph, fits):
    """Return (result dict, heat items, overlap tris)."""
    mm = units.mm_per_unit(scene)
    k = 1.0 / mm
    reach = max(1.0, 3.0 * fits['loose'] + 0.2) * k
    bma = _world_bm(ob_a, depsgraph)
    bmb = _world_bm(ob_b, depsgraph)
    try:
        bba, bbb = geom.bbox(bma), geom.bbox(bmb)
        res = dict(a=ob_a.name, b=ob_b.name, gap=-1.0, overlap_depth=0.0, overlap_volume=0.0, contact=False,
                   verdict='GAP', pip_ok=True, detail="")
        heat = []
        overlap_tris = []
        if bba is None or bbb is None:
            res['detail'] = "One of the parts is empty"
            return res, heat, overlap_tris
        far = _bbox_gap(bba, bbb)
        tree_a = BVHTree.FromBMesh(bma)
        tree_b = BVHTree.FromBMesh(bmb)
        if far > reach:
            # not near each other: just report the distance
            dmin = None
            src, tree = (bma, tree_b) if len(bma.verts) < len(bmb.verts) else (bmb, tree_a)
            for v in src.verts:
                q, _n, _i, d = tree.find_nearest(v.co)
                if q is not None and (dmin is None or d < dmin):
                    dmin = d
            res['gap'] = (dmin if dmin is not None else far) * mm
            res['verdict'] = 'GAP'
            res['detail'] = "Parts aren't close enough to fit together"
            return res, heat, overlap_tris

        # 1) overlap volume
        inter = geom.boolean(scene, bma, [bmb], 'INTERSECT')
        vol = geom.volume(inter) * mm ** 3
        depth = 0.0
        if vol > 1e-4 and inter.verts:
            for v in inter.verts:
                qa = tree_a.find_nearest(v.co)
                qb = tree_b.find_nearest(v.co)
                da = qa[3] if qa[0] is not None else 0.0
                db = qb[3] if qb[0] is not None else 0.0
                depth = max(depth, max(da, db))
            bmesh.ops.triangulate(inter, faces=inter.faces[:])
            for fc in inter.faces:
                overlap_tris.extend(tuple(v.co) for v in fc.verts)
        inter.free()

        # 2) clearance between facing surfaces
        diag = max((bba[1] - bba[0]).length, (bbb[1] - bbb[0]).length)
        spacing = max(diag / 80.0, 0.5 * k)
        sa = Side(bma, tree_b, bbb, reach, spacing, CONTACT_MM * k).run(MAX_SAMPLES // 2)
        sb = Side(bmb, tree_a, bba, reach, spacing, CONTACT_MM * k).run(MAX_SAMPLES // 2)
        facing = sa[0] + sb[0]
        gaps = [d * mm for d, _ in facing]
        contact = any(g < CONTACT_MM for g in gaps)
        open_gaps = [g for g in gaps if g >= CONTACT_MM]
        overlap = vol > 1e-4
        res['overlap_volume'] = vol if overlap else 0.0
        res['overlap_depth'] = depth * mm if overlap else 0.0
        res['contact'] = contact
        res['gap'] = min(open_gaps) if open_gaps else (0.0 if contact else -1.0)
        if overlap:
            res['verdict'] = printers.classify(-res['overlap_depth'], fits)
        elif open_gaps:
            res['verdict'] = printers.classify(res['gap'], fits)
        elif contact:
            res['verdict'] = 'CONTACT'
        else:
            res['verdict'] = 'GAP'
        res['pip_ok'] = (not overlap) and (not contact) and (res['gap'] < 0 or res['gap'] >= fits['pip'] - 1e-6)
        lines = _summary(facing, fits, mm)
        if overlap and res['verdict'] == 'PRESS':
            lines.insert(0, "Small overlap - OK for a press fit on this printer")
        if contact and open_gaps:
            lines.append("Flat faces touch (seated) - grade is from the tightest open gap")
        if sa[3] or sb[3]:
            lines.append("Very dense mesh: only part of it was sampled")
        res['detail'] = "\n".join(lines)

        # 3) colour map: per sample point, stored in each object's local space so it follows the part
        tri_cache = {}
        for ob, side in ((ob_a, sa), (ob_b, sb)):
            inv = ob.matrix_world.inverted()
            off = max(0.02 * k, diag * 0.0004)
            cos, cols, idx = [], [], []
            for nrm, pts, gn, state in side[2]:
                base = len(cos)
                for p, st in zip(pts, state):
                    cos.append(tuple(inv @ (p + nrm * off)))
                    if st == 'IN':
                        col = printers.FIT_LABELS['INTERFERE'][3] if overlap else None
                    elif st is None:
                        col = None
                    else:
                        g = st * mm
                        col = printers.FIT_LABELS['CONTACT' if g < CONTACT_MM else printers.classify(g, fits)][3]
                    cols.append((col[0], col[1], col[2], 0.9) if col else (0.0, 0.0, 0.0, 0.0))
                tris = tri_cache.get(gn)
                if tris is None:
                    tris = tri_cache[gn] = _grid_tris(gn)
                idx.extend((base + t0, base + t1, base + t2) for t0, t1, t2 in tris)
            if idx:
                heat.append(dict(ob=ob.name, matrix=ob.matrix_world.copy(), nverts=len(ob.data.vertices),
                                 cos=cos, cols=cols, idx=idx))
        return res, heat, overlap_tris
    finally:
        bma.free()
        bmb.free()


def pairs_for(context):
    scene = context.scene
    parts = [ob for ob in regen.part_objects(scene) if ob.visible_get()]
    sel = [ob for ob in context.selected_objects if ob in parts]
    if len(sel) == 2:
        return [tuple(sel)]
    pool = sel if len(sel) > 2 else parts
    anchors = sel if len(sel) == 1 else None
    margin = 2.0 / units.mm_per_unit(scene)

    def near(a, b):
        ba = [a.matrix_world @ Vector(c) for c in a.bound_box]
        bb = [b.matrix_world @ Vector(c) for c in b.bound_box]
        lo_a = Vector([min(p[i] for p in ba) for i in range(3)])
        hi_a = Vector([max(p[i] for p in ba) for i in range(3)])
        lo_b = Vector([min(p[i] for p in bb) for i in range(3)])
        hi_b = Vector([max(p[i] for p in bb) for i in range(3)])
        return _bbox_gap((lo_a, hi_a), (lo_b, hi_b)) <= margin

    out = []
    if anchors:
        a = anchors[0]
        out = [(a, b) for b in parts if b is not a and near(a, b)]
    else:
        out = [(a, b) for a, b in combinations(pool, 2) if near(a, b)]
        # hardware is checked against parts, not against other hardware
        out = [(a, b) for a, b in out if not (a.cadm.hardware and b.cadm.hardware)]
    return out[:12]


def run_fit_check(context, pairs):
    scene = context.scene
    sc = scene.cadm
    fits = regen.active_fits(scene)
    dg = context.evaluated_depsgraph_get()
    sc.fit_results.clear()
    clear_heat()
    for a, b in pairs:
        res, heat, overlap = check_pair(scene, a, b, dg, fits)
        r = sc.fit_results.add()
        for key, val in res.items():
            setattr(r, key, val)
        r.label = f"{a.name} / {b.name}"
        HEAT['items'].extend(heat)
        if overlap:
            HEAT['overlap'].append(dict(obs=(a.name, b.name), matrices=(a.matrix_world.copy(), b.matrix_world.copy()),
                                        cos=overlap))
    from . import overlay
    overlay.tag_redraw()
    return sc.fit_results


class CADM_OT_fit_check(Operator):
    bl_idname = "cadm.fit_check"
    bl_label = "Fit Check"
    bl_description = ("Check how the selected parts will fit when printed on the chosen printer "
                      "(select two parts, or one part to check it against everything it touches)")
    bl_options = {'REGISTER'}

    def execute(self, context):
        pairs = pairs_for(context)
        if not pairs:
            self.report({'WARNING'}, "Select two parts that sit next to each other (or one part touching others)")
            return {'CANCELLED'}
        res = run_fit_check(context, pairs)
        worst = None
        rank = ['INTERFERE', 'PRESS', 'CONTACT', 'SNUG', 'SLIDE', 'LOOSE', 'GAP']
        for r in res:
            if worst is None or rank.index(r.verdict) < rank.index(worst.verdict):
                worst = r
        if worst is not None:
            lab = printers.FIT_LABELS[worst.verdict][0]
            gap = f", tightest gap {worst.gap:.3f} mm" if worst.gap >= 0 else ""
            self.report({'WARNING'} if worst.verdict == 'INTERFERE' else {'INFO'},
                        f"{len(res)} pair(s) checked - {worst.a} / {worst.b}: {lab}{gap}")
        sc = context.scene.cadm
        sc.show_heatmap = True
        # mating surfaces are usually hidden inside the parts: show them with X-Ray
        sp = context.space_data
        if sp is not None and sp.type == 'VIEW_3D' and not sp.shading.show_xray:
            sp.shading.show_xray = True
            _xray_by_us.add(sp.as_pointer())
        for area in context.screen.areas if context.screen else []:
            if area.type == 'VIEW_3D':
                for reg in area.regions:
                    if reg.type == 'UI':
                        reg.tag_redraw()
        return {'FINISHED'}


class CADM_OT_fit_clear(Operator):
    bl_idname = "cadm.fit_clear"
    bl_label = "Clear Fit Check"
    bl_description = "Remove the fit check results and colours"
    bl_options = {'REGISTER'}

    def execute(self, context):
        context.scene.cadm.fit_results.clear()
        clear_heat()
        sp = context.space_data
        if sp is not None and sp.type == 'VIEW_3D' and sp.as_pointer() in _xray_by_us:
            sp.shading.show_xray = False
            _xray_by_us.discard(sp.as_pointer())
        from . import overlay
        overlay.tag_redraw()
        return {'FINISHED'}


classes = (CADM_OT_fit_check, CADM_OT_fit_clear)


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    clear_heat()
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
