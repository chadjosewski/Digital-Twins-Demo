# Digital-Twins-Demo: Mini Warehouse Twin

A small warehouse digital twin built in **Unreal Engine 5.8.3**. One AGV drives its route
from a streaming telemetry feed: a CSV is replayed over local MQTT. A HUD shows live
throughput and mission KPIs. Pressing a key captures labeled synthetic frames (RGB plus a
segmentation mask plus per-frame label JSON). The deliverable is a deterministic 60-second
1080p30 MP4.

It is a learning exercise. It echoes SAS's Georgia-Pacific AGV twin demo. It went from an
empty template to the finished video in 18 h 47 min of wall-clock time, most of it unattended
agent work. The workflow was Claude Code driving the editor through the Nwiro and Unreal MCP
integrations.

![60 s video thumbnail](production/qa/evidence/m6-video/thumbnail.png)

- **Video:** [`production/qa/evidence/m6-video/MiniWarehouseTwin_60s_1080p30.mp4`](production/qa/evidence/m6-video/MiniWarehouseTwin_60s_1080p30.mp4) (Git LFS, 67 MB)
- **Design:** [`design/game-brief.md`](design/game-brief.md) (one page) and [`design/gdd/mini-warehouse-twin.md`](design/gdd/mini-warehouse-twin.md) (full SDD/GDD)
- **Build log and metrics:** [`production/build-log.md`](production/build-log.md)

> The project was moved here from a private Gitea server on 2026-11-22 as one snapshot
> commit. The milestone history (M0–M6) did not come across, so the commit hashes quoted in
> the build log refer to the old history. See the note at the top of
> [`production/build-log.md`](production/build-log.md).

## What it does

```
Content/Data/Feed/agv_run_01.csv ─► tools/feed/replayer.py ─MQTT QoS0─► Mosquitto (Docker, 127.0.0.1:1883)
                                                                             │
             UTwinFeedSubsystem (C++, MQTT plugin) ◄──────────────────────────┘
                 │  recv thread ─► queue ─► game-thread drain
                 ▼
             BP_FeedDirector ─► BP_AGV (pose, state colours) ─► KPIs ─► WBP_TwinHUD
                 │
                 └─ BP_SynthCaptureRig (C key: 5 Hz × 50 frames ─► Saved/SyntheticData/)
```

| Milestone | Result |
|---|---|
| M0 Setup | C++ module `SAS_DT_Demo`, Movie Render Pipeline + USD Importer, `r.CustomDepth=3`, `Lvl_Warehouse` + `GM_Twin` |
| M1 Spikes | USD import, byte-exact segmentation mask, 2 s MP4 render: all PASS |
| M2 Scene | ~145-actor warehouse layout built by script, USD meshes (Kenney CC0 + procedural), route line |
| M3 Feed | Seeded CSV generator, MQTT replayer, Mosquitto compose, C++ feed subsystem with game-thread marshaling |
| M4 AGV + HUD | `BP_AGV`, `BP_FeedDirector` (Mqtt / CsvLive / CsvSequencer modes), KPIs, `WBP_TwinHUD` |
| M5 Capture | `BP_SynthCaptureRig`: RGB + stencil mask + label JSON + `dataset.json` |
| M6 Video | `LS_TwinDemo_60s` + `BP_ShowDirector` captions, rendered to a 60 s 1080p30 H.264 MP4 |

Known deviations from the GDD (capture-burst hitches, legacy MRQ instead of Movie Render
Graph, and others) are listed in the build log's **Notes** section.

## Requirements

| Tool | Version used | Needed for |
|---|---|---|
| Windows 11 | — | Everything (paths and commands are Windows/PowerShell) |
| Unreal Engine | 5.8.3 (`EngineAssociation: 5.8`) | The project |
| Visual Studio C++ toolchain supported by UE 5.8 | — | Building the `SAS_DT_Demo` C++ module |
| Git LFS | — | `.uasset`, `.umap`, `.usd*`, asset PNGs and the evidence MP4 |
| Docker Desktop | — | Mosquitto broker for the live feed |
| Python | 3.14 (`C:\Python314\python.exe`) | Feed generator, replayer, checkers and tests |
| Blender | 5.2.2 LTS | Only to rebuild the USD asset kit (`tools/usd/`) |

The `.uproject` enables the **Nwiro** and **NwiroIntegrationKit** plugins (Fab), which were
used for agent-driven editing. Install Nwiro into the engine, or let the editor disable those
plugins when it asks on first open. The project runs without them.

## Getting started

Run every command from the repo root in PowerShell.

```powershell
# 1. Clone (LFS content is pulled on checkout)
git lfs install
git clone https://github.com/chadjosewski/Digital-Twins-Demo.git
cd Digital-Twins-Demo

# 2. Build the editor target
& "C:/Program Files/Epic Games/UE_5.8/Engine/Binaries/DotNET/UnrealBuildTool/UnrealBuildTool.exe" `
  SAS_DT_DemoEditor Win64 Development -Project="$PWD/SAS_DT_Demo.uproject" -WaitMutex

