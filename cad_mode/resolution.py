"""Adaptive polygon count.

Curved surfaces become polygons.  A polygon edge (chord) deviates from the true
arc by the sagitta  s = r * (1 - cos(step / 2)).  We pick the number of segments
so the deviation stays below a tolerance that is far finer than any FDM or resin
printer can reproduce, and so the angle between neighbouring facets stays small
(large circles would otherwise get long, visible flats).
"""

import math

# name: (max deviation in mm, max angle per segment in degrees)
QUALITY_PRESETS = {
    'DRAFT': (0.05, 10.0),
    'STANDARD': (0.02, 6.0),
    'FINE': (0.01, 4.0),
    'ULTRA': (0.005, 2.0),
}

MIN_FULL = 16      # never fewer than this around a full circle
MAX_FULL = 1024    # cap per full circle so huge parts stay workable


def quality_values(scene):
    sc = scene.cadm
    if sc.quality == 'CUSTOM':
        return max(sc.chord_tol, 1e-4), max(sc.max_facet_angle, 0.25)
    return QUALITY_PRESETS[sc.quality]


def segments_mm(r_mm, arc=2.0 * math.pi, tol_mm=0.01, max_angle_deg=4.0, round_to=4):
    """Segments needed for an arc of radius r_mm spanning `arc` radians."""
    arc = abs(arc)
    if arc < 1e-9:
        return 1
    frac = arc / (2.0 * math.pi)
    if r_mm <= tol_mm * 2.0:
        step = math.radians(max_angle_deg) * 4.0
    else:
        step_dev = 2.0 * math.acos(max(-1.0, 1.0 - tol_mm / r_mm))
        step = min(step_dev, math.radians(max_angle_deg))
    n = math.ceil(arc / step - 1e-9)
    n = max(n, math.ceil(MIN_FULL * frac), 1)
    n = min(n, max(1, math.ceil(MAX_FULL * frac)))
    if frac > 0.999 and round_to > 1:
        n = int(math.ceil(n / round_to) * round_to)
    return int(n)


def segments(scene, r_bu, arc=2.0 * math.pi, round_to=4):
    from .units import to_mm
    tol, ang = quality_values(scene)
    return segments_mm(to_mm(r_bu, scene), arc, tol, ang, round_to)


def facet_report(scene, d_mm):
    """(segments, facet length mm, max deviation mm) for a circle of diameter d_mm."""
    tol, ang = quality_values(scene)
    r = d_mm / 2.0
    n = segments_mm(r, 2 * math.pi, tol, ang)
    chord = 2 * r * math.sin(math.pi / n)
    dev = r * (1 - math.cos(math.pi / n))
    return n, chord, dev


def circumscribe(r, n):
    """Vertex radius so the polygon's flats touch radius r (holes never shrink)."""
    return r / math.cos(math.pi / n)
