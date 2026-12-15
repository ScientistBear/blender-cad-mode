"""Metric screw data and hole design.

Dimensions are from the ISO standards named next to each column.  Values marked
"approx." are common supplier figures for sizes the standard does not cover.
Heat-set insert sizes are the widely used "CNC Kitchen / Ruthex" style inserts.
Everything here is plain Python in millimetres so it can be tested outside Blender.
"""

import math
import re

# d: nominal diameter, p: coarse pitch
# clr: ISO 273 clearance holes (fine, medium, coarse)
# shcs: ISO 4762 socket head cap screw (head dia dk, head height k)
# button: ISO 7380-1 button head (dk, k)       - M1.6..M2.5 approx.
# flat: ISO 10642 countersunk 90 deg (dk, k)  - M1.6..M2.5 from DIN 965
# pan: ISO 7045 pan head (dk, k)
# hex: ISO 4017 hex head (across flats s, k)
# nut: ISO 4032 hex nut (s, m)
# insert: heat-set insert (hole dia, insert length)
# cbore: DIN 974-1 counterbore dia for ISO 4762
# key: hex socket key size
METRIC = {
    'M1.6': dict(d=1.6, p=0.35, clr=(1.7, 1.8, 2.0), shcs=(3.0, 1.6), button=(3.0, 0.9), flat=(3.0, 0.96),
                 pan=(3.2, 1.3), hex=(3.2, 1.1), nut=(3.2, 1.3), insert=None, cbore=3.8, key=1.5),
    'M2': dict(d=2.0, p=0.4, clr=(2.2, 2.4, 2.6), shcs=(3.8, 2.0), button=(3.5, 1.3), flat=(3.8, 1.2),
               pan=(4.0, 1.6), hex=(4.0, 1.4), nut=(4.0, 1.6), insert=(3.2, 4.0), cbore=4.4, key=1.5),
    'M2.5': dict(d=2.5, p=0.45, clr=(2.7, 2.9, 3.1), shcs=(4.5, 2.5), button=(4.7, 1.5), flat=(4.7, 1.5),
                 pan=(5.0, 2.1), hex=(5.0, 1.7), nut=(5.0, 2.0), insert=(3.6, 4.0), cbore=5.5, key=2.0),
    'M3': dict(d=3.0, p=0.5, clr=(3.2, 3.4, 3.6), shcs=(5.5, 3.0), button=(5.7, 1.65), flat=(6.72, 1.86),
               pan=(5.6, 2.4), hex=(5.5, 2.0), nut=(5.5, 2.4), insert=(4.0, 5.7), cbore=6.5, key=2.5),
    'M4': dict(d=4.0, p=0.7, clr=(4.3, 4.5, 4.8), shcs=(7.0, 4.0), button=(7.6, 2.2), flat=(8.96, 2.48),
               pan=(8.0, 3.1), hex=(7.0, 2.8), nut=(7.0, 3.2), insert=(5.6, 8.1), cbore=8.0, key=3.0),
    'M5': dict(d=5.0, p=0.8, clr=(5.3, 5.5, 5.8), shcs=(8.5, 5.0), button=(9.5, 2.75), flat=(11.2, 3.1),
               pan=(9.5, 3.7), hex=(8.0, 3.5), nut=(8.0, 4.7), insert=(6.4, 9.5), cbore=10.0, key=4.0),
    'M6': dict(d=6.0, p=1.0, clr=(6.4, 6.6, 7.0), shcs=(10.0, 6.0), button=(10.5, 3.3), flat=(13.44, 3.72),
               pan=(12.0, 4.6), hex=(10.0, 4.0), nut=(10.0, 5.2), insert=(8.0, 12.7), cbore=11.0, key=5.0),
    'M8': dict(d=8.0, p=1.25, clr=(8.4, 9.0, 10.0), shcs=(13.0, 8.0), button=(14.0, 4.4), flat=(17.92, 4.96),
               pan=(16.0, 6.0), hex=(13.0, 5.3), nut=(13.0, 6.8), insert=(9.7, 12.7), cbore=15.0, key=6.0),
    'M10': dict(d=10.0, p=1.5, clr=(10.5, 11.0, 12.0), shcs=(16.0, 10.0), button=(17.5, 5.5), flat=(22.4, 6.2),
                pan=(20.0, 7.5), hex=(16.0, 6.4), nut=(16.0, 8.4), insert=None, cbore=18.0, key=8.0),
    'M12': dict(d=12.0, p=1.75, clr=(13.0, 13.5, 14.5), shcs=(18.0, 12.0), button=(21.0, 6.6), flat=(26.88, 7.44),
                pan=None, hex=(18.0, 7.5), nut=(18.0, 10.8), insert=None, cbore=20.0, key=10.0),
}

