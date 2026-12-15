"""Viewport drawing for CAD Mode: default planes, sketches, the sketch grid,
live previews while drawing / picking, and the fit-check colour map."""

import math

import blf
import bpy
import gpu
from bpy_extras import view3d_utils
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix, Vector
from mathutils.geometry import tessellate_polygon

from . import regions
from . import sketchgeom as sg

_handles = []
_cache = {'sketches': None, 'plane_size': None}
_edges = {}

COL = {
    'region_pick': (0.25, 0.55, 1.00, 0.42),
    'feature_hi': (1.00, 0.72, 0.20, 0.30),
    'region_hover': (1.00, 0.78, 0.30, 0.38),
    'region_line': (0.92, 0.95, 1.00, 0.85),
    'plane': (0.40, 0.60, 0.95, 0.035),
    'plane_edge': (0.45, 0.65, 1.00, 0.38),
    'sketch': (0.30, 0.62, 1.00, 0.95),
    'sketch_fill': (0.30, 0.60, 1.00, 0.10),
    'edit': (0.95, 0.95, 0.95, 1.0),
    'edit_fill': (0.35, 0.65, 1.00, 0.16),
    'construction': (0.62, 0.62, 0.62, 0.75),
    'select': (1.00, 0.58, 0.10, 1.0),
    'hover': (1.00, 0.85, 0.40, 1.0),
    'preview': (1.00, 0.58, 0.10, 1.0),
    'grid': (1.0, 1.0, 1.0, 0.05),
    'grid_major': (1.0, 1.0, 1.0, 0.12),
    'axis_x': (0.95, 0.30, 0.30, 0.65),
    'axis_y': (0.45, 0.85, 0.30, 0.65),
    'axis_z': (0.30, 0.50, 0.95, 0.65),
    'handle': (1.0, 1.0, 1.0, 1.0),
    'pick_hover': (1.00, 0.85, 0.20, 1.0),
    'pick_done': (1.00, 0.50, 0.05, 1.0),
    'hole': (0.15, 0.85, 1.00, 1.0),
}
SNAP_COL = {
    'GRID': (0.75, 0.75, 0.75, 1.0), 'POINT': (1.0, 0.35, 0.35, 1.0), 'END': (1.0, 0.35, 0.35, 1.0),
    'CENTER': (0.35, 1.0, 0.45, 1.0), 'MID': (0.35, 1.0, 0.45, 1.0), 'H': (0.45, 0.8, 1.0, 1.0),
    'V': (0.45, 0.8, 1.0, 1.0), 'ORIGIN': (1.0, 0.9, 0.3, 1.0), 'CENTER_X': (0.35, 1.0, 0.45, 1.0),
    'CENTER_Y': (0.35, 1.0, 0.45, 1.0),
}


# ----------------------------------------------------------------------------
# public
# ----------------------------------------------------------------------------

def invalidate():
    _cache['sketches'] = None
    _cache['plane_size'] = None
    _cache['feat'] = None
    _edges.clear()


def tag_redraw():
    try:
        wm = bpy.context.window_manager
    except AttributeError:
        return
    if wm is None:
        return
    for win in wm.windows:
        scr = win.screen
        if scr is None:
            continue
        for area in scr.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


# ----------------------------------------------------------------------------
# drawing helpers
# ----------------------------------------------------------------------------

def _sh(name):
    return gpu.shader.from_builtin(name)


def _lines(coords, color, width=1.5, strip=False):
    if len(coords) < 2:
        return
    sh = _sh('POLYLINE_UNIFORM_COLOR')
    b = batch_for_shader(sh, 'LINE_STRIP' if strip else 'LINES', {"pos": coords})
    sh.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
    sh.uniform_float("lineWidth", width)
    sh.uniform_float("color", color)
    b.draw(sh)


def _tris(coords, color, indices=None):
    if len(coords) < 3:
        return
    sh = _sh('UNIFORM_COLOR')
    b = batch_for_shader(sh, 'TRIS', {"pos": coords}, indices=indices)
    sh.uniform_float("color", color)
    b.draw(sh)


def _points(coords, color, size=7.0):
    if not coords:
        return
    sh = _sh('POINT_UNIFORM_COLOR')
    gpu.state.point_size_set(size)
    b = batch_for_shader(sh, 'POINTS', {"pos": coords})
    sh.uniform_float("color", color)
    b.draw(sh)


