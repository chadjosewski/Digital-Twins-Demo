"""MQTT round-trip tests for tools/feed/replayer.py.

ReplayerLiveTest needs the broker and SKIPS (visibly) when nothing listens on
127.0.0.1:1883. Start it with:
    docker compose -f tools/feed/docker-compose.yml up -d
It publishes on a unique per-run topic so it never disturbs a live twin on
twin/agv/AGV-01/*, and removes its retained meta message afterwards.
"""
import contextlib
import csv
import io
import json
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

FEED_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FEED_DIR))
import generate_feed as gf  # noqa: E402

try:
    import paho.mqtt.client as mqtt
    from paho.mqtt.subscribeoptions import SubscribeOptions
    import replayer
except ImportError:  # run with tools/feed/.venv to get paho-mqtt
    mqtt = replayer = SubscribeOptions = None

HOST, PORT = "127.0.0.1", 1883
CONTRACT_TOPIC = "twin/agv/AGV-01/telemetry"
CONTRACT = {"seq": int, "t": float, "x": float, "y": float, "theta": float,
            "speed": float, "state": str, "event": str, "load_id": str,
            "mission_id": str}
META_KEYS = ["run_id", "csv", "rows", "duration_s", "speed"]


def broker_reachable() -> bool:
    try:
        with socket.create_connection((HOST, PORT), timeout=1.0):
            return True
    except OSError:
        return False


class Collector:
    """paho (VERSION2) MQTT v5 subscriber recording (arrival, topic, payload,
    retain, qos) per message. It subscribes at QoS 2 with retain-as-published,
    so each delivery carries the publisher's own retain flag and QoS (an MQTT
    3.1.1 subscriber always sees retain=0 on live delivery, and a QoS 0
    subscription would hide the publish QoS)."""

    def __init__(self, topics):
        self.topics, self.messages, self.granted = topics, [], []
        self.lock, self.subscribed = threading.Lock(), threading.Event()
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                                  client_id=f"feed-test-{uuid.uuid4().hex[:8]}",
                                  protocol=mqtt.MQTTv5)
        self.client.on_connect = self._on_connect
        self.client.on_subscribe = self._on_subscribe
        self.client.on_message = self._on_message

    def _on_connect(self, client, _userdata, _flags, _reason, _props):
        opts = SubscribeOptions(qos=2, retainAsPublished=True)
        client.subscribe([(t, opts) for t in self.topics])

    def _on_subscribe(self, _client, _userdata, _mid, reason_codes, _props):
        self.granted = [rc.value for rc in reason_codes]
        self.subscribed.set()

    def _on_message(self, _client, _userdata, msg):
        with self.lock:
            self.messages.append((time.monotonic(), msg.topic, msg.payload, msg.retain,
                                  msg.qos))

    def __enter__(self):
        self.client.connect(HOST, PORT, keepalive=30)
        self.client.loop_start()
        if not self.subscribed.wait(5.0) or self.granted != [2] * len(self.topics):
            self.__exit__()
            raise RuntimeError(f"subscription not granted at QoS 2: {self.granted}")
        return self

    def __exit__(self, *_exc):
        self.client.disconnect()
        self.client.loop_stop()

    def on(self, topic):
        with self.lock:
            return [m for m in self.messages if m[1] == topic]


