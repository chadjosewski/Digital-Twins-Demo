# Mini Warehouse Twin — SDD/GDD

> **Status**: Draft
> **Author**: Chad Josewski + Claude Code
> **Last Updated**: 2026-10-14
> **Last Verified**: 2026-10-14 (engine claims checked against installed UE 5.8.3 source)
> **Implements Pillar**: Data-driven digital twin, built fast with an agentic workflow
> **Workflow tier**: minimal (voluntary GDD; sections follow the standard-tier set). Companion brief: `design/game-brief.md`
> **Engine**: Unreal Engine 5.8.3 (5.8.3-58210709) · Blueprint + minimal C++ module

## Summary

A small Unreal warehouse where one AGV drives a route reconstructed from a
streaming telemetry feed (a CSV replayed over local MQTT, with an in-engine CSV
fallback). A HUD shows live throughput and mission KPIs, and a toggle captures
short bursts of RGB frames with segmentation masks and per-frame labels. The
deliverable is a 60-second shareable video. It is a learning exercise that echoes
SAS's Georgia-Pacific AGV digital-twin demo, built in 2-3 days.

> **Quick reference** — Layer: `Feature` · Priority: `MVP` · Key deps: `MQTT plugin, Movie Render Pipeline, Custom Depth-Stencil, Mosquitto (Docker), Python 3.14`

## Overview

The user starts a Mosquitto broker and a Python replayer, then presses Play. The
replayer streams AGV telemetry (pose, state, pick/drop events) from a generated
CSV at 10 Hz. Unreal receives it through a thin C++ feed subsystem, converts it to
world space, and moves the AGV along its route. Delivery events drive a throughput
counter on the HUD. Pressing **C** captures a 10-second burst of labeled synthetic
frames to disk. For the video, the same CSV is replayed inside the engine, clocked by
a Level Sequence, so Movie Render Graph renders a deterministic 60-second MP4 with
the HUD composited in.

**Reference story (what this echoes).** At SAS Innovate 2025, SAS, Epic and
Georgia-Pacific showed a UE digital twin of GP's Savannah River Mill. RealityScan
captured the plant, a UE-to-SAS Viya plug-in connected the twin to analytics, and
optimization reduced the AGV fleet. The headline on stage was "improve the mean
mission time by eight percent... decrease the fleet size by three AGVs". A second
segment showed automatically labeled synthetic frames for computer vision. Our demo
mirrors that at mini scale: streaming data feed, live mission KPIs, auto-labeled
synthetic frames.

## Player Fantasy

The viewer is an operations or analytics person, not a player. In 60 seconds
they should think: "That AGV is moving because of data, the numbers on screen
are computed from that data, and one button turns the twin into a labeled
training-data generator." It should look like a clean, credible ops tool:
photoreal-ish warehouse, calm camera moves, a minimal KPI overlay, and a visible
LIVE/REPLAY feed chip.

## Detailed Design

### Core Rules

**R1. System architecture**

```
 Content/Data/Feed/agv_run_01.csv ──► tools/feed/replayer.py ──MQTT 3.1.1 QoS0──► Mosquitto (Docker, 127.0.0.1:1883)
          │                                                                          │
          │ (CsvLive / CsvSequencer modes)                                           ▼
          └──────────────► UTwinCsvLibrary::ParseFeedCsv ◄──┐      UTwinFeedSubsystem (C++, game thread)
                                                            │      MQTT recv thread ─► TQueue(Mpsc) ─► Tick drain
                                                            ▼                 │ OnSample / OnEvent / OnFeedStatus
                                                    BP_FeedDirector (level actor) ◄──┘
                                    ┌──────────────────────┼───────────────────────┬──────────────────────┐
                                    ▼                      ▼                       ▼                      ▼
                                 BP_AGV            KPI (throughput etc.)      WBP_TwinHUD        BP_SynthCaptureRig
                              (pose, state)         in BP_FeedDirector       (AddToViewport)     (SceneCapture x2 → PNG/JSON)
```

- **C++ (minimal, per decision):** MQTT marshaling and CSV parsing only, plus a
  one-line string-to-file helper for label JSON if no stock Blueprint node exists.
  Everything else is Blueprint: interpolation, frame conversion, KPIs, HUD,
  capture and labels.
- **One feed contract:** both sources emit the same `FAgvSample` and `FAgvEvent`
  structs, so Blueprint logic is source-agnostic.
- **The level-placed `BP_FeedDirector` owns startup.** It spawns the HUD, selects
  the feed mode and holds the KPIs. It must not live in the GameMode, because Movie
  Render Graph replaces the game mode during renders.

**R2. Warehouse scene (fastest path)**

