#!/usr/bin/env python3
"""Deterministic AGV telemetry generator for the SAS_DT_Demo digital twin.

Writes ``agv_run_01.csv`` (10 Hz telemetry, one row per sample) and
``agv_route_01.json`` (stations + route polyline) per the data contract in
``tools/feed/README.md``. Python stdlib only: the same seed always produces
byte-identical files.

Usage:
    python tools/feed/generate_feed.py [--out-dir DIR] [--seed 42]
                                       [--duration 900] [--hz 10]
"""
from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import math
import pathlib
import random
import sys

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
DEFAULT_OUT_DIR = REPO_ROOT / "Content" / "Data" / "Feed"
CSV_NAME = "agv_run_01.csv"
ROUTE_NAME = "agv_route_01.json"
HEADER = "seq,t,x,y,theta,speed,state,event,load_id,mission_id"
STATES = ("IDLE", "MOVING", "LOADING", "UNLOADING", "CHARGING", "FAULT")
EVENTS = ("MISSION_START", "LOAD_PICKED", "LOAD_DROPPED")

# --- Layout (map frame: right-handed, Z-up, metres, origin at the corner) ---
MAP_SIZE = (30.0, 20.0)
NOMINAL_STATIONS = {
    "PICK_1": (5.0, 10.0), "DROP_A": (18.0, 14.0),
    "DROP_B": (18.0, 6.0), "CHG_1": (3.0, 3.0),
}
# Each station sits <= 1 m from its nominal spot (scenario allowance); PICK_1
# and the drops are pulled together to keep the cycle near the 45 s target.
STATIONS = (
    ("PICK_1", "pick", (6.0, 10.0)),
    ("DROP_A", "drop", (17.3, 13.3)),
    ("DROP_B", "drop", (17.3, 6.7)),
    ("CHG_1", "charge", (3.0, 3.0)),
)
RETURN_LANE_OFFSET = 1.2  # m; return lane bows away from the outbound lane

# --- Kinematics ---
CRUISE_SPEED = 1.2       # m/s
ACCEL = 0.5              # m/s^2, used for both acceleration and braking
CORNER_SPEED = 0.5       # m/s on every corner fillet
APPROACH_SPEED = 0.3     # m/s over the final approach into a station
APPROACH_DIST = 1.0      # m
FILLET_RADIUS = 1.0      # m; corner arcs, so heading changes smoothly
TURN_RATE = 0.6          # rad/s for turn-in-place (scenario cap 0.8)
MIN_CREEP = 0.02         # m/s; slowest moving sample (the last one before a stop)
NOISE_SIGMA = 0.003      # m; position noise while moving (scenario cap 0.01)
NOISE_CLIP = 0.009       # m

# --- Scenario timeline (feed seconds) ---
START_IDLE_S = 1.0
FAULT_START_S, FAULT_LEN_S = 300.0, 15.0
CHARGE_START_S, CHARGE_END_S = 420.0, 480.0
LOAD_DWELL_S = (8.0, 12.0)    # 10 +/- 2 s
UNLOAD_DWELL_S = (6.0, 10.0)  # 8 +/- 2 s
MAX_MISSIONS = 200


def wrap(angle: float) -> float:
    """Wrap an angle to [-pi, pi]."""
    return math.atan2(math.sin(angle), math.cos(angle))


def heading(a, b) -> float:
    return math.atan2(b[1] - a[1], b[0] - a[0])


def dist(a, b) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def rotate_toward(theta: float, target: float, max_step: float):
    """Turn theta toward target by at most max_step; return (theta, done)."""
    delta = wrap(target - theta)
    if abs(delta) <= max_step:
        return target, True
    return wrap(theta + math.copysign(max_step, delta)), False


def stop_distance(v: float, dt: float) -> float:
    """Distance still covered after a sample at speed v when braking as hard
    as allowed: ACCEL*dt less on each later sample, the last moving one at
    MIN_CREEP..ACCEL*dt, then a sample at rest."""
    dv = ACCEL * dt
    k = max(0, math.ceil(v / dv - 1e-9) - 1)  # moving samples still to come
    if k == 0:
        return 0.0
    last = max(v - k * dv, min(MIN_CREEP, dv))
    return dt * ((k - 1) * v - dv * (k - 1) * k / 2.0 + last)


