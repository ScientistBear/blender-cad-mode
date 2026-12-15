"""Sketch editing: a modal session that runs while a sketch is open.

Toolbar buttons only switch `scene.cadm.sketch_tool`; the session reads it.
Clicks over the header, sidebar or navigation gizmo pass straight through.
Type numbers while drawing for exact sizes (Tab = next value, Enter = apply).
"""

import math

import bpy
from bpy.props import EnumProperty, IntProperty, StringProperty
from bpy.types import Operator
from bpy_extras import view3d_utils
from mathutils import Vector
from mathutils.geometry import intersect_line_plane

from . import mode, overlay, regen, units
from . import sketchgeom as sg

LIVE = {
    'preview': [],     # list of 2D polylines (sketch coords) for the shape being drawn
    'snap': None,      # (point2d, kind)
    'label': "",
    'mouse': None,     # region coords
    'region': None,    # region pointer the label belongs to
    'handles': [],     # [(point2d)]
    'hover': -1,       # entity index under the mouse
    'running': False,
}

VIEWS = {}   # 3D view state from before the sketch opened, restored when it closes

PX_SNAP = 12.0
PX_PICK = 8.0
HV_TOL = math.tan(math.radians(4.0))

UNIT_FACTORS = {
    'MICROMETERS': 1e-6, 'MILLIMETERS': 1e-3, 'CENTIMETERS': 1e-2, 'METERS': 1.0, 'KILOMETERS': 1e3,
    'ADAPTIVE': 1.0, 'THOU': 2.54e-5, 'INCHES': 0.0254, 'FEET': 0.3048, 'MILES': 1609.344,
}

NAV_EVENTS = {'MIDDLEMOUSE', 'WHEELUPMOUSE', 'WHEELDOWNMOUSE', 'WHEELINMOUSE', 'WHEELOUTMOUSE', 'TRACKPADPAN',
              'TRACKPADZOOM', 'MOUSEROTATE', 'MOUSESMARTZOOM', 'NDOF_MOTION', 'NUMPAD_1', 'NUMPAD_2', 'NUMPAD_3',
              'NUMPAD_4', 'NUMPAD_5', 'NUMPAD_6', 'NUMPAD_7', 'NUMPAD_8', 'NUMPAD_9', 'NUMPAD_PERIOD',
              'HOME', 'ACCENT_GRAVE'}
DIGITS = {'ZERO': '0', 'ONE': '1', 'TWO': '2', 'THREE': '3', 'FOUR': '4', 'FIVE': '5', 'SIX': '6',
          'SEVEN': '7', 'EIGHT': '8', 'NINE': '9', 'NUMPAD_0': '0', 'PERIOD': '.', 'MINUS': '-',
          'NUMPAD_MINUS': '-'}
TOOL_KEYS = {'L': 'LINE', 'R': 'RECT', 'C': 'CIRCLE', 'A': 'ARC', 'O': 'SLOT', 'G': 'POLYGON', 'P': 'POINT',
             'S': 'SELECT'}
SLOTS = {'LINE': ["Length"], 'RECT': ["Width", "Height"], 'CRECT': ["Width", "Height"], 'CIRCLE': ["Diameter"],
         'ARC': ["Radius", "Angle°"], 'SLOT': ["Length", "Width"], 'POLYGON': ["Radius"], 'POINT': []}


def typed_to_bu(scene, value):
    us = scene.unit_settings
    if us.system == 'NONE':
        return value
    unit = us.length_unit
    if unit == 'ADAPTIVE':
        unit = 'MILLIMETERS' if abs(us.scale_length - 0.001) < 1e-9 else 'METERS'
    return value * UNIT_FACTORS.get(unit, 1.0) / us.scale_length


def bu_to_display(scene, v):
    us = scene.unit_settings
    if us.system == 'NONE':
        return f"{v:.2f}"
    unit = us.length_unit
    if unit == 'ADAPTIVE':
        unit = 'MILLIMETERS' if abs(us.scale_length - 0.001) < 1e-9 else 'METERS'
    f = UNIT_FACTORS.get(unit, 1.0)
    short = {'MILLIMETERS': "mm", 'CENTIMETERS': "cm", 'METERS': "m", 'INCHES': '"', 'FEET': "'",
             'MICROMETERS': "µm", 'THOU': "thou", 'KILOMETERS': "km", 'MILES': "mi"}.get(unit, "")
    return f"{v * us.scale_length / f:.2f}{short}"


def get_sketch(context):
    sc = context.scene.cadm
    if not sc.sketch_uid:
        return None
    f = regen.find_feature(sc, sc.sketch_uid)
    return f if (f is not None and f.kind == 'SKETCH') else None


