"""Viewport picking: place holes on faces, pick fillet edges / shell faces,
choose a face to sketch on."""

import math

import bmesh
import bpy
from bpy.props import BoolProperty, EnumProperty
from bpy.types import Operator
from bpy_extras import view3d_utils
from mathutils import Matrix, Vector
from mathutils.geometry import intersect_line_plane

from . import geom, mode, overlay, regen, regions, units
from . import sketchgeom as sg
from .ops_sketch import (DIGITS, NAV_EVENTS, bu_to_display, region_under_mouse, start_editing, to_sketch,
                         typed_to_bu)

PICK = {
    'running': False,
    'mode': None,
    'hover': None,       # world-space preview: dict(kind=..., data=...)
    'picked': [],        # world segments of already picked edges / face outlines
    'points': [],        # world points of placed holes
    'label': "",
    'mouse': None,
    'kind': None,        # feature kind being edited
    'regions': [],       # world triangles of picked sketch regions
    'sketch_lines': [],  # world segments of the sketch being picked from
    'num': "",           # typed value while picking regions
}

OP_KEYS = {'N': 'NEW', 'A': 'ADD', 'R': 'REMOVE', 'I': 'INTERSECT'}


def _snapshot(f):
    return dict(region_pick=f.region_pick, regions=[tuple(p.co) for p in f.regions], depth=f.depth,
                angle=f.angle, flip=f.flip, operation=f.operation, sketch_uid=f.sketch_uid, extent=f.extent)


def _restore(f, snap):
    with regen.suspended():
        f.region_pick = snap['region_pick']
        f.regions.clear()
        for co in snap['regions']:
            f.regions.add().co = co
        for k in ('depth', 'angle', 'flip', 'operation', 'sketch_uid', 'extent'):
            setattr(f, k, snap[k])


def pickable_sketches(scene, f):
    """Sketches whose regions a feature can use: its own first, then visible earlier ones."""
    sc = scene.cadm
    idx = regen.feature_index(sc, f.uid)
    out = []
    own = regen.find_feature(sc, f.sketch_uid)
    if own is not None:
        out.append(own)
    for g in list(sc.features)[:idx]:
        if g.kind == 'SKETCH' and not g.suppressed and g.show_sketch and g is not own:
            out.append(g)
    return out


def ray_part(context, region, rv3d, mouse, allow_hardware=False):
    """Ray cast into CAD parts (skips hardware so you can click into holes)."""
    scene = context.scene
    dg = context.evaluated_depsgraph_get()
    o = view3d_utils.region_2d_to_origin_3d(region, rv3d, mouse)
    d = view3d_utils.region_2d_to_vector_3d(region, rv3d, mouse)
    start = o
    for _ in range(12):
        hit, loc, nrm, idx, ob, mat = scene.ray_cast(dg, start, d)
        if not hit:
            return None
        if ob is not None and ob.cadm.is_part and (allow_hardware or not ob.cadm.hardware):
            return ob, loc, nrm.normalized(), idx
        start = loc + d * 1e-4
    return None


def face_frame(ob, loc, nrm):
    """Grid frame on the hit face, in the part's design space."""
    inv = ob.matrix_world.inverted()
    p = inv @ loc
    n = (ob.matrix_world.to_3x3().transposed() @ nrm).normalized()
    x = Vector((1, 0, 0)) if abs(n.x) < 0.9 else Vector((0, 1, 0))
    x = (x - n * x.dot(n)).normalized()
    y = n.cross(x)
    o = n * p.dot(n)  # design origin projected onto the face plane
    return p, n, o, x, y