class Segment:
    """A straight line (curvature 0) or a circular arc, starting at a pose."""

    def __init__(self, x0, y0, h0, length, curvature, vmax):
        self.x0, self.y0, self.h0 = x0, y0, h0
        self.length, self.k, self.vmax = length, curvature, vmax

    def pose(self, s: float):
        if self.k == 0.0:
            return (self.x0 + s * math.cos(self.h0),
                    self.y0 + s * math.sin(self.h0), self.h0)
        h = self.h0 + self.k * s
        return (self.x0 + (math.sin(h) - math.sin(self.h0)) / self.k,
                self.y0 - (math.cos(h) - math.cos(self.h0)) / self.k, wrap(h))


class Path:
    """Waypoint polyline with filleted corners and a braking speed envelope."""

    GRID = 0.005  # m, resolution of the speed envelope

    def __init__(self, points):
        self.points = [tuple(p) for p in points]
        self.segments = self._build_segments(self.points)
        self.cum = [0.0]
        for seg in self.segments:
            self.cum.append(self.cum[-1] + seg.length)
        self.length = self.cum[-1]
        n = max(1, int(math.ceil(self.length / self.GRID)))
        self.ds = self.length / n
        envelope = [0.0] * (n + 1)
        envelope[n] = self._limit(self.length)  # the stop itself: Move/stop_distance
        for i in range(n - 1, -1, -1):
            reach = math.sqrt(envelope[i + 1] ** 2 + 2.0 * ACCEL * self.ds)
            envelope[i] = min(self._limit(i * self.ds), reach)
        self.envelope = envelope

    @staticmethod
    def _build_segments(pts):
        n = len(pts)
        trim, radius, turn = [0.0] * n, [0.0] * n, [0.0] * n
        for i in range(1, n - 1):
            d = wrap(heading(pts[i], pts[i + 1]) - heading(pts[i - 1], pts[i]))
            if abs(d) < 1e-9:
                continue
            tan_half = math.tan(abs(d) / 2.0)
            room = 0.45 * min(dist(pts[i - 1], pts[i]), dist(pts[i], pts[i + 1]))
            radius[i] = min(FILLET_RADIUS, room / tan_half)
            trim[i], turn[i] = radius[i] * tan_half, d
        segs = []
        for i in range(n - 1):
            h = heading(pts[i], pts[i + 1])
            length = dist(pts[i], pts[i + 1]) - trim[i] - trim[i + 1]
            x0 = pts[i][0] + trim[i] * math.cos(h)
            y0 = pts[i][1] + trim[i] * math.sin(h)
            segs.append(Segment(x0, y0, h, length, 0.0, CRUISE_SPEED))
            j = i + 1
            if j < n - 1 and turn[j] != 0.0:
                ex, ey, _ = segs[-1].pose(length)
                segs.append(Segment(ex, ey, h, radius[j] * abs(turn[j]),
                                    math.copysign(1.0 / radius[j], turn[j]),
                                    CORNER_SPEED))
        return segs

    def _index(self, s: float) -> int:
        return min(max(bisect.bisect_right(self.cum, s) - 1, 0),
                   len(self.segments) - 1)

    def _limit(self, s: float) -> float:
        if self.length - s <= APPROACH_DIST + 1e-9:
            return APPROACH_SPEED
        return self.segments[self._index(s)].vmax

    def vmax_at(self, s: float) -> float:
        """Highest speed at s that still respects every speed limit downstream
        (corners, final approach). Stopping at the end is planned per sample
        by Move with stop_distance()."""
        f = min(max(s / self.ds, 0.0), len(self.envelope) - 1.0)
        i = min(int(f), len(self.envelope) - 2)
        frac = f - i
        return self.envelope[i] * (1.0 - frac) + self.envelope[i + 1] * frac

    def pose(self, s: float):
        i = self._index(s)
        return self.segments[i].pose(min(s - self.cum[i], self.segments[i].length))

    @property
    def start_heading(self) -> float:
        return self.segments[0].h0

    @property
    def end_heading(self) -> float:
        return self.segments[-1].h0


