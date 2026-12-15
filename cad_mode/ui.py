"""CAD Mode interface: toolbar, header menus, feature tree and feature dialogs."""

import math

import bpy
from bpy.types import Menu, Panel, UIList

from . import fasteners, printers, regen, resolution, units
from .mode import CAD_ICON, is_active
from .prefs import pref
from .props import KIND_ICON

BODY_KINDS = {'EXTRUDE', 'REVOLVE', 'LOFT', 'SWEEP', 'HOLE', 'PRIMITIVE'}


def _btn(row, op, icon, text, labels, **props):
    o = row.operator(op, text=text if labels else "", icon=icon)
    for k, v in props.items():
        setattr(o, k, v)
    return o


def _divider(layout):
    """Thin vertical line between tool groups (plain gap on Blender < 4.2)."""
    try:
        layout.separator(factor=1.0, type='LINE')
    except TypeError:
        layout.separator(factor=1.5)


def _toolbar_labels(context):
    """(all labels, key-tool labels): key tools get words when the header is wide enough."""
    if pref('toolbar_labels', False):
        return True, True
    reg = getattr(context, "region", None)
    scale = context.preferences.system.ui_scale
    width = reg.width / scale if reg is not None and reg.width > 1 else 1200
    return False, width >= 900


# ----------------------------------------------------------------------------
# toolbar (tool header row) and header menus
# ----------------------------------------------------------------------------

def draw_toolbar(layout, context):
    sc = context.scene.cadm
    labels, key = _toolbar_labels(context)
    if sc.sketch_uid:
        draw_sketch_toolbar(layout, context, labels, key)
        return
    tool = context.workspace.tools.from_space_view3d_mode('OBJECT', create=False)
    tid = tool.idname if tool else ""
    row = layout.row(align=True)
    for idn, ic, tx in (("builtin.select_box", 'RESTRICT_SELECT_OFF', "Select"),
                        ("builtin.move", 'EMPTY_ARROWS', "Move"),
                        ("builtin.rotate", 'DRIVER_ROTATIONAL_DIFFERENCE', "Rotate"),
                        ("builtin.measure", 'DRIVER_DISTANCE', "Measure")):
        o = row.operator("wm.tool_set_by_id", text=tx if labels else "", icon=ic, depress=(tid == idn))
        o.name = idn
    _divider(layout)
    # create
    row = layout.row(align=True)
    row.operator("cadm.new_sketch", text="Sketch", icon='GREASEPENCIL').plane = 'PICK'
    row.operator_menu_enum("cadm.new_sketch", "plane", text="", icon='DOWNARROW_HLT')
    row = layout.row(align=True)
    _btn(row, "cadm.add_feature", KIND_ICON['EXTRUDE'], "Extrude", key, kind='EXTRUDE')
    for kind, tx in (('REVOLVE', "Revolve"), ('LOFT', "Loft"), ('SWEEP', "Sweep")):
        _btn(row, "cadm.add_feature", KIND_ICON[kind], tx, labels, kind=kind)
    row.operator_menu_enum("cadm.add_primitive", "prim", text="Shape" if labels else "", icon='MESH_CUBE')
    _divider(layout)
    # modify
    row = layout.row(align=True)
    _btn(row, "cadm.add_feature", KIND_ICON['FILLET'], "Fillet", key, kind='FILLET')
    for kind, tx in (('CHAMFER', "Chamfer"), ('SHELL', "Shell")):
        _btn(row, "cadm.add_feature", KIND_ICON[kind], tx, labels, kind=kind)
    layout.operator("cadm.hole", text="Hole", icon=KIND_ICON['HOLE'])
    _divider(layout)
    # repeat / combine
    row = layout.row(align=True)
    for kind, tx in (('PATTERN_LINEAR', "Linear"), ('PATTERN_CIRCULAR', "Circular"),
                     ('MIRROR', "Mirror"), ('BOOLEAN', "Boolean")):
        _btn(row, "cadm.add_feature", KIND_ICON[kind], tx, labels, kind=kind)
    _divider(layout)
    # check / print
    row = layout.row(align=True)
    _btn(row, "cadm.fit_check", 'SNAP_VOLUME', "Fit Check", key)
    _btn(row, "cadm.add_feature", KIND_ICON['COUPON'], "Coupon", labels, kind='COUPON')
    _btn(row, "cadm.mass_props", 'PHYSICS', "Mass", labels)
    _btn(row, "cadm.export_stl", 'EXPORT', "STL", labels)
    _btn(row, "cadm.open_in_orca", 'PLAY', "Orca", key)
    layout.separator_spacer()
    fits = regen.active_fits(context.scene)
    layout.popover("CADM_PT_print_popover", text=f"{fits['name'].split(' (')[0]} · {sc.material}",
                   icon='PREFERENCES')


