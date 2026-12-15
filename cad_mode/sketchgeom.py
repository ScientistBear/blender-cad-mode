"""Sketch geometry: plane frames, entity tessellation, loop detection."""

import math

from mathutils import Matrix, Vector

from . import geom, resolution


def plane_frame(f):
    """Sketch frame in its feature space (columns: x, y, normal, origin)."""
    if f.plane == 'TOP':
        o, x, n = Vector((0, 0, 0)), Vector((1, 0, 0)), Vector((0, 0, 1))
    elif f.plane == 'FRONT':
        o, x, n = Vector((0, 0, 0)), Vector((1, 0, 0)), Vector((0, -1, 0))
    elif f.plane == 'RIGHT':
        o, x, n = Vector((0, 0, 0)), Vector((0, 1, 0)), Vector((1, 0, 0))
    else:
        o, x, n = Vector(f.origin), Vector(f.xdir), Vector(f.normal)
    n = n.normalized() if n.length > 1e-9 else Vector((0, 0, 1))
    x = (x - n * x.dot(n))
    if x.length < 1e-9:
        x = Vector((1, 0, 0)) if abs(n.x) < 0.9 else Vector((0, 1, 0))
        x = x - n * x.dot(n)
    x.normalize()
    y = n.cross(x)
    o = o + n * f.plane_offset
    m = Matrix.Identity(4)
    m.col[0][:3] = x
    m.col[1][:3] = y
    m.col[2][:3] = n
    m.col[3][:3] = o
    return m


def space_matrix(f):
    ob = f.space_ob
    return ob.matrix_world.copy() if ob is not None else Matrix.Identity(4)


def sketch_world(f):
    return space_matrix(f) @ plane_frame(f)


def arc_points(c, r, a0, sweep, n, include_end=True):
    cnt = n + 1 if include_end else n
    return [(c[0] + r * math.cos(a0 + sweep * i / n), c[1] + r * math.sin(a0 + sweep * i / n)) for i in range(cnt)]


def arc_params(e):
    c = Vector(e.p1)
    s = Vector(e.p2) - c
    t = Vector(e.p3) - c
    r = s.length
    a0 = math.atan2(s.y, s.x)
    a1 = math.atan2(t.y, t.x)
    sweep = (a1 - a0) % (2 * math.pi)
    if sweep < 1e-9:
        sweep = 2 * math.pi
    return c, r, a0, sweep


def entity_points(scene, e, for_hole=False):
    """Polyline of an entity in sketch 2D. Returns (points, closed)."""
    k = e.kind
    if k == 'LINE':
        return [tuple(e.p1), tuple(e.p2)], False
    if k == 'POINT':
        return [tuple(e.p1)], False
    if k == 'CIRCLE':
        r = e.radius
        n = resolution.segments(scene, r)
        rr = resolution.circumscribe(r, n) if for_hole else r
        return arc_points(e.p1, rr, e.angle, 2 * math.pi, n, include_end=False), True
    if k == 'ARC':
        c, r, a0, sweep = arc_params(e)
        n = resolution.segments(scene, r, sweep, round_to=1)
        return arc_points(c, r, a0, sweep, n), False
    if k == 'RECT':
        cx, cy = e.p1
        w, h = abs(e.p2[0]) / 2.0, abs(e.p2[1]) / 2.0
        rad = min(e.radius, w, h)
        ca, sa = math.cos(e.angle), math.sin(e.angle)

        def rot(px, py):
            return (cx + px * ca - py * sa, cy + px * sa + py * ca)

        if rad <= 1e-9:
            pts = [(-w, -h), (w, -h), (w, h), (-w, h)]
        else:
            n = resolution.segments(scene, rad, math.pi / 2, round_to=1)
            pts = []
            for (qx, qy, a) in ((w - rad, -h + rad, -math.pi / 2), (w - rad, h - rad, 0.0),
                                (-w + rad, h - rad, math.pi / 2), (-w + rad, -h + rad, math.pi)):
                pts += arc_points((qx, qy), rad, a, math.pi / 2, n)
        return [rot(x, y) for x, y in pts], True
    if k == 'SLOT':
        a, b = Vector(e.p1), Vector(e.p2)
        r = e.radius
        d = b - a
        if d.length < 1e-9:
            n = resolution.segments(scene, r)
            return arc_points(a, r, 0, 2 * math.pi, n, include_end=False), True
        ang = math.atan2(d.y, d.x)
        n = resolution.segments(scene, r, math.pi, round_to=1)
        pts = arc_points(b, r, ang - math.pi / 2, math.pi, n) + arc_points(a, r, ang + math.pi / 2, math.pi, n)
        return pts, True
    if k == 'POLYGON':
        n = max(3, e.sides)
        return arc_points(e.p1, e.radius, e.angle, 2 * math.pi, n, include_end=False), True
    return [], False


