"""Tests for tools/capture/check_capture.py (stdlib unittest).

Run from the repo root:
    C:\\Python314\\python.exe -I -B -m unittest discover -s tools/capture/tests -v
"""

import glob
import json
import math
import os
import shutil
import sys
import tempfile
import time
import unittest
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import check_capture as cc  # noqa: E402
import capture_fixtures as fx  # noqa: E402

M1_MASK = REPO / "production" / "qa" / "evidence" / "m1-spikes" / "02-mask-capture-palette-exact.png"
EVIDENCE_PNGS = sorted(glob.glob(str(REPO / "production" / "qa" / "evidence" / "**" / "*.png"),
                                 recursive=True))
R7_RGB = {rgb for _v, _n, rgb in cc.R7_PALETTE}
SCRATCH = os.path.join(tempfile.gettempdir(), "m56checkers")
os.makedirs(SCRATCH, exist_ok=True)


def pattern_rows(width, height, channels):
    """Deterministic non-trivial pixel data (no RNG)."""
    rows = []
    for y in range(height):
        rows.append(bytes((x * 37 + y * 101 + c * 59 + (x * y) % 13) & 255
                          for x in range(width) for c in range(channels)))
    return rows


def read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def write_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f)


def checks_by_name(report):
    return {c["name"]: c for c in report["checks"]}


class PngDecoderTests(unittest.TestCase):

    def test_each_filter_type_roundtrip_matches_source(self):
        for channels in (3, 4):
            rows = pattern_rows(23, 7, channels)
            for ftype in range(5):
                with self.subTest(channels=channels, filter=ftype):
                    data = fx.png_bytes(23, 7, rows, channels=channels, filters=lambda y, f=ftype: f)
                    w, h, ch, px = cc.decode_png(data)
                    self.assertEqual((w, h, ch), (23, 7, channels))
                    self.assertEqual(bytes(px), b"".join(rows))

    def test_mixed_filters_wide_rows_roundtrip_matches_source(self):
        rows = pattern_rows(301, 20, 4)
        data = fx.png_bytes(301, 20, rows, channels=4, filters=lambda y: (y * 3 + 1) % 5)
        _w, _h, _ch, px = cc.decode_png(data)
        self.assertEqual(bytes(px), b"".join(rows))

    def test_unsupported_formats_raise_clear_errors(self):
        rows = pattern_rows(4, 2, 4)
        cases = [({"depth": 16}, "bit depth 16"), ({"ctype": 3}, "colour type 3"),
                 ({"ctype": 0}, "colour type 0"), ({"interlace": 1}, "interlaced")]
        for override, message in cases:
            with self.subTest(override=override):
                data = fx.png_bytes(4, 2, rows, channels=4, ihdr_override=override)
                with self.assertRaises(cc.PngError) as ctx:
                    cc.decode_png(data)
                self.assertIn(message, str(ctx.exception))

    def test_corrupt_files_raise_png_error(self):
        good = fx.png_bytes(4, 2, pattern_rows(4, 2, 4), channels=4)
        bad_crc = bytearray(good)
        bad_crc[30] ^= 0xFF  # inside the IHDR body
        cases = {"bad signature": b"GIF89a" + good[6:], "CRC mismatch": bytes(bad_crc),
                 "truncated": good[:-12],
                 "inflated": fx.png_bytes(4, 2, pattern_rows(4, 2, 4), channels=4,
                                          ihdr_override={"height": 3})}
        for message, data in cases.items():
            with self.subTest(case=message):
                with self.assertRaises(cc.PngError) as ctx:
                    cc.decode_png(data)
                self.assertIn(message.split()[0], str(ctx.exception))

    def test_bytes_after_iend_are_tolerated_and_counted(self):
        data = fx.png_bytes(4, 2, pattern_rows(4, 2, 3), channels=3) + b"\x00" * 17
        self.assertEqual(cc.png_info(data)["trailing_bytes"], 17)
        self.assertEqual(cc.decode_png(data)[:3], (4, 2, 3))

    def test_real_m1_mask_capture_is_palette_only(self):
        self.assertTrue(M1_MASK.is_file(), "missing fixture %s" % M1_MASK)
        w, h, ch, px = cc.decode_png(str(M1_MASK))
        hist = Counter(memoryview(cc.to_rgb0(w, h, ch, px)).cast("I"))
        colours = {cc.key_to_rgb(k): n for k, n in hist.items()}
        off = sum(n for rgb, n in colours.items() if rgb not in R7_RGB)
        self.assertEqual((w, h, ch), (640, 360, 4))
        self.assertEqual(off, 0, "off-palette colours: %s" % colours)
        # GDD R7 records the M1 spike as "3 palette colors, 0 off-palette pixels".
        self.assertEqual(set(colours), {(0, 0, 0), (128, 64, 128), (0, 0, 255)})
        self.assertEqual(sum(colours.values()), 640 * 360)

    def test_real_evidence_pngs_decode_and_refilter_exactly(self):
        # Every decoded row re-filtered with its original filter type must give
        # back the file's filtered bytes (checked on a sample of each type).
        self.assertGreater(len(EVIDENCE_PNGS), 5)
        for path in EVIDENCE_PNGS:
            with self.subTest(png=os.path.relpath(path, REPO)):
                with open(path, "rb") as f:
                    data = f.read()
                w, h, ctype, idat, _trail = cc._parse_png(data)
                bpp = 3 if ctype == 2 else 4
                raw = cc._inflate(idat, w, h, bpp)
                w2, h2, ch, px = cc.decode_png(data)
                self.assertEqual((w2, h2, ch, len(px)), (w, h, bpp, w * h * bpp))
                stride = w * bpp
                seen = Counter()
                for y in range(h):
                    ft = raw[y * (stride + 1)]
                    if seen[ft] >= 2 and y not in (0, h - 1):
                        continue
                    seen[ft] += 1
                    row = px[y * stride:(y + 1) * stride]
                    prev = px[(y - 1) * stride:y * stride] if y else bytes(stride)
                    want = raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)]
                    self.assertEqual(fx.filter_row(ft, row, prev, bpp), want,
                                     "row %d filter %d" % (y, ft))


