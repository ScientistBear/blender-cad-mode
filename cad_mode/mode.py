"""CAD Mode: a new entry in the 3D View mode menu (right under Edit Mode).

Blender's mode list is fixed in C, so the header's mode dropdown is swapped for
our own menu that lists the usual modes plus CAD Mode.  It works with no active
object at all, so CAD Mode is reachable in an empty scene.  CAD Mode itself
runs on top of Object Mode and changes the 3D View into a CAD layout:
feature tree in the sidebar (moved left), feature toolbar in the tool header and
CAD menus in the header.
"""

import ast
import inspect
import json
import textwrap

import bpy
from bpy.props import EnumProperty
from bpy.types import Menu, Operator

from . import regen, units
from .prefs import pref

CAD_ICON = 'TOOL_SETTINGS'

MODE_SETS = {
    'MESH': ['OBJECT', 'EDIT', 'SCULPT', 'VERTEX_PAINT', 'WEIGHT_PAINT', 'TEXTURE_PAINT'],
    'CURVE': ['OBJECT', 'EDIT'], 'SURFACE': ['OBJECT', 'EDIT'], 'META': ['OBJECT', 'EDIT'],
    'FONT': ['OBJECT', 'EDIT'], 'LATTICE': ['OBJECT', 'EDIT'],
    'ARMATURE': ['OBJECT', 'EDIT', 'POSE'],
    'GREASEPENCIL': ['OBJECT', 'EDIT', 'SCULPT_GREASE_PENCIL', 'PAINT_GREASE_PENCIL', 'WEIGHT_GREASE_PENCIL',
                     'VERTEX_GREASE_PENCIL'],
    'CURVES': ['OBJECT', 'EDIT', 'SCULPT_CURVES'],
    'POINTCLOUD': ['OBJECT', 'EDIT'],
}

_patch = {}
_saved_runtime = {}


def is_active(context):
    scene = getattr(context, "scene", None)
    sc = getattr(scene, "cadm", None) if scene is not None else None
    return bool(sc is not None and sc.mode_active)


def available_modes(obj):
    if obj is None:
        return ['OBJECT']
    valid = set(bpy.types.Object.bl_rna.properties['mode'].enum_items.keys())
    modes = [m for m in MODE_SETS.get(obj.type, ['OBJECT']) if m in valid]
    if obj.type == 'MESH' and len(obj.particle_systems) and 'PARTICLE_EDIT' in valid:
        modes.append('PARTICLE_EDIT')
    return modes


# ----------------------------------------------------------------------------
# entering / leaving
# ----------------------------------------------------------------------------

def _has_geometry(scene):
    for ob in scene.objects:
        if ob.type != 'MESH' or ob.cadm.is_part:
            continue
        me = ob.data
        default_cube = ob.name.startswith("Cube") and len(me.vertices) == 8 and abs(ob.dimensions.x - 2.0) < 1e-4
        if len(me.vertices) and not default_cube:
            return True
    return False


def _view3d_areas(context, scene):
    wm = context.window_manager
    for win in wm.windows:
        if win.scene != scene:
            continue
        for ai, area in enumerate(win.screen.areas):
            if area.type == 'VIEW_3D':
                yield win, ai, area


def _ui_region(area):
    return next((r for r in area.regions if r.type == 'UI'), None)


def _flip(win, area, region):
    try:
        with bpy.context.temp_override(window=win, screen=win.screen, area=area, region=region):
            bpy.ops.screen.region_flip()
    except Exception as e:
        print("CAD Mode: could not flip sidebar:", e)


def _set_category():
    for win in bpy.context.window_manager.windows:
        sc = getattr(win.scene, "cadm", None)
        if sc is None or not sc.mode_active:
            continue
        for area in win.screen.areas:
            if area.type != 'VIEW_3D':
                continue
            r = _ui_region(area)
            if r is not None:
                try:
                    r.active_panel_category = 'CAD'
                except (TypeError, ValueError, AttributeError):
                    pass
            area.tag_redraw()
    return None


