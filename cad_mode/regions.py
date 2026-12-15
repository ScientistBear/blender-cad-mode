"""Sketch regions, found the way Onshape finds them.

Every sketch curve is split wherever it meets another curve.  The pieces form a
planar graph, and each bounded face of that graph is a *region* you can pick:
two overlapping circles give three regions (two crescents and the lens), a
circle inside a rectangle gives two (the plate and the disc).

Extrude and Revolve remember a point inside each region you picked, so the pick
survives small edits to the sketch.  With nothing picked they use the "auto"
set: every region except the ones that are holes (inside an odd number of
nested outlines), which is what you usually want.
"""

import math
from collections import defaultdict

from mathutils import Vector
from mathutils.geometry import tessellate_polygon

from . import geom, resolution

TAU = 2.0 * math.pi


# ----------------------------------------------------------------------------
# curve primitives
# ----------------------------------------------------------------------------

class _Line:
    __slots__ = ('a', 'b')
    kind = 'L'

    def __init__(self, a, b):
        self.a, self.b = Vector((a[0], a[1])), Vector((b[0], b[1]))

    def at(self, t):
        return self.a.lerp(self.b, t)

    def length(self):
        return (self.b - self.a).length


class _Arc:
    __slots__ = ('c', 'r', 'a0', 'sw', 'full')
    kind = 'A'

    def __init__(self, c, r, a0, sw, full=False):
        self.c = Vector((c[0], c[1]))
        self.r, self.a0, self.sw, self.full = r, a0, sw, full

    def at(self, s):
        a = self.a0 + s
        return Vector((self.c.x + self.r * math.cos(a), self.c.y + self.r * math.sin(a)))

    def param(self, p):
        return (math.atan2(p[1] - self.c.y, p[0] - self.c.x) - self.a0) % TAU

    def holds(self, s, tol):
        """Param s (0..TAU) lies on the arc (within an angle tolerance)."""
        if self.full:
            return True
        return s <= self.sw + tol or s >= TAU - tol

    def length(self):
        return self.r * self.sw


def _cross(a, b):
    return a.x * b.y - a.y * b.x


def entity_prims(e):
    """Lines and arcs of one (non-construction) sketch entity."""
    k = e.kind
    out = []
    if k == 'LINE':
        if (Vector(e.p1) - Vector(e.p2)).length > 1e-12:
            out.append(_Line(e.p1, e.p2))
    elif k == 'CIRCLE':
        if e.radius > 1e-12:
            out.append(_Arc(e.p1, e.radius, e.angle, TAU, True))
    elif k == 'ARC':
        c = Vector(e.p1)
        s = Vector(e.p2) - c
        t = Vector(e.p3) - c
        r = s.length
        if r > 1e-12:
            a0 = math.atan2(s.y, s.x)
            sw = (math.atan2(t.y, t.x) - a0) % TAU
            if sw < 1e-9:
                out.append(_Arc(c, r, a0, TAU, True))
            else:
                out.append(_Arc(c, r, a0, sw))
    elif k == 'POLYGON':
        n = max(3, e.sides)
        if e.radius > 1e-12:
            cx, cy = e.p1
            pts = [(cx + e.radius * math.cos(e.angle + TAU * i / n), cy + e.radius * math.sin(e.angle + TAU * i / n))
                   for i in range(n)]
            out += [_Line(pts[i], pts[(i + 1) % n]) for i in range(n)]
    elif k == 'RECT':
        cx, cy = e.p1
        w, h = abs(e.p2[0]) / 2.0, abs(e.p2[1]) / 2.0
        if w < 1e-12 or h < 1e-12:
            return out
        rad = min(max(e.radius, 0.0), w, h)
        ca, sa = math.cos(e.angle), math.sin(e.angle)

        def rot(px, py):
            return (cx + px * ca - py * sa, cy + px * sa + py * ca)

        if rad <= 1e-9:
            pts = [rot(-w, -h), rot(w, -h), rot(w, h), rot(-w, h)]
            out += [_Line(pts[i], pts[(i + 1) % 4]) for i in range(4)]
        else:
            corners = [((w - rad, -h + rad), -math.pi / 2), ((w - rad, h - rad), 0.0),
                       ((-w + rad, h - rad), math.pi / 2), ((-w + rad, -h + rad), math.pi)]
            arcs = [_Arc(rot(*q), rad, a + e.angle, math.pi / 2) for q, a in corners]
            for i, arc in enumerate(arcs):
                out.append(arc)
                end = arc.at(arc.sw)
                start = arcs[(i + 1) % 4].at(0.0)
                if (end - start).length > 1e-9:
                    out.append(_Line(end, start))
    elif k == 'SLOT':
        a, b = Vector(e.p1), Vector(e.p2)
        r = e.radius
        if r <= 1e-12:
            return out
        d = b - a
        if d.length < 1e-9:
            out.append(_Arc(a, r, 0.0, TAU, True))
            return out
        ang = math.atan2(d.y, d.x)
        perp = Vector((-math.sin(ang), math.cos(ang)))
        out.append(_Arc(b, r, ang - math.pi / 2, math.pi))
        out.append(_Line(b + perp * r, a + perp * r))
        out.append(_Arc(a, r, ang + math.pi / 2, math.pi))
        out.append(_Line(a - perp * r, b - perp * r))
    return out


