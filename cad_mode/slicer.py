"""Send parts to a slicer: a small 3MF writer and an Orca Slicer launcher.

3MF keeps every part as its own named object, in millimetres, so the slicer
gets the same parts the feature list shows.  Orca Slicer, Bambu Studio,
PrusaSlicer and Cura all read it.
"""

import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import quoteattr

APP_TAG = "CAD Mode for Blender"
FLATPAK_IDS = ("com.orcaslicer.OrcaSlicer", "io.github.softfever.OrcaSlicer")
LINUX_NAMES = ("orca-slicer", "OrcaSlicer", "orcaslicer")

_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
    ' <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
    ' <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>\n'
    '</Types>\n')
_RELS = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
    ' <Relationship Target="/3D/3dmodel.model" Id="rel0" '
    'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>\n'
    '</Relationships>\n')


# ---------------------------------------------------------------------------
# Meshes

def part_meshes(parts, depsgraph, mm_per_unit):
    """Each part as (name, verts, tris): world-space millimetres, modifiers applied,
    triangulated, only the vertices the triangles use."""
    out = []
    for ob in parts:
        ev = ob.evaluated_get(depsgraph)
        me = ev.to_mesh()
        try:
            me.calc_loop_triangles()
            mw = ev.matrix_world
            flip = mw.determinant() < 0          # mirrored objects: keep normals pointing out
            remap, verts, tris = {}, [], []
            for t in me.loop_triangles:
                ids = []
                for vi in t.vertices:
                    j = remap.get(vi)
                    if j is None:
                        j = remap[vi] = len(verts)
                        co = mw @ me.vertices[vi].co
                        verts.append((co.x * mm_per_unit, co.y * mm_per_unit, co.z * mm_per_unit))
                    ids.append(j)
                tris.append((ids[0], ids[2], ids[1]) if flip else tuple(ids))
        finally:
            ev.to_mesh_clear()
        if tris:
            out.append((ob.name, verts, tris))
    return out


def _bounds(verts):
    xs, ys, zs = zip(*verts)
    return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))


def _num(v):
    s = f"{v:.4f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


GAP_MM = 5.0         # between parts laid out in a row
ROW_MM = 200.0       # start a new row past this width (fits most beds)


def plate_layout(boxes):
    """Where each part's footprint centre goes on the plate, and whether the parts
    had to be spread out.  Parts keep their places from the model unless two of them
    overlap seen from above (an assembly, a stack): a slicer would print those fused,
    so then they go in rows with a gap.  The result is centred on x = y = 0."""
    n = len(boxes)

    def clash(a, b):
        return (a[0][0] < b[1][0] + 1.0 and b[0][0] < a[1][0] + 1.0 and
                a[0][1] < b[1][1] + 1.0 and b[0][1] < a[1][1] + 1.0)

    spread = any(clash(boxes[i], boxes[j]) for i in range(n) for j in range(i + 1, n))
    sizes = [(b[1][0] - b[0][0], b[1][1] - b[0][1]) for b in boxes]
    if not spread:
        centres = [((b[0][0] + b[1][0]) / 2, (b[0][1] + b[1][1]) / 2) for b in boxes]
    else:
        centres, x, y, row_d = [], 0.0, 0.0, 0.0
        for w, d in sizes:
            if x > 0 and x + w > ROW_MM:
                x, y, row_d = 0.0, y - row_d - GAP_MM, 0.0
            centres.append((x + w / 2, y - d / 2))
            x += w + GAP_MM
            row_d = max(row_d, d)
    lo_x = min(c[0] - s[0] / 2 for c, s in zip(centres, sizes))
    hi_x = max(c[0] + s[0] / 2 for c, s in zip(centres, sizes))
    lo_y = min(c[1] - s[1] / 2 for c, s in zip(centres, sizes))
    hi_y = max(c[1] + s[1] / 2 for c, s in zip(centres, sizes))
    mx, my = (lo_x + hi_x) / 2, (lo_y + hi_y) / 2
    return [(cx - mx, cy - my) for cx, cy in centres], spread


