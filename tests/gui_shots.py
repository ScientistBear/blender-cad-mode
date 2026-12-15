"""GUI walkthrough with screenshots (run inside a real Blender window).

    blender --factory-startup --enable-event-simulate --addons bl_ext.user_default.cad_mode \
            -p 0 0 1600 900 --python tests/gui_shots.py -- <scenario> <out_dir>

Scenarios: menu, flow, dialog, clicks.
"""

import math
import os
import sys
import traceback

import bpy

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
SCENARIO = argv[0] if argv else "flow"
OUT = argv[1] if len(argv) > 1 else "/tmp"
os.makedirs(OUT, exist_ok=True)


def cad():
    return sys.modules.get("bl_ext.user_default.cad_mode")


def sub(name):
    return sys.modules[f"bl_ext.user_default.cad_mode.{name}"]


def area3d():
    win = bpy.context.window_manager.windows[0]
    for a in win.screen.areas:
        if a.type == 'VIEW_3D':
            return win, a
    raise RuntimeError("no 3D view")


def region(a, kind):
    return next(r for r in a.regions if r.type == kind)


def ov(kind='WINDOW'):
    win, a = area3d()
    return dict(window=win, screen=win.screen, area=a, region=region(a, kind))


def shot(name):
    win, a = area3d()
    path = os.path.join(OUT, name + ".png")
    with bpy.context.temp_override(window=win, screen=win.screen):
        bpy.ops.screen.screenshot(filepath=path)
    print("SHOT", path)


def clear_scene():
    for ob in list(bpy.data.objects):
        bpy.data.objects.remove(ob, do_unlink=True)


def nice_view(dist=None, xray=False):
    win, a = area3d()
    r3d = a.spaces.active.region_3d
    from mathutils import Euler
    r3d.view_rotation = Euler((math.radians(60), 0, math.radians(35))).to_quaternion()
    r3d.view_perspective = 'PERSP'
    with bpy.context.temp_override(**ov()):
        bpy.ops.view3d.view_all(center=False)
    if dist:
        r3d.view_distance = dist
    a.spaces.active.shading.show_xray = xray


def feat(kind, **kw):
    regen = sub("regen")
    f = regen.add_feature(bpy.context.scene, kind)
    with regen.suspended():
        for k, v in kw.items():
            setattr(f, k, v)
    return f


def report_errors():
    sc = bpy.context.scene.cadm
    for f in sc.features:
        print("FEATURE", f.name, f.kind, "error:", repr(f.error))


# ----------------------------------------------------------------------------
# scenarios: lists of (delay_seconds, function)
# ----------------------------------------------------------------------------

def s_menu():
    def a():
        clear_scene()
        print("PATCHED header:", 'header' in sub("mode")._patch, "fallback:", sub("mode")._patch.get('fallback'))
        shot("01_empty_scene")

    def b():
        with bpy.context.temp_override(**ov('HEADER')):
            bpy.ops.wm.call_menu(name="CADM_MT_mode")

    def c():
        shot("02_mode_menu_empty")

    return [(2.0, a), (0.5, b), (1.0, c)]


def s_menu_obj():
    def a():
        with bpy.context.temp_override(**ov()):
            bpy.ops.object.select_all(action='SELECT')
        with bpy.context.temp_override(**ov('HEADER')):
            bpy.ops.wm.call_menu(name="CADM_MT_mode")

    def c():
        shot("02b_mode_menu_cube")

    return [(2.0, a), (1.0, c)]


