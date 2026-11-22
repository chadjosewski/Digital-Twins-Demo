"""Kenney (CC0) models -> normalized single-asset USD files for the SAS_DT_Demo warehouse kit.

Modes
-----
extract  (plain CPython, no bpy - run with -I because the zip is untrusted data):
    python -I tools/usd/kenney_to_usd.py extract <kit.zip> <new_empty_dest_dir>

inspect  (headless Blender): print objects / bbox / materials of model files
    blender -b -Y --factory-startup --python-exit-code 1 --python tools/usd/kenney_to_usd.py -- inspect <model.glb> [...]

convert  (headless Blender): build every asset in KENNEY_ASSETS (or --only NAME ...)
    blender -b -Y --factory-startup --python-exit-code 1 --python tools/usd/kenney_to_usd.py -- \
        convert --kenney-root <extracted_root> --out assets/usd/warehouse --work <scratch_dir> [--only SM_Pallet ...]

<extracted_root> holds one folder per kit (factory-kit/, retro-urban-kit/, ...), each the
output of the extract mode. Only .glb/.gltf/.fbx/.obj files are imported; .blend files from
downloads are never opened.

Conventions (shared with build_procedural.py): meters, Z-up, +X = length/forward axis,
origin at bottom-center on the floor, one root prim per file (/<AssetName>), UsdPreviewSurface
materials, textures copied by the exporter into <out>/textures/ with relative paths.
"""

import json
import math
import os
import shutil
import sys
import zipfile

MODEL_EXTS = (".glb", ".gltf", ".fbx", ".obj")

# --------------------------------------------------------------------------------------
# Asset table. Paths are relative to <kenney_root>/<kit>/. "fit" modes:
#   exact          non-uniform scale so the bbox equals target exactly
#   uniform_max    uniform scale so the largest bbox dimension equals max(target)
#   uniform_x      uniform scale so the X (length) dimension equals target[0]
#   uniform_z      uniform scale so the Z (height) dimension equals target[2]
# rot_z: degrees about +Z applied after import (Blender's glTF importer already converts
# glTF Y-up to Z-up) so the asset's length axis ends up on +X.
# A "parts" list builds a composite: every part is normalized like a single asset, then
# offset by "at" (x, y, z of its bottom-center) and everything is joined into ONE mesh.
# --------------------------------------------------------------------------------------
GLB = "Models/GLB format/"

# Kits used (download zip -> extract mode -> <kenney_root>/<kit>/). All CC0 1.0, see each kit's License.txt.
KENNEY_KITS = {
    "factory-kit": {
        "title": "Factory Kit 3.0 (remade Conveyor Kit)",
        "page": "https://kenney.nl/assets/factory-kit",
        "zip": "https://kenney.nl/media/pages/assets/factory-kit/edaac9d4f6-1777639602/kenney_factory-kit_3.0.zip",
        "license": "CC0 1.0 (factory-kit/License.txt)",
    },
    "retro-urban-kit": {
        "title": "Retro Urban Kit 2.0",
        "page": "https://kenney.nl/assets/retro-urban-kit",
        "zip": "https://kenney.nl/media/pages/assets/retro-urban-kit/8314d4db22-1738147509/kenney_retro-urban-kit.zip",
        "license": "CC0 1.0 (retro-urban-kit/License.txt)",
    },
}

