"""Headless test suite.  Run with:

    blender -b --factory-startup --python tests/run_tests.py

Exits with code 1 if any test fails.
"""

import math
import os
import re
import struct
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import bmesh  # noqa: E402
import bpy  # noqa: E402

import cad_mode  # noqa: E402

cad_mode.register()

from cad_mode import fasteners, fitcheck, geom, printers, regen, resolution, units  # noqa: E402
from cad_mode import sketchgeom as sg  # noqa: E402

RESULTS = []


def test(fn):
    RESULTS.append(fn)
    return fn


def fresh():
    scene = bpy.context.scene
    for ob in list(bpy.data.objects):
        bpy.data.objects.remove(ob, do_unlink=True)
    for me in list(bpy.data.meshes):
        bpy.data.meshes.remove(me)
    sc = scene.cadm
    sc.features.clear()
    sc.fit_results.clear()
    sc.rollback = -1
    sc.uid_counter = 0
    sc.part_counter = 0
    sc.printer_id = 'PRUSA_MK4'
    sc.material = 'PLA'
    sc.quality = 'FINE'
    us = scene.unit_settings
    us.system, us.scale_length, us.length_unit = 'METRIC', 0.001, 'MILLIMETERS'
    return scene


def feat(scene, kind, **kw):
    f = regen.add_feature(scene, kind)
    with regen.suspended():
        for k, v in kw.items():
            setattr(f, k, v)
    return f


def box(scene, size, loc=(0, 0, 0), op='NEW'):
    return feat(scene, 'PRIMITIVE', prim='BOX', size3=size, location=loc, operation=op)


def build(scene):
    regen.regenerate(scene)
    errs = [(f.name, f.error) for f in scene.cadm.features if f.error]
    assert not errs, f"feature errors: {errs}"


def parts(scene, hardware=False):
    return [o for o in regen.part_objects(scene) if o.cadm.hardware == hardware]


def vol(ob):
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    v = bm.calc_volume(signed=False)
    closed = geom.is_closed(bm)
    bm.free()
    return v, closed


def close(a, b, rel=0.005, absol=1e-6):
    return abs(a - b) <= max(abs(b) * rel, absol)


# ----------------------------------------------------------------------------
# screws / resolution
# ----------------------------------------------------------------------------

@test
def spec_parsing():
    P = fasteners.parse_spec
    assert P("M5x8") == ('M5', 8.0), P("M5x8")
    assert P("m5 8mm") == ('M5', 8.0), P("m5 8mm")
    assert P("M5x0.8x8") == ('M5', 8.0), P("M5x0.8x8")
    assert P("M5") == ('M5', None), P("M5")
    assert P("M3 x 12") == ('M3', 12.0), P("M3 x 12")
    assert P(" M2.5X6 ") == ('M2.5', 6.0), P(" M2.5X6 ")
    for bad in ("M7x10", "hello", "", "M5x-3"):
        try:
            P(bad)
        except fasteners.SpecError:
            continue
        raise AssertionError(f"{bad!r} should be rejected")


@test
def segment_counts_hide_facets():
    for name, (tol, ang) in resolution.QUALITY_PRESETS.items():
        for r in (0.5, 1.0, 2.5, 5.0, 20.0, 100.0, 400.0):
            n = resolution.segments_mm(r, tol_mm=tol, max_angle_deg=ang)
            assert n % 4 == 0, (name, r, n)
            if n < resolution.MAX_FULL:
                sag = r * (1 - math.cos(math.pi / n))
                assert sag <= tol + 1e-9, (name, r, n, sag)
                assert 360.0 / n <= ang + 1e-9, (name, r, n)
            assert n >= resolution.MIN_FULL
    # bigger circles get more segments
    a = resolution.segments_mm(2.0, tol_mm=0.01, max_angle_deg=4)
    b = resolution.segments_mm(50.0, tol_mm=0.01, max_angle_deg=4)
    assert b > a, (a, b)
    assert close(resolution.circumscribe(1.0, 4), math.sqrt(2.0))


@test
def socket_head_hole_volume():
    s = fresh()
    box(s, (30, 20, 10))
    h = feat(s, 'HOLE', fastener="M5 8mm", show_hardware=True)
    p = h.points.add()
    p.co, p.no = (0, 0, 10), (0, 0, 1)
    build(s)
    assert (h.size, h.screw_length) == ('M5', 8.0)
    body = parts(s)[0]
    v, closed = vol(body)
    assert closed
    fits = regen.active_fits(s)
    hd = fasteners.design_hole('M5', 8.0, fits=fits)
    cb_r = max(r for r, _ in hd.profile)
    sh_r = min(r for r, d in hd.profile if d > 0 and r > 0)
    cb_d = max(d for r, d in hd.profile if abs(r - cb_r) < 1e-9)
    n_cb = resolution.segments(s, cb_r)
    k = 1.0 / math.cos(math.pi / n_cb)
    area = lambda r: 0.5 * n_cb * (r * k) ** 2 * math.sin(2 * math.pi / n_cb)  # noqa: E731
    expect = 6000 - area(cb_r) * cb_d - area(sh_r) * (10 - cb_d)
    assert close(v, expect, rel=0.002), (v, expect)
    hw = parts(s, True)
    assert len(hw) == 1 and vol(hw[0])[1], "screw hardware missing / open"


