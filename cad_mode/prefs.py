"""Add-on preferences: layout options and calibrated printer profiles."""

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, FloatProperty, StringProperty
from bpy.types import AddonPreferences, PropertyGroup


def get_prefs():
    try:
        return bpy.context.preferences.addons[__package__].preferences
    except (KeyError, AttributeError):
        return None


def pref(name, default):
    p = get_prefs()
    return getattr(p, name, default) if p is not None else default


class CADM_CustomPrinter(PropertyGroup):
    name: StringProperty(name="Name", default="My printer")
    tech: EnumProperty(name="Technology", items=[('FDM', "FDM", ""), ('RESIN', "Resin", ""), ('SLS', "SLS", "")])
    press: FloatProperty(name="Press", default=0.0, precision=3)
    snug: FloatProperty(name="Snug", default=0.1, precision=3)
    slide: FloatProperty(name="Slide", default=0.2, precision=3)
    loose: FloatProperty(name="Loose", default=0.3, precision=3)
    pip: FloatProperty(name="Print-in-Place", default=0.3, precision=3)
    tap_adjust: FloatProperty(name="Self-Tap Adjust", default=0.1, precision=3)


class CADM_Prefs(AddonPreferences):
    bl_idname = __package__

    tree_left: BoolProperty(name="Feature list on the left", default=True,
                            description="Move the sidebar to the left in CAD Mode, like a CAD feature tree")
    hide_toolbar: BoolProperty(name="Hide tool column in CAD Mode", default=True,
                               description="The CAD toolbar above the viewport replaces the left tool column")
    toolbar_labels: BoolProperty(name="Toolbar labels", default=False,
                                 description="Show text next to the toolbar icons")
    auto_mm: BoolProperty(name="Millimetres for new CAD scenes", default=True,
                          description="Switch an empty scene to 1 unit = 1 mm when entering CAD Mode")
    cad_edges: BoolProperty(name="Show sharp edges (CAD look)", default=True,
                            description="Draw part outlines and sharp edges while in CAD Mode")
    custom_printers: CollectionProperty(type=CADM_CustomPrinter)

    def draw(self, context):
        col = self.layout.column()
        col.prop(self, "tree_left")
        col.prop(self, "hide_toolbar")
        col.prop(self, "toolbar_labels")
        col.prop(self, "auto_mm")
        col.prop(self, "cad_edges")
        col.separator()
        col.label(text="Calibrated printers (per-side clearance in mm):")
        for i, c in enumerate(self.custom_printers):
            box = col.box()
            row = box.row()
            row.prop(c, "name", text="")
            row.prop(c, "tech", text="")
            row.operator("cadm.remove_custom_printer", text="", icon='X').index = i
            row = box.row(align=True)
            for a in ("press", "snug", "slide", "loose", "pip"):
                row.prop(c, a)
        if not self.custom_printers:
            col.label(text="None yet - use CAD Mode > Print > Calibrate", icon='INFO')


classes = (CADM_CustomPrinter, CADM_Prefs)


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