# ----------------------------------------------------------------------------
# intersections  -> list of (param on P, param on Q)
# ----------------------------------------------------------------------------

def _clamp01(t):
    return 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)


def _ll(P, Q, eps):
    r = P.b - P.a
    s = Q.b - Q.a
    lr, ls = r.length, s.length
    qp = Q.a - P.a
    den = _cross(r, s)
    et, eu = eps / lr, eps / ls
    if abs(den) > 1e-12 * lr * ls:
        t = _cross(qp, s) / den
        u = _cross(qp, r) / den
        if -et <= t <= 1 + et and -eu <= u <= 1 + eu:
            return [(_clamp01(t), _clamp01(u))]
        return []
    # parallel: overlapping collinear pieces split each other at their ends
    if abs(_cross(qp, r)) / lr > eps:
        return []
    out = []
    for u, q in ((0.0, Q.a), (1.0, Q.b)):
        t = (q - P.a).dot(r) / (lr * lr)
        if -et <= t <= 1 + et:
            out.append((_clamp01(t), u))
    for t, p in ((0.0, P.a), (1.0, P.b)):
        u = (p - Q.a).dot(s) / (ls * ls)
        if -eu <= u <= 1 + eu:
            out.append((t, _clamp01(u)))
    return out


def _la(P, Q, eps):
    d = P.b - P.a
    f = P.a - Q.c
    a = d.dot(d)
    lr = math.sqrt(a)
    dist = abs(_cross(f, d)) / lr
    if dist > Q.r + eps:
        return []
    tm = -f.dot(d) / a
    if abs(dist - Q.r) <= eps:
        ts = [tm]
    else:
        h = math.sqrt(max(Q.r * Q.r - dist * dist, 0.0)) / lr
        ts = [tm - h, tm + h]
    et = eps / lr
    ta = eps / Q.r
    out = []
    for t in ts:
        if -et <= t <= 1 + et:
            t = _clamp01(t)
            s = Q.param(P.at(t))
            if Q.holds(s, ta):
                out.append((t, s))
    return out