def draw_sketch_toolbar(layout, context, labels, key=False):
    sc = context.scene.cadm
    f = regen.find_feature(sc, sc.sketch_uid)
    row = layout.row(align=True)
    row.alert = False
    row.operator("cadm.sketch_finish", text="Finish Sketch" if key else "Finish", icon='CHECKMARK')
    row = layout.row(align=True)
    row.operator("cadm.sketch_make", text="Extrude", icon=KIND_ICON['EXTRUDE']).kind = 'EXTRUDE'
    row.operator("cadm.sketch_make", text="Revolve" if key else "", icon=KIND_ICON['REVOLVE']).kind = 'REVOLVE'
    _divider(layout)
    row = layout.row(align=True)
    items = sc.bl_rna.properties['sketch_tool'].enum_items
    for it in items:
        on = sc.sketch_tool == it.identifier
        o = row.operator("cadm.sketch_tool", text=it.name if (labels or (key and on)) else "", icon=it.icon,
                         depress=on)
        o.tool = it.identifier
    _divider(layout)
    row = layout.row(align=True)
    row.prop(sc, "construction_mode", text="", icon='MOD_DASH')
    row.operator("cadm.sketch_toggle_construction", text="", icon='MOD_WIREFRAME')
    row.operator("cadm.sketch_delete", text="", icon='TRASH')
    _divider(layout)
    row = layout.row(align=True)
    row.prop(sc, "snap_grid", text="", icon='SNAP_GRID')
    sub = row.row(align=True)
    sub.ui_units_x = 4
    sub.prop(sc, "snap_step", text="")
    if sc.sketch_tool == 'POLYGON':
        sub = layout.row(align=True)
        sub.ui_units_x = 4
        sub.prop(sc, "poly_sides")
    layout.operator("cadm.view_sketch", text="", icon='VIEW_ORTHO')
    layout.separator_spacer()
    if f is not None:
        layout.label(text=f"Editing {f.name}", icon='GREASEPENCIL')


def draw_header_menus(layout, context):
    layout.menu("VIEW3D_MT_view")
    layout.menu("VIEW3D_MT_select_object")
    layout.menu("CADM_MT_sketch")
    layout.menu("CADM_MT_features")
    layout.menu("CADM_MT_fasteners")
    layout.menu("CADM_MT_analyze")


def part_creator(context, ob):
    """The feature that created a part object (first part of its key)."""
    if ob is None or not ob.cadm.is_part:
        return None
    try:
        uid = int(ob.cadm.part_key.split('.')[0])
    except ValueError:
        return None
    return regen.find_feature(context.scene.cadm, uid)


def draw_context_menu(layout, context):
    """Right-click menu in CAD Mode."""
    sc = context.scene.cadm
    ob = context.active_object
    part = ob if ob is not None and ob.select_get() and ob.cadm.is_part else None
    layout.operator_context = 'INVOKE_DEFAULT'
    if part is not None:
        f = part_creator(context, part)
        if f is not None:
            layout.operator("cadm.select_part_feature", text=f"Edit “{f.name}”",
                            icon=KIND_ICON.get(f.kind, 'DOT'))
        layout.separator()
    layout.operator("cadm.new_sketch", text="Sketch on Plane / Face…", icon='SNAP_FACE').plane = 'PICK'
    layout.menu("CADM_MT_sketch", text="New Sketch", icon='GREASEPENCIL')
    layout.separator()
    layout.operator("cadm.add_feature", text="Extrude…", icon=KIND_ICON['EXTRUDE']).kind = 'EXTRUDE'
    layout.operator("cadm.hole", text="Screw Hole…", icon=KIND_ICON['HOLE'])
    for kind, tx in (('FILLET', "Fillet Edges…"), ('CHAMFER', "Chamfer Edges…"), ('SHELL', "Shell…")):
        layout.operator("cadm.add_feature", text=tx, icon=KIND_ICON[kind]).kind = kind
    layout.separator()
    n_sel = sum(1 for o in context.selected_objects if o.cadm.is_part)
    row = layout.row()
    row.enabled = n_sel >= 1
    row.operator("cadm.fit_check", text="Fit Check Selected" if n_sel >= 2 else "Fit Check Against Touching",
                 icon='SNAP_VOLUME')
    if len(sc.fit_results):
        layout.operator("cadm.fit_clear", text="Clear Fit Colours", icon='X')
    layout.operator("wm.tool_set_by_id", text="Measure", icon='DRIVER_DISTANCE').name = "builtin.measure"
    layout.operator("cadm.mass_props", text="Mass Properties", icon='PHYSICS')
    layout.separator()
    if n_sel:
        layout.operator("object.hide_view_set", text="Hide Selected", icon='HIDE_ON').unselected = False
        layout.operator("object.hide_view_set", text="Isolate Selected", icon='HIDE_OFF').unselected = True
    layout.operator("object.hide_view_clear", text="Show All", icon='HIDE_OFF')
    layout.operator("cadm.export_stl", text="Export STL…", icon='EXPORT')
    layout.operator("cadm.open_in_orca", icon='PLAY')
    layout.separator()
    layout.operator("cadm.toggle_mode", text="Leave CAD Mode", icon='LOOP_BACK')


class CADM_MT_sketch(Menu):
    bl_idname = "CADM_MT_sketch"
    bl_label = "Sketch"

    def draw(self, context):
        layout = self.layout
        for plane, icon, tx in (('TOP', 'AXIS_TOP', "Sketch on Top Plane"), ('FRONT', 'AXIS_FRONT', "Sketch on Front Plane"),
                                ('RIGHT', 'AXIS_SIDE', "Sketch on Right Plane"), ('FACE', 'SNAP_FACE', "Sketch on Face…")):
            layout.operator("cadm.new_sketch", text=tx, icon=icon).plane = plane
        sc = context.scene.cadm
        layout.separator()
        if sc.sketch_uid:
            layout.operator("cadm.sketch_finish", icon='CHECKMARK')
        else:
            layout.operator("cadm.sketch_edit", text="Edit Active Sketch", icon='GREASEPENCIL').uid = 0