def region_under_mouse(context, event):
    mx, my = event.mouse_x, event.mouse_y
    win = context.window
    if win is None:
        return None
    for area in win.screen.areas:
        if area.type != 'VIEW_3D':
            continue
        if not (area.x <= mx < area.x + area.width and area.y <= my < area.y + area.height):
            continue
        main = None
        for r in area.regions:
            if r.type == 'WINDOW':
                main = r
        if main is None:
            return None
        for r in area.regions:
            if r.type in {'UI', 'TOOLS', 'HEADER', 'TOOL_HEADER', 'ASSET_SHELF', 'ASSET_SHELF_HEADER', 'HUD'} \
                    and r.width > 2 and r.height > 2 and r.x <= mx < r.x + r.width and r.y <= my < r.y + r.height:
                return None
        if not (main.x <= mx < main.x + main.width and main.y <= my < main.y + main.height):
            return None
        lx, ly = mx - main.x, my - main.y
        if lx > main.width - 95 and ly > main.height - 290:
            return None  # navigation gizmo corner
        return area, main, area.spaces.active.region_3d, Vector((lx, ly))
    return None


def to_sketch(region, rv3d, co, Mw):
    o = view3d_utils.region_2d_to_origin_3d(region, rv3d, co)
    d = view3d_utils.region_2d_to_vector_3d(region, rv3d, co)
    n = (Mw.to_3x3() @ Vector((0, 0, 1))).normalized()
    hit = intersect_line_plane(o, o + d, Mw.translation, n)
    if hit is None:
        return None
    loc = Mw.inverted() @ hit
    return Vector((loc.x, loc.y))


def to_screen(region, rv3d, Mw, p):
    return view3d_utils.location_3d_to_region_2d(region, rv3d, Mw @ Vector((p[0], p[1], 0.0)))


def entity_handles(e):
    """[(point2d, handle id)] for dragging."""
    k = e.kind
    if k == 'LINE':
        return [(Vector(e.p1), 'p1'), (Vector(e.p2), 'p2')]
    if k in {'POINT'}:
        return [(Vector(e.p1), 'p1')]
    if k == 'CIRCLE':
        c = Vector(e.p1)
        return [(c, 'p1'), (c + Vector((e.radius, 0.0)), 'rim')]
    if k == 'ARC':
        c, r, a0, sw = sg.arc_params(e)
        return [(c, 'center'), (Vector(e.p2), 'p2'),
                (c + Vector((math.cos(a0 + sw), math.sin(a0 + sw))) * r, 'p3')]
    if k == 'RECT':
        pts, _ = sg.entity_points_simple_rect(e)
        return [(Vector(e.p1), 'p1')] + [(Vector(p), f"c{i}") for i, p in enumerate(pts)]
    if k == 'SLOT':
        return [(Vector(e.p1), 'p1'), (Vector(e.p2), 'p2')]
    if k == 'POLYGON':
        c = Vector(e.p1)
        return [(c, 'p1'), (c + Vector((math.cos(e.angle), math.sin(e.angle))) * e.radius, 'rim')]
    return []


def apply_handle(e, hid, p, start_e=None):
    k = e.kind
    if hid in {'p1', 'p2'} and k != 'RECT':
        setattr(e, hid, p)
    elif hid == 'rim':
        c = Vector(e.p1)
        d = p - c
        e.radius = max(d.length, 1e-6)
        if k == 'POLYGON':
            e.angle = math.atan2(d.y, d.x)
    elif hid == 'center':
        c = Vector(e.p1)
        delta = p - c
        e.p1 = p
        e.p2 = Vector(e.p2) + delta
        e.p3 = Vector(e.p3) + delta
    elif hid == 'p3':
        e.p3 = p
    elif k == 'RECT' and hid == 'p1':
        e.p1 = p
    elif k == 'RECT' and hid.startswith('c'):
        i = int(hid[1])
        pts, _ = sg.entity_points_simple_rect(e)
        opp = Vector(pts[(i + 2) % 4])
        ca, sa = math.cos(-e.angle), math.sin(-e.angle)
        d = p - opp
        lx, ly = d.x * ca - d.y * sa, d.x * sa + d.y * ca
        e.p1 = (opp + p) / 2.0
        e.p2 = (abs(lx), abs(ly))