def model_xml(meshes, version=""):
    """The 3D/3dmodel.model document and whether the parts were spread out.
    Each object's mesh is centred on its own footprint with its bottom at z = 0
    (what slicers expect of an object origin); the build item puts it on the plate."""
    boxes = [_bounds(v) for _n, v, _t in meshes]
    centres, spread = plate_layout(boxes)
    tag = f"{APP_TAG} {version}".strip()
    w = ['<?xml version="1.0" encoding="UTF-8"?>\n',
         '<model unit="millimeter" xml:lang="en-US" '
         'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">\n',
         f' <metadata name="Application">{tag}</metadata>\n',
         ' <resources>\n']
    items = []
    for i, ((name, verts, tris), ((x0, y0, z0), (x1, y1, _z1)), (cx, cy)) in enumerate(
            zip(meshes, boxes, centres), 1):
        ox, oy, oz = (x0 + x1) / 2, (y0 + y1) / 2, z0
        w.append(f'  <object id="{i}" type="model" name={quoteattr(name)}>\n   <mesh>\n    <vertices>\n')
        w.extend(f'     <vertex x="{_num(x - ox)}" y="{_num(y - oy)}" z="{_num(z - oz)}"/>\n'
                 for x, y, z in verts)
        w.append('    </vertices>\n    <triangles>\n')
        w.extend(f'     <triangle v1="{a}" v2="{b}" v3="{c}"/>\n' for a, b, c in tris)
        w.append('    </triangles>\n   </mesh>\n  </object>\n')
        items.append(f'  <item objectid="{i}" transform="1 0 0 0 1 0 0 0 1 {_num(cx)} {_num(cy)} 0"/>\n')
    w.append(' </resources>\n <build>\n')
    w.extend(items)
    w.append(' </build>\n</model>\n')
    return "".join(w), spread


def write_3mf(path, meshes, version=""):
    """Write the 3MF atomically.  Returns True if the parts were spread out."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    xml, spread = model_xml(meshes, version)
    tmp = path.with_name(path.name + ".part")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", _CONTENT_TYPES)
        z.writestr("_rels/.rels", _RELS)
        z.writestr("3D/3dmodel.model", xml)
    os.replace(tmp, path)
    return spread


def is_ours(path):
    """True if the 3MF at path was written by this add-on (and not since saved
    over by a slicer as a project)."""
    try:
        with zipfile.ZipFile(path) as z, z.open("3D/3dmodel.model") as f:
            head = f.read(4096).decode("utf-8", "replace")
    except (OSError, KeyError, zipfile.BadZipFile):
        return False
    return f'name="Application">{APP_TAG}' in head


# ---------------------------------------------------------------------------
# Where to save

def documents_dir():
    home = Path.home()
    for d in (home / "Documents", home / "documents"):
        if d.is_dir():
            return d
    return home


def export_path(folder, stem):
    """folder/stem.3mf, unless a file there that we didn't write (an Orca project
    saved over it, say) would be replaced: then stem-2.3mf, stem-3.3mf, ..."""
    folder = Path(folder)
    stem = "".join(c if c not in '<>:"/\\|?*' else "_" for c in stem).strip() or "Part"
    for n in range(1, 1000):
        p = folder / (f"{stem}.3mf" if n == 1 else f"{stem}-{n}.3mf")
        if not p.exists() or is_ours(p):
            return p
    return folder / f"{stem}-{os.getpid()}.3mf"


# ---------------------------------------------------------------------------
# Finding and starting Orca Slicer

HOST_PREFIXES = (["flatpak-spawn", "--host"], ["steam-runtime-launch-client", "--alongside-steam", "--"])


def _sandboxed():
    """Blender as a Flatpak, or inside Steam's Linux runtime container (pressure-vessel)."""
    return (os.path.exists("/.flatpak-info") or os.path.exists("/run/pressure-vessel")
            or os.environ.get("container") == "pressure-vessel")


def _host_prefix():
    """The command prefix that runs a program on the real system when Blender is
    sandboxed, [] when sandboxed with no way out, None when not sandboxed."""
    if not _sandboxed():
        return None
    if shutil.which("flatpak-spawn"):
        return list(HOST_PREFIXES[0])
    if os.environ.get("SRT_LAUNCHER_SERVICE_ALONGSIDE_STEAM") and shutil.which("steam-runtime-launch-client"):
        return list(HOST_PREFIXES[1])
    return []


def _split_prefix(cmd):
    for pre in HOST_PREFIXES:
        if cmd[:len(pre)] == pre:
            return pre, cmd[len(pre):]
    return [], list(cmd)


def _clean_env():
    env = dict(os.environ)
    if sys.platform.startswith("linux"):
        # Steam's runtime and overlay (and Blender's Python) must not leak into the slicer.
        for k in ("LD_PRELOAD", "LD_LIBRARY_PATH", "PYTHONHOME", "PYTHONPATH"):
            env.pop(k, None)
    return env


def _probe_host(pre):
    """Look for Orca on the real system from inside a sandbox."""
    script = ('for n in ' + ' '.join(LINUX_NAMES) + '; do p=$(command -v "$n") && { echo "bin:$p"; exit 0; }; done; '
              'for id in ' + ' '.join(FLATPAK_IDS) + '; do flatpak info --show-ref "$id" >/dev/null 2>&1 '
              '&& { echo "flatpak:$id"; exit 0; }; done; exit 1')
    try:
        r = subprocess.run(pre + ["sh", "-c", script], capture_output=True, text=True, timeout=10, env=_clean_env())
    except (OSError, subprocess.SubprocessError):
        return None
    lines = r.stdout.strip().splitlines()
    if r.returncode != 0 or not lines:
        return None
    kind, _, what = lines[-1].partition(":")
    if kind == "bin":
        return pre + [what]
    if kind == "flatpak":
        return pre + ["flatpak", "run", what]
    return None


