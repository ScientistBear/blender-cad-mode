"""Data model: scene-level feature list (the "Part Studio"), sketches, parts."""

import bpy
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty, FloatProperty, FloatVectorProperty,
                       IntProperty, PointerProperty, StringProperty)
from bpy.types import PropertyGroup

from . import fasteners, printers

_guard = {'busy': False}


def upd(self, context):
    """Any parameter change: regenerate soon (debounced)."""
    from . import regen
    regen.schedule(self.id_data)


def upd_redraw(self, context):
    from . import overlay
    overlay.tag_redraw()


FEATURE_KINDS = [
    ('SKETCH', "Sketch", "2D profile on a plane or face", 'GREASEPENCIL', 0),
    ('EXTRUDE', "Extrude", "Push a sketch region into a solid", 'MOD_SOLIDIFY', 1),
    ('REVOLVE', "Revolve", "Spin a sketch region around an axis", 'MOD_SCREW', 2),
    ('LOFT', "Loft", "Blend between two sketch profiles", 'SURFACE_NSURFACE', 3),
    ('SWEEP', "Sweep", "Move a profile along a sketched path", 'CON_FOLLOWPATH', 4),
    ('FILLET', "Fillet", "Round edges", 'SPHERECURVE', 5),
    ('CHAMFER', "Chamfer", "Bevel edges flat", 'MOD_BEVEL', 6),
    ('SHELL', "Shell", "Hollow a part to a wall thickness", 'MOD_THICKNESS', 7),
    ('HOLE', "Hole", "Screw hole from a fastener size like M5x8", 'PROP_CON', 8),
    ('PATTERN_LINEAR', "Linear Pattern", "Repeat features in a row or grid", 'MOD_ARRAY', 9),
    ('PATTERN_CIRCULAR', "Circular Pattern", "Repeat features around an axis", 'DRIVER_ROTATIONAL_DIFFERENCE', 10),
    ('MIRROR', "Mirror", "Mirror features or parts", 'MOD_MIRROR', 11),
    ('BOOLEAN', "Boolean", "Union / subtract / intersect parts", 'MOD_BOOLEAN', 12),
    ('PRIMITIVE', "Primitive", "Box, cylinder, tube, sphere or cone", 'MESH_CUBE', 13),
    ('COUPON', "Fit Test Coupon", "Printable clearance test for your printer", 'MESH_GRID', 14),
]
KIND_ICON = {k[0]: k[3] for k in FEATURE_KINDS}
KIND_LABEL = {k[0]: k[1] for k in FEATURE_KINDS}

OPERATIONS = [
    ('NEW', "New", "Create a new part", 'ADD', 0),
    ('ADD', "Add", "Merge into existing part(s)", 'SELECT_EXTEND', 1),
    ('REMOVE', "Remove", "Cut away from existing part(s)", 'SELECT_SUBTRACT', 2),
    ('INTERSECT', "Intersect", "Keep only the overlap", 'SELECT_INTERSECT', 3),
]

ENTITY_KINDS = [
    ('LINE', "Line", "", 'IPO_LINEAR', 0),
    ('RECT', "Rectangle", "", 'MESH_PLANE', 1),
    ('CIRCLE', "Circle", "", 'MESH_CIRCLE', 2),
    ('ARC', "Arc", "", 'SMOOTHCURVE', 3),
    ('SLOT', "Slot", "", 'MESH_CAPSULE', 4),
    ('POLYGON', "Polygon", "", 'SEQ_CHROMA_SCOPE', 5),
    ('POINT', "Point", "", 'LAYER_ACTIVE', 6),
]


class CADM_Vec(PropertyGroup):
    co: FloatVectorProperty(name="Position", size=3, subtype='TRANSLATION', unit='LENGTH', update=upd)
    no: FloatVectorProperty(name="Direction", size=3, subtype='DIRECTION', default=(0.0, 0.0, 1.0), update=upd)


class CADM_ObjRef(PropertyGroup):
    ob: PointerProperty(type=bpy.types.Object, update=upd)