class CADM_OT_sketch_session(Operator):
    bl_idname = "cadm.sketch_session"
    bl_label = "Sketch Session"
    bl_options = {'INTERNAL'}

    def invoke(self, context, event):
        if LIVE['running']:
            return {'CANCELLED'}
        self.uid = context.scene.cadm.sketch_uid
        self.reset_shape()
        self.drag = None
        self.press = None
        self.arc_last = None
        LIVE['running'] = True
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    # -- helpers -----------------------------------------------------------------
    def reset_shape(self):
        self.pts = []
        self.num = ""
        self.locks = {}
        self.slot = 0
        self.arc_sweep = 0.0
        self.arc_last = None
        LIVE['preview'] = []
        LIVE['label'] = ""

    def finish(self, context):
        LIVE['running'] = False
        LIVE['preview'] = []
        LIVE['snap'] = None
        LIVE['label'] = ""
        LIVE['hover'] = -1
        overlay.tag_redraw()

    def snapped(self, context, f, region, rv3d, Mw, mouse, raw, event, extra=()):
        sc = context.scene.cadm
        best, bd = None, PX_SNAP
        cands = list(sg.snap_points(f)) + [((p.x, p.y), 'END') for p in extra]
        for p, kind in cands:
            s = to_screen(region, rv3d, Mw, p)
            if s is None:
                continue
            d = (s - mouse).length
            if d < bd:
                best, bd = (Vector(p), kind), d
        if best is not None:
            return best[0], best[1]
        if sc.snap_grid != event.ctrl:
            step = sc.snap_step * (0.1 if event.shift else 1.0)
            return Vector((round(raw.x / step) * step, round(raw.y / step) * step)), 'GRID'
        return raw, None

    def lock_val(self, i):
        return self.locks.get(i)

    def current(self, context, tool, cur):
        """Return (entity dict or None, preview polylines, label) for the shape so far."""
        scene = context.scene
        pts = self.pts
        num = None
        if self.num not in {"", "-", ".", "-."}:
            try:
                num = float(self.num)
            except ValueError:
                num = None
        slots = SLOTS.get(tool, [])

        def val(i, default):
            if i == self.slot and num is not None:
                return typed_to_bu(scene, num) if "°" not in slots[i] else math.radians(num)
            v = self.locks.get(i)
            return default if v is None else v

        def dims(*vals):
            parts = []
            for i, v in enumerate(vals):
                nm = slots[i]
                if "°" in nm:
                    s = f"{math.degrees(v):.1f}°"
                else:
                    s = bu_to_display(scene, v)
                if i == self.slot and self.num:
                    s = f"{self.num}▏"
                elif i in self.locks:
                    s = f"[{s}]"
                parts.append(f"{nm} {s}")
            return "   ".join(parts)

        if tool == 'LINE' and pts:
            a = pts[-1]
            d = cur - a
            L = d.length
            dirv = d.normalized() if L > 1e-12 else Vector((1.0, 0.0))
            L = val(0, L)
            b = a + dirv * L
            return dict(kind='LINE', p1=a, p2=b), [[a, b]], dims(L)
        if tool in {'RECT', 'CRECT'} and pts:
            a = pts[0]
            d = cur - a
            if tool == 'RECT':
                w = val(0, abs(d.x))
                h = val(1, abs(d.y))
                sx = 1.0 if d.x >= 0 else -1.0
                sy = 1.0 if d.y >= 0 else -1.0
                c = a + Vector((sx * w / 2.0, sy * h / 2.0))
            else:
                w = val(0, abs(d.x) * 2.0)
                h = val(1, abs(d.y) * 2.0)
                c = a
            corners = [c + Vector((-w / 2, -h / 2)), c + Vector((w / 2, -h / 2)), c + Vector((w / 2, h / 2)),
                       c + Vector((-w / 2, h / 2))]
            return dict(kind='RECT', p1=c, p2=Vector((w, h))), [corners + [corners[0]]], dims(w, h)
        if tool == 'CIRCLE' and pts:
            c = pts[0]
            dia = val(0, (cur - c).length * 2.0)
            r = dia / 2.0
            poly = [c + Vector((math.cos(t), math.sin(t))) * r for t in [2 * math.pi * i / 64 for i in range(65)]]
            return dict(kind='CIRCLE', p1=c, radius=r), [poly], dims(dia)
        if tool == 'POLYGON' and pts:
            c = pts[0]
            d = cur - c
            r = val(0, d.length)
            ang = math.atan2(d.y, d.x) if d.length > 1e-12 else 0.0
            n = context.scene.cadm.poly_sides
            poly = [c + Vector((math.cos(ang + 2 * math.pi * i / n), math.sin(ang + 2 * math.pi * i / n))) * r
                    for i in range(n + 1)]
            return dict(kind='POLYGON', p1=c, radius=r, angle=ang, sides=n), [poly], dims(r)
        if tool == 'SLOT' and pts:
            a = pts[0]
            if len(pts) == 1:
                d = cur - a
                L = val(0, d.length)
                dirv = d.normalized() if d.length > 1e-12 else Vector((1.0, 0.0))
                b = a + dirv * L
                return None, [[a, b]], dims(L)
            b = pts[1]
            ab = b - a
            if ab.length < 1e-12:
                width = val(1, (cur - a).length * 2.0)
            else:
                nrm = Vector((-ab.y, ab.x)).normalized()
                width = val(1, abs((cur - a).dot(nrm)) * 2.0)
            r = width / 2.0
            ang = math.atan2(ab.y, ab.x)
            poly = [b + Vector((math.cos(ang - math.pi / 2 + math.pi * i / 16),
                                math.sin(ang - math.pi / 2 + math.pi * i / 16))) * r for i in range(17)]
            poly += [a + Vector((math.cos(ang + math.pi / 2 + math.pi * i / 16),
                                 math.sin(ang + math.pi / 2 + math.pi * i / 16))) * r for i in range(17)]
            poly.append(poly[0])
            return dict(kind='SLOT', p1=a, p2=b, radius=r), [poly], dims(ab.length, width)
        if tool == 'ARC' and pts:
            c = pts[0]
            if len(pts) == 1:
                r = val(0, (cur - c).length)
                d = cur - c
                a0 = math.atan2(d.y, d.x) if d.length > 1e-12 else 0.0
                poly = [c + Vector((math.cos(t), math.sin(t))) * r for t in [2 * math.pi * i / 64 for i in range(65)]]
                return None, [[c, c + Vector((math.cos(a0), math.sin(a0))) * r], poly], dims(r)
            s = pts[1]
            r = (s - c).length
            a0 = math.atan2((s - c).y, (s - c).x)
            sweep = val(1, self.arc_sweep)
            if abs(sweep) < 1e-9:
                return None, [[c, s]], dims(r, 0.0)
            n = max(8, int(abs(sweep) / (math.pi / 32)))
            poly = [c + Vector((math.cos(a0 + sweep * i / n), math.sin(a0 + sweep * i / n))) * r for i in range(n + 1)]
            end = poly[-1]
            if sweep > 0:
                ent = dict(kind='ARC', p1=c, p2=s, p3=end)
            else:
                ent = dict(kind='ARC', p1=c, p2=end, p3=s)
            return ent, [poly], dims(r, sweep)
        return None, [], ""

    def add_entity(self, context, f, data):
        sc = context.scene.cadm
        e = f.entities.add()
        with regen.suspended():
            e.kind = data['kind']
            for key in ('p1', 'p2', 'p3'):
                if key in data:
                    setattr(e, key, (data[key][0], data[key][1]))
            for key in ('radius', 'angle', 'sides'):
                if key in data:
                    setattr(e, key, data[key])
            e.construction = sc.construction_mode
        self.changed(context)
        try:
            bpy.ops.ed.undo_push(message=f"Sketch {e.kind.title()}")
        except RuntimeError:
            pass

    def changed(self, context):
        overlay.invalidate()
        regen.schedule(context.scene)
        overlay.tag_redraw()

    def advance(self, context, f, tool, cur):
        """A click (or Enter) at `cur`."""
        ent, _prev, _lab = self.current(context, tool, cur)
        if tool == 'POINT':
            self.add_entity(context, f, dict(kind='POINT', p1=cur))
            return
        if not self.pts:
            self.pts = [cur]
            self.slot = 0
            self.locks = {}
            self.num = ""
            return
        if tool == 'LINE':
            if ent is None:
                return
            b = Vector(ent['p2'])
            if (b - self.pts[-1]).length < 1e-9:
                return
            self.add_entity(context, f, ent)
            start = self.pts[0]
            if (b - start).length < 1e-7 and len(self.pts) > 1:
                self.reset_shape()
                return
            self.pts.append(b)
            self.locks, self.num, self.slot = {}, "", 0
            return
        if tool in {'SLOT', 'ARC'} and len(self.pts) == 1:
            if tool == 'SLOT':
                _e, prev, _l = self.current(context, tool, cur)
                self.pts.append(prev[0][1] if prev else cur)
            else:
                c = self.pts[0]
                r = self.locks.get(0)
                if self.num:
                    try:
                        r = typed_to_bu(context.scene, float(self.num))
                    except ValueError:
                        pass
                d = cur - c
                if r is None:
                    r = d.length
                dirv = d.normalized() if d.length > 1e-12 else Vector((1.0, 0.0))
                self.pts.append(c + dirv * r)
                self.arc_sweep = 0.0
                self.arc_last = math.atan2(dirv.y, dirv.x)
            self.slot = 1
            self.num = ""
            return
        if ent is not None:
            self.add_entity(context, f, ent)
        self.reset_shape()

    # -- event loop ---------------------------------------------------------------
    def modal(self, context, event):
        sc = context.scene.cadm
        f = get_sketch(context)
        if f is None or not sc.mode_active or sc.sketch_uid != self.uid:
            self.finish(context)
            return {'FINISHED'}
        tool = sc.sketch_tool
        if getattr(self, "_tool", None) != tool:
            self._tool = tool
            self.reset_shape()
        if event.type in NAV_EVENTS:
            return {'PASS_THROUGH'}
        hit = region_under_mouse(context, event)
        if hit is None:
            if event.type == 'MOUSEMOVE':
                LIVE['snap'] = None
                overlay.tag_redraw()
            if self.drag is not None and event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
                self.end_drag(context)
            return {'PASS_THROUGH'}
        area, region, rv3d, mouse = hit
        Mw = sg.sketch_world(f)
        raw = to_sketch(region, rv3d, mouse, Mw)
        LIVE['mouse'] = mouse
        LIVE['region'] = region.as_pointer()
        if raw is None:
            return {'PASS_THROUGH'}
        extra = self.pts[:1] if tool == 'LINE' else ()
        cur, skind = self.snapped(context, f, region, rv3d, Mw, mouse, raw, event, extra)
        if tool == 'LINE' and self.pts and skind in {'GRID', None}:
            a = self.pts[-1]
            d = cur - a
            if abs(d.y) <= HV_TOL * abs(d.x):
                cur = Vector((cur.x, a.y))
                skind = 'H'
            elif abs(d.x) <= HV_TOL * abs(d.y):
                cur = Vector((a.x, cur.y))
                skind = 'V'
        if tool == 'ARC' and len(self.pts) == 2:
            c = self.pts[0]
            d = cur - c
            if d.length > 1e-12:
                ang = math.atan2(d.y, d.x)
                if self.arc_last is not None:
                    delta = (ang - self.arc_last + math.pi) % (2 * math.pi) - math.pi
                    self.arc_sweep = max(-2 * math.pi, min(2 * math.pi, self.arc_sweep + delta))
                self.arc_last = ang
        LIVE['snap'] = (cur, skind) if tool != 'SELECT' or self.drag else None

        # --- dragging / selection -------------------------------------------------
        if tool == 'SELECT':
            return self.select_events(context, event, f, region, rv3d, Mw, mouse, cur)

        ent, prev, label = self.current(context, tool, cur)
        LIVE['preview'] = prev
        LIVE['label'] = label
        if event.type == 'MOUSEMOVE':
            overlay.tag_redraw()
            return {'RUNNING_MODAL'}

        if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
            self.advance(context, f, tool, cur)
            self.refresh(context, tool, cur)
            return {'RUNNING_MODAL'}
        if event.value == 'PRESS' and event.type in DIGITS and self.pts:
            ch = DIGITS[event.type]
            if ch == '-' and self.num:
                return {'RUNNING_MODAL'}
            self.num += ch
            self.refresh(context, tool, cur)
            return {'RUNNING_MODAL'}
        if event.value == 'PRESS' and event.type == 'BACK_SPACE' and self.pts:
            self.num = self.num[:-1]
            self.refresh(context, tool, cur)
            return {'RUNNING_MODAL'}
        if event.value == 'PRESS' and event.type == 'TAB' and self.pts:
            self.commit_num(context, tool)
            slots = SLOTS.get(tool, [])
            step_slots = {'ARC': {1: [0], 2: [1]}, 'SLOT': {1: [0], 2: [1]}}.get(tool)
            if step_slots:
                allowed = step_slots.get(len(self.pts), [0])
                self.slot = allowed[0]
            elif slots:
                self.slot = (self.slot + 1) % len(slots)
            self.refresh(context, tool, cur)
            return {'RUNNING_MODAL'}
        if event.value == 'PRESS' and event.type in {'RET', 'NUMPAD_ENTER'}:
            if self.pts:
                self.commit_num(context, tool)
                ent, prev, label = self.current(context, tool, cur)
                self.advance(context, f, tool, cur)
                self.refresh(context, tool, cur)
                return {'RUNNING_MODAL'}
            bpy.ops.cadm.sketch_finish()
            return {'RUNNING_MODAL'}
        if event.value == 'PRESS' and event.type in {'ESC', 'RIGHTMOUSE'}:
            if self.pts:
                self.reset_shape()
            else:
                sc.sketch_tool = 'SELECT'
            overlay.tag_redraw()
            return {'RUNNING_MODAL'}
        if event.value == 'PRESS' and event.type == 'E' and event.shift and not self.pts:
            bpy.ops.cadm.sketch_make(kind='EXTRUDE')
            return {'RUNNING_MODAL'}
        if event.value == 'PRESS' and event.type in TOOL_KEYS and not (event.ctrl or event.alt):
            sc.sketch_tool = TOOL_KEYS[event.type]
            return {'RUNNING_MODAL'}
        if event.value == 'PRESS' and event.type in {'ONE', 'TWO', 'THREE', 'FOUR', 'FIVE', 'SIX', 'SEVEN',
                                                     'EIGHT', 'NINE', 'ZERO'}:
            return {'RUNNING_MODAL'}
        return {'PASS_THROUGH'}

    def refresh(self, context, tool, cur):
        ent, prev, label = self.current(context, tool, cur)
        LIVE['preview'] = prev
        LIVE['label'] = label
        overlay.tag_redraw()

    def commit_num(self, context, tool):
        if self.num in {"", "-", ".", "-."}:
            return
        try:
            v = float(self.num)
        except ValueError:
            self.num = ""
            return
        slots = SLOTS.get(tool, [])
        if self.slot < len(slots):
            if "°" in slots[self.slot]:
                self.locks[self.slot] = math.radians(v)
                if tool == 'ARC':
                    self.arc_sweep = math.radians(v)
            else:
                self.locks[self.slot] = typed_to_bu(context.scene, v)
        self.num = ""

    # -- select tool -------------------------------------------------------------
    def hit_entity(self, f, region, rv3d, Mw, mouse, scene):
        best, bd = -1, PX_PICK
        for i, e in enumerate(f.entities):
            pts, closed = sg.entity_points(scene, e)
            if closed and pts:
                pts = pts + [pts[0]]
            scr = [to_screen(region, rv3d, Mw, p) for p in pts]
            scr = [s for s in scr if s is not None]
            if len(scr) == 1:
                d = (scr[0] - mouse).length
            else:
                d = min((_seg_dist(mouse, scr[j], scr[j + 1]) for j in range(len(scr) - 1)), default=1e9)
            if d < bd:
                best, bd = i, d
        return best

    def hit_handle(self, f, region, rv3d, Mw, mouse):
        best, bd = None, PX_PICK + 2
        for i, e in enumerate(f.entities):
            for p, hid in entity_handles(e):
                s = to_screen(region, rv3d, Mw, p)
                if s is None:
                    continue
                d = (s - mouse).length
                if d < bd:
                    best, bd = (i, hid, p.copy()), d
        return best

    def select_events(self, context, event, f, region, rv3d, Mw, mouse, cur):
        scene = context.scene
        if event.type == 'MOUSEMOVE':
            if self.drag is not None:
                i, hid, p0, linked = self.drag
                if i < len(f.entities):
                    with regen.suspended():
                        apply_handle(f.entities[i], hid, cur)
                        for j, key in linked:
                            if j < len(f.entities):
                                setattr(f.entities[j], key, cur)
                    self.changed(context)
                return {'RUNNING_MODAL'}
            if self.press is not None and (mouse - self.press[0]).length > 4 and self.press[1] is not None:
                i, hid, p0 = self.press[1]
                linked = []
                if hid in {'p1', 'p2'} and f.entities[i].kind in {'LINE'}:
                    for j, e in enumerate(f.entities):
                        if j == i or e.kind not in {'LINE', 'ARC'}:
                            continue
                        for key in ('p1', 'p2', 'p3') if e.kind == 'ARC' else ('p1', 'p2'):
                            if e.kind == 'ARC' and key == 'p1':
                                continue
                            if (Vector(getattr(e, key)) - p0).length < 1e-6:
                                linked.append((j, key))
                self.drag = (i, hid, p0, linked)
                return {'RUNNING_MODAL'}
            hov = self.hit_entity(f, region, rv3d, Mw, mouse, scene)
            if hov != LIVE['hover']:
                LIVE['hover'] = hov
                overlay.tag_redraw()
            return {'PASS_THROUGH'}
        if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
            self.press = (mouse.copy(), self.hit_handle(f, region, rv3d, Mw, mouse), event.shift)
            return {'RUNNING_MODAL'}
        if event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
            if self.drag is not None:
                self.end_drag(context)
                return {'RUNNING_MODAL'}
            if self.press is not None:
                shift = self.press[2]
                self.press = None
                i = self.hit_entity(f, region, rv3d, Mw, mouse, scene)
                with regen.suspended():
                    if not shift:
                        for j, e in enumerate(f.entities):
                            if j != i:
                                e.select = False
                    if i >= 0:
                        f.entities[i].select = not f.entities[i].select if shift else True
                        f.active_entity = i
                overlay.tag_redraw()
            return {'RUNNING_MODAL'}
        if event.value == 'PRESS' and event.type in {'X', 'DEL'}:
            bpy.ops.cadm.sketch_delete()
            return {'RUNNING_MODAL'}
        if event.value == 'PRESS' and event.type == 'Q':
            bpy.ops.cadm.sketch_toggle_construction()
            return {'RUNNING_MODAL'}
        if event.value == 'PRESS' and event.type == 'E' and event.shift and not self.pts:
            bpy.ops.cadm.sketch_make(kind='EXTRUDE')
            return {'RUNNING_MODAL'}
        if event.value == 'PRESS' and event.type in TOOL_KEYS and not (event.ctrl or event.alt):
            context.scene.cadm.sketch_tool = TOOL_KEYS[event.type]
            return {'RUNNING_MODAL'}
        if event.value == 'PRESS' and event.type in {'RET', 'NUMPAD_ENTER'}:
            bpy.ops.cadm.sketch_finish()
            return {'RUNNING_MODAL'}
        if event.value == 'PRESS' and event.type == 'ESC':
            any_sel = False
            with regen.suspended():
                for e in f.entities:
                    any_sel = any_sel or e.select
                    e.select = False
            if not any_sel:
                bpy.ops.cadm.sketch_finish()
            overlay.tag_redraw()
            return {'RUNNING_MODAL'}
        if event.value == 'PRESS' and event.type == 'A' and event.alt:
            with regen.suspended():
                for e in f.entities:
                    e.select = False
            overlay.tag_redraw()
            return {'RUNNING_MODAL'}
        if event.value == 'PRESS' and event.type in {'ONE', 'TWO', 'THREE', 'FOUR', 'FIVE', 'SIX', 'SEVEN',
                                                     'EIGHT', 'NINE', 'ZERO'}:
            return {'RUNNING_MODAL'}
        return {'PASS_THROUGH'}

    def end_drag(self, context):
        self.drag = None
        self.press = None
        regen.regenerate(context.scene)
        try:
            bpy.ops.ed.undo_push(message="Sketch Drag")
        except RuntimeError:
            pass


