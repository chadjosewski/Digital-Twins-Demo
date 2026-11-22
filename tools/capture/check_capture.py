#!/usr/bin/env python3
"""Validate a synthetic capture session written by BP_SynthCaptureRig.

GDD: design/gdd/mini-warehouse-twin.md, R7 (synthetic capture), F4 (intrinsics),
acceptance criterion TR-capture-001.

Standard library only (no numpy / Pillow). PNGs are decoded by the small
pure-Python decoder below (8-bit RGB / RGBA, non-interlaced).

Usage:
    python -I -B tools/capture/check_capture.py <session_dir> [--expect 50]
        [--json OUT] [--margin-px 12] [--span-min 7] [--span-max 15]

Exit codes: 0 every check passed, 1 at least one check failed,
2 usage error (session directory missing).
"""

import argparse
import json
import math
import os
import re
import struct
import sys
import time
import zlib
from collections import Counter
from itertools import accumulate, repeat
from operator import and_

# --------------------------------------------------------------------------
# Constants (GDD R7 / F4 and the M5 label contract in README.md)
# --------------------------------------------------------------------------

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
FRAME_RE = re.compile(r"^frame_(\d{6})\.(png|json)$")

#: GDD R7 stencil classes: (value, name, sRGB 8-bit mask colour).
R7_PALETTE = (
    (0, "background", (0, 0, 0)),
    (1, "floor", (128, 64, 128)),
    (2, "wall", (70, 70, 70)),
    (3, "rack", (250, 170, 30)),
    (4, "pallet", (152, 251, 152)),
    (5, "load", (220, 20, 60)),
    (6, "AGV", (0, 0, 255)),
)
AGV_CLASS_VALUE = 6

#: AGV oriented box in the actor's local frame, cm. z is measured up from agv_z.
AGV_HALF_X_CM = 80.0
AGV_HALF_Y_CM = 45.0
AGV_HEIGHT_CM = 40.0
AGV_HEIGHT_CARRYING_CM = 100.0

#: Share of AGV mask pixels that must fall inside the expanded projected bbox.
AGV_INSIDE_MIN = 0.95
#: Labels' fx/fy/cx/cy must match F4 within this (pixels).
INTRINSICS_TOL_PX = 0.01
#: Near clip for the box projection, cm in front of the camera.
NEAR_CLIP_CM = 1.0
DEFAULT_SIZE = (1280, 720)

# "int": JSON integer (not bool); "num": int or float (not bool), finite;
# "str": string; "bool": true/false.
LABEL_SCHEMA = (
    ("frame", "int"), ("feed_t", "num"),
    ("agv_x", "num"), ("agv_y", "num"), ("agv_z", "num"), ("agv_yaw", "num"),
    ("agv_state", "str"), ("agv_carrying", "bool"),
    ("cam_x", "num"), ("cam_y", "num"), ("cam_z", "num"),
    ("cam_pitch", "num"), ("cam_yaw", "num"), ("cam_roll", "num"),
    ("hfov", "num"), ("width", "int"), ("height", "int"),
    ("fx", "num"), ("fy", "num"), ("cx", "num"), ("cy", "num"),
)
DATASET_SCHEMA = (
    ("session", "str"), ("frames", "int"), ("rate_hz", "num"),
    ("width", "int"), ("height", "int"), ("hfov", "num"), ("palette", "list"),
)


def _type_ok(value, kind):
    """Return True when a parsed JSON value matches a schema kind."""
    if kind == "int":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "num":
        return (isinstance(value, (int, float)) and not isinstance(value, bool)
                and math.isfinite(value))
    if kind == "str":
        return isinstance(value, str)
    if kind == "bool":
        return isinstance(value, bool)
    if kind == "list":
        return isinstance(value, list)
    raise ValueError(kind)


def check_schema(obj, schema):
    """Return a list of error strings for missing keys / wrong types."""
    if not isinstance(obj, dict):
        return ["top level is not a JSON object"]
    errors = []
    for key, kind in schema:
        if key not in obj:
            errors.append("missing key '%s'" % key)
        elif not _type_ok(obj[key], kind):
            errors.append("key '%s' should be %s, got %r" % (key, kind, obj[key]))
    return errors


# --------------------------------------------------------------------------
# PNG decoder: 8-bit RGB (colour type 2) / RGBA (6), non-interlaced
# --------------------------------------------------------------------------

class PngError(Exception):
    """The file is not a PNG this decoder supports, or it is corrupt."""


