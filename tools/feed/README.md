# AGV feed tooling

Deterministic AGV telemetry for the digital twin, replayed over MQTT. Run every command from the repo root.

1. **Broker** (Mosquitto 2, anonymous, container `twin-mosquitto` on `127.0.0.1:1883`): `docker compose -f tools/feed/docker-compose.yml up -d` (stop with `down`).
2. **Venv** (paho-mqtt 2.1.0, used by the replayer and tests; the generator needs only the stdlib): `C:\Python314\python.exe -m venv tools/feed/.venv`, then `tools/feed/.venv/Scripts/python -m pip install -r tools/feed/requirements.txt`.
3. **Generate**: `tools/feed/.venv/Scripts/python tools/feed/generate_feed.py` (defaults: `--seed 42 --duration 900 --hz 10 --out-dir Content/Data/Feed`). It prints a summary with the SHA-256 of each file, and the same seed always gives the same bytes.
4. **Replay**: `tools/feed/.venv/Scripts/python tools/feed/replayer.py --speed 1 --start-at 540 [--end-at 600 | --loop] [--qos 0]` (`--end-at` must be >= `--start-at`). Stop it with Ctrl+C.
5. **Test**: `tools/feed/.venv/Scripts/python -B -m unittest discover -s tools/feed/tests -v`. The live MQTT tests skip, and say so, when the broker is down.

**Data contract**
- **CSV** `Content/Data/Feed/agv_run_01.csv`: ASCII, LF line endings, no quoting, header `seq,t,x,y,theta,speed,state,event,load_id,mission_id`, 9001 rows at 10 Hz (`t` from 0.000 to 900.000 s). `x` and `y` are metres in the map frame (right-handed, Z-up, origin at the warehouse corner, x along the 30 m side); `theta` is radians CCW from +x in [-pi, pi]; `speed` is m/s, never negative.
- `state` is IDLE, MOVING, LOADING, UNLOADING, CHARGING or FAULT. `event` is empty, MISSION_START, LOAD_PICKED or LOAD_DROPPED, each on exactly one row. `load_id` (`L-0001`) is set from LOAD_PICKED through LOAD_DROPPED, `mission_id` (`M-0001`) from MISSION_START through LOAD_DROPPED.
- **Route** `agv_route_01.json` has the keys `map_id`, `units`, `frame`, `stations` (`id`, `type`, `x`, `y`) and `route`: the closed polyline (first point == last) the AGV follows. It is a figure-eight through PICK_1, one lobe per drop, then the out-and-back charger spur PICK_1 -> CHG_1 -> PICK_1, so every station is a vertex and consumers must accept the 180-degree reversal at CHG_1.
- **MQTT**: telemetry goes to `twin/agv/AGV-01/telemetry`, QoS 0, not retained, one compact JSON message per row with the CSV columns as keys (`seq` int; `t`, `x`, `y`, `theta`, `speed` numbers; the rest strings, `""` when empty). A retained message on `twin/agv/AGV-01/meta` carries `run_id`, `csv`, `rows`, `duration_s` and `speed`. With `--loop`, the replay restarts at seq 1, so `t` jumps back.

**Scenario (seed 42)**
- Stations, each moved at most 1 m from nominal to shorten the cycle: PICK_1 (6, 10), DROP_A (17.3, 13.3), DROP_B (17.3, 6.7), CHG_1 (3, 3). Missions alternate DROP_A and DROP_B: about 48 s per cycle, 16 deliveries.
- Kinematics: cruise 1.2 m/s, accel/decel <= 0.5 m/s^2 on every sample (the last moving sample before a stop is <= 0.05 m/s), 0.5 m/s on corners, 0.3 m/s over the last 1 m into a station, turn-in-place 0.6 rad/s.
- FAULT runs from 300 to 315 s and CHARGING from 420 to 480 s. The window from 540 to 600 s is normal operation and includes a LOAD_DROPPED at 570.8 s.