KENNEY_ASSETS = [
    {
        "name": "SM_Pallet",
        "kit": "retro-urban-kit", "model": GLB + "pallet.glb",
        "target": (1.2, 1.0, 0.144), "fit": "exact", "rot_z": 0,
        "notes": "Kenney Retro Urban pallet, scaled to EUR pallet 1.2 x 1.0 x 0.144 m.",
    },
    {
        "name": "SM_Box_Small",
        "kit": "factory-kit", "model": GLB + "box-small.glb",
        "target": (0.4, 0.4, 0.4), "fit": "exact", "rot_z": 0,
        "notes": "Kenney Factory Kit taped cardboard box (0.595x0.5x0.55 source) fitted to a 0.4 m cube.",
    },
    {
        "name": "SM_Box_Medium",
        "kit": "factory-kit", "model": GLB + "box-small.glb",
        "target": (0.6, 0.6, 0.6), "fit": "exact", "rot_z": 0,
        "notes": "Kenney Factory Kit taped cardboard box fitted to a 0.6 m cube (same source as SM_Box_Small; "
                 "box-large/box-wide are flat 2:1 boxes).",
    },
    {
        "name": "SM_Conveyor_Straight",
        "kit": "factory-kit", "model": GLB + "conveyor-long-sides.glb",
        "target": (2.0, 0.8, 0.8), "fit": "exact", "rot_z": 0,
        "notes": "Kenney Factory Kit long conveyor with side rails (2.0x1.0x0.4 source) fitted to 2.0 L x 0.8 W x 0.8 H; "
                 "belt runs along +X, belt top at z=0.8.",
    },
    {
        "name": "SM_DockDoor",
        "kit": "factory-kit", "model": GLB + "door-wide-closed.glb",
        "solidify": 0.06,
        "target": (3.0, 0.06, 3.5), "fit": "exact", "rot_z": 0,
        "notes": "Kenney Factory Kit sectional door panel (closed). Source is a single plane; given 6 cm thickness. "
                 "3.0 W (X) x 3.5 H, panel in the XZ plane, front faces -Y. Place flush in a wall opening.",
    },
    {
        "name": "SM_PalletLoad",
        "notes": "Composite: Kenney Retro Urban pallet (1.2x1.0x0.144) + 2 layers of 2x2 Kenney Factory Kit cardboard "
                 "boxes (0.59x0.49x0.475, top layer turned 90 deg), joined into ONE mesh. What SM_AGV carries.",
        "parts": [
            {"kit": "retro-urban-kit", "model": GLB + "pallet.glb",
             "target": (1.2, 1.0, 0.144), "fit": "exact", "rot_z": 0, "at": (0.0, 0.0, 0.0)},
        ] + [
            {"kit": "factory-kit", "model": GLB + "box-small.glb",
             "target": (0.59, 0.49, 0.475), "fit": "exact", "rot_z": rz,
             "at": (sx * 0.3, sy * 0.25, 0.144 + layer * 0.48)}
            for layer, rz in ((0, 0), (1, 90))
            for sx in (-1, 1) for sy in (-1, 1)
        ],
        "target": (1.2, 1.0, 1.104),
    },
    {
        "name": "SM_TrafficCone",
        "kit": "factory-kit", "model": GLB + "cone.glb",
        "target": (0.36, 0.36, 0.5), "fit": "exact", "rot_z": 0,
        "notes": "Optional extra. Kenney Factory Kit traffic cone, 0.36 x 0.36 x 0.5 m.",
    },
    {
        "name": "SM_StackLight",
        "kit": "factory-kit", "model": GLB + "warning-traffic.glb",
        "target": (0.4, 0.4, 1.5), "fit": "uniform_z", "rot_z": 0,
        "notes": "Optional extra. Kenney Factory Kit signal tower (red/amber/green) on a post, 1.5 m tall. "
                 "Station status light.",
    },
    {
        "name": "SM_Barricade",
        "kit": "retro-urban-kit", "model": GLB + "detail-barrier-type-a.glb",
        "target": (1.2, 0.4, 1.1), "fit": "uniform_x", "rot_z": 0,
        "notes": "Optional extra. Kenney Retro Urban striped barricade, 1.2 m long (uniform scale).",
    },
]