class Move:
    """Drives one path from rest to a stop, then optionally turns in place."""

    def __init__(self, path: Path, final_heading=None):
        self.path, self.final_heading = path, final_heading
        self.s = self.v = 0.0
        self.arrived = self.done = False
        self.theta = path.start_heading

    def halt(self):
        """Emergency stop: the next step re-accelerates from rest."""
        self.v = 0.0

    def step(self, dt: float):
        """Advance one sample; returns (x, y, theta, speed).

        Speed changes by at most ACCEL*dt per sample, so the last moving
        sample before the stop is <= ACCEL*dt and the next one is at rest."""
        p = self.path
        if not self.arrived:
            dv = ACCEL * dt
            if (p.length - self.s <= min(MIN_CREEP, dv) * dt + 1e-9
                    and self.v <= dv + 1e-9):
                # On the station (under one creep sample away): at rest now.
                self.s, self.v, self.arrived = p.length, 0.0, True
                self.done = self.final_heading is None
                x, y, self.theta = p.pose(self.s)
                return x, y, self.theta, 0.0
            v = min(self.v + dv, p.vmax_at(self.s))
            if not self._fits(v, dt):  # largest v that still fits (bisection)
                lo, hi = 0.0, v
                for _ in range(50):
                    mid = 0.5 * (lo + hi)
                    lo, hi = (mid, hi) if self._fits(mid, dt) else (lo, mid)
                v = lo
            self.s, self.v = min(p.length, self.s + v * dt), v
            x, y, self.theta = p.pose(self.s)
            return x, y, self.theta, v
        x, y, _ = p.pose(p.length)
        self.theta, self.done = rotate_toward(
            self.theta, self.final_heading, TURN_RATE * dt)
        return x, y, self.theta, 0.0

    def _fits(self, v: float, dt: float) -> bool:
        """True if this sample may run at v: v is within the speed envelope at
        the position it reaches (self-consistent look-ahead), and the path
        still has room to brake to rest at ACCEL afterwards."""
        p = self.path
        s1 = self.s + v * dt
        return (v <= p.vmax_at(min(p.length, s1)) + 1e-9
                and s1 + stop_distance(v, dt) <= p.length + 1e-9)


def travel_ticks(path: Path, final_heading, dt: float) -> int:
    """Samples a Move takes from rest to done (no fault)."""
    task, n = Move(path, final_heading), 0
    while not task.done:
        task.step(dt)
        n += 1
    return n


class Done(Exception):
    """Raised when the run has produced its final sample."""


class Sim:
    """Sample clock: every emit() writes one CSV row at the next tick."""

    def __init__(self, hz: int, duration: float, rng: random.Random):
        self.hz, self.dt, self.rng = hz, 1.0 / hz, rng
        self.last_tick = int(round(duration * hz))
        self.fault_tick = int(round(FAULT_START_S * hz))
        self.fault_ticks = int(round(FAULT_LEN_S * hz))
        self.charge_tick = int(round(CHARGE_START_S * hz))
        self.charge_end_tick = int(round(CHARGE_END_S * hz))
        self.tick, self.rows = 0, []
        self.x = self.y = self.theta = 0.0
        self.mission_id = self.load_id = self.pending_mission = ""
        self.missions = self.loads = 0

    def _noise(self) -> float:
        return max(-NOISE_CLIP, min(NOISE_CLIP, self.rng.gauss(0.0, NOISE_SIGMA)))

    def emit(self, speed: float, state: str, event: str = ""):
        if self.tick > self.last_tick:
            raise Done
        if self.pending_mission and state != "FAULT":
            if event:
                raise RuntimeError("two events on one row")
            self.mission_id, event = self.pending_mission, "MISSION_START"
            self.pending_mission = ""
        x, y = self.x, self.y
        if speed > 0.0:
            x, y = x + self._noise(), y + self._noise()
        self.rows.append((self.tick, x, y, self.theta, speed, state, event,
                          self.load_id, self.mission_id))
        self.tick += 1

    def interrupt(self, task=None):
        """Staged BLOCKED fault: hold position at speed 0, then resume."""
        if self.tick != self.fault_tick:
            return
        if task is not None:
            task.halt()
        for _ in range(self.fault_ticks):
            self.emit(0.0, "FAULT")

    def start_mission(self):
        """MISSION_START goes on the next non-fault row."""
        self.missions += 1
        self.pending_mission = f"M-{self.missions:04d}"

    def move(self, path: Path, final_heading=None):
        task = Move(path, final_heading)
        while not task.done:
            self.interrupt(task)
            if self.charge_tick <= self.tick < self.charge_end_tick:
                raise RuntimeError("planner overran the charge window")
            self.x, self.y, self.theta, v = task.step(self.dt)
            self.emit(v, "MOVING")

    def dwell(self, state: str, ticks: int, face: float, end_event: str):
        """Station dwell; turns in place toward `face` while it lasts."""
        turned = False
        for i in range(ticks):
            self.interrupt()
            self.theta, turned = rotate_toward(self.theta, face, TURN_RATE * self.dt)
            last = i == ticks - 1
            if last and end_event == "LOAD_PICKED":
                self.loads += 1
                self.load_id = f"L-{self.loads:04d}"
            self.emit(0.0, state, end_event if last else "")
        if not turned:
            raise RuntimeError(f"{state} dwell too short for the turn")
        if end_event == "LOAD_DROPPED":
            self.mission_id = self.load_id = ""

    def hold(self, state: str, until_tick: int):
        while self.tick < until_tick:
            self.interrupt()
            self.emit(0.0, state)