class CADM_MT_features(Menu):
    bl_idname = "CADM_MT_features"
    bl_label = "Feature"

    def draw(self, context):
        layout = self.layout
        for kind, tx in (('EXTRUDE', "Extrude"), ('REVOLVE', "Revolve"), ('LOFT', "Loft"), ('SWEEP', "Sweep")):
            layout.operator("cadm.add_feature", text=tx, icon=KIND_ICON[kind]).kind = kind
        layout.separator()
        for kind, tx in (('FILLET', "Fillet"), ('CHAMFER', "Chamfer"), ('SHELL', "Shell")):
            layout.operator("cadm.add_feature", text=tx, icon=KIND_ICON[kind]).kind = kind
        layout.separator()
        for kind, tx in (('PATTERN_LINEAR', "Linear Pattern"), ('PATTERN_CIRCULAR', "Circular Pattern"),
                         ('MIRROR', "Mirror"), ('BOOLEAN', "Boolean")):
            layout.operator("cadm.add_feature", text=tx, icon=KIND_ICON[kind]).kind = kind
        layout.separator()
        layout.operator_menu_enum("cadm.add_primitive", "prim", text="Primitive", icon='MESH_CUBE')
        layout.separator()
        layout.operator("cadm.regen", icon='FILE_REFRESH')


class CADM_MT_fasteners(Menu):
    bl_idname = "CADM_MT_fasteners"
    bl_label = "Fasteners"

    def draw(self, context):
        layout = self.layout
        layout.operator("cadm.hole", text="Screw Hole…", icon=KIND_ICON['HOLE'])
        op = layout.operator("cadm.add_feature", text="Fit Test Coupon", icon=KIND_ICON['COUPON'])
        op.kind = 'COUPON'
        op = layout.operator("cadm.add_feature", text="Print-in-Place Test Coupon", icon='MESH_TORUS')
        op.kind = 'COUPON'
        op.variant = 'PIP'


class CADM_MT_analyze(Menu):
    bl_idname = "CADM_MT_analyze"
    bl_label = "Analyze"

    def draw(self, context):
        layout = self.layout
        layout.operator("cadm.fit_check", icon='SNAP_VOLUME')
        layout.operator("cadm.fit_clear", icon='X')
        layout.separator()
        layout.operator("cadm.mass_props", icon='PHYSICS')
        layout.operator("wm.tool_set_by_id", text="Measure Tool", icon='DRIVER_DISTANCE').name = "builtin.measure"
        layout.separator()
        layout.operator("cadm.open_in_orca", icon='PLAY')
        layout.operator("cadm.export_stl", icon='EXPORT')
        layout.operator("cadm.export_3mf", icon='EXPORT')
        layout.operator("cadm.set_units_mm", icon='DRIVER_DISTANCE')
        layout.separator()
        layout.operator("cadm.toggle_mode", text="Leave CAD Mode", icon='LOOP_BACK')


# ----------------------------------------------------------------------------
# feature tree
# ----------------------------------------------------------------------------

def _num(v):
    t = f"{v:.2f}".rstrip('0').rstrip('.')
    return t if t not in {"-0", ""} else "0"


OP_MARK = {'NEW': "new", 'ADD': "+", 'REMOVE': "−", 'INTERSECT': "∩"}


def feature_summary(scene, f):
    """Short value shown next to a feature in the tree (like Onshape's list)."""
    mm = units.mm_per_unit(scene)
    k = f.kind
    try:
        if k == 'SKETCH':
            n = len(f.entities)
            return str(n)
        if k == 'EXTRUDE':
            d = "thru" if f.extent == 'THROUGH' else f"{_num(f.depth * mm)}"
            return f"{OP_MARK[f.operation]}{d}" if f.operation != 'NEW' else d
        if k == 'REVOLVE':
            return f"{_num(math.degrees(f.angle))}°"
        if k in {'LOFT', 'SWEEP'}:
            return OP_MARK[f.operation]
        if k == 'FILLET':
            return f"R{_num(f.radius * mm)}"
        if k == 'CHAMFER':
            return f"{_num(f.radius * mm)}"
        if k == 'SHELL':
            return f"{_num(f.thickness * mm)}"
        if k == 'HOLE':
            n = len(f.points)
            return f"{f.fastener}" + (f" ×{n}" if n > 1 else "")
        if k == 'PATTERN_LINEAR':
            return f"×{f.count}" + (f"×{f.count2}" if f.count2 > 1 else "")
        if k == 'PATTERN_CIRCULAR':
            return f"×{f.count}"
        if k == 'MIRROR':
            return f.mirror_plane
        if k == 'BOOLEAN':
            return {'UNION': "union", 'DIFFERENCE': "subtract", 'INTERSECT': "intersect"}[f.bool_op]
        if k == 'PRIMITIVE':
            mark = OP_MARK[f.operation] if f.operation != 'NEW' else ""
            return mark + _prim_size(f, mm)
        if k == 'COUPON':
            return "fit" if f.coupon == 'FIT' else "PIP"
    except (KeyError, AttributeError):
        pass
    return ""


def _prim_size(f, mm):
    if f.prim == 'BOX':
        return "×".join(_num(v * mm) for v in f.size3)
    if f.prim == 'SPHERE':
        return f"Ø{_num(2 * f.radius * mm)}"
    return f"Ø{_num(2 * f.radius * mm)}×{_num(f.height * mm)}"


class CADM_UL_features(UIList):
    bl_idname = "CADM_UL_features"

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        sc = data
        rolled = sc.rollback >= 0 and index > sc.rollback
        row = layout.row(align=True)
        row.active = not (item.suppressed or rolled)
        if item.error:
            row.alert = True
        ic = 'ERROR' if item.error else KIND_ICON.get(item.kind, 'DOT')
        split = row.split(factor=0.52, align=True)
        name = split.row(align=True)
        name.alignment = 'LEFT'
        name.operator("cadm.feature_click", text=item.name, icon=ic, emboss=False).index = index
        right = split.row(align=True)
        right.alignment = 'RIGHT'
        val = right.row(align=True)
        val.active = False
        val.label(text="off" if item.suppressed else feature_summary(context.scene, item))
        if index == sc.rollback:
            right.label(text="", icon='TRIA_DOWN_BAR')
        if item.kind == 'SKETCH':
            right.prop(item, "show_sketch", text="", emboss=False,
                       icon='HIDE_OFF' if item.show_sketch else 'HIDE_ON')
        else:
            right.label(text="", icon='BLANK1')
        if index == sc.active_index or item.suppressed:
            right.prop(item, "suppressed", text="", emboss=False,
                       icon='CHECKBOX_DEHLT' if item.suppressed else 'CHECKBOX_HLT')
        else:
            right.label(text="", icon='BLANK1')