# USD export settings shared by both scripts. Names verified against Blender 5.2.2's
# bpy.ops.wm.usd_export.get_rna_type().properties (see README).
USD_EXPORT_SETTINGS = dict(
    selected_objects_only=True,
    export_animation=False,
    export_hair=False,
    export_uvmaps=True,
    rename_uvmaps=True,
    export_mesh_colors=True,
    export_normals=True,
    export_materials=True,
    export_subdivision="IGNORE",
    export_armatures=False,
    export_shapekeys=False,
    use_instancing=False,
    evaluation_mode="RENDER",          # evaluated (modifier-applied) meshes
    generate_preview_surface=True,     # UsdPreviewSurface ON
    generate_materialx_network=False,  # MaterialX OFF
    convert_orientation=False,         # native Blender Z-up, no axis conversion
    export_textures_mode="NEW",        # write textures next to the .usdc (./textures/)
    overwrite_textures=True,
    relative_paths=True,
    xform_op_mode="TRS",
    export_custom_properties=False,
    author_blender_name=False,
    convert_world_material=False,      # no dome light from the world
    allow_unicode=False,
    export_meshes=True,
    export_lights=False,
    export_cameras=False,
    export_curves=False,
    export_points=False,
    export_volumes=False,
    triangulate_meshes=False,
    merge_parent_xform=True,           # /SM_X/<Part> is the Mesh prim itself
    convert_scene_units="METERS",
    meters_per_unit=1.0,
)


# ======================================================================================
# extract (no bpy)
# ======================================================================================
def safe_extract(zip_path, dest, max_total=512 * 1024 * 1024):
    """Extract an untrusted zip into a NEW (or empty) folder, refusing unsafe members."""
    dest = os.path.abspath(dest)
    if os.path.isdir(dest) and os.listdir(dest):
        raise SystemExit(f"refusing: destination is not empty: {dest}")
    os.makedirs(dest, exist_ok=True)
    total = 0
    count = 0
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            name = info.filename.replace("\\", "/")
            parts = [p for p in name.split("/") if p not in ("", ".")]
            if name.startswith("/") or (parts and ":" in parts[0]) or ".." in parts:
                raise SystemExit(f"refusing unsafe member path: {info.filename!r}")
            if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                print(f"skip symlink member: {info.filename!r}")
                continue
            target = os.path.abspath(os.path.join(dest, *parts)) if parts else dest
            if os.path.commonpath([dest, target]) != dest:
                raise SystemExit(f"refusing member outside dest: {info.filename!r}")
            if info.is_dir():
                os.makedirs(target, exist_ok=True)
                continue
            total += info.file_size
            if total > max_total:
                raise SystemExit("refusing: archive expands beyond size limit")
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            count += 1
    print(f"extracted {count} files ({total} bytes) -> {dest}")


# ======================================================================================
# Blender helpers (imported lazily so 'extract' runs without bpy)
# ======================================================================================
def _bpy():
    import bpy  # noqa: WPS433
    return bpy


def reset_scene():
    bpy = _bpy()
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0


def import_model(path):
    """Import one model file, return the list of newly created objects."""
    bpy = _bpy()
    ext = os.path.splitext(path)[1].lower()
    if ext not in MODEL_EXTS:
        raise ValueError(f"not an allowed model file: {path}")
    before = set(bpy.data.objects)
    if ext in (".glb", ".gltf"):
        # keep images as external files so stage_images() can copy them under unique names
        bpy.ops.import_scene.gltf(filepath=path, merge_vertices=False, import_pack_images=False)
    elif ext == ".fbx":
        bpy.ops.import_scene.fbx(filepath=path)
    else:
        bpy.ops.wm.obj_import(filepath=path)
    return [o for o in bpy.data.objects if o not in before]


def world_bbox(objs):
    from mathutils import Vector
    lo = Vector((math.inf,) * 3)
    hi = Vector((-math.inf,) * 3)
    for o in objs:
        if o.type != "MESH":
            continue
        mw = o.matrix_world
        for v in o.data.vertices:
            w = mw @ v.co
            lo = Vector(map(min, lo, w))
            hi = Vector(map(max, hi, w))
    return lo, hi


