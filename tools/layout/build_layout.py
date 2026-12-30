"""Mini Warehouse Twin - M2 scene layout builder (Unreal Python).

Builds the warehouse layout into the CURRENTLY LOADED editor level: floor slab, cutaway
walls (full height on the far sides of CAM_Overview, kick walls on the near sides), dock
doors, pallet-rack rows with loads, pick/drop station pads, a conveyor feeding the pick
station, staged pallets at the drops, the charger with bollards, safety props, floor zone
markings, RectLights and an unbound manual-exposure PostProcessVolume.

Data-driven: station positions and the route come from Content/Data/Feed/agv_route_01.json,
station headings and the AGV swept footprint from Content/Data/Feed/agv_run_01.csv, and every
other number from CONFIG below.

Idempotent: every spawned actor gets the tag "TwinLayout" and an outliner folder under
"Layout/..."; a run first destroys every actor tagged TwinLayout, then rebuilds. The only
template actor it touches is the "Floor" actor (lowered by CONFIG.template_floor.drop_cm and
tagged with the measured FloorTopZ so a re-run measures the same value).

It never creates or saves assets (layout materials come from make_layout_materials.py, run
headless once). Logs one line: TWIN_LAYOUT_RESULT=<json summary>.

Run inside the running editor (e.g. through an execute_python tool):
    import runpy; runpy.run_path(r"D:/_Repos/mini-warehouse-twin/tools/layout/build_layout.py", run_name="__main__")
Run headless (pythonscript commandlet; --map loads a level first, --save saves it after):
    UnrealEditor-Cmd.exe <uproject> -run=pythonscript -script="<abs>/build_layout.py --map /Game/... --save"
The pure-Python planning part (no `unreal`) can be checked offline: python build_layout.py --plan-only
"""

import csv
import json
import math
import os
import random
import sys
import time

try:
    import unreal
except ImportError:  # offline planning / checks with a normal Python
    unreal = None