@test
def every_hole_type_and_head():
    combos = [(t, hd) for t, *_ in fasteners.HOLE_TYPES for hd, *_ in fasteners.HEADS]
    for hole_type, head in combos:
        s = fresh()
        box(s, (30, 30, 20))
        h = feat(s, 'HOLE', fastener="M4x12", hole_type=hole_type, head=head)
        p = h.points.add()
        p.co, p.no = (0, 0, 20), (0, 0, 1)
        build(s)
        v, closed = vol(parts(s)[0])
        assert closed, (hole_type, head, "not closed")
        assert 30 * 30 * 20 * 0.9 < v < 30 * 30 * 20 - 50, (hole_type, head, v)


@test
def clearance_hole_never_undersized():
    s = fresh()
    box(s, (20, 20, 10))
    h = feat(s, 'HOLE', fastener="M3x10", head='NONE', hole_type='CLEARANCE')
    p = h.points.add()
    p.co, p.no = (0, 0, 10), (0, 0, 1)
    build(s)
    fits = regen.active_fits(s)
    want = fasteners.clearance_diameter('M3', 'NORMAL', fits, 'PRINTER') / 2.0
    ob = parts(s)[0]
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    radii = [math.hypot(v.co.x, v.co.y) for v in bm.verts if 2.0 < v.co.z < 8.0 or abs(v.co.z - 5) < 5.5]
    wall = [r for r in radii if r < 4.0]
    bm.free()
    assert wall, "no hole wall found"
    # vertices of a circumscribed polygon lie at r / cos(pi/n) >= r
    assert min(wall) >= want - 1e-6, (min(wall), want)
    assert min(wall) <= want / math.cos(math.pi / 16) + 1e-6


@test
def threaded_and_nut_trap():
    s = fresh()
    box(s, (30, 30, 15))
    h = feat(s, 'HOLE', fastener="M8x15", hole_type='THREADED', head='NONE', hole_end='THROUGH')
    p = h.points.add()
    p.co, p.no = (0, 0, 15), (0, 0, 1)
    build(s)
    v, closed = vol(parts(s)[0])
    assert closed
    s = fresh()
    box(s, (30, 30, 15))
    h = feat(s, 'HOLE', fastener="M4x16", hole_type='NUT_TRAP', show_hardware=True)
    p = h.points.add()
    p.co, p.no = (0, 0, 15), (0, 0, 1)
    build(s)
    names = [o.name for o in parts(s, True)]
    assert any("Nut" in n for n in names), names


# ----------------------------------------------------------------------------
# features
# ----------------------------------------------------------------------------

def sketch(scene, plane='TOP', offset=0.0, ents=()):
    f = feat(scene, 'SKETCH', plane=plane, plane_offset=offset)
    with regen.suspended():
        for kind, kw in ents:
            e = f.entities.add()
            e.kind = kind
            for k, v in kw.items():
                setattr(e, k, v)
    return f


@test
def sketch_extrude_with_hole():
    s = fresh()
    sk = sketch(s, ents=[('RECT', dict(p1=(0, 0), p2=(40, 20))), ('CIRCLE', dict(p1=(10, 0), radius=3))])
    feat(s, 'EXTRUDE', sketch_uid=sk.uid, depth=5.0, operation='NEW')
    build(s)
    v, closed = vol(parts(s)[0])
    assert closed
    assert close(v, 40 * 20 * 5 - math.pi * 9 * 5, rel=0.01), v
    assert v < 40 * 20 * 5 - math.pi * 9 * 5, "hole should be circumscribed (slightly bigger)"


@test
def line_loop_sketch():
    s = fresh()
    pts = [(0, 0), (10, 0), (10, 10), (0, 10)]
    ents = [('LINE', dict(p1=pts[i], p2=pts[(i + 1) % 4])) for i in range(4)]
    sk = sketch(s, ents=ents)
    assert len(sg.sketch_loops(s, sk)) == 1
    feat(s, 'EXTRUDE', sketch_uid=sk.uid, depth=2.0)
    build(s)
    assert close(vol(parts(s)[0])[0], 200.0)


def lens_area(r, d):
    return 2 * r * r * math.acos(d / (2 * r)) - (d / 2) * math.sqrt(4 * r * r - d * d)


@test
def sketch_regions_like_onshape():
    from cad_mode import regions
    s = fresh()
    sk = sketch(s, ents=[('CIRCLE', dict(p1=(-6, 0), radius=10)), ('CIRCLE', dict(p1=(6, 0), radius=10))])
    arr = regions.get(s, sk)
    assert len(arr.faces) == 3, [f.area for f in arr.faces]
    lens = lens_area(10, 12)
    union = 2 * math.pi * 100 - lens
    ex = feat(s, 'EXTRUDE', sketch_uid=sk.uid, depth=5.0)
    build(s)
    v, closed = vol(parts(s)[0])
    assert closed and close(v, union * 5, rel=0.01), (v, union * 5)
    # pick the lens only
    with regen.suspended():
        ex.region_pick = True
        ex.regions.add().co = (0, 0, 0)
    build(s)
    v, closed = vol(parts(s)[0])
    assert closed and close(v, lens * 5, rel=0.01), (v, lens * 5)
    # both crescents, not the lens
    with regen.suspended():
        ex.regions.clear()
        ex.regions.add().co = (-12, 0, 0)
        ex.regions.add().co = (12, 0, 0)
    build(s)
    v, _closed = vol(parts(s)[0])
    assert close(v, (union - lens) * 5, rel=0.01), (v, (union - lens) * 5)
    # picks survive moving a circle a little
    with regen.suspended():
        sk.entities[1].p1 = (7, 0)
    build(s)
    assert "2 regions" in ex.info, ex.info
    # a pick that no longer lands anywhere is reported
    with regen.suspended():
        ex.regions.clear()
        ex.regions.add().co = (100, 100, 0)
    regen.regenerate(s)
    assert ex.error, "lost picks should be an error"