def join_meshes(objs, name):
    """Bake world transforms into mesh data, join all meshes into one object, drop empties."""
    from mathutils import Matrix
    bpy = _bpy()
    meshes = [o for o in objs if o.type == "MESH"]
    if not meshes:
        raise RuntimeError("no mesh objects imported")
    bpy.context.view_layer.update()
    world = {o: o.matrix_world.copy() for o in meshes}
    for o in meshes:
        o.data = o.data.copy()  # never share mesh data between objects we bake
        o.data.transform(world[o])
        o.parent = None
        o.matrix_parent_inverse = Matrix.Identity(4)
        o.matrix_basis = Matrix.Identity(4)
    for o in objs:
        if o.type != "MESH":
            bpy.data.objects.remove(o, do_unlink=True)
    bpy.ops.object.select_all(action="DESELECT")
    for o in meshes:
        o.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    if len(meshes) > 1:
        bpy.ops.object.join()
    obj = bpy.context.view_layer.objects.active
    obj.name = name
    obj.data.name = name
    return obj


def normalize(obj, target, fit, rot_z=0.0):
    """Rotate about Z, scale to target (meters), origin -> bottom-center. Mesh-level, so the
    object keeps an identity transform."""
    from mathutils import Matrix, Vector
    me = obj.data
    if rot_z:
        me.transform(Matrix.Rotation(math.radians(rot_z), 4, "Z"))
    lo, hi = world_bbox([obj])
    dim = hi - lo
    tx, ty, tz = target
    if fit == "exact":
        s = Vector((tx / dim.x, ty / dim.y, tz / dim.z))
    elif fit == "uniform_max":
        k = max(target) / max(dim)
        s = Vector((k, k, k))
    elif fit == "uniform_x":
        k = tx / dim.x
        s = Vector((k, k, k))
    elif fit == "uniform_z":
        k = tz / dim.z
        s = Vector((k, k, k))
    else:
        raise ValueError(f"unknown fit mode {fit}")
    center = Vector(((lo.x + hi.x) / 2, (lo.y + hi.y) / 2, lo.z))
    me.transform(Matrix.Translation(-center))
    me.transform(Matrix.Diagonal((s.x, s.y, s.z, 1.0)))
    if s.x * s.y * s.z < 0:
        me.flip_normals()
    me.update()
    return world_bbox([obj])


def clean_identifier(text):
    out = "".join(c if c.isalnum() else "_" for c in text)
    while "__" in out:
        out = out.replace("__", "_")
    return out.strip("_")