def build_layout():
    """Stations dict, return-lane waypoints and the closed route polyline: a
    figure-eight through PICK_1 (one lobe per drop), then the out-and-back
    charger spur PICK_1 -> CHG_1 -> PICK_1, so every station is a vertex."""
    st = {name: xy for name, _, xy in STATIONS}
    p = st["PICK_1"]

    def lane_point(b, side):
        h = heading(p, b) + side * math.pi / 2.0
        mx, my = (p[0] + b[0]) / 2.0, (p[1] + b[1]) / 2.0
        return (round(mx + RETURN_LANE_OFFSET * math.cos(h), 3),
                round(my + RETURN_LANE_OFFSET * math.sin(h), 3))

    wa, wb = lane_point(st["DROP_A"], +1), lane_point(st["DROP_B"], -1)
    route = [p, st["DROP_A"], wa, p, st["DROP_B"], wb, p, st["CHG_1"], p]
    return st, wa, wb, route


def simulate(seed: int, duration: float, hz: int):
    """Run the scenario; returns (rows, route). rows[i][0] == tick i."""
    rng = random.Random(seed)
    sim = Sim(hz, duration, rng)
    st, wa, wb, route = build_layout()
    p, c = st["PICK_1"], st["CHG_1"]
    lobes = [{"out": Path([p, st[d]]), "back": Path([st[d], w, p]),
              "to_chg": Path([st[d], w, p, c])}
             for d, w in (("DROP_A", wa), ("DROP_B", wb))]
    from_chg = Path([c, p])
    dwells = [(int(round(rng.uniform(*LOAD_DWELL_S) * hz)),
               int(round(rng.uniform(*UNLOAD_DWELL_S) * hz)))
              for _ in range(MAX_MISSIONS)]
    costs = {}

    def cost(name, path, final=None):
        if name not in costs:
            costs[name] = travel_ticks(path, final, sim.dt)
        return costs[name]

    sim.x, sim.y = p
    sim.theta = lobes[0]["out"].start_heading
    charged, m = False, 0
    try:
        sim.hold("IDLE", int(round(START_IDLE_S * hz)))
        sim.start_mission()  # mission 1 starts at PICK_1
        while True:
            i, j = m % 2, (m + 1) % 2
            lobe, nxt = lobes[i], lobes[j]
            load, unload = dwells[m]
            sim.dwell("LOADING", load, lobe["out"].start_heading, "LOAD_PICKED")
            sim.move(lobe["out"])
            go_charge = False
            if not charged:  # can one more mission still reach CHG_1 in time?
                n_load, n_unload = dwells[m + 1]
                finish = (sim.tick + unload + cost(f"back{i}", lobe["back"])
                          + n_load + cost(f"out{j}", nxt["out"]) + n_unload
                          + cost(f"chg{j}", nxt["to_chg"], from_chg.start_heading))
                if sim.tick < sim.fault_tick:
                    finish += sim.fault_ticks
                go_charge = finish > sim.charge_tick
            leg = lobe["to_chg"] if go_charge else lobe["back"]
            sim.dwell("UNLOADING", unload, leg.start_heading, "LOAD_DROPPED")
            if go_charge:
                sim.move(leg, final_heading=from_chg.start_heading)
                sim.hold("IDLE", sim.charge_tick)
                sim.hold("CHARGING", sim.charge_end_tick)
                charged = True
                sim.start_mission()  # departs CHG_1 toward PICK_1
                sim.move(from_chg)
            else:
                sim.start_mission()  # departs the drop toward PICK_1
                sim.move(leg)
            m += 1
    except Done:
        pass
    return sim.rows, route


def fmt(value: float, places: int) -> str:
    """Fixed-point text without a '-0.000' artefact."""
    text = f"{value:.{places}f}"
    return text[1:] if text.startswith("-") and float(text) == 0.0 else text