def _seg_dist(p, a, b):
    ab = b - a
    if ab.length_squared < 1e-12:
        return (p - a).length
    t = max(0.0, min(1.0, (p - a).dot(ab) / ab.length_squared))
    return (a + ab * t - p).length


def align_view(context, f):
    Mw = sg.sketch_world(f)
    q = Mw.to_3x3().normalized().to_quaternion()
    for area in context.window.screen.areas if context.window else []:
        if area.type != 'VIEW_3D':
            continue
        r3d = area.spaces.active.region_3d
        VIEWS.setdefault(area.as_pointer(), (r3d.view_rotation.copy(), r3d.view_perspective,
                                             r3d.view_location.copy(), r3d.view_distance))
        r3d.view_rotation = q
        r3d.view_perspective = 'ORTHO'
        pts = []
        for e in f.entities:
            p, _ = sg.entity_points(context.scene, e)
            pts += p
        if pts:
            cx = sum(p[0] for p in pts) / len(pts)
            cy = sum(p[1] for p in pts) / len(pts)
            r3d.view_location = Mw @ Vector((cx, cy, 0.0))
        else:
            r3d.view_location = Mw.translation
        area.tag_redraw()


def restore_views(context):
    """Put the 3D views back the way they were before the sketch opened."""
    if context.window is not None:
        for area in context.window.screen.areas:
            st = VIEWS.get(area.as_pointer())
            if st is None or area.type != 'VIEW_3D':
                continue
            r3d = area.spaces.active.region_3d
            r3d.view_rotation, r3d.view_perspective, r3d.view_location, r3d.view_distance = st
            area.tag_redraw()
    VIEWS.clear()


