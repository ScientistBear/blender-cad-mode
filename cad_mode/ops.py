"""Feature operators: add / edit / reorder features, holes, analysis, export."""

import math
import os
import sys
import time
from pathlib import Path

import bmesh
import bpy
from bpy.props import BoolProperty, EnumProperty, IntProperty, StringProperty
from bpy.types import Operator
from bpy_extras.io_utils import ExportHelper

from . import fasteners, mode, ops_sketch, prefs, printers, regen, slicer, units
from .props import FEATURE_KINDS, KIND_LABEL

BODY_KINDS = {'EXTRUDE', 'REVOLVE', 'LOFT', 'SWEEP', 'HOLE', 'PRIMITIVE'}
KIND_DESC = {k[0]: k[2] for k in FEATURE_KINDS}


def _bu(context, mm):
    return units.to_bu(mm, context.scene)


def _sel_parts(context):
    return [o for o in context.selected_objects if o.type == 'MESH' and o.cadm.is_part and not o.cadm.hardware]


def _active_part(context):
    ob = context.active_object
    if ob is not None and ob.type == 'MESH' and ob.cadm.is_part and not ob.cadm.hardware:
        return ob
    return None


def _body_parts(scene):
    return regen.part_objects(scene, hardware=False)


def _sketches_before(sc, idx):
    return [f for f in list(sc.features)[:idx] if f.kind == 'SKETCH']


def _ensure_mode(context):
    if not mode.is_active(context):
        mode.enter(context)
    ops_sketch.leave_sketch(context)


def _active_feature(context):
    sc = context.scene.cadm
    if 0 <= sc.active_index < len(sc.features):
        return sc.features[sc.active_index]
    return None


def _in_view3d(context):
    return context.area is not None and context.area.type == 'VIEW_3D'