SIZES = list(METRIC.keys())

STANDARD_LENGTHS = [3, 4, 5, 6, 8, 10, 12, 14, 16, 18, 20, 22, 25, 30, 35, 40, 45, 50,
                    55, 60, 65, 70, 75, 80, 90, 100]

HEADS = [
    ('SOCKET', "Socket Head", "ISO 4762 / DIN 912 socket head cap screw"),
    ('BUTTON', "Button Head", "ISO 7380 button head"),
    ('FLAT', "Countersunk", "ISO 10642 / DIN 7991 flat (90°) countersunk head"),
    ('PAN', "Pan Head", "ISO 7045 / ISO 14583 pan head"),
    ('HEX', "Hex Head", "ISO 4017 / DIN 933 hex head bolt"),
    ('NONE', "No Head", "Set screw / threaded rod"),
]

HOLE_TYPES = [
    ('CLEARANCE', "Clearance", "Screw passes through freely (head pocket optional)"),
    ('TAPPED', "Self-Tap", "Pilot hole: the screw cuts its own thread into the plastic"),
    ('INSERT', "Heat-Set Insert", "Hole for a brass heat-set insert"),
    ('THREADED', "Printed Thread", "Models a real ISO internal thread you can print"),
    ('NUT_TRAP', "Nut Trap", "Clearance hole with a hex pocket for a nut on this side"),
]

FITS = [
    ('CLOSE', "Close", "Tight clearance - accurate location"),
    ('NORMAL', "Normal", "Standard clearance"),
    ('LOOSE', "Loose", "Extra room - easy assembly"),
]


class SpecError(ValueError):
    pass


def size_key(num):
    for k, v in METRIC.items():
        if abs(v['d'] - num) < 1e-6:
            return k
    raise SpecError(f"M{num:g} is not in the table ({', '.join(SIZES)})")


def parse_spec(text):
    """'M5x8', 'm5 8mm', 'M5 x 8 mm', 'M2.5-6', 'M5x0.8x8', 'M5' -> (size key, length mm or None)."""
    t = text.strip().lower().replace(',', '.').replace('×', 'x')
    if not t:
        raise SpecError("Type a screw like M5x8")
    t = re.sub(r'mm\b', ' ', t)
    if not re.match(r'^\s*m?\s*\d', t):
        raise SpecError(f"'{text}' - start with the size, like M5x8")
    if re.search(r'[x*]\s*-', t):
        raise SpecError("Screw length must be more than 0")
    nums = re.findall(r'\d+(?:\.\d+)?', t)
    rest = re.sub(r'\d+(?:\.\d+)?', ' ', t)
    if re.search(r'[^mx\-*\s/]', rest):
        raise SpecError(f"Could not read '{text}' - try M5x8")
    vals = [float(n) for n in nums]
    key = size_key(vals[0])
    length = None
    if len(vals) == 2:
        length = vals[1]
    elif len(vals) >= 3:
        # M5x0.8x8 -> pitch given in the middle
        length = vals[2]
    if length is not None and length <= 0:
        raise SpecError("Screw length must be more than 0")
    return key, length


def format_spec(key, length):
    return f"{key}x{length:g}"


def head_dims(key, head):
    t = METRIC[key]
    if head == 'SOCKET':
        return t['shcs']
    if head == 'BUTTON':
        return t['button']
    if head == 'FLAT':
        return t['flat']
    if head == 'PAN':
        return t['pan'] or t['shcs']
    if head == 'HEX':
        s, k = t['hex']
        return (s / math.cos(math.radians(30)), k)  # across corners
    return None