class CADM_UL_parts(UIList):
    bl_idname = "CADM_UL_parts"

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        ic = 'TOOL_SETTINGS' if item.cadm.hardware else 'MESH_DATA'
        row.prop(item, "name", text="", emboss=False, icon=ic)
        sel = item.select_get() if item.name in context.view_layer.objects else False
        if sel:
            row.label(text="", icon='RESTRICT_SELECT_OFF')
        row.prop(item, "hide_viewport", text="", emboss=False)

    def filter_items(self, context, data, propname):
        objs = getattr(data, propname)
        names = {o.name for o in context.scene.objects}
        flags = []
        order = []
        for ob in objs:
            ok = ob.type == 'MESH' and ob.cadm.is_part and not ob.cadm.orphan and ob.name in names
            flags.append(self.bitflag_filter_item if ok else 0)
        # bodies first, hardware last
        keyed = sorted(range(len(objs)), key=lambda i: (objs[i].cadm.hardware, objs[i].name))
        order = [0] * len(objs)
        for new_i, old_i in enumerate(keyed):
            order[old_i] = new_i
        return flags, order


class _CADPanel:
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "CAD"

    @classmethod
    def poll(cls, context):
        return is_active(context)


class CADM_PT_features(_CADPanel, Panel):
    bl_idname = "CADM_PT_features"
    bl_label = "Features"
    bl_order = 0

    def draw_header_preset(self, context):
        self.layout.operator("cadm.regen", text="", icon='FILE_REFRESH', emboss=False)

    def draw(self, context):
        layout = self.layout
        sc = context.scene.cadm
        col = layout.column(align=True)
        row = col.row(align=True)
        row.label(text="Origin & planes", icon='EMPTY_AXIS')
        row.prop(sc, "show_planes", text="", icon='HIDE_OFF' if sc.show_planes else 'HIDE_ON', emboss=False)
        row.prop(sc, "show_sketches", text="", icon='GREASEPENCIL', emboss=False)
        layout.template_list("CADM_UL_features", "", sc, "features", sc, "active_index", rows=8)
        row = layout.row(align=True)
        row.operator("cadm.feature_move", text="", icon='TRIA_UP').direction = 'UP'
        row.operator("cadm.feature_move", text="", icon='TRIA_DOWN').direction = 'DOWN'
        row.operator("cadm.feature_edit", text="", icon='GREASEPENCIL')
        row.operator("cadm.feature_delete", text="", icon='TRASH')
        row.separator()
        row.operator("cadm.rollback", text="Roll Back", icon='LOOP_BACK').to_end = False
        if sc.rollback >= 0:
            row.operator("cadm.rollback", text="To End", icon='LOOP_FORWARDS').to_end = True
        if len(sc.features):
            n_err = sum(1 for f in sc.features if f.error)
            row = layout.row()
            if n_err:
                row.alert = True
                row.label(text=f"{n_err} feature(s) failed", icon='ERROR')
            else:
                row.label(text=f"Rebuilt in {regen.last_ms[0]:.0f} ms", icon='CHECKMARK')
        else:
            draw_get_started(layout)


def draw_get_started(layout):
    box = layout.box()
    box.label(text="Start a part", icon='ADD')
    col = box.column(align=True)
    col.scale_y = 1.25
    row = col.row(align=True)
    row.operator("cadm.new_sketch", text="Sketch on Top", icon='GREASEPENCIL').plane = 'TOP'
    row.operator("cadm.new_sketch", text="On Front", icon='AXIS_FRONT').plane = 'FRONT'
    row = col.row(align=True)
    row.operator("cadm.add_primitive", text="Box", icon='MESH_CUBE').prim = 'BOX'
    row.operator("cadm.add_primitive", text="Cylinder", icon='MESH_CYLINDER').prim = 'CYLINDER'
    col.separator()
    op = col.operator("cadm.add_feature", text="Printer Fit Test Coupon", icon=KIND_ICON['COUPON'])
    op.kind = 'COUPON'
    sub = box.column(align=True)
    sub.active = False
    sub.label(text="Then Extrude a sketch, add Holes", icon='INFO')
    sub.label(text="(type a screw like M5x8) and Fillets.", icon='BLANK1')