1. Use an existing warehouse/industrial pack from the user's Fab library and drag
   it into a new level `Lvl_Warehouse`. If nothing suitable is there, use the
   Kenney Conveyor/Factory kits.
2. **USD box:** take one hero asset (the AGV, or a rack plus pallet set) through
   Blender and export it to `.usd`. Enable the **USD Importer** plugin and bring it
   in with File > Import into Level. Spend at most 30 min on this, then fall back to
   FBX. The spec says "if you can".
3. Target footprint is about 30 m x 20 m, with 2-4 rack rows, a pick station, two
   drop stations and a charger. Plan the AGV loop for a delivery about every 45 s.
4. Lighting: Lumen with no baked lighting, a SkyLight plus a few RectLights, and
   **fixed manual exposure**, so captured frames are consistent.
5. AGV: any AMR/forklift-like mesh, wrapped in `BP_AGV`. Pivot at the chassis
   center on the floor, forward = +X, with an emissive status strip.

**R3. Data feed**

- **Generator** `tools/feed/generate_feed.py` (Python stdlib, seed 42):
  - Simulates a figure-eight loop PICK_1 → DROP_A → PICK_1 → DROP_B → PICK_1, at 10 Hz for 900 s (9001 rows, t 0.0–900.0).
  - Stations (map metres, from `agv_route_01.json`; the level reads them from there): PICK_1 (6, 10), DROP_A (17.3, 13.3), DROP_B (17.3, 6.7), CHG_1 (3, 3).
  - Kinematics: cruise 1.2 m/s, accel 0.5 m/s², corners 0.5 m/s. Dwell: pick 10 s, drop 8 s.
  - Includes one staged 15 s BLOCKED fault, FAULT t=300.0–314.9 s (an e-stop from cruise, position held), and a 60 s charge, CHARGING t=420.0–479.9 s (charger trip 383.1–491.1 s).
  - Seed 42 output: 16 LOAD_DROPPED, 17 MISSION_START, 17 LOAD_PICKED; mean drop-to-drop cycle 48.5 s. The 540–600 s video window is normal operation with one LOAD_DROPPED at t=570.8 s.
  - Outputs `Content/Data/Feed/agv_run_01.csv` and `agv_route_01.json` (station positions and the polyline).
  - `route` is a closed polyline (first point == last) of 9 points: [PICK_1, DROP_A, W_A, PICK_1, DROP_B, W_B, PICK_1, CHG_1, PICK_1]. It ends with an out-and-back charger spur, so consumers must not treat it as a smooth closed spline.
  - `Content/Data/Feed/*` is excluded from editor auto-import (`AutoReimportDirectorySettings` in `Config/DefaultEditorPerProjectUserSettings.ini`); it is read raw by `UTwinCsvLibrary`.
- **CSV columns** (meters, radians, seconds, map frame right-handed, Z-up, theta
  counter-clockwise from +x):
  `seq,t,x,y,theta,speed,state,event,load_id,mission_id` (ASCII, LF, no BOM; `seq` starts at 1)
  - `state` ∈ {IDLE, MOVING, LOADING, UNLOADING, CHARGING, FAULT}
  - `event` ∈ {"", MISSION_START, LOAD_PICKED, LOAD_DROPPED}
- **Broker** `tools/feed/docker-compose.yml`:
  - Image `eclipse-mosquitto:2`, with a mosquitto.conf containing `listener 1883` + `allow_anonymous true`.
  - Port mapped as `127.0.0.1:1883:1883`.
  - **Start the broker before PIE**: the UE client does not auto-reconnect.
- **Replayer** `tools/feed/replayer.py`:
  - `paho-mqtt==2.1.0` with `CallbackAPIVersion.VERSION2`.
  - Schedules rows on `time.monotonic()` as `t0 + (t - t_start)/speed`.
  - CLI: `--csv --host 127.0.0.1 --port 1883 --topic --speed 1.0 --start-at 0 [--end-at N | --loop] --qos 0 --max-messages`.
- **Topic and payload:** one topic `twin/agv/AGV-01/telemetry`, QoS 0, flat ASCII
  JSON, one message per CSV row:
  `{"seq":1234,"t":123.4,"x":4.2,"y":10.0,"theta":1.57,"speed":1.2,"state":"MOVING","event":"","load_id":"","mission_id":"M-007"}`.
  - `seq` is required: the plugin dispatches messages on task-graph threads, so
    order is not guaranteed.

**R4. C++ feed module** (`Source/SAS_DT_Demo/Feed/`)