def tap_diameter(key, fits, sizing='PRINTER'):
    t = METRIC[key]
    if sizing == 'ISO':
        return t['d'] - t['p']            # metal tap drill
    return t['d'] - 0.8 * t['p'] + fits.get('tap_adjust', 0.1)


def clearance_diameter(key, fit, fits, sizing='PRINTER'):
    t = METRIC[key]
    if sizing == 'ISO':
        return t['clr'][{'CLOSE': 0, 'NORMAL': 1, 'LOOSE': 2}[fit]]
    per_side = {'CLOSE': fits['snug'], 'NORMAL': fits['slide'], 'LOOSE': fits['loose']}[fit]
    return t['d'] + 2.0 * per_side


class HoleDesign:
    """Everything needed to cut one hole and to describe it."""

    def __init__(self):
        self.profile = []        # [(radius mm, depth mm)] revolve outline, depth + = into the part
        self.hex_pocket = None   # (across flats mm, depth0, depth1)
        self.thread = None       # (major r, minor r, pitch, depth0, depth1)
        self.through = False
        self.depth = 0.0
        self.lines = []          # human readable summary
        self.checks = []         # (label, gap per side mm or None, note)
        self.warnings = []
        self.screw = None        # dict describing the screw body for hardware
        self.nut = None          # dict describing a nut body


