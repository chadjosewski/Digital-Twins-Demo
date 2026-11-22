"""Headless test of build_layout.py (pythonscript commandlet only; never touches Lvl_Warehouse).

1. Copies Content/Twin/Maps/Lvl_Warehouse.umap byte-for-byte to Saved/LayoutSrc/ (the read-only
   /Temp mount), so Unreal never opens the original package and the running editor can keep saving it.
2. Loads the copy, destroys every actor whose class name contains "FeedDirector" or "AGV" (the test
   level must never start an MQTT client), saves it as /Game/Twin/Spikes/Layout/Lvl_LayoutTest and reloads it.
3. Runs build_layout.build() twice and compares full level snapshots (labels, classes, meshes,
   transforms, tags, stencils): identical => idempotent.
4. Adds a test-only top-down CameraActor (tag TwinLayoutTestOnly, not part of build_layout) and saves.

    UnrealEditor-Cmd.exe <uproject> -run=pythonscript -script="<abs>/tools/layout/test_layout_headless.py [result.json]"

Logs one line: TWIN_LAYOUT_TEST_RESULT=<json>.
"""

import importlib
import json
import math
import os
import shutil
import sys

import unreal

SOURCE_MAP_FILE = "Content/Twin/Maps/Lvl_Warehouse.umap"
COPY_DIR = "Saved/LayoutSrc"                      # mounted as /Temp/
COPY_PACKAGE = "/Temp/LayoutSrc/Lvl_Warehouse"
TEST_MAP = "/Game/Twin/Spikes/Layout/Lvl_LayoutTest"
STRIP_CLASS_SUBSTRINGS = ("FeedDirector", "AGV")
TEST_TAG = "TwinLayoutTestOnly"
TOPDOWN = {"label": "TEST_Cam_TopDown", "folder": "LayoutTest", "height_m": 45.0, "margin_m": 1.0,
           "aspect": 16.0 / 9.0}


def snapshot(eas):
    rows = []
    for a in eas.get_all_level_actors():
        loc, rot, scl = a.get_actor_location(), a.get_actor_rotation(), a.get_actor_scale3d()
        row = [a.get_actor_label(), a.get_class().get_name(),
               [round(loc.x, 2), round(loc.y, 2), round(loc.z, 2)],
               [round(rot.pitch, 3), round(rot.yaw, 3), round(rot.roll, 3)],
               [round(scl.x, 4), round(scl.y, 4), round(scl.z, 4)],
               sorted(str(t) for t in a.tags), str(a.get_folder_path())]
        if isinstance(a, unreal.StaticMeshActor):
            c = a.static_mesh_component
            row += [c.static_mesh.get_path_name() if c.static_mesh else None,
                    [m.get_path_name() if m else None for m in c.get_materials()],
                    bool(c.get_editor_property("render_custom_depth")),
                    int(c.get_editor_property("custom_depth_stencil_value"))]
        rows.append(row)
    rows.sort(key=lambda r: json.dumps(r))
    return rows


def stencil_check(eas, cfg):
    """Every TwinLayout mesh actor: Seg_<class> tag present, stencil == table value, custom depth iff value > 0."""
    bad, per_value = [], {}
    for a in eas.get_all_level_actors():
        tags = [str(t) for t in a.tags]
        if cfg["tag"] not in tags or not isinstance(a, unreal.StaticMeshActor):
            continue
        seg = [t[len(cfg["seg_tag_prefix"]):] for t in tags if t.startswith(cfg["seg_tag_prefix"])]
        c = a.static_mesh_component
        value = int(c.get_editor_property("custom_depth_stencil_value"))
        on = bool(c.get_editor_property("render_custom_depth"))
        if len(seg) != 1 or seg[0] not in cfg["stencil"] or cfg["stencil"][seg[0]] != value or on != (value > 0):
            bad.append([a.get_actor_label(), seg, value, on])
        key = "%s=%d%s" % (seg[0] if seg else "?", value, "" if on else " (no custom depth)")
        per_value[key] = per_value.get(key, 0) + 1
    return {"ok": not bad, "mismatches": bad[:10], "per_class": per_value}


def strip_feed_actors(eas):
    removed = []
    for a in eas.get_all_level_actors():
        cls = a.get_class().get_name()
        if any(s.lower() in cls.lower() for s in STRIP_CLASS_SUBSTRINGS):
            removed.append("%s (%s)" % (a.get_actor_label(), cls))
            eas.destroy_actor(a)
    return removed