def _segments_of(poly, closed):
    out = []
    n = len(poly)
    if n < 2:
        return out
    for i in range(n - 1):
        out += [poly[i], poly[i + 1]]
    if closed and n > 2:
        out += [poly[-1], poly[0]]
    return out


def _fill(loop_pts, holes=()):
    """Triangles of a 2D polygon with holes, as 3D coords on z=0."""
    try:
        polys = [[Vector((x, y, 0.0)) for x, y in loop_pts]] + [[Vector((x, y, 0.0)) for x, y in h] for h in holes]
        tris = tessellate_polygon(polys)
    except Exception:
        return []
    flat = [p for poly in polys for p in poly]
    return [tuple(flat[i]) for t in tris for i in t]


def _circle(center, normal, r, n=48):
    z = Vector(normal).normalized()
    x = Vector((1, 0, 0)) if abs(z.x) < 0.9 else Vector((0, 1, 0))
    x = (x - z * x.dot(z)).normalized()
    y = z.cross(x)
    pts = [center + (x * math.cos(2 * math.pi * i / n) + y * math.sin(2 * math.pi * i / n)) * r for i in range(n)]
    return _segments_of(pts, True)


# ----------------------------------------------------------------------------
# cached sketch geometry (in each sketch's feature space)
# ----------------------------------------------------------------------------

def _sketch_geo(scene, f):
    """Lines / construction / points / fill of a sketch in its feature space."""
    F = sg.plane_frame(f)
    lines, cons, pts = [], [], []
    for e in f.entities:
        poly, closed = sg.entity_points(scene, e)
        if e.kind == 'POINT':
            pts += [tuple(F @ Vector((p[0], p[1], 0.0))) for p in poly]
            continue
        seg = [tuple(F @ Vector((p[0], p[1], 0.0))) for p in _segments_of(poly, closed)]
        (cons if e.construction else lines).extend(seg)
        if e.kind in {'CIRCLE', 'ARC'}:
            pts.append(tuple(F @ Vector((e.p1[0], e.p1[1], 0.0))))
    fill = []
    try:
        arr = regions.get(scene, f)
        for fc in arr.faces:
            for tri in arr.face_tris(fc):
                fill += [tuple(F @ Vector((x, y, 0.0))) for x, y in tri]
    except Exception:
        import traceback
        traceback.print_exc()
        fill = []
    return dict(lines=lines, cons=cons, pts=pts, fill=fill)


def sketch_lines(scene, f):
    """Segment end points of a sketch's (non-construction) curves, in feature space."""
    F = sg.plane_frame(f)
    out = []
    for e in f.entities:
        if e.construction or e.kind == 'POINT':
            continue
        poly, closed = sg.entity_points(scene, e)
        out += [tuple(F @ Vector((p[0], p[1], 0.0))) for p in _segments_of(poly, closed)]
    return out


def _sketches(scene):
    if _cache['sketches'] is None:
        sc = scene.cadm
        out = []
        for i, f in enumerate(sc.features):
            if sc.rollback >= 0 and i > sc.rollback:
                break
            if f.kind != 'SKETCH' or f.suppressed or not f.show_sketch or f.uid == sc.sketch_uid:
                continue
            geo = _sketch_geo(scene, f)
            geo['space'] = f.space_ob.name if f.space_ob is not None else None
            geo['n'] = tuple(sg.plane_frame(f).col[2][:3])
            out.append(geo)
        _cache['sketches'] = out
    return _cache['sketches']


def _space(name):
    if name is None:
        return Matrix.Identity(4)
    ob = bpy.data.objects.get(name)
    return ob.matrix_world.copy() if ob is not None else Matrix.Identity(4)


def _plane_size(scene):
    if _cache['plane_size'] is None:
        from . import regen, units
        size = 20.0 / units.mm_per_unit(scene)
        for ob in regen.part_objects(scene):
            if ob.cadm.hardware:
                continue
            for c in ob.bound_box:
                w = ob.matrix_world @ Vector(c)
                size = max(size, abs(w.x) * 1.15, abs(w.y) * 1.15, abs(w.z) * 1.15)
        _cache['plane_size'] = size
    return _cache['plane_size']


PLANES = {
    'TOP': ("Top", Vector((1, 0, 0)), Vector((0, 1, 0))),
    'FRONT': ("Front", Vector((1, 0, 0)), Vector((0, 0, 1))),
    'RIGHT': ("Right", Vector((0, 1, 0)), Vector((0, 0, 1))),
}