class CADM_Entity(PropertyGroup):
    kind: EnumProperty(items=ENTITY_KINDS, update=upd)
    p1: FloatVectorProperty(name="P1", size=2, subtype='XYZ', unit='LENGTH', update=upd)
    p2: FloatVectorProperty(name="P2", size=2, subtype='XYZ', unit='LENGTH', update=upd)
    p3: FloatVectorProperty(name="P3", size=2, subtype='XYZ', unit='LENGTH', update=upd)
    radius: FloatProperty(name="Radius", min=0.0, subtype='DISTANCE', unit='LENGTH', update=upd)
    sides: IntProperty(name="Sides", default=6, min=3, max=64, update=upd)
    angle: FloatProperty(name="Rotation", subtype='ANGLE', update=upd)
    construction: BoolProperty(name="Construction", description="Reference geometry, not part of the profile",
                               update=upd)
    select: BoolProperty(name="Selected", update=upd_redraw)


def _sketch_items(self, context):
    sc = self.id_data.cadm
    items = [('0', "—", "No sketch", 'BLANK1', 0)]
    for f in sc.features:
        if f.kind == 'SKETCH':
            items.append((str(f.uid), f.name, "", 'GREASEPENCIL', f.uid))
    _sketch_items.cache = items
    return items


def _get_sketch(self):
    return self.sketch_uid


def _set_sketch(self, v):
    self.sketch_uid = v


def _get_sketch2(self):
    return self.sketch2_uid


def _set_sketch2(self, v):
    self.sketch2_uid = v


def _is_part(self, ob):
    return ob.type == 'MESH' and ob.cadm.is_part


def _is_body_part(self, ob):
    return ob.type == 'MESH' and ob.cadm.is_part and not ob.cadm.hardware


def _upd_fastener(self, context):
    if _guard['busy']:
        return
    try:
        key, length = fasteners.parse_spec(self.fastener)
    except fasteners.SpecError as e:
        self.spec_error = str(e)
        return
    self.spec_error = ""
    _guard['busy'] = True
    try:
        self.size = key
        if length is not None:
            self.screw_length = length
    finally:
        _guard['busy'] = False
    upd(self, context)


def _upd_size(self, context):
    if not _guard['busy']:
        _guard['busy'] = True
        try:
            self.fastener = fasteners.format_spec(self.size, self.screw_length)
            self.spec_error = ""
        finally:
            _guard['busy'] = False
    upd(self, context)


def _upd_operation(self, context):
    # Cutting from a face sketch should go into the material by default.
    if self.kind == 'EXTRUDE' and self.operation == 'REMOVE':
        sc = self.id_data.cadm
        sk = next((f for f in sc.features if f.uid == self.sketch_uid), None)
        if sk is not None and sk.plane == 'FACE' and not self.flip:
            self.flip = True
            return
    upd(self, context)


