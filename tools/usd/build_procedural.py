"""Procedural warehouse assets -> single-asset USD files for the SAS_DT_Demo warehouse kit.

    blender -b -Y --factory-startup --python-exit-code 1 --python tools/usd/build_procedural.py -- \
        --out assets/usd/warehouse [--only SM_AGV SM_PalletRack ...]

Builds the assets Kenney has no fitting model for (AMR, pallet rack, station floor pads,
charger, bollard, fire extinguisher) from bmesh primitives with bevels and flat
UsdPreviewSurface colors. Export settings and manifest writing are shared with
kenney_to_usd.py (same folder). Conventions: meters, Z-up, +X = length/forward axis, origin
at bottom-center on the floor, one root prim per file (/<AssetName>).
"""

import math
import os
import sys

import bmesh
import bpy
from mathutils import Matrix, Vector

sys.dont_write_bytecode = True  # keep tools/usd/ free of __pycache__
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kenney_to_usd as common  # noqa: E402  (shared export / manifest helpers)


# --------------------------------------------------------------------------------------
# materials
# --------------------------------------------------------------------------------------
def _lin(hex_rgb):
    """sRGB hex -> linear RGB tuple (Blender/USD colors are linear)."""
    out = []
    for i in (0, 2, 4):
        c = int(hex_rgb.lstrip("#")[i:i + 2], 16) / 255.0
        out.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    return tuple(out)


def make_mat(name, hex_rgb, rough=0.6, metal=0.0, emit_hex=None, emit_strength=1.0):
    m = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    if m.node_tree is None:
        m.use_nodes = True
    nt = m.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        nt.nodes.clear()
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    color = _lin(hex_rgb)
    bsdf.inputs["Base Color"].default_value = (*color, 1.0)
    bsdf.inputs["Roughness"].default_value = rough
    bsdf.inputs["Metallic"].default_value = metal
    if emit_hex:
        bsdf.inputs["Emission Color"].default_value = (*_lin(emit_hex), 1.0)
        bsdf.inputs["Emission Strength"].default_value = emit_strength
    m.diffuse_color = (*color, 1.0)
    m.use_backface_culling = True  # closed meshes -> USD doubleSided = 0 (no two-sided materials in UE)
    return m


# --------------------------------------------------------------------------------------
# geometry: one bmesh per output object, faces tagged with material slots
#
# Every bevel passes material=-1 so its new faces keep the bevelled part's material (the
# bmesh.ops default 0 would put them in material slot 0).
# Reproducibility: element lists are de-duplicated with dict.fromkeys (insertion order), never
# with a set (BMesh elements hash by memory address, and bevel output depends on the order of
# its geom list), and _canonicalize() removes the run-to-run variation of bevel itself.
# --------------------------------------------------------------------------------------
def _unique(elems):
    return list(dict.fromkeys(elems))


def _faces_of(verts):
    return _unique(f for v in verts for f in v.link_faces)


def _sort_seq(seq, order):
    """Re-order a BMesh element sequence to the first-occurrence order of `order`."""
    rank = {e: i for i, e in enumerate(_unique(order))}
    seq.sort(key=lambda e: rank[e])


def _canonicalize(bm):
    """bmesh.ops.bevel is not reproducible across Blender processes: the faces it returns have
    the same positions and materials, but come in a different element order, can start at a
    different loop, and get different interpolated UVs. Rebuild every face from a canonical
    vertex ring, sort faces / verts / edges by position, and recompute the UVs (box projection,
    1 UV unit = 1 m; the procedural materials are untextured), so re-runs write identical files."""
    rings = []
    for f in bm.faces:
        verts = list(f.verts)
        keys = [tuple(v.co) for v in verts]
        s = min(range(len(keys)), key=lambda i: keys[i:] + keys[:i])  # same winding, canonical start
        rings.append((verts[s:] + verts[:s], f.material_index, f.smooth))
    for f in list(bm.faces):
        bm.faces.remove(f)
    for verts, mat, smooth in rings:
        f = bm.faces.new(verts)
        f.material_index = mat
        f.smooth = smooth
    _sort_seq(bm.faces, sorted(bm.faces, key=lambda f: ([tuple(v.co) for v in f.verts], f.material_index)))
    # verts and edges in order of first use by the sorted faces (unused ones last, by position)
    _sort_seq(bm.verts, [v for f in bm.faces for v in f.verts]
              + sorted((v for v in bm.verts if not v.link_faces), key=lambda v: tuple(v.co)))
    _sort_seq(bm.edges, [e for f in bm.faces for e in f.edges]
              + sorted((e for e in bm.edges if not e.link_faces), key=lambda e: sorted(tuple(v.co) for v in e.verts)))
    bm.normal_update()
    uv = bm.loops.layers.uv.active
    if uv is not None:
        for f in bm.faces:
            n = [abs(c) for c in f.normal]
            a, b = (0, 1) if n[2] >= max(n[0], n[1]) else ((1, 2) if n[0] >= n[1] else (0, 2))
            for loop in f.loops:
                loop[uv].uv = (loop.vert.co[a], loop.vert.co[b])