class CADM_OT_add_feature(Operator):
    bl_idname = "cadm.add_feature"
    bl_label = "Add Feature"
    bl_options = {'REGISTER', 'UNDO'}

    kind: EnumProperty(items=[(k[0], k[1], k[2]) for k in FEATURE_KINDS])
    variant: StringProperty(options={'SKIP_SAVE'})

    @classmethod
    def description(cls, context, props):
        if props.kind == 'COUPON' and props.variant == 'PIP':
            return "Print-in-place test: rings on pins with growing gaps"
        return KIND_DESC.get(props.kind, "")

    def execute(self, context):
        sc = context.scene.cadm
        need = {'EXTRUDE': 1, 'REVOLVE': 1, 'LOFT': 2, 'SWEEP': 2}.get(self.kind, 0)
        have = sum(1 for g in sc.features if g.kind == 'SKETCH' and not g.suppressed)
        if have < need:
            self.report({'WARNING'}, "Draw a sketch first (Sketch, then click a plane)" if need == 1 else
                        f"{KIND_LABEL[self.kind]} needs two sketches")
            return {'CANCELLED'}
        _ensure_mode(context)
        scene = context.scene
        sc = scene.cadm
        prev = _active_feature(context)
        act = _active_part(context)
        sel = _sel_parts(context)
        kind = self.kind
        f = regen.add_feature(scene, kind)
        idx = sc.active_index
        with regen.suspended():
            sketches = _sketches_before(sc, idx)
            if kind in {'EXTRUDE', 'REVOLVE'}:
                sk = prev if (prev is not None and prev.kind == 'SKETCH') else (sketches[-1] if sketches else None)
                if sk is not None:
                    f.sketch_uid = sk.uid
                f.depth = _bu(context, 10.0)
                if _body_parts(scene) and sk is not None and sk.plane == 'FACE':
                    f.operation = 'ADD'
                    f.target_ob = sk.space_ob
                else:
                    f.operation = 'NEW'
                if sk is None:
                    self.report({'WARNING'}, "Draw a sketch first, then pick it in the feature")
            elif kind in {'LOFT', 'SWEEP'}:
                if len(sketches) >= 2:
                    f.sketch_uid = sketches[-2].uid
                    f.sketch2_uid = sketches[-1].uid
                f.operation = 'NEW'
            elif kind in {'FILLET', 'CHAMFER'}:
                f.target_ob = act or (sel[0] if sel else (_body_parts(scene)[0] if len(_body_parts(scene)) == 1 else None))
                f.radius = _bu(context, 1.0 if kind == 'FILLET' else 0.6)
                f.edge_rule = 'PICKED'
            elif kind == 'SHELL':
                f.target_ob = act or (sel[0] if sel else None)
                f.thickness = _bu(context, 2.0)
                f.remove_rule = 'PZ'
            elif kind in {'PATTERN_LINEAR', 'PATTERN_CIRCULAR', 'MIRROR'}:
                if prev is not None and prev.kind in BODY_KINDS:
                    f.pattern_refs = str(prev.uid)
                elif sel:
                    f.pattern_parts = True
                    for o in sel:
                        f.bool_tools.add().ob = o
                f.distance = _bu(context, 20.0)
                f.distance2 = _bu(context, 20.0)
                if kind == 'PATTERN_CIRCULAR':
                    f.direction = 'Z'
                    f.count = 6
                    f.angle = 2 * math.pi
                    f.center = (0.0, 0.0, 0.0)
            elif kind == 'BOOLEAN':
                if act is not None:
                    f.bool_targets.add().ob = act
                for o in sel:
                    if o is not act:
                        f.bool_tools.add().ob = o
            elif kind == 'PRIMITIVE':
                _prim_defaults(context, f, 'BOX')
            elif kind == 'COUPON':
                f.coupon = 'PIP' if self.variant == 'PIP' else 'FIT'
                f.location = context.scene.cursor.location
                if f.coupon == 'PIP':
                    f.cl_min, f.cl_max, f.cl_step = 0.1, 0.5, 0.05
                    f.coupon_d = 12.0
                else:
                    f.cl_min, f.cl_max, f.cl_step = 0.0, 0.5, 0.05
        regen.regenerate(scene)
        if kind in {'FILLET', 'CHAMFER'} and f.target_ob is not None and _in_view3d(context):
            bpy.ops.cadm.pick('INVOKE_DEFAULT', mode='EDGE')
        if kind in {'EXTRUDE', 'REVOLVE'} and f.sketch_uid and _in_view3d(context):
            bpy.ops.cadm.pick('INVOKE_DEFAULT', mode='REGION', created=True)
        return {'FINISHED'}


def _prim_defaults(context, f, prim):
    f.prim = prim
    f.operation = 'NEW'
    f.size3 = tuple(_bu(context, v) for v in (20.0, 20.0, 10.0))
    f.radius = _bu(context, 10.0)
    f.radius2 = _bu(context, 6.0 if prim == 'TUBE' else 0.0)
    f.height = _bu(context, 20.0)
    f.location = context.scene.cursor.location


class CADM_OT_add_primitive(Operator):
    bl_idname = "cadm.add_primitive"
    bl_label = "Add Primitive"
    bl_description = "Box, cylinder, tube, sphere or cone as a feature (at the 3D cursor)"
    bl_options = {'REGISTER', 'UNDO'}

    prim: EnumProperty(name="Shape", items=[
        ('BOX', "Box", "", 'MESH_CUBE', 0), ('CYLINDER', "Cylinder", "", 'MESH_CYLINDER', 1),
        ('TUBE', "Tube", "", 'MESH_TORUS', 2), ('SPHERE', "Sphere", "", 'MESH_UVSPHERE', 3),
        ('CONE', "Cone", "", 'MESH_CONE', 4)])

    def execute(self, context):
        _ensure_mode(context)
        f = regen.add_feature(context.scene, 'PRIMITIVE')
        with regen.suspended():
            _prim_defaults(context, f, self.prim)
            f.name = regen.unique_name(context.scene.cadm, self.prim.title())
        regen.regenerate(context.scene)
        return {'FINISHED'}