def _plane_quad(key, s):
    _, u, v = PLANES[key]
    return [u * -s + v * -s, u * s + v * -s, u * s + v * s, u * -s + v * s]


def _feature_edges(ob):
    """Crisp CAD edges: only edges sharper than the smoothing angle (not every facet)."""
    me = ob.data
    key = (me.as_pointer(), len(me.vertices), len(me.edges))
    hit = _edges.get(ob.name)
    if hit is not None and hit[0] == key:
        return hit[1]
    coords = []
    attr = me.attributes.get("sharp_edge")
    if attr is not None and attr.domain == 'EDGE' and len(me.edges):
        flags = [False] * len(me.edges)
        attr.data.foreach_get("value", flags)
        bb = [Vector(c) for c in ob.bound_box]
        off = max((bb[6] - bb[0]).length * 0.0006, 1e-4)
        vn = me.vertex_normals
        for e, sharp in zip(me.edges, flags):
            if sharp:
                a, b = e.vertices
                coords.append(tuple(me.vertices[a].co + vn[a].vector * off))
                coords.append(tuple(me.vertices[b].co + vn[b].vector * off))
    batch = batch_for_shader(_sh('POLYLINE_UNIFORM_COLOR'), 'LINES', {"pos": coords}) if coords else None
    _edges[ob.name] = (key, batch)
    return batch


def _feature_faces(scene, uid):
    """[(object name, triangle coords)] of the faces a feature made (cached)."""
    c = _cache.get('feat')
    if c is not None and c[0] == uid:
        return c[1]
    from . import regen
    out = []
    for ob in regen.part_objects(scene, include_hidden=False):
        me = ob.data
        at = me.attributes.get(regen.FEAT_ATTR)
        if at is None or at.domain != 'FACE' or not len(me.polygons):
            continue
        vals = [0] * len(me.polygons)
        at.data.foreach_get("value", vals)
        if uid not in vals:
            continue
        me.calc_loop_triangles()
        bb = [Vector(v) for v in ob.bound_box]
        nudge = max((bb[6] - bb[0]).length * 2e-4, 1e-6)
        vs = me.vertices
        co = []
        for lt in me.loop_triangles:
            if vals[lt.polygon_index] == uid:
                n = lt.normal * nudge
                co += [tuple(vs[i].co + n) for i in lt.vertices]
        if co:
            out.append((ob.name, co))
    _cache['feat'] = (uid, out)
    return out


def _draw_feature(context, sc):
    """Tint the faces of the selected feature, like the feature list highlight in Onshape."""
    from .ops_pick import PICK
    if sc.sketch_uid or PICK['running'] or not (0 <= sc.active_index < len(sc.features)):
        return
    if sc.show_heatmap and len(sc.fit_results):
        return
    f = sc.features[sc.active_index]
    if f.kind == 'SKETCH' or f.suppressed or f.error or (sc.rollback >= 0 and sc.active_index > sc.rollback):
        return
    items = _feature_faces(context.scene, f.uid)
    if not items:
        return
    pull = _toward_eye(context.region_data)
    gpu.state.depth_test_set('LESS_EQUAL')
    for name, co in items:
        ob = bpy.data.objects.get(name)
        if ob is None or not ob.visible_get():
            continue
        with gpu.matrix.push_pop():
            gpu.matrix.multiply_matrix(pull @ ob.matrix_world)
            _tris(co, COL['feature_hi'])
    gpu.state.depth_test_set('NONE')


def _toward_eye(rv3d, frac=1e-3):
    """A world-space matrix that moves geometry a little toward the viewer without moving
    it on screen, so a tint drawn on top of a surface wins the depth test at any zoom."""
    if rv3d is None:
        return Matrix.Identity(4)
    inv = rv3d.view_matrix.inverted()
    if rv3d.is_perspective:
        eye = inv.translation
        return Matrix.Translation(eye) @ Matrix.Scale(1.0 - frac, 4) @ Matrix.Translation(-eye)
    toward = inv.col[2].xyz.normalized()
    return Matrix.Translation(toward * rv3d.view_distance * 2.0 * frac)