def apply_ui(context):
    scene = context.scene
    sc = scene.cadm
    saved = {}
    for win, ai, area in _view3d_areas(context, scene):
        sp = area.spaces.active
        ui = _ui_region(area)
        key = f"{win.screen.name}:{ai}"
        st = dict(ui=sp.show_region_ui, tb=sp.show_region_toolbar, th=sp.show_region_tool_header,
                  left=(ui is not None and ui.alignment == 'LEFT'),
                  wire=sp.overlay.show_wireframes, thr=sp.overlay.wireframe_threshold,
                  opa=sp.overlay.wireframe_opacity,
                  cat=(ui.active_panel_category if ui is not None else ""))
        saved[key] = st
        sp.show_region_ui = True
        sp.show_region_tool_header = True
        if pref('hide_toolbar', True):
            sp.show_region_toolbar = False
        if ui is not None and (ui.alignment == 'LEFT') != pref('tree_left', True):
            _flip(win, area, ui)
        area.tag_redraw()
    _saved_runtime.update(saved)
    sc.ui_state = json.dumps(saved)
    bpy.app.timers.register(_set_category, first_interval=0.05)


def restore_ui(context):
    scene = context.scene
    sc = scene.cadm
    try:
        saved = json.loads(sc.ui_state) if sc.ui_state else {}
    except ValueError:
        saved = {}
    for win, ai, area in _view3d_areas(context, scene):
        key = f"{win.screen.name}:{ai}"
        st = saved.get(key) or _saved_runtime.get(key)
        sp = area.spaces.active
        ui = _ui_region(area)
        if st is None:
            st = dict(ui=False, tb=True, th=sp.show_region_tool_header, left=False, wire=False, thr=1.0, opa=1.0,
                      cat="")
        sp.show_region_ui = st['ui']
        sp.show_region_toolbar = st['tb']
        sp.show_region_tool_header = st['th']
        sp.overlay.show_wireframes = st['wire']
        sp.overlay.wireframe_threshold = st['thr']
        sp.overlay.wireframe_opacity = st['opa']
        if ui is not None and (ui.alignment == 'LEFT') != st['left']:
            _flip(win, area, ui)
        if ui is not None and st.get('cat'):
            try:
                ui.active_panel_category = st['cat']
            except (TypeError, ValueError):
                pass
        area.tag_redraw()
    sc.ui_state = ""


def enter(context):
    scene = context.scene
    sc = scene.cadm
    obj = context.active_object
    if obj is not None and obj.mode != 'OBJECT':
        try:
            bpy.ops.object.mode_set(mode='OBJECT')
        except RuntimeError:
            pass
    fresh = False
    if pref('auto_mm', True) and not units.is_mm_scene(scene) and not _has_geometry(scene):
        units.set_mm(scene)
        fresh = True
    if sc.mode_active:
        return
    sc.mode_active = True
    apply_ui(context)
    if fresh:
        for _w, _i, area in _view3d_areas(context, scene):
            r3d = area.spaces.active.region_3d
            if r3d.view_distance < 30.0:
                r3d.view_distance = 160.0
    if len(sc.features):
        regen.regenerate(scene)


def exit_mode(context):
    scene = context.scene
    sc = scene.cadm
    if not sc.mode_active:
        return
    sc.sketch_uid = 0
    sc.mode_active = False
    restore_ui(context)


def _auto_exit(scene_name):
    def run():
        sc = bpy.data.scenes.get(scene_name)
        if sc is None or not sc.cadm.mode_active:
            return None
        ctx = bpy.context
        win = next((w for w in ctx.window_manager.windows if w.scene == sc), None)
        if win is None:
            sc.cadm.mode_active = False
            return None
        with ctx.temp_override(window=win, screen=win.screen):
            exit_mode(bpy.context)
        return None
    return run