def _aa(P, Q, eps):
    dv = Q.c - P.c
    d = dv.length
    tp, tq = eps / P.r, eps / Q.r
    if d < eps and abs(P.r - Q.r) < eps:
        # the same circle: split each at the other's ends so shared pieces line up
        out = []
        for arc, other, first in ((Q, P, False), (P, Q, True)):
            ends = [arc.at(0.0)] if arc.full else [arc.at(0.0), arc.at(arc.sw)]
            for p in ends:
                so, sa = other.param(p), arc.param(p)
                if other.holds(so, tp if other is P else tq):
                    out.append((sa, so) if first else (so, sa))
        return out
    if d < eps or d > P.r + Q.r + eps or d < abs(P.r - Q.r) - eps:
        return []
    a = (P.r * P.r - Q.r * Q.r + d * d) / (2 * d)
    h2 = P.r * P.r - a * a
    pm = P.c + dv * (a / d)
    if h2 <= (eps * 2) ** 2:
        pts = [pm]
    else:
        h = math.sqrt(h2)
        n = Vector((-dv.y, dv.x)) / d
        pts = [pm + n * h, pm - n * h]
    out = []
    for p in pts:
        sp, sq = P.param(p), Q.param(p)
        if P.holds(sp, tp) and Q.holds(sq, tq):
            out.append((sp, sq))
    return out


def _isect(P, Q, eps):
    if P.kind == 'L' and Q.kind == 'L':
        return _ll(P, Q, eps)
    if P.kind == 'L':
        return _la(P, Q, eps)
    if Q.kind == 'L':
        return [(b, a) for a, b in _la(Q, P, eps)]
    return _aa(P, Q, eps)


def _bbox(p):
    if p.kind == 'L':
        return (min(p.a.x, p.b.x), min(p.a.y, p.b.y), max(p.a.x, p.b.x), max(p.a.y, p.b.y))
    return (p.c.x - p.r, p.c.y - p.r, p.c.x + p.r, p.c.y + p.r)


# ----------------------------------------------------------------------------
# the arrangement
# ----------------------------------------------------------------------------

class Face:
    __slots__ = ('id', 'outer', 'holes', 'area', 'comp', 'depth', 'sample', 'tris', 'box')

    def __init__(self, fid, outer, comp):
        self.id, self.outer, self.comp = fid, outer, comp
        self.holes = []
        self.area = 0.0
        self.depth = 0
        self.sample = None
        self.tris = None
        xs = [p[0] for p in outer]
        ys = [p[1] for p in outer]
        self.box = (min(xs), min(ys), max(xs), max(ys))

    def contains(self, pt):
        x, y = pt
        b = self.box
        if not (b[0] <= x <= b[2] and b[1] <= y <= b[3]):
            return False
        if not geom.point_in_poly(pt, self.outer):
            return False
        return not any(geom.point_in_poly(pt, h) for h in self.holes)


