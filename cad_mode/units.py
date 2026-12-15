"""Unit helpers.

Internally every length the add-on stores is in Blender units (BU) so that
Blender's own unit display works.  Fastener tables and printer tolerances are
written in millimetres, so they go through these helpers.
"""

import bpy


def mm_per_unit(scene=None):
    """How many millimetres one Blender unit is in this scene."""
    if scene is None:
        scene = bpy.context.scene
    us = scene.unit_settings
    if us.system == 'NONE':
        # Unitless scenes: treat 1 unit as 1 mm (the usual CAD / slicer convention).
        return 1.0
    return us.scale_length * 1000.0


def to_bu(mm, scene=None):
    return mm / mm_per_unit(scene)


def to_mm(bu, scene=None):
    return bu * mm_per_unit(scene)


def is_mm_scene(scene):
    us = scene.unit_settings
    return us.system == 'METRIC' and abs(us.scale_length - 0.001) < 1e-9 and us.length_unit == 'MILLIMETERS'


def set_mm(scene):
    """1 Blender unit = 1 mm, lengths shown in mm (what slicers expect)."""
    us = scene.unit_settings
    us.system = 'METRIC'
    us.scale_length = 0.001
    us.length_unit = 'MILLIMETERS'
    for win in bpy.context.window_manager.windows:
        for area in win.screen.areas:
            if area.type == 'VIEW_3D':
                sp = area.spaces.active
                sp.clip_start = 0.1
                sp.clip_end = max(sp.clip_end, 10000.0)


def fmt(mm, digits=2):
    s = f"{mm:.{digits}f}"
    if '.' in s:
        s = s.rstrip('0').rstrip('.')
    return s + " mm"