def leave_sketch(context):
    sc = context.scene.cadm
    if sc.sketch_uid:
        sc.sketch_uid = 0
        restore_views(context)


def start_editing(context, f):
    sc = context.scene.cadm
    if not sc.sketch_uid and not LIVE['running']:
        VIEWS.clear()
    sc.sketch_uid = f.uid
    sc.active_index = regen.feature_index(sc, f.uid)
    if sc.sketch_tool == 'SELECT' and not len(f.entities):
        sc.sketch_tool = 'RECT'
    align_view(context, f)
    overlay.invalidate()
    if not LIVE['running'] and context.window is not None:
        bpy.ops.cadm.sketch_session('INVOKE_DEFAULT')


class CADM_OT_new_sketch(Operator):
    bl_idname = "cadm.new_sketch"
    bl_label = "New Sketch"
    bl_description = "Start a sketch on a plane or on a part face"
    bl_options = {'REGISTER', 'UNDO'}

    plane: EnumProperty(name="Plane", items=[
        ('TOP', "Top", "Sketch on the Top (XY) plane", 'AXIS_TOP', 0),
        ('FRONT', "Front", "Sketch on the Front (XZ) plane", 'AXIS_FRONT', 1),
        ('RIGHT', "Right", "Sketch on the Right (YZ) plane", 'AXIS_SIDE', 2),
        ('FACE', "On Face…", "Click a part face to sketch on it", 'SNAP_FACE', 3),
        ('PICK', "Pick…", "Click a plane or a part face in the view", 'RESTRICT_SELECT_OFF', 4),
    ])

    def execute(self, context):
        if not mode.is_active(context):
            mode.enter(context)
        sc = context.scene.cadm
        sc.sketch_uid = 0
        if self.plane in {'FACE', 'PICK'}:
            if context.area is None or context.area.type != 'VIEW_3D':
                self.report({'WARNING'}, "Use this from the 3D View")
                return {'CANCELLED'}
            return bpy.ops.cadm.pick('INVOKE_DEFAULT', mode='SKETCH_FACE')
        f = regen.add_feature(context.scene, 'SKETCH')
        f.plane = self.plane
        start_editing(context, f)
        return {'FINISHED'}