def _parse_png(data):
    """Walk the chunk list. Return (width, height, color_type, idat, trailing).

    Verifies the signature, every chunk CRC, IHDR first, at least one IDAT and
    an IEND. Bytes after IEND are tolerated and counted (the M1 mask capture
    carries 2043 of them).
    """
    if data[:8] != PNG_SIGNATURE:
        raise PngError("not a PNG (bad signature)")
    pos = 8
    n = len(data)
    ihdr = None
    idat = []
    while True:
        if pos + 12 > n:
            raise PngError("truncated: no IEND chunk (file ends at byte %d)" % n)
        length, ctype = struct.unpack(">I4s", data[pos:pos + 8])
        end = pos + 12 + length
        if end > n:
            raise PngError("truncated %s chunk at byte %d" % (ctype.decode("latin-1"), pos))
        body = data[pos + 8:pos + 8 + length]
        crc, = struct.unpack(">I", data[pos + 8 + length:end])
        if zlib.crc32(ctype + body) & 0xFFFFFFFF != crc:
            raise PngError("CRC mismatch in %s chunk at byte %d" % (ctype.decode("latin-1"), pos))
        if ihdr is None and ctype != b"IHDR":
            raise PngError("first chunk is %r, not IHDR" % ctype)
        if ctype == b"IHDR":
            if length != 13:
                raise PngError("IHDR length %d != 13" % length)
            ihdr = struct.unpack(">IIBBBBB", body)
        elif ctype == b"IDAT":
            idat.append(body)
        elif ctype == b"IEND":
            pos = end
            break
        elif not (ctype[0] & 0x20) and ctype != b"PLTE":
            raise PngError("unknown critical chunk %r" % ctype)
        pos = end
    width, height, depth, ctype_, comp, filt, interlace = ihdr
    if width == 0 or height == 0:
        raise PngError("zero image size %dx%d" % (width, height))
    if ctype_ not in (2, 6):
        raise PngError("unsupported colour type %d (only 2 RGB and 6 RGBA)" % ctype_)
    if depth != 8:
        raise PngError("unsupported bit depth %d (only 8)" % depth)
    if comp != 0 or filt != 0:
        raise PngError("unsupported compression/filter method %d/%d" % (comp, filt))
    if interlace != 0:
        raise PngError("interlaced (Adam7) PNGs are not supported")
    if not idat:
        raise PngError("no IDAT chunk")
    return width, height, ctype_, b"".join(idat), n - pos


def _inflate(idat, width, height, bpp):
    """Inflate the IDAT stream and check its length matches the image."""
    try:
        raw = zlib.decompress(idat)
    except zlib.error as exc:
        raise PngError("zlib stream is corrupt: %s" % exc)
    expected = height * (1 + width * bpp)
    if len(raw) != expected:
        raise PngError("inflated %d bytes, expected %d for %dx%d"
                       % (len(raw), expected, width, height))
    return raw


def _unfilter_sub(row, bpp):
    out = bytearray(len(row))
    for c in range(bpp):
        out[c::bpp] = bytes(map(and_, accumulate(row[c::bpp]), repeat(255)))
    return out


def _unfilter_avg(row, prev, bpp):
    out = bytearray(len(row))
    for c in range(bpp):
        vals = []
        append = vals.append
        a = 0
        for x, b in zip(row[c::bpp], prev[c::bpp]):
            a = (x + ((a + b) >> 1)) & 255
            append(a)
        out[c::bpp] = bytes(vals)
    return out


def _unfilter_paeth(row, prev, bpp):
    out = bytearray(len(row))
    for ch in range(bpp):
        vals = []
        append = vals.append
        a = c = 0
        for x, b in zip(row[ch::bpp], prev[ch::bpp]):
            pa = b - c          # |p - a| with p = a + b - c
            pb = a - c          # |p - b|
            pc = pa + pb        # |p - c|
            if pa < 0:
                pa = -pa
            if pb < 0:
                pb = -pb
            if pc < 0:
                pc = -pc
            if pa <= pb and pa <= pc:
                a = (x + a) & 255
            elif pb <= pc:
                a = (x + b) & 255
            else:
                a = (x + c) & 255
            append(a)
            c = b
        out[ch::bpp] = bytes(vals)
    return out