- **`UTwinFeedSubsystem : UTickableWorldSubsystem`**
  - `Connect(Url="127.0.0.1", Port=1883, Topic)`: uses `IMQTTCoreModule::Get().GetOrCreateClient(FMQTTURL(...), true)`, binds `OnMessage()` *before* `Connect()`, and subscribes at **QoS 0**.
  - The receive thread only copies the payload string into a `TQueue<FString, EQueueMode::Mpsc>`.
  - `Tick` (game thread) drains the queue, parses each payload with `FJsonObjectConverter` into `FAgvSample`, drops `seq <= LastSeq`, and broadcasts.
  - Delegates: `OnSample(FAgvSample)`, `OnEvent(FAgvEvent)`, `OnFeedStatusChanged(ETwinFeedStatus {Disconnected, Connecting, Live, Stale})`.
  - Watchdog: no message for 2 s → Stale. After 5 s, recreate the client with `bForceNew=true`.
- **`UTwinCsvLibrary : UBlueprintFunctionLibrary`**
  - `ParseFeedCsv(const FString& Text, TArray<FAgvSample>& Out) -> bool`: pure; takes text, not a path, so tests need no file I/O.
  - `LoadFeedCsv(FilePath, Out)`: reads the file and calls `ParseFeedCsv`.
  - `SaveStringToFile(FilePath, Text)`: UTF-8 writer for label JSON (added in M3; resolves project-relative paths).
- **Dev console commands:** `Twin.Feed.Connect [host] [port] [topic]` and `Twin.Feed.Stats` (also usable headless with `-ExecCmds`).
- **Never** use the plugin's Blueprint MQTT nodes:
  - `SetOnMessageHandler` fires off the game thread.
  - `SubscribeMany` and `GetPayloadJson` are broken.
  - The Connect/Subscribe delegates dangle.
- Fix the `GameName=SAS_DT_Demo_2` redirect in `DefaultEngine.ini` when creating the module.

**R5. AGV motion (Blueprint)**

- **Frame conversion** (`BPFL_TwinMath::MapToWorld`): see Formulas F1.
- **Feed time:** all motion and KPIs run in feed time `t`, never wall-clock:
  - **Mqtt:** render time `t_r = newest_t - 0.2 s`. Linear interpolation between the two samples bracketing `t_r`. Extrapolate up to 0.3 s, then hold and show STALE.
  - **CsvLive:** `t_r = start_t + (GameTime - BeginTime) * speed`.
  - **CsvSequencer:** `t_r = start_t + ReplayTimeSeconds`, a float on `BP_FeedDirector` exposed to cinematics and keyed linearly in the Level Sequence.
- Yaw interpolates along the shortest arc (`FindDeltaAngleDegrees`). Snap if the jump is over 1 m. Never interpolate across gaps over 1 s.
- Route: `BP_RouteSpline` built from `route.json`, drawn as an emissive floor line.
  Station markers glow while the AGV services them. Exclude both from segmentation.

**R6. KPIs and HUD**

- **KPIs** are computed in `BP_FeedDirector` from `LOAD_DROPPED` events, deduped by
  `load_id` (Formulas F2-F3):
  - **Throughput (missions/h, 10-min rolling)**
  - **Missions completed**
  - **Mean mission time (s)**: GP's headline metric
  - **Utilization %**: time not IDLE or CHARGING over elapsed time
- **WBP_TwinHUD:**
  - Top-left: title plus a feed chip: `LIVE · MQTT` (green), `REPLAY · CSV` (blue), `STALE` (amber).
  - Top-right: KPI panel. Throughput is the large figure, with Missions completed (pulses on increment), Mean mission time and Utilization below it.
  - Bottom-left: AGV state as text and color, plus a SIM clock (feed time).
  - Bottom-right: capture indicator: `● REC 23/50` while a burst runs.
  - Anchored, DPI-scaled, refreshed at 4 Hz (or on the event that changes a value).
- Spawned by `BP_FeedDirector` with AddToViewport, so it also appears in Movie Render Graph renders via the UI Renderer node.

**R7. Synthetic frame capture (Blueprint, per decision)**

- **Project setting:** `r.CustomDepth=3` (Enabled with Stencil) under `[/Script/Engine.RendererSettings]`. It currently defaults to 1, which writes no stencil.
- **Stencil classes** (render custom depth on, value per class):

  | Value | Class | Mask color (sRGB 8-bit) |
  |---|---|---|
  | 0 | background | 0,0,0 |
  | 1 | floor | 128,64,128 |
  | 2 | wall | 70,70,70 |
  | 3 | rack | 250,170,30 |
  | 4 | pallet | 152,251,152 |
  | 5 | load/box | 220,20,60 |
  | 6 | AGV | 0,0,255 |

  The stencil value is set from an actor tag at BeginPlay.