class CADM_OT_hole(Operator):
    bl_idname = "cadm.hole"
    bl_label = "Screw Hole"
    bl_description = "Hole that fits a screw: type a size like M5x8, then click faces to place it"
    bl_options = {'REGISTER', 'UNDO'}

    spec: StringProperty(name="Screw", default="M3x8", description="e.g. M5x8, M5 8mm, M2.5x6")
    head: EnumProperty(name="Head", items=[(a, b, c) for a, b, c in fasteners.HEADS], default='SOCKET')
    hole_type: EnumProperty(name="Type", items=[(a, b, c) for a, b, c in fasteners.HOLE_TYPES],
                            default='CLEARANCE')
    fit: EnumProperty(name="Fit", items=[(a, b, c) for a, b, c in fasteners.FITS], default='NORMAL')
    hole_end: EnumProperty(name="Depth", items=[('SCREW', "Fit Screw", ""), ('THROUGH', "Through All", "")],
                           default='SCREW')
    show_hardware: BoolProperty(name="Show Screws", default=True)
    from_sketch: BoolProperty(name="Use active sketch's points", default=False, options={'SKIP_SAVE'})

    def invoke(self, context, event):
        f = _active_feature(context)
        if f is not None and f.kind == 'SKETCH' and any(e.kind in {'POINT', 'CIRCLE'} for e in f.entities):
            self.from_sketch = True
        return context.window_manager.invoke_props_dialog(self, width=380, title="Screw Hole",
                                                          confirm_text="Place")

    def draw(self, context):
        layout = self.layout
        row = layout.row()
        row.scale_y = 1.4
        row.prop(self, "spec", text="", icon='TOOL_SETTINGS')
        try:
            key, length = fasteners.parse_spec(self.spec)
            length = length or 8.0
            fits = regen.active_fits(context.scene)
            hd = fasteners.design_hole(key, length, self.head, self.hole_type, self.fit, 'PRINTER',
                                       self.hole_end, 10.0, 0.0, 0.5, 0.2, True, True, fits, 1000.0,
                                       tech=fits['tech'])
            box = layout.box()
            box.label(text=f"{key} × {length:g} mm  ·  {fits['name']}", icon='CHECKMARK')
            for ln in hd.lines:
                box.label(text=ln, icon='DOT')
            for w in hd.warnings:
                box.label(text=w, icon='ERROR')
        except fasteners.SpecError as e:
            r = layout.row()
            r.alert = True
            r.label(text=str(e), icon='ERROR')
        col = layout.column()
        col.use_property_split = True
        col.prop(self, "head")
        col.prop(self, "hole_type")
        if self.hole_type in {'CLEARANCE', 'NUT_TRAP'}:
            col.row().prop(self, "fit", expand=True)
        col.prop(self, "hole_end")
        col.prop(self, "show_hardware")
        f = _active_feature(context)
        if f is not None and f.kind == 'SKETCH':
            col.prop(self, "from_sketch")
        if not self.from_sketch:
            layout.label(text="Next: click faces to drop holes, Enter to finish.", icon='MOUSE_LMB')

    def execute(self, context):
        try:
            key, length = fasteners.parse_spec(self.spec)
        except fasteners.SpecError as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        _ensure_mode(context)
        prev = _active_feature(context)
        f = regen.add_feature(context.scene, 'HOLE')
        with regen.suspended():
            f.size = key
            f.screw_length = length or 8.0
            f.fastener = fasteners.format_spec(key, f.screw_length)
            f.head = self.head
            f.hole_type = self.hole_type
            f.fit = self.fit
            f.hole_end = self.hole_end
            f.show_hardware = self.show_hardware
            f.head_pocket = self.hole_type in {'CLEARANCE'}
            f.name = regen.unique_name(context.scene.cadm, f"{key}x{f.screw_length:g} Hole")
            if self.from_sketch and prev is not None and prev.kind == 'SKETCH':
                f.sketch_uid = prev.uid
        regen.regenerate(context.scene)
        if not f.sketch_uid and _in_view3d(context):
            bpy.ops.cadm.pick('INVOKE_DEFAULT', mode='HOLE')
        return {'FINISHED'}


