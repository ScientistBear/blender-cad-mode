"""CAD Mode - an Onshape-style parametric CAD workspace inside Blender.

Adds "CAD Mode" to the 3D View's mode menu (right under Edit Mode, and also
when the scene is empty).  CAD Mode has a feature list (sketch, extrude,
revolve, fillet, shell, holes, patterns ...), a screw hole tool that sizes
holes from a spec like "M5x8", smoothness that adapts to the size of every
curve, and a fit checker that grades clearances with known 3D printer values.
"""

import bpy

from . import prefs, props, regen, regions, mode, ui, ops, ops_sketch, ops_pick, fitcheck, overlay

_modules = (prefs, props, regen, mode, ui, ops, ops_sketch, ops_pick, fitcheck, overlay)
_keymaps = []


def _register_keymaps():
    kc = bpy.context.window_manager.keyconfigs.addon
    if kc is None:  # background mode
        return
    km = kc.keymaps.new(name="3D View Generic", space_type='VIEW_3D')
    kmi = km.keymap_items.new("cadm.toggle_mode", 'C', 'PRESS', ctrl=True, alt=True)
    _keymaps.append((km, kmi))
    # CAD Mode only (the operators' poll lets the keys through everywhere else)
    km = kc.keymaps.new(name="Object Mode", space_type='EMPTY')
    kmi = km.keymap_items.new("cadm.edit_under_mouse", 'LEFTMOUSE', 'DOUBLE_CLICK')
    _keymaps.append((km, kmi))
    kmi = km.keymap_items.new("cadm.quick_feature", 'E', 'PRESS', shift=True)
    kmi.properties.kind = 'EXTRUDE'
    _keymaps.append((km, kmi))


def _unregister_keymaps():
    for km, kmi in _keymaps:
        try:
            km.keymap_items.remove(kmi)
        except (ReferenceError, RuntimeError):
            pass
    _keymaps.clear()


def register():
    for m in _modules:
        m.register()
    _register_keymaps()


def unregister():
    _unregister_keymaps()
    for m in reversed(_modules):
        m.unregister()
