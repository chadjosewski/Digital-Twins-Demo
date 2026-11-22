# M4 - BP_FeedDirector CSV modes: position and KPI checks

Date: 2026-10-14. Level `/Game/Twin/Maps/Lvl_Warehouse`, actor `FeedDirector` (BP_FeedDirector) driving `AGV_01`.
Feed: `Content/Data/Feed/agv_run_01.csv` (9001 rows, 0 skipped). Knobs: ReplayStartT 540, W 600 s, E_min 120 s,
MaxInterpGapSeconds 1.0, SnapDistanceCm 100, MapOrigin (-1500, 1000, -0.5) cm (floor top measured at Z = -0.5), MapYaw 0.

Method: a Slate post-tick Python recorder sampled the PIE world every frame (feed time `CurrentFeedT`, AGV
world location and yaw, KPI variables) and wrote them to a scratch JSON outside the repo. A standalone Python
script recomputed the pose (F1, linear x/y, shortest-arc theta, same gap and snap rules) and the KPIs (F2, F3) straight
from the CSV at each recorded feed time. Expected = Python, actual = Blueprint, at the same frame.

### Position (TR-feed-003), CsvLive 1x

| feed t (s) | state | expected X, Y, Z (cm) / yaw | actual X, Y, Z (cm) / yaw | error (cm) |
|---|---|---|---|---|
| 549.9953 | LOADING | -900.000, 0.000, -0.5 / 16.278 | -900.000, 0.000, -0.5 / 16.278 | 0.0000 |
| 559.9990 | MOVING | 79.814, 285.676, -0.5 / 16.278 | 79.814, 285.676, -0.5 / 16.278 | 0.0000 |
| 570.8494 | UNLOADING | 229.605, 329.802, -0.5 / -175.245 | 229.605, 329.802, -0.5 / -175.245 | 0.0000 |
| 575.0004 | MOVING | -134.644, 299.995, -0.5 / -175.245 | -134.644, 299.995, -0.5 / -175.245 | 0.0000 |
| 610.0035 | MOVING | 163.616, -310.818, -0.5 / -16.278 | 163.616, -310.818, -0.5 / -16.278 | 0.0000 |
| 624.6022 | MOVING | -3.855, -310.383, -0.5 / 175.245 | -3.855, -310.383, -0.5 / 175.245 | 0.0000 |
| 650.0167 | MOVING | -685.365, 62.634, -0.5 / 16.278 | -685.365, 62.634, -0.5 / 16.278 | 0.0000 |
| 667.4149 | UNLOADING | 230.000, 330.000, -0.5 / -175.245 | 230.000, 330.000, -0.5 / -175.245 | 0.0000 |

All 9200 recorded 1x frames (t 540.01-667.41): max position error 0.000000 cm, max yaw error 0.000008 deg,
0 state mismatches (director `CurrentState` and `AGV_01.CurrentState` both equal the CSV state at the bracket start).
All 3200 recorded 4x frames (t 540.05-693.20): same result. Limit: 5 cm. PASS.

### Facing (TR-agv-001)

The angle between the AGV actor yaw and the direction of its frame-to-frame motion, on MOVING frames with a step > 1 cm.
- At 1x (3002 frames): median 1.3-1.4 deg, p99 5.2 deg, max 8.2 deg. The front marker (+X) leads.
- At 4x (1811 frames): median 1.8 deg, p95 8.7 deg, max 32.8 deg. The larger steps cut the corners of the turns.

The actor yaw equals the F1 yaw of the feed theta to within 0.00001 deg on every frame. The residual angle is the
difference between the feed's own heading and the chord at the turns. See `02-csvlive-moving.png`.

### KPIs (TR-hud-001), CsvLive 1x