def _draw_edges(context, xray):
    from . import prefs, regen
    if not prefs.pref('cad_edges', True):
        return
    sh = _sh('POLYLINE_UNIFORM_COLOR')
    gpu.state.depth_test_set('NONE' if xray else 'LESS_EQUAL')
    vp = gpu.state.viewport_get()[2:]
    for ob in regen.part_objects(context.scene):
        if not ob.visible_get():
            continue
        b = _feature_edges(ob)
        if b is None:
            continue
        with gpu.matrix.push_pop():
            gpu.matrix.multiply_matrix(ob.matrix_world)
            sh.uniform_float("viewportSize", vp)
            sh.uniform_float("lineWidth", 1.4)
            sh.uniform_float("color", (0.04, 0.04, 0.05, 0.9 if not xray else 0.6))
            b.draw(sh)


# ----------------------------------------------------------------------------
# POST_VIEW
# ----------------------------------------------------------------------------

def _active(context):
    sc = getattr(context.scene, "cadm", None)
    return sc is not None and sc.mode_active


def draw_view():
    context = bpy.context
    if not _active(context):
        return
    try:
        _draw_view(context)
    except Exception:  # never break the viewport
        import traceback
        traceback.print_exc()
    finally:
        gpu.state.blend_set('NONE')
        gpu.state.depth_test_set('NONE')
        gpu.state.depth_mask_set(False)
        gpu.state.point_size_set(1.0)