- **`BP_SynthCaptureRig`** is a fixed corner/overhead camera holding two SceneCaptureComponent2D at the same transform and FOV:
  - **SC_RGB:** FinalColorLDR, RT 1280x720 RGBA8, **bAlwaysPersistRenderingState=true** (without it, Lumen GI disappears), TemporalAA show flag off.
  - **SC_Mask:** FinalColorLDR, RT 1280x720 RGBA8, **bAlwaysPersistRenderingState=true**. Blendable `M_PP_SegSemantic` at weight 1. Show flags off: AntiAliasing, TemporalAA, MotionBlur, Bloom, EyeAdaptation, LocalExposure, DepthOfField, ScreenPercentage.
    The persisted state is **required**: without a `View.State` every post-process material is silently skipped (`UMaterialInterface::OverrideBlendableSettings`, `Material.cpp:2091`). Verified in the M1 spike: with it, the mask is byte-exact (3 palette colors, 0 off-palette pixels); without it, the capture is the plain lit scene.
- **`M_PP_SegSemantic`:** Post Process domain, Blendable Location **Replacing the Tonemapper**. Reads SceneTexture:CustomStencil and outputs the palette color (a lookup by value).
- **Toggle:** key **C** or a HUD button starts a burst: 5 Hz for 10 s (50 frames).
  - Each tick calls `CaptureScene()` on both components back to back, then
    `UImageWriteBlueprintLibrary::ExportToDisk` with Format=PNG and bAsync=true for each.
    The default format is EXR, so set PNG explicitly.
  - Never use `ExportRenderTarget` for bursts: it is synchronous and stalls.
- **Output:** `Saved/SyntheticData/<session>/`:
  - `rgb/frame_000123.png`, `mask/frame_000123.png`
  - `labels/frame_000123.json`: feed t, AGV pose/state, camera transform, intrinsics (F4), class palette. Built in Blueprint, written by `SaveStringToFile`.
  - `dataset.json`: class map, rig config.
- **Stretch:** instance IDs, COCO export (Python, numpy + Pillow), 2D bounding boxes, a Movie Render Graph offline mask pass via `AdditionalPostProcessMaterials`.

**R8. 60-second video**

- **Primary: Movie Render Graph (MRG).**
  - Enable the **Movie Render Pipeline** plugin.
  - Master Level Sequence `LS_TwinDemo_60s`: 1800 frames at 30 fps, `BP_FeedDirector` in CsvSequencer mode, `ReplayTimeSeconds` keyed 0 → 60.
  - Start offset `start_t ≈ 540 s`, so the 10-min throughput window is warm. The 540–600 s window is normal operation (fault at 300 s and charge at 420 s fall outside it; start earlier to show them).
  - Graph `MRG_TwinDemo`: Output 1920x1080 @ 30 fps, warm-up frames. Render layer: Deferred Renderer + **UI Renderer** (composites the HUD) + **MP4 Encoder** (H.264, Quality mode CRF 18, audio off).
  - **No Global Game Overrides node**, or point it at our GameMode; otherwise the HUD and player are hidden.
  - Render only through the queue, using Render (Local) or New Process. Scripting `UMovieGraphPipeline` directly crashes in 5.8.3 (null PlayerController, `MovieGraphCoreTimeStep.cpp:785`).
- **Fallback:** OBS (installed): record a 1920x1080 Standalone run with live MQTT, NVENC H.264, CQP 18-20, 60 fps.
- **Shot list:**

  | Time | Shot | On-screen beat |
  |---|---|---|
  | 0-8 s | Establishing crane | Title: "Mini Warehouse Twin — UE 5.8" |
  | 8-20 s | AGV follow | Feed chip, streaming data |
  | 20-32 s | HUD-forward ops view | Throughput, missions, mean mission time |
  | 32-45 s | Capture rig view | REC indicator; RGB/mask split via a PostProcessVolume blend or a picture-in-picture |
  | 45-55 s | Pull-back, optional making-of insert | "Built in days with Claude Code + Nwiro MCP" |
  | 55-60 s | End card | "Simulate. Understand. Decide." |

- **Deliverable:** `deliverables/video/MiniWarehouseTwin_60s_1080p30.mp4` (add
  `deliverables/` to `.gitignore`), plus a PNG thumbnail.

**R9. Agentic build workflow (the "story")**