class CADM_OT_pick(Operator):
    bl_idname = "cadm.pick"
    bl_label = "Pick in Viewport"
    bl_description = "Click in the viewport (Enter / right-click to finish)"
    bl_options = {'REGISTER'}

    mode: EnumProperty(items=[('HOLE', "Place Holes", ""), ('EDGE', "Pick Edges", ""), ('FACE', "Pick Faces", ""),
                              ('SKETCH_FACE', "Sketch on Face", ""), ('REGION', "Pick Regions", "")])
    created: BoolProperty(options={'SKIP_SAVE'}, description="The feature was just added (Esc removes it)")

    def invoke(self, context, event):
        if PICK['running']:
            return {'CANCELLED'}
        sc = context.scene.cadm
        self.uid = 0
        self.saved_rollback = None
        if self.mode != 'SKETCH_FACE':
            f = self.feature(context)
            if f is None:
                self.report({'WARNING'}, "Select a feature first")
                return {'CANCELLED'}
            self.uid = f.uid
            if self.mode in {'EDGE', 'FACE'}:
                # show the part as it is just before this feature, so its edges can be picked
                idx = regen.feature_index(sc, f.uid)
                self.saved_rollback = sc.rollback
                if idx > 0:
                    sc.rollback = idx - 1
                if f.target_ob is None:
                    parts = regen.part_objects(context.scene, hardware=False)
                    act = context.view_layer.objects.active
                    if act is not None and act in parts:
                        f.target_ob = act
                    elif len(parts) == 1:
                        f.target_ob = parts[0]
                regen.regenerate(context.scene)
                self.build_edges(context, f)
            if self.mode == 'HOLE':
                self.cache_hole(context, f)
            if self.mode == 'REGION':
                if f.kind not in {'EXTRUDE', 'REVOLVE'}:
                    return {'CANCELLED'}
                if regen.find_feature(sc, f.sketch_uid) is None and not pickable_sketches(context.scene, f):
                    self.report({'WARNING'}, "Draw a sketch first")
                    return {'CANCELLED'}
                self.snap = _snapshot(f)
        PICK.update(running=True, mode=self.mode, hover=None, label="", picked=[], points=[], regions=[],
                    sketch_lines=[], num="", kind=(self.feature(context).kind if self.uid else None))
        self.refresh_picked(context)
        context.window_manager.modal_handler_add(self)
        context.workspace.status_text_set(self.status())
        return {'RUNNING_MODAL'}

    def status(self):
        return {
            'HOLE': "Click faces to place holes · Ctrl: no grid snap · Backspace: undo last · Enter/Right-click: done",
            'EDGE': "Click edges to fillet (click again to remove) · Enter/Right-click: done",
            'FACE': "Click faces to open (click again to remove) · Enter/Right-click: done",
            'SKETCH_FACE': "Click a plane or a flat face of a part to sketch on it · Esc: cancel",
            'REGION': "Click sketch regions (click again to remove) · type a value + Enter · F: flip · "
                      "N/A/R/I: new/add/remove/intersect · Enter: done · Esc: cancel",
        }[self.mode]

    def feature(self, context):
        sc = context.scene.cadm
        if self.uid:
            return regen.find_feature(sc, self.uid)
        if 0 <= sc.active_index < len(sc.features):
            return sc.features[sc.active_index]
        return None

    # -- edge data for hover -------------------------------------------------------
    def build_edges(self, context, f):
        self.edge_data = None
        ob = f.target_ob
        if ob is None or self.mode != 'EDGE':
            return
        bm = bmesh.new()
        bm.from_mesh(ob.data)
        bm.normal_update()
        sharp = regen.sharp_edges(bm)
        M = ob.matrix_world
        segs = [(M @ e.verts[0].co, M @ e.verts[1].co) for e in sharp]
        self.edge_data = (bm, sharp, segs, M)

    def chain_world(self, ei):
        bm, sharp, segs, M = self.edge_data
        chain = regen.edge_chain(sharp[ei], set(sharp))
        return [(M @ e.verts[0].co, M @ e.verts[1].co) for e in chain], chain

    def refresh_picked(self, context):
        f = self.feature(context)
        PICK['picked'] = []
        PICK['points'] = []
        if f is None:
            return
        S = sg.space_matrix(f)
        if self.mode == 'HOLE':
            PICK['points'] = [(S @ Vector(p.co), (S.to_3x3() @ Vector(p.no)).normalized()) for p in f.points]
        elif self.mode == 'EDGE' and getattr(self, 'edge_data', None):
            bm, sharp, segs, M = self.edge_data
            inv = M.inverted()
            sset = set(sharp)
            out = []
            for p in f.picks:
                lp = inv @ (S @ Vector(p.co))
                best, bd = None, None
                for e in sharp:
                    d = regen._dist_point_seg(lp, e.verts[0].co, e.verts[1].co)
                    if bd is None or d < bd:
                        best, bd = e, d
                if best is not None:
                    for e in regen.edge_chain(best, sset):
                        out.append((M @ e.verts[0].co, M @ e.verts[1].co))
            PICK['picked'] = out
        elif self.mode == 'FACE':
            PICK['points'] = [(S @ Vector(p.co), Vector((0, 0, 1))) for p in f.picks]
        elif self.mode == 'REGION':
            scene = context.scene
            sk = regen.find_feature(scene.cadm, f.sketch_uid)
            PICK['regions'] = []
            PICK['sketch_lines'] = []
            if sk is not None:
                arr = regions.get(scene, sk)
                M = sg.sketch_world(sk)
                ids, _missing = regions.picked_faces(arr, f)
                tris = []
                for fid in ids:
                    for tri in arr.face_tris(arr.faces[fid]):
                        tris += [tuple(M @ Vector((x, y, 0.0))) for x, y in tri]
                PICK['regions'] = tris
                Sk = sg.space_matrix(sk)
                PICK['sketch_lines'] = [tuple(Sk @ Vector(p)) for p in overlay.sketch_lines(scene, sk)]
        overlay.tag_redraw()

    # -- finish ------------------------------------------------------------------
    def done(self, context, cancelled=False):
        sc = context.scene.cadm
        if self.saved_rollback is not None:
            sc.rollback = self.saved_rollback
        if self.mode == 'REGION':
            f = self.feature(context)
            if f is not None and cancelled:
                if self.created:
                    with regen.suspended():
                        i = regen.feature_index(sc, f.uid)
                        sc.features.remove(i)
                        sc.active_index = max(0, min(i - 1, len(sc.features) - 1))
                    self.report({'INFO'}, "Cancelled")
                else:
                    _restore(f, self.snap)
            elif f is not None and self.created:
                # like Onshape: a sketch is hidden once a feature has used it
                sk = regen.find_feature(sc, f.sketch_uid)
                if sk is not None:
                    sk.show_sketch = False
            PICK.update(regions=[], sketch_lines=[], num="", kind=None)
        if getattr(self, 'edge_data', None):
            self.edge_data[0].free()
            self.edge_data = None
        PICK.update(running=False, hover=None, picked=[], points=[], label="")
        context.workspace.status_text_set(None)
        regen.regenerate(context.scene)
        overlay.tag_redraw()
        return {'CANCELLED'} if cancelled else {'FINISHED'}

    def modal(self, context, event):
        if event.type in NAV_EVENTS:
            return {'PASS_THROUGH'}
        if self.mode == 'REGION' and event.value == 'PRESS':
            r = self.region_keys(context, event)
            if r is not None:
                return r
        if event.value == 'PRESS' and event.type in {'RET', 'NUMPAD_ENTER', 'RIGHTMOUSE', 'ESC'}:
            if self.mode == 'HOLE' and event.type == 'ESC':
                f = self.feature(context)
                if f is not None and not len(f.points) and not f.sketch_uid:
                    self.report({'INFO'}, "No holes placed - the Hole feature stays in the list")
            return self.done(context)
        if self.mode != 'SKETCH_FACE' and self.feature(context) is None:
            return self.done(context, True)
        hit = region_under_mouse(context, event)
        if hit is None:
            return {'PASS_THROUGH'}
        area, region, rv3d, mouse = hit
        PICK['mouse'] = (region.as_pointer(), mouse)
        if self.mode == 'EDGE':
            return self.modal_edge(context, event, region, rv3d, mouse)
        if self.mode == 'REGION':
            return self.modal_region(context, event, region, rv3d, mouse)
        r = ray_part(context, region, rv3d, mouse)
        if self.mode == 'HOLE':
            return self.modal_hole(context, event, region, rv3d, mouse, r)
        if self.mode == 'FACE':
            return self.modal_face(context, event, r)
        return self.modal_sketch_face(context, event, r, region, rv3d, mouse)

    # -- sketch regions (extrude / revolve) ---------------------------------------
    def region_keys(self, context, event):
        f = self.feature(context)
        if f is None:
            return None
        scene = context.scene
        t = event.type
        if t == 'ESC':
            return self.done(context, cancelled=True)
        if t in DIGITS and not (event.ctrl or event.alt):
            ch = DIGITS[t]
            if ch == '-' and PICK['num']:
                return {'RUNNING_MODAL'}
            PICK['num'] += ch
            self.region_label(context, f)
            return {'RUNNING_MODAL'}
        if t == 'BACK_SPACE':
            if PICK['num']:
                PICK['num'] = PICK['num'][:-1]
            elif f.region_pick and len(f.regions):
                with regen.suspended():
                    f.regions.remove(len(f.regions) - 1)
                regen.regenerate(scene)
                self.refresh_picked(context)
            self.region_label(context, f)
            return {'RUNNING_MODAL'}
        if t in {'RET', 'NUMPAD_ENTER'} and PICK['num']:
            try:
                val = float(PICK['num'])
            except ValueError:
                PICK['num'] = ""
                self.region_label(context, f)
                return {'RUNNING_MODAL'}
            PICK['num'] = ""
            with regen.suspended():
                if f.kind == 'REVOLVE':
                    f.angle = math.radians(max(0.1, min(abs(val), 360.0)))
                else:
                    if val < 0:
                        f.flip = not f.flip
                    f.depth = typed_to_bu(scene, abs(val))
                    if f.extent == 'THROUGH':
                        f.extent = 'BLIND'
            regen.regenerate(scene)
            self.refresh_picked(context)
            self.region_label(context, f)
            return {'RUNNING_MODAL'}
        if event.ctrl or event.alt or event.oskey:
            return None
        if t in {'F', 'T'} and f.kind == 'EXTRUDE':
            with regen.suspended():
                if t == 'F':
                    f.flip = not f.flip
                else:
                    f.extent = 'BLIND' if f.extent == 'THROUGH' else 'THROUGH'
            regen.regenerate(scene)
            self.refresh_picked(context)
            self.region_label(context, f)
            return {'RUNNING_MODAL'}
        if t in OP_KEYS:
            with regen.suspended():
                f.operation = OP_KEYS[t]
                if f.kind == 'EXTRUDE' and f.operation == 'REMOVE':
                    sk = regen.find_feature(scene.cadm, f.sketch_uid)
                    if sk is not None and sk.plane == 'FACE' and not f.flip:
                        f.flip = True
            regen.regenerate(scene)
            self.refresh_picked(context)
            self.region_label(context, f)
            return {'RUNNING_MODAL'}
        return None

    def value_text(self, context, f):
        scene = context.scene
        if f.kind == 'REVOLVE':
            return f"{math.degrees(f.angle):.4g}°"
        if f.extent == 'THROUGH':
            return "through all"
        return bu_to_display(scene, f.depth) + (" (flipped)" if f.flip else "")

    def region_label(self, context, f, hover=None):
        scene = context.scene
        what = "Angle" if f.kind == 'REVOLVE' else "Depth"
        op = f.bl_rna.properties['operation'].enum_items[f.operation].name
        if PICK['num']:
            unit = "°" if f.kind == 'REVOLVE' else bu_to_display(scene, 0.0)[4:]
            PICK['label'] = f"{what}: {PICK['num']}▏{unit}   Enter to apply"
        else:
            sk = regen.find_feature(scene.cadm, f.sketch_uid)
            n = len(regions.picked_faces(regions.get(scene, sk), f)[0]) if sk is not None else 0
            sel = f"{n} region{'s' if n != 1 else ''}" + ("" if f.region_pick else " (all)")
            head = f"{op} · {what.lower()} {self.value_text(context, f)} · {sel}"
            PICK['label'] = head + (f"\n{hover}" if hover else "")
        overlay.tag_redraw()

    def region_hit(self, context, f, region, rv3d, mouse):
        scene = context.scene
        for sk in pickable_sketches(scene, f):
            p = to_sketch(region, rv3d, mouse, sg.sketch_world(sk))
            if p is None:
                continue
            arr = regions.get(scene, sk)
            fc = arr.face_at(p)
            if fc is not None:
                return sk, arr, fc
        return None

    def modal_region(self, context, event, region, rv3d, mouse):
        f = self.feature(context)
        scene = context.scene
        hit = self.region_hit(context, f, region, rv3d, mouse)
        if hit is None:
            PICK['hover'] = None
            self.region_label(context, f, "Click a closed area of the sketch")
            return {'RUNNING_MODAL'} if event.type == 'LEFTMOUSE' else {'PASS_THROUGH'}
        sk, arr, fc = hit
        M = sg.sketch_world(sk)
        tris = [tuple(M @ Vector((x, y, 0.0))) for tri in arr.face_tris(fc) for x, y in tri]
        PICK['hover'] = dict(kind='REGION', tris=tris)
        own = sk.uid == f.sketch_uid
        ids = regions.picked_faces(arr, f)[0] if own else []
        on = fc.id in ids
        if not own:
            msg = f"Click to use regions of {sk.name}"
        else:
            msg = "Click to remove this region" if on else "Click to add this region"
        self.region_label(context, f, msg)
        if event.type == 'MOUSEMOVE':
            return {'RUNNING_MODAL'}
        if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
            with regen.suspended():
                if not own:
                    f.sketch_uid = sk.uid
                    f.region_pick = True
                    f.regions.clear()
                    ids = []
                elif not f.region_pick:
                    f.region_pick = True
                    f.regions.clear()
                    for fid in ids:
                        x, y = arr.sample(arr.faces[fid])
                        f.regions.add().co = (x, y, 0.0)
                if fc.id in ids:
                    for i in reversed(range(len(f.regions))):
                        g = arr.face_at((f.regions[i].co[0], f.regions[i].co[1]))
                        if g is None or g.id == fc.id:
                            f.regions.remove(i)
                else:
                    x, y = arr.sample(fc)
                    f.regions.add().co = (x, y, 0.0)
            regen.regenerate(scene)
            self.refresh_picked(context)
            self.region_label(context, f)
            return {'RUNNING_MODAL'}
        return {'RUNNING_MODAL'} if event.type == 'LEFTMOUSE' else {'PASS_THROUGH'}

    # -- holes -------------------------------------------------------------------
    def cache_hole(self, context, f):
        k = 1.0 / units.mm_per_unit(context.scene)
        try:
            hd = regen.hole_design(regen.Regen(context.scene), f)
            self.hole_r = max(r_ for r_, _ in hd.profile) * k
            shank = [r_ for r_, d_ in hd.profile if d_ > 0 and r_ > 0]
            self.hole_r2 = (min(shank) if shank else max(r_ for r_, _ in hd.profile)) * k
        except Exception:
            self.hole_r, self.hole_r2 = 2.0 * k, 1.0 * k

    def hole_snap(self, context, ob, loc, nrm, mouse, region, rv3d, event):
        """Snap a face hit: part centre line (12 px) first, then the grid in the face plane."""
        sc = context.scene.cadm
        p, n, o, x, y = face_frame(ob, loc, nrm)
        M = ob.matrix_world
        bb = [Vector(c) for c in ob.bound_box]
        c = sum(bb, Vector()) / 8.0
        c = c - n * (c - p).dot(n)
        cands = [(c, 'CENTER')]
        # centre of the face's edges along x / y (lines through the centre)
        cands.append((p - x * (p - c).dot(x), 'CENTER_X'))
        cands.append((p - y * (p - c).dot(y), 'CENTER_Y'))
        grid = sc.snap_grid != event.ctrl
        step = sc.snap_step * (0.1 if event.shift else 1.0)

        def on_grid(q, axis):
            # keep the free coordinate on the grid when snapped to a centre line
            if not grid:
                return q
            t = (q - o).dot(axis)
            return q + axis * (round(t / step) * step - t)

        for q, kind in cands:
            s = view3d_utils.location_3d_to_region_2d(region, rv3d, M @ q)
            if s is not None and (s - mouse).length < 12:
                if kind == 'CENTER_X':
                    q = on_grid(q, y)
                elif kind == 'CENTER_Y':
                    q = on_grid(q, x)
                return q, n, kind
        if grid:
            u = round((p - o).dot(x) / step) * step
            v = round((p - o).dot(y) / step) * step
            return o + x * u + y * v, n, 'GRID'
        return p, n, None

    def modal_hole(self, context, event, region, rv3d, mouse, r):
        f = self.feature(context)
        scene = context.scene
        if event.type == 'BACK_SPACE' and event.value == 'PRESS':
            if len(f.points):
                with regen.suspended():
                    f.points.remove(len(f.points) - 1)
                regen.regenerate(scene)
                self.refresh_picked(context)
            return {'RUNNING_MODAL'}
        if r is None:
            PICK['hover'] = None
            PICK['label'] = f"{f.fastener}: click a face of a part"
            overlay.tag_redraw()
            return {'RUNNING_MODAL'} if event.type == 'LEFTMOUSE' else {'PASS_THROUGH'}
        ob, loc, nrm, _idx = r
        p_local, n_local, kind = self.hole_snap(context, ob, loc, nrm, mouse, region, rv3d, event)
        Mw = ob.matrix_world
        world_p = Mw @ p_local
        world_n = (Mw.to_3x3() @ n_local).normalized()
        PICK['hover'] = dict(kind='HOLE', p=world_p, n=world_n, r=self.hole_r, r2=self.hole_r2, snap=kind)
        near = None
        for i, (pw, _nw) in enumerate(PICK['points']):
            s2 = view3d_utils.location_3d_to_region_2d(region, rv3d, pw)
            if s2 is not None and (s2 - mouse).length < 10:
                near = i
        tag = {'CENTER': "  · centre", 'CENTER_X': "  · on centre line", 'CENTER_Y': "  · on centre line",
               'GRID': "", None: ""}[kind]
        mm = units.mm_per_unit(scene)
        PICK['label'] = (f"{f.fastener}  @ ({p_local.x * mm:.2f}, {p_local.y * mm:.2f}, {p_local.z * mm:.2f}) mm{tag}"
                         + ("  · click to remove" if near is not None else ""))
        if event.type == 'MOUSEMOVE':
            overlay.tag_redraw()
            return {'RUNNING_MODAL'}
        if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
            with regen.suspended():
                if near is not None:
                    f.points.remove(near)
                else:
                    if f.space_ob is None or not len(f.points):
                        f.space_ob = ob
                    if f.target_ob is not None and f.target_ob != ob and not len(f.points):
                        f.target_ob = None
                    S = sg.space_matrix(f)
                    pt = f.points.add()
                    pt.co = S.inverted() @ world_p
                    pt.no = (S.to_3x3().transposed() @ world_n).normalized()
                    if f.sketch_uid:
                        f.sketch_uid = 0
            regen.regenerate(scene)
            self.refresh_picked(context)
            try:
                bpy.ops.ed.undo_push(message="Place Hole")
            except RuntimeError:
                pass
            return {'RUNNING_MODAL'}
        return {'RUNNING_MODAL'} if event.type == 'LEFTMOUSE' else {'PASS_THROUGH'}

    # -- edges -------------------------------------------------------------------
    def modal_edge(self, context, event, region, rv3d, mouse):
        f = self.feature(context)
        if f.target_ob is None:
            r = ray_part(context, region, rv3d, mouse)
            if r is not None and event.type == 'LEFTMOUSE' and event.value == 'PRESS':
                f.target_ob = r[0]
                regen.regenerate(context.scene)
                self.build_edges(context, f)
                self.refresh_picked(context)
                return {'RUNNING_MODAL'}
            PICK['label'] = "Click the part to fillet"
            overlay.tag_redraw()
            return {'RUNNING_MODAL'} if event.type == 'LEFTMOUSE' else {'PASS_THROUGH'}
        if not getattr(self, 'edge_data', None):
            self.build_edges(context, f)
            if not self.edge_data:
                return {'PASS_THROUGH'}
        bm, sharp, segs, M = self.edge_data
        best, bd = None, 10.0
        for i, (a, b) in enumerate(segs):
            sa = view3d_utils.location_3d_to_region_2d(region, rv3d, a)
            sb = view3d_utils.location_3d_to_region_2d(region, rv3d, b)
            if sa is None or sb is None:
                continue
            ab = sb - sa
            t = 0.0 if ab.length_squared < 1e-9 else max(0.0, min(1.0, (mouse - sa).dot(ab) / ab.length_squared))
            d = (sa + ab * t - mouse).length
            if d < bd:
                best, bd = i, d
        if best is None:
            PICK['hover'] = None
            PICK['label'] = f"{len(f.picks)} edge chain(s) picked"
        else:
            chain_segs, _chain = self.chain_world(best)
            PICK['hover'] = dict(kind='EDGES', segs=chain_segs)
            PICK['label'] = f"{len(f.picks)} picked · {len(chain_segs)} edge(s) under the cursor"
        if event.type == 'MOUSEMOVE':
            overlay.tag_redraw()
            return {'RUNNING_MODAL'}
        if event.type == 'LEFTMOUSE' and event.value == 'PRESS' and best is not None:
            _segs, chain = self.chain_world(best)
            with regen.suspended():
                if f.space_ob is None:
                    f.space_ob = f.target_ob
                S = sg.space_matrix(f)
                inv = S.inverted()
                # toggle: remove a pick that resolves into this chain
                removed = False
                Minv = M.inverted()
                for i in reversed(range(len(f.picks))):
                    lp = Minv @ (S @ Vector(f.picks[i].co))
                    for e in chain:
                        if regen._dist_point_seg(lp, e.verts[0].co, e.verts[1].co) < 1e-5:
                            f.picks.remove(i)
                            removed = True
                            break
                if not removed:
                    e = sharp[best]
                    mid = M @ ((e.verts[0].co + e.verts[1].co) * 0.5)
                    f.picks.add().co = inv @ mid
            self.refresh_picked(context)
            return {'RUNNING_MODAL'}
        return {'RUNNING_MODAL'} if event.type == 'LEFTMOUSE' else {'PASS_THROUGH'}

    # -- faces (shell) -------------------------------------------------------------
    def modal_face(self, context, event, r):
        f = self.feature(context)
        if r is None:
            PICK['hover'] = None
            overlay.tag_redraw()
            return {'RUNNING_MODAL'} if event.type == 'LEFTMOUSE' else {'PASS_THROUGH'}
        ob, loc, nrm, idx = r
        poly = ob.data.polygons[idx] if idx < len(ob.data.polygons) else None
        if poly is not None:
            M = ob.matrix_world
            pts = [M @ ob.data.vertices[v].co for v in poly.vertices]
            PICK['hover'] = dict(kind='FACE', pts=pts)
        if event.type == 'MOUSEMOVE':
            overlay.tag_redraw()
            return {'RUNNING_MODAL'}
        if event.type == 'LEFTMOUSE' and event.value == 'PRESS' and poly is not None:
            with regen.suspended():
                if f.target_ob is None:
                    f.target_ob = ob
                if f.space_ob is None:
                    f.space_ob = ob
                S = sg.space_matrix(f)
                center = ob.matrix_world @ poly.center
                removed = False
                for i in reversed(range(len(f.picks))):
                    if ((S @ Vector(f.picks[i].co)) - center).length < 1e-4:
                        f.picks.remove(i)
                        removed = True
                if not removed:
                    f.picks.add().co = S.inverted() @ center
                f.remove_rule = 'PICKED'
            self.refresh_picked(context)
            return {'RUNNING_MODAL'}
        return {'RUNNING_MODAL'} if event.type == 'LEFTMOUSE' else {'PASS_THROUGH'}

    # -- sketch on a plane or face ------------------------------------------------------
    @staticmethod
    def plane_hit(context, o, d):
        """Nearest default plane (Top / Front / Right) under the ray: (key, distance)."""
        sc = context.scene.cadm
        if not sc.show_planes:
            return None
        s = overlay._plane_size(context.scene)
        best = None
        for key, (_label, u, v) in overlay.PLANES.items():
            n = u.cross(v)
            if abs(n.dot(d)) < 1e-4:
                continue
            hit = intersect_line_plane(o, o + d, Vector((0.0, 0.0, 0.0)), n)
            if hit is None:
                continue
            t = (hit - o).dot(d)
            if t > 0 and abs(hit.dot(u)) <= s and abs(hit.dot(v)) <= s and (best is None or t < best[1]):
                best = (key, t)
        return best

    def modal_sketch_face(self, context, event, r, region, rv3d, mouse):
        o = view3d_utils.region_2d_to_origin_3d(region, rv3d, mouse)
        d = view3d_utils.region_2d_to_vector_3d(region, rv3d, mouse).normalized()
        ph = self.plane_hit(context, o, d)
        if ph is not None and r is not None:
            tol = max(1e-6, rv3d.view_distance * 1e-3)
            if (r[1] - o).dot(d) <= ph[1] + tol:
                ph = None       # the part face is in front of the plane
        if ph is not None:
            key = ph[0]
            s = overlay._plane_size(context.scene)
            PICK['hover'] = dict(kind='FACE', pts=overlay._plane_quad(key, s))
            PICK['label'] = f"Sketch on the {overlay.PLANES[key][0]} plane"
            if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
                self.done(context)
                f = regen.add_feature(context.scene, 'SKETCH')
                with regen.suspended():
                    f.plane = key
                start_editing(context, f)
                return {'FINISHED'}
            overlay.tag_redraw()
            return {'RUNNING_MODAL'} if event.type in {'MOUSEMOVE', 'LEFTMOUSE'} else {'PASS_THROUGH'}
        if r is None:
            PICK['hover'] = None
            PICK['label'] = "Click a plane or a flat face"
            overlay.tag_redraw()
            return {'RUNNING_MODAL'} if event.type == 'LEFTMOUSE' else {'PASS_THROUGH'}
        ob, loc, nrm, idx = r
        poly = ob.data.polygons[idx] if idx < len(ob.data.polygons) else None
        if poly is not None:
            M = ob.matrix_world
            PICK['hover'] = dict(kind='FACE', pts=[M @ ob.data.vertices[v].co for v in poly.vertices])
        PICK['label'] = f"Sketch on {ob.name}"
        if event.type == 'MOUSEMOVE':
            overlay.tag_redraw()
            return {'RUNNING_MODAL'}
        if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
            p, n, o2, x, y = face_frame(ob, loc, nrm)
            if poly is not None:
                n = poly.normal.copy()
                o2 = n * poly.center.dot(n)
                x = Vector((1, 0, 0)) if abs(n.x) < 0.9 else Vector((0, 1, 0))
                x = (x - n * x.dot(n)).normalized()
            self.done(context)
            f = regen.add_feature(context.scene, 'SKETCH')
            with regen.suspended():
                f.plane = 'FACE'
                f.space_ob = ob
                f.origin = o2
                f.xdir = x
                f.normal = n
            start_editing(context, f)
            return {'FINISHED'}
        return {'RUNNING_MODAL'} if event.type == 'LEFTMOUSE' else {'PASS_THROUGH'}