def pbrify_material(mat):
    """Some kits (e.g. Retro Urban) are KHR_materials_unlit: Blender imports them as an
    Emission/LightPath/Transparent network, which the USD exporter cannot translate. Rebuild
    such materials as Principled BSDF <- Image Texture so they become UsdPreviewSurface +
    UsdUVTexture. (Their glTF texture-transform Mapping nodes are identity; dropped.)"""
    nt = mat.node_tree
    outs = [n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"]
    out = next((n for n in outs if n.is_active_output), outs[0] if outs else None)
    if out is not None and out.inputs["Surface"].is_linked:
        if out.inputs["Surface"].links[0].from_node.type == "BSDF_PRINCIPLED":
            return False
    tex = next((n for n in nt.nodes if n.type == "TEX_IMAGE" and n.image is not None), None)
    for n in nt.nodes:
        if n.type == "MAPPING":
            loc, rot, scl = (tuple(n.inputs[k].default_value) for k in ("Location", "Rotation", "Scale"))
            if any(abs(v) > 1e-6 for v in loc + rot) or any(abs(v - 1) > 1e-6 for v in scl):
                print(f"WARNING {mat.name}: non-identity texture mapping dropped")
    emis = next((n for n in nt.nodes if n.type == "EMISSION"), None)
    flat = tuple(emis.inputs["Color"].default_value) if emis is not None else (0.8, 0.8, 0.8, 1.0)
    image = tex.image if tex else None
    interp, ext = (tex.interpolation, tex.extension) if tex else ("Linear", "REPEAT")
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = 0.85
    bsdf.inputs["Metallic"].default_value = 0.0
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    if image is not None:
        t = nt.nodes.new("ShaderNodeTexImage")
        t.image, t.interpolation, t.extension = image, interp, ext
        nt.links.new(t.outputs["Color"], bsdf.inputs["Base Color"])
    else:
        bsdf.inputs["Base Color"].default_value = flat
    for attr, val in (("surface_render_method", "DITHERED"), ("blend_method", "OPAQUE")):
        try:
            setattr(mat, attr, val)
        except (AttributeError, TypeError):
            pass
    return True


def simplify_uv_inputs(mat):
    """glTF imports wire Image Texture <- Mapping (identity) <- UV Map('UVMap'). The USD exporter
    turns that into UsdTransform2d + a primvar reader for 'UVMap', but rename_uvmaps exports the
    mesh UVs as 'st' -> the material would point at a primvar that does not exist. Unlink
    identity chains so the exporter writes a plain reader for the default 'st' primvar."""
    nt = mat.node_tree
    for tex in [n for n in nt.nodes if n.type == "TEX_IMAGE"]:
        vec = tex.inputs["Vector"]
        if not vec.is_linked:
            continue
        src = vec.links[0].from_node
        if src.type == "MAPPING":
            loc, rot, scl = (tuple(src.inputs[k].default_value) for k in ("Location", "Rotation", "Scale"))
            identity = all(abs(v) < 1e-6 for v in loc + rot) and all(abs(v - 1) < 1e-6 for v in scl)
            upstream = src.inputs["Vector"].links[0].from_node if src.inputs["Vector"].is_linked else None
            if not identity or (upstream is not None and upstream.type not in ("UVMAP", "TEX_COORD")):
                print(f"WARNING {mat.name}: kept non-trivial texture mapping")
                continue
        elif src.type not in ("UVMAP", "TEX_COORD"):
            continue
        nt.links.remove(vec.links[0])
    for n in [n for n in nt.nodes if n.type in ("MAPPING", "UVMAP") and not any(o.is_linked for o in n.outputs)]:
        nt.nodes.remove(n)


def stage_images(obj, kit, work_dir):
    """Rename materials/images to unique, kit-qualified names and point every image at a
    uniquely named copy in work_dir. Kenney kits all ship 'colormap.png'; without this they
    would collide (and silently be skipped) inside the shared <out>/textures/ folder.
    Re-imports of the same kit material collapse onto one material (composites)."""
    bpy = _bpy()
    kit_id = "".join(p.capitalize() for p in kit.replace("_", "-").split("-"))
    os.makedirs(work_dir, exist_ok=True)
    for slot in obj.material_slots:
        mat = slot.material
        if mat is None or mat.name.startswith("M_"):
            continue
        base = clean_identifier(mat.name.split(".")[0])
        mname = f"M_Kenney_{kit_id}_{base.capitalize()}"
        existing = bpy.data.materials.get(mname)
        if existing is not None:
            slot.material = existing
            continue
        mat.name = mname
        if mat.node_tree is None:
            continue
        if pbrify_material(mat):
            print(f"rebuilt unlit material {mname} as Principled BSDF")
        simplify_uv_inputs(mat)
        for node in mat.node_tree.nodes:
            if node.type != "TEX_IMAGE" or node.image is None:
                continue
            img = node.image
            if img.name.startswith("T_"):
                continue
            src = bpy.path.abspath(img.filepath) if img.filepath else ""
            stem = clean_identifier(os.path.splitext(os.path.basename(src or img.name))[0].split(".")[0])
            iname = f"T_Kenney_{kit_id}_{stem.capitalize()}"
            prev = bpy.data.images.get(iname)
            if prev is not None:
                node.image = prev
                continue
            dst = os.path.join(work_dir, iname + ".png")
            if os.path.isfile(src):
                shutil.copyfile(src, dst)
            else:  # embedded / packed image: write its pixels out
                img.save(filepath=dst)
            if img.packed_file is not None:
                img.unpack(method="REMOVE")
            img.filepath = dst
            img.name = iname
            img.reload()


def export_usd(objs, root_name, out_path):
    bpy = _bpy()
    bpy.ops.object.select_all(action="DESELECT")
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = objs[0]
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    result = bpy.ops.wm.usd_export(filepath=out_path, root_prim_path="/" + root_name, **USD_EXPORT_SETTINGS)
    if "FINISHED" not in result:
        raise RuntimeError(f"usd_export failed for {out_path}: {result}")


def measure_usd(path):
    """Re-open the exported file with pxr and report what Unreal will actually see."""
    from pxr import Usd, UsdGeom, UsdShade, Sdf
    stage = Usd.Stage.Open(path)
    default = stage.GetDefaultPrim()
    roots = [p.GetName() for p in stage.GetPseudoRoot().GetChildren()]
    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_, UsdGeom.Tokens.render])
    rng = cache.ComputeWorldBound(default).ComputeAlignedRange()
    lo, hi = rng.GetMin(), rng.GetMax()
    materials, textures, meshes = [], [], []
    for prim in stage.Traverse():
        if prim.IsA(UsdShade.Material):
            materials.append(prim.GetName())
        elif prim.IsA(UsdGeom.Mesh):
            meshes.append(str(prim.GetPath()))
        if prim.GetTypeName() == "Shader":
            attr = prim.GetAttribute("inputs:file")
            if attr and attr.Get() is not None:
                textures.append(attr.Get().path)
    return {
        "default_prim": default.GetName() if default else None,
        "root_prims": roots,
        "up_axis": UsdGeom.GetStageUpAxis(stage),
        "meters_per_unit": UsdGeom.GetStageMetersPerUnit(stage),
        "bbox_min": [round(v, 4) for v in lo],
        "bbox_max": [round(v, 4) for v in hi],
        "bbox_m": [round(hi[i] - lo[i], 4) for i in range(3)],
        "materials": sorted(set(materials)),
        "textures": sorted(set(textures)),
        "meshes": meshes,
    }