def _draw_view(context):
    from . import fitcheck
    from .ops_pick import PICK
    from .ops_sketch import LIVE, entity_handles
    scene = context.scene
    sc = scene.cadm
    rv3d = context.region_data
    editing = None
    if sc.sketch_uid:
        for f in sc.features:
            if f.uid == sc.sketch_uid and f.kind == 'SKETCH':
                editing = f
                break
    gpu.state.blend_set('ALPHA')
    gpu.state.depth_mask_set(False)
    view_dist = rv3d.view_distance if rv3d is not None else 10.0
    nudge = view_dist * 0.0006
    sp = context.space_data
    xray = bool(sp and getattr(sp, "shading", None) and sp.shading.show_xray)
    _draw_edges(context, xray)
    _draw_feature(context, sc)

    # --- default planes + origin ------------------------------------------------
    if sc.show_planes and editing is None:
        s = _plane_size(scene)
        gpu.state.depth_test_set('LESS_EQUAL')
        for key in PLANES:
            q = [tuple(p) for p in _plane_quad(key, s)]
            _tris([q[0], q[1], q[2], q[0], q[2], q[3]], COL['plane'])
            _lines(_segments_of(q, True), COL['plane_edge'], 1.2)
    gpu.state.depth_test_set('NONE')
    a = view_dist * 0.04
    _lines([(0, 0, 0), (a, 0, 0)], COL['axis_x'], 2.0)
    _lines([(0, 0, 0), (0, a, 0)], COL['axis_y'], 2.0)
    _lines([(0, 0, 0), (0, 0, a)], COL['axis_z'], 2.0)
    _points([(0, 0, 0)], (1.0, 1.0, 1.0, 0.9), 6.0)

    # --- other sketches ----------------------------------------------------------
    if sc.show_sketches:
        gpu.state.depth_test_set('LESS_EQUAL')
        for geo in _sketches(scene):
            M = _space(geo['space'])
            n = (M.to_3x3() @ Vector(geo['n'])).normalized() * nudge
            with gpu.matrix.push_pop():
                gpu.matrix.multiply_matrix(Matrix.Translation(n) @ M)
                _tris(geo['fill'], COL['sketch_fill'])
                _lines(geo['lines'], COL['sketch'], 2.0)
                _lines(geo['cons'], COL['construction'], 1.0)
                _points(geo['pts'], COL['sketch'], 5.0)

    # --- the sketch being edited ---------------------------------------------------
    if editing is not None:
        Mw = sg.sketch_world(editing)
        _draw_grid(context, sc, Mw, view_dist)
        gpu.state.depth_test_set('NONE')
        geo = _sketch_geo(scene, editing)
        S = sg.space_matrix(editing)
        with gpu.matrix.push_pop():
            gpu.matrix.multiply_matrix(S)
            _tris(geo['fill'], COL['edit_fill'])
            _lines(geo['lines'], COL['edit'], 2.2)
            _lines(geo['cons'], COL['construction'], 1.2)
            _points(geo['pts'], COL['edit'], 6.0)
            F = sg.plane_frame(editing)
            # selected / hovered entities on top
            for i, e in enumerate(editing.entities):
                if not (e.select or i == LIVE['hover']):
                    continue
                poly, closed = sg.entity_points(scene, e)
                col = COL['select'] if e.select else COL['hover']
                seg = [tuple(F @ Vector((p[0], p[1], 0.0))) for p in _segments_of(poly, closed)]
                if e.kind == 'POINT':
                    _points([tuple(F @ Vector((poly[0][0], poly[0][1], 0.0)))], col, 9.0)
                else:
                    _lines(seg, col, 3.0)
                if e.select:
                    _points([tuple(F @ Vector((h.x, h.y, 0.0))) for h, _id in entity_handles(e)], COL['handle'], 7.0)
        # live preview + snap marker
        for poly in LIVE['preview']:
            if len(poly) == 1:
                _points([tuple(Mw @ Vector((poly[0][0], poly[0][1], 0.0)))], COL['preview'], 7.0)
            else:
                _lines([tuple(Mw @ Vector((p[0], p[1], 0.0))) for p in poly], COL['preview'], 2.2, strip=True)
        if LIVE['snap'] is not None:
            p, kind = LIVE['snap']
            _points([tuple(Mw @ Vector((p[0], p[1], 0.0)))], SNAP_COL.get(kind, (1, 1, 1, 1)), 9.0)

    # --- picking -------------------------------------------------------------------
    if PICK['running']:
        gpu.state.depth_test_set('NONE')
        if PICK['mode'] == 'REGION':
            # regions show through the preview solid so you can always click them
            if PICK['regions']:
                _tris(PICK['regions'], COL['region_pick'])
            if PICK['sketch_lines']:
                _lines(PICK['sketch_lines'], COL['region_line'], 1.6)
        for seg in (PICK['picked'] or []):
            _lines([tuple(seg[0]), tuple(seg[1])], COL['pick_done'], 4.0)
        for p, n in (PICK['points'] or []):
            _lines(_circle(p, n, view_dist * 0.008), COL['pick_done'], 2.5)
            _points([tuple(p)], COL['pick_done'], 6.0)
        h = PICK['hover']
        if h:
            if h['kind'] == 'HOLE':
                p, n = h['p'], h['n']
                _lines(_circle(p, n, h['r']), COL['hole'], 2.0)
                if h.get('r2') and abs(h['r2'] - h['r']) > 1e-9:
                    _lines(_circle(p, n, h['r2']), COL['hole'], 1.5)
                _lines([tuple(p), tuple(p - n * h['r'] * 2.5)], COL['hole'], 1.5)
                _points([tuple(p)], SNAP_COL.get(h.get('snap'), COL['hole']), 8.0)
            elif h['kind'] == 'REGION':
                _tris(h['tris'], COL['region_hover'])
            elif h['kind'] == 'EDGES':
                for a_, b_ in h['segs']:
                    _lines([tuple(a_), tuple(b_)], COL['pick_hover'], 4.0)
            elif h['kind'] == 'FACE':
                pts = h['pts']
                if len(pts) >= 3:
                    gpu.state.depth_test_set('LESS_EQUAL')
                    tri = []
                    for i in range(1, len(pts) - 1):
                        tri += [tuple(pts[0]), tuple(pts[i]), tuple(pts[i + 1])]
                    _tris(tri, (1.0, 0.8, 0.2, 0.35))
                    gpu.state.depth_test_set('NONE')
                    _lines(_segments_of([tuple(p) for p in pts], True), COL['pick_hover'], 2.5)

    # --- fit check colour map ----------------------------------------------------------
    if sc.show_heatmap and (fitcheck.HEAT['items'] or fitcheck.HEAT['overlap']):
        gpu.state.depth_test_set('NONE' if xray else 'LESS_EQUAL')
        sh = _sh('SMOOTH_COLOR')
        for it in fitcheck.HEAT['items']:
            ob = bpy.data.objects.get(it['ob'])
            if ob is None or not ob.visible_get() or not _same(ob.matrix_world, it['matrix']) \
                    or len(ob.data.vertices) != it['nverts']:
                continue
            with gpu.matrix.push_pop():
                gpu.matrix.multiply_matrix(ob.matrix_world)
                b = it.get('batch')
                if b is None:
                    b = it['batch'] = batch_for_shader(sh, 'TRIS', {"pos": it['cos'], "color": it['cols']},
                                                       indices=it['idx'])
                b.draw(sh)
        gpu.state.depth_test_set('NONE')
        for ov in fitcheck.HEAT['overlap']:
            obs = [bpy.data.objects.get(n) for n in ov['obs']]
            if any(o is None for o in obs) or not all(_same(o.matrix_world, m) for o, m in zip(obs, ov['matrices'])):
                continue
            _tris(ov['cos'], (1.0, 0.1, 0.1, 0.45))