@unittest.skipIf(mqtt is None, "paho-mqtt missing: run with tools/feed/.venv")
class ReplayerOfflineTest(unittest.TestCase):
    def test_defaults_match_contract(self):
        args = replayer.parse_args([])
        self.assertEqual((args.host, args.port, args.topic, args.qos, args.speed),
                         (HOST, PORT, CONTRACT_TOPIC, 0, 1.0))
        self.assertEqual(replayer.meta_topic_for(args.topic), "twin/agv/AGV-01/meta")

    def test_payload_is_compact_contract_json(self):
        row = {"seq": 1234, "t": 123.4, "x": 4.2, "y": 10.0, "theta": 1.5708,
               "speed": 1.2, "state": "MOVING", "event": "", "load_id": "",
               "mission_id": "M-0007"}
        self.assertEqual(replayer.to_payload(row),
                         b'{"seq":1234,"t":123.4,"x":4.2,"y":10.0,"theta":1.5708,'
                         b'"speed":1.2,"state":"MOVING","event":"","load_id":"",'
                         b'"mission_id":"M-0007"}')

    @staticmethod
    def fake_rows(n=20):
        """n contract rows 0.1 s apart (t = 0.0 .. 1.9)."""
        return [{"seq": i + 1, "t": i / 10, "x": 0.0, "y": 0.0, "theta": 0.0,
                 "speed": 0.0, "state": "IDLE", "event": "", "load_id": "",
                 "mission_id": ""} for i in range(n)]

    def main_without_broker(self, *argv):
        """Run replayer.main on fake rows; any attempt to connect fails the test."""
        err = io.StringIO()
        with mock.patch.object(replayer, "load_rows", return_value=self.fake_rows()), \
                mock.patch.object(replayer, "connect",
                                  side_effect=AssertionError("connected before validating")), \
                mock.patch.object(replayer, "signal"), contextlib.redirect_stderr(err), \
                self.assertRaises(SystemExit) as cm:
            replayer.main(list(argv))
        return cm.exception.code, err.getvalue()

    def test_end_before_start_rejected_before_connecting(self):
        code, err = self.main_without_broker("--start-at", "1.5", "--end-at", "0.5")
        self.assertEqual(code, 2, "argparse usage error expected")
        self.assertIn("--end-at", err)

    def test_empty_range_rejected_before_connecting(self):
        # end >= start, but no row lies between them (rows are 0.1 s apart).
        code, _ = self.main_without_broker("--start-at", "0.55", "--end-at", "0.58")
        self.assertIn("--end-at", str(code))

    def test_start_past_last_row_rejected_before_connecting(self):
        code, _ = self.main_without_broker("--start-at", "1000")
        self.assertIn("--start-at", str(code))