class CADM_OT_regen(Operator):
    bl_idname = "cadm.regen"
    bl_label = "Rebuild All"
    bl_description = "Regenerate every part from the feature list"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        regen.regenerate(context.scene)
        return {'FINISHED'}


class CADM_OT_feature_move(Operator):
    bl_idname = "cadm.feature_move"
    bl_label = "Move Feature"
    bl_description = "Reorder the active feature"
    bl_options = {'REGISTER', 'UNDO'}

    direction: EnumProperty(items=[('UP', "Up", ""), ('DOWN', "Down", "")])

    def execute(self, context):
        sc = context.scene.cadm
        i = sc.active_index
        j = i - 1 if self.direction == 'UP' else i + 1
        if not (0 <= i < len(sc.features) and 0 <= j < len(sc.features)):
            return {'CANCELLED'}
        with regen.suspended():
            sc.features.move(i, j)
            sc.active_index = j
        regen.regenerate(context.scene)
        return {'FINISHED'}


class CADM_OT_feature_delete(Operator):
    bl_idname = "cadm.feature_delete"
    bl_label = "Delete Feature"
    bl_description = "Delete the active feature (and parts only it created)"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        sc = context.scene.cadm
        i = sc.active_index
        if not (0 <= i < len(sc.features)):
            return {'CANCELLED'}
        with regen.suspended():
            uid = sc.features[i].uid
            if sc.sketch_uid == uid:
                sc.sketch_uid = 0
            sc.features.remove(i)
            sc.active_index = min(i, len(sc.features) - 1)
            if sc.rollback >= len(sc.features):
                sc.rollback = -1
        regen.regenerate(context.scene)
        return {'FINISHED'}


def _view3d_override(context):
    if _in_view3d(context):
        return {}
    for area in context.screen.areas if context.screen else []:
        if area.type == 'VIEW_3D':
            for region in area.regions:
                if region.type == 'WINDOW':
                    return dict(area=area, region=region)
    return None


def _show_sidebar(context):
    for area in context.screen.areas if context.screen else []:
        if area.type == 'VIEW_3D':
            area.spaces.active.show_region_ui = True
            area.tag_redraw()


EDIT_MODES = {'FILLET': 'EDGE', 'CHAMFER': 'EDGE', 'SHELL': 'FACE', 'EXTRUDE': 'REGION', 'REVOLVE': 'REGION'}


class CADM_OT_feature_edit(Operator):
    bl_idname = "cadm.feature_edit"
    bl_label = "Edit Feature"
    bl_description = "Edit the active feature in the viewport (sketch, regions, picked edges, hole positions)"

    def execute(self, context):
        f = _active_feature(context)
        if f is None:
            return {'CANCELLED'}
        if f.kind == 'SKETCH':
            return bpy.ops.cadm.sketch_edit('INVOKE_DEFAULT', uid=f.uid)
        how = EDIT_MODES.get(f.kind)
        if f.kind == 'HOLE' and not f.sketch_uid:
            how = 'HOLE'
        _show_sidebar(context)
        if how is None:
            self.report({'INFO'}, f"Change “{f.name}” in the Feature panel")
            return {'FINISHED'}
        ov = _view3d_override(context)
        if ov is None:
            return {'CANCELLED'}
        with context.temp_override(**ov):
            return bpy.ops.cadm.pick('INVOKE_DEFAULT', mode=how)


_CLICK = {'index': -1, 'time': 0.0}


class CADM_OT_feature_click(Operator):
    bl_idname = "cadm.feature_click"
    bl_label = "Feature"
    bl_description = "Click to select, double-click to edit"
    bl_options = {'INTERNAL'}

    index: IntProperty()

    def execute(self, context):
        sc = context.scene.cadm
        if not (0 <= self.index < len(sc.features)):
            return {'CANCELLED'}
        sc.active_index = self.index
        return {'FINISHED'}

    def invoke(self, context, event):
        now = time.monotonic()
        limit = context.preferences.inputs.mouse_double_click_time / 1000.0
        again = (_CLICK['index'] == self.index and now - _CLICK['time'] <= limit) or event.value == 'DOUBLE_CLICK'
        _CLICK.update(index=self.index, time=now)
        if self.execute(context) != {'FINISHED'}:
            return {'CANCELLED'}
        if again:
            _CLICK['index'] = -1
            bpy.ops.cadm.feature_edit()
        return {'FINISHED'}