def _same(a, b, eps=1e-6):
    return all(abs(a[i][j] - b[i][j]) < eps for i in range(4) for j in range(4))


def _draw_grid(context, sc, Mw, view_dist):
    """Grid on the sketch plane (snap step, major line every 10)."""
    step = max(sc.snap_step, 1e-6)
    extent = max(view_dist * 1.5, step * 10)
    while extent / step > 120:
        step *= 10.0
    n = int(extent / step) + 1
    minor, major = [], []
    for i in range(-n, n + 1):
        t = i * step
        tgt = major if i % 10 == 0 else minor
        tgt += [tuple(Mw @ Vector((t, -n * step, 0))), tuple(Mw @ Vector((t, n * step, 0)))]
        tgt += [tuple(Mw @ Vector((-n * step, t, 0))), tuple(Mw @ Vector((n * step, t, 0)))]
    gpu.state.depth_test_set('LESS_EQUAL')
    _lines(minor, COL['grid'], 1.0)
    _lines(major, COL['grid_major'], 1.0)
    _lines([tuple(Mw @ Vector((-n * step, 0, 0))), tuple(Mw @ Vector((n * step, 0, 0)))], COL['axis_x'], 1.5)
    _lines([tuple(Mw @ Vector((0, -n * step, 0))), tuple(Mw @ Vector((0, n * step, 0)))], COL['axis_y'], 1.5)


# ----------------------------------------------------------------------------
# POST_PIXEL (text)
# ----------------------------------------------------------------------------

def _text(x, y, s, size=12, color=(1, 1, 1, 0.95), shadow=True):
    fid = 0
    scale = bpy.context.preferences.system.ui_scale
    blf.size(fid, size * scale)
    blf.color(fid, *color)
    if shadow:
        blf.enable(fid, blf.SHADOW)
        blf.shadow(fid, 3, 0.0, 0.0, 0.0, 0.85)
        blf.shadow_offset(fid, 1, -1)
    lines = s.split("\n")
    for i, line in enumerate(lines):
        blf.position(fid, x, y - i * size * scale * 1.35, 0)
        blf.draw(fid, line)
    if shadow:
        blf.disable(fid, blf.SHADOW)


def _rrect(x, y, w, h, r, color):
    """Filled rounded rectangle in region pixels (x, y = bottom-left)."""
    r = max(0.0, min(r, w / 2.0, h / 2.0))
    pts = []
    for cx, cy, a0 in ((x + w - r, y + r, -90), (x + w - r, y + h - r, 0), (x + r, y + h - r, 90),
                       (x + r, y + r, 180)):
        for i in range(7):
            a = math.radians(a0 + 15 * i)
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    c = (x + w / 2.0, y + h / 2.0)
    tris = []
    for i in range(len(pts)):
        tris += [c, pts[i], pts[(i + 1) % len(pts)]]
    sh = _sh('UNIFORM_COLOR')
    sh.bind()
    sh.uniform_float("color", color)
    batch_for_shader(sh, 'TRIS', {"pos": tris}).draw(sh)


def _measure(text, size):
    scale = bpy.context.preferences.system.ui_scale
    blf.size(0, size * scale)
    lines = text.split("\n")
    w = max(blf.dimensions(0, ln)[0] for ln in lines)
    return w, size * scale * 1.35 * len(lines), size * scale


def _pill(x, y, text, size=12, fg=(1, 1, 1, 0.95), bg=(0.08, 0.08, 0.09, 0.82), center=False):
    """Text on a dark rounded backing; (x, y) = bottom-left (or bottom-centre)."""
    scale = bpy.context.preferences.system.ui_scale
    w, h, line_h = _measure(text, size)
    pad = 7 * scale
    if center:
        x -= w / 2.0
    _rrect(x - pad, y - pad * 0.8, w + 2 * pad, h + pad * 0.9, 6 * scale, bg)
    _text(x, y + h - line_h, text, size, fg, shadow=False)
    return w + 2 * pad, h + pad * 1.7