def s_flow():
    st = {}

    def enter():
        clear_scene()
        with bpy.context.temp_override(**ov()):
            bpy.ops.cadm.switch_mode(mode='CAD')
        print("MODE ACTIVE", bpy.context.scene.cadm.mode_active, "mm:", bpy.context.scene.unit_settings.scale_length)

    def s1():
        shot("03_cad_mode_empty")

    def build():
        with bpy.context.temp_override(**ov()):
            bpy.ops.cadm.add_primitive(prim='BOX')
        sc = bpy.context.scene.cadm
        f = sc.features[-1]
        f.size3 = (60, 40, 8)
        feat('FILLET', edge_rule='PARALLEL_Z', radius=4.0) if 'PARALLEL_Z' in [
            i.identifier for i in sc.features[0].bl_rna.properties['edge_rule'].enum_items] else None
        h = feat('HOLE', fastener="M5x8", show_hardware=True)
        for x in (-20, 20):
            p = h.points.add()
            p.co, p.no = (x, 0, 8), (0, 0, 1)
        h2 = feat('HOLE', fastener="M3x10", head='FLAT', hole_type='CLEARANCE')
        p = h2.points.add()
        p.co, p.no = (0, 12, 8), (0, 0, 1)
        sub("regen").regenerate(bpy.context.scene)
        sc.active_index = len(sc.features) - 2
        report_errors()
        nice_view(130)

    def s2():
        shot("04_part_with_holes")
        win, a = area3d()
        r3d = a.spaces.active.region_3d
        r3d.view_location = (24, -6, 6)
        r3d.view_distance = 32

    def s2b():
        shot("04b_hole_closeup")

    def sketch():
        with bpy.context.temp_override(**ov()):
            bpy.ops.cadm.new_sketch(plane='TOP')
        sc = bpy.context.scene.cadm
        f = next(f for f in sc.features if f.uid == sc.sketch_uid)
        f.plane_offset = 8.0
        e = f.entities.add()
        e.kind, e.p1, e.p2 = 'RECT', (0, -14), (30, 8)
        e2 = f.entities.add()
        e2.kind, e2.p1, e2.radius = 'CIRCLE', (0, -14), 3.0
        e2.select = True
        sub("overlay").invalidate()
        st['sk'] = f.uid

    def s3():
        shot("05_sketching")

    def finish():
        with bpy.context.temp_override(**ov()):
            bpy.ops.cadm.sketch_finish()
        feat('EXTRUDE', sketch_uid=st['sk'], operation='REMOVE', depth=3.0, flip=True)
        sub("regen").regenerate(bpy.context.scene)
        report_errors()

    def s4():
        shot("06_after_sketch_cut")

    def fit():
        feat('PRIMITIVE', prim='BOX', size3=(20, 20, 10), location=(70, 0, 0), operation='NEW')
        feat('PRIMITIVE', prim='CYLINDER', radius=4.2, height=12.0, location=(70, 0, -1), operation='REMOVE')
        feat('PRIMITIVE', prim='CYLINDER', radius=4.0, height=24.0, location=(70, 0, -2), operation='NEW')
        sub("regen").regenerate(bpy.context.scene)
        parts = sub("regen").part_objects(bpy.context.scene, hardware=False)
        pick = [o for o in parts if (o.matrix_world @ o.data.vertices[0].co).x > 50]
        with bpy.context.temp_override(**ov()):
            bpy.ops.object.select_all(action='DESELECT')
        for o in pick:
            o.select_set(True)
        bpy.context.view_layer.objects.active = pick[0]
        with bpy.context.temp_override(**ov()):
            bpy.ops.cadm.fit_check()
        for r in bpy.context.scene.cadm.fit_results:
            print("FIT", r.a, r.b, r.verdict, round(r.gap, 3), r.detail.replace("\n", " | "))
        win, a = area3d()
        r3d = a.spaces.active.region_3d
        from mathutils import Euler
        r3d.view_rotation = Euler((math.radians(65), 0, math.radians(30))).to_quaternion()
        r3d.view_perspective = 'PERSP'
        r3d.view_location = (70, 0, 5)
        r3d.view_distance = 55
        a.spaces.active.shading.show_xray = True

    def s5():
        shot("07_fit_check")

    def leave():
        win, a = area3d()
        a.spaces.active.shading.show_xray = False
        with bpy.context.temp_override(**ov()):
            bpy.ops.cadm.switch_mode(mode='OBJECT')
        sp = a.spaces.active
        ui = region(a, 'UI')
        print("RESTORED ui:", sp.show_region_ui, "toolbar:", sp.show_region_toolbar, "align:", ui.alignment)

    def s6():
        shot("08_back_to_object_mode")

    return [(2.0, enter), (1.0, s1), (0.3, build), (1.0, s2), (1.0, s2b), (0.3, sketch), (1.0, s3), (0.3, finish),
            (1.0, s4), (0.3, fit), (1.0, s5), (0.3, leave), (1.0, s6)]