- Claude Code drives the editor primarily through **Nwiro MCP** (Nwiro Integration Kit, port 5353): Blueprints, widgets, splines, sequences, materials, actors, PIE, `execute_python`, screenshots.
- **Epic's Unreal MCP** (Experimental plugin, port 8000; `list_toolsets` / `describe_toolset` / `call_tool`) is the fallback, used mainly for AutomationTestToolset runs, plugin and config queries.
- **Blender MCP** handles any asset fix-ups and the USD export.
- Commit and tag per milestone (M0-M6). Keep `production/build-log.md` with wall-clock vs hands-on time per milestone.
- The headline metric is **"empty template → moving AGV"**.

### States and Transitions

**AGV state** (mirrored from the feed's `state` column, not decided locally):

| State | Entry Condition | Exit Condition | Behavior |
|-------|----------------|----------------|----------|
| Idle | state=IDLE | any other state | Grey strip; no motion |
| Moving | state=MOVING | arrival (LOADING/UNLOADING), FAULT | Blue strip; interpolated motion; trail |
| Loading | state=LOADING | MOVING | Amber; pick station highlighted; load mesh attached on LOAD_PICKED |
| Unloading | state=UNLOADING | MOVING | Green; drop station highlighted; load detached on LOAD_DROPPED |
| Charging | state=CHARGING | MOVING/IDLE | Cyan; charger highlighted; excluded from utilization |
| Fault | state=FAULT | any non-fault state | Red blinking + "BLOCKED" label on HUD |

**Feed status:** Disconnected → Connecting → Live. Live → Stale when there has been no
message for 2 s. Stale → Live on the next message, or reconnect after 5 s.
CsvLive and CsvSequencer modes always report Replay.

**Capture:** Off → Bursting (on C) → Off (after 50 frames or on C again).

### Interactions with Other Systems

| From → To | Data | Owner |
|---|---|---|
| Feed subsystem → BP_FeedDirector | `FAgvSample`, `FAgvEvent`, feed status (game thread) | C++ |
| CSV library → BP_FeedDirector | `TArray<FAgvSample>` (whole run) | C++ |
| BP_FeedDirector → BP_AGV | world transform + state at `t_r` | BP |
| BP_FeedDirector → WBP_TwinHUD | KPIs, feed status, SIM clock | BP |
| BP_FeedDirector → BP_SynthCaptureRig | feed t, AGV pose/state for labels | BP |
| Level Sequence → BP_FeedDirector | `ReplayTimeSeconds` (CsvSequencer mode) | Sequencer |

## Formulas

### F1. Map → world transform

```
a = x_m ;  b = -y_m                          (mirror Y: right-handed → UE left-handed)
X = Ox + 100 * (a*cos(ψ) - b*sin(ψ))
Y = Oy + 100 * (a*sin(ψ) + b*cos(ψ))
Z = Oz
Yaw = Unwind(ψ - θ * 180/π)
```

| Variable | Type | Range | Source | Description |
|---|---|---|---|---|
| x_m, y_m | float (m) | 0-30, 0-20 | feed | AGV position in map frame |
| θ | float (rad) | -π..π | feed | heading, counter-clockwise from +x |
| Ox, Oy, Oz | float (cm) | any | BP_FeedDirector (MapOrigin) | world position of the map origin |
| ψ | float (deg) | -180..180 | BP_FeedDirector (MapYaw) | map rotation in the world |

**Worked check:** ψ=0, θ=+π/2, AGV at (0,1) m → world (0, -100) cm, Yaw=-90°.
The UE forward vector at yaw -90° is (0,-1), which points at the motion. ✔ (UE yaw is
clockwise when viewed from above, per `Rotator.h`.)

### F2. Rolling throughput

```
TP(t) = 3600 * N(t-W, t] / min(W, t - t0)      shown as "--" until t - t0 ≥ E_min
```

| Variable | Type | Range | Source | Description |
|---|---|---|---|---|
| N(a,b] | int | 0-50 | LOAD_DROPPED events, deduped by load_id | deliveries in window |
| W | float (s) | 300-900 (600) | tuning | window length |
| t0 | float (s) | — | first sample t | feed start |
| E_min | float (s) | 60-180 (120) | tuning | warm-up before showing a value |

**Expected range:** about 60-80 missions/h with a 45 s cycle. **Example:**
14 drops in the last 600 s → 3600·14/600 = **84 missions/h**.

### F3. Mean mission time and utilization

```
MMT = (1/n) Σ (t_drop,i - t_start,i)            over completed missions (MISSION_START → LOAD_DROPPED, same mission_id)
U   = T_active / (t - t0) * 100                 T_active = time in Moving, Loading, Unloading
```

**Example:** missions of 44, 47 and 45 s give MMT = 45.3 s.

### F4. Camera intrinsics (labels)

```
fx = fy = (W/2) / tan(HFOV/2) ;  cx = W/2 ;  cy = H/2
```
SceneCapture `FOVAngle` is the **horizontal** FOV. At 1280x720 and 90° this gives fx = 640.

## Edge Cases

| Scenario | Expected Behavior | Rationale |
|---|---|---|
| Broker not running at PIE start | Status Connecting → Disconnected after 5 s (HUD chip red). The pending client keeps retrying its socket; a refused/failed client is recreated every 5 s (never while a connect is pending) | Recreating pending clients orphans plugin threads (C++ review CL-1) |
| Messages arrive out of order or duplicated | Drop the pose if `seq <= LastSeq`; a late sample's event still fires `OnEvent` (handlers dedupe `LOAD_DROPPED` by `load_id`) | Plugin dispatches each message on its own task |
| No message for 2 s | Hold the last pose, chip STALE; after 5 s recreate the client | Clear signal; no frozen-but-"live" HUD |
| Gap > 1 s between samples | Snap at the next sample, no interpolation | Avoid sliding through walls |
| Jump > 1 m between samples | Snap | Teleport or loop restart |
| Feed time goes backwards > 2 s (replayer `--loop`) | Confirmed by two consecutive samples (`FSequenceGate`), then `OnFeedRestarted`: flush the buffer, reset KPIs and trail | Prevent negative windows and double counts |
| Duplicate LOAD_DROPPED for the same load_id | Count once | QoS or replay duplicates |
| Fewer than E_min seconds of feed | Throughput shows "--", counter shows 0 | Avoid nonsense per-hour values |
| Zero deliveries in the window | Throughput shows 0 | Truthful |
| Malformed CSV row | Skip the row, log a warning with the line number, count skipped rows | One bad row must not kill the run |
| Malformed JSON payload | Drop it, increment a parse-error counter (visible in stat or log) | Same |
| Capture toggled again during a burst | Stop the burst; keep frames written so far | Predictable |
| Saved/SyntheticData not writable | Log an error, HUD shows "CAPTURE FAILED", burst ends | Fail loudly |
| MRG render with live MQTT mode | Not allowed: the director forces CsvSequencer when a sequence drives `ReplayTimeSeconds` | Fixed-timestep renders need deterministic time |
| HUD missing in render | Use the level-placed director (not the GameMode) and no Global Game Overrides | MRG swaps the game mode |

## Dependencies

| System | Direction | Nature of Dependency |
|---|---|---|
| UE MQTT plugin (Experimental, enabled) | This depends on it | Client transport for the live feed |
| Mosquitto 2 in Docker | This depends on it | Broker for live mode |
| Python 3.14 + paho-mqtt 2.1.0 | This depends on it | Generator and replayer |
| Movie Render Pipeline plugin (**must enable**) | This depends on it | 60 s video, MP4, UI Renderer |
| USD Importer plugin (**must enable**, optional) | This depends on it | USD hero asset |
| Custom Depth-Stencil (`r.CustomDepth=3`) | This depends on it | Segmentation masks |
| Fab/Kenney assets | This depends on it | Scene content |
| Nwiro MCP (primary) / Unreal MCP (fallback) / Blender MCP | Build process depends on it | Agentic workflow |
| Video and capture deliverables | Depend on this | Use HUD, feed and rig outputs |

## Tuning Knobs

All knobs are editable on `BP_FeedDirector`, `BP_SynthCaptureRig` or `Config/DefaultGame.ini`; none are hardcoded.

| Parameter | Current Value | Safe Range | Effect of Increase | Effect of Decrease |
|---|---|---|---|---|
| FeedMode | Mqtt | Mqtt/CsvLive/CsvSequencer | — | — |
| BrokerHost / Port / Topic | 127.0.0.1 / 1883 / twin/agv/AGV-01/telemetry | — | — | — |
| InterpDelay | 0.2 s | 0.1-0.5 | smoother, more lag | jerkier on jitter |
| MaxExtrapolation | 0.3 s | 0-0.5 | hides gaps longer | holds sooner |
| SnapDistance | 100 cm | 50-300 | fewer snaps, possible sliding | more snaps |
| StaleTimeout / ReconnectTimeout | 2 s / 5 s | 1-5 / 3-15 | slower failure signal | flappier |
| ReplaySpeed (CsvLive, replayer) | 1.0 | 0.5-8 | faster story, AGV visibly zooms | slower |
| ReplayStartT | 540 s | 0-840 | warmer KPI window | cold "--" at start |
| ThroughputWindow W | 600 s | 300-900 | steadier, slower to react | noisier |
| ThroughputMinElapsed E_min | 120 s | 60-180 | longer "--" | early noisy values |
| CaptureRate | 5 Hz | 1-10 | more frames, more hitching | fewer frames |
| CaptureFrames | 50 | 10-200 | bigger dataset | shorter burst |
| CaptureResolution | 1280x720 | 640x360-1920x1080 | sharper, slower readback | faster |
| MapOrigin / MapYaw | per level | — | aligns feed to scene | — |
| Generator: cruise / accel / dwell | 1.2 m/s / 0.5 m/s² / 10 s & 8 s | 0.8-2 / 0.3-1 / 5-20 | shorter or longer cycles (throughput) | — |

## Engine API Surface

| Field | Value |
|-------|-------|
| **Engine** | Unreal Engine 5.8.3 (installed `C:/Program Files/Epic Games/UE_5.8`) |
| **APIs Depended On** | `IMQTTCoreModule::GetOrCreateClient`, `IMQTTClient::OnMessage/Connect/Subscribe` (MQTTCore); `FJsonObjectConverter`; `UTickableWorldSubsystem`; `USceneCaptureComponent2D::CaptureScene`, `bAlwaysPersistRenderingState`, `ShowFlagSettings`; `UImageWriteBlueprintLibrary::ExportToDisk`; `USplineComponent`; `UMovieGraphDeferredRenderPassNode`, `UMovieGraphUIRendererNode`, `UMovieGraphMP4EncoderNode`; USDStageImporter (File > Import into Level) |
| **References Consulted** | Installed engine source (MQTT plugin, SceneCaptureComponent*, SceneCaptureRendering.cpp, KismetRenderingLibrary.cpp, MovieRenderPipeline, USDImporter); research notes from 2026-10-14 |
| **Post-Cutoff Features Used** | MRG MP4 encoder and UI Renderer nodes; MQTT plugin (5.8 state); Nwiro MCP (Fab plugin) and Unreal MCP plugin for the build workflow |
| **Unverified Assumptions** | (2) RGBA8 vs RGBA8_SRGB gamma for RGB PNGs. **Verified in M1 (2026-10-14):** (4) the MP4 encoder uses NVIDIA hardware H.264 (`nvEncMFTH264x.dll`; 2 s / 60 frames at 720p rendered in ~4 s via a transient Movie Render Queue job, PIE executor); (1) Replacing-tonemapper mask output is byte-exact in an RGBA8 capture target — once the capture has a persisted view state; (3) the Substrate-project post-process material works through Emissive Color; (5) USD (legacy importer) geometry/material arrive at correct scale/axis and render correctly under Substrate; (6) resolved by C++ `SaveStringToFile`. |
| **Engine Upgrade Risk** | MEDIUM: MQTT and Unreal MCP are Experimental; USD Importer is Beta |

> These assumptions are checked in the day-1 spikes (Implementation Plan, M1).

### Known engine defects worked around

- MQTT callbacks fire on task-graph threads, so marshal to the game thread in C++.
- QoS > 0 is never acknowledged, so use QoS 0 only.
- No reconnect, so start the broker first and recreate the client.
- Credentials check is inverted, so the broker allows anonymous connections.
- IPv4 only, so use `127.0.0.1`, not `localhost`.
- MRG crashes when driven against the editor world without PIE, so render via the queue only.

## Implementation Plan

Total: about 2.5 days. Each milestone ends with a commit, a tag, a screenshot in `production/qa/evidence/` and a build-log row.

| # | Milestone | Hours | Contents |
|---|---|---|---|
| M0 | Setup | 1.5 | `/setup-engine unreal 5.8`; enable Movie Render Pipeline + USD Importer; `r.CustomDepth=3`; create the C++ module `SAS_DT_Demo` (full UBT build, editor closed) and fix the GameName redirect; `Lvl_Warehouse`, `GM_Twin` (no pawn) |
| M1 | Spikes (de-risk) | 1.5 | 1-object USD import; mask byte-exactness test; 2 s MRG test render with UI Renderer + MP4; MQTT hello-world round trip |
| M2 | Scene | 3 | Fab/Kenney layout, lighting, manual exposure, USD hero asset, stencil tags |
| M3 | Feed | 4 | Generator, compose, replayer; `UTwinFeedSubsystem`, `UTwinCsvLibrary` + tests; `BP_FeedDirector` modes |
| M4 | AGV + KPI + HUD | 4 | `BP_AGV`, F1 conversion, interpolation, route spline, state colors; KPIs F2-F3; `WBP_TwinHUD` |
| M5 | Synthetic capture | 3 | `M_PP_SegSemantic`, `BP_SynthCaptureRig`, burst toggle, PNG + label JSON |
| M6 | Video | 5 | `LS_TwinDemo_60s` cameras, CsvSequencer clock, `MRG_TwinDemo`, render, thumbnail, deliverable |
| — | Buffer | 2-4 | Fixes, build log, making-of insert |

**Critical path:** M0 → M3 → M4 → M6. M2 and M5 can overlap with M3 and M4.
**Headline metric:** time from M0 start to the first AGV moving from MQTT (end of M4 core).

**Cut lines** (drop in order): making-of insert → USD hero asset (use FBX) → utilization KPI →
label JSON (keep PNG pairs) → camera shots down to 3 → MRG (use the OBS fallback).
**Never cut:** feed-time KPIs, the seq/QoS0 game-thread marshaling, the CSV fallback for the video.

**Testing**

- **C++ automation tests** in `Source/SAS_DT_Demo/Private/Tests/`:
  - `SAS_DT_Demo.Feed.CsvParseReadsContractRowsAndSkipsMalformed`: contract rows, malformed rows skipped, CRLF/blank lines, missing required column rejected.
  - `SAS_DT_Demo.Feed.JsonParseReadsPayloadAndRejectsInvalid`: payload → `FAgvSample`, optional fields, missing/mistyped fields rejected.
  - `SAS_DT_Demo.Feed.SequenceDropsReorderedAndDetectsRestart`: duplicate/reordered seq dropped, replayer loop restart detected.
  - Run with `Automation RunTests SAS_DT_Demo.` or via the AutomationTestToolset over MCP.
- **Blueprint math checks:** an editor utility or PIE assert for the F1 worked check and the F2 example.
- **Visual/UI evidence:** one retained screenshot per milestone (scene, AGV moving, HUD, capture pair, final video frame).

## Acceptance Criteria

- [ ] **TR-scene-001** Warehouse level loads with the racks, stations and AGV; at least one asset was imported from USD (or FBX, with the reason recorded).
- [ ] **TR-feed-001** With Mosquitto plus the replayer running, the HUD chip shows `LIVE · MQTT` within 2 s of PIE, and the AGV follows the route with no visible stutter at 1x.
- [ ] **TR-feed-002** Stopping the replayer turns the chip `STALE` within 2.5 s; restarting it resumes Live within 6 s without restarting PIE.
- [ ] **TR-feed-003** CsvLive mode, with no broker, produces the same AGV path; positions match the CSV within 5 cm at sample times.
- [ ] **TR-agv-001** The AGV faces its direction of travel on every route segment (F1 worked check passes); its state color matches the feed state.
- [ ] **TR-hud-001** Throughput, missions completed, mean mission time and utilization update live and match a Python recomputation from the CSV within ±1 mission/h and ±0.5 s.
- [ ] **TR-hud-002** Throughput is the same at replay speed 1x and 4x for the same feed-time position.
- [ ] **TR-capture-001** Pressing C writes 50 RGB + 50 mask PNGs + 50 label JSONs to `Saved/SyntheticData/<session>/` in about 10 s; the mask contains only palette colors, and the AGV pixels in the mask overlap the AGV in the RGB frame.
- [ ] **TR-video-001** `MiniWarehouseTwin_60s_1080p30.mp4` is 60 s ±0.5 s, 1920x1080, H.264, plays in a browser, shows the HUD with a non-"--" throughput value and the capture beat.
- [ ] **TR-video-002** Rendering twice gives identical AGV positions per frame (deterministic CsvSequencer clock).
- [ ] Performance: 60 fps or better in PIE at 1080p on the RTX 5070 Ti with capture off; capture bursts may dip but must not freeze for more than 100 ms.
- [ ] No hardcoded values: broker, topic, windows, rates and map origin are exposed as tuning knobs.
- [ ] C++ automation tests pass.

## Cross-References

| This Document References | Target GDD | Specific Element Referenced | Nature |
|---|---|---|---|
| MVP list and build order | `design/game-brief.md` | MVP features 1-6 | Ownership handoff |

## Open Questions

| Question | Owner | Deadline | Resolution |
|---|---|---|---|
| Which Fab library pack to use (or Kenney)? | Chad | M2 start | |
| Is there a stock BP node to write a text file in 5.8.3, or add C++ `SaveStringToFile`? | Claude | M1 | Resolved: added `UTwinCsvLibrary::SaveStringToFile` in M3 |
| Capture camera: fixed overhead/corner (default) or AGV-mounted? | Chad | M5 | Default fixed |
| Video at 30 fps (default) or 60 fps (2x render time)? | Chad | M6 | Default 30 |
| Voice-over (TTS) or captions only? | Chad | M6 | Default captions |
| Nwiro Pro and Integration Kit both default to port 5353; disable Pro? | Chad | M0 | |