class MeshBuilder:
    def __init__(self):
        self.bm = bmesh.new()
        self.bm.loops.layers.uv.new("UVMap")
        self.mats = []

    def _tag(self, faces, material):
        if material not in self.mats:
            self.mats.append(material)
        idx = self.mats.index(material)
        for f in faces:
            f.material_index = idx

    def box(self, size, center, material, bevel=0.0, segments=2, round_z=0.0, round_segments=6):
        """Axis-aligned box. round_z rounds the 4 vertical edges (radius), bevel the rest."""
        verts = bmesh.ops.create_cube(self.bm, size=1.0, calc_uvs=True)["verts"]
        bmesh.ops.scale(self.bm, vec=Vector(size), verts=verts)
        bmesh.ops.translate(self.bm, vec=Vector(center), verts=verts)
        self._tag(_faces_of(verts), material)
        if round_z > 0:
            vert_edges = [e for e in _unique(e for v in verts for e in v.link_edges)
                          if abs((e.verts[0].co - e.verts[1].co).normalized().z) > 0.99]
            res = bmesh.ops.bevel(self.bm, geom=vert_edges, offset=round_z, segments=round_segments,
                                  affect="EDGES", profile=0.5, clamp_overlap=True, material=-1)
            verts = _unique([v for f in res["faces"] for v in f.verts] + [v for v in verts if v.is_valid])
        if bevel > 0:
            verts = [v for v in verts if v.is_valid]
            faces = _faces_of(verts)
            top = max(v.co.z for v in verts)
            bot = min(v.co.z for v in verts)
            edges = [e for e in _unique(e for f in faces for e in f.edges)
                     if all(abs(v.co.z - top) < 1e-6 for v in e.verts) or all(abs(v.co.z - bot) < 1e-6 for v in e.verts)
                     or (round_z == 0)]
            bmesh.ops.bevel(self.bm, geom=edges, offset=bevel, segments=segments,
                            affect="EDGES", profile=0.5, clamp_overlap=True, material=-1)

    def beam(self, p0, p1, width, height, material):
        """Rectangular bar from p0 to p1 (section: width horizontal-ish, height up-ish)."""
        p0, p1 = Vector(p0), Vector(p1)
        d = p1 - p0
        rot = d.normalized().to_track_quat("Y", "Z").to_matrix().to_4x4()
        mat = Matrix.Translation((p0 + p1) / 2) @ rot @ Matrix.Diagonal((width, d.length, height, 1.0))
        verts = bmesh.ops.create_cube(self.bm, size=1.0, matrix=mat, calc_uvs=True)["verts"]
        self._tag(_faces_of(verts), material)

    def cylinder(self, radius, depth, center, material, axis="Z", segments=32, radius2=None, cap_bevel=0.0):
        rot = {"Z": Matrix(), "Y": Matrix.Rotation(math.pi / 2, 4, "X"), "X": Matrix.Rotation(math.pi / 2, 4, "Y")}[axis]
        mat = Matrix.Translation(Vector(center)) @ rot
        verts = bmesh.ops.create_cone(self.bm, cap_ends=True, cap_tris=False, segments=segments, radius1=radius,
                                      radius2=radius if radius2 is None else radius2, depth=depth, matrix=mat,
                                      calc_uvs=True)["verts"]
        faces = _faces_of(verts)
        self._tag(faces, material)
        if cap_bevel > 0:
            caps = [f for f in faces if len(f.verts) > 4]
            edges = _unique(e for f in caps for e in f.edges)
            bmesh.ops.bevel(self.bm, geom=edges, offset=cap_bevel, segments=2, affect="EDGES",
                            profile=0.5, clamp_overlap=True, material=-1)

    def text(self, body, size, center, height, material, rot_z=0.0):
        """Extruded label lying on the floor plane (reads along +X when rot_z=0)."""
        curve = bpy.data.curves.new("label", type="FONT")
        curve.body = body
        curve.size = size
        curve.align_x = "CENTER"
        curve.align_y = "CENTER"
        curve.extrude = height / 2
        obj = bpy.data.objects.new("label", curve)
        bpy.context.scene.collection.objects.link(obj)
        dg = bpy.context.evaluated_depsgraph_get()
        me = bpy.data.meshes.new_from_object(obj.evaluated_get(dg))
        bpy.data.objects.remove(obj, do_unlink=True)
        before = set(self.bm.verts)
        self.bm.from_mesh(me)  # appends
        new = [v for v in self.bm.verts if v not in before]
        mat = Matrix.Translation(Vector(center) + Vector((0, 0, height / 2))) @ Matrix.Rotation(math.radians(rot_z), 4, "Z")
        bmesh.ops.transform(self.bm, matrix=mat, verts=new)
        self._tag(_faces_of(new), material)
        bpy.data.meshes.remove(me)

    def finalize(self, name, location=(0.0, 0.0, 0.0), sharp_deg=40.0):
        _canonicalize(self.bm)
        me = bpy.data.meshes.new(name)
        self.bm.normal_update()
        self.bm.to_mesh(me)
        self.bm.free()
        for m in self.mats:
            me.materials.append(m)
        me.shade_smooth()
        me.set_sharp_from_angle(angle=math.radians(sharp_deg))
        obj = bpy.data.objects.new(name, me)
        bpy.context.scene.collection.objects.link(obj)
        obj.location = location
        return obj