def _unfilter(raw, width, height, bpp):
    """Reverse the five PNG filter types. Returns bytearray of height*width*bpp."""
    stride = width * bpp
    out = bytearray(height * stride)
    mask7 = int.from_bytes(b"\x7f" * stride, "big")
    mask8 = int.from_bytes(b"\x80" * stride, "big")
    zero = bytes(stride)
    prev = zero
    prev_is_zero = True
    mv = memoryview(raw)
    pos = 0
    for y in range(height):
        ftype = raw[pos]
        row = mv[pos + 1:pos + 1 + stride]
        pos += 1 + stride
        if ftype == 0:
            cur = row
        elif ftype == 1:
            cur = _unfilter_sub(row, bpp)
        elif ftype == 2:
            if prev_is_zero:
                cur = row
            else:
                # Bytewise (a + b) mod 256 on one big integer (SWAR).
                a = int.from_bytes(row, "big")
                b = int.from_bytes(prev, "big")
                cur = (((a & mask7) + (b & mask7)) ^ ((a ^ b) & mask8)).to_bytes(stride, "big")
        elif ftype == 3:
            cur = _unfilter_avg(row, prev, bpp)
        elif ftype == 4:
            cur = _unfilter_sub(row, bpp) if prev_is_zero else _unfilter_paeth(row, prev, bpp)
        else:
            raise PngError("row %d has invalid filter type %d" % (y, ftype))
        out[y * stride:(y + 1) * stride] = cur
        prev = out[y * stride:(y + 1) * stride]
        prev_is_zero = False
    return out


def _read(path_or_bytes):
    if isinstance(path_or_bytes, (bytes, bytearray)):
        return bytes(path_or_bytes)
    with open(path_or_bytes, "rb") as f:
        return f.read()


def png_info(path_or_bytes):
    """Validate a PNG without unfiltering it (fast path used for RGB frames).

    Checks chunk structure + CRCs, inflates the image stream (C speed) and
    checks its length and every row's filter byte. Returns a dict.
    """
    width, height, ctype, idat, trailing = _parse_png(_read(path_or_bytes))
    bpp = 3 if ctype == 2 else 4
    raw = _inflate(idat, width, height, bpp)
    stride = 1 + width * bpp
    bad = max(raw[0::stride])
    if bad > 4:
        raise PngError("invalid filter type %d" % bad)
    return {"width": width, "height": height, "color_type": ctype,
            "trailing_bytes": trailing}


def decode_png(path_or_bytes):
    """Fully decode a PNG. Returns (width, height, channels, pixels).

    pixels is a bytearray of width*height*channels, rows top to bottom,
    channels 3 (RGB) or 4 (RGBA).
    """
    width, height, ctype, idat, _trailing = _parse_png(_read(path_or_bytes))
    bpp = 3 if ctype == 2 else 4
    raw = _inflate(idat, width, height, bpp)
    return width, height, bpp, _unfilter(raw, width, height, bpp)


def to_rgb0(width, height, channels, pixels):
    """Return 4 bytes per pixel (R, G, B, 0): alpha dropped, so a pixel is one uint32."""
    n = width * height
    out = bytearray(n * 4)
    out[0::4] = pixels[0::channels]
    out[1::4] = pixels[1::channels]
    out[2::4] = pixels[2::channels]
    return out


def colour_key(rgb):
    """The uint32 value memoryview(to_rgb0(...)).cast('I') yields for an RGB colour."""
    return int.from_bytes(bytes((rgb[0], rgb[1], rgb[2], 0)), sys.byteorder)


def key_to_rgb(key):
    b = key.to_bytes(4, sys.byteorder)
    return (b[0], b[1], b[2])


# --------------------------------------------------------------------------
# Camera model: UE FRotator + pinhole (GDD F4)
# --------------------------------------------------------------------------

def intrinsics_f4(hfov_deg, width, height):
    """F4: fx = fy = (W/2) / tan(HFOV/2), cx = W/2, cy = H/2."""
    f = (width / 2.0) / math.tan(math.radians(hfov_deg) / 2.0)
    return f, f, width / 2.0, height / 2.0


def camera_basis(pitch_deg, yaw_deg, roll_deg):
    """Forward (+X), right (+Y) and up (+Z) axes of a UE FRotator in world space.

    Rows 0..2 of FRotationTranslationMatrix
    (Engine/Source/Runtime/Core/Public/Math/RotationTranslationMatrix.h:72-84).
    """
    sp, cp = math.sin(math.radians(pitch_deg)), math.cos(math.radians(pitch_deg))
    sy, cy = math.sin(math.radians(yaw_deg)), math.cos(math.radians(yaw_deg))
    sr, cr = math.sin(math.radians(roll_deg)), math.cos(math.radians(roll_deg))
    fwd = (cp * cy, cp * sy, sp)
    right = (sr * sp * cy - cr * sy, sr * sp * sy + cr * cy, -sr * cp)
    up = (-(cr * sp * cy + sr * sy), cy * sr - cr * sp * sy, cr * cp)
    return fwd, right, up


