"""3D printer fit tables.

Each profile lists the DESIGN clearance (gap you model, per side, in mm) that
typically gives each kind of fit on that printer with a tuned profile:

  press  - parts need force to assemble and stay put
  snug   - no wobble, assemble by hand
  slide  - parts slide / rotate freely without play you can feel much
  loose  - clearly free, easy assembly, some play
  pip    - smallest gap that will not fuse when printed in place

They are typical starting points gathered from manufacturer design guides and
common community calibration results, not guarantees.  Every printer + filament
+ slicer profile differs: print the fit-test coupon (Fasteners > Fit Test
Coupon) and save your own calibrated profile.
"""

# id: (label, technology, press, snug, slide, loose, pip, tap_adjust)
PROFILES = {
    'GENERIC_FDM': ("Generic FDM (0.4 nozzle)", 'FDM', 0.00, 0.10, 0.20, 0.35, 0.35, 0.10),
    'PRUSA_MK4': ("Prusa MK4 / MK4S", 'FDM', 0.00, 0.10, 0.20, 0.30, 0.30, 0.10),
    'PRUSA_CORE_ONE': ("Prusa CORE One", 'FDM', 0.00, 0.10, 0.20, 0.30, 0.30, 0.10),
    'PRUSA_XL': ("Prusa XL", 'FDM', 0.00, 0.10, 0.20, 0.30, 0.30, 0.10),
    'PRUSA_MINI': ("Prusa MINI+", 'FDM', 0.00, 0.10, 0.20, 0.30, 0.35, 0.10),
    'PRUSA_MK3': ("Prusa i3 MK3S+", 'FDM', 0.00, 0.10, 0.20, 0.35, 0.35, 0.10),
    'BAMBU_X1': ("Bambu Lab X1 / X1C / X1E", 'FDM', 0.00, 0.08, 0.15, 0.25, 0.25, 0.10),
    'BAMBU_P1': ("Bambu Lab P1S / P1P / P2S", 'FDM', 0.00, 0.08, 0.15, 0.25, 0.25, 0.10),
    'BAMBU_A1': ("Bambu Lab A1 / A1 mini", 'FDM', 0.00, 0.10, 0.18, 0.28, 0.30, 0.10),
    'BAMBU_H2D': ("Bambu Lab H2D / H2S", 'FDM', 0.00, 0.08, 0.15, 0.25, 0.25, 0.10),
    'CREALITY_ENDER3': ("Creality Ender-3 (V2 / S1 / V3 SE)", 'FDM', 0.05, 0.15, 0.25, 0.40, 0.40, 0.15),
    'CREALITY_K1': ("Creality K1 / K1C / K1 Max", 'FDM', 0.00, 0.10, 0.20, 0.30, 0.30, 0.10),
    'CREALITY_K2': ("Creality K2 Plus", 'FDM', 0.00, 0.10, 0.20, 0.30, 0.30, 0.10),
    'VORON': ("Voron 2.4 / Trident", 'FDM', 0.00, 0.08, 0.15, 0.25, 0.25, 0.10),
    'ELEGOO_NEPTUNE4': ("Elegoo Neptune 4 / 4 Pro", 'FDM', 0.00, 0.10, 0.20, 0.35, 0.35, 0.15),
    'ANYCUBIC_KOBRA': ("Anycubic Kobra 2 / 3", 'FDM', 0.00, 0.10, 0.20, 0.35, 0.35, 0.15),
    'SNAPMAKER_U1': ("Snapmaker J1 / U1", 'FDM', 0.00, 0.10, 0.20, 0.30, 0.30, 0.10),
    'GENERIC_RESIN': ("Generic resin (MSLA)", 'RESIN', 0.00, 0.05, 0.10, 0.20, 0.30, 0.05),
    'ELEGOO_SATURN': ("Elegoo Saturn / Mars", 'RESIN', 0.00, 0.05, 0.10, 0.20, 0.30, 0.05),
    'ANYCUBIC_PHOTON': ("Anycubic Photon Mono", 'RESIN', 0.00, 0.05, 0.10, 0.20, 0.30, 0.05),
    'FORMLABS': ("Formlabs Form 3+ / Form 4", 'RESIN', 0.00, 0.05, 0.10, 0.20, 0.30, 0.05),
    'GENERIC_SLS': ("Generic SLS / MJF (PA12)", 'SLS', 0.00, 0.10, 0.20, 0.30, 0.50, 0.05),
}