class CADM_OT_regions_auto(Operator):
    bl_idname = "cadm.regions_auto"
    bl_label = "Use All Regions"
    bl_description = "Forget the picked regions and use every closed area that isn't a hole"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        f = _active_feature(context)
        if f is None or f.kind not in {'EXTRUDE', 'REVOLVE'}:
            return {'CANCELLED'}
        with regen.suspended():
            f.region_pick = False
            f.regions.clear()
        regen.regenerate(context.scene)
        return {'FINISHED'}


class CADM_OT_quick_feature(Operator):
    bl_idname = "cadm.quick_feature"
    bl_label = "Quick Feature"
    bl_description = "Start a feature from the keyboard in CAD Mode"
    bl_options = {'REGISTER', 'UNDO'}

    kind: EnumProperty(items=[('EXTRUDE', "Extrude", ""), ('REVOLVE', "Revolve", ""), ('FILLET', "Fillet", "")])

    @classmethod
    def poll(cls, context):
        return mode.is_active(context) and _in_view3d(context)

    def execute(self, context):
        return bpy.ops.cadm.add_feature('INVOKE_DEFAULT', kind=self.kind)


class CADM_OT_select_part_feature(Operator):
    bl_idname = "cadm.select_part_feature"
    bl_label = "Edit Part's Feature"
    bl_description = "Select the feature that made this part so you can change it"
    bl_options = {'REGISTER'}

    def execute(self, context):
        from .ui import part_creator
        f = part_creator(context, context.active_object)
        if f is None:
            self.report({'WARNING'}, "This part wasn't made by a CAD feature")
            return {'CANCELLED'}
        sc = context.scene.cadm
        sc.active_index = regen.feature_index(sc, f.uid)
        if f.kind == 'SKETCH':
            return bpy.ops.cadm.sketch_edit('INVOKE_DEFAULT', uid=f.uid)
        for area in context.screen.areas if context.screen else []:
            if area.type == 'VIEW_3D':
                area.tag_redraw()
        return {'FINISHED'}


class CADM_OT_rollback(Operator):
    bl_idname = "cadm.rollback"
    bl_label = "Roll Back"
    bl_description = "Show the model as it was at the active feature (new features go there)"
    bl_options = {'REGISTER', 'UNDO'}

    to_end: BoolProperty()

    def execute(self, context):
        sc = context.scene.cadm
        with regen.suspended():
            sc.rollback = -1 if self.to_end else sc.active_index
        regen.regenerate(context.scene)
        return {'FINISHED'}


class CADM_OT_toggle_ref(Operator):
    bl_idname = "cadm.toggle_ref"
    bl_label = "Toggle Feature"
    bl_description = "Include / exclude this feature"
    bl_options = {'REGISTER', 'UNDO'}

    uid: IntProperty()

    def execute(self, context):
        f = _active_feature(context)
        if f is None:
            return {'CANCELLED'}
        refs = regen.parse_refs(f.pattern_refs)
        if self.uid in refs:
            refs.remove(self.uid)
        else:
            refs.append(self.uid)
        f.pattern_refs = ",".join(str(r) for r in refs)
        return {'FINISHED'}


class CADM_OT_bool_from_selection(Operator):
    bl_idname = "cadm.bool_from_selection"
    bl_label = "Use Selection"
    bl_description = "Fill this list from the selected parts"
    bl_options = {'REGISTER', 'UNDO'}

    role: EnumProperty(items=[('TARGET', "Target", ""), ('TOOLS', "Tools", ""), ('PARTS', "Parts", "")])

    def execute(self, context):
        f = _active_feature(context)
        if f is None:
            return {'CANCELLED'}
        act = _active_part(context)
        sel = _sel_parts(context)
        with regen.suspended():
            if self.role == 'TARGET':
                f.bool_targets.clear()
                if act is not None:
                    f.bool_targets.add().ob = act
            else:
                f.bool_tools.clear()
                targets = {r.ob for r in f.bool_targets}
                for o in sel:
                    if self.role == 'PARTS' or o not in targets:
                        f.bool_tools.add().ob = o
        regen.regenerate(context.scene)
        return {'FINISHED'}


