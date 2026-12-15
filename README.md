# CAD Mode for Blender

An Onshape-style parametric CAD workspace inside Blender (4.2+, built and tested on 5.3.1).
It adds **CAD Mode** to the 3D View's mode menu, right under Edit Mode. It is also there
when the scene is empty, so you can start a part from nothing.

![layout](docs/04_part_with_holes.png)

| Fit check with legend | Right-click menu |
|---|---|
| ![fit check](docs/07_fit_check.png) | ![context menu](docs/16_context_menu.png) |

## Install

Download `cad_mode-1.3.0.zip` from the [latest release](https://github.com/ScientistBear/blender-cad-mode/releases/latest).
Don't unzip it.

- **In Blender** (Windows, macOS or Linux): drag the zip into the Blender window, or use
  *Edit › Preferences › Get Extensions › ▾ (top right) › Install from Disk…* and pick the zip.
- **Command line**, with Blender closed (do **not** add `--factory-startup` here, because it would save factory preferences over yours):

```bash
blender --command extension install-file -r user_default -e cad_mode-1.3.0.zip
```

On Windows that is `& "C:\Program Files\Blender Foundation\Blender 5.3\blender.exe" --command extension install-file -r user_default -e "$HOME\Downloads\cad_mode-1.3.0.zip"` in PowerShell
(Steam installs are in `C:\Program Files (x86)\Steam\steamapps\common\Blender\blender.exe`).
[docs/install-with-ai.md](docs/install-with-ai.md) has a prompt you can give an AI assistant to do this for you.

To update, install the newer zip the same way: it replaces the old version.

Build the zip from source:

```bash
blender --factory-startup --command extension build --source-dir cad_mode --output-dir dist
```

## Using it

* **Enter CAD Mode** from the mode menu in the 3D View header. You can also use the Ctrl+Tab mode pie or **Ctrl+Alt+C**.
  The first time, a scene with nothing in it is switched to millimetres (1 unit = 1 mm, like slicers).
* **Layout** (Onshape-like, Blender look):
  * The feature list is on the left (sidebar *CAD* tab). Each row shows the feature's key value (`M5x8 ×2`, `R2`, `60×40×8`, `−thru`).
    It has a rollback bar, suppress and visibility toggles, and the selected feature's settings below it.
    An empty scene shows a *Start a part* card: sketch on Top or Front, a box, a cylinder or a fit coupon.
  * The tool header holds the feature toolbar in groups: select, create, modify, pattern and combine, check and print.
    The main tools (Sketch, Extrude, Fillet, Hole, Fit Check) keep their names when the window is wide enough.
  * Right-click in the view for a CAD menu: edit the feature that made the clicked part, sketch on a face,
    screw hole, fillet, fit check, measure, hide or isolate, export, or leave CAD Mode.
  * While sketching or placing holes, a hint bar at the bottom of the view lists the keys.
  * The header menus are Sketch, Feature, Fasteners and Analyze.
  * The printer and material picker is at the top right.
  * The default Top / Front / Right planes and the origin are drawn in the view.
  * Only sharp edges are drawn, so the model looks like a CAD model rather than a mesh.
* **Sketch**: click **Sketch**, then click the Top, Front or Right plane or a flat face of a part
  (the ▾ next to it picks a plane directly). The view turns to face the sketch and turns back when you finish.
  * Tool keys: L line, R rectangle, C circle, A arc, O slot, G polygon, P point, S select.
  * While drawing, type numbers to set an exact size. Tab moves to the next value.
  * Snapping goes to points, centres and the grid. Hold Ctrl to turn grid snap off; Shift gives a finer step.
  * Lines lock horizontal or vertical when you draw close to straight.
  * Select tool: drag points to edit, X to delete, Q to toggle construction geometry. Enter finishes the sketch.
  * **Regions** work like Onshape: wherever curves cross, the sketch is split into separate closed areas.
    Two overlapping circles give three regions (two crescents and the lens in the middle), and each one is shaded.
  * **Extrude** / **Revolve** sit in the sketch toolbar (or press Shift+E). They finish the sketch and go straight to region picking.

![sketch regions](docs/17_sketch_regions.png)

* **Extrude and Revolve**: click the regions to use. The part updates as you click; click a region again to drop it.
  * With nothing clicked, every closed area that isn't a hole is used, merged into one shape.
  * Type a number and press Enter for the depth (or the angle). F flips, T toggles through-all,
    N / A / R / I switch between New, Add, Remove and Intersect.
  * Enter or right-click accepts. Esc cancels: it removes a feature you just started, or undoes your changes to an existing one.
  * The sketch is hidden once a feature uses it (turn it back on with its eye in the feature list).
  * Picks are stored as points inside the regions, so they survive small edits to the sketch.
    If an edit removes a picked region, the feature says so.

| Hover a region | Two crescents picked, 5 mm |
|---|---|
| ![hover](docs/18_region_hover.png) | ![picked](docs/19_regions_picked.png) |

* **Double-click to edit**: double-click a feature in the list, or a face of a part in the view, to edit the feature that made it.
  Sketches reopen; Extrude and Revolve go back to region picking; Holes go back to placing; Fillets go back to picking edges.
  Clicking a feature in the list tints the faces it made. You can rename a feature at the top of its panel.
* **Features**: Extrude (new / add / remove / intersect, blind / symmetric / two-sided / through all), Revolve,
  Loft, Sweep, Fillet, Chamfer, Shell, Linear and Circular Pattern, Mirror, Boolean, and primitives.
  Everything stays editable, and changing an early feature rebuilds everything after it.
  You can move a part with Blender's Move tool, and it keeps that position when it rebuilds.
* **Screw holes** (*Fasteners › Screw Hole*, or the Hole button):
  * Type the screw the way you'd say it, for example `M5x8`, `m5 8mm`, `M3 x 12` or `M5x0.8x8`. Sizes go from M1.6 to M12.
  * Pick the head: socket, button, countersunk, pan, hex or none.
  * Pick the hole type: clearance, self-tap, heat-set insert, printed ISO thread or nut trap.
  * The hole is sized for that screw on your printer, using the printer-tuned clearance or ISO 273.
  * The counterbore or countersink and the depth follow from the screw length.
  * Then click faces to drop holes. They snap to the grid and to the part's centre lines. Click a hole again to remove it.
  * The panel lists the clearances and their fit grades. *Show Screws* adds the matching screw (and nut) so you can check the assembly.
* **Smoothness** (*Printer & Smoothness* panel): every curve's polygon count is worked out from its own radius.
  * The settings are a maximum chord deviation and a maximum facet angle.
  * Default *Fine* is 0.01 mm deviation and 4° facets, which is below what an FDM printer can resolve.
  * Small holes don't get thousands of faces, and big arcs don't show flats.
  * Holes are circumscribed, so a printed hole is never smaller than the size you set.
* **Fit check** (*Analyze › Fit Check*): select two parts, or one part to check it against everything it touches.
  * It reports any overlap volume and depth, the tightest gap between facing surfaces, and faces that touch.
  * It grades the fit as interference, press, snug, sliding, loose or very loose for the chosen printer and material, and says whether a print-in-place gap would fuse.
  * The surfaces are coloured by fit. X-Ray is turned on so you can see the mating faces inside.
    A legend in the corner gives the colour for each fit grade with its gap range for your printer, and each pair's result.
  * There is also a fit calculator (shaft Ø against hole Ø) with a list of common parts: bearings, magnets, dowels, NEMA 17 shafts.
* **Printers**: 22 profiles (Prusa, Bambu Lab, Creality, Voron, Elegoo, Anycubic, resin, SLS) plus material adders.
  These values are typical starting points. Every printer and slicer profile is a bit different, so calibrate:
  1. *Fasteners › Fit Test Coupon* makes a peg and a plate of graded holes, or a set of print-in-place rings.
  2. Print it and note which gap gives each fit.
  3. Save the result as your own printer in the *Calibrate* box. It is stored in the add-on preferences.
* **Open in Orca Slicer** (the ▶ Orca button at the right of the toolbar, the right-click menu, *Analyze*, or the Parts panel):
  * It saves the selected parts, or all printable parts, as a 3MF in millimetres and opens it in Orca Slicer.
    Every part is its own object, with its name from the part list. Screws and other hardware are left out.
  * The file goes next to the .blend file with the same name (`bracket.blend` → `bracket.3mf`), or into
    *Documents/CAD Mode* while the .blend isn't saved.
  * Sending again replaces that 3MF. A file Orca saved there as a project is never replaced: you get `bracket-2.3mf` instead.
  * Parts keep their layout. If two of them overlap seen from above (an assembly, or one stacked on another),
    they're laid out side by side instead, because a slicer would print them fused together.
  * Orca is found by itself: on Windows in *Program Files* or from its installer entry; on macOS in *Applications*;
    on Linux on the PATH, as an AppImage in *Applications* or *Downloads*, or as the Flathub app.
    Steam's Blender runs inside Steam's runtime container, so it starts Orca on the real system and Orca stays open when Blender closes.
  * The preferences show which Orca it found. You can also point it at a different program there (any slicer that
    opens a 3MF from the command line works) or pick another export folder.
  * Orca shows its setup wizard the first time it opens. Pick your printer there, and the parts are waiting on the plate.
* **Export 3MF…** / **Export STL…** (*Analyze*) write the same parts to a file you choose, for any slicer.
  **Mass Properties** gives volume, mass for the chosen material, and the bounding box.

| Right-click › Open in Orca Slicer | The parts in Orca Slicer |
|---|---|
| ![menu](docs/22_orca_menu.png) | ![orca](docs/25_orca_opened.png) |

Add-on preferences let you choose whether the feature list goes left or right, whether the tool column is hidden, toolbar labels, auto-millimetres, sharp-edge drawing, the slicer and export folder, and your calibrated printers.

## How it works

* `regen.py`: the feature list is the source of truth. Every change rebuilds all parts in order, the way a Part Studio does.
* Solids are bmesh meshes. Booleans use Blender's Manifold solver, falling back to Exact.
* `fasteners.py` holds the ISO metric screw table (ISO 4762, 7380, 10642, 7045, 4017, 4032, ISO 273) and the hole design.
* `printers.py` holds the printer profiles and fit grading.
* `resolution.py` holds the adaptive segment counts.
* `fitcheck.py` is the clearance analysis (BVH sampling plus an intersect Boolean).
* `slicer.py` writes the 3MF (core spec, millimetres, one object per part) and finds and starts Orca Slicer.
* `mode.py` adds CAD Mode to Blender's mode menu, which is hard-coded in C. It does this by rewriting the 3D View header's mode dropdown when the add-on loads; if that fails it falls back to a header button.

## Limits

* It's mesh based, not a B-rep kernel. Fillets use Blender's bevel and can fail on very complex edge loops; the feature shows the error.
* Sketches use exact typed values and snapping. There is no constraint solver and no trim tool yet.
* Printed threads are modelled faithfully, but below about M4 an FDM printer can't really make them. Use self-tap or inserts for those.

## Tests

```bash
blender -b --factory-startup --python tests/run_tests.py
```

38 headless tests: spec parsing, segment counts, exact hole volumes, every hole type × head, every feature,
coupons, rollback and suppress, moved parts, fit grading (sliding, interference, loose, contact, far apart, printer switch),
STL scale, mass, icons, the feature-list values and UI patches, sketch regions (overlapping circles, islands,
merged holes, lines that split or don't split an area), picked regions surviving edits, faces knowing their feature,
3MF export (sizes, volumes, outward normals on mirrored parts, layout kept or spread), Open in Orca Slicer
(file naming, never replacing an Orca project, Orca missing or failing), finding Orca on Linux, Windows and macOS
(including from inside a sandbox), detached launching, and re-registration.

The Orca export was also checked against Orca Slicer 2.5.4 itself: its command line (`--inspect-mesh`) reads the parts
with the right names, sizes and triangle counts, and the Orca window opens them on the plate.

`tests/gui_shots.py` drives a real Blender window with simulated clicks. It places holes, sketches on a face, picks fillet edges and runs the fit check, saving screenshots
(see its docstring for the command).