# ----------------------------------------------------------------------------
# operators + mode menu
# ----------------------------------------------------------------------------

def _mode_items(self, context):
    items = [(m.identifier, m.name, m.description, m.icon, i)
             for i, m in enumerate(bpy.types.Object.bl_rna.properties['mode'].enum_items)]
    items.append(('CAD', "CAD Mode", "Parametric CAD modelling", CAD_ICON, 100))
    _mode_items.cache = items
    return items


class CADM_OT_switch_mode(Operator):
    bl_idname = "cadm.switch_mode"
    bl_label = "Switch Mode"
    bl_description = "Change the interaction mode"
    bl_options = {'REGISTER', 'UNDO'}

    mode: EnumProperty(items=_mode_items)

    @classmethod
    def description(cls, context, props):
        if props.mode == 'CAD':
            return "CAD Mode: sketch, extrude, screw holes and printer fit checks (works with an empty scene)"
        return None

    def execute(self, context):
        if self.mode == 'CAD':
            enter(context)
            return {'FINISHED'}
        if is_active(context):
            exit_mode(context)
        obj = context.active_object
        if obj is not None and obj.mode != self.mode:
            try:
                bpy.ops.object.mode_set(mode=self.mode)
            except (RuntimeError, TypeError) as e:
                self.report({'WARNING'}, str(e))
                return {'CANCELLED'}
        return {'FINISHED'}


class CADM_OT_toggle_mode(Operator):
    bl_idname = "cadm.toggle_mode"
    bl_label = "Toggle CAD Mode"
    bl_description = "Enter or leave CAD Mode"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        if is_active(context):
            exit_mode(context)
        else:
            enter(context)
        return {'FINISHED'}


class CADM_MT_mode(Menu):
    bl_idname = "CADM_MT_mode"
    bl_label = "Mode"

    def draw(self, context):
        layout = self.layout
        obj = context.active_object
        cad = is_active(context)
        cur = 'CAD' if cad else (obj.mode if obj is not None else 'OBJECT')
        items = bpy.types.Object.bl_rna.properties['mode'].enum_items
        modes = available_modes(obj)
        placed = False
        for m in modes:
            it = items[m]
            row = layout.row()
            row.operator("cadm.switch_mode", text=it.name, icon=it.icon, depress=(cur == m)).mode = m
            if m == 'EDIT' or (m == 'OBJECT' and 'EDIT' not in modes):
                layout.operator("cadm.switch_mode", text="CAD Mode", icon=CAD_ICON, depress=cad).mode = 'CAD'
                placed = True
        if not placed:
            layout.operator("cadm.switch_mode", text="CAD Mode", icon=CAD_ICON, depress=cad).mode = 'CAD'


# ----------------------------------------------------------------------------
# header patches
# ----------------------------------------------------------------------------

def _mode_selector(layout, context, text="", icon='NONE', **_kw):
    obj = context.active_object
    if is_active(context):
        if obj is not None and obj.mode != 'OBJECT':
            name = context.scene.name
            t = _patch.get('exit_timer')
            if t is None or not bpy.app.timers.is_registered(t):
                _patch['exit_timer'] = _auto_exit(name)
                bpy.app.timers.register(_patch['exit_timer'], first_interval=0.0)
            layout.menu("CADM_MT_mode", text=text, icon=icon)
            return
        layout.menu("CADM_MT_mode", text="CAD Mode", icon=CAD_ICON)
    else:
        layout.menu("CADM_MT_mode", text=text, icon=icon)


class _SwapModeMenu(ast.NodeTransformer):
    found = False

    def visit_Expr(self, node):
        c = node.value
        if (isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and c.func.attr == 'operator_menu_enum'
                and c.args and isinstance(c.args[0], ast.Constant) and c.args[0].value == 'object.mode_set'):
            self.found = True
            call = ast.Call(func=ast.Name(id='_cadm_mode_selector', ctx=ast.Load()),
                            args=[c.func.value, ast.Name(id='context', ctx=ast.Load())],
                            keywords=c.keywords)
            return ast.copy_location(ast.Expr(value=call), node)
        return node