# --------------------------------------------------------------------------------------
# assets
# --------------------------------------------------------------------------------------
def build_agv():
    """Low latent-lift AMR, 1.2 L x 0.8 W x 0.30 H. Root /SM_AGV with Mesh children:
    Chassis (body, bumper, status strip, LiDAR, lights, e-stop), LiftPlate (separate so it can
    be raised), Wheel_FL/FR/RL/RR (pivots at wheel centers, spin about local Y)."""
    body = make_mat("M_AGV_Body", "#E3E6EA", rough=0.45)
    bumper = make_mat("M_AGV_Bumper", "#1C1D20", rough=0.8)
    status = make_mat("M_AGV_Status", "#00E0A0", rough=0.3, emit_hex="#00E0A0", emit_strength=4.0)
    light = make_mat("M_AGV_Light", "#FFFFFF", rough=0.2, emit_hex="#FFFFFF", emit_strength=3.0)
    sensor = make_mat("M_AGV_Sensor", "#0B0C0E", rough=0.15)
    estop = make_mat("M_AGV_EStop", "#D0161B", rough=0.4)
    lift = make_mat("M_AGV_LiftPlate", "#3B3F45", rough=0.5, metal=0.6)
    tire = make_mat("M_AGV_Tire", "#151515", rough=0.9)
    hub = make_mat("M_AGV_Hub", "#F2B705", rough=0.5)

    c = MeshBuilder()
    c.box((1.2, 0.8, 0.06), (0, 0, 0.09), bumper, round_z=0.08)                         # bumper band 0.06-0.12
    c.box((1.194, 0.794, 0.15), (0, 0, 0.195), body, round_z=0.077, bevel=0.012)         # body 0.12-0.27
    c.box((1.2, 0.8, 0.014), (0, 0, 0.207), status, round_z=0.08)                        # status strip ring
    for y in (-0.26, 0.26):                                                               # headlights, front = +X
        c.box((0.012, 0.11, 0.022), (0.5935, y, 0.165), light)
    c.cylinder(0.05, 0.008, (0.525, 0.0, 0.274), bumper, segments=32)                    # LiDAR base ring 0.27-0.278
    c.cylinder(0.042, 0.022, (0.525, 0.0, 0.289), sensor, segments=32, cap_bevel=0.004)  # LiDAR puck, top 0.30
    c.cylinder(0.018, 0.012, (-0.54, 0.31, 0.276), estop, segments=20)                   # e-stop, rear-left
    chassis = c.finalize("Chassis")

    lp = MeshBuilder()
    lp.box((0.92, 0.66, 0.03), (-0.05, 0.0, 0.285), lift, round_z=0.05, bevel=0.006)     # plate 0.27-0.30
    lp.cylinder(0.14, 0.06, (-0.05, 0.0, 0.24), lift, segments=32)                       # lift column (hidden when down)
    lift_plate = lp.finalize("LiftPlate")

    parts = [chassis, lift_plate]
    r, w = 0.075, 0.05
    for tag, x, y in (("FL", 0.42, 0.355), ("FR", 0.42, -0.355), ("RL", -0.42, 0.355), ("RR", -0.42, -0.355)):
        s = 1.0 if y > 0 else -1.0
        wb = MeshBuilder()
        wb.cylinder(r, w, (0, 0, 0), tire, axis="Y", segments=32, cap_bevel=0.008)
        wb.cylinder(0.042, 0.006, (0, s * (w / 2 + 0.002), 0), hub, axis="Y", segments=24)
        wb.box((0.02, 0.006, 0.022), (0, s * (w / 2 + 0.002), 0.056), hub)                # off-center mark shows spin
        parts.append(wb.finalize(f"Wheel_{tag}", location=(x, y, r)))
    return parts, ("Chassis center on the floor (0,0,0); front = +X; wheel prims pivot at their axle "
                   "centers (+-0.42, +-0.355, 0.075) and spin about local Y; LiftPlate rests at z 0.27-0.30, "
                   "translate +Z to lift")


