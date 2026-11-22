"""Test helpers for check_capture: a tiny pure-Python PNG writer and a
synthetic capture-session builder (stdlib only).

The projection here is written independently of check_capture.py: the camera
rotation is the product of UE's elementary roll, pitch and yaw matrices
(row-vector convention, world = local * Rroll * Rpitch * Ryaw) instead of the
closed form the checker uses, so a sign error in either shows up as a failing
overlap test.
"""

import json
import math
import os
import struct
import zlib

R7 = (
    (0, "background", (0, 0, 0)),
    (1, "floor", (128, 64, 128)),
    (2, "wall", (70, 70, 70)),
    (3, "rack", (250, 170, 30)),
    (4, "pallet", (152, 251, 152)),
    (5, "load", (220, 20, 60)),
    (6, "AGV", (0, 0, 255)),
)
COLOURS = {name: rgb for _v, name, rgb in R7}


# --------------------------------------------------------------------------
# PNG writer
# --------------------------------------------------------------------------

def chunk(ctype, body):
    return (struct.pack(">I", len(body)) + ctype + body
            + struct.pack(">I", zlib.crc32(ctype + body) & 0xFFFFFFFF))


def filter_row(ftype, row, prev, bpp):
    """Reference per-byte PNG filter (encoder side), independent of the decoder."""
    if ftype == 0:
        return bytes(row)
    n = len(row)
    out = bytearray(n)
    for i in range(n):
        a = row[i - bpp] if i >= bpp else 0
        b = prev[i]
        c = prev[i - bpp] if i >= bpp else 0
        if ftype == 1:
            pred = a
        elif ftype == 2:
            pred = b
        elif ftype == 3:
            pred = (a + b) // 2
        else:
            p = a + b - c
            pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
            pred = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
        out[i] = (row[i] - pred) & 255
    return bytes(out)


def png_bytes(width, height, rows, channels=4, filters=None, cache=None,
              ihdr_override=None, level=6):
    """Encode rows (each width*channels bytes) as an 8-bit PNG.

    filters: callable y -> filter type 0..4 (default all 0).
    cache: optional dict memoising (ftype, prev, row) -> filtered bytes.
    ihdr_override: dict of IHDR fields to force (for unsupported-format tests).
    """
    bpp = channels
    stride = width * bpp
    prev = bytes(stride)
    parts = []
    for y in range(height):
        row = bytes(rows[y])
        assert len(row) == stride, (len(row), stride)
        ft = filters(y) if filters else 0
        key = (ft, prev, row) if cache is not None and ft else None
        if key is not None and key in cache:
            enc = cache[key]
        else:
            enc = filter_row(ft, row, prev, bpp)
            if key is not None:
                cache[key] = enc
        parts.append(bytes((ft,)) + enc)
        prev = row
    fields = {"width": width, "height": height, "depth": 8,
              "ctype": 6 if channels == 4 else 2, "comp": 0, "filt": 0, "interlace": 0}
    fields.update(ihdr_override or {})
    ihdr = struct.pack(">IIBBBBB", fields["width"], fields["height"], fields["depth"],
                       fields["ctype"], fields["comp"], fields["filt"], fields["interlace"])
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(b"".join(parts), level)) + chunk(b"IEND", b""))


def write_png(path, width, height, rows, **kw):
    with open(path, "wb") as f:
        f.write(png_bytes(width, height, rows, **kw))


# --------------------------------------------------------------------------
# Independent UE camera model
# --------------------------------------------------------------------------

def _matmul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def ue_rotation(pitch, yaw, roll):
    """Rows = world directions of the local X (forward), Y (right), Z (up) axes."""
    sp, cp = math.sin(math.radians(pitch)), math.cos(math.radians(pitch))
    sy, cy = math.sin(math.radians(yaw)), math.cos(math.radians(yaw))
    sr, cr = math.sin(math.radians(roll)), math.cos(math.radians(roll))
    r_roll = [[1, 0, 0], [0, cr, -sr], [0, sr, cr]]
    r_pitch = [[cp, 0, sp], [0, 1, 0], [-sp, 0, cp]]
    r_yaw = [[cy, sy, 0], [-sy, cy, 0], [0, 0, 1]]
    return _matmul(_matmul(r_roll, r_pitch), r_yaw)


def project(label, point):
    """World cm -> (u, v, depth) with the label's camera and F4 intrinsics."""
    m = ue_rotation(label["cam_pitch"], label["cam_yaw"], label["cam_roll"])
    d = [point[0] - label["cam_x"], point[1] - label["cam_y"], point[2] - label["cam_z"]]
    xc, yc, zc = (sum(d[j] * m[i][j] for j in range(3)) for i in range(3))
    f = (label["width"] / 2.0) / math.tan(math.radians(label["hfov"]) / 2.0)
    return label["width"] / 2.0 + f * yc / xc, label["height"] / 2.0 - f * zc / xc, xc


def agv_pixel_rect(label):
    """Pixel rect [x0, x1) x [y0, y1) covering the projected AGV box, or None."""
    h = 100.0 if label["agv_carrying"] else 40.0
    yaw = math.radians(label["agv_yaw"])
    rot = ((math.cos(yaw), -math.sin(yaw)), (math.sin(yaw), math.cos(yaw)))
    us, vs = [], []
    for lx in (-80.0, 80.0):
        for ly in (-45.0, 45.0):
            for lz in (0.0, h):
                wx = label["agv_x"] + rot[0][0] * lx + rot[0][1] * ly
                wy = label["agv_y"] + rot[1][0] * lx + rot[1][1] * ly
                u, v, depth = project(label, (wx, wy, label["agv_z"] + lz))
                if depth <= 0:
                    return None
                us.append(u)
                vs.append(v)
    w, hh = label["width"], label["height"]
    x0, x1 = max(0, math.floor(min(us))), min(w, math.ceil(max(us)))
    y0, y1 = max(0, math.floor(min(vs))), min(hh, math.ceil(max(vs)))
    if x0 >= x1 or y0 >= y1:
        return None
    return x0, y0, x1, y1