def fmt_theta(theta: float) -> str:
    """4-decimal heading that stays inside [-pi, pi] after rounding."""
    text = fmt(theta, 4)
    if float(text) > math.pi:
        return "3.1415"
    if float(text) < -math.pi:
        return "-3.1415"
    return text


def render_csv(rows, hz: int) -> bytes:
    lines = [HEADER]
    for tick, x, y, theta, v, state, event, load_id, mission_id in rows:
        lines.append(",".join((
            str(tick + 1), fmt(tick / hz, 3), fmt(x, 3), fmt(y, 3),
            fmt_theta(theta), fmt(v, 3), state, event, load_id, mission_id)))
    return ("\n".join(lines) + "\n").encode("ascii")


def render_route(route) -> bytes:
    doc = {
        "map_id": "warehouse_01",
        "units": "m",
        "frame": "right-handed z-up, theta ccw from +x",
        "stations": [{"id": name, "type": kind, "x": xy[0], "y": xy[1]}
                     for name, kind, xy in STATIONS],
        "route": [[x, y] for x, y in route],
    }
    return (json.dumps(doc, indent=2) + "\n").encode("ascii")


def generate(out_dir, seed: int = 42, duration: float = 900.0, hz: int = 10):
    """Simulate and write both files; returns (rows, csv_bytes, route_bytes)."""
    rows, route = simulate(seed, duration, hz)
    csv_bytes, route_bytes = render_csv(rows, hz), render_route(route)
    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / CSV_NAME).write_bytes(csv_bytes)  # bytes: LF endings on every OS
    (out / ROUTE_NAME).write_bytes(route_bytes)
    return rows, csv_bytes, route_bytes


def summarize(rows, hz: int, csv_bytes: bytes, route_bytes: bytes) -> str:
    drops = [r[0] for r in rows if r[6] == "LOAD_DROPPED"]
    normal = ("MOVING", "LOADING", "UNLOADING")
    cycles = [(b - a) / hz for a, b in zip(drops, drops[1:])
              if all(rows[k][5] in normal for k in range(a, b + 1))]
    out = [f"rows: {len(rows)}  (t {rows[0][0] / hz:.3f} .. {rows[-1][0] / hz:.3f} s)",
           f"deliveries (LOAD_DROPPED): {len(drops)}"]
    if cycles:
        out.append(f"cycle time drop-to-drop (n={len(cycles)}, excl. fault/charge): "
                   f"mean {sum(cycles) / len(cycles):.1f} s, min {min(cycles):.1f} s, "
                   f"max {max(cycles):.1f} s")
    out.append("events: " + ", ".join(
        f"{e}={sum(1 for r in rows if r[6] == e)}" for e in EVENTS))
    for state in STATES:
        ticks = [r[0] for r in rows if r[5] == state]
        if ticks:
            out.append(f"  {state:<9} rows={len(ticks):5d}  first t={ticks[0] / hz:.1f}"
                       f"  last t={ticks[-1] / hz:.1f}")
    pre = int(round(FAULT_START_S * hz)) - 1
    if 0 <= pre < len(rows):
        out.append(f"state just before the fault (t={pre / hz:.1f}): {rows[pre][5]}"
                   f" speed={rows[pre][4]:.3f}")
    win = [f"{t / hz:.1f}" for t in drops if 540 * hz <= t <= 600 * hz]
    out.append(f"LOAD_DROPPED in [540, 600] s: {len(win)} at t={', '.join(win)}")
    out.append(f"sha256 {CSV_NAME}: {hashlib.sha256(csv_bytes).hexdigest()}")
    out.append(f"sha256 {ROUTE_NAME}: {hashlib.sha256(route_bytes).hexdigest()}")
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR),
                    help="output directory (default: <repo>/Content/Data/Feed)")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--duration", type=float, default=900.0, help="seconds")
    ap.add_argument("--hz", type=int, default=10, help="sample rate")
    ap.add_argument("--quiet", action="store_true", help="no summary")
    args = ap.parse_args(argv)
    rows, csv_bytes, route_bytes = generate(args.out_dir, args.seed,
                                            args.duration, args.hz)
    if not args.quiet:
        print(f"wrote {pathlib.Path(args.out_dir) / CSV_NAME} and {ROUTE_NAME}")
        print(summarize(rows, args.hz, csv_bytes, route_bytes))
    return 0


if __name__ == "__main__":
    sys.exit(main())