class CameraModelTests(unittest.TestCase):

    def test_f4_example_1280_at_90_gives_fx_640(self):
        fxv, fyv, cxv, cyv = cc.intrinsics_f4(90.0, 1280, 720)
        self.assertAlmostEqual(fxv, 640.0, places=9)
        self.assertAlmostEqual(fyv, 640.0, places=9)
        self.assertEqual((cxv, cyv), (640.0, 360.0))

    def test_identity_camera_projects_right_and_down(self):
        basis = cc.camera_basis(0, 0, 0)
        intr = cc.intrinsics_f4(90.0, 1280, 720)
        u, v = cc.project_cam(cc.to_camera((1000, 100, -50), (0, 0, 0), basis), intr)
        self.assertAlmostEqual(u, 704.0, places=6)
        self.assertAlmostEqual(v, 392.0, places=6)

    def test_pitch_down_puts_world_forward_at_image_top(self):
        basis = cc.camera_basis(-90, 0, 0)
        intr = cc.intrinsics_f4(90.0, 1280, 720)
        u, v = cc.project_cam(cc.to_camera((100, 0, -1000), (0, 0, 0), basis), intr)
        self.assertAlmostEqual(u, 640.0, places=6)
        self.assertAlmostEqual(v, 360.0 - 64.0, places=6)
        u, v = cc.project_cam(cc.to_camera((0, 100, -1000), (0, 0, 0), basis), intr)
        self.assertAlmostEqual(u, 704.0, places=6)

    def test_yaw_90_looks_along_plus_y_with_minus_x_on_the_right(self):
        fwd, right, up = cc.camera_basis(0, 90, 0)
        for got, want in zip((fwd, right, up), ((0, 1, 0), (-1, 0, 0), (0, 0, 1))):
            for g, w in zip(got, want):
                self.assertAlmostEqual(g, w, places=12)

    def test_closed_form_basis_matches_elementary_matrix_product(self):
        for pitch, yaw, roll in ((-35, 8, 3), (12.5, -140, -20), (-89, 270, 45), (0, 0, 90)):
            with self.subTest(rot=(pitch, yaw, roll)):
                rows = fx.ue_rotation(pitch, yaw, roll)
                for got, want in zip(cc.camera_basis(pitch, yaw, roll), rows):
                    for g, w in zip(got, want):
                        self.assertAlmostEqual(g, w, places=12)

    def test_box_straddling_near_plane_is_clipped_and_box_behind_is_none(self):
        basis = cc.camera_basis(0, 0, 0)
        intr = cc.intrinsics_f4(90.0, 160, 90)
        straddle = cc.agv_box_corners(0, 0, -100, 0, False)  # centred on the camera plane
        bb = cc.projected_bbox(straddle, (0, 0, 0), basis, intr)
        self.assertIsNotNone(bb)
        self.assertTrue(all(math.isfinite(x) for x in bb))
        behind = cc.agv_box_corners(-500, 0, -100, 0, False)
        self.assertIsNone(cc.projected_bbox(behind, (0, 0, 0), basis, intr))


class SessionCheckTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cap_", dir=SCRATCH)
        self.session = os.path.join(self.tmp, "session")
        self.labels = fx.build_session(self.session)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_checks(self):
        return cc.run_checks(self.session, expect=50)

    def test_correct_session_passes_every_check(self):
        report = self.run_checks()
        by = checks_by_name(report)
        self.assertTrue(report["ok"], cc.format_report(report))
        self.assertEqual(list(by), ["COUNTS", "DATASET", "LABELS", "PALETTE", "SIZES",
                                    "AGV_OVERLAP", "TIMING"])
        self.assertEqual(by["PALETTE"]["details"]["off_palette_px"], 0)
        self.assertGreater(by["PALETTE"]["details"]["class_px"]["6:AGV"], 0)
        self.assertEqual(by["AGV_OVERLAP"]["details"]["judged"], 48)
        self.assertEqual(by["AGV_OVERLAP"]["details"]["not_judged"], 2)
        self.assertAlmostEqual(by["TIMING"]["details"]["span_s"], 9.8, places=3)

    def test_correct_session_with_zero_margin_fits_exactly(self):
        # With no margin every AGV pixel must still land inside the projected
        # bbox; at margin 12 a 160x90 frame would hide roll / AGV-yaw sign errors.
        agv = checks_by_name(cc.run_checks(self.session, expect=50, margin_px=0))["AGV_OVERLAP"]
        self.assertTrue(agv["ok"], agv["summary"])
        judged = [r for r in agv["details"]["frames"] if r["judged"]]
        self.assertEqual(len(judged), 48)
        self.assertEqual({r["inside_frac"] for r in judged}, {1.0})

    def test_missing_label_fails_counts(self):
        os.remove(os.path.join(self.session, "labels", "frame_000010.json"))
        by = checks_by_name(self.run_checks())
        self.assertFalse(by["COUNTS"]["ok"])
        self.assertEqual(by["COUNTS"]["details"]["missing"]["labels"], [10])
        self.assertEqual(by["COUNTS"]["details"]["counts"]["labels"], 49)

    def test_one_off_palette_pixel_fails_palette(self):
        fx.write_mask(self.session, self.labels[7], extra_pixel=((3, 2), (1, 2, 3)))
        by = checks_by_name(self.run_checks())
        self.assertFalse(by["PALETTE"]["ok"])
        self.assertEqual(by["PALETTE"]["details"]["off_palette_px"], 1)
        frame = by["PALETTE"]["details"]["off_palette_frames"][0]
        self.assertEqual((frame["frame"], frame["top_colours"][0]["rgb"]), ("000007", [1, 2, 3]))
        self.assertTrue(by["AGV_OVERLAP"]["ok"])

    def test_agv_blob_far_from_projection_fails_overlap(self):
        fx.write_mask(self.session, self.labels[12], offset=(-70, -35))
        by = checks_by_name(self.run_checks())
        agv = by["AGV_OVERLAP"]
        self.assertFalse(agv["ok"])
        self.assertEqual(agv["details"]["failed"], 1)
        self.assertEqual(agv["details"]["worst_frame"], "000012")
        rec = [r for r in agv["details"]["frames"] if r["frame"] == "000012"][0]
        self.assertGreater(rec["agv_px"], 0)
        self.assertLess(rec["inside_frac"], 0.95)

    def test_agv_absent_from_mask_while_in_view_fails_overlap(self):
        fx.write_mask(self.session, self.labels[20], draw_agv=False)
        agv = checks_by_name(self.run_checks())["AGV_OVERLAP"]
        self.assertFalse(agv["ok"])
        rec = [r for r in agv["details"]["frames"] if r["frame"] == "000020"][0]
        self.assertEqual((rec["agv_px"], rec["reason"]), (0, "no AGV pixels in the mask"))

    def test_agv_never_in_view_fails_overlap_as_unproven(self):
        shutil.rmtree(self.session)
        fx.build_session(self.session, out_of_view=tuple(range(50)))
        agv = checks_by_name(self.run_checks())["AGV_OVERLAP"]
        self.assertFalse(agv["ok"])
        self.assertEqual(agv["details"]["judged"], 0)

    def test_wrong_rgb_size_fails_sizes(self):
        path = os.path.join(self.session, "rgb", "frame_000003.png")
        fx.write_png(path, 161, 90, fx.rgb_rows(161, 90), channels=3)
        by = checks_by_name(self.run_checks())
        self.assertFalse(by["SIZES"]["ok"])
        bad = by["SIZES"]["details"]["mismatches"]
        self.assertEqual(len(bad), 1)
        self.assertEqual((bad[0]["frame"], bad[0]["expected"]), ("000003", "160x90"))
        self.assertIn("rgb 161x90", bad[0]["problems"])

    def test_bad_intrinsics_fail_labels(self):
        lab = dict(self.labels[5])
        lab["fx"] += 0.5
        fx.write_label(self.session, lab)
        by = checks_by_name(self.run_checks())
        self.assertFalse(by["LABELS"]["ok"])
        self.assertEqual(list(by["LABELS"]["details"]["errors"]), ["000005"])
        self.assertAlmostEqual(by["LABELS"]["details"]["max_abs_error"]["fx"], 0.5, places=6)
        self.assertTrue(by["AGV_OVERLAP"]["ok"])  # projection uses F4, not the bad fx

    def test_label_missing_key_fails_labels(self):
        lab = dict(self.labels[9])
        del lab["agv_carrying"]
        fx.write_label(self.session, lab)
        by = checks_by_name(self.run_checks())
        self.assertFalse(by["LABELS"]["ok"])
        self.assertIn("missing key 'agv_carrying'", by["LABELS"]["details"]["errors"]["000009"])

    def test_dataset_palette_not_r7_fails_dataset(self):
        path = os.path.join(self.session, "dataset.json")
        ds = read_json(path)
        ds["palette"][6]["rgb"] = [0, 0, 254]
        write_json(path, ds)
        by = checks_by_name(self.run_checks())
        self.assertFalse(by["DATASET"]["ok"])
        self.assertIn("palette value 6 rgb [0, 0, 254] != R7 [0, 0, 255]", by["DATASET"]["summary"])

    def test_capture_span_too_long_fails_timing(self):
        for i in range(50):
            p = os.path.join(self.session, "rgb", "frame_%06d.png" % i)
            os.utime(p, (1_760_000_000.0 + i, 1_760_000_000.0 + i))
        timing = checks_by_name(self.run_checks())["TIMING"]
        self.assertFalse(timing["ok"])
        self.assertAlmostEqual(timing["details"]["span_s"], 49.0, places=3)

    def test_cli_exit_codes_and_json_report(self):
        out = os.path.join(self.tmp, "report.json")
        with redirect_stdout(StringIO()) as buf:
            code_ok = cc.main([self.session, "--json", out])
        self.assertEqual(code_ok, 0, buf.getvalue())
        self.assertIn("RESULT PASS (7/7", buf.getvalue())
        self.assertTrue(read_json(out)["ok"])
        os.remove(os.path.join(self.session, "mask", "frame_000000.png"))
        with redirect_stdout(StringIO()):
            code_fail = cc.main([self.session])
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()) as err:
            code_usage = cc.main([os.path.join(self.tmp, "nope")])
        self.assertIn("not a directory", err.getvalue())
        self.assertEqual((code_fail, code_usage), (1, 2))


class FullSizeSpeedTests(unittest.TestCase):
    """One 1280x720 x 50 session; the checker must finish within 60 s."""

    BUDGET_S = 60.0

    def test_full_size_session_passes_within_budget(self):
        tmp = tempfile.mkdtemp(prefix="cap_full_", dir=SCRATCH)
        try:
            session = os.path.join(tmp, "session_full")
            fx.build_session(session, width=1280, height=720, filters=fx.mixed_filters)
            t0 = time.perf_counter()
            report = cc.run_checks(session, expect=50)
            elapsed = time.perf_counter() - t0
            print("\n[speed] 1280x720 x 50 session checked in %.2f s (budget %.0f s)"
                  % (elapsed, self.BUDGET_S), file=sys.stderr)
            self.assertTrue(report["ok"], cc.format_report(report))
            self.assertLess(elapsed, self.BUDGET_S)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
