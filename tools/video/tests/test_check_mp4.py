"""Tests for tools/video/check_mp4.py (stdlib unittest).

Run from the repo root:
    C:\\Python314\\python.exe -I -B -m unittest discover -s tools/video/tests -v
"""

import json
import os
import shutil
import struct
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE.parent))

import check_mp4 as cm  # noqa: E402

M1_MP4 = REPO / "production" / "qa" / "evidence" / "m1-spikes" / "04-mrq-render-2s-nvenc.mp4"
SCRATCH = os.path.join(tempfile.gettempdir(), "m56checkers")
os.makedirs(SCRATCH, exist_ok=True)
MATRIX = struct.pack(">9I", 0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)


# --------------------------------------------------------------------------
# Minimal MP4 writer
# --------------------------------------------------------------------------

def box(btype, payload=b"", largesize=False, size_zero=False):
    if size_zero:
        return struct.pack(">I4s", 0, btype) + payload
    if largesize:
        return struct.pack(">I4sQ", 1, btype, 16 + len(payload)) + payload
    return struct.pack(">I4s", 8 + len(payload), btype) + payload


def full_box(btype, version, flags, payload):
    return box(btype, struct.pack(">I", (version << 24) | flags) + payload)


def mvhd(timescale, duration, version=0):
    times = struct.pack(">QQIQ", 0, 0, timescale, duration) if version else \
        struct.pack(">IIII", 0, 0, timescale, duration)
    return full_box(b"mvhd", version, 0, times + struct.pack(">IH10x", 0x10000, 0x100)
                    + MATRIX + bytes(24) + struct.pack(">I", 3))


def tkhd(track_id, duration, width, height, version=0):
    head = struct.pack(">QQIIQ", 0, 0, track_id, 0, duration) if version else \
        struct.pack(">IIIII", 0, 0, track_id, 0, duration)
    return full_box(b"tkhd", version, 3, head + bytes(8) + struct.pack(">hhhH", 0, 0, 0, 0)
                    + MATRIX + struct.pack(">II", int(width * 65536), int(height * 65536)))


def mdhd(timescale, duration, version=0):
    times = struct.pack(">QQIQ", 0, 0, timescale, duration) if version else \
        struct.pack(">IIII", 0, 0, timescale, duration)
    return full_box(b"mdhd", version, 0, times + struct.pack(">HH", 0x55C4, 0))


def hdlr(handler, name):
    return full_box(b"hdlr", 0, 0, struct.pack(">I4s12x", 0, handler) + name + b"\0")


def avc1_entry(width, height, profile=100, level=40):
    avcc = box(b"avcC", bytes((1, profile, 0, level, 0xFF, 0xE0, 0)))
    return box(b"avc1", bytes(6) + struct.pack(">H", 1) + bytes(16)
               + struct.pack(">HHIIIH", width, height, 0x480000, 0x480000, 0, 1)
               + bytes(32) + struct.pack(">Hh", 0x18, -1) + avcc)


def mp4a_entry(channels=2, rate=48000):
    return box(b"mp4a", bytes(6) + struct.pack(">H", 1) + bytes(8)
               + struct.pack(">HHHHI", channels, 16, 0, 0, rate << 16))


def stbl(entry, runs, sample_size=100):
    count = sum(c for c, _d in runs)
    return box(b"stbl",
               full_box(b"stsd", 0, 0, struct.pack(">I", 1) + entry)
               + full_box(b"stts", 0, 0, struct.pack(">I", len(runs))
                          + b"".join(struct.pack(">II", c, d) for c, d in runs))
               + full_box(b"stsc", 0, 0, struct.pack(">IIII", 1, 1, count, 1))
               + full_box(b"stsz", 0, 0, struct.pack(">II", sample_size, count))
               + full_box(b"stco", 0, 0, struct.pack(">II", 1, 0)))