def _windows_candidates():
    c = []
    for env in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base:
            c += [Path(base) / "OrcaSlicer" / "orca-slicer.exe",
                  Path(base) / "Programs" / "OrcaSlicer" / "orca-slicer.exe"]
    try:
        import winreg
    except ImportError:
        return c
    key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (0, getattr(winreg, "KEY_WOW64_32KEY", 0)):
            try:
                root = winreg.OpenKey(hive, key, 0, winreg.KEY_READ | view)
            except OSError:
                continue
            with root:
                for i in range(winreg.QueryInfoKey(root)[0]):
                    try:
                        with winreg.OpenKey(root, winreg.EnumKey(root, i)) as k:
                            if "orca" not in str(winreg.QueryValueEx(k, "DisplayName")[0]).lower():
                                continue
                            for value in ("DisplayIcon", "InstallLocation"):
                                try:
                                    v = str(winreg.QueryValueEx(k, value)[0]).split(",")[0].strip('"')
                                except OSError:
                                    continue
                                p = Path(v)
                                c.append(p if p.suffix.lower() == ".exe" else p / "orca-slicer.exe")
                    except OSError:
                        continue
    return c


def _flatpak_installed(app_id):
    roots = [Path.home() / ".local/share/flatpak/app", Path("/var/lib/flatpak/app")]
    return any((r / app_id).is_dir() for r in roots)


def _appimages():
    home = Path.home()
    for d in (home / "Applications", home / "AppImages", home / ".local/bin", home / "Downloads", Path("/opt")):
        try:
            hits = sorted(p for p in d.iterdir() if p.is_file() and "orca" in p.name.lower()
                          and p.name.lower().endswith(".appimage"))
        except OSError:
            continue
        if hits:
            return hits[-1]
    return None


def find_orca(custom=""):
    """The command that starts Orca Slicer (file paths get added after it), or None."""
    pre = _host_prefix() if sys.platform.startswith("linux") else None
    if custom:
        p = Path(custom).expanduser()
        if sys.platform == "darwin" and p.suffix == ".app" and p.is_dir():
            return ["open", "-a", str(p)]
        if p.is_file():
            return (pre or []) + [str(p)]
        return None
    if sys.platform == "win32":
        for p in _windows_candidates():
            if p.is_file():
                return [str(p)]
        found = shutil.which("orca-slicer")
        return [found] if found else None
    if sys.platform == "darwin":
        for p in (Path("/Applications/OrcaSlicer.app"), Path.home() / "Applications/OrcaSlicer.app"):
            if p.is_dir():
                return ["open", "-a", str(p)]
        return None
    if pre:
        # Sandboxed (Steam's runtime, Flatpak Blender): ask the real system.
        found = _probe_host(pre)
        if found:
            return found
        app = _appimages()
        return pre + [str(app)] if app else None
    for name in LINUX_NAMES:
        found = shutil.which(name)
        if found:
            return [found]
    app = _appimages()
    if app:
        return [str(app)]
    for app_id in FLATPAK_IDS:
        if _flatpak_installed(app_id):
            return ["flatpak", "run", app_id]
    return None


def describe(cmd):
    if not cmd:
        return "not found"
    pre, inner = _split_prefix(cmd)
    if inner[:2] == ["flatpak", "run"]:
        text = f"Flatpak {inner[-1]}"
    else:
        text = inner[-1]
    return text + (" (started outside Blender's sandbox)" if pre else "")


def sandbox_blocks(cmd, path):
    """A Flatpak Orca only sees the home folder and removable drives."""
    if not cmd or "flatpak" not in cmd:
        return False
    p = Path(path).resolve()
    ok = [Path.home().resolve(), Path("/mnt"), Path("/media"), Path("/run/media")]
    return not any(p == r or r in p.parents for r in ok)


def launch(cmd, path):
    """Start the slicer on path, detached from Blender, so it stays open when Blender
    closes.  Raises OSError if it can't start."""
    pre, inner = _split_prefix(list(cmd))
    if pre:
        # flatpak-spawn passes signals on, and Steam stops everything in its container
        # when Blender quits: have the real system start Orca in its own session instead.
        argv = pre + ["sh", "-c", 'setsid "$@" </dev/null >/dev/null 2>&1 &', "sh"] + inner + [str(path)]
    else:
        argv = inner + [str(path)]
    kw = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
              env=_clean_env(), close_fds=True)
    if sys.platform == "win32":
        kw["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    return subprocess.Popen(argv, **kw)