def s_dialog():
    def a():
        clear_scene()
        with bpy.context.temp_override(**ov()):
            bpy.ops.cadm.switch_mode(mode='CAD')
            bpy.ops.cadm.add_primitive(prim='BOX')
        nice_view(120)

    def b():
        with bpy.context.temp_override(**ov()):
            bpy.ops.cadm.hole('INVOKE_DEFAULT')

    def c():
        shot("09_hole_dialog")

    return [(2.0, a), (1.0, b), (1.0, c)]


def s_print_panel():
    def a():
        clear_scene()
        with bpy.context.temp_override(**ov()):
            bpy.ops.cadm.switch_mode(mode='CAD')
            bpy.ops.cadm.add_feature(kind='COUPON')
        sub("regen").regenerate(bpy.context.scene)
        report_errors()
        nice_view(160)
        # open the Fit Check panel too
        win, a_ = area3d()

    def c():
        shot("10_coupon")

    return [(2.0, a), (1.5, c)]


def _win_xy(P):
    from bpy_extras import view3d_utils
    from mathutils import Vector
    win, a = area3d()
    reg = region(a, 'WINDOW')
    r3d = a.spaces.active.region_3d
    co = view3d_utils.location_3d_to_region_2d(reg, r3d, Vector(P))
    return int(reg.x + co.x), int(reg.y + co.y)


_MOUSE = [0, 0]


def mv(P):
    win, _a = area3d()
    x, y = _win_xy(P)
    _MOUSE[:] = [x, y]
    win.event_simulate(type='MOUSEMOVE', value='NOTHING', x=x, y=y)


def click():
    win, _a = area3d()
    x, y = _MOUSE
    win.event_simulate(type='LEFTMOUSE', value='PRESS', x=x, y=y)
    win.event_simulate(type='LEFTMOUSE', value='RELEASE', x=x, y=y)


def key(t, **mods):
    win, _a = area3d()
    x, y = _MOUSE
    win.event_simulate(type=t, value='PRESS', x=x, y=y, **mods)
    win.event_simulate(type=t, value='RELEASE', x=x, y=y, **mods)


