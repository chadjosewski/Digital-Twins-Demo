# Game Brief — Mini Warehouse Twin

> Workflow tier: minimal. Full design and technical detail: `design/gdd/mini-warehouse-twin.md`
> Engine: Unreal Engine 5.8.3 · Blueprint + minimal C++ · Timebox: 2-3 days · Learning exercise

## Pitch

A mini warehouse digital twin in Unreal: one AGV drives its route from a streaming
data feed (CSV replayed over local MQTT), a HUD shows live throughput, and a toggle
captures labeled synthetic frames with segmentation masks. Delivered as a
60-second video, echoing SAS's Georgia-Pacific AGV twin and built fast with an
agentic AI workflow (Claude Code + Nwiro MCP).

## Core loop

Feed sample arrives → AGV pose/state updates → delivery events update KPIs →
(optional) capture burst writes RGB + mask + label frames.

## Player goal & fail state

- **Viewer goal:** see in 60 s that the AGV is data-driven, the KPIs are computed
  live, and one toggle produces labeled training data.
- **Fail state:** the feed goes stale (HUD shows STALE, AGV holds); the capture
  fails (HUD shows CAPTURE FAILED).

## MVP features

1. **Warehouse scene:** Fab/Kenney assets, at least one asset imported via USD. *(Visual/Feel)* — GDD R2, TR-scene-001
2. **Streaming feed:** CSV generator, Mosquitto (Docker), Python replayer, C++ MQTT feed subsystem with game-thread marshaling, in-engine CSV fallback. *(Integration + Logic tests)* — GDD R3-R4, TR-feed-001..003
3. **AGV motion from feed:** map → world conversion, interpolation, route spline, state colors. *(Visual/Feel)* — GDD R5, TR-agv-001
4. **Live KPI HUD:** throughput (missions/h), missions completed, mean mission time, utilization, feed chip. *(UI)* — GDD R6, TR-hud-001..002
5. **Synthetic capture toggle:** stencil masks plus RGB plus label JSON, 50-frame burst. *(Visual/Feel)* — GDD R7, TR-capture-001
6. **60-second video:** MRG + MP4, HUD composited, deterministic CSV clock; OBS fallback. *(Visual/Feel)* — GDD R8, TR-video-001..002

## Out of scope

Multiple AGVs, route optimization, real plant data, SAS Viya integration, MQTT
auth/TLS, VDA 5050 order handling, COCO export / instance masks (stretch only),
packaged builds, CI.

## Build order

M0 Setup (engine config, plugins, C++ module) → M1 Spikes (USD, mask bytes, MRG test,
MQTT hello) → M2 Scene → M3 Feed → M4 AGV + KPI + HUD → M5 Capture → M6 Video.