class CADM_PT_feature(_CADPanel, Panel):
    bl_idname = "CADM_PT_feature"
    bl_label = "Feature"
    bl_order = 1

    @classmethod
    def poll(cls, context):
        sc = context.scene.cadm
        return is_active(context) and 0 <= sc.active_index < len(sc.features)

    def draw_header(self, context):
        sc = context.scene.cadm
        f = sc.features[sc.active_index]
        self.layout.label(text=f.name, icon=KIND_ICON.get(f.kind, 'DOT'))

    def draw_header_preset(self, context):
        sc = context.scene.cadm
        f = sc.features[sc.active_index]
        row = self.layout.row(align=True)
        if f.error:
            row.alert = True
            row.label(text="", icon='ERROR')
        elif f.suppressed:
            row.label(text="", icon='CHECKBOX_DEHLT')
        else:
            row.label(text="", icon='CHECKMARK')

    def draw(self, context):
        sc = context.scene.cadm
        f = sc.features[sc.active_index]
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        if f.error:
            box = layout.box()
            box.alert = True
            for i, line in enumerate(_wrap(f.error, _chars(context))):
                box.label(text=line, icon='ERROR' if i == 0 else 'BLANK1')
        row = layout.row(align=True)
        row.use_property_split = False
        row.prop(f, "name", text="", icon='SORTALPHA')
        if f.kind != 'SKETCH' and (f.kind in {'FILLET', 'CHAMFER', 'SHELL', 'EXTRUDE', 'REVOLVE'}
                                   or (f.kind == 'HOLE' and not f.sketch_uid)):
            row.operator("cadm.feature_edit", text="", icon='RESTRICT_SELECT_OFF')
        DRAW.get(f.kind, lambda *a: None)(layout, context, f)
        if f.info and f.kind not in {'HOLE', 'EXTRUDE', 'REVOLVE'}:
            box = layout.box()
            for line in f.info.split("\n"):
                for j, ln in enumerate(_wrap(line, _chars(context))):
                    box.label(text=ln, icon='INFO' if j == 0 else 'BLANK1')


def _chars(context, pad=56):
    """How many characters of label text fit across the sidebar."""
    reg = getattr(context, "region", None)
    scale = context.preferences.system.ui_scale
    if reg is None or reg.width < 50:
        return 40
    return max(16, int((reg.width - pad * scale) / (6.4 * scale)))


def _wrap(text, width):
    words = text.split()
    lines, cur = [], ""
    for w in words:
        if len(cur) + len(w) + 1 > width and cur:
            lines.append(cur)
            cur = w
        else:
            cur = (cur + " " + w).strip()
    if cur:
        lines.append(cur)
    return lines or [""]


def _op_row(layout, f):
    row = layout.row(align=True)
    row.prop(f, "operation", expand=True)


def _target(layout, f, label="Merge Scope"):
    if f.operation != 'NEW':
        layout.prop(f, "target_ob", text=label)


def d_sketch(layout, context, f):
    sc = context.scene.cadm
    col = layout.column()
    if f.plane == 'FACE':
        col.label(text=f"On a face of {f.space_ob.name if f.space_ob else 'the world'}", icon='SNAP_FACE')
    else:
        col.prop(f, "plane", expand=False)
    col.prop(f, "plane_offset")
    row = layout.row(align=True)
    row.scale_y = 1.3
    if sc.sketch_uid == f.uid:
        row.operator("cadm.sketch_finish", text="Finish Sketch", icon='CHECKMARK')
    else:
        row.operator("cadm.sketch_edit", text="Edit Sketch", icon='GREASEPENCIL').uid = f.uid
    if sc.sketch_uid == f.uid:
        draw_entities(layout, context, f)


def draw_entities(layout, context, f):
    box = layout.box()
    box.label(text="Sketch geometry", icon='OUTLINER_OB_CURVE')
    if not len(f.entities):
        box.label(text="Pick a tool in the toolbar and click in the view.")
        box.label(text="Type numbers while drawing for exact sizes.")
        return
    col = box.column(align=True)
    for i, e in enumerate(f.entities):
        row = col.row(align=True)
        row.prop(e, "select", text="", icon='RESTRICT_SELECT_OFF' if e.select else 'RESTRICT_SELECT_ON',
                 emboss=False)
        label = e.bl_rna.properties['kind'].enum_items[e.kind].name
        if e.construction:
            label += " (construction)"
        row.label(text=f"{label}", icon=e.bl_rna.properties['kind'].enum_items[e.kind].icon)
        row.operator("cadm.sketch_entity_remove", text="", icon='X', emboss=False).index = i
        if e.select:
            sub = col.column(align=True)
            sub.use_property_split = True
            k = e.kind
            if k == 'LINE':
                sub.prop(e, "p1", text="Start")
                sub.prop(e, "p2", text="End")
            elif k == 'RECT':
                sub.prop(e, "p1", text="Center")
                sub.prop(e, "p2", text="Width / Height")
                sub.prop(e, "radius", text="Corner Radius")
                sub.prop(e, "angle")
            elif k == 'CIRCLE':
                sub.prop(e, "p1", text="Center")
                sub.prop(e, "radius")
            elif k == 'ARC':
                sub.prop(e, "p1", text="Center")
                sub.prop(e, "p2", text="Start")
                sub.prop(e, "p3", text="End Direction")
            elif k == 'SLOT':
                sub.prop(e, "p1", text="Center 1")
                sub.prop(e, "p2", text="Center 2")
                sub.prop(e, "radius", text="Half Width")
            elif k == 'POLYGON':
                sub.prop(e, "p1", text="Center")
                sub.prop(e, "radius", text="Corner Radius")
                sub.prop(e, "sides")
                sub.prop(e, "angle")
            elif k == 'POINT':
                sub.prop(e, "p1", text="Position")
            sub.prop(e, "construction")
            col.separator()


def _regions_box(layout, f):
    box = layout.box()
    row = box.row(align=True)
    if f.region_pick:
        n = len(f.regions)
        row.label(text=f"{n} region{'s' if n != 1 else ''} picked", icon='RESTRICT_SELECT_OFF')
        row.operator("cadm.regions_auto", text="Use All", icon='SELECT_SET')
    else:
        row.label(text="All closed areas", icon='SELECT_SET')
    if f.info and "no longer" in f.info:
        sub = box.row()
        sub.alert = True
        sub.label(text=f.info, icon='ERROR')
    r = box.row()
    r.scale_y = 1.2
    r.operator("cadm.feature_edit", text="Click Regions in View", icon='RESTRICT_SELECT_OFF')