class CADM_OT_sketch_edit(Operator):
    bl_idname = "cadm.sketch_edit"
    bl_label = "Edit Sketch"
    bl_description = "Open the sketch to draw or change it"
    bl_options = {'REGISTER', 'UNDO'}

    uid: IntProperty()

    def execute(self, context):
        sc = context.scene.cadm
        f = regen.find_feature(sc, self.uid) if self.uid else None
        if f is None and 0 <= sc.active_index < len(sc.features):
            f = sc.features[sc.active_index]
        if f is None or f.kind != 'SKETCH':
            self.report({'WARNING'}, "Select a sketch in the feature list")
            return {'CANCELLED'}
        if not mode.is_active(context):
            mode.enter(context)
        start_editing(context, f)
        return {'FINISHED'}


class CADM_OT_sketch_finish(Operator):
    bl_idname = "cadm.sketch_finish"
    bl_label = "Finish Sketch"
    bl_description = "Close the sketch (Enter)"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        leave_sketch(context)
        regen.regenerate(context.scene)
        overlay.tag_redraw()
        return {'FINISHED'}


class CADM_OT_sketch_make(Operator):
    bl_idname = "cadm.sketch_make"
    bl_label = "Use Sketch"
    bl_options = {'REGISTER', 'UNDO'}

    kind: EnumProperty(items=[('EXTRUDE', "Extrude", "Finish the sketch and extrude its regions (Shift+E)"),
                              ('REVOLVE', "Revolve", "Finish the sketch and revolve its regions")])

    @classmethod
    def description(cls, context, props):
        return {'EXTRUDE': "Finish the sketch and extrude its regions (Shift+E)",
                'REVOLVE': "Finish the sketch and revolve its regions"}[props.kind]

    def execute(self, context):
        sc = context.scene.cadm
        f = get_sketch(context)
        if f is None:
            return {'CANCELLED'}
        uid = f.uid
        bpy.ops.cadm.sketch_finish()
        sc.active_index = regen.feature_index(sc, uid)
        bpy.ops.cadm.add_feature('INVOKE_DEFAULT', kind=self.kind)
        return {'FINISHED'}