def design_hole(key, length, head='SOCKET', hole_type='CLEARANCE', fit='NORMAL', sizing='PRINTER',
                end='SCREW', custom_depth=10.0, grip=0.0, extra=0.5, recess=0.2, pocket=True,
                chamfer=True, fits=None, through_depth=1000.0, insert_d=0.0, insert_len=0.0,
                tech='FDM'):
    """Design a hole for screw `key` x `length` (mm).  `fits` = printer fit table (per side mm)."""
    if fits is None:
        fits = dict(press=0.0, snug=0.1, slide=0.2, loose=0.3, pip=0.3, tap_adjust=0.1)
    t = METRIC[key]
    d, p = t['d'], t['p']
    L = max(length, 0.1)
    hd = HoleDesign()
    ext = 0.05 + 0.01 * d  # start the cutter a hair above the face so the cut is clean
    hd_dims = head_dims(key, head)
    use_pocket = pocket and hd_dims is not None and hole_type != 'NUT_TRAP'

    # ---- head pocket --------------------------------------------------------
    top_profile = []          # list of (r, depth) from the surface down to where the shank starts
    pocket_depth = 0.0
    pocket_r = None
    if use_pocket:
        dk, k = hd_dims
        if head == 'FLAT':
            if sizing == 'ISO':
                csk_d = dk + 0.4
            else:
                csk_d = dk + 2.0 * fits['slide']
            pocket_r = csk_d / 2.0
            top_profile = [(pocket_r, -ext), (pocket_r, recess)]
            pocket_depth = recess  # the cone is added once the shank radius is known
            hd.lines.append(f"Countersink Ø{csk_d:.2f} × 90°" + (f", sunk {recess:g}" if recess else ""))
            hd.checks.append(("Head in countersink", (csk_d - dk) / 2.0, "flush head"))
        else:
            if sizing == 'ISO':
                cb_d = t['cbore'] if head == 'SOCKET' else dk + (1.0 if d <= 6 else 2.0)
            else:
                cb_d = dk + 2.0 * max(fits['loose'], 0.25)
            pocket_r = cb_d / 2.0
            pocket_depth = k + recess
            top_profile = [(pocket_r, -ext), (pocket_r, pocket_depth)]
            hd.lines.append(f"Counterbore Ø{cb_d:.2f} × {pocket_depth:.2f} deep")
            hd.checks.append(("Head in counterbore", (cb_d - dk) / 2.0, "head pocket"))

    # ---- shank ------------------------------------------------------------
    engage = max(L - (grip if hole_type in {'TAPPED', 'INSERT', 'THREADED'} else 0.0), 0.5)
    if hole_type in {'CLEARANCE', 'NUT_TRAP'}:
        shank_d = clearance_diameter(key, fit, fits, sizing)
        if head == 'FLAT':
            # countersunk length is overall length (head included)
            screw_depth = (recess + L if use_pocket else max(L - (hd_dims[1] if hd_dims else 0.0), 0.5)) + extra
        else:
            screw_depth = pocket_depth + L + extra
        hd.lines.insert(0, f"{key} clearance Ø{shank_d:.2f} ({'ISO 273' if sizing == 'ISO' else 'printer-tuned'}, {fit.lower()})")
        hd.checks.append(("Screw in hole", (shank_d - d) / 2.0, "shank"))
    elif hole_type == 'TAPPED':
        shank_d = tap_diameter(key, fits, sizing)
        screw_depth = pocket_depth + engage + extra
        hd.lines.insert(0, f"{key} self-tap pilot Ø{shank_d:.2f}, thread engagement {engage:g}")
        hd.checks.append(("Thread bite", (shank_d - d) / 2.0, "negative = screw cuts plastic (wanted)"))
        if engage < 1.5 * d:
            hd.warnings.append(f"Only {engage:g} of thread engagement - 1.5×d ({1.5 * d:g}) holds much better")
    elif hole_type == 'INSERT':
        ins = t['insert']
        idia = insert_d if insert_d > 0 else (ins[0] if ins else d * 1.35)
        ilen = insert_len if insert_len > 0 else (ins[1] if ins else d * 1.6)
        shank_d = idia
        bore = pocket_depth + ilen + max(extra, 0.5)
        screw_depth = max(bore, pocket_depth + engage + extra)
        hd.lines.insert(0, f"{key} heat-set insert hole Ø{idia:.2f} × {ilen + max(extra, 0.5):.2f}"
                        + ("" if ins or insert_d > 0 else " (approx., no table entry)"))
        hd.checks.append(("Insert", None, "melt in with a soldering iron at ~220 °C (PLA)"))
        if tech != 'FDM':
            hd.warnings.append("Heat-set inserts need a thermoplastic print (FDM / SLS)")
    elif hole_type == 'THREADED':
        c = fits['slide']
        D1 = d - 1.082532 * p
        # core a touch under the thread root so the two cutters never share a surface
        shank_d = (D1 + 2.0 * c) * 0.985
        screw_depth = pocket_depth + engage + extra
        hd.thread = (d / 2.0 + c, D1 / 2.0 + c, p, pocket_depth, None)
        hd.lines.insert(0, f"{key}×{p:g} printed internal thread, {c:.2f}/side clearance")
        hd.checks.append(("Thread flank gap", c, "printed thread"))
        if tech == 'FDM' and p < 0.7:
            hd.warnings.append(f"{key} pitch {p:g} is very fine for FDM - an insert or self-tap hole is more reliable")
    else:
        raise ValueError(hole_type)

    if end == 'THROUGH':
        depth = max(through_depth, screw_depth)
        hd.through = True
    elif end == 'CUSTOM':
        depth = max(custom_depth, pocket_depth + 0.2)
    else:
        depth = screw_depth
    hd.depth = depth
    shank_r = shank_d / 2.0

    # ---- assemble the revolve outline (axis -> top -> down -> axis) ----------
    prof = [(0.0, -ext)]
    if top_profile:
        prof += top_profile
        if head == 'FLAT':
            cone_end = pocket_depth + max(pocket_r - shank_r, 0.0)
            prof.append((shank_r, cone_end))
            pocket_depth = cone_end
        else:
            prof.append((shank_r, pocket_depth))  # counterbore floor
    else:
        if chamfer and hole_type in {'TAPPED', 'INSERT', 'THREADED'}:
            if hole_type == 'INSERT':
                r_top = shank_r + 0.4
            elif hole_type == 'THREADED':
                r_top = hd.thread[0] + 0.15
            else:
                r_top = d / 2.0 + 0.2
            r_top = max(r_top, shank_r + 0.1)
            prof += [(r_top, -ext), (r_top, 0.0), (shank_r, r_top - shank_r)]
            hd.lines.append(f"Entry chamfer {r_top - shank_r:.2f} × 45°")
        else:
            prof.append((shank_r, -ext))

    if hole_type == 'INSERT':
        bore_bottom = pocket_depth + (insert_len if insert_len > 0 else (t['insert'][1] if t['insert'] else d * 1.6)) \
            + max(extra, 0.5)
        if depth > bore_bottom + 0.05:
            screw_r = clearance_diameter(key, 'NORMAL', fits, sizing) / 2.0
            prof += [(shank_r, bore_bottom), (screw_r, bore_bottom), (screw_r, depth)]
            hd.lines.append(f"Screw clearance Ø{2 * screw_r:.2f} below the insert")
        else:
            prof.append((shank_r, depth))
    else:
        prof.append((shank_r, depth))
    prof.append((0.0, depth))
    hd.profile = _clean_profile(prof)

    if hole_type == 'THREADED':
        R, r, pp, z0, _ = hd.thread
        hd.thread = (R, r, pp, max(z0, 0.0), depth)

    if hole_type == 'NUT_TRAP':
        s, m = t['nut']
        s_p = s + 2.0 * fits['snug']
        hd.hex_pocket = (s_p, -ext, m + recess)
        hd.lines.append(f"Nut pocket {s_p:.2f} A/F × {m + recess:.2f} deep (ISO 4032 nut {s:g} × {m:g})")
        hd.checks.append(("Nut in pocket", fits['snug'], "snug so it can't spin"))
        hd.nut = dict(s=s, m=m, top=recess, d=d)

    hd.lines.append("Through all" if hd.through else f"Depth {depth:.2f}")

    # ---- screw body for hardware preview ----------------------------------
    if hole_type != 'NUT_TRAP':
        if use_pocket:
            dk, k = hd_dims
            top = recess if head == 'FLAT' else pocket_depth - k
        elif hd_dims:
            dk, k = hd_dims
            g = grip if hole_type in {'TAPPED', 'INSERT', 'THREADED'} else 0.0
            top = -g - (0.0 if head == 'FLAT' else k)
        else:
            dk, k, top = d, 0.0, 0.0
        hd.screw = dict(key=key, d=d, p=p, L=L, head=head, dk=dk, k=k, top=top)
    return hd