def d_extrude(layout, context, f):
    _op_row(layout, f)
    layout.prop(f, "sketch_ref")
    _regions_box(layout, f)
    layout.prop(f, "extent")
    if f.extent != 'THROUGH':
        layout.prop(f, "depth")
    if f.extent == 'TWO_SIDED':
        layout.prop(f, "depth2")
    layout.prop(f, "flip")
    _target(layout, f)


def d_revolve(layout, context, f):
    _op_row(layout, f)
    layout.prop(f, "sketch_ref")
    _regions_box(layout, f)
    layout.prop(f, "axis")
    layout.prop(f, "angle")
    _target(layout, f)


def d_loft(layout, context, f):
    _op_row(layout, f)
    layout.prop(f, "sketch_ref", text="Profile 1")
    layout.prop(f, "sketch2_ref", text="Profile 2")
    _target(layout, f)


def d_sweep(layout, context, f):
    _op_row(layout, f)
    layout.prop(f, "sketch_ref", text="Profile")
    layout.prop(f, "sketch2_ref", text="Path")
    _target(layout, f)


def d_bevel(layout, context, f):
    layout.prop(f, "target_ob", text="Part")
    layout.prop(f, "radius", text="Radius" if f.kind == 'FILLET' else "Distance")
    layout.prop(f, "edge_rule")
    if f.edge_rule == 'PICKED':
        row = layout.row(align=True)
        row.operator("cadm.pick", text=f"Pick Edges ({len(f.picks)})", icon='RESTRICT_SELECT_OFF').mode = 'EDGE'
        row.operator("cadm.clear_picks", text="", icon='X')
    seg = resolution.segments(context.scene, f.radius, 1.5708, round_to=1) if f.kind == 'FILLET' else 1
    if f.kind == 'FILLET':
        layout.label(text=f"{seg} segments per 90° (print smoothness)", icon='MOD_SMOOTH')


def d_shell(layout, context, f):
    layout.prop(f, "target_ob", text="Part")
    layout.prop(f, "thickness")
    layout.prop(f, "remove_rule")
    if f.remove_rule == 'PICKED':
        row = layout.row(align=True)
        row.operator("cadm.pick", text=f"Pick Faces ({len(f.picks)})", icon='SNAP_FACE').mode = 'FACE'
        row.operator("cadm.clear_picks", text="", icon='X')
    layout.prop(f, "shell_outward")


def _section(layout, title, icon):
    box = layout.box()
    box.label(text=title, icon=icon)
    col = box.column()
    return col


def d_hole(layout, context, f):
    layout.use_property_split = False
    # screw ---------------------------------------------------------------
    col = _section(layout, "Screw", 'TOOL_SETTINGS')
    row = col.row(align=True)
    row.scale_y = 1.4
    row.prop(f, "fastener", text="")
    if f.spec_error:
        r = col.row()
        r.alert = True
        r.label(text=f.spec_error, icon='ERROR')
    row = col.row(align=True)
    row.prop(f, "size", text="")
    row.prop(f, "screw_length", text="Length")
    col.prop(f, "head", text="")
    # hole ----------------------------------------------------------------
    col = _section(layout, "Hole", KIND_ICON['HOLE'])
    col.prop(f, "hole_type", text="")
    if f.hole_type in {'CLEARANCE', 'NUT_TRAP'}:
        row = col.row(align=True)
        row.prop(f, "fit", expand=True)
        col.prop(f, "sizing", text="")
    grid = col.grid_flow(columns=2, even_columns=True, align=False)
    if f.hole_type != 'NUT_TRAP' and f.head != 'NONE':
        grid.prop(f, "head_pocket", text="Head pocket")
    grid.prop(f, "show_hardware", text="Show screw")
    if f.hole_type in {'TAPPED', 'INSERT', 'THREADED'}:
        grid.prop(f, "entry_chamfer", text="Chamfer")
    sub = col.column(align=True)
    sub.use_property_split = True
    sub.prop(f, "hole_end", text="Depth")
    if f.hole_end == 'CUSTOM':
        sub.prop(f, "hole_depth", text="Hole Depth")
    if f.head_pocket or f.hole_type == 'NUT_TRAP':
        sub.prop(f, "recess", text="Recess")
    if f.hole_type in {'TAPPED', 'INSERT', 'THREADED'}:
        sub.prop(f, "grip", text="Clamped")
    if f.hole_type == 'INSERT':
        sub.prop(f, "insert_d", text="Insert Ø")
        sub.prop(f, "insert_len", text="Insert Length")
    sub.prop(f, "extra_depth", text="Extra Depth")
    # placement -----------------------------------------------------------
    col = _section(layout, "Placement", 'SNAP_FACE_CENTER')
    row = col.row(align=True)
    row.scale_y = 1.3
    n = len(f.points)
    row.operator("cadm.pick", text=f"Place on Faces  ({n})" if n else "Click Faces to Place",
                 icon='RESTRICT_SELECT_OFF').mode = 'HOLE'
    row.operator("cadm.clear_picks", text="", icon='X')
    col.prop(f, "sketch_ref", text="Sketch")
    col.prop(f, "target_ob", text="Cut")
    # fit report ----------------------------------------------------------
    if f.info:
        fits = regen.active_fits(context.scene)
        col = _section(layout, f"{fits['name'].split(' (')[0]} · {fits['material']}", 'PREFERENCES')
        for line in f.info.split("\n"):
            ic = 'DOT'
            if "→" in line:
                verdict = line.split("→")[-1].strip()
                for key, (lab, _d, icon, _c) in printers.FIT_LABELS.items():
                    if lab == verdict:
                        ic = icon
            if line.startswith("⚠"):
                ic = 'ERROR'
                line = line[1:].strip()
            for j, ln in enumerate(_wrap(line, _chars(context, 64))):
                r = col.row()
                r.alert = ic == 'ERROR'
                r.label(text=ln, icon=ic if j == 0 else 'BLANK1')