def add_topdown_camera(eas, bl):
    cfg = bl.CONFIG
    for a in eas.get_all_level_actors():
        if any(str(t) == TEST_TAG for t in a.tags):
            eas.destroy_actor(a)
    floor_z = bl.measure_floor_top(eas.get_all_level_actors(), cfg)[0]
    W, H = cfg["warehouse_size_m"]
    m = TOPDOWN["margin_m"]
    width_m = max(W + 2 * m, (H + 2 * m) * TOPDOWN["aspect"])
    fov = 2.0 * math.degrees(math.atan(width_m * 0.5 / TOPDOWN["height_m"]))
    wx, wy = bl.map_to_world(W * 0.5, H * 0.5, cfg)
    loc = unreal.Vector(wx, wy, floor_z + TOPDOWN["height_m"] * 100.0)
    # pitch -90 looking down; yaw = map yaw - 90 puts map +x right and map +y up on screen
    cam = eas.spawn_actor_from_class(unreal.CameraActor, loc,
                                     unreal.Rotator(roll=0.0, pitch=-90.0, yaw=cfg["map_yaw_deg"] - 90.0))
    cc = cam.camera_component
    cc.set_editor_property("field_of_view", fov)
    cc.set_editor_property("aspect_ratio", TOPDOWN["aspect"])
    cc.set_editor_property("constrain_aspect_ratio", True)
    cam.set_editor_property("auto_activate_for_player", unreal.AutoReceiveInput.DISABLED)
    cam.set_editor_property("tags", [unreal.Name(TEST_TAG)])
    cam.set_actor_label(TOPDOWN["label"])
    cam.set_folder_path(TOPDOWN["folder"])
    return {"label": TOPDOWN["label"], "world_cm": [wx, wy, loc.z], "map_centre_m": [W * 0.5, H * 0.5],
            "height_above_floor_m": TOPDOWN["height_m"], "hfov_deg": fov, "aspect": TOPDOWN["aspect"],
            "floor_top_z_cm": floor_z, "screen": "map +x right, map +y up"}


def main(argv):
    out_path = argv[0] if argv else None
    proj = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())
    res = {"ok": False, "test_map": TEST_MAP, "errors": []}
    eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    try:
        src = os.path.join(proj, SOURCE_MAP_FILE)
        dst_dir = os.path.join(proj, COPY_DIR)
        os.makedirs(dst_dir, exist_ok=True)
        dst = os.path.join(dst_dir, os.path.basename(SOURCE_MAP_FILE))
        shutil.copyfile(src, dst)
        res["source_copy"] = dst
        world = unreal.EditorLoadingAndSavingUtils.load_map(COPY_PACKAGE)
        if world is None:
            raise RuntimeError("could not load " + COPY_PACKAGE)
        res["stripped"] = strip_feed_actors(eas)
        if not unreal.EditorLoadingAndSavingUtils.save_map(world, TEST_MAP):
            raise RuntimeError("save as " + TEST_MAP + " failed")
        world = unreal.EditorLoadingAndSavingUtils.load_map(TEST_MAP)
        res["loaded"] = world.get_path_name()
        left = [a.get_class().get_name() for a in eas.get_all_level_actors()
                if any(s.lower() in a.get_class().get_name().lower() for s in STRIP_CLASS_SUBSTRINGS)]
        if left:
            raise RuntimeError("feed/AGV actors still present: %s" % left)
        res["actors_before_build"] = len(eas.get_all_level_actors())

        layout_dir = os.path.join(proj, "tools", "layout")
        if layout_dir not in sys.path:
            sys.path.insert(0, layout_dir)
        import build_layout as bl
        bl = importlib.reload(bl)

        r1 = bl.build()
        s1 = snapshot(eas)
        r2 = bl.build()
        s2 = snapshot(eas)
        diff = [i for i, (a, b) in enumerate(zip(s1, s2)) if a != b]
        res["idempotent"] = (s1 == s2)
        res["actors_after_build_1"] = len(s1)
        res["actors_after_build_2"] = len(s2)
        res["layout_actors"] = sum(1 for r in s2 if bl.CONFIG["tag"] in r[5])
        res["snapshot_diffs"] = [s1[i] for i in diff[:5]] + [s2[i] for i in diff[:5]]
        res["build_1"] = {k: r1[k] for k in ("ok", "spawned", "removed_previous", "seconds")}
        res["build_2"] = r2
        res["stencil_check"] = stencil_check(eas, bl.CONFIG)
        res["topdown_camera"] = add_topdown_camera(eas, bl)
        if not unreal.EditorLoadingAndSavingUtils.save_map(world, TEST_MAP):
            raise RuntimeError("final save failed")
        res["saved"] = True
        res["ok"] = bool(res["idempotent"] and r1["ok"] and r2["ok"] and res["stencil_check"]["ok"])
    except Exception as e:  # report, never leave the caller guessing
        res["errors"].append(repr(e))
    try:
        os.remove(res.get("source_copy", ""))
    except OSError as e:
        res["copy_cleanup"] = repr(e)
    text = json.dumps(res, sort_keys=True)
    if out_path:
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(json.dumps(res, indent=1, sort_keys=True))
    unreal.log("TWIN_LAYOUT_TEST_RESULT=" + text)


main(sys.argv[1:])
