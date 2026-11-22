# Capture session checker

`check_capture.py` checks a synthetic capture session written by the M5 Blueprint rig
(`BP_SynthCaptureRig`, GDD `design/gdd/mini-warehouse-twin.md` R7 and F4). It is the
command-line evidence for **TR-capture-001**. It uses the Python standard library only:
PNGs are decoded by a small built-in decoder, so numpy, Pillow and ffprobe are not needed.
Run every command from the repo root.

```
C:\Python314\python.exe -I -B tools/capture/check_capture.py Saved/SyntheticData/<session> [--expect 50] [--json OUT] [--margin-px 12] [--span-min 7] [--span-max 15]
```

| Option | Default | Meaning |
|---|---|---|
| `--expect` | 50 | Frames each folder must hold. `dataset.json` `frames` must match it. |
| `--json OUT` | none | Writes the full report (every check plus per-frame AGV data) as JSON. |
| `--margin-px` | 12 | Pixels added on every side of the projected AGV bbox. |
| `--span-min`, `--span-max` | 7, 15 | Allowed span of the rgb file mtimes, in seconds. |

**Exit codes:** `0` means every check passed. `1` means at least one check failed. `2` means
the session folder does not exist.

The tool prints one `PASS`/`FAIL` line per check, with its numbers, then a `RESULT` line.
A 1280x720 x 50 synthetic session takes about 5 to 6 s. No real M5 session existed when the
tool was written.

## Session layout

```
<session>/rgb/frame_NNNNNN.png      SC_RGB capture, 8-bit RGB or RGBA
<session>/mask/frame_NNNNNN.png     SC_Mask capture (M_PP_SegSemantic), 8-bit RGB or RGBA
<session>/labels/frame_NNNNNN.json  one label per frame (schema below)
<session>/dataset.json              session-wide class map and rig settings
```

`NNNNNN` is the frame index, zero-padded to 6 digits. The index can start at 0 or 1, but
all three folders must hold the same set. Each folder may hold only these files.

## Label schema (`labels/frame_NNNNNN.json`)

The schema is flat on purpose: the Blueprint builds it with string appends and writes it with
`SaveStringToFile`. Every key is required.

| Key | Type | Meaning |
|---|---|---|
| `frame` | int | Frame index. Must equal the `NNNNNN` in the file name. |
| `feed_t` | float | Feed time (s) when the frame was captured. |
| `agv_x`, `agv_y`, `agv_z` | float, cm | AGV actor world location (`GetActorLocation`). The origin sits at floor contact. |
| `agv_yaw` | float, deg | AGV actor world yaw (`GetActorRotation().Yaw`), in UE degrees. |
| `agv_state` | string | State name (`MOVING`, `LOADING`, …). |
| `agv_carrying` | bool | `true` while a load is on board. The box is then 100 cm tall instead of 40 cm. |
| `cam_x`, `cam_y`, `cam_z` | float, cm | Capture component world location. |
| `cam_pitch`, `cam_yaw`, `cam_roll` | float, deg | Capture component world rotation (UE `FRotator`). |
| `hfov` | float, deg | SceneCapture `FOVAngle`, the **horizontal** FOV. |
| `width`, `height` | int | Render target size in pixels (1280, 720). |
| `fx`, `fy`, `cx`, `cy` | float, px | F4 intrinsics: `fx = fy = (W/2)/tan(HFOV/2)`, `cx = W/2`, `cy = H/2`. |

The JSON must follow these rules:
- Ints have no decimal point: `1280`, not `1280.0`.
- Bools are the bare `true` or `false`.
- Floats may be written in any JSON number form, for example `640.000000`.
- Strings are double-quoted.

Example:

```json
{"frame": 17, "feed_t": 543.4, "agv_x": 1180.0, "agv_y": 655.2, "agv_z": 0.0, "agv_yaw": -90.0,
 "agv_state": "MOVING", "agv_carrying": true, "cam_x": -150.0, "cam_y": -150.0, "cam_z": 900.0,
 "cam_pitch": -40.0, "cam_yaw": 35.0, "cam_roll": 0.0, "hfov": 90.0, "width": 1280, "height": 720,
 "fx": 640.0, "fy": 640.0, "cx": 640.0, "cy": 360.0}
```

## Dataset schema (`dataset.json`)

```json
{"session": "20261015_210000", "frames": 50, "rate_hz": 5.0, "width": 1280, "height": 720, "hfov": 90.0,
 "palette": [{"value": 0, "name": "background", "rgb": [0, 0, 0]},
             {"value": 1, "name": "floor",      "rgb": [128, 64, 128]},
             {"value": 2, "name": "wall",       "rgb": [70, 70, 70]},
             {"value": 3, "name": "rack",       "rgb": [250, 170, 30]},
             {"value": 4, "name": "pallet",     "rgb": [152, 251, 152]},
             {"value": 5, "name": "load",       "rgb": [220, 20, 60]},
             {"value": 6, "name": "AGV",        "rgb": [0, 0, 255]}]}
```

