"""Draw the AGV corridor on the top-down test screenshot (normal Python + Pillow, no Unreal).

    python tools/layout/overlay_corridor.py <topdown.png> <test_result.json> <out.png>

test_result.json is what test_layout_headless.py writes (its "topdown_camera" block gives the
straight-down perspective camera). Floor-level projection: u = W/2 + s*(x - cx), v = H/2 - s*(y - cy),
s = (W/2) / tan(hfov/2) / height. Drawn: CSV swept footprint (cyan), footprint + clearance band
(yellow), route polyline (blue), and every planned obstacle base (green = clear, red = inside the band,
magenta = dock). Tall objects lean outward in the photo; the outlines are their floor footprints.
"""

import json
import math
import os
import sys

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_layout as bl  # noqa: E402  (pure-Python part only)


def main(img_path, result_path, out_path):
    res = json.load(open(result_path, "r", encoding="utf-8"))
    cam = res["topdown_camera"]
    summary = res.get("build_2", {})
    im = Image.open(img_path).convert("RGB")
    W, H = im.size
    s = (W * 0.5) / math.tan(math.radians(cam["hfov_deg"]) * 0.5) / cam["height_above_floor_m"]
    cx, cy = cam["map_centre_m"]

    def px(p):
        return (W * 0.5 + s * (p[0] - cx), H * 0.5 - s * (p[1] - cy))

    planner = bl.make_planner()
    sweep = planner.sweep
    L, Wd = bl.CONFIG["agv_footprint_m"]
    r = bl.CONFIG["clearance_m"]
    band = Image.new("L", (W, H), 0)
    foot = Image.new("L", (W, H), 0)
    db, df = ImageDraw.Draw(band), ImageDraw.Draw(foot)
    for (x, y), rect in zip(sweep.centres, sweep.rects):
        hd = math.degrees(math.atan2(rect[0][1] - rect[1][1], rect[0][0] - rect[1][0]))
        df.polygon([px(p) for p in rect], fill=255)
        db.polygon([px(p) for p in bl.rect_poly(x, y, L + 2 * r, Wd, hd)], fill=255)
        db.polygon([px(p) for p in bl.rect_poly(x, y, L, Wd + 2 * r, hd)], fill=255)
        for qx, qy in rect:
            u, v = px((qx, qy))
            db.ellipse([u - r * s, v - r * s, u + r * s, v + r * s], fill=255)
    out = im.copy()
    out.paste(Image.new("RGB", (W, H), (255, 210, 0)), (0, 0), band.point(lambda a: int(a * 0.28)))
    out.paste(Image.new("RGB", (W, H), (0, 220, 255)), (0, 0), foot.point(lambda a: int(a * 0.45)))
    d = ImageDraw.Draw(out)
    pts = bl.route_points(planner.route)
    d.line([px(p) for p in pts], fill=(30, 60, 255), width=3)
    for it in planner.items:
        if "footprint" not in it or it["role"] not in ("obstacle", "stored", "dock"):
            continue
        poly = it["footprint"]
        if it["role"] == "dock":
            col = (255, 0, 255)
        else:
            col = (0, 200, 0) if planner.clearance(poly) >= r else (255, 0, 0)
        d.polygon([px(p) for p in poly], outline=col, width=2)
    for sid, st in planner.stations.items():
        u, v = px((st["x"], st["y"]))
        d.ellipse([u - 5, v - 5, u + 5, v + 5], fill=(30, 60, 255))
        d.text((u + 8, v - 22), sid, fill=(255, 255, 255))
    c = summary.get("clearance") or planner.check()
    try:
        font = ImageFont.truetype("arial.ttf", 22)
    except OSError:
        font = ImageFont.load_default()
    lines = [
        "AGV corridor check (CSV agv_run_01, %d unique poses, footprint %.1f x %.1f m)" % (len(sweep.centres), L, Wd),
        "cyan = swept footprint   yellow = footprint + %.1f m   blue = route polyline" % r,
        "outlines: green = obstacle base clear   red = inside band   magenta = charger (dock)",
        "min clearance to swept footprint %.3f m (%s)" % (c["min_to_swept_footprint_m"], c["nearest_to_swept"]),
        "min clearance to route polyline %.3f m (%s)   violations: %d" % (
            c["min_to_route_polyline_m"], c["nearest_to_route"], len(c["violations"])),
    ]
    box_h = 30 * len(lines) + 16
    canvas = Image.new("RGB", (W, H + box_h), (0, 0, 0))   # legend below the frame, not over it
    canvas.paste(out, (0, 0))
    dc = ImageDraw.Draw(canvas)
    for i, text in enumerate(lines):
        dc.text((14, H + 8 + 30 * i), text, fill=(255, 255, 255), font=font)
    canvas.save(out_path)
    print(json.dumps({"out": out_path, "px_per_m": round(s, 3), "clearance": c}))


if __name__ == "__main__":
    main(*sys.argv[1:4])