@unittest.skipIf(mqtt is None, "paho-mqtt missing: run with tools/feed/.venv")
class ReplayerLiveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not broker_reachable():
            raise unittest.SkipTest(
                f"MQTT broker unreachable at {HOST}:{PORT} - start it with "
                "'docker compose -f tools/feed/docker-compose.yml up -d'")
        cls._tmp = tempfile.TemporaryDirectory()
        gf.generate(cls._tmp.name)
        cls.csv_path = Path(cls._tmp.name) / gf.CSV_NAME
        with open(cls.csv_path, newline="", encoding="ascii") as f:
            cls.expected = {int(r["seq"]): {k: typ(r[k]) for k, typ in CONTRACT.items()}
                            for r in csv.DictReader(f)}

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def setUp(self):
        base = f"twin/test/{uuid.uuid4().hex[:12]}"
        self.topic, self.meta_topic = f"{base}/telemetry", f"{base}/meta"

    def tearDown(self):
        clear = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        clear.connect(HOST, PORT, keepalive=10)
        clear.loop_start()
        clear.publish(self.meta_topic, b"", qos=1, retain=True).wait_for_publish(3.0)
        clear.disconnect()
        clear.loop_stop()

    def replay(self, *args):
        cmd = [sys.executable, str(FEED_DIR / "replayer.py"), "--csv",
               str(self.csv_path), "--topic", self.topic, *args]
        return subprocess.run(cmd, capture_output=True, text=True, timeout=60)

    @staticmethod
    def publish(topic, payload, qos, retain):
        pub = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        pub.connect(HOST, PORT, keepalive=10)
        pub.loop_start()
        try:
            pub.publish(topic, payload, qos=qos, retain=retain).wait_for_publish(3.0)
        finally:
            pub.disconnect()
            pub.loop_stop()

    def test_collector_sees_publisher_retain_and_qos(self):
        # Control for the retain/QoS assertions below: they must be able to fail.
        probe = f"{self.topic}/probe"
        try:
            with Collector([probe]) as sub:
                self.publish(probe, b"probe", qos=1, retain=True)
                deadline = time.monotonic() + 3.0
                while not sub.on(probe) and time.monotonic() < deadline:
                    time.sleep(0.05)
                got = sub.on(probe)
        finally:
            self.publish(probe, b"", qos=1, retain=True)  # clear the retained probe
        self.assertTrue(got, "probe message never arrived")
        _, _, payload, retained, qos = got[0]
        self.assertEqual(payload, b"probe")
        self.assertTrue(retained, "Collector cannot see the publisher's retain flag")
        self.assertEqual(qos, 1, "Collector cannot see the publisher's QoS")

    def test_slice_arrives_in_order_with_contract_payloads(self):
        with Collector([self.topic, self.meta_topic]) as sub:
            proc = self.replay("--start-at", "540", "--end-at", "600", "--speed", "20")
            time.sleep(0.5)  # let in-flight messages land
            msgs, metas = sub.on(self.topic), sub.on(self.meta_topic)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        want = [s for s, r in self.expected.items() if 540.0 <= r["t"] <= 600.0]
        self.assertGreater(len(msgs), 0, "no telemetry arrived")
        seqs = []
        for _, _, payload, retained, qos in msgs:
            self.assertFalse(retained, "telemetry must not be retained")
            self.assertEqual(qos, 0, "telemetry must be published at QoS 0")
            text = payload.decode("ascii")
            self.assertNotIn("\n", text)
            obj = json.loads(text)
            self.assertEqual(list(obj), list(CONTRACT), "keys / key order")
            for key, typ in CONTRACT.items():
                self.assertIs(type(obj[key]), typ, f"{key}={obj[key]!r}")
            self.assertEqual(obj, self.expected[obj["seq"]], "payload != CSV row")
            seqs.append(obj["seq"])
        reordered = sum(1 for a, b in zip(seqs, seqs[1:]) if b <= a)
        span = msgs[-1][0] - msgs[0][0]
        sys.stderr.write(f"\n  live slice: received {len(msgs)}/{len(want)} messages, "
                         f"reordered={reordered}, wall span {span:.2f} s (ideal 3.00) ... ")
        self.assertEqual(reordered, 0, f"{reordered} messages arrived out of order")
        self.assertGreaterEqual(len(msgs), int(0.98 * len(want)), "too many lost")
        self.assertTrue(set(seqs) <= set(want), "message outside the slice")
        self.assertTrue(2.5 <= span <= 4.5, f"replay took {span:.2f} s, expected ~3 s")
        self.assertTrue(metas, "no meta message")
        self.assertTrue(metas[-1][3], "meta must be published retained")
        meta = json.loads(metas[-1][2])
        self.assertEqual(list(meta), META_KEYS)
        self.assertEqual((meta["csv"], meta["rows"], meta["duration_s"], meta["speed"]),
                         (gf.CSV_NAME, 9001, 900.0, 20.0))
        # A late subscriber gets the retained meta, but no retained telemetry.
        with Collector([self.topic, self.meta_topic]) as late:
            time.sleep(0.5)
            late_telemetry, late_meta = late.on(self.topic), late.on(self.meta_topic)
        self.assertEqual(late_telemetry, [], "telemetry is retained on the broker")
        self.assertTrue(late_meta and late_meta[-1][3], "meta is not retained")

    def test_loop_restarts_from_first_row(self):
        with Collector([self.topic]) as sub:
            proc = self.replay("--start-at", "899.5", "--loop", "--max-messages", "30",
                               "--speed", "10")
            time.sleep(0.5)
            objs = [json.loads(m[2]) for m in sub.on(self.topic)]
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual([o["seq"] for o in objs],
                         list(range(8996, 9002)) + list(range(1, 25)))
        ts = [o["t"] for o in objs]
        backwards = [i for i in range(1, len(ts)) if ts[i] < ts[i - 1]]
        self.assertEqual(len(backwards), 1, "exactly one restart expected")
        self.assertEqual(ts[backwards[0]], 0.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
