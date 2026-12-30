# Warehouse layout builder (M2)

`build_layout.py` builds the warehouse into the **currently loaded** level. It spawns about 145 actors, all tagged `TwinLayout`, in outliner folders under `Layout/`:
- a floor slab whose top is at FloorTopZ
- cutaway walls: 6 m on the far sides of CAM_Overview (south/east in the map frame), 1 m kick walls on the near sides
- 2 dock doors and 4 pallet-rack rows (S1, E1-E3) with loads placed by a seeded random fill
- PICK/DROP pads, each pointing along the mean arrival heading from the CSV
- a conveyor and stack light at PICK_1, staged pallets at the drops, the charger docked behind the CHARGING pose, bollards, cones, barricades and extinguishers
- yellow/white zone lines, 6 RectLights and an unbound PostProcessVolume with manual exposure.

Each mesh carries `Seg_<class>` plus CustomDepth/stencil from the class table (0 background ... 5 load).

Every run first destroys the actors tagged `TwinLayout`, so it is idempotent. Station data comes from `Content/Data/Feed/agv_route_01.json` and `agv_run_01.csv`. The only template actor it changes is `Floor`: it is lowered by 2 cm and tagged `TwinFloorTopZ=<z>`, so the next run measures the same FloorTopZ.

The build logs `TWIN_LAYOUT_RESULT=<json>`. The summary includes counts per class, the bbox, and the minimum clearance from the CSV swept footprint and from the route polyline to every obstacle (the run fails if either is under 1.5 m).

- **In the editor** (Nwiro `execute_python`; the line contains no filtered substring), then save the level:
  `import runpy; runpy.run_path(r"D:/_Repos/mini-warehouse-twin/tools/layout/build_layout.py", run_name="__main__")`
- **Headless** (`UnrealEditor-Cmd.exe <uproject> -run=pythonscript -script="<abs script> <args>" -unattended -nullrhi -nosplash`):
  - `make_layout_materials.py`: run once. It creates `/Game/Twin/Materials/Layout/MI_Layout_*` and refuses to run outside a commandlet.
  - `test_layout_headless.py [result.json]`:
    - copies `Lvl_Warehouse.umap` into Saved/ (read-only; the original is never opened)
    - removes FeedDirector/AGV actors and saves the copy as `/Game/Twin/Spikes/Layout/Lvl_LayoutTest`
    - builds twice and checks the two snapshots match, then checks stencils
    - adds the test-only top-down camera (`TwinLayoutTestOnly`)
  - `build_layout.py --map <pkg> [--save]`. It will not save `Lvl_Warehouse` unless you pass `--allow-main-map`, and you should only do that while the editor is closed.
- **Offline**: `python build_layout.py --plan-only` checks the plan and clearance without Unreal.
- **Evidence screenshots**:
  - Run `UnrealEditor.exe <uproject> <map> -game -windowed -ResX=1920 -ResY=1080 -nosplash -nosound -LiveCoding=0 -ExecCmds="py <abs>/capture_game_shots.py <abs spec.json>"` (the spec format is in the script's docstring).
  - Then `python overlay_corridor.py <topdown.png> <result.json> <out.png>` draws the corridor over the top-down shot.

**CONFIG knobs** (top of `build_layout.py`):
- frame: `map_origin_xy_cm`, `map_yaw_deg`, `warehouse_size_m`
- corridor: `clearance_m`, `auto_clear_*`, `dock_gap_m`
- structure: `walls.height_m` per side, `dock_doors`, `extinguishers`
- storage: `racks.rows`, `racks.fill` (seed, probabilities)
- stations and props: `conveyor`, `staging`, `charger.bollards_park_frame_m`, `cones_m`, `barricades`, `markings.lines`
- lighting: `lighting.rect_lights`, plus `sun_intensity_lux` and `skylight_intensity` (`None` leaves the template's values)
- exposure: `post_process.exposure_bias` (-3.0 EV, chosen from a -1 to -5 bracket)
- materials: `materials` (fallback paths)

## Route line

`build_route_line.py` draws the AGV route (GDD R5, "emissive floor line") into the **currently loaded** level, after `build_layout.py` has run.
- **Route:** the polyline comes from `route` in `Content/Data/Feed/agv_route_01.json`. Each distinct leg is drawn once, so the out-and-back charger spur PICK_1 → CHG_1 → PICK_1 becomes one strip (7 strips from the 9-point route, 55.19 m in total).
- **Geometry:** each leg is a flat engine Plane strip. Every vertex gets a thin round joint disc, so the corners look continuous.
- **Placement:** MapOrigin and MapYaw (F1) are read from the level's `FeedDirector`; `build_layout.py` CONFIG is the fallback. FloorTopZ comes from the template Floor's `TwinFloorTopZ=` tag.
- **Actor settings:** no collision, no shadow, render custom depth OFF and no `Seg_` tag, so the mask keeps reading floor (class 1) under the line. The only tag is `TwinRoute`; outliner folder `Layout/Route`; one undo transaction.
- **Idempotent:** every run first destroys the actors tagged `TwinRoute`.
- **Material:** `/Game/Twin/Materials/MI_RouteLine`, a child of `M_AgvStatus` (magenta `StatusColor`, `EmissiveStrength`). Tune the look there, not in the script.
- **Result log:** `TWIN_ROUTE_RESULT=<json>` gives the segment count, `total_length_m`, and `max_vertex_deviation_cm`. The deviation is measured from the spawned strip ends and joint centres against F1; the run reports `ok:false` above 5 cm.
- **In the editor** (Nwiro `execute_python`), then save the level:
  `import runpy; runpy.run_path(r"D:/_Repos/mini-warehouse-twin/tools/layout/build_route_line.py", run_name="__main__")`
- **Offline:** `python build_route_line.py --plan-only` prints the legs and lengths without Unreal.
- **CONFIG knobs:** `strip_width_cm` (8), `z_offset_cm` (0.3 above FloorTopZ; the zone lines are at 0.5), `joint_diameter_cm`, `joint_height_cm`, `dedupe_tol_m`, `materials` (fallback list), plus the director/tag names.