def _key(p, q=1e-5):
    return (round(p[0] / q), round(p[1] / q))


def sketch_loops(scene, f, hole_roles=None):
    """Closed loops of the sketch (construction geometry ignored).

    hole_roles: optional set of entity indices whose circles should be
    circumscribed (they end up as holes in material).
    Returns list of (points, entity_index or None).
    """
    loops = []
    segs = []  # open pieces: (points, idx)
    for i, e in enumerate(f.entities):
        if e.construction or e.kind == 'POINT':
            continue
        pts, closed = entity_points(scene, e, for_hole=bool(hole_roles and i in hole_roles))
        if closed:
            loops.append((pts, i))
        elif len(pts) >= 2:
            segs.append((pts, i))
    # chain open pieces into closed loops
    used = [False] * len(segs)
    ends = {}
    for si, (pts, _) in enumerate(segs):
        ends.setdefault(_key(pts[0]), []).append((si, 0))
        ends.setdefault(_key(pts[-1]), []).append((si, 1))
    for si in range(len(segs)):
        if used[si]:
            continue
        chain = list(segs[si][0])
        used[si] = True
        start = _key(chain[0])
        closed = False
        guard = 0
        while guard < 10000:
            guard += 1
            k = _key(chain[-1])
            if k == start and len(chain) > 2:
                closed = True
                break
            nxt = None
            for sj, end in ends.get(k, []):
                if not used[sj]:
                    nxt = (sj, end)
                    break
            if nxt is None:
                break
            sj, end = nxt
            used[sj] = True
            pts = segs[sj][0]
            if end == 1:
                pts = list(reversed(pts))
            chain += pts[1:]
        if closed:
            loops.append((chain[:-1], None))
    return loops


def open_chains(scene, f):
    """Open polylines (for sweep paths); construction ignored."""
    segs = []
    for e in f.entities:
        if e.construction or e.kind not in {'LINE', 'ARC'}:
            continue
        pts, _ = entity_points(scene, e)
        segs.append(pts)
    if not segs:
        return []
    chain = list(segs.pop(0))
    changed = True
    while segs and changed:
        changed = False
        for s in list(segs):
            if _key(s[0]) == _key(chain[-1]):
                chain += s[1:]
            elif _key(s[-1]) == _key(chain[-1]):
                chain += list(reversed(s))[1:]
            elif _key(s[-1]) == _key(chain[0]):
                chain = s[:-1] + chain
            elif _key(s[0]) == _key(chain[0]):
                chain = list(reversed(s))[:-1] + chain
            else:
                continue
            segs.remove(s)
            changed = True
    return [chain]


def sketch_regions(scene, f, invert=False):
    """Material regions [(outer, holes)] of a sketch: every closed area that isn't a
    hole, merged (see regions.py).  invert=True when the result cuts material."""
    from . import regions
    return regions.auto_union(scene, f, invert)


def sketch_points(f):
    """Hole positions in a sketch: points plus circle centres."""
    pts = []
    for e in f.entities:
        if e.kind in {'POINT', 'CIRCLE'}:
            pts.append(tuple(e.p1))
    return pts


def construction_line(f):
    for e in f.entities:
        if e.kind == 'LINE' and e.construction:
            return Vector(e.p1), Vector(e.p2)
    return None


def snap_points(f):
    """Inference points for the sketcher: endpoints, centres, midpoints."""
    out = [((0.0, 0.0), 'ORIGIN')]
    for e in f.entities:
        k = e.kind
        if k == 'LINE':
            out += [(tuple(e.p1), 'END'), (tuple(e.p2), 'END'),
                    (((e.p1[0] + e.p2[0]) / 2, (e.p1[1] + e.p2[1]) / 2), 'MID')]
        elif k in {'CIRCLE', 'POLYGON', 'POINT'}:
            out.append((tuple(e.p1), 'CENTER'))
        elif k == 'ARC':
            out += [(tuple(e.p1), 'CENTER'), (tuple(e.p2), 'END')]
            c, r, a0, sw = arc_params(e)
            out.append(((c.x + r * math.cos(a0 + sw), c.y + r * math.sin(a0 + sw)), 'END'))
        elif k == 'RECT':
            out.append((tuple(e.p1), 'CENTER'))
            pts, _ = entity_points_simple_rect(e)
            out += [(p, 'END') for p in pts]
        elif k == 'SLOT':
            out += [(tuple(e.p1), 'CENTER'), (tuple(e.p2), 'CENTER')]
    return out


def entity_points_simple_rect(e):
    cx, cy = e.p1
    w, h = abs(e.p2[0]) / 2.0, abs(e.p2[1]) / 2.0
    ca, sa = math.cos(e.angle), math.sin(e.angle)
    pts = [(-w, -h), (w, -h), (w, h), (-w, h)]
    return [(cx + x * ca - y * sa, cy + x * sa + y * ca) for x, y in pts], True
