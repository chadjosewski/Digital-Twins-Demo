"""Contract and scenario tests for tools/feed/generate_feed.py (stdlib only).

Run from the repo root:
    tools/feed/.venv/Scripts/python -m unittest discover -s tools/feed/tests -v
"""
import csv
import io
import json
import math
import re
import sys
import tempfile
import unittest
from pathlib import Path

FEED_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = FEED_DIR.parents[1]
sys.path.insert(0, str(FEED_DIR))
import generate_feed as gf  # noqa: E402

# Values below come from the binding data contract / scenario, not the generator.
HEADER = "seq,t,x,y,theta,speed,state,event,load_id,mission_id"
STATES = {"IDLE", "MOVING", "LOADING", "UNLOADING", "CHARGING", "FAULT"}
EVENTS = {"", "MISSION_START", "LOAD_PICKED", "LOAD_DROPPED"}
NORMAL = {"MOVING", "LOADING", "UNLOADING"}
HZ, ROWS = 10, 9001
FAULT_TICKS = range(3000, 3150)      # t in [300, 315)
CHARGE_TICKS = range(4200, 4800)     # t in [420, 480)
VIDEO_TICKS = range(5400, 6001)      # t in [540, 600]
NOMINAL = {"PICK_1": (5, 10), "DROP_A": (18, 14), "DROP_B": (18, 6), "CHG_1": (3, 3)}
STATION_TYPES = {"PICK_1": "pick", "DROP_A": "drop", "DROP_B": "drop", "CHG_1": "charge"}
LOAD_RE, MISSION_RE = re.compile(r"^L-\d{4}$"), re.compile(r"^M-\d{4}$")
DT = 1.0 / HZ
ACCEL_MAX = 0.5                      # m/s^2, acceleration and braking
CORNER_SPEED = 0.5                   # m/s around corners
APPROACH_SPEED, APPROACH_DIST = 0.3, 1.0   # m/s over the last 1 m into a station
TURN_RATE_MAX = 0.8                  # rad/s, turn-in-place
LOAD_DWELL_ROWS = range(80, 121)     # 10 +/- 2 s at 10 Hz
UNLOAD_DWELL_ROWS = range(60, 101)   # 8 +/- 2 s at 10 Hz
ROUTE_TOL = 1.0                      # m: stations and trajectory on/within 1 m of route
MIN_DELIVERIES = 15
# Tolerances for the CSV's fixed-point text and the allowed position noise:
SPEED_TEXT_TOL = 0.001               # two 3-decimal roundings
THETA_TEXT_TOL = 0.0001              # one 4-decimal rounding step
NOISE_TOL = 0.02                     # m (2 sigma of the 1 cm noise allowance)
AT_STATION_TOL = 0.002               # m; rows at rest carry no noise


def wrap(angle):
    return math.atan2(math.sin(angle), math.cos(angle))


def polyline_dist(p, pts):
    """Distance from point p to the polyline through pts."""
    best = math.inf
    for a, b in zip(pts, pts[1:]):
        ax, ay = b[0] - a[0], b[1] - a[1]
        n2 = ax * ax + ay * ay
        u = 0.0 if n2 == 0.0 else ((p[0] - a[0]) * ax + (p[1] - a[1]) * ay) / n2
        u = min(1.0, max(0.0, u))
        best = min(best, math.dist(p, (a[0] + u * ax, a[1] + u * ay)))
    return best


def generate_into(directory):
    gf.main(["--out-dir", str(directory), "--quiet"])
    out = Path(directory)
    return (out / gf.CSV_NAME).read_bytes(), (out / gf.ROUTE_NAME).read_bytes()


class GeneratorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as tmp:
            cls.csv_bytes, cls.route_bytes = generate_into(tmp)
        cls.text = cls.csv_bytes.decode("ascii")
        cls.lines = cls.text.split("\n")
        cls.rows = list(csv.DictReader(io.StringIO(cls.text)))
        cls.doc = json.loads(cls.route_bytes.decode("ascii"))
        cls.stations = {s["id"]: (s["x"], s["y"]) for s in cls.doc["stations"]}
        cls.route = [tuple(p) for p in cls.doc["route"]]
        cls.speed = [float(r["speed"]) for r in cls.rows]
        cls.theta = [float(r["theta"]) for r in cls.rows]
        cls.xy = [(float(r["x"]), float(r["y"])) for r in cls.rows]
        cls.state = [r["state"] for r in cls.rows]

    def col(self, name, cast=str):
        return [cast(r[name]) for r in self.rows]

    def nearest_station(self, k):
        """(distance, station id) of the station closest to row k."""
        return min((math.dist(self.xy[k], xy), sid) for sid, xy in self.stations.items())

    def runs(self):
        """[state, first_row, last_row, rows] for each run of one state. FAULT
        rows are skipped, so a dwell the staged fault interrupts is one run."""
        out = []
        for k, s in enumerate(self.state):
            if s == "FAULT":
                continue
            if out and out[-1][0] == s:
                out[-1][2], out[-1][3] = k, out[-1][3] + 1
            else:
                out.append([s, k, k, 1])
        return out

    def stops(self):
        """Rows where the AGV comes to rest after moving (FAULT e-stop excluded)."""
        return [k for k in range(1, ROWS) if self.speed[k] == 0.0
                and self.speed[k - 1] > 0.0 and self.state[k] != "FAULT"]

    def test_header_exact(self):
        self.assertEqual(self.lines[0], HEADER)

    def test_format_lf_ascii_unquoted(self):
        self.assertNotIn(b"\r", self.csv_bytes)
        self.assertNotIn('"', self.text)
        self.assertEqual(self.lines[-1], "", "file must end with a single LF")
        for line in self.lines[1:-1]:
            self.assertEqual(line.count(","), 9, line)

    def test_row_count(self):
        self.assertEqual(len(self.rows), ROWS)

    def test_seq_and_t_strictly_increasing_10hz(self):
        for i, r in enumerate(self.rows):
            self.assertEqual(r["seq"], str(i + 1))
            self.assertEqual(r["t"], f"{i / HZ:.3f}")
        self.assertEqual(self.rows[-1]["t"], "900.000")

    def test_number_formats_every_row(self):
        for key, places in (("x", 3), ("y", 3), ("theta", 4), ("speed", 3)):
            fixed = re.compile(rf"^-?\d+\.\d{{{places}}}$")
            bad = [(r["t"], r[key]) for r in self.rows
                   if not fixed.match(r[key]) or re.match(r"^-0\.0+$", r[key])]
            self.assertFalse(bad, f"{key}: {len(bad)} malformed values, e.g. {bad[:5]}")

    def test_theta_in_range_and_smooth(self):
        theta = self.col("theta", float)
        self.assertTrue(all(-math.pi <= v <= math.pi for v in theta))
        jumps = [abs(math.atan2(math.sin(b - a), math.cos(b - a)))
                 for a, b in zip(theta, theta[1:])]
        worst = max(jumps)
        self.assertLessEqual(worst, 0.2, f"heading jump {worst:.3f} rad at row "
                                         f"{jumps.index(worst) + 2}")

    def test_speed_bounds(self):
        speed = self.col("speed", float)
        self.assertGreaterEqual(min(speed), 0.0)
        self.assertLessEqual(max(speed), 1.25)

    def test_positions_inside_map(self):
        for x, y in zip(self.col("x", float), self.col("y", float)):
            self.assertTrue(0.0 <= x <= 30.0 and 0.0 <= y <= 20.0, (x, y))

    def test_state_and_event_vocabulary(self):
        self.assertLessEqual(set(self.col("state")), STATES)
        self.assertLessEqual(set(self.col("event")), EVENTS)

    def test_load_and_mission_ids(self):
        picked, mission, load = set(), "", ""
        for r in self.rows:
            ev, lid, mid = r["event"], r["load_id"], r["mission_id"]
            if ev == "MISSION_START":
                self.assertEqual(mission, "", f"overlapping mission at t={r['t']}")
                self.assertRegex(mid, MISSION_RE)
                mission = mid
            if ev == "LOAD_PICKED":
                self.assertEqual(load, "", f"double pick at t={r['t']}")
                self.assertRegex(lid, LOAD_RE)
                self.assertNotIn(lid, picked)
                picked.add(lid)
                load = lid
            self.assertEqual(mid, mission, f"mission_id at t={r['t']}")
            self.assertEqual(lid, load, f"load_id at t={r['t']}")
            if ev == "LOAD_DROPPED":
                self.assertIn(lid, picked, f"drop without pick at t={r['t']}")
                self.assertNotEqual(mid, "")
                mission = load = ""

    def test_fault_exactly_300_to_315(self):
        ticks = [i for i, r in enumerate(self.rows) if r["state"] == "FAULT"]
        self.assertEqual(ticks, list(FAULT_TICKS))
        held = {(self.rows[i]["x"], self.rows[i]["y"]) for i in ticks}
        self.assertEqual(len(held), 1, "AGV must hold position during FAULT")
        self.assertTrue(all(self.rows[i]["speed"] == "0.000" for i in ticks))

    def test_charging_exactly_420_to_480(self):
        ticks = [i for i, r in enumerate(self.rows) if r["state"] == "CHARGING"]
        self.assertEqual(ticks, list(CHARGE_TICKS))
        x, y = float(self.rows[ticks[0]]["x"]), float(self.rows[ticks[0]]["y"])
        self.assertLessEqual(math.dist((x, y), NOMINAL["CHG_1"]), 1.0)

    def test_video_window_is_normal_operation(self):
        window = [self.rows[i] for i in VIDEO_TICKS]
        states = {r["state"] for r in window}
        self.assertFalse(states & {"FAULT", "CHARGING"})
        self.assertLessEqual(states, NORMAL)
        self.assertGreaterEqual(sum(r["event"] == "LOAD_DROPPED" for r in window), 1)

    def test_at_least_15_deliveries(self):
        self.assertGreaterEqual(self.col("event").count("LOAD_DROPPED"), MIN_DELIVERIES)

    def test_accel_and_decel_within_limit(self):
        # Every sample-to-sample speed change, including the last moving sample
        # before each stop; only the staged FAULT e-stop may drop to 0 at once.
        limit = ACCEL_MAX * DT + SPEED_TEXT_TOL + 1e-9
        bad = [(self.rows[k]["t"], self.speed[k - 1], self.speed[k])
               for k in range(1, ROWS)
               if abs(self.speed[k] - self.speed[k - 1]) > limit
               and not (self.state[k] == "FAULT" and self.state[k - 1] != "FAULT")]
        self.assertFalse(bad, f"{len(bad)} samples exceed {ACCEL_MAX} m/s^2 "
                              f"(t, v_prev, v): {bad[:5]}")

    def test_corner_speed(self):
        # Any heading change while moving (beyond text rounding) is on a corner.
        curved = [k for k in range(1, ROWS) if self.speed[k] > 0 and self.speed[k - 1] > 0
                  and abs(wrap(self.theta[k] - self.theta[k - 1])) > THETA_TEXT_TOL]
        self.assertTrue(curved, "no corner samples found")
        bad = [(self.rows[k]["t"], self.speed[k]) for k in curved
               if self.speed[k] > CORNER_SPEED + 1e-9]
        self.assertFalse(bad, f"corner speed above {CORNER_SPEED} m/s: {bad[:5]}")

    def test_final_approach_speed(self):
        stops = self.stops()
        self.assertGreaterEqual(len(stops), 2 * MIN_DELIVERIES)
        for k in stops:
            d, sid = self.nearest_station(k)
            self.assertLessEqual(d, AT_STATION_TOL, f"t={self.rows[k]['t']}: stop off-station")
            j = k - 1
            while j >= 0 and self.speed[j] > 0:
                if math.dist(self.xy[j], self.stations[sid]) <= APPROACH_DIST - NOISE_TOL:
                    self.assertLessEqual(self.speed[j], APPROACH_SPEED + 1e-9,
                                         f"t={self.rows[j]['t']} approaching {sid}")
                j -= 1

    def test_turn_in_place_rate(self):
        rates = [abs(wrap(self.theta[k] - self.theta[k - 1])) / DT for k in range(1, ROWS)
                 if self.speed[k] == 0.0 and self.speed[k - 1] == 0.0]
        self.assertLessEqual(max(rates), TURN_RATE_MAX + THETA_TEXT_TOL / DT)

    def test_dwell_lengths_places_and_end_events(self):
        spec = {"LOADING": (LOAD_DWELL_ROWS, "LOAD_PICKED", {"PICK_1"}),
                "UNLOADING": (UNLOAD_DWELL_ROWS, "LOAD_DROPPED", {"DROP_A", "DROP_B"})}
        for state, first, last, n in self.runs():
            if state not in spec or last == ROWS - 1:  # skip a dwell cut by the end
                continue
            rows_ok, event, places = spec[state]
            where = f"{state} from t={self.rows[first]['t']}"
            self.assertIn(n, rows_ok, f"{where}: {n / HZ:.1f} s")
            self.assertIn(self.nearest_station(first)[1], places, where)
            self.assertLessEqual(self.nearest_station(first)[0], AT_STATION_TOL, where)
            self.assertEqual(self.rows[last]["event"], event, where)
            inner = {self.rows[k]["event"] for k in range(first, last)}
            self.assertLessEqual(inner, {"", "MISSION_START"}, where)

    def test_drops_alternate_a_then_b(self):
        drops = [self.nearest_station(first)[1]
                 for state, first, _, _ in self.runs() if state == "UNLOADING"]
        self.assertGreaterEqual(len(drops), MIN_DELIVERIES)
        self.assertEqual(drops, [("DROP_A", "DROP_B")[i % 2] for i in range(len(drops))])

    def test_mission_start_at_departure_toward_pick(self):
        starts = [k for k, r in enumerate(self.rows) if r["event"] == "MISSION_START"]
        self.assertGreaterEqual(len(starts), MIN_DELIVERIES)
        for k in starts:
            where = f"MISSION_START at t={self.rows[k]['t']}"
            self.assertIn(self.state[k], {"MOVING", "LOADING"}, where)
            if self.state[k] == "MOVING":  # departure: at rest on the previous row
                self.assertEqual(self.speed[k - 1], 0.0, where)
                self.assertGreater(self.speed[k], 0.0, where)
            stop = next((j for j in range(k, ROWS)
                         if self.state[j] not in {"MOVING", "FAULT"}), None)
            if stop is None:  # the run ends before the AGV reaches PICK_1
                continue
            self.assertEqual(self.state[stop], "LOADING", where)
            self.assertEqual(self.nearest_station(stop)[1], "PICK_1", where)

    def test_generation_is_byte_identical(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_again, route_again = generate_into(tmp)
        self.assertEqual(csv_again, self.csv_bytes)
        self.assertEqual(route_again, self.route_bytes)

    def test_route_json(self):
        doc = json.loads(self.route_bytes.decode("ascii"))
        self.assertEqual(list(doc), ["map_id", "units", "frame", "stations", "route"])
        self.assertEqual(doc["map_id"], "warehouse_01")
        self.assertEqual(doc["units"], "m")
        self.assertEqual(doc["frame"], "right-handed z-up, theta ccw from +x")
        ids = {s["id"]: s for s in doc["stations"]}
        self.assertEqual(set(ids), set(NOMINAL))
        for sid, s in ids.items():
            self.assertEqual(list(s), ["id", "type", "x", "y"])
            self.assertEqual(s["type"], STATION_TYPES[sid])
            self.assertLessEqual(math.dist((s["x"], s["y"]), NOMINAL[sid]), 1.0, sid)
        route = doc["route"]
        self.assertGreaterEqual(len(route), 4)
        self.assertEqual(route[0], route[-1], "route must be a closed loop")
        for pt in route:
            self.assertEqual(len(pt), 2)
            self.assertTrue(0 <= pt[0] <= 30 and 0 <= pt[1] <= 20, pt)

    def test_route_passes_every_station(self):
        for sid, xy in self.stations.items():
            d = polyline_dist(xy, self.route)
            self.assertLessEqual(d, ROUTE_TOL, f"{sid} is {d:.3f} m from the route")

    def test_trajectory_follows_route(self):
        # 'route' is the loop the AGV follows: every sample, charger trip included.
        worst, k = max((polyline_dist(p, self.route), k) for k, p in enumerate(self.xy))
        self.assertLessEqual(worst, ROUTE_TOL,
                             f"t={self.rows[k]['t']} is {worst:.3f} m off the route")

    def test_committed_feed_matches_generator(self):
        feed = REPO_ROOT / "Content" / "Data" / "Feed"
        for name, fresh in ((gf.CSV_NAME, self.csv_bytes), (gf.ROUTE_NAME, self.route_bytes)):
            committed = feed / name
            if not committed.exists():
                self.skipTest(f"{committed} not generated yet")
            self.assertEqual(committed.read_bytes(), fresh,
                             f"Content/Data/Feed/{name} is stale: re-run generate_feed.py")


if __name__ == "__main__":
    unittest.main(verbosity=2)