def to_camera(point, cam_pos, basis):
    """World point (cm) -> camera coordinates (x forward, y right, z up)."""
    d = (point[0] - cam_pos[0], point[1] - cam_pos[1], point[2] - cam_pos[2])
    return tuple(d[0] * ax[0] + d[1] * ax[1] + d[2] * ax[2] for ax in basis)


def project_cam(pc, intr):
    """Camera coordinates -> (u, v) pixels: u = cx + fx*y/x, v = cy - fy*z/x."""
    fx, fy, cx, cy = intr
    return cx + fx * pc[1] / pc[0], cy - fy * pc[2] / pc[0]


def agv_box_corners(x, y, z, yaw_deg, carrying):
    """The 8 corners of the AGV's oriented box in world cm (index bits: x, y, z)."""
    h = AGV_HEIGHT_CARRYING_CM if carrying else AGV_HEIGHT_CM
    s, c = math.sin(math.radians(yaw_deg)), math.cos(math.radians(yaw_deg))
    corners = []
    for i in range(8):
        lx = AGV_HALF_X_CM if i & 1 else -AGV_HALF_X_CM
        ly = AGV_HALF_Y_CM if i & 2 else -AGV_HALF_Y_CM
        lz = h if i & 4 else 0.0
        corners.append((x + lx * c - ly * s, y + lx * s + ly * c, z + lz))
    return corners


_BOX_EDGES = [(i, i | bit) for i in range(8) for bit in (1, 2, 4) if not i & bit]


def projected_bbox(corners, cam_pos, basis, intr):
    """Image-space bbox (umin, vmin, umax, vmax) of the box clipped at the near plane.

    Returns None when the whole box is behind the near plane.
    """
    pcs = [to_camera(p, cam_pos, basis) for p in corners]
    pts = [project_cam(pc, intr) for pc in pcs if pc[0] >= NEAR_CLIP_CM]
    for i, j in _BOX_EDGES:
        a, b = pcs[i], pcs[j]
        if (a[0] >= NEAR_CLIP_CM) != (b[0] >= NEAR_CLIP_CM):
            t = (NEAR_CLIP_CM - a[0]) / (b[0] - a[0])
            pts.append(project_cam(tuple(a[k] + t * (b[k] - a[k]) for k in range(3)), intr))
    if not pts:
        return None
    us = [p[0] for p in pts]
    vs = [p[1] for p in pts]
    return min(us), min(vs), max(us), max(vs)


def agv_expectation(label, margin_px):
    """Project one label's AGV. Returns a dict with visible flag, centre and pixel bbox."""
    w, h = label["width"], label["height"]
    intr = intrinsics_f4(label["hfov"], w, h)
    basis = camera_basis(label["cam_pitch"], label["cam_yaw"], label["cam_roll"])
    cam = (label["cam_x"], label["cam_y"], label["cam_z"])
    carrying = label["agv_carrying"]
    height = AGV_HEIGHT_CARRYING_CM if carrying else AGV_HEIGHT_CM
    centre = (label["agv_x"], label["agv_y"], label["agv_z"] + height / 2.0)
    cc = to_camera(centre, cam, basis)
    result = {"visible": False, "centre_uv": None, "bbox": None, "bbox_px": None}
    if cc[0] <= 0:
        result["reason"] = "AGV centre behind the camera"
        return result
    u, v = project_cam(cc, intr)
    result["centre_uv"] = [round(u, 2), round(v, 2)]
    if not (0 <= u < w and 0 <= v < h):
        result["reason"] = "AGV centre projects outside the image"
        return result
    corners = agv_box_corners(label["agv_x"], label["agv_y"], label["agv_z"],
                              label["agv_yaw"], carrying)
    bb = projected_bbox(corners, cam, basis, intr)
    result["visible"] = True
    result["bbox"] = [round(x, 2) for x in bb]
    x0 = max(0, int(math.floor(bb[0] - margin_px)))
    y0 = max(0, int(math.floor(bb[1] - margin_px)))
    x1 = min(w, int(math.ceil(bb[2] + margin_px)))
    y1 = min(h, int(math.ceil(bb[3] + margin_px)))
    result["bbox_px"] = [x0, y0, x1, y1]  # half-open pixel ranges [x0, x1) x [y0, y1)
    return result


# --------------------------------------------------------------------------
# Session checks
# --------------------------------------------------------------------------