def visible_sketches(scene):
    sc = scene.cadm
    if not sc.show_sketches:
        return []
    out = []
    for i, f in enumerate(sc.features):
        if sc.rollback >= 0 and i > sc.rollback:
            break
        if f.kind == 'SKETCH' and not f.suppressed and f.show_sketch:
            out.append(f)
    return out


def feature_under_mouse(context, region, rv3d, mouse):
    """The feature that made what's under the mouse: a part face, or a visible sketch region."""
    scene = context.scene
    sc = scene.cadm
    o = view3d_utils.region_2d_to_origin_3d(region, rv3d, mouse)
    d = view3d_utils.region_2d_to_vector_3d(region, rv3d, mouse).normalized()
    part, t_part = None, None
    r = ray_part(context, region, rv3d, mouse, allow_hardware=True)
    if r is not None:
        ob, loc, _nrm, idx = r
        uid = regen.face_feature(ob, idx)
        part = regen.find_feature(sc, uid) if uid else None
        if part is None:
            from .ui import part_creator
            part = part_creator(context, ob)
        t_part = (loc - o).dot(d)
    tol = max(1e-6, rv3d.view_distance * 1e-3)
    for f in reversed(visible_sketches(scene)):
        Mw = sg.sketch_world(f)
        n = (Mw.to_3x3() @ Vector((0, 0, 1))).normalized()
        hit = intersect_line_plane(o, o + d, Mw.translation, n)
        if hit is None:
            continue
        t = (hit - o).dot(d)
        if t_part is not None and t > t_part + tol:
            continue
        loc2 = Mw.inverted() @ hit
        if regions.get(scene, f).face_at((loc2.x, loc2.y)) is not None:
            return f
    return part


class CADM_OT_edit_under_mouse(Operator):
    bl_idname = "cadm.edit_under_mouse"
    bl_label = "Edit Feature Under Mouse"
    bl_description = "Double-click a part face or a sketch to edit the feature that made it"
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        sc = context.scene.cadm
        return (mode.is_active(context) and not sc.sketch_uid and not PICK['running']
                and context.area is not None and context.area.type == 'VIEW_3D')

    def invoke(self, context, event):
        region, rv3d = context.region, context.region_data
        if region is None or rv3d is None or region.type != 'WINDOW':
            return {'PASS_THROUGH'}
        f = feature_under_mouse(context, region, rv3d, Vector((event.mouse_region_x, event.mouse_region_y)))
        if f is None:
            return {'PASS_THROUGH'}
        sc = context.scene.cadm
        sc.active_index = regen.feature_index(sc, f.uid)
        bpy.ops.cadm.feature_edit('INVOKE_DEFAULT')
        return {'FINISHED'}


classes = (CADM_OT_pick, CADM_OT_edit_under_mouse)


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    PICK['running'] = False
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