def _ref_checklist(layout, context, f):
    sc = context.scene.cadm
    idx = regen.feature_index(sc, f.uid)
    refs = set(regen.parse_refs(f.pattern_refs))
    col = layout.column(align=True)
    col.use_property_split = False
    any_ = False
    for g in list(sc.features)[:max(idx, 0)]:
        if g.kind in BODY_KINDS:
            any_ = True
            col.operator("cadm.toggle_ref", text=g.name, icon=KIND_ICON[g.kind],
                         depress=(g.uid in refs)).uid = g.uid
    if not any_:
        col.label(text="No earlier extrude / hole / … to repeat")


def _parts_list(layout, f):
    col = layout.column(align=True)
    col.use_property_split = False
    for r in f.bool_tools:
        if r.ob is not None:
            col.label(text=r.ob.name, icon='MESH_DATA')
    col.operator("cadm.bool_from_selection", text="Use Selected Parts", icon='RESTRICT_SELECT_OFF').role = 'PARTS'
    if not len(f.bool_tools):
        col.label(text="(none = all parts)")


def d_pattern(layout, context, f):
    layout.prop(f, "pattern_parts")
    if f.pattern_parts:
        _parts_list(layout, f)
    else:
        _ref_checklist(layout, context, f)
    if f.kind == 'PATTERN_LINEAR':
        layout.prop(f, "direction")
        layout.prop(f, "distance")
        layout.prop(f, "count")
        layout.separator()
        layout.prop(f, "direction2")
        layout.prop(f, "distance2")
        layout.prop(f, "count2")
    else:
        layout.prop(f, "direction", text="Axis")
        layout.prop(f, "center")
        layout.prop(f, "count")
        layout.prop(f, "angle", text="Total Angle")


def d_mirror(layout, context, f):
    layout.prop(f, "pattern_parts", text="Mirror Parts")
    if f.pattern_parts:
        _parts_list(layout, f)
        layout.prop(f, "merge_mirror")
    else:
        _ref_checklist(layout, context, f)
    layout.prop(f, "mirror_plane")


def d_boolean(layout, context, f):
    row = layout.row(align=True)
    row.prop(f, "bool_op", expand=True)
    col = layout.column(align=True)
    col.use_property_split = False
    col.label(text="Targets (kept):")
    for r in f.bool_targets:
        col.label(text=r.ob.name if r.ob else "—", icon='MESH_DATA')
    col.operator("cadm.bool_from_selection", text="Active Part → Target", icon='RESTRICT_SELECT_OFF').role = 'TARGET'
    col.separator()
    col.label(text="Tools:")
    for r in f.bool_tools:
        col.label(text=r.ob.name if r.ob else "—", icon='MESH_DATA')
    col.operator("cadm.bool_from_selection", text="Other Selected → Tools", icon='RESTRICT_SELECT_OFF').role = 'TOOLS'
    layout.prop(f, "keep_tools")


def d_primitive(layout, context, f):
    row = layout.row(align=True)
    row.prop(f, "prim", expand=True)
    _op_row(layout, f)
    if f.prim == 'BOX':
        layout.prop(f, "size3")
    elif f.prim == 'SPHERE':
        layout.prop(f, "radius")
    else:
        layout.prop(f, "radius", text="Radius" if f.prim != 'CONE' else "Bottom Radius")
        if f.prim in {'TUBE', 'CONE'}:
            layout.prop(f, "radius2", text="Inner Radius" if f.prim == 'TUBE' else "Top Radius")
        layout.prop(f, "height")
    layout.prop(f, "location")
    layout.prop(f, "rotation")
    layout.prop(f, "centered")
    _target(layout, f)


def d_coupon(layout, context, f):
    row = layout.row(align=True)
    row.prop(f, "coupon", expand=True)
    layout.prop(f, "coupon_d", text="Peg Ø" if f.coupon == 'FIT' else "Size")
    col = layout.column(align=True)
    col.prop(f, "cl_min", text="Gap From")
    col.prop(f, "cl_max", text="To")
    col.prop(f, "cl_step", text="Step")
    layout.prop(f, "location")


DRAW = {
    'SKETCH': d_sketch, 'EXTRUDE': d_extrude, 'REVOLVE': d_revolve, 'LOFT': d_loft, 'SWEEP': d_sweep,
    'FILLET': d_bevel, 'CHAMFER': d_bevel, 'SHELL': d_shell, 'HOLE': d_hole, 'PATTERN_LINEAR': d_pattern,
    'PATTERN_CIRCULAR': d_pattern, 'MIRROR': d_mirror, 'BOOLEAN': d_boolean, 'PRIMITIVE': d_primitive,
    'COUPON': d_coupon,
}


class CADM_PT_parts(_CADPanel, Panel):
    bl_idname = "CADM_PT_parts"
    bl_label = "Parts"
    bl_order = 2

    def draw(self, context):
        layout = self.layout
        sc = context.scene.cadm
        layout.template_list("CADM_UL_parts", "", bpy.data, "objects", sc, "active_part", rows=4)
        row = layout.row(align=True)
        row.operator("cadm.mass_props", text="Mass", icon='PHYSICS')
        row.operator("cadm.export_stl", text="STL", icon='EXPORT')
        row.operator("cadm.open_in_orca", text="Orca", icon='PLAY')
        if sc.mass_report:
            box = layout.box()
            for line in sc.mass_report.split("\n"):
                box.label(text=line)