def build_pallet_rack():
    """One bay, 2.7 L x 1.1 D x 4.8 H: two blue upright frames, orange beams at 1.6 and 3.2 m."""
    blue = make_mat("M_Rack_Upright", "#1F55A5", rough=0.5, metal=0.2)
    orange = make_mat("M_Rack_Beam", "#F2610D", rough=0.45, metal=0.2)
    steel = make_mat("M_Rack_Steel", "#A7ADB4", rough=0.4, metal=0.8)
    L, D, H = 2.7, 1.1, 4.8
    px, py = 0.09, 0.07
    b = MeshBuilder()
    xs = (-L / 2 + px / 2, L / 2 - px / 2)
    ys = (-D / 2 + py / 2, D / 2 - py / 2)
    span = D - 2 * py
    for x in xs:
        for y in ys:
            b.box((px, py, H), (x, y, H / 2), blue, bevel=0.006, segments=1)
        for z in (0.15, 4.65):
            b.beam((x, -span / 2, z), (x, span / 2, z), 0.035, 0.03, blue)
        zs = [0.15 + 0.75 * i for i in range(7)]
        for i in range(6):
            s = 1 if i % 2 == 0 else -1
            b.beam((x, -s * span / 2, zs[i]), (x, s * span / 2, zs[i + 1]), 0.03, 0.025, blue)
    beam_len = L - 2 * px
    for level in (1.6, 3.2):
        for y in ys:
            b.box((beam_len, 0.05, 0.12), (0, y, level - 0.06), orange, bevel=0.006, segments=1)
        for x in (-0.8, 0.0, 0.8):  # pallet support bars between front and back beams
            b.box((0.04, D - 2 * py - 0.02, 0.03), (x, 0, level - 0.015), steel)
    return [b.finalize("SM_PalletRack")], "bottom-center on floor (0,0,0); bay length along X, aisle faces +-Y"


def build_station(name, base_hex, label):
    pad = make_mat(f"M_{name[3:]}", base_hex, rough=0.7)
    white = make_mat("M_FloorMarking_White", "#F2F2F2", rough=0.6)
    L, W, t = 1.6, 1.4, 0.015
    b = MeshBuilder()
    b.box((L, W, t), (0, 0, t / 2), pad, bevel=0.004, segments=1)
    bw, mz, mh = 0.06, t + 0.0025, 0.005
    b.box((L, bw, mh), (0, W / 2 - bw / 2, mz), white)
    b.box((L, bw, mh), (0, -W / 2 + bw / 2, mz), white)
    b.box((bw, W - 2 * bw, mh), (L / 2 - bw / 2, 0, mz), white)
    b.box((bw, W - 2 * bw, mh), (-L / 2 + bw / 2, 0, mz), white)
    for s in (1, -1):  # chevron pointing +X (AGV approach direction)
        b.beam((0.36, s * 0.26, mz), (0.58, 0.0, mz), 0.07, mh, white)
    b.text(label, 0.3, (-0.18, 0.0, t), mh, white)
    return [b.finalize(name)], "bottom-center on floor (0,0,0); 2 cm thick pad, chevron points +X (approach direction)"


