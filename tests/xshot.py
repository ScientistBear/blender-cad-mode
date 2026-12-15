"""Screenshot every top-level X window (e.g. Orca under Xwayland) to PNGs: ctypes + libX11, no other deps.

    python3 tests/xshot.py out.png   ->  out_0.png (largest window), out_1.png, ...
"""
import ctypes, ctypes.util, struct, sys, zlib
x = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
x.XOpenDisplay.restype = ctypes.c_void_p
x.XOpenDisplay.argtypes = [ctypes.c_char_p]
x.XDefaultRootWindow.restype = ctypes.c_ulong
x.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
class Attr(ctypes.Structure):
    _fields_ = [("x", ctypes.c_int), ("y", ctypes.c_int), ("width", ctypes.c_int), ("height", ctypes.c_int)] + \
               [("pad", ctypes.c_byte * 256)]
x.XGetWindowAttributes.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(Attr)]
class XImage(ctypes.Structure):
    _fields_ = [("width", ctypes.c_int), ("height", ctypes.c_int), ("xoffset", ctypes.c_int), ("format", ctypes.c_int),
                ("data", ctypes.POINTER(ctypes.c_ubyte)), ("byte_order", ctypes.c_int), ("bitmap_unit", ctypes.c_int),
                ("bitmap_bit_order", ctypes.c_int), ("bitmap_pad", ctypes.c_int), ("depth", ctypes.c_int),
                ("bytes_per_line", ctypes.c_int), ("bits_per_pixel", ctypes.c_int)]
x.XGetImage.restype = ctypes.POINTER(XImage)
x.XGetImage.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_uint,
                        ctypes.c_ulong, ctypes.c_int]
d = x.XOpenDisplay(None)
if not d:
    sys.exit("no display")
root = x.XDefaultRootWindow(d)
HANDLER = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
_ignore = HANDLER(lambda d, e: 0)
x.XSetErrorHandler(_ignore)
x.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
x.XQueryTree.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong),
                         ctypes.POINTER(ctypes.POINTER(ctypes.c_ulong)), ctypes.POINTER(ctypes.c_uint)]
r_, p_, kids, n = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.POINTER(ctypes.c_ulong)(), ctypes.c_uint()
x.XQueryTree(d, root, ctypes.byref(r_), ctypes.byref(p_), ctypes.byref(kids), ctypes.byref(n))
shots = []
for i in range(n.value):
    win = kids[i]
    a = Attr()
    if not x.XGetWindowAttributes(d, win, ctypes.byref(a)) or a.width < 150 or a.height < 100:
        continue
    ip = x.XGetImage(d, win, 0, 0, a.width, a.height, 0xFFFFFFFF, 2)
    x.XSync(d, 0)
    if not ip:
        continue
    shots.append((a.width * a.height, ip.contents, (a.x, a.y)))
def chunk(t, data):
    return struct.pack(">I", len(data)) + t + data + struct.pack(">I", zlib.crc32(t + data) & 0xffffffff)
for k, (_area, img, pos) in enumerate(sorted(shots, key=lambda t: -t[0])):
    w, h, bpl = img.width, img.height, img.bytes_per_line
    raw = ctypes.string_at(img.data, bpl * h)
    rows = b"".join(b"\0" + bytes(b for i in range(w) for b in (raw[y*bpl+4*i+2], raw[y*bpl+4*i+1], raw[y*bpl+4*i])) for y in range(h))
    out = sys.argv[1].replace(".png", f"_{k}.png")
    open(out, "wb").write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                          + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b""))
    print("shot", out, w, h, "at", pos)
