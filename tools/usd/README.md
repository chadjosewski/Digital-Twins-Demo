# Warehouse USD asset kit (headless Blender)

Builds the warehouse props for the digital-twin demo as one `.usdc` per asset in
`assets/usd/warehouse/`, plus a `manifest.json` listing each asset's source, measured bbox,
pivot and materials. Run the steps in order.

- `kenney_to_usd.py`: downloads are extracted with it (`extract`), then Kenney CC0 models (GLB) are normalized and exported (`convert`).
- `build_procedural.py`: builds the parts Kenney has no model for (AMR, rack, station pads, charger, bollard, extinguisher). It reuses the export and manifest helpers from `kenney_to_usd.py`.

Both scripts upsert their entries into `manifest.json`, so you can re-run either one alone.

## Commands (PowerShell)

```powershell
$Blender = "C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"   # tested: 5.2.2 LTS
$Py      = "C:\Python314\python.exe"
$Repo    = "D:\_Repos\mini-warehouse-twin"   # your clone of github.com/chadjosewski/mini-warehouse-twin
$Kenney  = "$env:TEMP\kenney"        # any work folder OUTSIDE the repo

# 1+2. Download each kit zip into its own new folder, then extract it into a new folder
#      (isolated Python; refuses absolute/.. paths and non-empty destinations)
$kits = @{
  "factory-kit"     = "https://kenney.nl/media/pages/assets/factory-kit/edaac9d4f6-1777639602/kenney_factory-kit_3.0.zip"
  "retro-urban-kit" = "https://kenney.nl/media/pages/assets/retro-urban-kit/8314d4db22-1738147509/kenney_retro-urban-kit.zip"
}
foreach ($k in $kits.Keys) {
  New-Item -ItemType Directory -Force "$Kenney\downloads\$k" | Out-Null
  curl.exe -sSL --fail -A "Mozilla/5.0" -o "$Kenney\downloads\$k\$k.zip" $kits[$k]
  & $Py -I "$Repo\tools\usd\kenney_to_usd.py" extract "$Kenney\downloads\$k\$k.zip" "$Kenney\extracted\$k"
}

# 3. Kenney models -> USD (SM_Pallet, SM_Box_*, SM_Conveyor_Straight, SM_DockDoor, SM_PalletLoad, extras)
& $Blender -b -Y --factory-startup --python-exit-code 1 --python "$Repo\tools\usd\kenney_to_usd.py" -- `
  convert --kenney-root "$Kenney\extracted" --out "$Repo\assets\usd\warehouse" --work "$Kenney\work_textures"

# 4. Procedural assets -> USD (SM_AGV, SM_PalletRack, SM_Station_*, SM_Charger, extras)
& $Blender -b -Y --factory-startup --python-exit-code 1 --python "$Repo\tools\usd\build_procedural.py" -- `
  --out "$Repo\assets\usd\warehouse"
```

Pass `--only SM_Pallet SM_DockDoor` to either Blender step to rebuild a subset. To print
the objects, bbox and materials of a model before adding it to `KENNEY_ASSETS`, run
`... --python kenney_to_usd.py -- inspect <file.glb> [...]`.

If Kenney updates a kit, its zip URL (which contains a hash) changes. Take the new link
from the kit page (`https://kenney.nl/assets/factory-kit`, `.../retro-urban-kit`), behind
"Continue without donating".

## Safety rules

- Every Blender run uses `-b -Y` (no auto-run scripts) and `--factory-startup`.
- Only `.glb/.gltf/.fbx/.obj` files are imported. `.blend` files from downloads are never opened.
- Downloaded data is only read: no script from a kit is ever executed.

## Export settings

These are the real parameter names of `bpy.ops.wm.usd_export` in Blender 5.2.2, set in
`USD_EXPORT_SETTINGS`:

| Setting | Value |
|---|---|
| `convert_orientation` | `False`: native Z-up, `upAxis = "Z"` |
| `convert_scene_units`, `meters_per_unit` | `METERS`, `1.0`: `metersPerUnit = 1` |
| `generate_preview_surface`, `generate_materialx_network` | `True`, `False` |
| `export_textures_mode`, `overwrite_textures`, `relative_paths` | `NEW`, `True`, `True`: `./textures/*.png` |
| `export_lights`, `export_cameras`, `convert_world_material` | `False` |
| `evaluation_mode` | `RENDER`: modifiers applied |
| `selected_objects_only` | `True` |
| `root_prim_path` | `/<AssetName>`: one root Xform per file, which is also `defaultPrim` |
| `merge_parent_xform` | `True`: `/<AssetName>/<Object>` is the Mesh prim itself |
| `author_blender_name`, `export_custom_properties`, `allow_unicode` | `False` |

## Conventions

- Meters, Z-up, and +X is the length/forward axis.
- The pivot is bottom-center on the floor.
- `SM_AGV` has its pivot at the chassis center on the floor, faces +X, and has these child Mesh prims:
  - `Chassis`. Its status strip is the separate material slot `M_AGV_Status`, which is emissive.
  - `LiftPlate`. Raise it in +Z.
  - `Wheel_FL`, `Wheel_FR`, `Wheel_RL` and `Wheel_RR`. Each has its pivot at the axle center and spins about local Y.
- `build_procedural.py` is byte-reproducible: re-running it writes identical `.usdc` files. Bevel faces keep the material of the part they bevel, sibling prims are sorted by name, and procedural UVs are a box projection in meters (1 UV unit = 1 m; the procedural materials have no textures).
- Kenney kits all ship a `colormap.png`. The converter copies each texture under a unique, kit-qualified name (`T_Kenney_<Kit>_<Name>.png`) so the shared `textures/` folder never collides.
- Some Retro Urban materials are unlit (`KHR_materials_unlit`). The converter rebuilds them as Principled BSDF so they export as `UsdPreviewSurface`.
- The glTF importer chains an identity Mapping node and a `UV Map('UVMap')` node in front of each texture. The converter unlinks that chain. Otherwise the material would read the primvar `UVMap`, while `rename_uvmaps` exports the mesh UVs as `st`.
- Blender's own USD importer drops the root Xform when it re-imports a file. This only affects QA in Blender. Unreal keeps `/<AssetName>`.
