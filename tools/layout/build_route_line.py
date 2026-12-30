"""Mini Warehouse Twin - M2 route line builder (Unreal Python).

Draws the AGV route (GDD R5 "emissive floor line") into the CURRENTLY LOADED editor level as thin,
flat, emissive strips on the warehouse floor, with a small round joint piece at every vertex so the
corners read as one continuous line.

Data-driven:
- the route polyline comes from Content/Data/Feed/agv_route_01.json ("route": closed polyline,
  map metres). Each distinct leg is drawn once: the out-and-back charger spur PICK_1 -> CHG_1 ->
  PICK_1 (and any other leg that repeats in either direction) becomes a single strip;
- the map frame (MapOrigin, MapYaw; GDD F1) is read from the level's BP_FeedDirector instance,
  with build_layout.py's CONFIG as the fallback;
- FloorTopZ comes from the template Floor's "TwinFloorTopZ=<z>" tag (written by build_layout.py);
- every other number is in CONFIG below.

Segmentation: the strips have render custom depth OFF and no Seg_ tag, so the mask keeps reading
the floor class underneath (GDD R5 "exclude from segmentation"). No collision, no shadows.

Idempotent: every spawned actor is tagged "TwinRoute" and placed in the outliner folder
"Layout/Route"; a run first destroys every actor tagged TwinRoute, then rebuilds, inside one undo
transaction. It never creates or saves assets (the material MI_RouteLine is an asset of its own).
Logs one line: TWIN_ROUTE_RESULT=<json summary> with the segment count, the total length (m) and the
max deviation (cm) of the drawn vertices from F1, measured from the spawned geometry.

Run inside the running editor (e.g. through an execute_python tool), then save the level:
    import runpy; runpy.run_path(r"D:/_Repos/mini-warehouse-twin/tools/layout/build_route_line.py", run_name="__main__")
Offline check of the legs and lengths (no Unreal):
    python build_route_line.py --plan-only
"""

import json
import math
import os
import runpy
import sys
import time

try:
    import unreal
except ImportError:  # offline planning with a normal Python
    unreal = None

CONFIG = {
    # --- data sources, relative to the project directory ---
    "route_json": "Content/Data/Feed/agv_route_01.json",
    "layout_script": "tools/layout/build_layout.py",   # fallback map frame: its CONFIG map_origin_xy_cm / map_yaw_deg
    # --- map frame from the level ---
    "director_label": "FeedDirector",
    "director_class_prefix": "BP_FeedDirector",
    "map_origin_property": "MapOrigin",
    "map_yaw_property": "MapYaw",
    "floor_tag_prefix": "TwinFloorTopZ=",
    "floor_top_z_fallback_cm": -0.5,
    # --- identity ---
    "tag": "TwinRoute",
    "folder": "Layout/Route",
    "label_prefix": "RTE_",
    # --- geometry (cm) ---
    "strip_width_cm": 8.0,
    "z_offset_cm": 0.3,               # strip height above FloorTopZ (the layout's zone lines sit at 0.5 cm)
    "joint_diameter_cm": 8.0,         # round joint piece at every vertex
    "joint_height_cm": 0.1,           # joint disc thickness; its top sits at the strip height
    "dedupe_tol_m": 0.001,            # vertices closer than this are the same point
    "engine_plane": "/Engine/BasicShapes/Plane.Plane",
    "engine_cylinder": "/Engine/BasicShapes/Cylinder.Cylinder",
    "engine_shape_size_cm": 100.0,
    # --- look ---
    "materials": ["/Game/Twin/Materials/MI_RouteLine.MI_RouteLine",
                  "/Game/Twin/Materials/M_AgvStatus.M_AgvStatus"],   # first existing path wins
    "cast_shadow": False,
    "render_custom_depth": False,
    "custom_depth_stencil_value": 0,
    "collision_profile": "NoCollision",
    # --- checks ---
    "max_vertex_deviation_cm": 5.0,
}


# ----------------------------------------------------------------------------------------
# Pure helpers (no unreal)
# ----------------------------------------------------------------------------------------

def project_dir():
    if unreal is not None:
        return unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())
    return os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))


