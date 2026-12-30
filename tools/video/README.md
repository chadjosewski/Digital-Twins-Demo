# MP4 checker

`check_mp4.py` reads an MP4 by parsing its ISO-BMFF boxes directly, then checks the result
against **TR-video-001** (GDD `design/gdd/mini-warehouse-twin.md` R8). It uses the Python
standard library only, so ffprobe is not needed. Run every command from the repo root.

```
C:\Python314\python.exe -I -B tools/video/check_mp4.py <file.mp4> [--duration 60 --tol 0.5] [--width 1920 --height 1080] [--fps 30] [--codec avc1] [--no-audio] [--json OUT]
```

**TR-video-001 (M6 acceptance):**

```
C:\Python314\python.exe -I -B tools/video/check_mp4.py Saved/MovieRenders/<dir>/MiniWarehouseTwin_60s_1080p30.mp4 --duration 60 --tol 0.5 --width 1920 --height 1080 --fps 30 --codec avc1 --no-audio --json production/qa/evidence/<m6-dir>/check_mp4.json
```

The tool runs only the checks whose options you pass. It always prints a JSON summary, then
one `PASS`/`FAIL` line per requested check, then a `RESULT` line.

**Exit codes:**
- `0`: every requested check passed, or none was requested and the file parsed.
- `1`: a requested check failed.
- `2`: the file cannot be read, is not ISO-BMFF, has no `moov`, or has a box that runs past
  its parent.

## What it reads

The parser handles these box layouts:
- 32-bit and 64-bit (`largesize`) box sizes.
- Size 0, meaning the box runs to the end of the file.
- `moov` before or after `mdat`.
- Any number of `trak` boxes, in any order.

The summary includes the following:
- **Top level:** `ftyp` brands, the top-level box list (offset, size, 64-bit flag),
  `moov_before_mdat`, and `fragmented` (a `moof` is present).
- **Movie:** duration from `mvhd` (timescale, duration and seconds), plus the number of
  video and audio tracks.
- **Per track:**
  - `track_id`
  - handler (`vide`, `soun`, …) and handler name
  - `tkhd` width and height (16.16 fixed point, display size) and `tkhd` duration
  - `mdhd` timescale and duration
  - whether an edit list is present
  - the `stsd` sample-entry fourcc (`avc1`, `avc3`, `hvc1`, `mp4a`, …) and the coded width
    and height
  - the `avcC` profile, profile name and level (for example 100 `High`, level `3.1`)
  - audio channels and sample rate
  - the `stts` runs, the sample count (the frame count for video) and the `stsz` sample count
  - fps (`frames * timescale / total stts delta`) and whether the frame rate is constant

## Checks

| Option | Passes when | Proves |
|---|---|---|
| `--duration D --tol T` | `abs(mvhd duration - D) <= T`; T defaults to 0.5 | The movie is 60 s ±0.5 s. |
| `--width W`, `--height H` | the first video track's `tkhd` width or height equals W or H | The video displays at 1920x1080. |
| `--fps F` | `stts` frame rate is within ±0.01 of F | The video is 30 fps (1800 frames for 60 s), not 29.97 or 60. |
| `--codec C` | the first video track's sample-entry fourcc equals C | The video is H.264 (`avc1`). An `avc3` H.264 stream would need `--codec avc3`. |
| `--no-audio` | no track has handler `soun` | The render has audio turned off, as R8 specifies ("MP4 Encoder … audio off"). |

The video checks fail with "no video (vide) track" when the file has no video track. The
tool cannot verify that the file plays in a browser or what is on screen (the HUD and the
capture beat). Those parts of TR-video-001 still need a retained screenshot.

## Real fixture: M1 spike render

`production/qa/evidence/m1-spikes/04-mrq-render-2s-nvenc.mp4` has the same bytes as
`Saved/MovieRenders/Spike/LS_Spike_2s.mp4`. Read with this tool, it holds:
- **File layout:** `ftyp` (`mp42`), a `uuid` box, `mdat`, then `moov` (`moov` comes after
  `mdat`).
- **Movie duration:** 96255/48000 = 2.005 s. The audio track sets it; the video track alone
  is 2.000 s.
- **Track 1 (`vide`):** 1280x720 (not 1080p), `avc1`, High profile, level 3.1, 60 frames
  with an `stts` delta of 1000 at timescale 30000, so 30.000 fps.
- **Track 2 (`soun`):** `mp4a`, 48 kHz, 2 ch, 94 AAC frames, 2.005 s.

The M1 render therefore fails `--no-audio`. M6 must turn audio off in the MRG MP4 Encoder, or
it must accept and document the extra track.

## Rendering the 60 s video

`render_twin_demo.py` renders `LS_TwinDemo_60s` through the **legacy Movie Render Queue**
job with the PIE executor, which is the path proven in the M1 spike. It runs inside the
editor with `Lvl_Warehouse` open. You can start it from the editor's Python console or
through Nwiro `execute_python`:

```python
import os, runpy
os.environ["TWIN_RENDER_CONFIG"] = r"C:/somewhere/render_A.json"   # optional overrides
runpy.run_path(r"D:/_Repos/mini-warehouse-twin/tools/video/render_twin_demo.py", run_name="__main__")
```