class CADM_OT_clear_picks(Operator):
    bl_idname = "cadm.clear_picks"
    bl_label = "Clear"
    bl_description = "Remove all picked positions / edges / faces"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        f = _active_feature(context)
        if f is None:
            return {'CANCELLED'}
        with regen.suspended():
            if f.kind == 'HOLE':
                f.points.clear()
            else:
                f.picks.clear()
        regen.regenerate(context.scene)
        return {'FINISHED'}


class CADM_OT_mass_props(Operator):
    bl_idname = "cadm.mass_props"
    bl_label = "Mass Properties"
    bl_description = "Volume, mass and filament use of the selected parts (all parts if none selected)"

    def execute(self, context):
        scene = context.scene
        parts = _sel_parts(context) or _body_parts(scene)
        if not parts:
            self.report({'WARNING'}, "No parts")
            return {'CANCELLED'}
        fits = regen.active_fits(scene)
        mm = units.mm_per_unit(scene)
        vol = area = 0.0
        lo = [math.inf] * 3
        hi = [-math.inf] * 3
        for ob in parts:
            bm = bmesh.new()
            bm.from_mesh(ob.data)
            bm.transform(ob.matrix_world)
            vol += bm.calc_volume(signed=False)
            area += sum(fc.calc_area() for fc in bm.faces)
            for v in bm.verts:
                for i in range(3):
                    lo[i] = min(lo[i], v.co[i])
                    hi[i] = max(hi[i], v.co[i])
            bm.free()
        vol_mm3 = vol * mm ** 3
        area_mm2 = area * mm ** 2
        cm3 = vol_mm3 / 1000.0
        grams = cm3 * fits['density']
        fil_m = vol_mm3 / (math.pi * 0.875 ** 2) / 1000.0
        size = [(hi[i] - lo[i]) * mm for i in range(3)] if lo[0] < math.inf else None
        lines = [f"{len(parts)} part(s) · {fits['material']}",
                 f"Volume {cm3:.2f} cm³  ·  mass {grams:.1f} g (solid)",
                 f"Area {area_mm2 / 100.0:.1f} cm²",
                 f"Filament Ø1.75: {fil_m:.2f} m (100% infill)"]
        if size is not None:
            lines.append(f"Size {size[0]:.2f} × {size[1]:.2f} × {size[2]:.2f} mm")
        scene.cadm.mass_report = "\n".join(lines)
        self.report({'INFO'}, " | ".join(lines))
        return {'FINISHED'}


class CADM_OT_export_stl(Operator, ExportHelper):
    bl_idname = "cadm.export_stl"
    bl_label = "Export STL for Printing"
    bl_description = "Export the selected parts (or all printable parts) as STL in millimetres"
    filename_ext = ".stl"

    filter_glob: StringProperty(default="*.stl", options={'HIDDEN'})
    batch: BoolProperty(name="One file per part", default=False)
    ascii: BoolProperty(name="ASCII", default=False)

    def execute(self, context):
        scene = context.scene
        parts = _sel_parts(context) or [o for o in _body_parts(scene) if o.visible_get()]
        if not parts:
            self.report({'WARNING'}, "No printable parts")
            return {'CANCELLED'}
        prev_sel = list(context.selected_objects)
        prev_act = context.view_layer.objects.active
        for o in prev_sel:
            o.select_set(False)
        for o in parts:
            o.select_set(True)
        try:
            bpy.ops.wm.stl_export(filepath=self.filepath, export_selected_objects=True,
                                  global_scale=units.mm_per_unit(scene), use_scene_unit=False,
                                  apply_modifiers=True, ascii_format=self.ascii, use_batch=self.batch)
        finally:
            for o in parts:
                o.select_set(False)
            for o in prev_sel:
                o.select_set(True)
            context.view_layer.objects.active = prev_act
        self.report({'INFO'}, f"Exported {len(parts)} part(s) to {self.filepath}")
        return {'FINISHED'}