class CADM_OT_sketch_tool(Operator):
    bl_idname = "cadm.sketch_tool"
    bl_label = "Sketch Tool"
    bl_options = {'INTERNAL'}

    tool: StringProperty()

    @classmethod
    def description(cls, context, props):
        try:
            items = context.scene.cadm.bl_rna.properties['sketch_tool'].enum_items
            return items[props.tool].description
        except (KeyError, AttributeError):
            return ""

    def execute(self, context):
        sc = context.scene.cadm
        sc.sketch_tool = self.tool
        if not LIVE['running'] and sc.sketch_uid and context.window is not None:
            bpy.ops.cadm.sketch_session('INVOKE_DEFAULT')
        overlay.tag_redraw()
        return {'FINISHED'}


class CADM_OT_sketch_delete(Operator):
    bl_idname = "cadm.sketch_delete"
    bl_label = "Delete Selected"
    bl_description = "Delete the selected sketch geometry (X)"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        f = get_sketch(context)
        if f is None:
            return {'CANCELLED'}
        with regen.suspended():
            for i in reversed(range(len(f.entities))):
                if f.entities[i].select:
                    f.entities.remove(i)
        overlay.invalidate()
        regen.regenerate(context.scene)
        return {'FINISHED'}


class CADM_OT_sketch_toggle_construction(Operator):
    bl_idname = "cadm.sketch_toggle_construction"
    bl_label = "Toggle Construction"
    bl_description = "Make the selected geometry construction (reference only) or normal (Q)"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        f = get_sketch(context)
        if f is None:
            return {'CANCELLED'}
        with regen.suspended():
            for e in f.entities:
                if e.select:
                    e.construction = not e.construction
        overlay.invalidate()
        regen.regenerate(context.scene)
        return {'FINISHED'}


class CADM_OT_sketch_entity_remove(Operator):
    bl_idname = "cadm.sketch_entity_remove"
    bl_label = "Remove"
    bl_description = "Delete this sketch entity"
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}

    index: IntProperty()

    def execute(self, context):
        f = get_sketch(context)
        if f is None or not (0 <= self.index < len(f.entities)):
            return {'CANCELLED'}
        f.entities.remove(self.index)
        overlay.invalidate()
        regen.regenerate(context.scene)
        return {'FINISHED'}


class CADM_OT_view_sketch(Operator):
    bl_idname = "cadm.view_sketch"
    bl_label = "View Normal to Sketch"
    bl_description = "Look straight at the sketch plane"

    def execute(self, context):
        f = get_sketch(context)
        if f is None:
            return {'CANCELLED'}
        align_view(context, f)
        return {'FINISHED'}


classes = (CADM_OT_sketch_session, CADM_OT_new_sketch, CADM_OT_sketch_edit, CADM_OT_sketch_finish, CADM_OT_sketch_make,
           CADM_OT_sketch_tool, CADM_OT_sketch_delete, CADM_OT_sketch_toggle_construction,
           CADM_OT_sketch_entity_remove, CADM_OT_view_sketch)


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    LIVE['running'] = False
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
