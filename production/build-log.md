# Build Log — Mini Warehouse Twin

One row per milestone (see `design/gdd/mini-warehouse-twin.md`, Implementation Plan).
Times are local (EDT), 2026-10-14 unless noted. **Wall-clock** = start to end of the
milestone; **hands-on** = human time actively spent (not tracked before M1 — left blank
rather than estimated). Agent = Claude Code (Opus 5.5 / Sonnet 5.5) with Nwiro MCP
(primary) and Unreal MCP.

> **Repository move (2026-11-22).** The project moved from a private Gitea server
> (`E:\_unreal_repos\SAS_DT_Demo`) to GitHub:
> [github.com/chadjosewski/mini-warehouse-twin](https://github.com/chadjosewski/mini-warehouse-twin).
> It arrived as a single snapshot commit (`0ac7c8e`, "Project migration"), and the
> milestone history did not come across. The short hashes in the **Commits** column below
> (`ba2fa64` … `c34b856`) are from the old Gitea history and do not resolve in the GitHub repo.
> The absolute `E:\_unreal_repos\SAS_DT_Demo\Saved\...` paths in the files under
> `production/qa/evidence/` are what the checkers printed at the time. They are kept unchanged
> as recorded output.

| # | Milestone | Start | End | Wall-clock | Hands-on | Commits | Evidence |
|---|---|---|---|---|---|---|---|
| — | Planning: research sweep (9 agents) + SDD/GDD + game brief | 10:44 | 14:46 | ~4 h (incl. ~2.5 h repo/Git/LFS repair) | — | `0035676`, `629a3d7` | `design/gdd/mini-warehouse-twin.md` |
| M0 | Setup: C++ module, plugins (MRP, USD), `r.CustomDepth=3`, `/setup-engine` 5.8.3, `Lvl_Warehouse` + `GM_Twin` | 14:48 | 15:33 | ~45 min | — | `ba2fa64`, `10460d6`, M0 level commit | `production/qa/evidence/m0-setup/02-game-view-cam-overview.png` |
| M1 | Spikes: USD import, byte-exact mask, 2 s MP4 render (+ M3 C++ feed pulled forward) | 15:35 | 17:36 | ~2 h (incl. editor restarts, mask debugging) | — | `8f0c5e9`, `4d551b6`, M1 close commit | `production/qa/evidence/m1-spikes/` |
| M2a | USD warehouse kit: Kenney CC0 Factory/Retro Urban conversions + procedural AGV, rack, charger (headless Blender, background workflow) | 17:49 | 21:01 | ~3.2 h background (build, verify FAIL on bevel material slots, fix, re-verify PASS) | — | `274c64c` | `assets/usd/warehouse/manifest.json` |
| M3 | Feed tools: seeded CSV generator, MQTT replayer, Mosquitto compose, 34 unit/live tests (background workflow, parallel with M4) | 17:28 | 21:21 | ~3.9 h background (build, verify FAIL on decel/route/tests, fix, re-verify PASS) | — | M3 close commit | `tools/feed/tests/` (34 OK, live 601/601 in order) |
| M4 | AGV + KPI + HUD, all Blueprint via MCP: `BP_AGV`, F1 `BPFL_TwinMath`, `BP_FeedDirector` (Mqtt / CsvLive / CsvSequencer), KPIs F2-F3, `WBP_TwinHUD` (background workflow: 4 build stages + independent verify) | 19:10 | 02:45 (Oct 15) | ~7.6 h background (2 editor crashes in Virtual Shadow Maps at 23:15/23:46 → VSM off; independent verify 10/10 PASS first time) | — | M4 close commit | `production/qa/evidence/m4-agv-hud/` |
| M2 | Scene in `Lvl_Warehouse`: headless `build_layout.py` (145 actors, 1.61 m clearance to the swept AGV path), USD meshes, background floor, magenta route line (`tools/layout/build_route_line.py`), USD `SM_AGV` body in `BP_AGV`, warm-up counter gate (prep workflow, then in-editor workflow: build + independent verify) | 21:40 | 04:50 (Oct 15) | ~2 h headless prep (parallel with M4) + ~1.9 h in-editor (independent verify 10/10 PASS first time; PIE 86.7-88.7 fps vs 60 target) | — | `4f27af3`, M2 close commit | `production/qa/evidence/m2-layout/` |
| M5 | Synthetic capture: `BP_SynthCaptureRig` (RGB + stencil-mask SceneCaptures, C key, 5 Hz x 50 frames, PNG + label JSON + `dataset.json`), HUD REC + RGB/mask preview (`M_UI_CapturePreview`), rig placed in `Lvl_Warehouse` (background workflow: build; independent verify stopped by user decision) | 04:58 (Oct 15) | 07:57 (Oct 15) | ~2.7 h build (incl. ~1.5 h hitch profiling and a duplicate-agent mix-up) | — | M5 close commit | `production/qa/evidence/m5-capture/` |
| M6 | Sequence + render: `LS_TwinDemo_60s` (6 CineCameras, Sequencer-driven feed clock), `BP_ShowDirector` (captions, title/end card, capture beat at 32 s, pose log), HUD caption layer, `tools/video/render_twin_demo.py` → 60 s 1080p30 H.264 MP4 + thumbnail (background workflow: show + render; independent verify skipped by user decision) | 08:05 (Oct 15) | 09:36 (Oct 15) | ~1.6 h (show 71 min, render 25 min; render A 108 s, render B 84 s) | — | M6 close commit | `production/qa/evidence/m6-video/` |


## Notes

- **M0 run result: OBSERVED** — `Lvl_Warehouse` loads in a `-game -windowed` launch and
  views through `CAM_Overview` (no pawn). `01-lvl-warehouse-editor-viewport.png` is the
  editor viewport, kept for reference only; it is not game-view evidence.
- **Headline metric: empty template → first AGV moving from MQTT = 10 h 55 min wall-clock**
  (M0 start 14:48 Oct 14 → first MQTT-driven AGV movement 01:42:40 Oct 15, measured by the
  M4 MQTT stage; `production/qa/evidence/m4-agv-hud/mqtt-live-check.json`). Mostly unattended
  agent time, running alongside M2a/M3; includes ~0.5 h lost to the two editor crashes.
- **M4 findings:** UE 5.8.3 + driver 616.92 crashed twice in `FVirtualShadowMapArray::BeginMarkPages`
  (D3D12 access violation) under heavy MCP Blueprint compiles + PIE → `r.Shadow.Virtual.Enable=0`;
  relaunch with `-AutoDeclinePackageRecovery`, otherwise a hidden "Restore Packages" modal blocks
  every MCP call. Epic Unreal MCP `write_graph_dsl` wrote most graph logic (it leaves orphan nodes
  when rewriting a function). Placed instances need `reset_properties` after new BP variables.
  HUD screenshots need `shot showui` (HighResShot and Nwiro screenshots omit UMG).
- **GDD deviation (M4) — resolved in M2:** during the first `E_min` seconds of a live feed the
  HUD's "Missions completed" showed the real count, while the Edge Cases row says "counter shows 0".
  `BP_FeedDirector.RefreshHud` now passes 0 while throughput is still "--" (`04b-warmup-gate-t072.png`,
  `04b-warmup-gate-t205.png`).
- **M2 findings:** template component edits did not reach the placed `AGV_01`, and `reset_properties`
  on its components nulled `StaticMesh`; setting one property per call worked (each edit reruns the
  construction script). Nwiro `create_material_instance` with a full path as the name opens a modal
  "Name may not contain..." dialog; create with a bare name, then rename. The editor's git source-control
  integration stages assets on save. **Cut:** station markers that glow while serviced (needs director
  changes; not built). The AGV status strip is too thin to read at `CAM_Overview` distance; use closer
  shots in M5/M6.
- **M5 result:** TR-capture-001 met by the builder. `check_capture.py` 7/7 PASS on two 50-frame sessions,
  one started by a real C key press (SetForegroundWindow + click + keybd_event); the toggle-stop edge case
  (16 frames) also passes. **The independent verify was stopped at the user's request (07:57, "We are out of time")**,
  so M5 has builder evidence only. The "Saved/SyntheticData not writable" edge case is implemented
  (FailBurst, HUD "CAPTURE FAILED") but was not exercised at runtime.
- **GDD deviation (M5, user-accepted after a 20-min time-box):** capture bursts hitch past the 100 ms
  "must not freeze" target. Final burst: worst frame 139.9 ms, 75.3 fps mean. Over 16 bursts the worst frame
  ranged 51.7-555 ms (median 220 ms). With capture off, PIE still hitches up to 134 ms (82.8-92.1 fps).
  Root cause (`stat dumphitches`): the synchronous label write `UTwinCsvLibrary::SaveStringToFile` stalls
  50-195 ms per call because endpoint threat protection scans each new file; GPU readback is ~3 ms.
  Follow-ups: an async label write in C++, or an AV exclusion for `Saved/SyntheticData` that the user
  sets. Numbers in `production/qa/evidence/m5-capture/perf-capture.json`.
- **M5 incident:** a SendMessage to the running workflow build agent resumed a second copy of it. Both
  copies drove the editor 06:46-07:20; one copy was stopped and the state reconciled (one rig instance).
  Workflow agents cannot be messaged; change course by stopping and relaunching.
- **Headline metric 2: empty template → shareable 60 s video = 18 h 47 min wall-clock**
  (M0 start 14:48 Oct 14 → render A MP4 written 09:35 Oct 15). Including the planning session
  from 10:44 Oct 14: ~22 h 51 min.
- **M6 result:** TR-video-001 PASS 6/6 on the deliverable (60.000 s, 1920x1080, 1800 frames at
  30.000 fps, avc1 High 4.0, no audio; re-run by the orchestrator on
  `deliverables/video/MiniWarehouseTwin_60s_1080p30.mp4`). TR-video-002 PASS: the pose logs of
  renders A and B match row for row (1813 rows, max abs diff 0.0). Positions recomputed from the
  feed CSV with F1 are within 4e-5 cm. The capture session written during render A passes
  `check_capture.py` 7/7. All six shot frames (`frame-{4,14,26,38,50,58}s.jpg`) show the right
  camera, caption and HUD, and were reviewed by the orchestrator. **The independent verify and fix
  rounds were skipped at the user's request ("We are out of time", 07:56)**, so M6 has builder
  evidence plus the orchestrator's re-check only.
- **GDD deviations (M6):** the video renders through the legacy Movie Render Queue job (PIE
  executor, Deferred + Widget Renderer + MP4 encoder), not the Movie Render Graph `MRG_TwinDemo`.
  The render script forces `CsvSequencer`, not the director, so a render started by hand from the
  MRQ UI needs FeedMode set first. The MP4 bytes differ between two renders (encoder is not
  deterministic); TR-video-002 is judged on the pose logs. The end card is a 0.95-alpha overlay,
  but the scene and HUD still show through dimmed in the MRQ composite. The HUD SIM clock can lag
  feed time by up to 0.25 s (4 Hz refresh).
- **M6 findings:** MRQ evaluates the sequence just below the capture-beat time during warm-up, which
  re-armed the beat; fixed with a re-arm margin knob (`CaptureRearmMarginS` = 1.0 s). Sequencer
  evaluates before all actor tick groups, so FeedDirector needs no tick-group change; ShowDirector
  ticks in `TG_PostUpdateWork` to log the AGV after it moves. Pose logs contain warm-up/teardown
  rows MRQ never outputs; they repeat identically in both renders.
- **Deliverable:** `deliverables/video/MiniWarehouseTwin_60s_1080p30.mp4` (67.2 MB, SHA-256
  `a7aae98f…8d7a3e`) + `MiniWarehouseTwin_60s_thumbnail.png`. `deliverables/` is gitignored; the
  same MP4 is committed through Git LFS as `production/qa/evidence/m6-video/MiniWarehouseTwin_60s_1080p30.mp4`.
- **M1 findings:** scene captures need `bAlwaysPersistRenderingState` for post-process materials (Material.cpp:2091); Nwiro `set_sequence_range` writes ticks (24000/s), not display frames — set ranges with `set_playback_start/end` in Python; Nwiro blocks asset factories, so USD import runs headless via `tools/usd/import_usd_to_ue.py`.