# id: (label, extra clearance per side mm, density g/cm3)
MATERIALS = {
    'PLA': ("PLA", 0.00, 1.24),
    'PETG': ("PETG", 0.03, 1.27),
    'ABS': ("ABS / ASA", 0.02, 1.05),
    'TPU': ("TPU (flexible)", 0.10, 1.21),
    'PA': ("Nylon / PA-CF", 0.05, 1.10),
    'PC': ("PC", 0.03, 1.20),
    'RESIN': ("Standard resin", 0.00, 1.15),
    'RESIN_TOUGH': ("Tough / ABS-like resin", 0.02, 1.12),
    'PA12': ("PA12 powder (SLS)", 0.00, 1.01),
}

FIT_ORDER = ['press', 'snug', 'slide', 'loose', 'pip']

FIT_LABELS = {
    'INTERFERE': ("Interference", "Parts overlap more than a press fit - they won't go together", 'ERROR',
                  (0.95, 0.15, 0.15)),
    'PRESS': ("Press fit", "Needs force; stays put", 'LOCKED', (1.0, 0.55, 0.1)),
    'SNUG': ("Snug fit", "No wobble, assembles by hand", 'PINNED', (0.95, 0.85, 0.15)),
    'SLIDE': ("Sliding fit", "Slides / rotates freely", 'CHECKMARK', (0.25, 0.85, 0.35)),
    'LOOSE': ("Loose fit", "Free with some play", 'DOT', (0.25, 0.75, 0.95)),
    'GAP': ("Very loose", "More gap than a loose fit - will rattle", 'INFO', (0.45, 0.5, 1.0)),
    'CONTACT': ("Face contact", "Flat faces touching (seated)", 'SNAP_FACE', (0.6, 0.6, 0.6)),
}


def fits_for(profile_id, material_id, custom=None):
    """Return dict with per-side clearances (mm) + metadata."""
    if custom is not None:
        label, tech, press, snug, slide, loose, pip, tap = custom
    else:
        label, tech, press, snug, slide, loose, pip, tap = PROFILES.get(profile_id, PROFILES['GENERIC_FDM'])
    mat = MATERIALS.get(material_id, MATERIALS['PLA'])
    add = mat[1]
    return dict(name=label, tech=tech, material=mat[0], density=mat[2],
                press=press + add, snug=snug + add, slide=slide + add, loose=loose + add,
                pip=pip + add, tap_adjust=tap)


def classify(gap, fits):
    """Fit class for a design gap per side (mm, negative = overlap)."""
    press, snug, slide, loose = fits['press'], fits['snug'], fits['slide'], fits['loose']
    if gap < press - 0.05:
        return 'INTERFERE'
    if gap < (press + snug) / 2.0:
        return 'PRESS'
    if gap < (snug + slide) / 2.0:
        return 'SNUG'
    if gap < (slide + loose) / 2.0:
        return 'SLIDE'
    if gap < loose + (loose - slide):
        return 'LOOSE'
    return 'GAP'


def suggest_gap(fit_class, fits):
    return {'PRESS': fits['press'], 'SNUG': fits['snug'], 'SLIDE': fits['slide'],
            'LOOSE': fits['loose']}[fit_class]


# Common parts people design around: (label, nominal size mm, kind, intended fit)
COMMON_PARTS = [
    ('B608', "608 bearing (Ø22 OD)", 22.0, 'BORE', 'PRESS'),
    ('B625', "625 bearing (Ø16 OD)", 16.0, 'BORE', 'PRESS'),
    ('B623', "623 bearing (Ø10 OD)", 10.0, 'BORE', 'PRESS'),
    ('B6001', "6001 bearing (Ø28 OD)", 28.0, 'BORE', 'PRESS'),
    ('LM8UU', "LM8UU linear bearing (Ø15 OD)", 15.0, 'BORE', 'SNUG'),
    ('ROD8', "Ø8 rod through a printed bushing", 8.0, 'BORE', 'SLIDE'),
    ('NEMA17', "NEMA 17 motor shaft (Ø5)", 5.0, 'BORE', 'SNUG'),
    ('MAG6x3', "Ø6×3 disc magnet", 6.0, 'BORE', 'PRESS'),
    ('MAG8x3', "Ø8×3 disc magnet", 8.0, 'BORE', 'PRESS'),
    ('MAG10x3', "Ø10×3 disc magnet", 10.0, 'BORE', 'PRESS'),
    ('DOWEL3', "Ø3 steel dowel pin", 3.0, 'BORE', 'PRESS'),
    ('DOWEL5', "Ø5 steel dowel pin", 5.0, 'BORE', 'PRESS'),
    ('PIN_PIP', "Print-in-place hinge pin (Ø5)", 5.0, 'BORE', 'PIP'),
]