class CADM_Feature(PropertyGroup):
    uid: IntProperty()
    name: StringProperty(name="Name")
    kind: EnumProperty(items=FEATURE_KINDS)
    suppressed: BoolProperty(name="Suppressed", description="Skip this feature", update=upd)
    error: StringProperty()
    info: StringProperty()
    space_ob: PointerProperty(type=bpy.types.Object, description="Part this feature's coordinates are attached to",
                              update=upd)

    # common body operation
    operation: EnumProperty(name="Operation", items=OPERATIONS, default='NEW', update=_upd_operation)
    target_ob: PointerProperty(type=bpy.types.Object, name="Merge Scope", poll=_is_body_part,
                               description="Part to add to / cut from (empty = every part it touches)", update=upd)

    # sketch
    plane: EnumProperty(name="Plane", items=[
        ('TOP', "Top", "XY plane", 'AXIS_TOP', 0),
        ('FRONT', "Front", "XZ plane", 'AXIS_FRONT', 1),
        ('RIGHT', "Right", "YZ plane", 'AXIS_SIDE', 2),
        ('FACE', "Face", "On a part face", 'SNAP_FACE', 3),
    ], default='TOP', update=upd)
    plane_offset: FloatProperty(name="Offset", subtype='DISTANCE', unit='LENGTH', update=upd)
    origin: FloatVectorProperty(size=3, subtype='TRANSLATION', unit='LENGTH', update=upd)
    xdir: FloatVectorProperty(size=3, subtype='DIRECTION', default=(1, 0, 0), update=upd)
    normal: FloatVectorProperty(size=3, subtype='DIRECTION', default=(0, 0, 1), update=upd)
    entities: CollectionProperty(type=CADM_Entity)
    active_entity: IntProperty()
    show_sketch: BoolProperty(name="Show", default=True, update=upd_redraw)

    # extrude / revolve / loft / sweep
    sketch_uid: IntProperty()
    sketch_ref: EnumProperty(name="Sketch", items=_sketch_items, get=_get_sketch, set=_set_sketch, update=upd)
    sketch2_uid: IntProperty()
    sketch2_ref: EnumProperty(name="Second Sketch", items=_sketch_items, get=_get_sketch2, set=_set_sketch2,
                              update=upd)
    extent: EnumProperty(name="End", items=[
        ('BLIND', "Blind", "Fixed depth"),
        ('SYMMETRIC', "Symmetric", "Depth split evenly to both sides"),
        ('TWO_SIDED', "Two Sides", "Separate depth for each side"),
        ('THROUGH', "Through All", "Cut through everything"),
    ], default='BLIND', update=upd)
    depth: FloatProperty(name="Depth", default=10.0, min=0.0, subtype='DISTANCE', unit='LENGTH', update=upd)
    depth2: FloatProperty(name="Second Depth", default=5.0, min=0.0, subtype='DISTANCE', unit='LENGTH', update=upd)
    flip: BoolProperty(name="Flip", description="Opposite direction", update=upd)
    region_pick: BoolProperty(name="Picked Regions",
                              description="Use only the sketch regions you clicked (off: every closed area "
                                          "that isn't a hole)", update=upd)
    regions: CollectionProperty(type=CADM_Vec, description="A point inside each picked sketch region")
    axis: EnumProperty(name="Axis", items=[
        ('U', "Sketch Horizontal", "Sketch's horizontal axis through its origin"),
        ('V', "Sketch Vertical", "Sketch's vertical axis through its origin"),
        ('LINE', "Construction Line", "First construction line in the sketch"),
    ], default='V', update=upd)
    angle: FloatProperty(name="Angle", default=6.283185307, min=0.0, max=6.283185307, subtype='ANGLE', update=upd)

    # hole
    fastener: StringProperty(name="Screw", default="M3x8", description="Screw size and length, e.g. M5x8 or M5 8mm",
                             update=_upd_fastener)
    spec_error: StringProperty()
    size: EnumProperty(name="Size", items=[(s, s, "") for s in fasteners.SIZES], default='M3', update=_upd_size)
    screw_length: FloatProperty(name="Length (mm)", default=8.0, min=1.0, max=500.0, precision=1,
                                description="Screw length in mm (under the head; overall for countersunk)",
                                update=_upd_size)
    head: EnumProperty(name="Head", items=[(a, b, c) for a, b, c in fasteners.HEADS], default='SOCKET', update=upd)
    hole_type: EnumProperty(name="Type", items=[(a, b, c) for a, b, c in fasteners.HOLE_TYPES],
                            default='CLEARANCE', update=upd)
    head_pocket: BoolProperty(name="Head Pocket", default=True,
                              description="Counterbore / countersink so the head sits in the part", update=upd)
    fit: EnumProperty(name="Fit", items=[(a, b, c) for a, b, c in fasteners.FITS], default='NORMAL', update=upd)
    sizing: EnumProperty(name="Sizing", items=[
        ('PRINTER', "Printer-Tuned", "Clearances from the selected printer's fit table"),
        ('ISO', "ISO Standard", "ISO 273 / DIN 974 machining sizes"),
    ], default='PRINTER', update=upd)
    hole_end: EnumProperty(name="Depth", items=[
        ('SCREW', "Fit Screw", "Deep enough for the screw length"),
        ('THROUGH', "Through All", "All the way through"),
        ('CUSTOM', "Custom", "Your own depth"),
    ], default='SCREW', update=upd)
    hole_depth: FloatProperty(name="Hole Depth (mm)", default=10.0, min=0.1, precision=2, update=upd)
    grip: FloatProperty(name="Clamped Thickness (mm)", default=0.0, min=0.0, precision=2,
                        description="Thickness of the part(s) the screw passes through before reaching this hole",
                        update=upd)
    extra_depth: FloatProperty(name="Extra Depth (mm)", default=0.5, min=0.0, precision=2,
                               description="Room below the screw tip", update=upd)
    recess: FloatProperty(name="Head Recess (mm)", default=0.2, min=0.0, precision=2,
                          description="How far below the surface the head sits", update=upd)
    entry_chamfer: BoolProperty(name="Entry Chamfer", default=True, update=upd)
    insert_d: FloatProperty(name="Insert Hole Ø (mm)", default=0.0, min=0.0, precision=2,
                            description="0 = use the table", update=upd)
    insert_len: FloatProperty(name="Insert Length (mm)", default=0.0, min=0.0, precision=2,
                              description="0 = use the table", update=upd)
    show_hardware: BoolProperty(name="Show Screws", default=True,
                                description="Add screw bodies (hardware, not exported) to check the fit",
                                update=upd)
    points: CollectionProperty(type=CADM_Vec)
    active_point: IntProperty()

    # fillet / chamfer / shell
    radius: FloatProperty(name="Radius", default=1.0, min=0.0, subtype='DISTANCE', unit='LENGTH', update=upd)
    edge_rule: EnumProperty(name="Edges", items=[
        ('PICKED', "Picked Edges", "Edges you clicked"),
        ('ALL', "All Sharp Edges", ""),
        ('CONVEX', "Outside Edges", "Convex edges only"),
        ('CONCAVE', "Inside Edges", "Concave edges only"),
        ('PARALLEL_Z', "Vertical Edges", "Edges parallel to Z"),
        ('FACE_PZ', "Top Face Edges", "Edges around faces pointing +Z"),
        ('FACE_NZ', "Bottom Face Edges", "Edges around faces pointing -Z"),
    ], default='PICKED', update=upd)
    picks: CollectionProperty(type=CADM_Vec)
    thickness: FloatProperty(name="Wall", default=2.0, min=0.01, subtype='DISTANCE', unit='LENGTH', update=upd)
    remove_rule: EnumProperty(name="Open Faces", items=[
        ('PICKED', "Picked Faces", ""),
        ('PZ', "Top", "Topmost faces pointing +Z"),
        ('NZ', "Bottom", "Lowest faces pointing -Z"),
        ('NONE', "None (closed)", "Hollow inside, no opening"),
    ], default='PZ', update=upd)
    shell_outward: BoolProperty(name="Outward", description="Grow the wall outward", update=upd)

    # patterns / mirror
    pattern_refs: StringProperty(name="Features", description="Feature ids to repeat", update=upd)
    pattern_parts: BoolProperty(name="Pattern Parts", description="Repeat whole parts instead of features",
                                update=upd)
    count: IntProperty(name="Count", default=3, min=1, max=500, update=upd)
    count2: IntProperty(name="Count 2", default=1, min=1, max=500, update=upd)
    direction: EnumProperty(name="Direction", items=[('X', "X", ""), ('Y', "Y", ""), ('Z', "Z", "")],
                            default='X', update=upd)
    direction2: EnumProperty(name="Direction 2", items=[('X', "X", ""), ('Y', "Y", ""), ('Z', "Z", "")],
                             default='Y', update=upd)
    distance: FloatProperty(name="Spacing", default=10.0, subtype='DISTANCE', unit='LENGTH', update=upd)
    distance2: FloatProperty(name="Spacing 2", default=10.0, subtype='DISTANCE', unit='LENGTH', update=upd)
    center: FloatVectorProperty(name="Center", size=3, subtype='TRANSLATION', unit='LENGTH', update=upd)
    mirror_plane: EnumProperty(name="Mirror Plane", items=[
        ('YZ', "Right (YZ)", "Mirror across X"), ('XZ', "Front (XZ)", "Mirror across Y"),
        ('XY', "Top (XY)", "Mirror across Z")], default='YZ', update=upd)
    merge_mirror: BoolProperty(name="Merge", default=True, description="Merge mirrored parts with the originals",
                               update=upd)

    # boolean
    bool_op: EnumProperty(name="Operation", items=[
        ('UNION', "Union", "", 'SELECT_EXTEND', 0), ('DIFFERENCE', "Subtract", "", 'SELECT_SUBTRACT', 1),
        ('INTERSECT', "Intersect", "", 'SELECT_INTERSECT', 2)], default='DIFFERENCE', update=upd)
    bool_targets: CollectionProperty(type=CADM_ObjRef)
    bool_tools: CollectionProperty(type=CADM_ObjRef)
    keep_tools: BoolProperty(name="Keep Tools", update=upd)

    # primitive
    prim: EnumProperty(name="Shape", items=[
        ('BOX', "Box", "", 'MESH_CUBE', 0), ('CYLINDER', "Cylinder", "", 'MESH_CYLINDER', 1),
        ('TUBE', "Tube", "", 'MESH_TORUS', 2), ('SPHERE', "Sphere", "", 'MESH_UVSPHERE', 3),
        ('CONE', "Cone", "", 'MESH_CONE', 4)], default='BOX', update=upd)
    size3: FloatVectorProperty(name="Size", size=3, default=(20.0, 20.0, 10.0), min=0.0, subtype='XYZ_LENGTH',
                               unit='LENGTH', update=upd)
    radius2: FloatProperty(name="Inner / Top Radius", default=3.0, min=0.0, subtype='DISTANCE', unit='LENGTH',
                           update=upd)
    height: FloatProperty(name="Height", default=10.0, min=0.0, subtype='DISTANCE', unit='LENGTH', update=upd)
    location: FloatVectorProperty(name="Location", size=3, subtype='TRANSLATION', unit='LENGTH', update=upd)
    rotation: FloatVectorProperty(name="Rotation", size=3, subtype='EULER', update=upd)
    centered: BoolProperty(name="Centered", description="Center on the location (else sit on it)", update=upd)

    # coupon
    coupon: EnumProperty(name="Coupon", items=[
        ('FIT', "Peg & Holes", "Plate with graded holes plus a peg: find press / snug / sliding fits"),
        ('PIP', "Print-in-Place", "Captive rings on pins: find the smallest gap that doesn't fuse"),
    ], default='FIT', update=upd)
    coupon_d: FloatProperty(name="Peg Ø (mm)", default=10.0, min=2.0, max=40.0, update=upd)
    cl_min: FloatProperty(name="From (mm)", default=0.0, min=-0.2, max=2.0, precision=2, update=upd)
    cl_max: FloatProperty(name="To (mm)", default=0.5, min=0.0, max=3.0, precision=2, update=upd)
    cl_step: FloatProperty(name="Step (mm)", default=0.05, min=0.01, max=1.0, precision=2, update=upd)