def _build_header_draw(orig):
    from bl_ui import space_view3d as sv
    src = textwrap.dedent(inspect.getsource(orig))
    tree = ast.parse(src)
    tr = _SwapModeMenu()
    tree = tr.visit(tree)
    if not tr.found:
        raise RuntimeError("mode selector not found in header")
    ast.fix_missing_locations(tree)
    g = dict(sv.__dict__)
    g['_cadm_mode_selector'] = _mode_selector
    ns = {}
    exec(compile(tree, "<cad_mode: VIEW3D_HT_header>", "exec"), g, ns)
    return ns[orig.__name__]


def _fallback_header(self, context):
    layout = self.layout
    layout.operator("cadm.toggle_mode", text="CAD", icon=CAD_ICON, depress=is_active(context))


def _wrap(cls, key, make):
    funcs = cls._dyn_ui_initialize()
    orig = funcs[0]
    new = make(orig)
    funcs[0] = new
    _patch[key] = (cls, orig, new)


def _menus_wrapper(orig):
    def draw(self, context):
        if is_active(context):
            from . import ui
            ui.draw_header_menus(self.layout, context)
        else:
            orig(self, context)
    return draw


def _tool_header_wrapper(orig):
    def draw(self, context):
        if is_active(context):
            from . import ui
            ui.draw_toolbar(self.layout, context)
        else:
            orig(self, context)
    return draw


def _context_wrapper(orig):
    def draw(self, context):
        if is_active(context):
            from . import ui
            ui.draw_context_menu(self.layout, context)
        else:
            orig(self, context)
    return draw


def _pie_entry(self, context):
    pie = self.layout.menu_pie()
    pie.operator("cadm.switch_mode", text="CAD Mode", icon=CAD_ICON, depress=is_active(context)).mode = 'CAD'


def install_patches():
    from bl_ui import space_view3d as sv
    try:
        _wrap(sv.VIEW3D_HT_header, 'header', _build_header_draw)
    except Exception as e:
        print("CAD Mode: using fallback header button:", e)
        sv.VIEW3D_HT_header.append(_fallback_header)
        _patch['fallback'] = True
    _wrap(sv.VIEW3D_MT_editor_menus, 'menus', _menus_wrapper)
    _wrap(sv.VIEW3D_HT_tool_header, 'tool', _tool_header_wrapper)
    try:
        _wrap(sv.VIEW3D_MT_object_context_menu, 'context', _context_wrapper)
    except Exception as e:  # keep working without the CAD right-click menu
        print("CAD Mode: no context menu:", e)
    sv.VIEW3D_MT_object_mode_pie.append(_pie_entry)


def remove_patches():
    from bl_ui import space_view3d as sv
    for key in ('header', 'menus', 'tool', 'context'):
        if key in _patch:
            cls, orig, new = _patch.pop(key)
            funcs = cls._dyn_ui_initialize()
            for i, fn in enumerate(funcs):
                if fn is new:
                    funcs[i] = orig
    if _patch.pop('fallback', False):
        sv.VIEW3D_HT_header.remove(_fallback_header)
    try:
        sv.VIEW3D_MT_object_mode_pie.remove(_pie_entry)
    except ValueError:
        pass


@bpy.app.handlers.persistent
def _on_load(*_):
    for sc in bpy.data.scenes:
        if sc.cadm.sketch_uid:
            sc.cadm.sketch_uid = 0


classes = (CADM_OT_switch_mode, CADM_OT_toggle_mode, CADM_MT_mode)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    install_patches()
    bpy.app.handlers.load_post.append(_on_load)


def unregister():
    if _on_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load)
    remove_patches()
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
