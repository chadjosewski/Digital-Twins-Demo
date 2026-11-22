# M4 - WBP_TwinHUD checks (CsvLive)

Date: 2026-10-15. Level `/Game/Twin/Maps/Lvl_Warehouse`, actor `FeedDirector` (BP_FeedDirector, FeedMode CsvLive,
ReplaySpeed 1, HudRefreshInterval 0.25 s). PIE runs in its own 1920x1083 viewport window. Screenshots were taken
with `shot showui` sent to the PIE player controller, so the UMG layer is included. The window title bar is part of the image.

Method: a Python Slate post-tick hook read the director variables and the HUD TextBlock texts on the frame the shot was
requested and on the next 3 frames, then paused the game. While the game was paused, `pie_get_property` read the
director variables again. The screenshot was rendered on frame 1. Expected KPI values were recomputed from
`Content/Data/Feed/agv_run_01.csv` with the GDD F2/F3 rules (W 600 s, E_min 120 s).

### 03-hud-csvlive.png (ReplayStartT 540)

| field | HUD in screenshot | director at shot (frame 1) | pie_get_property (paused, +0.24 s feed) | CSV recompute at t=605.744 |
|---|---|---|---|---|
| Feed chip | REPLAY · CSV (blue pill) | FeedMode CsvLive | - | - |
| Throughput | 60 /h | KpiThroughput 60.0000 | 60.000000 | 60.0000 |
| Missions completed | 10 | 10 | 10 | 10 |
| Mean mission time | 47.2 s | 47.2100 | 47.210000 | 47.2100 |
| Utilization | 86 % | 86.346 | 86.350883 | 86.340 |
| AGV state | MOVING (blue, BP_AGV MovingColor) | MOVING | MOVING | MOVING |
| SIM clock | T+10:05.5 | CurrentFeedT 605.744 | 605.984116 | - |

The SIM clock is 0.24 s behind the feed time at the shot. That is within one 0.25 s refresh. PASS.

### 03b-hud-warmup.png (ReplayStartT 30)

| field | HUD | director at shot | pie_get_property (paused) | CSV recompute at t=45.737 |
|---|---|---|---|---|
| Throughput | -- | -1.0 (= "--", feed elapsed 45.7 s < E_min 120 s) | -1.000000 | -1 ("--") |
| Missions completed | 1 | 1 | 1 | 1 |
| Mean mission time | 31.2 s | 31.2000 | - | 31.2000 |
| Utilization | 98 % | 97.812 | - | 97.733 |
| SIM clock | T+00:45.5 | 45.737 | 45.961877 | - |

PASS. ReplayStartT was restored to 540 on the level instance and the level was saved.

### Refresh rate and event push (40 s recording, feed t 544.9-584.8, about 90 fps)

- The SIM clock text changed 161 times in 39.98 s of game time, which is 4.03 changes per second. The median gap was 0.250 s
  and the max was 0.26 s. The only shorter gap, 0.042 s, was the immediate push on the LOAD_DROPPED event.
- At the LOAD_DROPPED at feed t 570.808, the HUD missions text changed from 9 to 10 on the same frame as
  `KpiMissionsCompleted`. The throughput text changed from 57 /h to 63 /h on that frame.
  The path is HandleEvent → bHudDirty → TickCsv → FlushHudIfDirty → RefreshHud.
- The missions pulse is a render scale of 1.34 on the increment frame. It falls linearly to 1.00 after 0.6 s
  (PulseDuration 0.6, PulseScaleAmount 0.35), while the colour flashes from white to amber and back.

### Other checks

- 03c-hud-rec-fault-forced.png: `SetCaptureProgress(true, 23, 50)` and `SetAgvState("FAULT")` were called by hand
  on the paused PIE HUD. The image shows the bottom-right indicator "● REC 23/50" and the red state
  "FAULT · BLOCKED". This is a forced call, not feed data. The indicator is Collapsed by default, which was confirmed
  in every snapshot.
- Mqtt branch of UpdateFeedChip: in PIE, FeedMode was set to Mqtt with no connect. The subsystem reports Disconnected,
  and the chip showed "OFFLINE" with ChipColorOffline within one refresh. No script errors were logged.
- 03d-hud-layout-1280x720-unscaled.png: a designer render at 1280x720 with DPI scale 1.0. This is the worst case:
  the panels at full 1080p size still fit without overlap. In game the default UI scale rule (shortest side, 720 → 0.667)
  shrinks the whole HUD uniformly. The PIE window could not be resized to 720p from MCP, so in-game 720p was not captured.