@test
def sketch_regions_cases():
    from cad_mode import regions
    s = fresh()
    cases = [
        # rect split by a line: two halves, auto = whole rect
        ([('RECT', dict(p1=(0, 0), p2=(20, 10))), ('LINE', dict(p1=(0, -8), p2=(0, 8)))], 2, 200.0),
        # circle over the rect edge: three regions, auto = union
        ([('RECT', dict(p1=(0, 0), p2=(20, 20))), ('CIRCLE', dict(p1=(10, 0), radius=4))], 3,
         400 + math.pi * 16 / 2),
        # line joining a hole to the outline doesn't split the plate
        ([('RECT', dict(p1=(0, 0), p2=(40, 20))), ('CIRCLE', dict(p1=(10, 0), radius=3)),
          ('LINE', dict(p1=(13, 0), p2=(20, 0)))], 2, 800 - math.pi * 9),
        # island in a hole in a plate
        ([('RECT', dict(p1=(0, 0), p2=(40, 40))), ('CIRCLE', dict(p1=(0, 0), radius=10)),
          ('CIRCLE', dict(p1=(0, 0), radius=4))], 3, 1600 - math.pi * 100 + math.pi * 16),
        # two overlapping holes in a plate merge into one hole
        ([('RECT', dict(p1=(0, 0), p2=(60, 30))), ('CIRCLE', dict(p1=(-4, 0), radius=6)),
          ('CIRCLE', dict(p1=(4, 0), radius=6))], 4, 1800 - (2 * math.pi * 36 - lens_area(6, 8))),
        # open line only: no region
        ([('LINE', dict(p1=(0, 0), p2=(10, 0)))], 0, 0.0),
    ]
    for ents, n_regions, area in cases:
        sk = sketch(s, ents=ents)
        arr = regions.get(s, sk)
        assert len(arr.faces) == n_regions, (ents, [round(f.area, 3) for f in arr.faces])
        got = sum(geom.signed_area(o) + sum(geom.signed_area(h) for h in hs)
                  for o, hs in arr.union(arr.auto_faces()))
        assert close(got, area, rel=0.01, absol=1e-6), (ents, got, area)


@test
def faces_know_their_feature():
    s = fresh()
    b = box(s, (40, 20, 10))
    h = feat(s, 'HOLE', fastener="M4x10")
    p = h.points.add()
    p.co, p.no = (0, 0, 10), (0, 0, 1)
    fi = feat(s, 'FILLET', edge_rule='FACE_NZ', radius=1.0)
    build(s)
    ob = parts(s)[0]
    uids = {regen.face_feature(ob, i) for i in range(len(ob.data.polygons))}
    assert {b.uid, h.uid, fi.uid} <= uids, (uids, b.uid, h.uid, fi.uid)


@test
def extrude_remove_through():
    s = fresh()
    box(s, (30, 30, 10))
    sk = sketch(s, offset=10.0, ents=[('RECT', dict(p1=(0, 0), p2=(10, 10)))])
    feat(s, 'EXTRUDE', sketch_uid=sk.uid, operation='REMOVE', extent='THROUGH', flip=True)
    build(s)
    assert close(vol(parts(s)[0])[0], 30 * 30 * 10 - 10 * 10 * 10, rel=0.002), vol(parts(s)[0])


@test
def revolve_tube():
    s = fresh()
    sk = sketch(s, plane='FRONT', ents=[('RECT', dict(p1=(10, 5), p2=(4, 10)))])
    feat(s, 'REVOLVE', sketch_uid=sk.uid, axis='V', angle=2 * math.pi)
    build(s)
    v, closed = vol(parts(s)[0])
    assert closed
    assert close(v, math.pi * (12 ** 2 - 8 ** 2) * 10, rel=0.01), v


@test
def loft_and_sweep():
    s = fresh()
    a = sketch(s, ents=[('CIRCLE', dict(p1=(0, 0), radius=10))])
    b = sketch(s, offset=20.0, ents=[('RECT', dict(p1=(0, 0), p2=(10, 10)))])
    feat(s, 'LOFT', sketch_uid=a.uid, sketch2_uid=b.uid)
    build(s)
    v, closed = vol(parts(s)[0])
    assert closed and 2000 < v < math.pi * 100 * 20, v
    s = fresh()
    prof = sketch(s, plane='RIGHT', ents=[('CIRCLE', dict(p1=(0, 5), radius=2))])
    path = sketch(s, plane='FRONT', ents=[('LINE', dict(p1=(0, 5), p2=(30, 5))),
                                          ('ARC', dict(p1=(30, 15), p2=(30, 5), p3=(40, 15)))])
    feat(s, 'SWEEP', sketch_uid=prof.uid, sketch2_uid=path.uid)
    build(s)
    v, closed = vol(parts(s)[0])
    assert closed and v > math.pi * 4 * 30, v