class CADM_FitResult(PropertyGroup):
    label: StringProperty()
    a: StringProperty()
    b: StringProperty()
    gap: FloatProperty()
    overlap_depth: FloatProperty()
    overlap_volume: FloatProperty()
    contact: BoolProperty()
    verdict: StringProperty()
    pip_ok: BoolProperty()
    detail: StringProperty()


def _printer_items(self, context):
    items = [(k, v[0], f"{v[1]} - slide {v[4]:.2f} / pip {v[6]:.2f} mm per side") for k, v in
             printers.PROFILES.items()]
    try:
        from .prefs import get_prefs
        p = get_prefs()
        if p:
            for i, c in enumerate(p.custom_printers):
                items.append((f"CUSTOM_{i}", c.name + " (calibrated)", "Your calibrated profile"))
    except Exception:
        pass
    _printer_items.cache = items
    return items


def _get_printer(self):
    ids = [i[0] for i in _printer_items(self, None)]
    try:
        return ids.index(self.printer_id)
    except ValueError:
        return 0


def _set_printer(self, v):
    ids = [i[0] for i in _printer_items(self, None)]
    self.printer_id = ids[v] if 0 <= v < len(ids) else 'GENERIC_FDM'
    upd(self, None)


def _upd_active_part(self, context):
    try:
        ob = bpy.data.objects[self.active_part]
    except IndexError:
        return
    if context is None or ob.name not in context.view_layer.objects:
        return
    for o in context.selected_objects:
        o.select_set(False)
    if not ob.hide_get():
        ob.select_set(True)
    context.view_layer.objects.active = ob