def build_charger():
    """Standing charging station 0.6 W x 0.3 D x 1.0 H; charging contacts face -Y."""
    shell = make_mat("M_Charger_Body", "#D3D7DC", rough=0.45)
    dark = make_mat("M_Charger_Dark", "#25282D", rough=0.6)
    accent = make_mat("M_Charger_Accent", "#F2B705", rough=0.5)
    screen = make_mat("M_Charger_Screen", "#0E1A2B", rough=0.1, emit_hex="#1E5AA0", emit_strength=1.0)
    led = make_mat("M_Charger_Status", "#20E070", rough=0.3, emit_hex="#20E070", emit_strength=4.0)
    copper = make_mat("M_Charger_Contacts", "#C87533", rough=0.3, metal=1.0)
    b = MeshBuilder()
    b.box((0.6, 0.2, 0.06), (0, 0.05, 0.03), dark, round_z=0.04)                          # plinth
    b.box((0.596, 0.196, 0.94), (0, 0.05, 0.53), shell, round_z=0.038, bevel=0.015)      # cabinet to z=1.0
    b.box((0.6, 0.2, 0.03), (0, 0.05, 0.9), accent, round_z=0.04)                         # accent band
    b.box((0.34, 0.01, 0.2), (0, -0.052, 0.72), screen)                                   # screen
    b.box((0.1, 0.01, 0.02), (0, -0.052, 0.58), led)                                      # status LED
    b.box((0.36, 0.094, 0.07), (0, -0.097, 0.16), dark, bevel=0.008, segments=1)         # contact arm
    for x in (-0.09, 0.09):
        b.box((0.12, 0.006, 0.04), (x, -0.147, 0.16), copper)                             # contacts, front y=-0.15
    return [b.finalize("SM_Charger")], "bottom-center on floor (0,0,0); width along X, contacts face -Y at z=0.16"


def build_bollard():
    yellow = make_mat("M_Bollard_Yellow", "#F2C200", rough=0.5)
    black = make_mat("M_Bollard_Black", "#1A1A1A", rough=0.6)
    b = MeshBuilder()
    b.box((0.26, 0.26, 0.012), (0, 0, 0.006), black, bevel=0.003, segments=1)
    b.cylinder(0.1, 0.988, (0, 0, 0.012 + 0.494), yellow, segments=32, cap_bevel=0.02)
    for z in (0.62, 0.78):
        b.cylinder(0.1015, 0.06, (0, 0, z), black, segments=32)
    return [b.finalize("SM_Bollard")], "bottom-center on floor (0,0,0)"


def build_fire_extinguisher():
    red = make_mat("M_Extinguisher_Red", "#C8141B", rough=0.35, metal=0.1)
    black = make_mat("M_Extinguisher_Black", "#151515", rough=0.6)
    chrome = make_mat("M_Extinguisher_Chrome", "#C9CCD0", rough=0.2, metal=1.0)
    b = MeshBuilder()
    b.cylinder(0.085, 0.02, (0, 0, 0.01), black, segments=32)                             # foot ring
    b.cylinder(0.08, 0.46, (0, 0, 0.25), red, segments=32, cap_bevel=0.02)               # body 0.02-0.48
    b.cylinder(0.08, 0.06, (0, 0, 0.51), red, radius2=0.03, segments=32)                 # shoulder
    b.cylinder(0.022, 0.05, (0, 0, 0.565), chrome, segments=20)                           # valve
    b.beam((-0.01, 0, 0.6), (0.1, 0, 0.62), 0.03, 0.012, black)                           # handle / lever
    b.beam((0.02, 0, 0.575), (0.09, 0, 0.56), 0.025, 0.012, black)
    b.beam((0.0, -0.03, 0.57), (0.0, -0.095, 0.5), 0.018, 0.018, black)                  # hose
    b.beam((0.0, -0.095, 0.5), (0.0, -0.095, 0.2), 0.018, 0.018, black)
    return [b.finalize("SM_FireExtinguisher")], "bottom-center on floor (0,0,0)"