@test
def fillet_chamfer_shell():
    s = fresh()
    box(s, (20, 20, 10))
    feat(s, 'FILLET', edge_rule='ALL', radius=1.0)
    build(s)
    v, closed = vol(parts(s)[0])
    assert closed and 3900 < v < 4000, v
    s = fresh()
    box(s, (20, 20, 10))
    feat(s, 'CHAMFER', edge_rule='CONVEX', radius=1.0)
    build(s)
    v, closed = vol(parts(s)[0])
    assert closed and 3850 < v < 4000, v
    s = fresh()
    box(s, (20, 20, 10))
    feat(s, 'SHELL', remove_rule='PZ', thickness=2.0)
    build(s)
    v, closed = vol(parts(s)[0])
    assert closed
    assert close(v, 4000 - 16 * 16 * 8, rel=0.01), v


@test
def picked_edge_fillet():
    s = fresh()
    b = box(s, (20, 20, 10))
    build(s)
    ob = parts(s)[0]
    f = feat(s, 'FILLET', edge_rule='PICKED', radius=2.0, target_ob=ob, space_ob=ob)
    f.picks.add().co = (10, 0, 10)      # middle of one top edge
    build(s)
    assert "1 edge" in f.info or "edge" in f.info, f.info
    v, closed = vol(parts(s)[0])
    assert closed
    assert close(v, 4000 - (4 - math.pi) * 20, rel=0.01), v


@test
def patterns_and_mirror():
    s = fresh()
    box(s, (60, 20, 5))
    h = feat(s, 'HOLE', fastener="M3x5", head='NONE')
    p = h.points.add()
    p.co, p.no = (-20, 0, 5), (0, 0, 1)
    build(s)
    v1 = vol(parts(s)[0])[0]
    feat(s, 'PATTERN_LINEAR', pattern_refs=str(h.uid), count=3, distance=20.0, direction='X')
    build(s)
    v3 = vol(parts(s)[0])[0]
    assert close(6000 - v3, 3 * (6000 - v1), rel=0.01), (v1, v3)
    s = fresh()
    box(s, (40, 40, 5))
    h = feat(s, 'HOLE', fastener="M3x5", head='NONE')
    p = h.points.add()
    p.co, p.no = (15, 0, 5), (0, 0, 1)
    feat(s, 'PATTERN_CIRCULAR', pattern_refs=str(h.uid), count=4, angle=2 * math.pi, direction='Z')
    build(s)
    v = vol(parts(s)[0])[0]
    s2 = fresh()
    box(s2, (40, 40, 5))
    build(s2)
    s = fresh()
    box(s, (10, 10, 10), loc=(20, 0, 0))
    feat(s, 'MIRROR', pattern_parts=True, merge_mirror=False, mirror_plane='YZ')
    build(s)
    ps = parts(s)
    assert len(ps) == 2, [o.name for o in ps]
    xs = sorted(round((o.matrix_world @ o.data.vertices[0].co).x) for o in ps)
    assert xs[0] < 0 < xs[1], xs


@test
def boolean_and_primitives():
    s = fresh()
    a = box(s, (20, 20, 20))
    c = feat(s, 'PRIMITIVE', prim='CYLINDER', radius=5.0, height=30.0, location=(0, 0, -5), operation='NEW')
    build(s)
    ta, tc = [o for o in parts(s)]
    bo = feat(s, 'BOOLEAN', bool_op='DIFFERENCE')
    bo.bool_targets.add().ob = ta if ta.cadm.part_key == str(a.uid) else tc
    bo.bool_tools.add().ob = tc if ta.cadm.part_key == str(a.uid) else ta
    build(s)
    ps = parts(s)
    assert len(ps) == 1
    v, closed = vol(ps[0])
    assert closed and close(v, 8000 - math.pi * 25 * 20, rel=0.01), v
    for prim in ('BOX', 'CYLINDER', 'TUBE', 'SPHERE', 'CONE'):
        s = fresh()
        feat(s, 'PRIMITIVE', prim=prim, radius=5.0, radius2=2.0, height=10.0, size3=(5, 6, 7))
        build(s)
        v, closed = vol(parts(s)[0])
        assert closed and v > 0, (prim, v)


@test
def coupons():
    for kind in ('FIT', 'PIP'):
        s = fresh()
        f = feat(s, 'COUPON', coupon=kind, cl_min=0.0, cl_max=0.4, cl_step=0.1)
        build(s)
        ps = parts(s)
        assert len(ps) == 2, (kind, [o.name for o in ps])
        for o in ps:
            v, closed = vol(o)
            assert closed and v > 0, (kind, o.name, v)
        assert f.info, kind


@test
def rollback_and_suppress():
    s = fresh()
    box(s, (20, 20, 10))
    f = feat(s, 'FILLET', edge_rule='ALL', radius=1.0)
    build(s)
    v_f = vol(parts(s)[0])[0]
    s.cadm.rollback = 0
    build(s)
    assert close(vol(parts(s)[0])[0], 4000)
    s.cadm.rollback = -1
    f.suppressed = True
    build(s)
    assert close(vol(parts(s)[0])[0], 4000)
    f.suppressed = False
    build(s)
    assert close(vol(parts(s)[0])[0], v_f)


@test
def moved_part_keeps_position():
    s = fresh()
    box(s, (10, 10, 10))
    build(s)
    ob = parts(s)[0]
    ob.location = (50, 0, 0)
    f = s.cadm.features[0]
    f.size3 = (12, 10, 10)
    build(s)
    ob = parts(s)[0]
    assert abs(ob.location.x - 50) < 1e-6, ob.location
    assert close(vol(ob)[0], 1200)