class Arrangement:
    """Planar graph of a sketch and its bounded faces (regions)."""

    def __init__(self, scene, prims):
        self.P = []            # vertex coords
        self.arc = {}          # vertex id -> (cx, cy, r, n_full) for points inside an arc piece
        self.nxt = {}
        self.hface = {}
        self.faces = []
        if not prims:
            return
        ext = 1e-9
        for p in prims:
            b = _bbox(p)
            ext = max(ext, abs(b[0]), abs(b[1]), abs(b[2]), abs(b[3]), b[2] - b[0], b[3] - b[1])
        self.eps = eps = ext * 1e-7
        self._grid = {}
        self._cell = eps * 4.0
        adj = self._build(scene, prims, eps)
        self._faces(adj)

    # -- vertices --------------------------------------------------------------
    def _vid(self, p):
        c = self._cell
        kx, ky = int(math.floor(p[0] / c)), int(math.floor(p[1] / c))
        e2 = (self.eps * 2.0) ** 2
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for vi in self._grid.get((kx + dx, ky + dy), ()):
                    q = self.P[vi]
                    if (q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2 <= e2:
                        return vi
        vi = len(self.P)
        self.P.append((float(p[0]), float(p[1])))
        self._grid.setdefault((kx, ky), []).append(vi)
        return vi

    # -- split curves into pieces and link them up --------------------------------
    def _build(self, scene, prims, eps):
        n = len(prims)
        params = []
        for p in prims:
            if p.kind == 'L':
                params.append([0.0, 1.0])
            elif p.full:
                params.append([])
            else:
                params.append([0.0, p.sw])
        boxes = [_bbox(p) for p in prims]
        for i in range(n):
            bi = boxes[i]
            for j in range(i + 1, n):
                bj = boxes[j]
                if bi[0] > bj[2] + eps or bj[0] > bi[2] + eps or bi[1] > bj[3] + eps or bj[1] > bi[3] + eps:
                    continue
                for si, sj in _isect(prims[i], prims[j], eps):
                    params[i].append(si)
                    params[j].append(sj)
        adj = defaultdict(set)
        for p, ps in zip(prims, params):
            pieces = self._pieces(scene, p, ps, eps)
            whole = p.kind == 'A' and p.full and len(pieces) == 1   # a lone circle: every point is on it only
            for pts, info in pieces:
                ids = []
                for k, q in enumerate(pts):
                    vi = self._vid(q)
                    if info is not None and (whole or 0 < k < len(pts) - 1):
                        self.arc.setdefault(vi, info)
                    ids.append(vi)
                for u, v in zip(ids, ids[1:]):
                    if u != v:
                        adj[u].add(v)
                        adj[v].add(u)
        return adj

    def _pieces(self, scene, p, ps, eps):
        if p.kind == 'L':
            L = p.length()
            ps = sorted(_clamp01(t) for t in ps)
            keep = [ps[0]]
            for t in ps[1:]:
                if (t - keep[-1]) * L > eps:
                    keep.append(t)
                else:
                    keep[-1] = max(keep[-1], t)
            keep[0], keep[-1] = 0.0, 1.0
            return [([p.at(a), p.at(b)], None) for a, b in zip(keep, keep[1:]) if (b - a) * L > eps]
        tol = eps / p.r
        if p.full:
            ps = sorted(s % TAU for s in ps) or [0.0]
        else:
            ps = sorted(0.0 if s >= TAU - tol else min(s, p.sw) for s in ps)
        keep = [ps[0]]
        for s in ps[1:]:
            if (s - keep[-1]) * p.r > eps:
                keep.append(s)
        if p.full:
            if len(keep) > 1 and (keep[0] + TAU - keep[-1]) * p.r <= eps:
                keep.pop()
            spans = list(zip(keep, keep[1:])) + [(keep[-1], keep[0] + TAU)]
        else:
            keep[0], keep[-1] = 0.0, p.sw
            spans = [(a, b) for a, b in zip(keep, keep[1:]) if (b - a) * p.r > eps]
        n_full = max(3, resolution.segments(scene, p.r))
        step = TAU / n_full
        info = (p.c.x, p.c.y, p.r, n_full)
        out = []
        for a, b in spans:
            m = max(1, int(math.ceil((b - a) / step - 1e-6)))
            if len(spans) == 1 and p.full:
                m = max(m, 3)
            out.append(([p.at(a + (b - a) * i / m) for i in range(m + 1)], info))
        return out

    # -- faces ---------------------------------------------------------------------
    @staticmethod
    def _prune(adj):
        stack = [v for v in list(adj) if len(adj[v]) <= 1]
        while stack:
            v = stack.pop()
            if v not in adj:
                continue
            for w in list(adj[v]):
                adj[w].discard(v)
                if len(adj[w]) <= 1:
                    stack.append(w)
            del adj[v]

    def _trace(self, adj):
        P = self.P
        order, pos = {}, {}
        for v, nb in adj.items():
            x0, y0 = P[v]
            lst = sorted(nb, key=lambda w: math.atan2(P[w][1] - y0, P[w][0] - x0))
            order[v] = lst
            pos[v] = {w: i for i, w in enumerate(lst)}
        nxt = {}
        for v, lst in order.items():
            m = len(lst)
            for i, u in enumerate(lst):
                nxt[(u, v)] = (v, lst[(i - 1) % m])
        cyc_of, cycles = {}, []
        for h in nxt:
            if h in cyc_of:
                continue
            ci = len(cycles)
            cyc = []
            while h not in cyc_of:
                cyc_of[h] = ci
                cyc.append(h)
                h = nxt[h]
            cycles.append(cyc)
        return nxt, cyc_of, cycles

    def _faces(self, adj):
        P = self.P
        self._prune(adj)
        for _guard in range(64):
            nxt, cyc_of, cycles = self._trace(adj)
            bridges = [(u, v) for (u, v), c in cyc_of.items() if u < v and cyc_of.get((v, u)) == c]
            if not bridges:
                break
            for u, v in bridges:   # a line that doesn't split any area (e.g. joins a hole to the outline)
                adj[u].discard(v)
                adj[v].discard(u)
            self._prune(adj)
        self.nxt = nxt
        # connected components
        comp = {}
        n_comp = 0
        for s in adj:
            if s in comp:
                continue
            ci = n_comp
            n_comp += 1
            stack = [s]
            comp[s] = ci
            while stack:
                v = stack.pop()
                for w in adj[v]:
                    if w not in comp:
                        comp[w] = ci
                        stack.append(w)
        outlines = {}
        for ci_, cyc in enumerate(cycles):
            pts = [P[u] for u, _v in cyc]
            area = geom.signed_area(pts)
            if len(pts) < 3 or abs(area) < (self.eps ** 2) * 10:
                continue
            if area > 0:
                fc = Face(len(self.faces), pts, comp[cyc[0][0]])
                fc.area = area
                self.faces.append(fc)
                for h in cyc:
                    self.hface[h] = fc.id
            else:
                k = comp[cyc[0][0]]
                if k not in outlines or abs(area) > abs(outlines[k][1]):
                    outlines[k] = (cyc, area)
        # nest components: depth = number of other outlines around it; the hole goes to
        # the face of the innermost one
        depth = {}
        parent = {}
        for k, (cyc, _a) in outlines.items():
            pt = P[cyc[0][0]]
            around = [j for j, (cj, _aj) in outlines.items()
                      if j != k and geom.point_in_poly(pt, [P[u] for u, _v in cj])]
            depth[k] = len(around)
            parent[k] = (around, pt)
        for k, (around, pt) in parent.items():
            host = None
            if around:
                inner = max(around, key=lambda j: depth[j])
                for fc in self.faces:
                    if fc.comp == inner and geom.point_in_poly(pt, fc.outer):
                        host = fc
                        break
            cyc = outlines[k][0]
            for h in cyc:
                self.hface[h] = host.id if host is not None else -1
            if host is not None:
                hole = [P[u] for u, _v in cyc]
                host.holes.append(hole)
                host.area += geom.signed_area(hole)
        for fc in self.faces:
            fc.depth = depth.get(fc.comp, 0)

    # -- queries --------------------------------------------------------------------
    def face_tris(self, fc):
        if fc.tris is None:
            loops = [fc.outer] + fc.holes
            flat = [p for lp in loops for p in lp]
            try:
                idx = tessellate_polygon([[(x, y, 0.0) for x, y in lp] for lp in loops])
            except Exception:
                idx = []
            fc.tris = [(flat[a], flat[b], flat[c]) for a, b, c in idx]
        return fc.tris

    def sample(self, fc):
        """A point well inside the region (centre of its biggest triangle)."""
        if fc.sample is None:
            best, ba = None, -1.0
            for a, b, c in self.face_tris(fc):
                ar = abs((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1]))
                if ar > ba:
                    best, ba = ((a[0] + b[0] + c[0]) / 3.0, (a[1] + b[1] + c[1]) / 3.0), ar
            fc.sample = best if best is not None else geom.interior_point(fc.outer)
        return fc.sample

    def face_at(self, pt):
        if pt is None:
            return None
        for fc in self.faces:
            if fc.contains((pt[0], pt[1])):
                return fc
        return None

    def auto_faces(self):
        return [fc.id for fc in self.faces if fc.depth % 2 == 0]

    def union(self, ids, invert=False):
        """Outline of the picked regions merged together: [(outer, [holes])].

        Arcs that bound empty space get their points pushed out so the flats touch
        the true circle (printed holes are never undersized); invert=True for cuts.
        """
        S = set(ids)
        hface, nxt = self.hface, self.nxt

        def is_b(h):
            return hface.get(h, -1) in S and hface.get((h[1], h[0]), -1) not in S

        bound = [h for h in hface if is_b(h)]
        used = set()
        loops = []
        for h0 in bound:
            if h0 in used:
                continue
            loop = []
            h = h0
            for _ in range(len(nxt) + 1):
                used.add(h)
                loop.append(h[0])
                c = nxt[h]
                for _r in range(64):
                    if is_b(c):
                        break
                    c = nxt[(c[1], c[0])]
                h = c
                if h == h0 or h in used:
                    break
            if len(loop) >= 3:
                loops.append(loop)
        outers, holes = [], []
        for loop in loops:
            pts = self._emit(loop, invert)
            a = geom.signed_area(pts)
            if abs(a) < (self.eps ** 2) * 10:
                continue
            (outers if a > 0 else holes).append((pts, abs(a)))
        result = [(o, []) for o, _a in outers]
        for h, _a in holes:
            best, ba = None, None
            hp = geom.interior_point(h)
            for i, (o, oa) in enumerate(outers):
                if geom.point_in_poly(hp, o) and (ba is None or oa < ba):
                    best, ba = i, oa
            if best is not None:
                result[best][1].append(h)
        return result

    def _emit(self, loop, invert):
        P, arc = self.P, self.arc
        n = len(loop)
        out = []
        for i, v in enumerate(loop):
            p = P[v]
            info = arc.get(v)
            if info is not None:
                cx, cy, r, nf = info
                pp, pn = P[loop[i - 1]], P[loop[(i + 1) % n]]
                cr = (p[0] - cx) * (pn[1] - pp[1]) - (p[1] - cy) * (pn[0] - pp[0])
                if (cr < 0) != invert:
                    k = 1.0 / math.cos(math.pi / nf)
                    p = (cx + (p[0] - cx) * k, cy + (p[1] - cy) * k)
            out.append(p)
        return out