def _insets(context, region):
    """Width covered by overlapping sidebars on the left / right of the viewport."""
    left = right = 0
    area = context.area
    if area is None:
        return left, right
    for r in area.regions:
        if r.type not in {'UI', 'TOOLS'} or r.width <= 1:
            continue
        if r.alignment == 'LEFT' and r.x <= region.x + 2:
            left = max(left, r.width)
        elif r.alignment == 'RIGHT' and r.x + r.width >= region.x + region.width - 2:
            right = max(right, r.width)
    return left, right


def _fit_ranges(fits):
    p, sn, sl, lo = fits['press'], fits['snug'], fits['slide'], fits['loose']
    b = [p - 0.05, (p + sn) / 2.0, (sn + sl) / 2.0, (sl + lo) / 2.0, lo + (lo - sl)]
    f = lambda v: f"{v:.2f}"  # noqa: E731
    return [('INTERFERE', f"< {f(b[0])}"), ('PRESS', f"{f(b[0])} – {f(b[1])}"), ('SNUG', f"{f(b[1])} – {f(b[2])}"),
            ('SLIDE', f"{f(b[2])} – {f(b[3])}"), ('LOOSE', f"{f(b[3])} – {f(b[4])}"), ('GAP', f"> {f(b[4])}"),
            ('CONTACT', "faces touching")]


def _draw_legend(context, region, sc, x0):
    from . import printers, regen
    fits = regen.active_fits(context.scene)
    scale = context.preferences.system.ui_scale
    rows = _fit_ranges(fits)
    results = list(sc.fit_results)
    title = f"Fit check  ·  {fits['name'].split(' (')[0]}  ·  {fits['material']}"
    size = 11
    lh = size * scale * 1.55
    chip = 10 * scale
    col_w = 0
    blf.size(0, size * scale)
    for key, rng in rows:
        col_w = max(col_w, blf.dimensions(0, printers.FIT_LABELS[key][0])[0])
    res_lines = []
    for r in results[:6]:
        lab = printers.FIT_LABELS.get(r.verdict, ("?",))[0]
        gap = f"  {r.gap:.3f} mm" if r.gap >= 0 and r.verdict != 'INTERFERE' else (
            f"  overlap {r.overlap_depth:.2f} mm" if r.verdict == 'INTERFERE' else "")
        res_lines.append((r.verdict, f"{r.a} ↔ {r.b}:  {lab}{gap}"))
    w = max([blf.dimensions(0, title)[0]] + [chip + 8 * scale + col_w + 14 * scale + blf.dimensions(0, rng)[0]
                                                for _k, rng in rows]
            + [chip + 8 * scale + blf.dimensions(0, t)[0] for _k, t in res_lines])
    n = 1 + len(rows) + (len(res_lines) + 1 if res_lines else 0)
    pad = 10 * scale
    h = n * lh + pad
    y0 = 14 * scale
    _rrect(x0, y0, w + 2 * pad, h + pad, 7 * scale, (0.08, 0.08, 0.09, 0.85))
    y = y0 + h + pad - pad - lh * 0.8
    _text(x0 + pad, y, title, size, (1.0, 1.0, 1.0, 0.95), shadow=False)
    y -= lh
    for key, rng in rows:
        c = printers.FIT_LABELS[key][3]
        _rrect(x0 + pad, y - 1 * scale, chip, chip, 2 * scale, (c[0], c[1], c[2], 1.0))
        _text(x0 + pad + chip + 8 * scale, y, printers.FIT_LABELS[key][0], size, (0.9, 0.9, 0.9, 0.95), shadow=False)
        _text(x0 + pad + chip + 8 * scale + col_w + 14 * scale, y, rng, size, (0.65, 0.65, 0.68, 0.95),
              shadow=False)
        y -= lh
    if res_lines:
        y -= lh * 0.25
        for key, t in res_lines:
            c = printers.FIT_LABELS.get(key, (0, 0, 0, (1, 1, 1)))[3]
            _rrect(x0 + pad, y - 1 * scale, chip, chip, chip / 2, (c[0], c[1], c[2], 1.0))
            _text(x0 + pad + chip + 8 * scale, y, t, size, (1.0, 1.0, 1.0, 0.95), shadow=False)
            y -= lh