def s_clicks():
    st = {}
    from mathutils import Quaternion

    def setup():
        clear_scene()
        with bpy.context.temp_override(**ov()):
            bpy.ops.cadm.switch_mode(mode='CAD')
        feat('PRIMITIVE', prim='BOX', size3=(60, 40, 8))
        sub("regen").regenerate(bpy.context.scene)
        win, a = area3d()
        r3d = a.spaces.active.region_3d
        r3d.view_rotation = Quaternion((1, 0, 0, 0))
        r3d.view_perspective = 'ORTHO'
        r3d.view_location = (0, 0, 8)
        r3d.view_distance = 95

    def hole():
        f = feat('HOLE', fastener="M4x10")
        st['hole'] = f.uid
        with bpy.context.temp_override(**ov()):
            bpy.ops.cadm.pick('INVOKE_DEFAULT', mode='HOLE')

    def h1():
        mv((20.3, 0.2, 8))

    def h1shot():
        shot("11_hole_hover")
        click()

    def h2():
        mv((-19.8, 9.7, 8))

    def h3():
        click()

    def h4():
        mv((0.4, -0.3, 8))

    def h5():
        click()

    def h6():
        key('RET')

    def hcheck():
        sc = bpy.context.scene.cadm
        f = sub("regen").find_feature(sc, st['hole'])
        print("HOLE POINTS", [tuple(round(c, 3) for c in p.co) for p in f.points], "error:", repr(f.error))
        shot("12_holes_placed")

    def sk0():
        with bpy.context.temp_override(**ov()):
            bpy.ops.cadm.new_sketch(plane='FACE')

    def sk1():
        mv((5, -14, 8))

    def sk2():
        click()

    def sk3():
        sc = bpy.context.scene.cadm
        f = next((f for f in sc.features if f.uid == sc.sketch_uid), None)
        print("SKETCH ON FACE", f and f.plane, f and tuple(round(c, 3) for c in f.origin),
              f and tuple(round(c, 3) for c in f.normal), "tool", sc.sketch_tool)
        st['sk'] = f.uid if f else 0
        mv((-10, -18, 8))

    def sk4():
        click()

    def sk5():
        mv((10, -10, 8))

    def sk6():
        click()

    def sk7():
        key('C')

    def sk8():
        mv((0, 14, 8))

    def sk9():
        click()

    def sk10():
        mv((3, 14, 8))

    def sk11():
        shot("13_sketch_drawing")
        click()

    def sk12():
        key('RET')

    def skcheck():
        sc = bpy.context.scene.cadm
        f = sub("regen").find_feature(sc, st['sk'])
        for e in f.entities:
            print("ENTITY", e.kind, tuple(round(c, 3) for c in e.p1), tuple(round(c, 3) for c in e.p2),
                  round(e.radius, 3))
        print("SKETCH OPEN", sc.sketch_uid)
        ex = feat('EXTRUDE', sketch_uid=st['sk'], operation='REMOVE', depth=3.0, flip=True)
        sub("regen").regenerate(bpy.context.scene)
        print("EXTRUDE error:", repr(ex.error), "info:", ex.info)

    def fil0():
        ob = next(o for o in sub("regen").part_objects(bpy.context.scene, hardware=False))
        f = feat('FILLET', edge_rule='PICKED', radius=2.0, target_ob=ob)
        st['fil'] = f.uid
        win, a = area3d()
        from mathutils import Euler
        r3d = a.spaces.active.region_3d
        r3d.view_rotation = Euler((math.radians(55), 0, math.radians(25))).to_quaternion()
        r3d.view_perspective = 'PERSP'
        r3d.view_location = (0, 0, 4)
        r3d.view_distance = 110
        with bpy.context.temp_override(**ov()):
            bpy.ops.cadm.pick('INVOKE_DEFAULT', mode='EDGE')

    def fil1():
        mv((0, -20, 8))      # front top edge

    def fil2():
        shot("14_edge_hover")
        click()

    def fil3():
        mv((30, 0, 4))       # right vertical? (the x=30 face) - top right edge region

    def fil4():
        key('RET')

    def filcheck():
        sc = bpy.context.scene.cadm
        f = sub("regen").find_feature(sc, st['fil'])
        print("FILLET picks", len(f.picks), "error:", repr(f.error), "info:", f.info, "rollback", sc.rollback)
        shot("15_fillet_done")

    seq = [setup, hole, h1, h1shot, h2, h3, h4, h5, h6, hcheck, sk0, sk1, sk2, sk3, sk4, sk5, sk6, sk7, sk8, sk9,
           sk10, sk11, sk12, skcheck, fil0, fil1, fil2, fil3, fil4, filcheck]
    return [(0.6 if fn is not setup else 2.0, fn) for fn in seq]


def s_context():
    def a():
        clear_scene()
        with bpy.context.temp_override(**ov()):
            bpy.ops.cadm.switch_mode(mode='CAD')
        feat('PRIMITIVE', prim='BOX', size3=(60, 40, 8))
        h = feat('HOLE', fastener="M4x10")
        for x in (-20, 20):
            p = h.points.add()
            p.co, p.no = (x, 0, 8), (0, 0, 1)
        feat('FILLET', edge_rule='ALL', radius=1.0)
        sub("regen").regenerate(bpy.context.scene)
        ob = sub("regen").part_objects(bpy.context.scene, hardware=False)[0]
        ob.select_set(True)
        bpy.context.view_layer.objects.active = ob
        nice_view(120)
        mv((10, -5, 8))

    def b():
        with bpy.context.temp_override(**ov()):
            bpy.ops.wm.call_menu(name="VIEW3D_MT_object_context_menu")

    def c():
        shot("16_context_menu")

    return [(2.0, a), (0.8, b), (1.0, c)]


def _vol(ob):
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    v = bm.calc_volume(signed=False)
    bm.free()
    return v