# ----------------------------------------------------------------------------
# fit check
# ----------------------------------------------------------------------------

def shaft_in_plate(hole_r, shaft_r):
    s = fresh()
    box(s, (30, 30, 10))
    feat(s, 'PRIMITIVE', prim='CYLINDER', radius=hole_r, height=12.0, location=(0, 0, -1), operation='REMOVE')
    feat(s, 'PRIMITIVE', prim='CYLINDER', radius=shaft_r, height=20.0, location=(0, 0, -5), operation='NEW')
    build(s)
    ps = parts(s)
    assert len(ps) == 2, [o.name for o in ps]
    return s, ps


@test
def fit_sliding():
    s, (a, b) = shaft_in_plate(4.2, 4.0)
    fits = regen.active_fits(s)
    res, heat, ov = fitcheck.check_pair(s, a, b, bpy.context.evaluated_depsgraph_get(), fits)
    assert res['overlap_volume'] == 0, res
    assert 0.19 < res['gap'] < 0.23, res
    assert res['verdict'] == 'SLIDE', res
    assert res['pip_ok'] is False, res
    assert heat, "no heat map"


@test
def fit_interference():
    s, (a, b) = shaft_in_plate(4.0, 4.4)
    res, heat, ov = fitcheck.check_pair(s, a, b, bpy.context.evaluated_depsgraph_get(), regen.active_fits(s))
    assert res['verdict'] == 'INTERFERE', res
    assert res['overlap_volume'] > 10, res
    assert 0.3 < res['overlap_depth'] < 0.6, res
    assert ov, "no overlap triangles"


@test
def fit_loose_pip_ok():
    s, (a, b) = shaft_in_plate(4.4, 4.0)
    res, _h, _o = fitcheck.check_pair(s, a, b, bpy.context.evaluated_depsgraph_get(), regen.active_fits(s))
    assert res['verdict'] in {'LOOSE', 'GAP'}, res
    assert res['pip_ok'], res


@test
def fit_contact_and_far():
    s = fresh()
    box(s, (20, 20, 10))
    box(s, (10, 10, 5), loc=(0, 0, 10))
    build(s)
    a, b = parts(s)
    res, _h, _o = fitcheck.check_pair(s, a, b, bpy.context.evaluated_depsgraph_get(), regen.active_fits(s))
    assert res['contact'] and res['verdict'] == 'CONTACT', res
    s = fresh()
    box(s, (10, 10, 10))
    box(s, (10, 10, 10), loc=(30, 0, 0))
    build(s)
    a, b = parts(s)
    res, _h, _o = fitcheck.check_pair(s, a, b, bpy.context.evaluated_depsgraph_get(), regen.active_fits(s))
    assert res['verdict'] == 'GAP' and close(res['gap'], 20.0, rel=0.01), res


@test
def fit_operator_and_printer_switch():
    s, (a, b) = shaft_in_plate(4.2, 4.0)
    for o in s.objects:
        o.select_set(o in (a, b))
    bpy.context.view_layer.objects.active = a
    assert bpy.ops.cadm.fit_check() == {'FINISHED'}
    assert len(s.cadm.fit_results) == 1 and s.cadm.fit_results[0].verdict == 'SLIDE'
    # resin printers hold tighter tolerances: the same 0.2 mm gap is a loose fit there
    s.cadm.printer_id = 'FORMLABS'
    bpy.ops.cadm.fit_check()
    assert s.cadm.fit_results[0].verdict == 'LOOSE', s.cadm.fit_results[0].verdict
    bpy.ops.cadm.fit_clear()
    assert len(s.cadm.fit_results) == 0 and not fitcheck.HEAT['items']


@test
def classify_thresholds():
    fits = printers.fits_for('PRUSA_MK4', 'PLA')
    assert printers.classify(-0.2, fits) == 'INTERFERE'
    assert printers.classify(0.0, fits) == 'PRESS'
    assert printers.classify(0.1, fits) == 'SNUG'
    assert printers.classify(0.2, fits) == 'SLIDE'
    assert printers.classify(0.3, fits) == 'LOOSE'
    assert printers.classify(0.8, fits) == 'GAP'
    petg = printers.fits_for('PRUSA_MK4', 'PETG')
    assert petg['slide'] >= fits['slide']


# ----------------------------------------------------------------------------
# operators / export / ui sanity
# ----------------------------------------------------------------------------

@test
def stl_export_in_mm():
    s = fresh()
    box(s, (30, 20, 10))
    build(s)
    path = os.path.join(tempfile.mkdtemp(), "part.stl")
    assert bpy.ops.cadm.export_stl(filepath=path) == {'FINISHED'}
    data = open(path, 'rb').read()
    n = struct.unpack('<I', data[80:84])[0]
    assert len(data) == 84 + 50 * n and n >= 12
    xs, ys, zs = [], [], []
    for i in range(n):
        vals = struct.unpack('<12f', data[84 + 50 * i: 84 + 50 * i + 48])
        for j in range(3):
            xs.append(vals[3 + 3 * j]); ys.append(vals[4 + 3 * j]); zs.append(vals[5 + 3 * j])
    size = (max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs))
    assert all(close(a, b, rel=1e-4) for a, b in zip(size, (30, 20, 10))), size