# ----------------------------------------------------------------------------
# cache + feature helpers
# ----------------------------------------------------------------------------

_CACHE = {}


def _signature(scene, f):
    ents = tuple((e.kind, tuple(e.p1), tuple(e.p2), tuple(e.p3), e.radius, e.sides, e.angle, e.construction)
                 for e in f.entities)
    return (resolution.quality_values(scene), scene.unit_settings.scale_length, scene.unit_settings.system, ents)


def get(scene, f):
    """Arrangement of a sketch feature (cached until the sketch changes)."""
    key = (scene.name, f.uid)
    sig = _signature(scene, f)
    hit = _CACHE.get(key)
    if hit is not None and hit[0] == sig:
        return hit[1]
    prims = []
    for e in f.entities:
        if not e.construction and e.kind != 'POINT':
            prims += entity_prims(e)
    arr = Arrangement(scene, prims)
    _CACHE[key] = (sig, arr)
    if len(_CACHE) > 256:
        _CACHE.pop(next(iter(_CACHE)))
    return arr


def clear_cache():
    _CACHE.clear()


def picked_faces(arr, f):
    """(face ids, how many picks no longer land in a region) for an Extrude / Revolve."""
    if not f.region_pick:
        return arr.auto_faces(), 0
    ids, missing = [], 0
    for p in f.regions:
        fc = arr.face_at((p.co[0], p.co[1]))
        if fc is None:
            missing += 1
        elif fc.id not in ids:
            ids.append(fc.id)
    return ids, missing


def auto_union(scene, f, invert=False):
    arr = get(scene, f)
    return arr.union(arr.auto_faces(), invert)