def _print_parts(context):
    return _sel_parts(context) or [o for o in _body_parts(context.scene) if o.visible_get()]


def _addon_version():
    try:
        import addon_utils
        v = addon_utils.module_bl_info(sys.modules[__package__]).get("version", ())
        return ".".join(str(n) for n in v)
    except (KeyError, AttributeError, TypeError):
        return ""


def _print_meshes(op, context):
    parts = _print_parts(context)
    if not parts:
        op.report({'WARNING'}, "No printable parts")
        return None, None
    meshes = slicer.part_meshes(parts, context.evaluated_depsgraph_get(), units.mm_per_unit(context.scene))
    if not meshes:
        op.report({'WARNING'}, "The parts have no faces to print")
        return None, None
    return parts, meshes


def slicer_folder():
    folder = prefs.pref("export_dir", "")
    if folder:
        return Path(bpy.path.abspath(folder))
    if bpy.data.filepath:
        return Path(bpy.data.filepath).parent
    return slicer.documents_dir() / "CAD Mode"


def orca_command():
    custom = prefs.pref("orca_path", "")
    return slicer.find_orca(bpy.path.abspath(custom) if custom else "")


class CADM_OT_open_in_orca(Operator):
    bl_idname = "cadm.open_in_orca"
    bl_label = "Open in Orca Slicer"
    bl_description = ("Save the selected parts (or all printable parts) as a 3MF in millimetres, "
                      "next to the .blend file, and open it in Orca Slicer")

    def execute(self, context):
        parts, meshes = _print_meshes(self, context)
        if not meshes:
            return {'CANCELLED'}
        if bpy.data.filepath:
            stem = Path(bpy.data.filepath).stem
        else:
            stem = parts[0].name if len(parts) == 1 else context.scene.name
        path = slicer.export_path(slicer_folder(), stem)
        try:
            spread = slicer.write_3mf(path, meshes, _addon_version())
        except OSError as ex:
            self.report({'ERROR'}, f"Couldn't save {path}: {ex}")
            return {'CANCELLED'}
        context.scene.cadm.last_export = str(path)
        note = " (parts overlapped from above, so they're laid out side by side)" if spread else ""
        cmd = orca_command()
        if cmd is None:
            self.report({'WARNING'}, f"Saved {path}. Orca Slicer wasn't found: set where it is in "
                                     "Preferences > Add-ons > CAD Mode")
            return {'FINISHED'}
        if slicer.sandbox_blocks(cmd, path):
            self.report({'WARNING'}, f"Saved {path}, but the Flatpak Orca Slicer can't read that folder. "
                                     "Pick an export folder inside your home folder in the CAD Mode preferences")
            return {'FINISHED'}
        try:
            slicer.launch(cmd, path)
        except OSError as ex:
            self.report({'WARNING'}, f"Saved {path}, but Orca Slicer didn't start: {ex}")
            return {'FINISHED'}
        n = len(meshes)
        self.report({'INFO'}, f"Opening {n} part{'s' if n != 1 else ''} in Orca Slicer: {path}{note}")
        return {'FINISHED'}


class CADM_OT_export_3mf(Operator, ExportHelper):
    bl_idname = "cadm.export_3mf"
    bl_label = "Export 3MF for Printing"
    bl_description = ("Export the selected parts (or all printable parts) as one 3MF in millimetres, "
                      "each part its own object. Orca Slicer, Bambu Studio, PrusaSlicer and Cura read it")
    filename_ext = ".3mf"

    filter_glob: StringProperty(default="*.3mf", options={'HIDDEN'})

    def execute(self, context):
        _parts, meshes = _print_meshes(self, context)
        if not meshes:
            return {'CANCELLED'}
        try:
            spread = slicer.write_3mf(self.filepath, meshes, _addon_version())
        except OSError as ex:
            self.report({'ERROR'}, f"Couldn't save {self.filepath}: {ex}")
            return {'CANCELLED'}
        note = " (overlapping parts laid out side by side)" if spread else ""
        self.report({'INFO'}, f"Exported {len(meshes)} part(s) to {self.filepath}{note}")
        return {'FINISHED'}