def load_route(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def wrap_deg(a):
    return (a + 180.0) % 360.0 - 180.0


def map_to_world(x, y, origin_xy, yaw_deg):
    """GDD F1 (XY part): a = x, b = -y; X = Ox + 100(a cos psi - b sin psi); Y = Oy + 100(a sin psi + b cos psi)."""
    psi = math.radians(yaw_deg)
    a, b = x, -y
    return (origin_xy[0] + 100.0 * (a * math.cos(psi) - b * math.sin(psi)),
            origin_xy[1] + 100.0 * (a * math.sin(psi) + b * math.cos(psi)))


def heading_to_yaw(heading_deg, yaw_deg):
    """GDD F1 yaw of an object whose local +X points along a map heading."""
    return wrap_deg(yaw_deg - heading_deg)


def vertex_names(route):
    names = {}
    for s in route.get("stations", []):
        names[(round(float(s["x"]), 3), round(float(s["y"]), 3))] = s["id"]
    return names


def plan_legs(route, cfg):
    """Distinct legs of the route polyline (each undirected leg once) and the distinct vertices."""
    tol = cfg["dedupe_tol_m"]
    pts = [(float(p[0]), float(p[1])) for p in route["route"]]
    verts = []

    def vid(p):
        for i, q in enumerate(verts):
            if math.hypot(p[0] - q[0], p[1] - q[1]) <= tol:
                return i
        verts.append(p)
        return len(verts) - 1

    ids = [vid(p) for p in pts]
    names = vertex_names(route)
    wp = 0
    vnames = []
    for v in verts:
        n = names.get((round(v[0], 3), round(v[1], 3)))
        if n is None:
            wp += 1
            n = "WP%d" % wp
        vnames.append(n)
    legs, seen, dropped = [], set(), []
    for i in range(len(ids) - 1):
        a, b = ids[i], ids[i + 1]
        if a == b:
            dropped.append({"index": i, "reason": "zero length"})
            continue
        key = (min(a, b), max(a, b))
        if key in seen:
            dropped.append({"index": i, "reason": "repeats %s-%s" % (vnames[a], vnames[b])})
            continue
        seen.add(key)
        (x1, y1), (x2, y2) = verts[a], verts[b]
        legs.append({"a": a, "b": b, "from": vnames[a], "to": vnames[b],
                     "length_m": math.hypot(x2 - x1, y2 - y1),
                     "heading_deg": math.degrees(math.atan2(y2 - y1, x2 - x1))})
    used = sorted({leg["a"] for leg in legs} | {leg["b"] for leg in legs})
    return {"points": len(pts), "vertices": verts, "vertex_names": vnames, "used_vertices": used,
            "legs": legs, "dropped": dropped}


# ----------------------------------------------------------------------------------------
# Unreal part
# ----------------------------------------------------------------------------------------

def _has_tag(actor, tag):
    return any(str(t) == tag for t in actor.tags)


def _first_asset(paths):
    for p in paths or []:
        if p and unreal.EditorAssetLibrary.does_asset_exist(p):
            a = unreal.EditorAssetLibrary.load_asset(p)
            if a is not None:
                return a, p
    return None, None


def read_map_frame(actors, cfg, proj):
    """(origin_xy_cm, yaw_deg, source): from the level's BP_FeedDirector, else build_layout CONFIG."""
    for a in actors:
        cls = a.get_class().get_name()
        if a.get_actor_label() == cfg["director_label"] or cls.startswith(cfg["director_class_prefix"]):
            try:
                o = a.get_editor_property(cfg["map_origin_property"])
                yaw = float(a.get_editor_property(cfg["map_yaw_property"]))
                return (float(o.x), float(o.y)), yaw, "%s (%s.%s/%s)" % (
                    a.get_actor_label(), cls, cfg["map_origin_property"], cfg["map_yaw_property"])
            except Exception as e:  # property missing on an older director: fall back
                unreal.log_warning("route line: cannot read the map frame from %s: %s" % (a.get_actor_label(), e))
    lay = runpy.run_path(os.path.join(proj, cfg["layout_script"]), run_name="twin_layout_config")["CONFIG"]
    return tuple(lay["map_origin_xy_cm"]), float(lay["map_yaw_deg"]), cfg["layout_script"] + " CONFIG"


def read_floor_top(actors, cfg):
    prefix = cfg["floor_tag_prefix"]
    for a in actors:
        for t in a.tags:
            s = str(t)
            if s.startswith(prefix):
                return float(s[len(prefix):]), "tag " + s + " on " + a.get_actor_label()
    return cfg["floor_top_z_fallback_cm"], "CONFIG fallback"


def _style(actor, comp, mat, cfg, label):
    if mat is not None:
        for i in range(comp.get_num_materials()):
            comp.set_material(i, mat)
    comp.set_collision_profile_name(cfg["collision_profile"])
    comp.set_collision_enabled(unreal.CollisionEnabled.NO_COLLISION)
    comp.set_editor_property("cast_shadow", cfg["cast_shadow"])
    comp.set_editor_property("render_custom_depth", cfg["render_custom_depth"])
    comp.set_editor_property("custom_depth_stencil_value", cfg["custom_depth_stencil_value"])
    actor.set_editor_property("tags", [unreal.Name(cfg["tag"])])
    actor.set_actor_label(cfg["label_prefix"] + label)
    actor.set_folder_path(cfg["folder"])


def _local_to_world_xy(actor, lx, ly, lz):
    w = actor.get_actor_transform().transform_location(unreal.Vector(lx, ly, lz))
    return w.x, w.y, w.z


def build(cfg=None):
    """Destroy previous TwinRoute actors and redraw the route line. Returns the summary dict."""
    cfg = cfg or CONFIG
    if unreal is None:
        raise RuntimeError("build() needs Unreal Python; use --plan-only outside the editor")
    t0 = time.time()
    proj = project_dir()
    route = load_route(os.path.join(proj, cfg["route_json"]))
    plan = plan_legs(route, cfg)
    eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
    unit = cfg["engine_shape_size_cm"]
    width, jd, jh = cfg["strip_width_cm"], cfg["joint_diameter_cm"], cfg["joint_height_cm"]
    summary = {"ok": False, "world": world.get_path_name() if world else None}
    strips, joints, missing = [], [], []
    with unreal.ScopedEditorTransaction("Build Twin route line"):
        removed = 0
        for a in eas.get_all_level_actors():
            if _has_tag(a, cfg["tag"]):
                eas.destroy_actor(a)
                removed += 1
        actors = eas.get_all_level_actors()
        origin, yaw, frame_src = read_map_frame(actors, cfg, proj)
        floor_z, floor_src = read_floor_top(actors, cfg)
        z = floor_z + cfg["z_offset_cm"]
        plane, _ = _first_asset([cfg["engine_plane"]])
        cyl, _ = _first_asset([cfg["engine_cylinder"]])
        mat, mat_path = _first_asset(cfg["materials"])
        if plane is None:
            missing.append(cfg["engine_plane"])
        if cyl is None:
            missing.append(cfg["engine_cylinder"])
        if mat is None:
            missing.append("material")
        verts_w = [map_to_world(v[0], v[1], origin, yaw) for v in plan["vertices"]]
        if plane is not None:
            for i, leg in enumerate(plan["legs"]):
                (x1, y1), (x2, y2) = verts_w[leg["a"]], verts_w[leg["b"]]
                loc = unreal.Vector((x1 + x2) * 0.5, (y1 + y2) * 0.5, z)
                rot = unreal.Rotator(roll=0.0, pitch=0.0, yaw=heading_to_yaw(leg["heading_deg"], yaw))
                a = eas.spawn_actor_from_class(unreal.StaticMeshActor, loc, rot)
                comp = a.static_mesh_component
                comp.set_static_mesh(plane)
                a.set_actor_scale3d(unreal.Vector(leg["length_m"] * 100.0 / unit, width / unit, 1.0))
                _style(a, comp, mat, cfg, "Leg_%02d_%s_%s" % (i + 1, leg["from"], leg["to"]))
                strips.append((leg, a))
        if cyl is not None:
            for vi in plan["used_vertices"]:
                x, y = verts_w[vi]
                a = eas.spawn_actor_from_class(unreal.StaticMeshActor, unreal.Vector(x, y, z - jh * 0.5),
                                               unreal.Rotator(roll=0.0, pitch=0.0, yaw=0.0))
                comp = a.static_mesh_component
                comp.set_static_mesh(cyl)
                a.set_actor_scale3d(unreal.Vector(jd / unit, jd / unit, jh / unit))
                _style(a, comp, mat, cfg, "Joint_%02d_%s" % (vi + 1, plan["vertex_names"][vi]))
                joints.append((vi, a))

    # Check the drawn geometry against F1: strip ends (from the mesh bounds and the actor transform)
    # and joint centres versus the F1 position of each route vertex.
    dev_xy, dev_z, total_world = 0.0, 0.0, 0.0
    worst = None
    for leg, a in strips:
        bb = a.static_mesh_component.static_mesh.get_bounding_box()
        cy = (bb.min.y + bb.max.y) * 0.5
        ends = [_local_to_world_xy(a, bb.min.x, cy, bb.max.z), _local_to_world_xy(a, bb.max.x, cy, bb.max.z)]
        total_world += math.hypot(ends[1][0] - ends[0][0], ends[1][1] - ends[0][1]) / 100.0
        for vi in (leg["a"], leg["b"]):
            ex, ey = verts_w[vi]
            d = min(math.hypot(p[0] - ex, p[1] - ey) for p in ends)
            if d > dev_xy:
                dev_xy, worst = d, "%s end at %s" % (a.get_actor_label(), plan["vertex_names"][vi])
            dev_z = max(dev_z, max(abs(p[2] - z) for p in ends))
    for vi, a in joints:
        loc = a.get_actor_location()
        ex, ey = verts_w[vi]
        d = math.hypot(loc.x - ex, loc.y - ey)
        if d > dev_xy:
            dev_xy, worst = d, a.get_actor_label()
    total_m = sum(leg["length_m"] for leg in plan["legs"])
    summary.update({
        "ok": not missing and len(strips) == len(plan["legs"]) and dev_xy <= cfg["max_vertex_deviation_cm"],
        "removed_previous": removed,
        "route_points": plan["points"],
        "segments": len(strips),
        "joints": len(joints),
        "legs": [{"from": leg["from"], "to": leg["to"], "length_m": round(leg["length_m"], 3)} for leg in plan["legs"]],
        "dropped_legs": plan["dropped"],
        "total_length_m": round(total_m, 3),
        "total_length_drawn_m": round(total_world, 3),
        "max_vertex_deviation_cm": round(dev_xy, 4),
        "max_vertex_deviation_at": worst,
        "max_strip_z_error_cm": round(dev_z, 4),
        "strip_z_cm": round(z, 3),
        "floor_top_z_cm": round(floor_z, 3),
        "floor_top_z_source": floor_src,
        "map_origin_xy_cm": [round(origin[0], 3), round(origin[1], 3)],
        "map_yaw_deg": yaw,
        "map_frame_source": frame_src,
        "material": mat_path,
        "missing_assets": missing,
        "seconds": round(time.time() - t0, 2),
    })
    unreal.log("TWIN_ROUTE_RESULT=" + json.dumps(summary, sort_keys=True))
    return summary


def _plan_only():
    route = load_route(os.path.join(project_dir(), CONFIG["route_json"]))
    plan = plan_legs(route, CONFIG)
    print(json.dumps({"route_points": plan["points"], "segments": len(plan["legs"]),
                      "legs": [{"from": l["from"], "to": l["to"], "length_m": round(l["length_m"], 3)}
                               for l in plan["legs"]],
                      "dropped_legs": plan["dropped"],
                      "total_length_m": round(sum(l["length_m"] for l in plan["legs"]), 3)}, indent=1))


def main(argv):
    args = [a for a in argv if isinstance(a, str)]
    if "--plan-only" in args or unreal is None:
        _plan_only()
        return None
    return build()


if __name__ == "__main__":
    main(sys.argv[1:])