def read_3mf(path):
    import xml.etree.ElementTree as ET
    import zipfile
    M = '{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}'
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        root = ET.fromstring(z.read("3D/3dmodel.model"))
    objs = {}
    for o in root.iter(M + 'object'):
        vs = [(float(v.get('x')), float(v.get('y')), float(v.get('z'))) for v in o.iter(M + 'vertex')]
        ts = [(int(t.get('v1')), int(t.get('v2')), int(t.get('v3'))) for t in o.iter(M + 'triangle')]
        objs[o.get('id')] = (o.get('name'), vs, ts)
    items = []
    for it in root.iter(M + 'item'):
        tr = [float(t) for t in it.get('transform').split()]
        assert tr[:9] == [1, 0, 0, 0, 1, 0, 0, 0, 1], tr
        name, vs, ts = objs[it.get('objectid')]
        assert all(0 <= i < len(vs) for t in ts for i in t), name
        items.append((name, [(x + tr[9], y + tr[10], z + tr[11]) for x, y, z in vs], ts))
    app = [m.text for m in root.iter(M + 'metadata') if m.get('name') == 'Application']
    return root.get('unit'), names, app, items


def signed_volume(vs, ts):
    v = 0.0
    for a, b, c in ts:
        (x1, y1, z1), (x2, y2, z2), (x3, y3, z3) = vs[a], vs[b], vs[c]
        v += (x1 * (y2 * z3 - y3 * z2) - x2 * (y1 * z3 - y3 * z1) + x3 * (y1 * z2 - y2 * z1)) / 6.0
    return v


def bounds3(vs):
    return [min(v[k] for v in vs) for k in range(3)], [max(v[k] for v in vs) for k in range(3)]


@test
def export_3mf_parts_in_mm():
    s = fresh()
    box(s, (30, 20, 10))
    feat(s, 'PRIMITIVE', prim='CYLINDER', radius=8.0, height=25.0, location=(50, 0, 0), operation='NEW')
    build(s)
    cyl_vol = vol([o for o in parts(s) if o.name == "Part 2"][0])[0]
    path = os.path.join(tempfile.mkdtemp(), "two.3mf")
    assert bpy.ops.cadm.export_3mf(filepath=path) == {'FINISHED'}
    unit, names, app, items = read_3mf(path)
    assert unit == "millimeter" and {"[Content_Types].xml", "_rels/.rels", "3D/3dmodel.model"} <= names
    assert app and app[0].startswith("CAD Mode for Blender"), app
    got = {n: (vs, ts) for n, vs, ts in items}
    assert set(got) == {"Part 1", "Part 2"}, got.keys()
    (lo1, hi1), (lo2, hi2) = bounds3(got["Part 1"][0]), bounds3(got["Part 2"][0])
    size = [hi1[k] - lo1[k] for k in range(3)]
    assert all(close(a, b, rel=1e-4) for a, b in zip(size, (30, 20, 10))), size
    assert close(signed_volume(*got["Part 1"]), 6000, rel=1e-4), signed_volume(*got["Part 1"])
    assert close(signed_volume(*got["Part 2"]), cyl_vol, rel=1e-4), (signed_volume(*got["Part 2"]), cyl_vol)
    assert abs(lo1[2]) < 1e-3 and abs(lo2[2]) < 1e-3, (lo1, lo2)           # on the plate
    gap = ((lo2[0] + hi2[0]) - (lo1[0] + hi1[0])) / 2
    assert close(gap, 50, rel=1e-4), gap                                    # layout kept
    mid = ((min(lo1[0], lo2[0]) + max(hi1[0], hi2[0])) / 2, (min(lo1[1], lo2[1]) + max(hi1[1], hi2[1])) / 2)
    assert abs(mid[0]) < 1e-3 and abs(mid[1]) < 1e-3, mid                   # centred
    # a centimetre scene still exports millimetres
    s = fresh()
    s.unit_settings.scale_length, s.unit_settings.length_unit = 0.01, 'CENTIMETERS'
    box(s, (3, 2, 1))
    build(s)
    assert bpy.ops.cadm.export_3mf(filepath=path) == {'FINISHED'}
    lo, hi = bounds3(read_3mf(path)[3][0][1])
    assert all(close(hi[k] - lo[k], v, rel=1e-4) for k, v in enumerate((30, 20, 10))), (lo, hi)


@test
def export_3mf_spreads_overlaps_and_mirrors():
    from cad_mode import slicer
    s = fresh()
    box(s, (20, 20, 10))
    box(s, (10, 10, 30), loc=(0, 0, 0))
    build(s)
    assert len(parts(s)) == 2
    ob = parts(s)[1]
    ob.scale.x = -1.0                         # mirrored part
    bpy.context.view_layer.update()
    path = os.path.join(tempfile.mkdtemp(), "stack.3mf")
    assert bpy.ops.cadm.export_3mf(filepath=path) == {'FINISHED'}
    items = read_3mf(path)[3]
    for name, vs, ts in items:
        assert signed_volume(vs, ts) > 0, (name, signed_volume(vs, ts))   # normals point out
    (lo1, hi1), (lo2, hi2) = bounds3(items[0][1]), bounds3(items[1][1])
    apart = max(lo2[0] - hi1[0], lo1[0] - hi2[0], lo2[1] - hi1[1], lo1[1] - hi2[1])
    assert apart >= slicer.GAP_MM - 1e-3, (lo1, hi1, lo2, hi2)
    # many parts wrap into rows and stay apart
    boxes = [((0, 0, 0), (60, 40, 10))] * 7
    centres, spread = slicer.plate_layout(boxes)
    assert spread and len({round(c[1], 3) for c in centres}) > 1, centres
    for i in range(7):
        for j in range(i + 1, 7):
            (ax, ay), (bx, by) = centres[i], centres[j]
            assert abs(ax - bx) >= 60 + 4.99 or abs(ay - by) >= 40 + 4.99, (centres[i], centres[j])