class CADM_OT_set_units_mm(Operator):
    bl_idname = "cadm.set_units_mm"
    bl_label = "Use Millimetres (1 unit = 1 mm)"
    bl_description = ("Set the scene to 1 Blender unit = 1 mm like slicers expect. "
                      "Existing objects keep their numbers, so a 2 m cube becomes 2 mm")
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        units.set_mm(context.scene)
        regen.regenerate(context.scene)
        return {'FINISHED'}


class CADM_OT_calc_common(Operator):
    bl_idname = "cadm.calc_common"
    bl_label = "Use Common Part"
    bl_description = "Fill the calculator with a common part and its usual fit"

    def execute(self, context):
        sc = context.scene.cadm
        fits = regen.active_fits(context.scene)
        for key, label, size, _kind, fit in printers.COMMON_PARTS:
            if key == sc.calc_part:
                sc.calc_shaft = size
                gap = fits['pip'] if fit == 'PIP' else printers.suggest_gap(fit, fits)
                sc.calc_hole = round(size + 2 * gap, 3)
                self.report({'INFO'}, f"{label}: hole Ø{sc.calc_hole:.2f} for a {fit.lower()} fit")
        return {'FINISHED'}


class CADM_OT_save_custom_printer(Operator):
    bl_idname = "cadm.save_custom_printer"
    bl_label = "Save Calibrated Printer"
    bl_description = "Store these measured clearances as your own printer profile (kept in Preferences)"

    def execute(self, context):
        from .prefs import get_prefs
        p = get_prefs()
        if p is None:
            self.report({'ERROR'}, "Preferences unavailable (enable the add-on normally)")
            return {'CANCELLED'}
        sc = context.scene.cadm
        fits = regen.active_fits(context.scene)
        c = p.custom_printers.add()
        c.name = sc.cal_name
        c.tech = fits['tech']
        c.press, c.snug, c.slide, c.loose, c.pip = sc.cal_press, sc.cal_snug, sc.cal_slide, sc.cal_loose, sc.cal_pip
        c.tap_adjust = fits['tap_adjust']
        sc.printer_id = f"CUSTOM_{len(p.custom_printers) - 1}"
        context.preferences.is_dirty = True
        regen.regenerate(context.scene)
        self.report({'INFO'}, f"Saved '{c.name}' and selected it")
        return {'FINISHED'}


class CADM_OT_remove_custom_printer(Operator):
    bl_idname = "cadm.remove_custom_printer"
    bl_label = "Remove Profile"
    bl_options = {'INTERNAL'}

    index: IntProperty()

    def execute(self, context):
        from .prefs import get_prefs
        p = get_prefs()
        if p is not None and 0 <= self.index < len(p.custom_printers):
            p.custom_printers.remove(self.index)
            context.preferences.is_dirty = True
        return {'FINISHED'}


classes = (CADM_OT_add_feature, CADM_OT_add_primitive, CADM_OT_hole, CADM_OT_regen, CADM_OT_feature_move,
           CADM_OT_feature_delete, CADM_OT_feature_edit, CADM_OT_feature_click, CADM_OT_regions_auto,
           CADM_OT_quick_feature, CADM_OT_select_part_feature, CADM_OT_rollback,
           CADM_OT_toggle_ref,
           CADM_OT_bool_from_selection, CADM_OT_clear_picks, CADM_OT_mass_props, CADM_OT_export_stl, CADM_OT_open_in_orca, CADM_OT_export_3mf,
           CADM_OT_set_units_mm, CADM_OT_calc_common, CADM_OT_save_custom_printer, CADM_OT_remove_custom_printer)


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