def _list_frames(folder, ext):
    """Return (index -> path, unexpected names) for one session sub-folder."""
    found, unexpected = {}, []
    if not os.path.isdir(folder):
        return None, []
    for name in sorted(os.listdir(folder)):
        path = os.path.join(folder, name)
        if not os.path.isfile(path):
            continue
        m = FRAME_RE.match(name)
        if m and m.group(2) == ext:
            found[int(m.group(1))] = path
        else:
            unexpected.append(name)
    return found, unexpected


def _check(name, ok, summary, **details):
    return {"name": name, "ok": bool(ok), "summary": summary, "details": details}


def _validate_palette(palette):
    """Return (errors, {value: (name, rgb)}) for dataset.json's palette."""
    errors, classes = [], {}
    for i, entry in enumerate(palette):
        if not isinstance(entry, dict):
            errors.append("palette[%d] is not an object" % i)
            continue
        value, name, rgb = entry.get("value"), entry.get("name"), entry.get("rgb")
        if not _type_ok(value, "int") or not _type_ok(name, "str") or not (
                isinstance(rgb, list) and len(rgb) == 3
                and all(_type_ok(c, "int") and 0 <= c <= 255 for c in rgb)):
            errors.append("palette[%d] needs value:int, name:str, rgb:[r,g,b] 0..255, got %r"
                          % (i, entry))
            continue
        if value in classes:
            errors.append("palette value %d listed twice" % value)
        classes[value] = (name, tuple(rgb))
    for value, name, rgb in R7_PALETTE:
        if value not in classes:
            errors.append("palette lacks R7 value %d (%s)" % (value, name))
        elif classes[value][1] != rgb:
            errors.append("palette value %d rgb %s != R7 %s"
                          % (value, list(classes[value][1]), list(rgb)))
    extra = sorted(set(classes) - {v for v, _, _ in R7_PALETTE})
    if extra:
        errors.append("palette has values outside R7 0..6: %s" % extra)
    return errors, classes