def s_regions():
    st = {}
    from mathutils import Euler, Vector

    def persp():
        win, a = area3d()
        r3d = a.spaces.active.region_3d
        r3d.view_rotation = Euler((math.radians(58), 0, math.radians(32))).to_quaternion()
        r3d.view_perspective = 'PERSP'
        r3d.view_location = (0, 0, 2)
        r3d.view_distance = 75

    def setup():
        clear_scene()
        with bpy.context.temp_override(**ov()):
            bpy.ops.cadm.switch_mode(mode='CAD')
        persp()
        sk = feat('SKETCH', plane='TOP')
        regen = sub("regen")
        with regen.suspended():
            for c in ((-6, 0), (6, 0)):
                e = sk.entities.add()
                e.kind = 'CIRCLE'
                e.p1 = c
                e.radius = 10
        st['sk'] = sk.uid
        regen.regenerate(bpy.context.scene)
        with bpy.context.temp_override(**ov()):
            bpy.ops.cadm.sketch_edit(uid=sk.uid)
        sc = bpy.context.scene.cadm
        sc.sketch_tool = 'SELECT'

    def s1():
        mv((0, -16, 0))
        print("SKETCH INFO", sub("regen").find_feature(bpy.context.scene.cadm, st['sk']).info)
        shot("17_sketch_regions")

    def s2():
        key('E', shift=True)       # Shift+E: finish and extrude

    def s3():
        from bl_ext.user_default.cad_mode.ops_pick import PICK  # noqa
        win, a = area3d()
        r3d = a.spaces.active.region_3d
        print("AFTER SHIFT+E pick:", PICK['running'], PICK['mode'], "view", r3d.view_perspective,
              "sketch open", bpy.context.scene.cadm.sketch_uid)
        mv((0, 0, 0))              # over the lens

    def s4():
        shot("18_region_hover")
        click()                    # lens off -> the two crescents

    def s5():
        key('FIVE')

    def s6():
        key('RET')                 # apply depth 5

    def s7():
        mv((-13, 0, 0))
        shot("19_regions_picked")

    def s8():
        key('RET')                 # done

    def s9():
        sc = bpy.context.scene.cadm
        ex = sc.features[-1]
        st['ex'] = ex.uid
        ob = sub("regen").part_objects(bpy.context.scene, hardware=False)[0]
        st['ob'] = ob.name
        lens = 2 * 100 * math.acos(12 / 20) - 6 * math.sqrt(400 - 144)
        union = 2 * math.pi * 100 - lens
        sk = sub("regen").find_feature(sc, st['sk'])
        print("EXTRUDE", ex.kind, "picked", ex.region_pick, len(ex.regions), "depth", round(ex.depth, 3),
              "error", repr(ex.error), "vol", round(_vol(ob), 1), "expect", round((union - lens) * 5, 1),
              "sketch shown", sk.show_sketch)

    def d1():
        # double-click the extrude in the feature list (two quick clicks on its row button)
        sc = bpy.context.scene.cadm
        idx = sub("regen").feature_index(sc, st['ex'])
        with bpy.context.temp_override(**ov('UI')):
            bpy.ops.cadm.feature_click('INVOKE_DEFAULT', index=0)
            bpy.ops.cadm.feature_click('INVOKE_DEFAULT', index=idx)
            bpy.ops.cadm.feature_click('INVOKE_DEFAULT', index=idx)
        from bl_ext.user_default.cad_mode.ops_pick import PICK  # noqa
        print("LIST DOUBLE-CLICK pick:", PICK['running'], PICK['mode'])

    def d2():
        key('ESC')

    def d3():
        sc = bpy.context.scene.cadm
        ex = sub("regen").find_feature(sc, st['ex'])
        from bl_ext.user_default.cad_mode.ops_pick import PICK  # noqa
        print("AFTER ESC pick:", PICK['running'], "regions kept", len(ex.regions), "feature still there",
              ex is not None)
        mv((-13, 0, 5))           # top face of the left crescent

    def d4():
        win, _a = area3d()
        x, y = _MOUSE
        for _ in range(2):
            win.event_simulate(type='LEFTMOUSE', value='PRESS', x=x, y=y)
            win.event_simulate(type='LEFTMOUSE', value='RELEASE', x=x, y=y)

    def d4b():
        from bl_ext.user_default.cad_mode.ops_pick import PICK  # noqa
        print("SIMULATED DOUBLE-CLICK pick:", PICK['running'])
        if not PICK['running']:
            # event_simulate can't make DOUBLE_CLICK events: run what the keymap item runs
            with bpy.context.temp_override(**ov()):
                print("edit_under_mouse:", bpy.ops.cadm.edit_under_mouse('INVOKE_DEFAULT'))
        km = bpy.context.window_manager.keyconfigs.addon.keymaps.get("Object Mode")
        print("KEYMAP", [(k.idname, k.type, k.value) for k in km.keymap_items] if km else None)

    def d5():
        from bl_ext.user_default.cad_mode.ops_pick import PICK  # noqa
        sc = bpy.context.scene.cadm
        print("VIEWPORT DOUBLE-CLICK pick:", PICK['running'], PICK['mode'], "active",
              sc.features[sc.active_index].name)
        key('RET')

    def h1():
        sc = bpy.context.scene.cadm
        sc.active_index = sub("regen").feature_index(sc, st['ex'])
        shot("21_feature_highlight")

    def p1():
        with bpy.context.temp_override(**ov()):
            bpy.ops.cadm.new_sketch('INVOKE_DEFAULT', plane='PICK')
        mv((16, 0, 14))           # on the Front plane, above the part

    def p2():
        shot("20_pick_plane")
        click()

    def p3():
        sc = bpy.context.scene.cadm
        f = sub("regen").find_feature(sc, sc.sketch_uid)
        win, a = area3d()
        print("PLANE PICK sketch plane:", f and f.plane, "view", a.spaces.active.region_3d.view_perspective)
        with bpy.context.temp_override(**ov()):
            bpy.ops.cadm.sketch_finish()

    def p4():
        win, a = area3d()
        print("AFTER FINISH view", a.spaces.active.region_3d.view_perspective)
        report_errors()

    seq = [(2.0, setup), (1.0, s1), (0.6, s2), (0.8, s3), (0.6, s4), (0.6, s5), (0.4, s6), (0.8, s7), (0.6, s8),
           (0.8, s9), (0.6, d1), (0.8, d2), (0.8, d3), (0.6, d4), (0.6, d4b), (0.8, d5), (0.8, h1), (0.8, p1), (0.8, p2),
           (0.8, p3), (0.8, p4)]
    return seq