# 3. Start the broker and the replayer (details: tools/feed/README.md)
docker compose -f tools/feed/docker-compose.yml up -d
C:\Python314\python.exe -m venv tools/feed/.venv
tools/feed/.venv/Scripts/python -m pip install -r tools/feed/requirements.txt
tools/feed/.venv/Scripts/python tools/feed/replayer.py --speed 1 --start-at 540 --loop

# 4. Run the twin (Lvl_Warehouse is the default editor and game map)
& "C:/Program Files/Epic Games/UE_5.8/Engine/Binaries/Win64/UnrealEditor.exe" `
  "$PWD/SAS_DT_Demo.uproject" -game -windowed -ResX=1280 -ResY=720
```

Or open `SAS_DT_Demo.uproject` in the editor and press Play. The HUD feed chip reads
`LIVE · MQTT` while samples arrive and `STALE` when they stop. Press **C** to capture a
10-second burst to `Saved/SyntheticData/<session>/`.

Dev console commands from the C++ feed subsystem:
- `Twin.Feed.Connect [Host=127.0.0.1] [Port=1883] [Topic=twin/agv/AGV-01/telemetry]`
- `Twin.Feed.Stats`

The commands in [`project.yaml`](project.yaml) (`commands.build`, `test`, `run`, `smoke`)
are the canonical build, test and launch lines.

## Tests and checkers

```powershell
# C++ automation tests (SAS_DT_Demo.*)
& "C:/Program Files/Epic Games/UE_5.8/Engine/Binaries/Win64/UnrealEditor-Cmd.exe" "$PWD/SAS_DT_Demo.uproject" `
  -ExecCmds="Automation RunTests SAS_DT_Demo.; Quit" -unattended -nullrhi -stdout -FullStdOutLogOutput

# Python tools (stdlib unittest; live MQTT tests skip when the broker is down)
tools/feed/.venv/Scripts/python -B -m unittest discover -s tools/feed/tests -v
C:\Python314\python.exe -I -B -m unittest discover -s tools/capture/tests -v
C:\Python314\python.exe -I -B -m unittest discover -s tools/video/tests -v

# Check a capture session and a rendered MP4
C:\Python314\python.exe -I -B tools/capture/check_capture.py Saved/SyntheticData/<session> --expect 50
C:\Python314\python.exe -I -B tools/video/check_mp4.py <file.mp4> --duration 60 --width 1920 --height 1080 --fps 30 --codec avc1 --no-audio
```

## Repository layout

| Path | Contents |
|---|---|
| `Source/SAS_DT_Demo/` | C++ module: `UTwinFeedSubsystem` (MQTT), `TwinFeed` parsing, `UTwinCsvLibrary`, automation tests |
| `Content/Twin/` | Blueprints, maps (`Lvl_Warehouse`), materials, capture, UI, cinematics, imported warehouse meshes |
| `Content/Data/Feed/` | Feed CSV (`agv_run_01.csv`, seed 42) and route (`agv_route_01.json`) |
| `assets/usd/warehouse/` | USD asset kit (`.usdc` + `manifest.json`) |
| `tools/feed/` | Feed generator, MQTT replayer, Mosquitto compose ([README](tools/feed/README.md)) |
| `tools/usd/` | Headless Blender USD kit builder and headless UE importer ([README](tools/usd/README.md)) |
| `tools/layout/` | Warehouse layout and route-line builders ([README](tools/layout/README.md)) |
| `tools/capture/` | Capture-session checker ([README](tools/capture/README.md)) |
| `tools/video/` | 60 s render script and MP4 checker ([README](tools/video/README.md)) |
| `design/` | Game brief, GDD, entity registry |
| `production/` | Build log and QA evidence (`production/qa/evidence/m0-setup` … `m6-video`) |
| `docs/`, `.claude/`, `CCGS Skill Testing Framework/` | Claude Code Game Studios agent framework (template docs, agents, skills, hooks) |

The editor-side scripts (`tools/layout/*.py`, `tools/video/render_twin_demo.py`) are run
inside the editor with `runpy.run_path(r"<repo>/tools/...")`. Their docs give the path as
`D:/_Repos/Digital-Twins-Demo`; change it if your clone is somewhere else.

## Agent workflow

The project was built with [Claude Code Game Studios](CHANGELOG.md) (CCGS 1.1.3), a set of
Claude Code agents, skills and hooks. [`CLAUDE.md`](CLAUDE.md) is the entry point, and
[`project.yaml`](project.yaml) holds the engine pin and commands. The `.mcp.json` file connects
Claude Code to the Nwiro (`:5353`) and Unreal MCP (`:8000`) servers, which run inside the open
editor.

## Notes

- **Editor Git integration:** `.gitmodules` points `Plugins/GitSourceControl` at
  [ProjectBorealis/UEGitPlugin](https://github.com/ProjectBorealis/UEGitPlugin) (branch `dev`).
  The submodule is not registered in this repo, so a clone does not fetch it. If you want it,
  clone that repo into `Plugins/GitSourceControl` yourself. The project builds and runs
  without it.
- **Assets:** the warehouse props are converted from Kenney CC0 kits (Factory, Retro Urban)
  or built procedurally. See `assets/usd/warehouse/manifest.json`.

## License

[MIT](LICENSE.md) © 2026 Chad Josewski