**Parameters.** All parameters are in the `CONFIG` block at the top of the script. A JSON
file named by the environment variable `TWIN_RENDER_CONFIG` can override any of the keys;
an unknown key is an error. Example override files:

- Render A: `{"tag": "A", "jpg": true}`
- Render B: `{"tag": "B"}`
- Thumbnail: `{"tag": "thumb", "start_frame": 780, "end_frame": 781, "mp4": false, "png": true}`

| Key | Default | Meaning |
|---|---|---|
| `tag` | `A` | Output sub-folder, job name and the ShowDirector `PoseLogTag` |
| `sequence`, `map` | `LS_TwinDemo_60s`, `Lvl_Warehouse` | The job's sequence and map. The editor world must be this map. |
| `output_root`, `file_name` | `Saved/MovieRenders/TwinDemo`, `MiniWarehouseTwin_60s_1080p30` | Output goes to `<project>/<output_root>/<tag>/<file_name>.mp4`. Images are named `<file_name>.<frame>.jpeg` or `.png`. |
| `width`, `height`, `fps` | 1920, 1080, 30 | Output resolution and custom output frame rate |
| `start_frame`, `end_frame` | `null` | A custom range in display frames, end exclusive. `null` uses the sequence's playback range, [0, 1800). |
| `mp4`, `mp4_crf`, `mp4_include_audio` | true, 18, false | MP4 encoder: H.264, Quality rate control, CRF 18, no audio track |
| `jpg`, `png` | false | Adds an image-sequence output to the same job |
| `render_warm_up_count`, `engine_warm_up_count` | 32, 0 | Anti-aliasing setting: warm-up frames at the start of the shot |
| `feed_director_label`, `show_director_label` | `FeedDirector`, `ShowDirector` | Level actors, by outliner label |
| `render_feed_mode`, `replay_start_t` | `CSV_SEQUENCER`, 540 | Instance values set for the render |
| `restore_feed_mode`, `restore_pose_log_tag` | `MQTT`, `pie` | Instance values written back afterwards |

**What it does.**
1. It refuses to start while `MoviePipelineQueueSubsystem.is_rendering()` is true, while
   PIE runs, when the sequence does not load, or when the editor world is not the job's map.
   Each of these would otherwise open a modal dialog or abort the running render.
2. It sets FeedDirector `FeedMode = CsvSequencer` and `ReplayStartT = 540`, and ShowDirector
   `PoseLogTag = <tag>`, on the editor-world instances. MRQ's PIE executor duplicates the
   editor world, so these unsaved values apply to the render.
3. It builds one transient job with these settings: Output, Anti-Aliasing (warm-up),
   Deferred pass, **Widget Renderer** (composites the UMG HUD and captions), MP4 encoder,
   and optionally JPG/PNG. It does not add a Game Overrides setting, so the level-placed
   FeedDirector still spawns the HUD.
4. It renders with `MoviePipelinePIEExecutor` and logs `TWIN_RENDER_STARTED tag=<tag>`.
   The call is asynchronous and returns at once.
5. When the executor finishes, it restores `FeedMode = Mqtt`, `ReplayStartT` and
   `PoseLogTag = pie`. It then logs `TWIN_RENDER_FINISHED tag=<tag> success=<bool> wall_s=<s>`.
   Errors are logged as `TWIN_RENDER_ERROR`.

**Done means** that `is_rendering()` is false **and** the `TWIN_RENDER_FINISHED` line for
your tag is in `Saved/Logs/SAS_DT_Demo.log`. Do not judge completion by the MP4's size: the
`moov` box is written last.

**Restoring by hand.** If a render was aborted, run the restore yourself:

```python
g = runpy.run_path(r"D:/_Repos/mini-warehouse-twin/tools/video/render_twin_demo.py", run_name="twin_render_lib")
g["restore"]()
```

Both the restore and the finish callback dirty `Lvl_Warehouse`, so save the level afterwards.

**Side effects of a full render:**
- ShowDirector writes the pose log `Saved/VideoChecks/poses_<tag>_<unix>.csv`, which
  TR-video-002 compares between two renders.
- The capture beat writes a 50-frame session to `Saved/SyntheticData/`.

**Deviations from GDD R8:**
- The renders use this legacy MRQ job, not the Movie Render Graph `MRG_TwinDemo`.
- The script forces CsvSequencer, not the director. A render started by hand from the MRQ
  UI needs `FeedMode = CsvSequencer` set on the FeedDirector instance first.

## Tests

```
C:\Python314\python.exe -I -B -m unittest discover -s tools/video/tests -v
```

The tests cover:
- **The real M1 render:** duration, size, codec and profile, frame count, fps and box
  layout. `--no-audio` fails because of the AAC track, and the TR-video-001 values fail on
  duration and size.
- **Synthetic MP4s built in the test:**
  - A minimal `ftyp` + `moov` with an `avc1` track; at 60 s and 1080p30 it passes every
    TR-video-001 check.
  - A 64-bit `mdat` placed before `moov`.
  - Version-1 boxes with 64-bit durations.
  - A last box of size 0.
  - An audio track listed before the video track.
  - Wrong duration, size, fps and an `hvc1` codec.
  - JSON output.
  - Unreadable input files (exit 2).

Scratch files are written under `%TEMP%\m56checkers\`.