FAKE_ORCA = """#!/bin/sh
# Stands in for orca-slicer: records how CAD Mode started it, then runs the real Orca
# (Flathub) on X11 with scratch settings, never the user's own Orca settings.
{ echo "ARGS $*"; echo "LD_PRELOAD=${LD_PRELOAD-unset} PYTHONPATH=${PYTHONPATH-unset}"; } > "@D@/launched.txt"
exec flatpak run --filesystem="@D@" --socket=x11 --nosocket=wayland --env=GDK_BACKEND=x11 \\
  --env=SSL_CERT_FILE=/etc/pki/tls/certs/ca-bundle.crt com.orcaslicer.OrcaSlicer --datadir "@D@/dd" "$@"
"""


def s_orca():
    """Open in Orca Slicer from the real UI.  Needs CADM_TEST_DIR (a scratch folder) and
    the Orca Flatpak.  Note: any `flatpak run` creates ~/.var/app/com.orcaslicer.OrcaSlicer;
    remove it afterwards if the user had never run Orca."""
    import subprocess
    from pathlib import Path
    D = os.environ["CADM_TEST_DIR"]
    os.makedirs(os.path.join(D, "dd"), exist_ok=True)
    with open(os.path.join(D, "fake-orca.sh"), "w") as fh:
        fh.write(FAKE_ORCA.replace("@D@", D))
    os.chmod(os.path.join(D, "fake-orca.sh"), 0o755)
    st = {}

    def instances():
        out = subprocess.run(["flatpak", "ps", "--columns=instance,application"], capture_output=True, text=True).stdout
        return {ln.split()[0] for ln in out.splitlines() if "OrcaSlicer" in ln}

    def a():
        clear_scene()
        with bpy.context.temp_override(**ov()):
            bpy.ops.cadm.switch_mode(mode='CAD')
        feat('PRIMITIVE', prim='BOX', size3=(60, 40, 8))
        h = feat('HOLE', fastener="M4x10")
        for x in (-20, 20):
            p = h.points.add()
            p.co, p.no = (x, 0, 8), (0, 0, 1)
        feat('FILLET', edge_rule='ALL', radius=1.0)
        feat('PRIMITIVE', prim='CYLINDER', radius=8.0, height=20.0, location=(55, 0, 0), operation='NEW')
        sub("regen").regenerate(bpy.context.scene)
        cops = sub("ops")
        print("ORCA AUTO-DETECT:", sub("slicer").describe(sub("slicer").find_orca()))
        print("ADDON KEYS:", [a.module for a in bpy.context.preferences.addons if "cad" in a.module])
        p = sub("prefs").get_prefs()
        if p is None:
            # --addons with --factory-startup loads the module without a preferences entry
            a_ = bpy.context.preferences.addons.new()
            a_.module = "bl_ext.user_default.cad_mode"
            p = sub("prefs").get_prefs()
        print("PREFS FOUND:", p is not None)
        if p is not None:
            print("PREF DEFAULTS: orca", repr(p.orca_path), "folder", repr(p.export_dir),
                  "-> folder", cops.slicer_folder())
        if p is not None:
            p.orca_path = os.path.join(D, "fake-orca.sh")
            p.export_dir = os.path.join(D, "out")
        # never the real Orca or the real Documents folder, whatever the prefs do
        fake = os.path.join(D, "fake-orca.sh")
        real_cmd, real_folder = cops.orca_command, cops.slicer_folder
        st['cmd'] = real_cmd()
        st['folder'] = real_folder()
        cops.orca_command = lambda: real_cmd() if real_cmd() == [fake] else [fake]
        cops.slicer_folder = lambda: real_folder() if str(real_folder()).startswith(D) else Path(D) / "out"
        print("PREFS USED: orca", st['cmd'], "folder", st['folder'])
        for o in bpy.context.selected_objects:
            o.select_set(False)
        nice_view(170)
        mv((0, -30, 0))

    def b():
        with bpy.context.temp_override(**ov()):
            bpy.ops.wm.call_menu(name="VIEW3D_MT_object_context_menu")

    def c():
        shot("22_orca_menu")
        key('ESC')

    def d():
        st['before'] = instances()
        with bpy.context.temp_override(**ov()):
            print("OPEN IN ORCA:", bpy.ops.cadm.open_in_orca())
        print("LAST EXPORT:", bpy.context.scene.cadm.last_export)

    def e():
        shot("23_orca_sent")

    def f():
        print("LAUNCHED:", open(os.path.join(D, "launched.txt")).read().strip().replace("\n", " | "))
        r = subprocess.run(["python3", os.path.join(os.path.dirname(os.path.abspath(__file__)), "xshot.py"),
                            os.path.join(D, "orca_gui.png")],
                           capture_output=True, text=True)
        print("XSHOT:", r.stdout.strip(), r.stderr.strip()[-300:])

    def p1():
        with bpy.context.temp_override(**ov()):
            bpy.ops.preferences.addon_show(module="bl_ext.user_default.cad_mode")

    def p2():
        for w in bpy.context.window_manager.windows:
            if w.screen.areas[0].type == 'PREFERENCES':
                with bpy.context.temp_override(window=w):
                    bpy.ops.screen.screenshot(filepath=os.path.join(OUT, "24_orca_prefs.png"))
                print("SHOT prefs")

    def g():
        new = instances() - st.get('before', set())
        for inst in new:
            subprocess.run(["flatpak", "kill", inst])
        print("KILLED ORCA INSTANCES:", len(new))

    return [(2.0, a), (1.0, b), (1.0, c), (0.6, d), (1.5, e), (35.0, f), (1.0, g), (0.5, p1), (1.5, p2)]


SCENARIOS = {'orca': s_orca, 'regions': s_regions, 'context': s_context, 'clicks': s_clicks, 'menu': s_menu, 'menu_obj': s_menu_obj, 'flow': s_flow, 'dialog': s_dialog,
             'coupon': s_print_panel}


def close_splash():
    win = bpy.context.window_manager.windows[0]
    try:
        win.event_simulate(type='MOUSEMOVE', value='NOTHING', x=win.width // 2, y=win.height // 2)
        win.event_simulate(type='ESC', value='PRESS')
        win.event_simulate(type='ESC', value='RELEASE')
    except Exception as e:  # needs --enable-event-simulate
        print("no event simulate:", e)


def run():
    steps = [(1.0, close_splash)] + SCENARIOS[SCENARIO]()
    it = iter(steps)

    def tick():
        try:
            delay, fn = next(it)
        except StopIteration:
            print("SCENARIO DONE", SCENARIO)
            bpy.ops.wm.quit_blender()
            return None
        try:
            fn()
        except Exception:
            traceback.print_exc()
            print("STEP FAILED", fn.__name__)
        return delay

    first = steps[0][0]
    bpy.app.timers.register(tick, first_interval=first)


run()
