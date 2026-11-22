#!/usr/bin/env python3
"""Replay the AGV telemetry CSV over MQTT: one message per row, in feed time.

Usage (from the repo root, broker running):
    tools/feed/.venv/Scripts/python tools/feed/replayer.py [--speed 1.0]
        [--start-at 540] [--end-at 600 | --loop] [--qos 0]

Row i is published at t0 + (t_i - t_start) / speed on time.monotonic(), so the
schedule never drifts. --loop restarts from the first row (seq restarts at 1;
subscribers detect the restart by t going backwards). A retained JSON meta
message goes to the sibling ".../meta" topic before the first row. Ctrl+C stops
cleanly.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import signal
import sys
import threading
import time
from pathlib import Path

import paho.mqtt.client as mqtt

FEED_DIR = Path(__file__).resolve().parent
DEFAULT_CSV = FEED_DIR.parents[1] / "Content" / "Data" / "Feed" / "agv_run_01.csv"
FIELDS = ("seq", "t", "x", "y", "theta", "speed", "state", "event", "load_id",
          "mission_id")
FLOAT_FIELDS = frozenset(("t", "x", "y", "theta", "speed"))
STATUS_EVERY_S = 5.0


class MessageCapReached(Exception):
    """--max-messages was reached."""


def load_rows(csv_path: Path) -> list[dict]:
    """Parse the contract CSV into typed rows (seq int, floats, strings)."""
    with open(csv_path, newline="", encoding="ascii") as f:
        reader = csv.reader(f)
        header = tuple(next(reader))
        if header != FIELDS:
            raise SystemExit(f"unexpected CSV header: {','.join(header)}")
        rows = []
        for rec in reader:
            row = {}
            for key, text in zip(FIELDS, rec):
                if key == "seq":
                    row[key] = int(text)
                elif key in FLOAT_FIELDS:
                    row[key] = float(text)
                else:
                    row[key] = text
            rows.append(row)
    if not rows:
        raise SystemExit(f"{csv_path} has no data rows")
    return rows


def to_payload(row: dict) -> bytes:
    """Single-line ASCII JSON with the CSV columns in contract order."""
    return json.dumps(row, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("ascii")


def meta_topic_for(topic: str) -> str:
    return topic.rsplit("/", 1)[0] + "/meta" if "/" in topic else topic + "/meta"


def wait_until(deadline: float):
    """Sleep in short slices so Ctrl+C is handled promptly on Windows."""
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0.0:
            return
        time.sleep(min(remaining, 0.2))


def _raise_interrupt(signum, frame):
    raise KeyboardInterrupt


def connect(host: str, port: int) -> mqtt.Client:
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                         client_id=f"agv-replayer-{os.getpid()}",
                         protocol=mqtt.MQTTv311)
    ready = threading.Event()

    def on_connect(_client, _userdata, _flags, reason_code, _properties):
        if reason_code.is_failure:
            print(f"broker refused connection: {reason_code}", file=sys.stderr)
        else:
            ready.set()

    client.on_connect = on_connect
    try:
        client.connect(host, port, keepalive=30)
    except OSError as exc:
        raise SystemExit(f"cannot reach MQTT broker at {host}:{port}: {exc}") from exc
    client.loop_start()
    deadline = time.monotonic() + 5.0
    while not ready.is_set() and time.monotonic() < deadline:
        time.sleep(0.05)
    if not ready.is_set():
        client.loop_stop()
        raise SystemExit(f"no CONNACK from {host}:{port} within 5 s")
    return client


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="Replay agv_run_01.csv over MQTT.")
    ap.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=1883)
    ap.add_argument("--topic", default="twin/agv/AGV-01/telemetry")
    ap.add_argument("--speed", type=float, default=1.0,
                    help="replay rate multiplier (2.0 = twice real time)")
    ap.add_argument("--start-at", type=float, default=0.0, metavar="SECONDS",
                    help="first feed time to publish (first pass only)")
    ap.add_argument("--end-at", type=float, default=None, metavar="SECONDS",
                    help="stop after this feed time (not with --loop)")
    ap.add_argument("--loop", action="store_true",
                    help="restart from the first row after the last one")
    ap.add_argument("--qos", type=int, choices=(0, 1, 2), default=0)
    ap.add_argument("--max-messages", type=int, default=None, metavar="N",
                    help="stop after N telemetry messages (testing aid)")
    args = ap.parse_args(argv)
    if args.speed <= 0.0:
        ap.error("--speed must be > 0")
    if args.loop and args.end_at is not None:
        ap.error("--end-at cannot be combined with --loop")
    if args.end_at is not None and args.end_at < args.start_at:
        ap.error("--end-at must be >= --start-at")
    return args


def main(argv=None) -> int:
    for name in ("SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), _raise_interrupt)
    args = parse_args(argv)
    rows = load_rows(args.csv)
    payloads = [to_payload(r) for r in rows]
    first = next((i for i, r in enumerate(rows) if r["t"] >= args.start_at), None)
    if first is None:
        raise SystemExit(f"--start-at {args.start_at} is past the last row")
    end = len(rows)
    if args.end_at is not None:
        end = next((i for i, r in enumerate(rows) if r["t"] > args.end_at), len(rows))
        if end <= first:  # checked before connecting: no meta for a replay that never runs
            raise SystemExit(f"no rows between --start-at {args.start_at:g} and "
                             f"--end-at {args.end_at:g}")
    period = (rows[-1]["t"] - rows[0]["t"]) / max(len(rows) - 1, 1)

    client = connect(args.host, args.port)
    digest = hashlib.sha256(args.csv.read_bytes()).hexdigest()
    meta = {"run_id": f"{args.csv.stem}-{digest[:8]}", "csv": args.csv.name,
            "rows": len(rows), "duration_s": round(rows[-1]["t"] - rows[0]["t"], 3),
            "speed": args.speed}
    meta_topic = meta_topic_for(args.topic)
    client.publish(meta_topic, json.dumps(meta, separators=(",", ":")), qos=1, retain=True).wait_for_publish(3.0)
    print(f"replaying {args.csv.name} -> mqtt://{args.host}:{args.port}/{args.topic}"
          f" from t={rows[first]['t']:.1f} at x{args.speed:g}"
          f"{' (loop)' if args.loop else ''}; meta on {meta_topic}", flush=True)

    sent = failed = passes = 0
    last_info, interrupted = None, False
    t0 = wall_start = time.monotonic()
    next_status = wall_start + STATUS_EVERY_S
    indices = range(first, end)
    try:
        while True:
            t_first = rows[indices[0]]["t"]
            for i in indices:
                wait_until(t0 + (rows[i]["t"] - t_first) / args.speed)
                last_info = client.publish(args.topic, payloads[i], qos=args.qos,
                                           retain=False)
                sent += 1
                failed += last_info.rc != mqtt.MQTT_ERR_SUCCESS
                if args.max_messages is not None and sent >= args.max_messages:
                    raise MessageCapReached
                if time.monotonic() >= next_status:
                    print(f"  t={rows[i]['t']:.1f} seq={rows[i]['seq']} sent={sent}",
                          flush=True)
                    next_status += STATUS_EVERY_S
            passes += 1
            if not args.loop:
                break
            # Next pass starts one sample period after the last row: no drift.
            t0 += (rows[indices[-1]]["t"] - t_first + period) / args.speed
            indices = range(0, len(rows))
    except MessageCapReached:
        pass
    except KeyboardInterrupt:
        interrupted = True
    finally:
        if last_info is not None:
            try:
                last_info.wait_for_publish(2.0)
            except (RuntimeError, ValueError):
                pass
        client.disconnect()
        client.loop_stop()
    elapsed = time.monotonic() - wall_start
    print(f"{'interrupted' if interrupted else 'done'}: sent {sent} messages"
          f" ({failed} failed) in {elapsed:.1f} s, {passes} full pass(es)", flush=True)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:  # Ctrl+C before the replay loop started
        sys.exit(130)