def _clean_profile(prof):
    out = []
    for pt in prof:
        if out and abs(out[-1][0] - pt[0]) < 1e-9 and abs(out[-1][1] - pt[1]) < 1e-9:
            continue
        out.append(pt)
    # drop collinear middle points
    res = []
    for i, pt in enumerate(out):
        if 0 < i < len(out) - 1:
            a, b = out[i - 1], out[i + 1]
            cross = (pt[0] - a[0]) * (b[1] - a[1]) - (pt[1] - a[1]) * (b[0] - a[0])
            if abs(cross) < 1e-12:
                continue
        res.append(pt)
    return res


def screw_profile(sc, n_arc=12):
    """Revolve outline (r, depth) for the screw body. depth + = into the part."""
    d, L, head, dk, k, top = sc['d'], sc['L'], sc['head'], sc['dk'], sc['k'], sc['top']
    rs, rk = d / 2.0, dk / 2.0
    chamf = min(0.1 * d, 0.5)
    if head == 'FLAT':
        bottom = top + L
        prof = [(0.0, top), (rk, top), (rs, top + (rk - rs)), (rs, bottom - chamf), (rs - chamf, bottom),
                (0.0, bottom)]
    elif head == 'NONE':
        bottom = top + L
        prof = [(0.0, top), (rs - chamf, top), (rs, top + chamf), (rs, bottom - chamf), (rs - chamf, bottom),
                (0.0, bottom)]
    else:
        under = top + k
        bottom = under + L
        if head == 'BUTTON':
            Rs = (rk * rk + k * k) / (2.0 * k)
            phimax = math.asin(min(1.0, rk / Rs))
            prof = []
            for i in range(n_arc + 1):
                phi = phimax * i / n_arc
                prof.append((Rs * math.sin(phi), top + Rs - Rs * math.cos(phi)))
            prof += [(rk, under)]
        elif head == 'PAN':
            c = 0.3 * k
            prof = [(0.0, top), (rk - c, top), (rk, top + c), (rk, under)]
        else:  # SOCKET, HEX (hex handled as a round envelope here)
            c = min(0.08 * dk, 0.4)
            prof = [(0.0, top), (rk - c, top), (rk, top + c), (rk, under)]
        prof += [(rs, under), (rs, bottom - chamf), (rs - chamf, bottom), (0.0, bottom)]
    return _clean_profile(prof)