# --------------------------------------------------------------------------
# Session builder
# --------------------------------------------------------------------------

def f4(hfov, width, height):
    f = (width / 2.0) / math.tan(math.radians(hfov) / 2.0)
    return f, f, width / 2.0, height / 2.0


def make_labels(frames=50, width=160, height=90, hfov=90.0, out_of_view=(48, 49)):
    """Deterministic labels: a fixed corner camera and an AGV driving through view."""
    fx, fy, cx, cy = f4(hfov, width, height)
    labels = []
    for i in range(frames):
        lab = {
            "frame": i, "feed_t": 540.0 + i / 5.0,
            "agv_x": 100.0 + 14.0 * i, "agv_y": 120.0 * math.sin(i / 8.0), "agv_z": 0.0,
            "agv_yaw": float((i * 7) % 360 - 180), "agv_state": "MOVING",
            "agv_carrying": (i // 10) % 2 == 1,
            "cam_x": -700.0, "cam_y": -80.0, "cam_z": 700.0,
            "cam_pitch": -35.0, "cam_yaw": 8.0, "cam_roll": 3.0,
            "hfov": hfov, "width": width, "height": height,
            "fx": fx, "fy": fy, "cx": cx, "cy": cy,
        }
        if i in out_of_view:
            lab["agv_x"] = -2500.0  # behind the camera
            lab["agv_state"] = "IDLE"
        labels.append(lab)
    return labels


def _run(rgb, n):
    return bytes(rgb) * n


def mask_rows(label, offset=(0, 0), extra_pixel=None, draw_agv=True):
    """Palette-only mask rows: wall band, floor, racks, pallet, load, then the AGV."""
    w, h = label["width"], label["height"]
    canvas = [bytearray(_run((0, 0, 0, 255), w)) for _ in range(h)]

    def fill(x0, y0, x1, y1, rgb):
        x0, x1 = max(0, x0), min(w, x1)
        for y in range(max(0, y0), min(h, y1)):
            canvas[y][x0 * 4:x1 * 4] = _run(rgb + (255,), x1 - x0)

    fill(0, h // 10, w, h * 3 // 10, COLOURS["wall"])
    fill(0, h * 3 // 10, w, h, COLOURS["floor"])
    fill(w // 20, h * 3 // 10, w // 5, h * 6 // 10, COLOURS["rack"])
    fill(w * 4 // 5, h * 3 // 10, w * 19 // 20, h * 6 // 10, COLOURS["rack"])
    fill(w // 4, h * 8 // 10, w * 3 // 10, h * 9 // 10, COLOURS["pallet"])
    fill(w // 4, h * 3 // 4, w * 3 // 10, h * 8 // 10, COLOURS["load"])
    if draw_agv:
        rect = agv_pixel_rect(label)
        if rect:
            x0, y0, x1, y1 = rect
            fill(x0 + offset[0], y0 + offset[1], x1 + offset[0], y1 + offset[1], COLOURS["AGV"])
    if extra_pixel:
        (x, y), rgb = extra_pixel
        canvas[y][x * 4:x * 4 + 4] = bytes(rgb) + b"\xff"
    return canvas


def rgb_rows(width, height):
    row = bytes(v for x in range(width) for v in (x * 255 // max(1, width - 1), 90, 140))
    return [row] * height


def mixed_filters(y):
    """Up-dominant schedule with Paeth/Sub/Average rows, harsher than UE's libpng output."""
    k = y % 10
    return 4 if k == 0 else 1 if k == 3 else 3 if k == 6 else 2


def write_mask(session, label, filters=None, cache=None, **kw):
    path = os.path.join(session, "mask", "frame_%06d.png" % label["frame"])
    write_png(path, label["width"], label["height"], mask_rows(label, **kw),
              channels=4, filters=filters, cache=cache)
    return path


def write_label(session, label):
    with open(os.path.join(session, "labels", "frame_%06d.json" % label["frame"]),
              "w", encoding="utf-8") as f:
        json.dump(label, f)


def build_session(session, frames=50, width=160, height=90, hfov=90.0,
                  out_of_view=(48, 49), spacing_s=0.2, filters=None):
    """Write a complete, correct session. Returns its labels."""
    for sub in ("rgb", "mask", "labels"):
        os.makedirs(os.path.join(session, sub), exist_ok=True)
    labels = make_labels(frames, width, height, hfov, out_of_view)
    with open(os.path.join(session, "dataset.json"), "w", encoding="utf-8") as f:
        json.dump({"session": os.path.basename(session), "frames": frames, "rate_hz": 5.0,
                   "width": width, "height": height, "hfov": hfov,
                   "palette": [{"value": v, "name": n, "rgb": list(c)} for v, n, c in R7]}, f)
    rgb_png = png_bytes(width, height, rgb_rows(width, height), channels=3)
    cache = {}
    base = 1_760_000_000.0
    for lab in labels:
        i = lab["frame"]
        rgb_path = os.path.join(session, "rgb", "frame_%06d.png" % i)
        with open(rgb_path, "wb") as f:
            f.write(rgb_png)
        os.utime(rgb_path, (base + i * spacing_s, base + i * spacing_s))
        write_mask(session, lab, filters=filters, cache=cache)
        write_label(session, lab)
    return labels