def video_trak(track_id=1, frames=60, fps=30, width=1920, height=1080, movie_ts=1000,
               version=0, codec_entry=None):
    ts = fps * 1000
    dur = frames * 1000
    return box(b"trak",
               tkhd(track_id, frames * movie_ts // fps, width, height, version)
               + box(b"mdia", mdhd(ts, dur, version) + hdlr(b"vide", b"VideoHandler")
                     + box(b"minf", full_box(b"vmhd", 0, 1, bytes(8))
                           + box(b"dinf", full_box(b"dref", 0, 0, struct.pack(">I", 1)
                                                   + full_box(b"url ", 0, 1, b"")))
                           + stbl(codec_entry or avc1_entry(width, height),
                                  [(frames, 1000)]))))


def audio_trak(track_id=2, seconds=2.0):
    n = int(seconds * 48000 / 1024)
    return box(b"trak",
               tkhd(track_id, int(seconds * 1000), 0, 0)
               + box(b"mdia", mdhd(48000, n * 1024) + hdlr(b"soun", b"SoundHandler")
                     + box(b"minf", full_box(b"smhd", 0, 0, bytes(4))
                           + stbl(mp4a_entry(), [(n, 1024)]))))


def make_mp4(seconds=2.0, fps=30, width=1920, height=1080, audio=False, moov_first=True,
             mdat_largesize=False, version=0, last_box_size_zero=False, audio_first=False):
    frames = int(round(seconds * fps))
    ftyp = box(b"ftyp", b"isom" + struct.pack(">I", 0x200) + b"isomavc1mp42")
    traks = [video_trak(frames=frames, fps=fps, width=width, height=height, version=version)]
    if audio:
        traks.insert(0 if audio_first else 1, audio_trak(seconds=seconds))
    moov = box(b"moov", mvhd(1000, int(seconds * 1000), version) + b"".join(traks))
    payload = bytes(range(256)) * 8
    if moov_first:
        mdat = box(b"mdat", payload, largesize=mdat_largesize, size_zero=last_box_size_zero)
        return ftyp + moov + mdat
    mdat = box(b"mdat", payload, largesize=mdat_largesize)
    if last_box_size_zero:
        moov = struct.pack(">I", 0) + moov[4:]
    return ftyp + mdat + moov


class Mp4TestBase(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mp4_", dir=SCRATCH)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, data, name="t.mp4"):
        path = os.path.join(self.tmp, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def run_main(self, argv):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cm.main(argv)
        return code, out.getvalue(), err.getvalue()


class RealM1RenderTests(Mp4TestBase):
    """The M1 spike render: UE MRQ H.264 via NVENC, 60 frames at 30 fps."""

    def setUp(self):
        super().setUp()
        self.assertTrue(M1_MP4.is_file(), "missing fixture %s" % M1_MP4)
        self.s = cm.inspect(str(M1_MP4))
        self.video = [t for t in self.s["tracks"] if t["handler"] == "vide"][0]

    def test_m1_render_duration_is_about_2_seconds(self):
        self.assertAlmostEqual(self.s["duration_s"], 2.005, delta=0.001)
        self.assertEqual((self.s["movie_duration"], self.s["movie_timescale"]), (96255, 48000))

    def test_m1_render_video_is_1280x720_avc1_high_31(self):
        # Read from the file, not assumed: the M1 spike rendered at 1280x720.
        self.assertEqual((self.video["tkhd_width"], self.video["tkhd_height"]), (1280.0, 720.0))
        self.assertEqual(self.video["codec"], "avc1")
        self.assertEqual((self.video["avcC"]["profile"], self.video["avcC"]["level"]), (100, 31))

    def test_m1_render_has_60_frames_at_30_fps(self):
        self.assertEqual(self.video["frame_count"], 60)
        self.assertEqual(self.video["stsz_sample_count"], 60)
        self.assertAlmostEqual(self.video["fps"], 30.0, places=6)

    def test_m1_render_layout_moov_after_mdat_two_tracks(self):
        self.assertFalse(self.s["moov_before_mdat"])
        self.assertEqual([t["handler"] for t in self.s["tracks"]], ["vide", "soun"])

    def test_m1_render_carries_aac_track_so_no_audio_check_fails(self):
        # The brief expected no audio; the file has a 48 kHz stereo AAC track,
        # so --no-audio must report FAIL and every other check PASS.
        self.assertEqual(self.s["audio_tracks"], 1)
        code, out, _err = self.run_main([str(M1_MP4), "--duration", "2.0", "--tol", "0.05",
                                         "--width", "1280", "--height", "720", "--fps", "30",
                                         "--codec", "avc1", "--no-audio"])
        self.assertEqual(code, 1)
        self.assertIn("FAIL no_audio  1 audio track(s): track 2 mp4a 48000 Hz 2 ch", out)
        self.assertEqual(out.count("\nPASS "), 5)

    def test_m1_render_against_tr_video_001_fails_duration_and_size(self):
        code, out, _err = self.run_main([str(M1_MP4), "--duration", "60", "--tol", "0.5",
                                         "--width", "1920", "--height", "1080", "--fps", "30",
                                         "--codec", "avc1"])
        self.assertEqual(code, 1)
        for name in ("duration", "width", "height"):
            self.assertIn("FAIL %-9s" % name, out)
        self.assertIn("PASS fps", out)
        self.assertIn("PASS codec", out)


class SyntheticMp4Tests(Mp4TestBase):

    def test_minimal_ftyp_moov_avc1_passes_tr_video_001(self):
        path = self.write(make_mp4(seconds=60.0))
        code, out, _err = self.run_main([path, "--duration", "60", "--tol", "0.5",
                                         "--width", "1920", "--height", "1080", "--fps", "30",
                                         "--codec", "avc1", "--no-audio"])
        self.assertEqual(code, 0, out)
        self.assertIn("RESULT PASS (6/6", out)
        s = cm.inspect(path)
        self.assertTrue(s["moov_before_mdat"])
        self.assertEqual(s["tracks"][0]["frame_count"], 1800)
        self.assertEqual(s["tracks"][0]["avcC"]["level_str"], "4.0")

    def test_64bit_mdat_before_moov_parses_identically(self):
        path = self.write(make_mp4(seconds=60.0, moov_first=False, mdat_largesize=True))
        s = cm.inspect(path)
        mdat = [b for b in s["top_level"] if b["type"] == "mdat"][0]
        self.assertTrue(mdat["largesize"])
        self.assertFalse(s["moov_before_mdat"])
        self.assertAlmostEqual(s["duration_s"], 60.0)
        self.assertEqual((s["tracks"][0]["tkhd_width"], s["tracks"][0]["fps"]), (1920.0, 30.0))

    def test_version1_boxes_with_64bit_durations_parse(self):
        s = cm.inspect(self.write(make_mp4(seconds=60.0, version=1)))
        self.assertAlmostEqual(s["duration_s"], 60.0)
        self.assertEqual(s["tracks"][0]["tkhd_height"], 1080.0)
        self.assertAlmostEqual(s["tracks"][0]["media_duration_s"], 60.0)

    def test_last_box_with_size_zero_extends_to_end_of_file(self):
        for moov_first in (True, False):
            with self.subTest(moov_first=moov_first):
                s = cm.inspect(self.write(make_mp4(moov_first=moov_first, last_box_size_zero=True)))
                self.assertEqual(s["video_tracks"], 1)
                self.assertEqual(s["top_level"][-1]["offset"] + s["top_level"][-1]["size"],
                                 s["file_size"])

    def test_audio_track_listed_first_still_finds_video_and_fails_no_audio(self):
        path = self.write(make_mp4(seconds=60.0, audio=True, audio_first=True))
        code, out, _err = self.run_main([path, "--width", "1920", "--codec", "avc1",
                                         "--no-audio"])
        self.assertEqual(code, 1)
        self.assertIn("PASS width", out)
        self.assertIn("PASS codec", out)
        self.assertIn("FAIL no_audio", out)

    def test_wrong_duration_size_fps_codec_each_fail(self):
        hevc = box(b"hvc1", bytes(6) + struct.pack(">H", 1) + bytes(16)
                   + struct.pack(">HHIIIH", 1280, 720, 0x480000, 0x480000, 0, 1)
                   + bytes(32) + struct.pack(">Hh", 0x18, -1))
        data = make_mp4(seconds=59.0, fps=25, width=1280, height=720)
        moov_free = box(b"ftyp", b"isom" + bytes(4)) + box(b"moov", mvhd(1000, 59000)
                                                          + video_trak(frames=1475, fps=25,
                                                                       width=1280, height=720,
                                                                       codec_entry=hevc))
        for label, blob in (("avc1 59s 25fps 720p", data), ("hvc1", moov_free)):
            with self.subTest(file=label):
                code, out, _err = self.run_main([self.write(blob), "--duration", "60",
                                                 "--width", "1920", "--height", "1080",
                                                 "--fps", "30", "--codec", "avc1"])
                self.assertEqual(code, 1)
                for name in ("duration", "width", "height", "fps"):
                    self.assertIn("FAIL %-9s" % name, out)
        self.assertIn("FAIL codec     video sample entry 'hvc1'", out)

    def test_no_checks_requested_exits_zero_after_parsing(self):
        code, out, _err = self.run_main([self.write(make_mp4())])
        self.assertEqual(code, 0)
        self.assertIn("RESULT PASS (0/0", out)

    def test_json_out_holds_summary_and_checks(self):
        out_path = os.path.join(self.tmp, "r.json")
        code, _out, _err = self.run_main([self.write(make_mp4(seconds=60.0)), "--duration", "60",
                                          "--json", out_path])
        with open(out_path, "r", encoding="utf-8") as f:
            report = json.load(f)
        self.assertEqual(code, 0)
        self.assertTrue(report["ok"])
        self.assertEqual(report["checks"][0]["name"], "duration")
        self.assertEqual(report["summary"]["video_tracks"], 1)

    def test_unreadable_inputs_exit_2(self):
        good = make_mp4()
        overrun = good[:-100]                           # mdat size runs past EOF
        cases = {"not mp4": b"\x89PNG\r\n\x1a\n" + bytes(64), "truncated": overrun,
                 "no moov": box(b"ftyp", b"isom" + bytes(4)) + box(b"mdat", bytes(32))}
        for label, data in cases.items():
            with self.subTest(case=label):
                code, _out, err = self.run_main([self.write(data, label.replace(" ", "_") + ".mp4")])
                self.assertEqual(code, 2)
                self.assertIn("cannot read", err)
        code, _out, err = self.run_main([os.path.join(self.tmp, "missing.mp4")])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