| feed t (s) | throughput exp / act (missions/h) | missions exp / act | mean mission time exp / act (s) | utilisation exp / act (%) |
|---|---|---|---|---|
| 540.0118 | 59.9987 / 59.9987 | 9 / 9 | 47.1444 / 47.1444 | 84.6833 / 84.6852 |
| 559.9990 | 57.8572 / 57.8572 | 9 / 9 | 47.1444 / 47.1444 | 85.2144 / 85.2295 |
| 570.7508 | 56.7673 / 56.7673 | 9 / 9 | 47.1444 / 47.1444 | 85.5014 / 85.5090 |
| 570.8494 | 63.0639 / 63.0639 | 10 / 10 | 47.2100 / 47.2100 | 85.5042 / 85.5116 |
| 575.0004 | 62.6087 / 62.6087 | 10 / 10 | 47.2100 / 47.2100 | 85.6173 / 85.6174 |
| 597.9791 | 60.2028 / 60.2028 | 10 / 10 | 47.2100 / 47.2100 | 86.1569 / 86.1683 |
| 624.6022 | 66.0000 / 66.0000 | 11 / 11 | 47.5182 / 47.5182 | 86.7592 / 86.7595 |
| 650.0167 | 60.0000 / 60.0000 | 11 / 11 | 47.5182 / 47.5182 | 87.2747 / 87.2769 |
| 667.4149 | 60.0000 / 60.0000 | 11 / 11 | 47.5182 / 47.5182 | 87.6067 / 87.6086 |

The expected utilisation uses (t - t0) as the denominator, per GDD F3. The Blueprint uses (last ingested sample t - t0),
which is at most 0.1 s shorter, so the gap is at most 0.016 %. A further 184 subsampled frames from both runs were
checked, and all were within tolerance. Tolerances: +-1 mission/h, missions exact, +-0.5 s, +-1 %. PASS.

### Same feed time at 1x vs 4x (TR-hud-002)

| feed t 1x / 4x (s) | throughput 1x | throughput 4x | missions 1x / 4x |
|---|---|---|---|
| 559.9890 / 559.9908 | 57.8583 | 57.8581 | 9 / 9 |
| 570.9039 / 570.9060 | 63.0579 | 63.0577 | 10 / 10 |
| 574.9901 / 574.9913 | 62.6098 | 62.6096 | 10 / 10 |
| 610.0274 / 610.0245 | 60.0000 | 60.0000 | 10 / 10 |
| 624.6022 / 624.5989 | 66.0000 | 66.0000 | 11 / 11 |
| 650.0167 / 650.0142 | 60.0000 | 60.0000 | 11 / 11 |

The table pairs 2270 frames whose feed times are within 0.02 s of each other. The largest throughput difference is
0.0016 missions/h. That difference comes only from the small gap in feed time, below 600 s where the window is still
growing. There were no mission-count mismatches. At 4x, 128 subsampled frames match the Python value exactly. PASS.

### CsvSequencer clock (ReplayTimeSeconds set in PIE through Nwiro pie_set_property)

| ReplayTimeSeconds | CurrentFeedT | expected X, Y (cm) / yaw | actual X, Y (cm) / yaw | state | KPIs exp / act (TP, M, MMT, U) |
|---|---|---|---|---|---|
| 0 (game time 13.8 s) | 540.00 | -900.000, 0.000 / 117.823 | -900.000, 0.000 / 117.823 | LOADING | 60.0000, 9, 47.1444, 84.6852 / same |
| 30 | 570.00 | 230.000, 330.000 / -175.245 | 230.000, 330.000 / -175.245 | UNLOADING | 56.8421, 9, 47.1444, 85.4912 / same |
| 45 | 585.00 | -859.100, 21.600 / -152.201 | -859.100, 21.600 / -152.201 | MOVING | 61.5385, 10, 47.2100, 85.8632 / same |
| 10 (scrub back) | 550.00 | -900.000, 0.000 / 16.278 | -900.000, 0.000 / 16.278 | LOADING | 58.9091, 9, 47.1444, 84.9636 / same |
| 37.25 | 577.25 | -349.350, 281.800 / -174.314 | -349.350, 281.800 / -174.314 | MOVING | 62.3647, 10, 47.2100, 85.6722 / 62.3647, 10, 47.2100, 85.6722 |

The feed clock did not advance with game time while ReplayTimeSeconds was held. Scrubbing back from 45 to 10 reset the
KPIs and re-ingested the samples (IngestIndex went from 5851 to 5501), and the values equal the reference. PASS.
In the 37.25 row, utilisation uses the Blueprint's last-ingested-t denominator; the (t - t0) form gives 85.6648.

`ReplayTimeSeconds` has the Interp flag set, so it is exposed to cinematics. NewVariables PropertyFlags = 0x200000005
(CPF_Interp | CPF_BlueprintVisible | CPF_Edit). It was set with `BlueprintEditorLibrary.SetBlueprintVariableExposeToCinematics`.