def run_checks(session, expect=50, margin_px=12.0, span_min=7.0, span_max=15.0):
    """Run every check on one session folder and return the report dict."""
    t_start = time.perf_counter()
    session = os.path.abspath(session)
    checks = []

    # a) COUNTS -------------------------------------------------------------
    sets, unexpected, missing_dirs = {}, {}, []
    for sub, ext in (("rgb", "png"), ("mask", "png"), ("labels", "json")):
        found, extra = _list_frames(os.path.join(session, sub), ext)
        if found is None:
            missing_dirs.append(sub)
            found = {}
        sets[sub], unexpected[sub] = found, extra
    all_idx = sorted(set(sets["rgb"]) | set(sets["mask"]) | set(sets["labels"]))
    counts = {k: len(v) for k, v in sets.items()}
    missing = {k: [i for i in all_idx if i not in v] for k, v in sets.items()}
    ok = (not missing_dirs and all(n == expect for n in counts.values())
          and not any(missing.values()) and not any(unexpected.values()))
    summary = "rgb=%d mask=%d labels=%d (expect %d)" % (counts["rgb"], counts["mask"],
                                                       counts["labels"], expect)
    if all_idx:
        summary += ", indices %06d..%06d" % (all_idx[0], all_idx[-1])
    if missing_dirs:
        summary += ", missing folders: %s" % ", ".join(missing_dirs)
    for k, v in missing.items():
        if v:
            summary += ", %s missing %d frame(s) e.g. %06d" % (k, len(v), v[0])
    for k, v in unexpected.items():
        if v:
            summary += ", %s has %d unexpected file(s) e.g. %s" % (k, len(v), v[0])
    if ok:
        summary += ", identical index sets"
    checks.append(_check("COUNTS", ok, summary, counts=counts, expect=expect,
                         missing=missing, unexpected=unexpected,
                         missing_dirs=missing_dirs))

    # b) DATASET ------------------------------------------------------------
    ds_path = os.path.join(session, "dataset.json")
    dataset, ds_errors, classes = None, [], {}
    try:
        with open(ds_path, "r", encoding="utf-8") as f:
            dataset = json.load(f)
    except FileNotFoundError:
        ds_errors.append("dataset.json not found")
    except (ValueError, UnicodeDecodeError) as exc:
        ds_errors.append("dataset.json is not valid JSON: %s" % exc)
    if dataset is not None:
        ds_errors += check_schema(dataset, DATASET_SCHEMA)
        if isinstance(dataset, dict) and isinstance(dataset.get("palette"), list):
            pal_errors, classes = _validate_palette(dataset["palette"])
            ds_errors += pal_errors
        if isinstance(dataset, dict) and _type_ok(dataset.get("frames"), "int") \
                and dataset["frames"] != expect:
            ds_errors.append("frames=%d but --expect %d" % (dataset["frames"], expect))
    ds_ok = not ds_errors
    if ds_ok:
        summary = "session=%r frames=%d rate_hz=%g %dx%d hfov=%g palette=%d classes (R7)" % (
            dataset["session"], dataset["frames"], dataset["rate_hz"], dataset["width"],
            dataset["height"], dataset["hfov"], len(classes))
    else:
        summary = "; ".join(ds_errors[:4]) + (" (+%d more)" % (len(ds_errors) - 4)
                                               if len(ds_errors) > 4 else "")
    checks.append(_check("DATASET", ds_ok, summary, errors=ds_errors))
    ds_good = dataset if ds_ok else None

    # Palette used for the mask check: dataset's when valid, else R7 itself.
    if ds_ok:
        palette = {v: (n, rgb) for v, (n, rgb) in classes.items()}
        palette_source = "dataset.json"
    else:
        palette = {v: (n, rgb) for v, n, rgb in R7_PALETTE}
        palette_source = "GDD R7 (dataset.json unusable)"
    key_to_class = {colour_key(rgb): v for v, (_n, rgb) in palette.items()}
    agv_key = colour_key(palette[AGV_CLASS_VALUE][1])

    # Per-frame pass ---------------------------------------------------------
    label_errors, intr_err = {}, {"fx": 0.0, "fy": 0.0, "cx": 0.0, "cy": 0.0}
    sizes_bad, png_errors = [], []
    class_totals = Counter()
    off_total, off_frames = 0, []
    agv_frames = []
    masks_decoded, labels_valid = 0, 0

    for idx in all_idx:
        tag = "%06d" % idx
        label = None
        if idx in sets["labels"]:
            errs = []
            try:
                with open(sets["labels"][idx], "r", encoding="utf-8") as f:
                    obj = json.load(f)
            except (ValueError, UnicodeDecodeError) as exc:
                obj, errs = None, ["not valid JSON: %s" % exc]
            if obj is not None:
                errs = check_schema(obj, LABEL_SCHEMA)
            if not errs:
                if obj["frame"] != idx:
                    errs.append("frame=%d but file is frame_%s" % (obj["frame"], tag))
                if obj["width"] <= 0 or obj["height"] <= 0 or not 0 < obj["hfov"] < 180:
                    errs.append("bad width/height/hfov %r/%r/%r"
                                % (obj["width"], obj["height"], obj["hfov"]))
                else:
                    exp = intrinsics_f4(obj["hfov"], obj["width"], obj["height"])
                    for k, e in zip(("fx", "fy", "cx", "cy"), exp):
                        d = abs(obj[k] - e)
                        intr_err[k] = max(intr_err[k], d)
                        if d > INTRINSICS_TOL_PX:
                            errs.append("%s=%g but F4 gives %.4f (hfov %g, %dx%d)"
                                        % (k, obj[k], e, obj["hfov"], obj["width"],
                                           obj["height"]))
                if ds_good is not None:
                    for k in ("width", "height", "hfov"):
                        if obj[k] != ds_good[k]:
                            errs.append("%s=%r differs from dataset.json %r"
                                        % (k, obj[k], ds_good[k]))
            if errs:
                label_errors[tag] = errs
            else:
                labels_valid += 1
            if obj is not None and not check_schema(obj, LABEL_SCHEMA) \
                    and obj["width"] > 0 and obj["height"] > 0 and 0 < obj["hfov"] < 180:
                label = obj

        if label is not None:
            exp_size = (label["width"], label["height"])
        elif ds_good is not None:
            exp_size = (ds_good["width"], ds_good["height"])
        else:
            exp_size = DEFAULT_SIZE

        rgb_size = mask_size = None
        if idx in sets["rgb"]:
            try:
                info = png_info(sets["rgb"][idx])
                rgb_size = (info["width"], info["height"])
            except (OSError, PngError) as exc:
                png_errors.append("rgb/frame_%s.png: %s" % (tag, exc))

        mask_px = None
        if idx in sets["mask"]:
            try:
                w, h, ch, pixels = decode_png(sets["mask"][idx])
                mask_size = (w, h)
                mask_px = memoryview(to_rgb0(w, h, ch, pixels)).cast("I")
                masks_decoded += 1
            except (OSError, PngError) as exc:
                png_errors.append("mask/frame_%s.png: %s" % (tag, exc))

        problems = []
        if rgb_size is not None and rgb_size != exp_size:
            problems.append("rgb %dx%d" % rgb_size)
        if mask_size is not None and mask_size != exp_size:
            problems.append("mask %dx%d" % mask_size)
        if rgb_size is not None and mask_size is not None and rgb_size != mask_size:
            problems.append("rgb/mask differ")
        if problems:
            sizes_bad.append({"frame": tag, "expected": "%dx%d" % exp_size,
                              "problems": problems})

        agv_total = 0
        if mask_px is not None:
            hist = Counter(mask_px)
            frame_off = 0
            off_colours = []
            for key, n in hist.items():
                cls = key_to_class.get(key)
                if cls is None:
                    frame_off += n
                    off_colours.append((n, key_to_rgb(key)))
                else:
                    class_totals[cls] += n
            if frame_off:
                off_total += frame_off
                off_colours.sort(reverse=True)
                off_frames.append({"frame": tag, "off_palette_px": frame_off,
                                   "top_colours": [{"rgb": list(c), "px": n}
                                                   for n, c in off_colours[:5]]})
            agv_total = hist.get(agv_key, 0)

        if label is not None and mask_px is not None:
            exp = agv_expectation(label, margin_px)
            rec = {"frame": tag, "visible": exp["visible"], "centre_uv": exp["centre_uv"],
                   "bbox": exp["bbox"], "bbox_px": exp["bbox_px"], "agv_px": agv_total}
            if exp["visible"]:
                if mask_size != (label["width"], label["height"]):
                    rec.update(judged=True, inside_px=0, inside_frac=0.0, ok=False,
                               reason="mask size does not match the label")
                else:
                    x0, y0, x1, y1 = exp["bbox_px"]
                    w = mask_size[0]
                    inside = 0
                    if x1 > x0:
                        for yy in range(y0, y1):
                            inside += mask_px[yy * w + x0:yy * w + x1].tolist().count(agv_key)
                    frac = inside / agv_total if agv_total else 0.0
                    ok_f = agv_total > 0 and frac >= AGV_INSIDE_MIN
                    rec.update(judged=True, inside_px=inside, inside_frac=round(frac, 4),
                               ok=ok_f)
                    if agv_total == 0:
                        rec["reason"] = "no AGV pixels in the mask"
                    elif not ok_f:
                        rec["reason"] = "only %.1f%% of AGV pixels inside the bbox" % (100 * frac)
            else:
                rec.update(judged=False, reason=exp.get("reason"))
            agv_frames.append(rec)
        else:
            agv_frames.append({"frame": tag, "judged": False,
                               "reason": "no valid label" if label is None else "no mask"})
        mask_px = None

    # LABELS ----------------------------------------------------------------
    ok = labels_valid == len(sets["labels"]) and labels_valid > 0
    summary = "%d/%d labels valid; max |err| vs F4 fx=%.4f fy=%.4f cx=%.4f cy=%.4f (tol %g)" % (
        labels_valid, len(sets["labels"]), intr_err["fx"], intr_err["fy"],
        intr_err["cx"], intr_err["cy"], INTRINSICS_TOL_PX)
    if label_errors:
        first = sorted(label_errors)[0]
        summary += "; frame %s: %s" % (first, label_errors[first][0])
    checks.append(_check("LABELS", ok, summary, valid=labels_valid,
                         files=len(sets["labels"]), max_abs_error=intr_err,
                         errors=label_errors))

    # c) PALETTE ------------------------------------------------------------
    per_class = {"%d:%s" % (v, palette[v][0]): class_totals.get(v, 0) for v in sorted(palette)}
    mask_errors = [e for e in png_errors if e.startswith("mask/")]
    ok = off_total == 0 and masks_decoded > 0 and not mask_errors
    summary = "off-palette=%d px over %d decoded masks; %s" % (
        off_total, masks_decoded, " ".join("%s=%d" % kv for kv in per_class.items()))
    if off_frames:
        summary += "; worst frame %s (%d px, top %s)" % (
            max(off_frames, key=lambda r: r["off_palette_px"])["frame"],
            max(r["off_palette_px"] for r in off_frames),
            max(off_frames, key=lambda r: r["off_palette_px"])["top_colours"][0]["rgb"])
    if mask_errors:
        summary += "; %d mask decode error(s): %s" % (len(mask_errors), mask_errors[0])
    checks.append(_check("PALETTE", ok, summary, palette_source=palette_source,
                         class_px=per_class, off_palette_px=off_total,
                         off_palette_frames=off_frames, decode_errors=mask_errors))

    # d) SIZES --------------------------------------------------------------
    rgb_errors = [e for e in png_errors if e.startswith("rgb/")]
    ok = not sizes_bad and not png_errors and (sets["rgb"] or sets["mask"])
    summary = "%d rgb + %d mask PNGs checked, %d frame(s) with size problems" % (
        len(sets["rgb"]) - len(rgb_errors), masks_decoded, len(sizes_bad))
    if sizes_bad:
        summary += "; frame %s expected %s: %s" % (sizes_bad[0]["frame"], sizes_bad[0]["expected"],
                                                  ", ".join(sizes_bad[0]["problems"]))
    if rgb_errors:
        summary += "; %d rgb PNG error(s): %s" % (len(rgb_errors), rgb_errors[0])
    checks.append(_check("SIZES", ok, summary, mismatches=sizes_bad, png_errors=png_errors))

    # e) AGV OVERLAP --------------------------------------------------------
    judged = [r for r in agv_frames if r.get("judged")]
    failed = [r for r in judged if not r["ok"]]
    skipped = [r for r in agv_frames if not r.get("judged")]
    worst = min(judged, key=lambda r: (r["inside_frac"], -r["agv_px"])) if judged else None
    ok = bool(judged) and not failed
    summary = "%d/%d frames judged (%d not judged), %d failed" % (
        len(judged), len(agv_frames), len(skipped), len(failed))
    if worst:
        summary += "; worst frame %s: %d/%d AGV px inside bbox %s (%.1f%%, need >= %.0f%%, margin %g px)" % (
            worst["frame"], worst["inside_px"], worst["agv_px"], worst["bbox_px"],
            100 * worst["inside_frac"], 100 * AGV_INSIDE_MIN, margin_px)
    else:
        summary += "; no frame had the AGV centre in view, nothing proven"
    checks.append(_check("AGV_OVERLAP", ok, summary, judged=len(judged), failed=len(failed),
                         not_judged=len(skipped), margin_px=margin_px,
                         inside_min=AGV_INSIDE_MIN,
                         worst_frame=worst["frame"] if worst else None, frames=agv_frames))

    # f) TIMING -------------------------------------------------------------
    mtimes = sorted(os.stat(p).st_mtime for p in sets["rgb"].values())
    if len(mtimes) >= 2:
        span = mtimes[-1] - mtimes[0]
        ok = span_min <= span <= span_max
        summary = "rgb mtime span %.2f s over %d files (allowed %g..%g s)" % (
            span, len(mtimes), span_min, span_max)
    else:
        span, ok = None, False
        summary = "fewer than 2 rgb files, no span"
    checks.append(_check("TIMING", ok, summary, span_s=span, span_min=span_min,
                         span_max=span_max))

    elapsed = time.perf_counter() - t_start
    return {"tool": "check_capture", "session": session, "expect": expect,
            "ok": all(c["ok"] for c in checks), "elapsed_s": round(elapsed, 2),
            "checks": checks}