@test
def open_in_orca_flow():
    import zipfile
    from cad_mode import ops as cops, slicer
    s = fresh()
    box(s, (30, 20, 10))
    build(s)
    d = tempfile.mkdtemp()
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(d, "bracket.blend"))
    calls = []
    real_cmd, real_launch = cops.orca_command, slicer.launch
    try:
        cops.orca_command = lambda: ["orca-test"]
        slicer.launch = lambda cmd, p: calls.append((cmd, str(p)))
        assert bpy.ops.cadm.open_in_orca() == {'FINISHED'}
        first = os.path.join(d, "bracket.3mf")
        assert calls == [(["orca-test"], first)], calls
        assert slicer.is_ours(first) and s.cadm.last_export == first
        assert bpy.ops.cadm.open_in_orca() == {'FINISHED'}
        assert calls[-1][1] == first, calls                      # our own file is reused
        # an Orca project saved over it is never replaced
        with zipfile.ZipFile(first, "w") as z:
            z.writestr("3D/3dmodel.model", '<model><metadata name="Application">OrcaSlicer-2.5.4</metadata></model>')
        before = open(first, "rb").read()
        assert bpy.ops.cadm.open_in_orca() == {'FINISHED'}
        assert calls[-1][1] == os.path.join(d, "bracket-2.3mf"), calls
        assert open(first, "rb").read() == before
        # Orca missing or failing: the 3MF is still saved
        cops.orca_command = lambda: None
        os.remove(os.path.join(d, "bracket-2.3mf"))
        n = len(calls)
        assert bpy.ops.cadm.open_in_orca() == {'FINISHED'} and len(calls) == n
        assert os.path.exists(os.path.join(d, "bracket-2.3mf"))
        cops.orca_command = lambda: ["orca-test"]

        def boom(cmd, p):
            raise OSError("no such program")
        slicer.launch = boom
        assert bpy.ops.cadm.open_in_orca() == {'FINISHED'}
    finally:
        cops.orca_command, slicer.launch = real_cmd, real_launch
    home = os.path.expanduser("~")
    assert slicer.sandbox_blocks(["flatpak", "run", "x"], "/tmp/x.3mf")
    assert not slicer.sandbox_blocks(["flatpak", "run", "x"], os.path.join(home, "x.3mf"))
    assert not slicer.sandbox_blocks(["/usr/bin/orca-slicer"], "/tmp/x.3mf")
    assert slicer.export_path(d, 'a/b:c').name == "a_b_c.3mf"


@test
def launch_detaches():
    import time
    from cad_mode import slicer
    d = tempfile.mkdtemp()
    out = os.path.join(d, "started.txt")
    script = os.path.join(d, "fake-orca.sh")
    with open(script, "w") as f:
        f.write('#!/bin/sh\necho "$1 LD_PRELOAD=${LD_PRELOAD-unset}" > "%s"\n' % out)
    os.chmod(script, 0o755)
    os.environ["LD_PRELOAD"] = ""
    try:
        slicer.launch([script], os.path.join(d, "a b.3mf")).wait(10)
    finally:
        os.environ.pop("LD_PRELOAD", None)
    for _ in range(50):
        if os.path.exists(out):
            break
        time.sleep(0.1)
    got = open(out).read().strip()
    assert got == os.path.join(d, "a b.3mf") + " LD_PRELOAD=unset", got
    pre, inner = slicer._split_prefix(["flatpak-spawn", "--host", "flatpak", "run", "x"])
    assert pre == ["flatpak-spawn", "--host"] and inner == ["flatpak", "run", "x"]


@test
def find_orca_locations():
    import types
    from pathlib import Path
    from cad_mode import slicer
    d = Path(tempfile.mkdtemp())
    saved = (slicer.shutil.which, slicer._flatpak_installed, slicer._host_prefix, slicer._probe_host, slicer.sys,
             os.environ.get("HOME"), os.environ.get("ProgramFiles"))
    try:
        os.environ["HOME"] = str(d)
        slicer.shutil.which = lambda n: None
        slicer._flatpak_installed = lambda i: False
        slicer._host_prefix = lambda: None
        assert slicer.find_orca() is None
        (d / "Applications").mkdir()
        app = d / "Applications" / "OrcaSlicer_Linux_AppImage_Ubuntu2404_V2.5.4.AppImage"
        app.write_text("")
        assert slicer.find_orca() == [str(app)]
        app.unlink()
        slicer._flatpak_installed = lambda i: i == "com.orcaslicer.OrcaSlicer"
        assert slicer.find_orca() == ["flatpak", "run", "com.orcaslicer.OrcaSlicer"]
        assert "Flatpak" in slicer.describe(slicer.find_orca())
        # Blender inside Steam's runtime or a Flatpak: Orca is looked up on the real system
        slicer._host_prefix = lambda: ["flatpak-spawn", "--host"]
        slicer._probe_host = lambda pre: pre + ["flatpak", "run", "com.orcaslicer.OrcaSlicer"]
        cmd = slicer.find_orca()
        assert cmd == ["flatpak-spawn", "--host", "flatpak", "run", "com.orcaslicer.OrcaSlicer"], cmd
        assert "outside" in slicer.describe(cmd)
        slicer._probe_host = lambda pre: None
        assert slicer.find_orca() is None
        slicer._host_prefix = lambda: None
        exe = d / "custom-orca"
        exe.write_text("")
        assert slicer.find_orca(str(exe)) == [str(exe)]
        assert slicer.find_orca(str(d / "missing")) is None
        slicer.sys = types.SimpleNamespace(platform="win32")
        os.environ["ProgramFiles"] = str(d / "PF")
        win = d / "PF" / "OrcaSlicer" / "orca-slicer.exe"
        win.parent.mkdir(parents=True)
        win.write_text("")
        assert slicer.find_orca() == [str(win)], slicer.find_orca()
        slicer.sys = types.SimpleNamespace(platform="darwin")
        assert slicer.find_orca() is None
    finally:
        (slicer.shutil.which, slicer._flatpak_installed, slicer._host_prefix, slicer._probe_host,
         slicer.sys) = saved[:5]
        for k, v in (("HOME", saved[5]), ("ProgramFiles", saved[6])):
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