def update_manifest(manifest_path, entries):
    data = {"assets": []}
    if os.path.isfile(manifest_path):
        with open(manifest_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    by_name = {a["name"]: a for a in data.get("assets", [])}
    for e in entries:
        by_name[e["name"]] = e
    data["assets"] = [by_name[k] for k in sorted(by_name)]
    data["kenney_kits"] = KENNEY_KITS
    data["conventions"] = {
        "units": "meters (metersPerUnit 1.0)",
        "up_axis": "Z",
        "forward_length_axis": "+X",
        "pivot_default": "bottom-center on the floor (z=0)",
        "root_prim": "one root Xform per file named after the asset, set as defaultPrim",
        "materials": "UsdPreviewSurface (no MaterialX); textures in ./textures/ with relative paths",
    }
    with open(manifest_path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")


def manifest_entry(name, out_dir, source, pivot, notes, extra=None):
    path = os.path.join(out_dir, name + ".usdc")
    m = measure_usd(path)
    entry = {
        "name": name,
        "file": name + ".usdc",
        "source": source,
        "bbox_m": m["bbox_m"],
        "bbox_min_m": m["bbox_min"],
        "bbox_max_m": m["bbox_max"],
        "pivot": pivot,
        "materials": m["materials"],
        "textures": m["textures"],
        "prims": m["meshes"],
        "default_prim": m["default_prim"],
        "up_axis": m["up_axis"],
        "meters_per_unit": m["meters_per_unit"],
        "notes": notes,
    }
    if m["root_prims"] != [name] or m["default_prim"] != name:
        raise RuntimeError(f"{name}: expected single root prim /{name}, got {m['root_prims']} (default {m['default_prim']})")
    if extra:
        entry.update(extra)
    return entry


# ======================================================================================
# modes
# ======================================================================================
def cmd_inspect(paths):
    bpy = _bpy()
    for path in paths:
        reset_scene()
        objs = import_model(path)
        lo, hi = world_bbox(objs)
        info = {
            "file": os.path.basename(path),
            "objects": [(o.name, o.type, o.parent.name if o.parent else None) for o in objs],
            "verts": sum(len(o.data.vertices) for o in objs if o.type == "MESH"),
            "bbox_min": [round(v, 4) for v in lo],
            "bbox_max": [round(v, 4) for v in hi],
            "dims": [round(hi[i] - lo[i], 4) for i in range(3)],
            "materials": sorted({s.material.name for o in objs if o.type == "MESH" for s in o.material_slots if s.material}),
            "images": [(i.name, i.filepath, bool(i.packed_file), tuple(i.size)) for i in bpy.data.images],
        }
        print("INSPECT " + json.dumps(info))


def build_single(spec, kenney_root, work_dir, name="part"):
    """Import + join + (optional solidify) + normalize one Kenney model. No scene reset."""
    import bmesh
    path = os.path.join(kenney_root, spec["kit"], spec["model"])
    objs = import_model(path)
    obj = join_meshes(objs, name)
    if spec.get("solidify"):
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        bmesh.ops.solidify(bm, geom=bm.faces[:], thickness=spec["solidify"])
        bm.to_mesh(obj.data)
        bm.free()
    normalize(obj, spec["target"], spec["fit"], spec.get("rot_z", 0))
    stage_images(obj, spec["kit"], work_dir)
    return obj


def build_composite(spec, kenney_root, work_dir):
    from mathutils import Matrix
    bpy = _bpy()
    reset_scene()
    parts = []
    for i, part in enumerate(spec["parts"]):
        obj = build_single(part, kenney_root, work_dir, name=f"part_{i:02d}")
        obj.data.transform(Matrix.Translation(part["at"]))
        parts.append(obj)
    bpy.ops.object.select_all(action="DESELECT")
    for o in parts:
        o.select_set(True)
    bpy.context.view_layer.objects.active = parts[0]
    bpy.ops.object.join()  # identical materials collapse onto one slot
    obj = bpy.context.view_layer.objects.active
    obj.name = spec["name"]
    obj.data.name = spec["name"]
    return obj


def cmd_convert(args):
    import argparse
    ap = argparse.ArgumentParser(prog="kenney_to_usd.py convert")
    ap.add_argument("--kenney-root", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--work", required=True, help="scratch folder for uniquely named texture copies")
    ap.add_argument("--only", nargs="*", default=None)
    a = ap.parse_args(args)
    out_dir = os.path.abspath(a.out)
    entries = []
    for spec in KENNEY_ASSETS:
        name = spec["name"]
        if a.only and name not in a.only:
            continue
        if "parts" in spec:
            obj = build_composite(spec, a.kenney_root, a.work)
            kits = sorted({p["kit"] for p in spec["parts"]})
            source = "kenney:" + " + ".join(sorted({f"{p['kit']}/{os.path.basename(p['model'])}" for p in spec["parts"]}))
        else:
            reset_scene()
            obj = build_single(spec, a.kenney_root, a.work, name=name)
            kits = [spec["kit"]]
            source = f"kenney:{spec['kit']}/{os.path.basename(spec['model'])}"
        out_path = os.path.join(out_dir, name + ".usdc")
        export_usd([obj], name, out_path)
        entry = manifest_entry(name, out_dir, source, "bottom-center on floor (0,0,0); length along +X",
                               spec.get("notes", ""),
                               {"target_m": list(spec["target"]),
                                "license": "CC0 1.0 - " + ", ".join(f"{k}/License.txt" for k in kits)})
        entries.append(entry)
        print("EXPORTED " + json.dumps({k: entry[k] for k in ("name", "bbox_m", "materials", "textures")}))
    update_manifest(os.path.join(out_dir, "manifest.json"), entries)


def main():
    argv = sys.argv
    args = argv[argv.index("--") + 1:] if "--" in argv else argv[1:]
    if not args:
        raise SystemExit(__doc__)
    mode, rest = args[0], args[1:]
    if mode == "extract":
        if len(rest) != 2:
            raise SystemExit("usage: extract <zip> <dest_dir>")
        safe_extract(rest[0], rest[1])
    elif mode == "inspect":
        cmd_inspect(rest)
    elif mode == "convert":
        cmd_convert(rest)
    else:
        raise SystemExit(f"unknown mode {mode!r}")


if __name__ == "__main__":
    main()