def format_report(report):
    lines = ["check_capture: %s (expect %d)" % (report["session"], report["expect"])]
    for c in report["checks"]:
        lines.append("%s %-11s %s" % ("PASS" if c["ok"] else "FAIL", c["name"], c["summary"]))
    n_ok = sum(c["ok"] for c in report["checks"])
    lines.append("RESULT %s (%d/%d checks passed) in %.1f s" % (
        "PASS" if report["ok"] else "FAIL", n_ok, len(report["checks"]), report["elapsed_s"]))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Validate a BP_SynthCaptureRig session (GDD R7, TR-capture-001).")
    ap.add_argument("session_dir")
    ap.add_argument("--expect", type=int, default=50, help="frames per folder (default 50)")
    ap.add_argument("--json", metavar="OUT", help="write the full report as JSON")
    ap.add_argument("--margin-px", type=float, default=12.0,
                    help="expand the projected AGV bbox by this many pixels (default 12)")
    ap.add_argument("--span-min", type=float, default=7.0, help="min rgb mtime span, s (default 7)")
    ap.add_argument("--span-max", type=float, default=15.0, help="max rgb mtime span, s (default 15)")
    args = ap.parse_args(argv)
    if not os.path.isdir(args.session_dir):
        print("check_capture: not a directory: %s" % args.session_dir, file=sys.stderr)
        return 2
    report = run_checks(args.session_dir, args.expect, args.margin_px, args.span_min, args.span_max)
    print(format_report(report))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