@test
def mass_properties():
    s = fresh()
    box(s, (20, 20, 10))
    build(s)
    assert bpy.ops.cadm.mass_props() == {'FINISHED'}
    assert "4000" in s.cadm.mass_report.replace(",", "") or "4.00" in s.cadm.mass_report, s.cadm.mass_report


@test
def icons_exist():
    valid = set(bpy.types.UILayout.bl_rna.functions['label'].parameters['icon'].enum_items.keys())
    bad = set()
    src_dir = os.path.join(ROOT, "cad_mode")
    for name in os.listdir(src_dir):
        if not name.endswith(".py"):
            continue
        for line in open(os.path.join(src_dir, name), encoding="utf-8"):
            if "icon" in line.lower() or "ICON" in line:
                for tok in re.findall(r"icon\s*=\s*\(?['\"]([A-Z0-9_]+)['\"]", line):
                    if tok not in valid:
                        bad.add((name, tok))
                for tok in re.findall(r"else\s+['\"]([A-Z0-9_]{3,})['\"]", line):
                    if tok not in valid:
                        bad.add((name, tok))
    from cad_mode import mode, props
    for ic in list(props.KIND_ICON.values()) + [mode.CAD_ICON] + [v[2] for v in printers.FIT_LABELS.values()]:
        if ic not in valid:
            bad.add(("tables", ic))
    for grp in (props.CADM_Feature,):
        for p in grp.bl_rna.properties:
            if p.type == 'ENUM' and not p.is_enum_flag:
                for it in p.enum_items:
                    if it.icon not in valid:
                        bad.add((p.identifier, it.icon))
    assert not bad, sorted(bad)


@test
def menus_and_panels_registered():
    for cls in ("CADM_MT_mode", "CADM_MT_sketch", "CADM_MT_features", "CADM_MT_fasteners", "CADM_MT_analyze",
                "CADM_PT_features", "CADM_PT_feature", "CADM_PT_parts", "CADM_PT_print", "CADM_PT_fit"):
        assert hasattr(bpy.types, cls), cls
    for op in ("cadm.switch_mode", "cadm.toggle_mode", "cadm.hole", "cadm.pick", "cadm.new_sketch",
               "cadm.sketch_finish", "cadm.fit_check", "cadm.export_stl", "cadm.add_feature"):
        mod, name = op.split(".")
        assert hasattr(getattr(bpy.ops, mod), name), op


@test
def ui_feature_summaries_and_patches():
    from cad_mode import ui, mode
    s = fresh()
    b = box(s, (60, 40, 8))
    h = feat(s, 'HOLE', fastener="M5x8")
    for x in (-10, 10):
        p = h.points.add()
        p.co, p.no = (x, 0, 8), (0, 0, 1)
    fi = feat(s, 'FILLET', edge_rule='ALL', radius=2.0)
    cut = feat(s, 'PRIMITIVE', prim='CYLINDER', radius=4.2, height=12.0, operation='REMOVE')
    build(s)
    got = {f.kind + f.name[-1]: ui.feature_summary(s, f) for f in s.cadm.features}
    assert ui.feature_summary(s, b) == "60×40×8", got
    assert ui.feature_summary(s, h) == "M5x8 ×2", got
    assert ui.feature_summary(s, fi) == "R2", got
    assert ui.feature_summary(s, cut) == "−Ø8.4×12", got
    for kind in [k for k, *_ in __import__('cad_mode.props', fromlist=['x']).FEATURE_KINDS]:
        f = feat(s, kind)
        assert isinstance(ui.feature_summary(s, f), str), kind
    for key in ('header', 'menus', 'tool', 'context'):
        assert key in mode._patch, key


@test
def reregister():
    cad_mode.unregister()
    cad_mode.register()
    s = fresh()
    box(s, (5, 5, 5))
    build(s)
    assert close(vol(parts(s)[0])[0], 125)


def main():
    failed = 0
    for fn in RESULTS:
        try:
            fn()
            print(f"PASS  {fn.__name__}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"FAIL  {fn.__name__}: {e}")
            traceback.print_exc()
    print(f"\n{len(RESULTS) - failed}/{len(RESULTS)} passed")
    sys.stdout.flush()
    os._exit(1 if failed else 0)


main()