class CADM_Scene(PropertyGroup):
    mode_active: BoolProperty(name="CAD Mode")
    ui_state: StringProperty()
    features: CollectionProperty(type=CADM_Feature)
    active_index: IntProperty(name="Active Feature", update=upd_redraw)
    rollback: IntProperty(name="Rollback", default=-1, min=-1, update=upd)
    uid_counter: IntProperty(default=0)
    part_counter: IntProperty(default=0)
    active_part: IntProperty(update=_upd_active_part)
    mass_report: StringProperty()
    last_export: StringProperty()

    # sketching
    sketch_uid: IntProperty(description="Sketch being edited (0 = none)")
    sketch_tool: EnumProperty(name="Sketch Tool", items=[
        ('SELECT', "Select", "Select and drag sketch geometry", 'RESTRICT_SELECT_OFF', 0),
        ('LINE', "Line", "Line chain (L)", 'IPO_LINEAR', 1),
        ('RECT', "Corner Rectangle", "Rectangle from two corners (R)", 'MESH_PLANE', 2),
        ('CRECT', "Center Rectangle", "Rectangle from its center", 'PIVOT_BOUNDBOX', 3),
        ('CIRCLE', "Circle", "Circle from center (C)", 'MESH_CIRCLE', 4),
        ('ARC', "Arc", "Center, start, end (A)", 'SMOOTHCURVE', 5),
        ('SLOT', "Slot", "Slot from two centers and a width (O)", 'MESH_CAPSULE', 6),
        ('POLYGON', "Polygon", "Regular polygon (G)", 'SEQ_CHROMA_SCOPE', 7),
        ('POINT', "Point", "Point - hole positions (P)", 'LAYER_ACTIVE', 8),
    ], default='SELECT')
    snap_grid: BoolProperty(name="Grid Snap", default=True, description="Snap to the sketch grid (hold Ctrl to toggle)")
    snap_step: FloatProperty(name="Grid", default=1.0, min=0.001, subtype='DISTANCE', unit='LENGTH')
    poly_sides: IntProperty(name="Sides", default=6, min=3, max=64)
    construction_mode: BoolProperty(name="Construction", description="New sketch geometry is construction geometry")

    # resolution
    quality: EnumProperty(name="Print Smoothness", items=[
        ('DRAFT', "Draft", "0.05 mm deviation, 10° facets"),
        ('STANDARD', "Standard", "0.02 mm deviation, 6° facets"),
        ('FINE', "Fine", "0.01 mm deviation, 4° facets - invisible on FDM prints"),
        ('ULTRA', "Ultra", "0.005 mm deviation, 2° facets - resin / SLA"),
        ('CUSTOM', "Custom", "Your own tolerance"),
    ], default='FINE', update=upd)
    chord_tol: FloatProperty(name="Max Deviation (mm)", default=0.01, min=0.0005, max=1.0, precision=4, update=upd)
    max_facet_angle: FloatProperty(name="Max Facet Angle (°)", default=4.0, min=0.25, max=45.0, update=upd)

    # printer
    printer_id: StringProperty(default='PRUSA_MK4')
    printer: EnumProperty(name="Printer", items=_printer_items, get=_get_printer, set=_set_printer)
    material: EnumProperty(name="Material", items=[(k, v[0], f"+{v[1]:.2f} mm per side") for k, v in
                                                   printers.MATERIALS.items()], default='PLA', update=upd)

    # fit check results + calculator
    fit_results: CollectionProperty(type=CADM_FitResult)
    show_heatmap: BoolProperty(name="Show Fit Colors", default=True, update=upd_redraw)
    calc_shaft: FloatProperty(name="Shaft / Pin Ø (mm)", default=8.0, min=0.0, precision=3)
    calc_hole: FloatProperty(name="Hole Ø (mm)", default=8.4, min=0.0, precision=3)
    calc_part: EnumProperty(name="Common Part", items=[(a, b, "") for a, b, *_ in printers.COMMON_PARTS])
    cal_press: FloatProperty(name="Press", default=0.0, precision=3)
    cal_snug: FloatProperty(name="Snug", default=0.1, precision=3)
    cal_slide: FloatProperty(name="Slide", default=0.2, precision=3)
    cal_loose: FloatProperty(name="Loose", default=0.3, precision=3)
    cal_pip: FloatProperty(name="Print-in-Place", default=0.3, precision=3)
    cal_name: StringProperty(name="Name", default="My printer")

    # display
    show_planes: BoolProperty(name="Planes", default=True, update=upd_redraw)
    show_sketches: BoolProperty(name="Sketches", default=True, update=upd_redraw)


class CADM_Object(PropertyGroup):
    is_part: BoolProperty()
    part_key: StringProperty()
    hardware: BoolProperty(name="Hardware", description="Bought part (screw, nut) - not exported for printing")
    orphan: BoolProperty()


classes = (CADM_Vec, CADM_ObjRef, CADM_Entity, CADM_Feature, CADM_FitResult, CADM_Scene, CADM_Object)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.Scene.cadm = PointerProperty(type=CADM_Scene)
    bpy.types.Object.cadm = PointerProperty(type=CADM_Object)


def unregister():
    del bpy.types.Object.cadm
    del bpy.types.Scene.cadm
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