# Map frame (GDD F1): metres, right-handed, Z-up, theta ccw from +x.
# Sides are named in the MAP frame: south = y=0 edge, north = y=max, west = x=0, east = x=max.
# CAM_Overview sits at map (-3, 24) m, 12 m up, so north and west are its NEAR sides (kick walls)
# and south and east its FAR sides (full height).
CONFIG = {
    # --- data sources, relative to the project directory ---
    "route_json": "Content/Data/Feed/agv_route_01.json",
    "run_csv": "Content/Data/Feed/agv_run_01.csv",
    # --- map frame; Oz = FloorTopZ is measured from the level ---
    "map_origin_xy_cm": [-1500.0, 1000.0],
    "map_yaw_deg": 0.0,
    "warehouse_size_m": [30.0, 20.0],
    "floor_top_z_fallback_cm": -0.5,
    "template_floor": {"label": "Floor", "drop_cm": 2.0},
    # --- identity ---
    "tag": "TwinLayout",
    "floor_tag_prefix": "TwinFloorTopZ=",
    "folder_root": "Layout",
    "label_prefix": "LYT_",
    "seg_tag_prefix": "Seg_",
    "stencil": {"background": 0, "floor": 1, "wall": 2, "rack": 3, "pallet": 4, "load": 5, "agv": 6},
    # --- AGV corridor ---
    "agv_footprint_m": [1.2, 0.8],
    "clearance_m": 1.5,
    "auto_clear_margin_m": 0.1,
    "auto_clear_step_m": 0.05,
    "auto_clear_max_m": 8.0,
    "dock_gap_m": 0.05,
    "dock_step_m": 0.01,
    "station_match_tol_m": 0.05,
    "dwell_state": {"pick": "LOADING", "drop": "UNLOADING", "charge": "CHARGING"},
    # --- assets ---
    "mesh_root": "/Game/Twin/Meshes/Warehouse",
    "engine_cube": "/Engine/BasicShapes/Cube.Cube",
    "engine_plane": "/Engine/BasicShapes/Plane.Plane",
    "engine_shape_size_cm": 100.0,
    # Footprints used for planning only (the clearance report uses the real mesh bounds), metres L x W x H.
    "mesh_size_m": {
        "SM_PalletRack": [2.7, 1.1, 4.8], "SM_Pallet": [1.2, 1.0, 0.144], "SM_PalletLoad": [1.2, 1.0, 1.1],
        "SM_Box_Small": [0.4, 0.4, 0.4], "SM_Box_Medium": [0.6, 0.6, 0.6],
        "SM_Conveyor_Straight": [2.0, 0.8, 0.8], "SM_Station_Pick": [1.6, 1.4, 0.02],
        "SM_Station_Drop": [1.6, 1.4, 0.02], "SM_Charger": [0.6, 0.3, 1.0], "SM_DockDoor": [3.0, 0.06, 3.5],
        "SM_TrafficCone": [0.36, 0.36, 0.5], "SM_StackLight": [0.39, 0.39, 1.5],
        "SM_Barricade": [1.2, 0.37, 1.11], "SM_Bollard": [0.26, 0.26, 1.0], "SM_FireExtinguisher": [0.19, 0.19, 0.63],
    },
    # Material per surface: first existing path wins (None = keep the mesh's own material).
    "materials": {
        "floor": ["/Game/Twin/Materials/Layout/MI_Layout_Floor.MI_Layout_Floor"],
        "wall": ["/Game/Twin/Materials/Layout/MI_Layout_Wall.MI_Layout_Wall",
                 "/Game/Twin/Meshes/Warehouse/SM_Charger/SM_Charger/Materials/MI_M_Charger_Body.MI_M_Charger_Body"],
        "kick_wall": ["/Game/Twin/Materials/Layout/MI_Layout_KickWall.MI_Layout_KickWall",
                      "/Game/Twin/Meshes/Warehouse/SM_Charger/SM_Charger/Materials/MI_M_Charger_Body.MI_M_Charger_Body"],
        "line_yellow": ["/Game/Twin/Materials/Layout/MI_Layout_LineYellow.MI_Layout_LineYellow",
                        "/Game/Twin/Meshes/Warehouse/SM_Bollard/SM_Bollard/Materials/MI_M_Bollard_Yellow.MI_M_Bollard_Yellow"],
        "line_white": ["/Game/Twin/Materials/Layout/MI_Layout_LineWhite.MI_Layout_LineWhite",
                       "/Game/Twin/Meshes/Warehouse/SM_Station_Pick/SM_Station_Pick/Materials/MI_M_FloorMarking_White.MI_M_FloorMarking_White"],
    },
    # --- structure ---
    "floor": {"thickness_m": 0.2, "margin_m": 0.2},
    "walls": {"thickness_m": 0.2, "height_m": {"south": 6.0, "east": 6.0, "north": 1.0, "west": 1.0},
              "kick_below_m": 1.5},
    "dock_doors": [{"side": "south", "at_m": 22.5}, {"side": "south", "at_m": 27.0}],
    "wall_inset_m": 0.005,
    "extinguishers": [{"side": "east", "at_m": 3.0, "height_m": 1.0}, {"side": "south", "at_m": 6.0, "height_m": 1.0}],
    # --- storage (start_m = centre-line point where the first bay starts; run_deg = bay direction) ---
    "racks": {
        "bay_length_m": 2.7,
        "levels_m": [0.0, 1.6, 3.2],
        "slot_offsets_m": [-0.62, 0.62],
        "rows": [
            {"id": "S1", "start_m": [8.0, 0.95], "run_deg": 0.0, "bays": 4},
            {"id": "E1", "start_m": [20.95, 5.0], "run_deg": 90.0, "bays": 5},
            {"id": "E2", "start_m": [24.85, 5.0], "run_deg": 90.0, "bays": 5},
            {"id": "E3", "start_m": [26.05, 5.0], "run_deg": 90.0, "bays": 5},
        ],
        "fill": {"seed": 42, "beam_load_p": 0.7, "floor_load_p": 0.45, "floor_pallet_p": 0.25},
    },
    # --- stations (pads point +X along the mean CSV arrival heading) ---
    "stations": {"pad_mesh": {"pick": "SM_Station_Pick", "drop": "SM_Station_Drop"}},
    "conveyor": {
        "station_type": "pick",
        "segments": 2,
        "azimuth_deg": None,          # None = bisector of the largest free sector around the station
        "min_end_gap_m": 1.0,         # first try: discharge end this far beyond the pad edge, then pushed out
        "infeed_boxes": [["SM_Box_Medium", 0.0, 0.85, 0.0], ["SM_Box_Medium", 0.0, 0.85, 60.0],
                         ["SM_Box_Small", 0.7, 0.85, 0.0]],   # mesh, along (m, away from station), lateral (m), z (cm)
        "stack_light": {"lateral_m": 0.75, "along_m": 0.2},   # from the discharge end; side picked automatically
    },
    # side: "left"/"right" of the arrival heading (map frame), or "auto" (side that clears first)
    "staging": [
        {"station": "DROP_A", "side": "left", "items": [["SM_PalletLoad", -0.65], ["SM_Pallet", 0.65]]},
        {"station": "DROP_B", "side": "right", "items": [["SM_PalletLoad", -0.65], ["SM_PalletLoad", 0.65]]},
    ],
    "staging_start_lateral_m": 1.2,
    "charger": {"mesh": "SM_Charger", "bollards_park_frame_m": [[-1.2, 2.2], [-1.2, -2.2]]},
    "cones_m": [[21.2, 3.2], [23.8, 3.2], [26.2, 3.2]],
    "barricades": [{"at_m": [7.3, 1.0], "heading_deg": 90.0}, {"at_m": [19.45, 1.0], "heading_deg": 90.0}],
    "markings": {
        "width_m": 0.1,
        "z_cm": 0.5,
        "lines": [
            {"from": [7.6, 1.75], "to": [19.2, 1.75], "color": "line_yellow"},
            {"from": [20.15, 4.75], "to": [20.15, 18.75], "color": "line_yellow"},
            {"from": [20.15, 4.75], "to": [29.8, 4.75], "color": "line_yellow"},
            {"from": [0.3, 18.9], "to": [29.7, 18.9], "color": "line_white"},
        ],
    },
    # --- lighting (None = keep the template actor's value) ---
    "lighting": {
        "rect_lights": {
            "positions_m": [[7.5, 5.5], [15.0, 5.5], [22.5, 5.5], [7.5, 14.5], [15.0, 14.5], [22.5, 14.5]],
            "height_m": 7.5, "intensity_lm": 2500.0, "source_cm": [240.0, 60.0], "temperature_k": 5200.0,
            "attenuation_radius_cm": 2500.0, "barn_door_deg": 70.0, "barn_door_length_cm": 20.0,
            "cast_shadows": True,
        },
        "sun_intensity_lux": None,
        "skylight_intensity": None,
    },
    "post_process": {"exposure_bias": -3.0, "motion_blur_amount": 0.0, "priority": 0.0},
}

SIDES = ("south", "north", "west", "east")


# ----------------------------------------------------------------------------------------
# Pure helpers (no unreal): data, frames, geometry, planning
# ----------------------------------------------------------------------------------------

def project_dir():
    if unreal is not None:
        return unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())
    return os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))