def draw_print_settings(layout, context):
    sc = context.scene.cadm
    scene = context.scene
    col = layout.column()
    col.prop(sc, "printer", text="")
    col.prop(sc, "material", text="")
    fits = regen.active_fits(scene)
    box = col.box()
    box.label(text="Design gap per side for each fit:", icon='DRIVER_DISTANCE')
    grid = box.grid_flow(columns=2, align=True)
    for key, label in (('press', "Press"), ('snug', "Snug"), ('slide', "Sliding"), ('loose', "Loose"),
                       ('pip', "Print-in-place ≥")):
        grid.label(text=label)
        grid.label(text=f"{fits[key]:.2f} mm")
    box.label(text="Typical values - calibrate with a coupon.", icon='INFO')
    col.separator()
    col.label(text="Print smoothness (auto polygon count)", icon='MOD_SMOOTH')
    col.prop(sc, "quality", text="")
    if sc.quality == 'CUSTOM':
        col.prop(sc, "chord_tol")
        col.prop(sc, "max_facet_angle")
    box = col.box()
    for d in (3.0, 10.0, 50.0):
        n, chord, dev = resolution.facet_report(scene, d)
        box.label(text=f"Ø{d:g}: {n} sides, facet {chord:.2f}, error {dev * 1000:.1f} µm")
    tol, _ang = resolution.quality_values(scene)
    box.label(text=f"Max error {tol * 1000:.0f} µm - far below a 0.1 mm layer", icon='CHECKMARK')
    if not units.is_mm_scene(scene):
        r = col.row()
        r.alert = True
        r.operator("cadm.set_units_mm", icon='ERROR')


class CADM_PT_print(_CADPanel, Panel):
    bl_idname = "CADM_PT_print"
    bl_label = "Printer & Smoothness"
    bl_order = 3
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        draw_print_settings(self.layout, context)


class CADM_PT_print_popover(Panel):
    bl_idname = "CADM_PT_print_popover"
    bl_label = "Printer"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'HEADER'
    bl_ui_units_x = 14

    def draw(self, context):
        draw_print_settings(self.layout, context)


class CADM_PT_fit(_CADPanel, Panel):
    bl_idname = "CADM_PT_fit"
    bl_label = "Fit Check"
    bl_order = 4

    def draw(self, context):
        layout = self.layout
        sc = context.scene.cadm
        fits = regen.active_fits(context.scene)
        row = layout.row(align=True)
        row.scale_y = 1.3
        row.operator("cadm.fit_check", text="Check Selected Parts", icon='SNAP_VOLUME')
        row.operator("cadm.fit_clear", text="", icon='X')
        if len(sc.fit_results):
            layout.prop(sc, "show_heatmap")
        for r in sc.fit_results:
            box = layout.box()
            lab, desc, icon, _col = printers.FIT_LABELS.get(r.verdict, ("?", "", 'QUESTION', None))
            head = box.row()
            if r.verdict == 'INTERFERE':
                head.alert = True
            head.label(text=f"{r.a} ↔ {r.b}", icon=icon)
            box.label(text=f"{lab}: {desc}")
            if r.overlap_volume > 0:
                box.label(text=f"Overlap {r.overlap_depth:.3f} mm deep, {r.overlap_volume:.2f} mm³",
                          icon='ERROR' if r.verdict == 'INTERFERE' else 'INFO')
            if r.gap >= 0:
                box.label(text=f"Tightest gap {r.gap:.3f} mm per side ({2 * r.gap:.3f} on Ø)")
            box.label(text="Print in place: " + ("won't fuse" if r.pip_ok else f"may fuse (< {fits['pip']:.2f})"),
                      icon='CHECKMARK' if r.pip_ok else 'ERROR')
            for line in r.detail.split("\n"):
                for ln in (_wrap(line, _chars(context, 70)) if line else []):
                    box.label(text=ln, icon='BLANK1')

        layout.separator()
        box = layout.box()
        box.label(text="Fit calculator", icon='DRIVER_DISTANCE')
        col = box.column(align=True)
        col.prop(sc, "calc_shaft")
        col.prop(sc, "calc_hole")
        gap = (sc.calc_hole - sc.calc_shaft) / 2.0
        cls = printers.classify(gap, fits)
        lab = printers.FIT_LABELS[cls]
        r = box.row()
        r.alert = cls == 'INTERFERE'
        r.label(text=f"{gap:+.3f}/side → {lab[0]}", icon=lab[2])
        box.label(text="Suggested hole for this shaft:")
        grid = box.grid_flow(columns=2, align=True)
        for key, nm in (('PRESS', "Press"), ('SNUG', "Snug"), ('SLIDE', "Sliding"), ('LOOSE', "Loose")):
            grid.label(text=nm)
            grid.label(text=f"Ø{sc.calc_shaft + 2 * printers.suggest_gap(key, fits):.2f}")
        box.prop(sc, "calc_part", text="")
        box.operator("cadm.calc_common", text="Use Common Part", icon='IMPORT')

        layout.separator()
        box = layout.box()
        box.label(text="Calibrate from your coupon", icon='MESH_GRID')
        col = box.column(align=True)
        col.prop(sc, "cal_name")
        for a in ("cal_press", "cal_snug", "cal_slide", "cal_loose", "cal_pip"):
            col.prop(sc, a)
        box.operator("cadm.save_custom_printer", icon='FILE_TICK')


classes = (CADM_MT_sketch, CADM_MT_features, CADM_MT_fasteners, CADM_MT_analyze, CADM_UL_features,
           CADM_UL_parts, CADM_PT_features, CADM_PT_feature, CADM_PT_parts, CADM_PT_print,
           CADM_PT_print_popover, CADM_PT_fit)


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