ASSETS = {
    "SM_AGV": (build_agv, (1.2, 0.8, 0.30),
               "Procedural low latent-lift AMR. Separate Mesh prims: Chassis, LiftPlate, Wheel_FL/FR/RL/RR. "
               "Status strip uses its own material slot M_AGV_Status (emissive teal) for runtime color changes."),
    "SM_PalletRack": (build_pallet_rack, (2.7, 1.1, 4.8),
                      "Procedural single bay: 2 blue upright frames with bracing, orange beams with top at 1.6 and "
                      "3.2 m (no beam at floor level, pallets sit on the floor), galvanized pallet support bars."),
    "SM_Station_Pick": (lambda: build_station("SM_Station_Pick", "#2E9E44", "PICK"), (1.6, 1.4, 0.02),
                        "Procedural green painted floor pad with white border, +X chevron and PICK label."),
    "SM_Station_Drop": (lambda: build_station("SM_Station_Drop", "#1F6FD1", "DROP"), (1.6, 1.4, 0.02),
                        "Procedural blue painted floor pad with white border, +X chevron and DROP label."),
    "SM_Charger": (build_charger, (0.6, 0.3, 1.0),
                   "Procedural standing charging station: cabinet, screen, emissive status LED (M_Charger_Status), "
                   "copper contacts on an arm at AGV bumper height facing -Y."),
    "SM_Bollard": (build_bollard, (0.26, 0.26, 1.0), "Optional extra. Procedural yellow/black safety bollard on a base plate."),
    "SM_FireExtinguisher": (build_fire_extinguisher, (0.2, 0.2, 0.62), "Optional extra. Procedural fire extinguisher."),
}


def _sort_prim_children(path, tmp_path):
    """Write `path` to `tmp_path` with the children of each root prim and of its _materials scope
    sorted by name. Each child is moved out to a temporary root prim and back, which appends it
    (this USD build rejects an in-place NamespaceEdit.Reorder)."""
    from pxr import Sdf
    layer = Sdf.Layer.FindOrOpen(path)
    roots = [p.path for p in layer.rootPrims]
    tmp = Sdf.PrimSpec(layer, "__sort_tmp", Sdf.SpecifierOver).path
    for parent in roots + [r.AppendChild("_materials") for r in roots]:
        spec = layer.GetPrimAtPath(parent)
        if not spec:
            continue
        for child in sorted(c.name for c in spec.nameChildren):
            for a, b in ((parent, tmp), (tmp, parent)):
                edit = Sdf.BatchNamespaceEdit()
                edit.Add(Sdf.NamespaceEdit(a.AppendChild(child), b.AppendChild(child), -1))
                if not layer.Apply(edit):
                    raise RuntimeError(f"could not move {a.AppendChild(child)} in {path}")
    del layer.rootPrims[tmp.name]
    if not layer.Export(tmp_path):
        raise RuntimeError(f"could not write {tmp_path}")


def export_canonical(objs, name, out_path):
    """common.export_usd, then sort sibling prims by name. Blender's exporter orders sibling prims
    by memory address, so SM_AGV's Chassis / LiftPlate / Wheel_* prims (and its materials) change
    order on every run. The sorted layer is written fresh with Export (saving the opened .usdc in
    place would append to the old file) and replaces the export once released (Windows file lock)."""
    common.export_usd(objs, name, out_path)
    tmp_path = out_path[:-len(".usdc")] + ".sorting.usdc"
    try:
        _sort_prim_children(out_path, tmp_path)
        os.replace(tmp_path, out_path)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def main():
    import argparse
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser(prog="build_procedural.py")
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", nargs="*", default=None)
    a = ap.parse_args(argv)
    out_dir = os.path.abspath(a.out)
    entries = []
    for name, (builder, target, notes) in ASSETS.items():
        if a.only and name not in a.only:
            continue
        common.reset_scene()
        objs, pivot = builder()
        export_canonical(objs, name, os.path.join(out_dir, name + ".usdc"))
        entry = common.manifest_entry(name, out_dir, "procedural", pivot, notes, {"target_m": list(target)})
        entries.append(entry)
        print("EXPORTED " + __import__("json").dumps({k: entry[k] for k in ("name", "bbox_m", "materials", "prims")}))
    common.update_manifest(os.path.join(out_dir, "manifest.json"), entries)


if __name__ == "__main__":
    main()