def draw_px():
    context = bpy.context
    if not _active(context):
        return
    try:
        gpu.state.blend_set('ALPHA')
        _draw_px(context)
    except Exception:
        import traceback
        traceback.print_exc()
    finally:
        gpu.state.blend_set('NONE')


TOOL_HINT = {
    'SELECT': "drag points to edit · X delete · Q construction",
    'LINE': "click points · right-click ends the chain",
    'RECT': "two corners · type W Tab H",
    'CRECT': "centre then corner · type W Tab H",
    'CIRCLE': "centre then edge · type a diameter",
    'ARC': "centre, start, end",
    'SLOT': "two centres then width",
    'POLYGON': "centre then corner",
    'POINT': "click to place points (hole positions)",
}


def _draw_px(context):
    from .ops_pick import PICK
    from .ops_sketch import LIVE
    scene = context.scene
    sc = scene.cadm
    region = context.region
    rv3d = context.region_data
    if region is None or rv3d is None:
        return
    scale = context.preferences.system.ui_scale
    left, right = _insets(context, region)
    if sc.show_planes and not sc.sketch_uid:
        s = _plane_size(scene)
        for key, (label, u, v) in PLANES.items():
            p = view3d_utils.location_3d_to_region_2d(region, rv3d, u * -s + v * s)
            if p is not None and left < p.x < region.width - right:
                _text(p.x + 4, p.y - 14, label, 10, (0.6, 0.75, 1.0, 0.75))
    # label next to the mouse
    mouse_label = None
    if LIVE['running'] and LIVE['label'] and LIVE['region'] == region.as_pointer() and LIVE['mouse'] is not None:
        mouse_label = (LIVE['mouse'], LIVE['label'])
    if PICK['running'] and PICK['label'] and PICK['mouse'] and PICK['mouse'][0] == region.as_pointer():
        mouse_label = (PICK['mouse'][1], PICK['label'])
    if mouse_label:
        m, text = mouse_label
        _pill(m.x + 20 * scale, m.y - 30 * scale, text, 11)
    # hint bar while sketching / picking (bottom centre of the free viewport)
    banner = None
    if sc.sketch_uid:
        f = next((f for f in sc.features if f.uid == sc.sketch_uid), None)
        if f is not None:
            tool = sc.bl_rna.properties['sketch_tool'].enum_items[sc.sketch_tool].name
            banner = (f"{f.name}  ·  {tool}:  {TOOL_HINT.get(sc.sketch_tool, '')}\n"
                      "Enter  finish sketch    Esc  cancel shape    L R C A O G P S  tools    Ctrl  no snap")
    elif PICK['running']:
        banner = {
            'HOLE': "Click faces to place holes  ·  click a hole again to remove\n"
                    "Enter  done    Backspace  undo last    Ctrl  no grid snap    Shift  fine grid",
            'EDGE': "Click edges to fillet  ·  click again to remove\nEnter  done",
            'FACE': "Click the faces to open  ·  click again to remove\nEnter  done",
            'SKETCH_FACE': "Click a plane or a flat face of a part to sketch on it\nEsc  cancel",
            'REGION': ("Click sketch regions to {v}  ·  click again to remove\n"
                       "Type {w} + Enter    {f}N A R I  new / add / remove / intersect    "
                       "Enter  ✓ done    Esc  ✗ cancel").format(
                v="revolve" if PICK['kind'] == 'REVOLVE' else "extrude",
                w="an angle" if PICK['kind'] == 'REVOLVE' else "a depth",
                f="" if PICK['kind'] == 'REVOLVE' else "F  flip    T  through all    "),
        }.get(PICK['mode'])
    if banner:
        cx = left + (region.width - left - right) / 2.0
        _pill(cx, 18 * scale, banner, 11, fg=(1.0, 0.88, 0.6, 1.0), center=True)
    # fit legend
    if sc.show_heatmap and len(sc.fit_results) and not banner:
        _draw_legend(context, region, sc, left + 12 * scale)


def register():
    _handles.append(bpy.types.SpaceView3D.draw_handler_add(draw_view, (), 'WINDOW', 'POST_VIEW'))
    _handles.append(bpy.types.SpaceView3D.draw_handler_add(draw_px, (), 'WINDOW', 'POST_PIXEL'))


def unregister():
    while _handles:
        h = _handles.pop()
        try:
            bpy.types.SpaceView3D.draw_handler_remove(h, 'WINDOW')
        except (ValueError, RuntimeError):
            pass
    invalidate()
