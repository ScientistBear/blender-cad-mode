import sys, os, math, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import bpy, bmesh
import cad_mode
cad_mode.register()
from cad_mode import regen, units, fasteners, geom
sc = bpy.context.scene
for ob in list(bpy.data.objects): bpy.data.objects.remove(ob)
units.set_mm(sc) if False else None
us = sc.unit_settings; us.system='METRIC'; us.scale_length=0.001; us.length_unit='MILLIMETERS'
f = regen.add_feature(sc, 'PRIMITIVE'); f.prim='BOX'; f.size3=(30,20,10); f.operation='NEW'
h = regen.add_feature(sc, 'HOLE'); h.fastener = "M5 8mm"
p = h.points.add(); p.co=(0,0,10); p.no=(0,0,1)
t=time.time(); regen.regenerate(sc); print("REGEN ms", (time.time()-t)*1000)
for ft in sc.cadm.features: print("FEAT", ft.name, ft.kind, "ERR:", ft.error, "| INFO:", ft.info.replace("\n"," / "))
for ob in sc.objects:
    bm = bmesh.new(); bm.from_mesh(ob.data)
    print("OBJ", ob.name, ob.cadm.part_key, ob.cadm.hardware, "verts", len(bm.verts), "vol", round(bm.calc_volume(),3), "closed", geom.is_closed(bm))
print("SIZE", h.size, h.screw_length)