def load_route(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_trajectory(path):
    """CSV rows as (t, x, y, theta_rad, state)."""
    rows = []
    with open(path, "r", encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            try:
                rows.append((float(r["t"]), float(r["x"]), float(r["y"]), float(r["theta"]), r["state"]))
            except (KeyError, ValueError):
                continue
    return rows


def wrap_deg(a):
    return (a + 180.0) % 360.0 - 180.0


def circ_mean_deg(angles):
    if not angles:
        return None
    s = sum(math.sin(math.radians(a)) for a in angles)
    c = sum(math.cos(math.radians(a)) for a in angles)
    return math.degrees(math.atan2(s, c))


def unit(deg):
    r = math.radians(deg)
    return math.cos(r), math.sin(r)


def offset(x, y, heading_deg, along, lateral):
    """Point at (along, lateral) in a frame at (x, y) whose +along = heading, +lateral = heading + 90 (map left)."""
    fx, fy = unit(heading_deg)
    return x + along * fx - lateral * fy, y + along * fy + lateral * fx


def rect_poly(cx, cy, length, width, heading_deg):
    fx, fy = unit(heading_deg)
    hl, hw = length * 0.5, width * 0.5
    pts = []
    for sl, sw in ((1, 1), (-1, 1), (-1, -1), (1, -1)):
        pts.append((cx + sl * hl * fx - sw * hw * fy, cy + sl * hl * fy + sw * hw * fx))
    return pts


def map_to_world(x, y, cfg):
    ox, oy = cfg["map_origin_xy_cm"]
    psi = math.radians(cfg["map_yaw_deg"])
    a, b = x, -y
    return ox + 100.0 * (a * math.cos(psi) - b * math.sin(psi)), oy + 100.0 * (a * math.sin(psi) + b * math.cos(psi))


def world_to_map(wx, wy, cfg):
    ox, oy = cfg["map_origin_xy_cm"]
    psi = math.radians(cfg["map_yaw_deg"])
    dx, dy = (wx - ox) / 100.0, (wy - oy) / 100.0
    a = dx * math.cos(psi) + dy * math.sin(psi)
    b = -dx * math.sin(psi) + dy * math.cos(psi)
    return a, -b


def heading_to_yaw(heading_deg, cfg):
    """F1: world yaw of an object whose local +X points along map heading."""
    return wrap_deg(cfg["map_yaw_deg"] - heading_deg)


def _seg_point_dist(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    t = 0.0 if l2 == 0.0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _separated(p, q):
    for poly in (p, q):
        n = len(poly)
        for i in range(n):
            ax, ay = poly[i]
            bx, by = poly[(i + 1) % n]
            nx, ny = ay - by, bx - ax
            if nx == 0.0 and ny == 0.0:
                continue
            pp = [nx * x + ny * y for x, y in p]
            qq = [nx * x + ny * y for x, y in q]
            if max(pp) < min(qq) or max(qq) < min(pp):
                return True
    return False


def poly_dist(p, q):
    """Distance between two convex polygons (0 if they overlap). A 2-point polygon is a segment."""
    if not _separated(p, q):
        return 0.0
    best = float("inf")
    for a, b in ((p, q), (q, p)):
        n = len(b)
        for px, py in a:
            for i in range(n):
                ax, ay = b[i]
                bx, by = b[(i + 1) % n]
                d = _seg_point_dist(px, py, ax, ay, bx, by)
                if d < best:
                    best = d
    return best


class Sweep:
    """AGV footprint rectangles at every unique CSV pose (the swept area)."""

    def __init__(self, traj, length, width):
        seen = set()
        self.centres, self.rects = [], []
        for _, x, y, th, _ in traj:
            key = (round(x, 3), round(y, 3), round(th, 3))
            if key in seen:
                continue
            seen.add(key)
            self.centres.append((x, y))
            self.rects.append(rect_poly(x, y, length, width, math.degrees(th)))
        self.radius = math.hypot(length * 0.5, width * 0.5)
        xs = [p[0] for r in self.rects for p in r]
        ys = [p[1] for r in self.rects for p in r]
        self.bbox = [min(xs), min(ys), max(xs), max(ys)]

    def distance(self, poly):
        cx = sum(p[0] for p in poly) / len(poly)
        cy = sum(p[1] for p in poly) / len(poly)
        rad = max(math.hypot(p[0] - cx, p[1] - cy) for p in poly)
        best = float("inf")
        for (x, y), rect in zip(self.centres, self.rects):
            if math.hypot(x - cx, y - cy) - self.radius - rad >= best:
                continue
            d = poly_dist(poly, rect)
            if d < best:
                best = d
                if best == 0.0:
                    break
        return best


def route_points(route):
    return [(float(p[0]), float(p[1])) for p in route["route"]]


def route_distance(poly, route):
    pts = route_points(route)
    return min(poly_dist(poly, [pts[i], pts[i + 1]]) for i in range(len(pts) - 1))


def analyse_stations(route, traj, cfg):
    """Arrival headings (theta of the MOVING row before each dwell) and park heading per station."""
    out = {}
    tol = cfg["station_match_tol_m"]
    for s in route["stations"]:
        state = cfg["dwell_state"].get(s["type"])
        arrivals, park = [], {}
        prev, prev_at = None, False
        for row in traj:
            at = state is not None and row[4] == state and math.hypot(row[1] - s["x"], row[2] - s["y"]) <= tol
            if at:
                key = round(math.degrees(row[3]), 2)
                park[key] = park.get(key, 0) + 1
                if not prev_at and prev is not None and prev[4] == "MOVING":
                    arrivals.append(math.degrees(prev[3]))
            prev, prev_at = row, at
        mean = circ_mean_deg(arrivals)
        park_mode = max(park.items(), key=lambda kv: kv[1])[0] if park else None
        out[s["id"]] = {
            "type": s["type"], "x": s["x"], "y": s["y"], "visits": len(arrivals),
            "arrivals_deg": sorted({round(a, 2) for a in arrivals}),
            "arrival_mean_deg": None if mean is None else round(mean, 3),
            "park_mode_deg": park_mode,
        }
    return out


def free_sector_bisector(route, sx, sy):
    """Bisector of the largest angular gap between route segments touching (sx, sy)."""
    pts = route_points(route)
    angs = set()
    for i in range(len(pts) - 1):
        a, b = pts[i], pts[i + 1]
        if math.hypot(a[0] - sx, a[1] - sy) < 1e-6 and math.hypot(b[0] - sx, b[1] - sy) > 1e-6:
            angs.add(round(math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 360.0, 6))
        if math.hypot(b[0] - sx, b[1] - sy) < 1e-6 and math.hypot(a[0] - sx, a[1] - sy) > 1e-6:
            angs.add(round(math.degrees(math.atan2(a[1] - b[1], a[0] - b[0])) % 360.0, 6))
    angs = sorted(angs)
    if not angs:
        return 180.0
    best_gap, best_mid = -1.0, 180.0
    for i, a in enumerate(angs):
        b = angs[(i + 1) % len(angs)] + (360.0 if i == len(angs) - 1 else 0.0)
        if b - a > best_gap:
            best_gap, best_mid = b - a, (a + b) * 0.5
    return wrap_deg(best_mid)


class Planner:
    def __init__(self, cfg, route, traj):
        self.cfg = cfg
        self.route = route
        self.traj = traj
        self.sweep = Sweep(traj, *cfg["agv_footprint_m"])
        self.stations = analyse_stations(route, traj, cfg)
        self.items = []
        self.notes = []
        self.required = cfg["clearance_m"] + cfg["auto_clear_margin_m"]

    # -- item helpers --
    def size(self, mesh):
        return self.cfg["mesh_size_m"][mesh]

    def add(self, label, folder, kind, x, y, heading=0.0, z_cm=0.0, seg="background", role="obstacle", **extra):
        it = {"label": self.cfg["label_prefix"] + label, "folder": self.cfg["folder_root"] + "/" + folder,
              "kind": kind, "x": x, "y": y, "heading": heading, "z_cm": z_cm, "seg": seg, "role": role}
        it.update(extra)
        self.items.append(it)
        return it

    def add_mesh(self, label, folder, mesh, x, y, heading=0.0, z_cm=0.0, seg="background", role="obstacle", **extra):
        L, W, _ = self.size(mesh)
        return self.add(label, folder, "mesh", x, y, heading, z_cm, seg, role, mesh=mesh,
                        footprint=rect_poly(x, y, L, W, heading), **extra)

    def clearance(self, poly):
        return min(self.sweep.distance(poly), route_distance(poly, self.route))

    def push_out(self, make_poly, start, step=None, required=None, use_route=True):
        step = step or self.cfg["auto_clear_step_m"]
        required = self.required if required is None else required
        d, c = start, -1.0
        while d <= start + self.cfg["auto_clear_max_m"]:
            poly = make_poly(d)
            c = self.clearance(poly) if use_route else self.sweep.distance(poly)
            if c >= required:
                return d, c
            d += step
        self.notes.append("auto-clear gave up at %.2f m (clearance %.2f)" % (d, c))
        return d, c

    # -- layout parts --
    def floor(self):
        W, H = self.cfg["warehouse_size_m"]
        f = self.cfg["floor"]
        m = f["margin_m"]
        t = f["thickness_m"]
        self.add("Floor", "Floor", "box", W * 0.5, H * 0.5, 0.0, -t * 50.0, "floor", "floor",
                 dims_m=[W + 2 * m, H + 2 * m, t], material="floor")

    def walls(self):
        W, H = self.cfg["warehouse_size_m"]
        wc = self.cfg["walls"]
        t = wc["thickness_m"]
        geo = {"south": (W * 0.5, -t * 0.5, 0.0, W + 2 * t), "north": (W * 0.5, H + t * 0.5, 0.0, W + 2 * t),
               "west": (-t * 0.5, H * 0.5, 90.0, H + 2 * t), "east": (W + t * 0.5, H * 0.5, 90.0, H + 2 * t)}
        for side in SIDES:
            h = wc["height_m"][side]
            x, y, hd, length = geo[side]
            kick = h < wc["kick_below_m"]
            it = self.add("Wall_" + side.capitalize(), "Walls", "box", x, y, hd, h * 50.0, "wall", "obstacle",
                          dims_m=[length, t, h], material="kick_wall" if kick else "wall")
            it["footprint"] = rect_poly(x, y, length, t, hd)

    def wall_point(self, side, at_m, inset_m):
        """Point on the inner face of a wall plus the inward normal (map deg)."""
        W, H = self.cfg["warehouse_size_m"]
        if side == "south":
            return at_m, inset_m, 90.0
        if side == "north":
            return at_m, H - inset_m, -90.0
        if side == "west":
            return inset_m, at_m, 0.0
        return W - inset_m, at_m, 180.0

    def doors_and_wall_props(self):
        door_depth = self.size("SM_DockDoor")[1]
        for i, d in enumerate(self.cfg["dock_doors"]):
            x, y, n = self.wall_point(d["side"], d["at_m"], door_depth * 0.5 + self.cfg["wall_inset_m"])
            # SM_DockDoor front is local -Y = map heading + 90, so face it inward.
            self.add_mesh("DockDoor_%02d" % (i + 1), "Walls", "SM_DockDoor", x, y, n - 90.0, 0.0, "wall")
        ext_depth = self.size("SM_FireExtinguisher")[1]
        for i, e in enumerate(self.cfg["extinguishers"]):
            x, y, n = self.wall_point(e["side"], e["at_m"], ext_depth * 0.5 + self.cfg["wall_inset_m"])
            self.add_mesh("Extinguisher_%02d" % (i + 1), "Props", "SM_FireExtinguisher", x, y, n,
                          e["height_m"] * 100.0, "background")

    def racks(self):
        rc = self.cfg["racks"]
        fill = rc["fill"]
        rng = random.Random(fill["seed"])
        bay = rc["bay_length_m"]
        for row in rc["rows"]:
            sx, sy = row["start_m"]
            hd = row["run_deg"]
            for b in range(row["bays"]):
                cx, cy = offset(sx, sy, hd, (b + 0.5) * bay, 0.0)
                tag = "%s_%02d" % (row["id"], b + 1)
                self.add_mesh("Rack_" + tag, "Racks/" + row["id"], "SM_PalletRack", cx, cy, hd, 0.0, "rack")
                for li, level in enumerate(rc["levels_m"]):
                    for si, so in enumerate(rc["slot_offsets_m"]):
                        roll = rng.random()
                        px, py = offset(cx, cy, hd, so, 0.0)
                        name = "%s_L%d_S%d" % (tag, li, si + 1)
                        if li == 0:
                            if roll < fill["floor_load_p"]:
                                mesh, seg = "SM_PalletLoad", "load"
                            elif roll < fill["floor_load_p"] + fill["floor_pallet_p"]:
                                mesh, seg = "SM_Pallet", "pallet"
                            else:
                                continue
                        elif roll < fill["beam_load_p"]:
                            mesh, seg = "SM_PalletLoad", "load"
                        else:
                            continue
                        self.add_mesh("Stock_" + name, "Racks/" + row["id"], mesh, px, py, hd + 90.0,
                                      level * 100.0, seg, "stored")

    def station_pads(self):
        pads = self.cfg["stations"]["pad_mesh"]
        for sid, s in self.stations.items():
            mesh = pads.get(s["type"])
            if not mesh:
                continue
            hd = s["arrival_mean_deg"] if s["arrival_mean_deg"] is not None else 0.0
            self.add_mesh("Pad_" + sid, "Stations", mesh, s["x"], s["y"], hd, 0.0, "floor", "floor")

    def conveyor(self):
        cc = self.cfg["conveyor"]
        st = next((v for v in self.stations.values() if v["type"] == cc["station_type"]), None)
        if st is None:
            self.notes.append("no %s station for the conveyor" % cc["station_type"])
            return
        sx, sy = st["x"], st["y"]
        az = cc["azimuth_deg"] if cc["azimuth_deg"] is not None else free_sector_bisector(self.route, sx, sy)
        L, Wc, _ = self.size("SM_Conveyor_Straight")
        pad_half = self.size(self.cfg["stations"]["pad_mesh"][cc["station_type"]])[0] * 0.5
        n = cc["segments"]

        def conveyor_poly(d):
            c0 = offset(sx, sy, az, d + n * L * 0.5, 0.0)
            return rect_poly(c0[0], c0[1], n * L, Wc, az)

        d, c = self.push_out(conveyor_poly, pad_half + cc["min_end_gap_m"])
        self.conveyor_info = {"azimuth_deg": round(az, 3), "end_distance_m": round(d, 3),
                              "gap_to_pad_edge_m": round(d - pad_half, 3), "planned_clearance_m": round(c, 3)}
        for i in range(n):
            cx, cy = offset(sx, sy, az, d + (i + 0.5) * L, 0.0)
            # Flow points at the station.
            self.add_mesh("Conveyor_%02d" % (i + 1), "Stations", "SM_Conveyor_Straight", cx, cy, az + 180.0)
        far = d + n * L
        for i, (mesh, along, lat, z) in enumerate(cc["infeed_boxes"]):
            bx, by = offset(sx, sy, az, far + along - self.size(mesh)[0] * 0.5, lat)
            self.add_mesh("InfeedBox_%02d" % (i + 1), "Stations", mesh, bx, by, az, z, "load")
        # Stack light beside the discharge end, on the side with more clearance, pushed out if needed.
        sl = cc["stack_light"]
        Ls, Ws, _ = self.size("SM_StackLight")
        best = None
        for side in (1.0, -1.0):
            def sl_poly(extra, side=side):
                px, py = offset(sx, sy, az, d + sl["along_m"] + extra, side * sl["lateral_m"])
                return rect_poly(px, py, Ls, Ws, az)
            e, c = self.push_out(sl_poly, 0.0)
            if best is None or e < best[0] - 1e-9:
                best = (e, side, c)
        e, side, c = best
        px, py = offset(sx, sy, az, d + sl["along_m"] + e, side * sl["lateral_m"])
        self.add_mesh("StackLight_Pick", "Stations", "SM_StackLight", px, py, az)

    def staging(self):
        start = self.cfg["staging_start_lateral_m"]
        for grp in self.cfg["staging"]:
            st = self.stations.get(grp["station"])
            if st is None:
                self.notes.append("staging station %s not in route json" % grp["station"])
                continue
            hd = st["arrival_mean_deg"] or 0.0
            best = None
            sides = {"left": (1.0,), "right": (-1.0,)}.get(grp.get("side", "auto"), (1.0, -1.0))
            for side in sides:
                def polys(lat, side=side):
                    out = []
                    for mesh, along in grp["items"]:
                        L, W, _ = self.size(mesh)
                        px, py = offset(st["x"], st["y"], hd, along, side * lat)
                        out.append(rect_poly(px, py, L, W, hd))
                    return out

                lat, c = start, -1.0
                while lat <= start + self.cfg["auto_clear_max_m"]:
                    c = min(self.clearance(p) for p in polys(lat))
                    if c >= self.required:
                        break
                    lat += self.cfg["auto_clear_step_m"]
                if best is None or lat < best[0] - 1e-9:
                    best = (lat, side, c)
            lat, side, c = best
            for i, (mesh, along) in enumerate(grp["items"]):
                px, py = offset(st["x"], st["y"], hd, along, side * lat)
                seg = "pallet" if mesh == "SM_Pallet" else "load"
                self.add_mesh("Staging_%s_%02d" % (grp["station"], i + 1), "Stations", mesh, px, py, hd, 0.0, seg)

    def charger(self):
        cc = self.cfg["charger"]
        st = next((v for v in self.stations.values() if v["type"] == "charge"), None)
        if st is None:
            self.notes.append("no charge station")
            return
        park = st["park_mode_deg"] if st["park_mode_deg"] is not None else (st["arrival_mean_deg"] or 0.0)
        rear = park + 180.0
        L, Wd, _ = self.size(cc["mesh"])
        hd = park - 90.0   # contacts (local -Y = heading + 90) face the parked AGV

        def ch_poly(d):
            px, py = offset(st["x"], st["y"], rear, d, 0.0)
            return rect_poly(px, py, L, Wd, hd)

        start = self.cfg["agv_footprint_m"][0] * 0.5 + Wd * 0.5
        d, gap = self.push_out(ch_poly, start, self.cfg["dock_step_m"], self.cfg["dock_gap_m"], use_route=False)
        px, py = offset(st["x"], st["y"], rear, d, 0.0)
        self.add_mesh("Charger_" + [k for k, v in self.stations.items() if v is st][0], "Stations", cc["mesh"],
                      px, py, hd, 0.0, "background", "dock")
        self.charger_info = {"park_heading_deg": park, "centre_distance_m": round(d, 3), "planned_gap_m": round(gap, 3)}
        Lb, Wb, _ = self.size("SM_Bollard")
        for i, (along, lat) in enumerate(cc["bollards_park_frame_m"]):
            sgn = 1.0 if lat >= 0 else -1.0

            def b_poly(extra, along=along, lat=lat, sgn=sgn):
                bx, by = offset(st["x"], st["y"], park, along, lat + sgn * extra)
                return rect_poly(bx, by, Lb, Wb, park)

            e, _ = self.push_out(b_poly, 0.0)
            bx, by = offset(st["x"], st["y"], park, along, lat + sgn * e)
            self.add_mesh("Bollard_Charger_%02d" % (i + 1), "Props", "SM_Bollard", bx, by, park)

    def props(self):
        for i, (x, y) in enumerate(self.cfg["cones_m"]):
            self.add_mesh("Cone_%02d" % (i + 1), "Props", "SM_TrafficCone", x, y, 0.0)
        for i, b in enumerate(self.cfg["barricades"]):
            self.add_mesh("Barricade_%02d" % (i + 1), "Props", "SM_Barricade", b["at_m"][0], b["at_m"][1],
                          b["heading_deg"])

    def markings(self):
        mk = self.cfg["markings"]
        for i, ln in enumerate(mk["lines"]):
            (x1, y1), (x2, y2) = ln["from"], ln["to"]
            length = math.hypot(x2 - x1, y2 - y1)
            hd = math.degrees(math.atan2(y2 - y1, x2 - x1))
            self.add("Marking_%02d" % (i + 1), "Markings", "plane", (x1 + x2) * 0.5, (y1 + y2) * 0.5, hd,
                     mk["z_cm"], "floor", "floor", dims_m=[length, mk["width_m"]], material=ln["color"])

    def lights(self):
        rl = self.cfg["lighting"]["rect_lights"]
        for i, (x, y) in enumerate(rl["positions_m"]):
            self.add("RectLight_%02d" % (i + 1), "Lighting", "rect_light", x, y, 0.0, rl["height_m"] * 100.0,
                     None, "light")
        W, H = self.cfg["warehouse_size_m"]
        self.add("PostProcess_ManualExposure", "Lighting", "ppv", W * 0.5, H * 0.5, 0.0, 300.0, None, "volume")

    def build(self):
        self.conveyor_info, self.charger_info = {}, {}
        for step in (self.floor, self.walls, self.doors_and_wall_props, self.racks, self.station_pads,
                     self.conveyor, self.staging, self.charger, self.props, self.markings, self.lights):
            step()
        return self.items

    def check(self, polys=None):
        """Clearance of every obstacle footprint (planned, or `polys` = {label: (role, polygon)})."""
        if polys is None:
            polys = {it["label"]: (it["role"], it["footprint"]) for it in self.items if "footprint" in it}
        res = {"required_m": self.cfg["clearance_m"], "obstacles_checked": 0, "min_to_swept_footprint_m": None,
               "nearest_to_swept": None, "min_to_route_polyline_m": None, "nearest_to_route": None,
               "violations": [], "docks": {}}
        best_s, best_r = float("inf"), float("inf")
        for label, (role, poly) in sorted(polys.items()):
            if role == "dock":
                res["docks"][label] = round(self.sweep.distance(poly), 3)
                continue
            if role not in ("obstacle", "stored"):
                continue
            res["obstacles_checked"] += 1
            ds = self.sweep.distance(poly)
            dr = route_distance(poly, self.route)
            if ds < best_s:
                best_s, res["nearest_to_swept"] = ds, label
            if dr < best_r:
                best_r, res["nearest_to_route"] = dr, label
            if ds < self.cfg["clearance_m"] or dr < self.cfg["clearance_m"]:
                res["violations"].append({"label": label, "to_swept_m": round(ds, 3), "to_route_m": round(dr, 3)})
        res["min_to_swept_footprint_m"] = round(best_s, 3)
        res["min_to_route_polyline_m"] = round(best_r, 3)
        return res


def make_planner(cfg=None):
    cfg = cfg or CONFIG
    proj = project_dir()
    route = load_route(os.path.join(proj, cfg["route_json"]))
    traj = load_trajectory(os.path.join(proj, cfg["run_csv"]))
    p = Planner(cfg, route, traj)
    p.build()
    return p


# ----------------------------------------------------------------------------------------
# Unreal part
# ----------------------------------------------------------------------------------------

def _log(msg):
    if unreal is not None:
        unreal.log(msg)
    else:
        print(msg)


def _first_asset(paths, cache):
    for p in paths or []:
        if p is None:
            continue
        if p not in cache:
            cache[p] = unreal.EditorAssetLibrary.load_asset(p) if unreal.EditorAssetLibrary.does_asset_exist(p) else None
        if cache[p] is not None:
            return cache[p], p
    return None, None


def _mesh_path(cfg, name):
    return "{0}/{1}/{1}/StaticMeshes/{1}.{1}".format(cfg["mesh_root"], name)


def _has_tag(actor, tag):
    return any(str(t) == tag for t in actor.tags)


def measure_floor_top(actors, cfg):
    prefix = cfg["floor_tag_prefix"]
    template = None
    for a in actors:
        for t in a.tags:
            s = str(t)
            if s.startswith(prefix):
                return float(s[len(prefix):]), "tag " + s, a
        if a.get_actor_label() == cfg["template_floor"]["label"] and not _has_tag(a, cfg["tag"]):
            template = a
    if template is not None:
        origin, extent = template.get_actor_bounds(False)
        return origin.z + extent.z, "bounds of template actor '%s'" % template.get_actor_label(), template
    return cfg["floor_top_z_fallback_cm"], "CONFIG fallback", None


def _apply_seg(actor, comp, seg, cfg):
    tags = [unreal.Name(cfg["tag"])]
    if seg is not None:
        tags.append(unreal.Name(cfg["seg_tag_prefix"] + seg))
        value = cfg["stencil"][seg]
        if comp is not None:
            comp.set_editor_property("render_custom_depth", value > 0)
            comp.set_editor_property("custom_depth_stencil_value", value)
    actor.set_editor_property("tags", tags)


def _spawn_item(eas, it, cfg, floor_z, cache, missing):
    wx, wy = map_to_world(it["x"], it["y"], cfg)
    loc = unreal.Vector(wx, wy, floor_z + it["z_cm"])
    yaw = heading_to_yaw(it["heading"], cfg)
    kind = it["kind"]
    comp = None
    if kind in ("mesh", "box", "plane"):
        if kind == "mesh":
            path = _mesh_path(cfg, it["mesh"])
        else:
            path = cfg["engine_cube"] if kind == "box" else cfg["engine_plane"]
        mesh, _ = _first_asset([path], cache)
        if mesh is None:
            missing.append(path)
            return None
        # spawn_actor_from_object needs the level-editor placement path (fails in commandlets); by class works in both.
        actor = eas.spawn_actor_from_class(unreal.StaticMeshActor, loc, unreal.Rotator(roll=0.0, pitch=0.0, yaw=yaw))
        comp = actor.static_mesh_component
        comp.set_static_mesh(mesh)
        if kind != "mesh":
            unit_m = cfg["engine_shape_size_cm"] / 100.0
            d = it["dims_m"]
            actor.set_actor_scale3d(unreal.Vector(d[0] / unit_m, d[1] / unit_m, (d[2] / unit_m) if kind == "box" else 1.0))
        if it.get("material"):
            mat, _ = _first_asset(cfg["materials"].get(it["material"]), cache)
            if mat is None:
                missing.append("material:" + it["material"])
            else:
                for i in range(comp.get_num_materials()):
                    comp.set_material(i, mat)
        if it["role"] == "floor" and kind != "box":
            comp.set_editor_property("cast_shadow", False)
    elif kind == "rect_light":
        rl = cfg["lighting"]["rect_lights"]
        actor = eas.spawn_actor_from_class(unreal.RectLight, loc, unreal.Rotator(roll=0.0, pitch=-90.0, yaw=0.0))
        lc = actor.get_component_by_class(unreal.RectLightComponent)
        lc.set_mobility(unreal.ComponentMobility.MOVABLE)
        lc.set_editor_property("intensity_units", unreal.LightUnits.LUMENS)
        lc.set_editor_property("intensity", rl["intensity_lm"])
        lc.set_editor_property("source_width", rl["source_cm"][0])
        lc.set_editor_property("source_height", rl["source_cm"][1])
        lc.set_editor_property("attenuation_radius", rl["attenuation_radius_cm"])
        lc.set_editor_property("barn_door_angle", rl["barn_door_deg"])
        lc.set_editor_property("barn_door_length", rl["barn_door_length_cm"])
        lc.set_editor_property("use_temperature", True)
        lc.set_editor_property("temperature", rl["temperature_k"])
        lc.set_editor_property("cast_shadows", rl["cast_shadows"])
    elif kind == "ppv":
        pp = cfg["post_process"]
        actor = eas.spawn_actor_from_class(unreal.PostProcessVolume, loc, unreal.Rotator(roll=0.0, pitch=0.0, yaw=0.0))
        actor.set_editor_property("unbound", True)
        actor.set_editor_property("priority", pp["priority"])
        s = actor.get_editor_property("settings")
        s.set_editor_property("override_auto_exposure_method", True)
        s.set_editor_property("auto_exposure_method", unreal.AutoExposureMethod.AEM_MANUAL)
        s.set_editor_property("override_auto_exposure_apply_physical_camera_exposure", True)
        s.set_editor_property("auto_exposure_apply_physical_camera_exposure", False)
        s.set_editor_property("override_auto_exposure_bias", True)
        s.set_editor_property("auto_exposure_bias", pp["exposure_bias"])
        if pp.get("motion_blur_amount") is not None:
            s.set_editor_property("override_motion_blur_amount", True)
            s.set_editor_property("motion_blur_amount", pp["motion_blur_amount"])
        actor.set_editor_property("settings", s)
    else:
        raise ValueError("unknown item kind " + kind)
    _apply_seg(actor, comp, it["seg"], cfg)
    actor.set_actor_label(it["label"])
    actor.set_folder_path(it["folder"])
    return actor


def actor_footprint(actor, cfg):
    """Oriented footprint (map metres) from the mesh's local bounding box and the actor transform."""
    comp = actor.static_mesh_component
    mesh = comp.static_mesh if comp else None
    if mesh is None:
        return None
    bb = mesh.get_bounding_box()
    xf = actor.get_actor_transform()
    pts = []
    for lx, ly in ((bb.min.x, bb.min.y), (bb.max.x, bb.min.y), (bb.max.x, bb.max.y), (bb.min.x, bb.max.y)):
        w = xf.transform_location(unreal.Vector(lx, ly, bb.min.z))
        pts.append(world_to_map(w.x, w.y, cfg))
    return pts


def _tune_template_lights(actors, cfg, log):
    lt = cfg["lighting"]
    for a in actors:
        if _has_tag(a, cfg["tag"]):
            continue
        if lt.get("sun_intensity_lux") is not None and isinstance(a, unreal.DirectionalLight):
            a.light_component.set_editor_property("intensity", lt["sun_intensity_lux"])
            log.append("sun intensity -> %s lux on %s" % (lt["sun_intensity_lux"], a.get_actor_label()))
        if lt.get("skylight_intensity") is not None and isinstance(a, unreal.SkyLight):
            a.light_component.set_editor_property("intensity", lt["skylight_intensity"])
            log.append("skylight intensity -> %s on %s" % (lt["skylight_intensity"], a.get_actor_label()))


def build(cfg=None):
    """Destroy previous TwinLayout actors and rebuild into the current editor level. Returns the summary."""
    cfg = cfg or CONFIG
    if unreal is None:
        raise RuntimeError("build() needs Unreal Python; use --plan-only outside the editor")
    t0 = time.time()
    eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
    planner = make_planner(cfg)
    summary = {"ok": False, "world": world.get_path_name() if world else None}
    changes = []
    with unreal.ScopedEditorTransaction("Build Twin warehouse layout"):
        removed = 0
        for a in eas.get_all_level_actors():
            if _has_tag(a, cfg["tag"]):
                eas.destroy_actor(a)
                removed += 1
        actors = eas.get_all_level_actors()
        floor_z, floor_src, template = measure_floor_top(actors, cfg)
        if template is not None:
            drop = cfg["template_floor"]["drop_cm"]
            origin, extent = template.get_actor_bounds(False)
            cur_top = origin.z + extent.z
            loc = template.get_actor_location()
            template.set_actor_location(unreal.Vector(loc.x, loc.y, loc.z + (floor_z - drop) - cur_top), False, False)
            tags = [t for t in template.tags if not str(t).startswith(cfg["floor_tag_prefix"])]
            tags.append(unreal.Name("%s%.3f" % (cfg["floor_tag_prefix"], floor_z)))
            template.set_editor_property("tags", tags)
            changes.append("template floor '%s' top -> %.3f cm (FloorTopZ %.3f - %.1f)"
                           % (template.get_actor_label(), floor_z - drop, floor_z, drop))
        _tune_template_lights(actors, cfg, changes)
        cache, missing, spawned = {}, [], []
        for it in planner.items:
            a = _spawn_item(eas, it, cfg, floor_z, cache, missing)
            if a is not None:
                spawned.append((it, a))

    # Clearance from the real geometry.
    polys, counts, kinds = {}, {}, {}
    xs, ys, zs = [], [], []
    for it, a in spawned:
        counts[it["seg"] or "none"] = counts.get(it["seg"] or "none", 0) + 1
        kinds[it["kind"]] = kinds.get(it["kind"], 0) + 1
        if it["kind"] in ("mesh", "box", "plane"):
            fp = actor_footprint(a, cfg)
            if fp:
                polys[it["label"]] = (it["role"], fp)
            o, e = a.get_actor_bounds(False)
            xs += [o.x - e.x, o.x + e.x]
            ys += [o.y - e.y, o.y + e.y]
            zs += [o.z - e.z, o.z + e.z]
    clearance = planner.check(polys)
    stencil_counts = {}
    for k, v in counts.items():
        stencil_counts["%s(%s)" % (k, cfg["stencil"].get(k, "-"))] = v
    mn = world_to_map(min(xs), max(ys), cfg) if xs else None
    mx = world_to_map(max(xs), min(ys), cfg) if xs else None
    summary.update({
        "ok": not missing and not clearance["violations"] and all(v > 0.0 for v in clearance["docks"].values()),
        "removed_previous": removed,
        "spawned": len(spawned),
        "floor_top_z_cm": round(floor_z, 3),
        "floor_top_z_source": floor_src,
        "counts_by_class": stencil_counts,
        "counts_by_kind": kinds,
        "bbox_world_cm": {"min": [round(min(xs), 1), round(min(ys), 1), round(min(zs), 1)],
                          "max": [round(max(xs), 1), round(max(ys), 1), round(max(zs), 1)]} if xs else None,
        "bbox_map_m": {"min": [round(mn[0], 3), round(mn[1], 3)], "max": [round(mx[0], 3), round(mx[1], 3)]} if xs else None,
        "clearance": clearance,
        "sweep": {"poses": len(planner.sweep.centres), "bbox_map_m": [round(v, 3) for v in planner.sweep.bbox]},
        "stations": planner.stations,
        "conveyor": planner.conveyor_info,
        "charger": planner.charger_info,
        "template_changes": changes,
        "missing_assets": sorted(set(missing)),
        "notes": planner.notes,
        "seconds": round(time.time() - t0, 2),
    })
    unreal.log("TWIN_LAYOUT_RESULT=" + json.dumps(summary, sort_keys=True))
    return summary


def _plan_only():
    p = make_planner()
    res = p.check()
    kinds = {}
    for it in p.items:
        kinds[it["kind"]] = kinds.get(it["kind"], 0) + 1
    print(json.dumps({"items": len(p.items), "kinds": kinds, "clearance": res, "stations": p.stations,
                      "conveyor": p.conveyor_info, "charger": p.charger_info, "notes": p.notes,
                      "sweep_bbox": p.sweep.bbox, "poses": len(p.sweep.centres)}, indent=1))


def main(argv):
    args = [a for a in argv if isinstance(a, str)]
    if "--plan-only" in args or unreal is None:
        _plan_only()
        return
    if "--map" in args:
        path = args[args.index("--map") + 1]
        unreal.EditorLoadingAndSavingUtils.load_map(path)
    summary = build()
    if "--save" in args:
        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
        pkg = world.get_outermost().get_name()
        if pkg == "/Game/Twin/Maps/Lvl_Warehouse" and "--allow-main-map" not in args:
            unreal.log_error("refusing to save /Game/Twin/Maps/Lvl_Warehouse headless without --allow-main-map "
                             "(only do that while the editor is closed)")
            return
        ok = unreal.EditorLoadingAndSavingUtils.save_map(world, pkg)
        unreal.log("TWIN_LAYOUT_SAVED=%s %s" % (pkg, ok))
    return summary


if __name__ == "__main__":
    main(sys.argv[1:])