The palette must be exactly the R7 table: values 0..6 with these RGB colours. Names are free
text.

## Checks and what each one proves

| Check | Passes when | Proves |
|---|---|---|
| `COUNTS` | `rgb/`, `mask/` and `labels/` each hold exactly `--expect` files with identical frame indices and no other files. | The burst wrote every frame, and no async write was lost. |
| `DATASET` | `dataset.json` parses and has every key with the right type. The palette equals R7 and `frames == --expect`. | The class map that consumers read is correct. |
| `LABELS` | Every label has all keys with the right types, `frame` matches the file name, `fx/fy/cx/cy` match F4 within ±0.01 px, and `width/height/hfov` equal `dataset.json`. | The labels can be used to project 3D into the image. |
| `PALETTE` | Every mask pixel exactly matches a palette RGB (8-bit, alpha ignored), with 0 off-palette pixels. It reports per-class pixel totals and the worst frame's top stray colours. | The mask is a clean stencil lookup. Anti-aliasing, tonemapping, bloom or a missing persisted view state would all add off-palette pixels. A spike capture without `bAlwaysPersistRenderingState` shows 229,426 off-palette pixels out of 230,400. |
| `SIZES` | Every rgb and mask PNG is `width x height` from its label (or from `dataset.json`, else 1280x720). rgb and mask of the same frame are the same size, and every PNG is structurally valid (chunk CRCs, zlib stream, filter bytes). | The render targets are set up as R7 specifies, and no file is truncated. |
| `AGV_OVERLAP` | For every frame where the AGV centre projects in front of the camera and inside the image, the mask has class-6 pixels and at least 95% of them fall inside the projected AGV box's bbox, expanded by `--margin-px`. At least one frame must be judged. | The mask's AGV pixels sit where the labelled pose says the AGV is, so the mask, the labels and the RGB frame agree (TR-capture-001's "AGV pixels overlap the AGV"). |
| `TIMING` | The span between the oldest and newest rgb mtime is within `--span-min..--span-max` (default 7..15 s). | The burst ran at about 5 Hz for about 10 s. Copying files can reset mtimes, so run this check on the folder the rig wrote. |

**AGV box and camera model.** The AGV box has half-extents x 80 cm and y 45 cm in the actor's
local frame. It is rotated by `agv_yaw` and spans z from `agv_z` to `agv_z + 40` cm (100 cm
when `agv_carrying` is true). The camera axes are rows 0..2 of UE's
`FRotationTranslationMatrix(FRotator(pitch, yaw, roll))`: forward is +X, right is +Y, up is
+Z (see `Engine/Source/Runtime/Core/Public/Math/RotationTranslationMatrix.h:72-84`). A point
at camera coordinates `(x_c, y_c, z_c)` projects to `u = cx + fx*y_c/x_c` and
`v = cy - fy*z_c/x_c`, with F4 intrinsics computed from the label's `hfov`, `width` and
`height` (not from its `fx` field). Box edges that cross the camera plane are clipped at
1 cm. A frame whose AGV centre is behind the camera or outside the image is reported as not
judged.

## PNG decoder limits

The decoder reads PNGs with these properties:
- Colour type 2 (RGB) or 6 (RGBA).
- Bit depth 8.
- Not interlaced.
- All five filter types.

Any other format fails with a clear `PngError`, for example `unsupported bit depth 16` or
`interlaced (Adam7) PNGs are not supported`. Bytes after `IEND` are tolerated: the M1 mask
capture has 2043 of them. Masks are decoded in full. rgb frames are only validated (chunks,
CRCs, inflate length, filter bytes) and measured.

## Tests

```
C:\Python314\python.exe -I -B -m unittest discover -s tools/capture/tests -v
```

The tests take about 25 s. `tests/capture_fixtures.py` holds a pure-Python PNG writer and a
session builder. The builder's camera model is written independently of the checker: it is
a product of elementary rotation matrices. The tests cover:
- Round trips through every filter type.
- Rejection of unsupported and corrupt PNGs.
- The real M1 mask (`02-mask-capture-palette-exact.png`): it holds only background, floor and
  AGV, with 0 off-palette pixels.
- Every real PNG in `production/qa/evidence/`: each is decoded and re-filtered row by row
  back to the file's bytes.
- Camera conventions.
- One correct 160x90 session, which passes even with a 0 px margin.
- Failing variants: a missing label, one off-palette pixel, an AGV blob drawn away from its
  projection, no AGV in the mask, the AGV never in view, a wrong size, bad intrinsics, a
  missing key, a non-R7 palette, and a wrong span.
- CLI exit codes.
- One full 1280x720 x 50 session that must pass in under 60 s. That session uses a harsher
  Paeth/Sub/Average filter mix than UE writes.

Scratch sessions are written under `%TEMP%\m56checkers\` and deleted afterwards.
