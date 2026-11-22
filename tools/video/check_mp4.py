#!/usr/bin/env python3
"""Inspect an MP4 (ISO-BMFF) file and check it against TR-video-001.

GDD: design/gdd/mini-warehouse-twin.md, R8 (60-second video), acceptance
criterion TR-video-001 (60 s +-0.5 s, 1920x1080, H.264, no audio expected).

Standard library only (no ffprobe). Boxes are parsed directly: 32- and 64-bit
box sizes, size 0 (to end of file), moov before or after mdat, any number of
tracks.

Usage:
    python -I -B tools/video/check_mp4.py <file.mp4> [--duration 60 --tol 0.5]
        [--width 1920 --height 1080] [--fps 30] [--codec avc1] [--no-audio]
        [--json OUT]

Only the checks whose options are given are run. Exit codes: 0 every requested
check passed (or none requested and the file parsed), 1 a check failed,
2 the file is unreadable or not a usable MP4.
"""

import argparse
import json
import os
import struct
import sys

CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"edts"}
VIDEO_ENTRIES = {"avc1", "avc3", "hvc1", "hev1", "av01", "vp09", "mp4v", "dvh1", "dvhe"}
AVC_PROFILES = {66: "Baseline", 77: "Main", 88: "Extended", 100: "High", 110: "High 10",
                122: "High 4:2:2", 244: "High 4:4:4 Predictive"}
FPS_TOL = 0.01


class Mp4Error(Exception):
    """The file is not an ISO-BMFF file this tool can read."""


def _fourcc(b):
    return b.decode("latin-1")


def iter_boxes_file(f, start, end):
    """Yield (type, offset, header_len, size) for boxes in [start, end) of a file."""
    off = start
    while off + 8 <= end:
        f.seek(off)
        hdr = f.read(8)
        if len(hdr) < 8:
            raise Mp4Error("truncated box header at byte %d" % off)
        size, btype = struct.unpack(">I4s", hdr)
        hlen = 8
        if size == 1:
            ext = f.read(8)
            if len(ext) < 8:
                raise Mp4Error("truncated 64-bit box size at byte %d" % off)
            size, = struct.unpack(">Q", ext)
            hlen = 16
        elif size == 0:
            size = end - off
        if size < hlen or off + size > end:
            raise Mp4Error("box %r at byte %d has size %d, overruns its parent (ends at %d)"
                           % (_fourcc(btype), off, size, end))
        yield btype, off, hlen, size
        off += size


def iter_boxes(buf, start, end):
    """Same as iter_boxes_file, over an in-memory buffer."""
    off = start
    while off + 8 <= end:
        size, btype = struct.unpack_from(">I4s", buf, off)
        hlen = 8
        if size == 1:
            if off + 16 > end:
                raise Mp4Error("truncated 64-bit box size in %r" % _fourcc(btype))
            size, = struct.unpack_from(">Q", buf, off + 8)
            hlen = 16
        elif size == 0:
            size = end - off
        if size < hlen or off + size > end:
            raise Mp4Error("box %r at moov offset %d has size %d, overruns its parent"
                           % (_fourcc(btype), off, size))
        yield btype, off + hlen, off + size
        off += size


def _children(buf, start, end):
    """dict fourcc -> list of (payload_start, payload_end)."""
    out = {}
    for btype, ps, pe in iter_boxes(buf, start, end):
        out.setdefault(btype, []).append((ps, pe))
    return out


def _first(kids, btype):
    lst = kids.get(btype)
    return lst[0] if lst else None


def parse_mvhd(buf, ps):
    version = buf[ps]
    if version == 1:
        timescale, duration = struct.unpack_from(">IQ", buf, ps + 4 + 16)
    else:
        timescale, duration = struct.unpack_from(">II", buf, ps + 4 + 8)
    return {"version": version, "timescale": timescale, "duration": duration,
            "duration_s": duration / timescale if timescale else None}


def parse_tkhd(buf, ps):
    version = buf[ps]
    if version == 1:
        track_id, = struct.unpack_from(">I", buf, ps + 4 + 16)
        duration, = struct.unpack_from(">Q", buf, ps + 4 + 24)
        rest = ps + 4 + 32
    else:
        track_id, = struct.unpack_from(">I", buf, ps + 4 + 8)
        duration, = struct.unpack_from(">I", buf, ps + 4 + 16)
        rest = ps + 4 + 20
    # reserved 8, layer 2, alternate_group 2, volume 2, reserved 2, matrix 36
    width, height = struct.unpack_from(">II", buf, rest + 8 + 8 + 36)
    return {"track_id": track_id, "duration": duration,
            "width": width / 65536.0, "height": height / 65536.0}


def parse_mdhd(buf, ps):
    version = buf[ps]
    if version == 1:
        timescale, duration = struct.unpack_from(">IQ", buf, ps + 4 + 16)
    else:
        timescale, duration = struct.unpack_from(">II", buf, ps + 4 + 8)
    return {"timescale": timescale, "duration": duration,
            "duration_s": duration / timescale if timescale else None}


def parse_hdlr(buf, ps, pe):
    handler = _fourcc(buf[ps + 8:ps + 12])
    name = bytes(buf[ps + 24:pe]).split(b"\0", 1)[0].decode("utf-8", "replace")
    return handler, name


def parse_stsd(buf, ps, pe):
    """Return a list of sample-entry dicts (fourcc plus codec details we know)."""
    count, = struct.unpack_from(">I", buf, ps + 4)
    entries = []
    for btype, es, ee in iter_boxes(buf, ps + 8, pe):
        e = {"fourcc": _fourcc(btype)}
        if e["fourcc"] in VIDEO_ENTRIES and ee - es >= 78:
            # SampleEntry 8 + VisualSampleEntry 70; width/height at +24/+26.
            e["width"], e["height"] = struct.unpack_from(">HH", buf, es + 24)
            for ctype, cs, ce in iter_boxes(buf, es + 78, ee):
                if ctype == b"avcC" and ce - cs >= 4:
                    prof, compat, level = buf[cs + 1], buf[cs + 2], buf[cs + 3]
                    e["avcC"] = {"profile": prof, "profile_name": AVC_PROFILES.get(prof, "unknown"),
                                 "constraint_flags": compat, "level": level,
                                 "level_str": "%d.%d" % divmod(level, 10)}
        elif e["fourcc"] in ("mp4a", "ac-3", "ec-3", "Opus", "alac", "fLaC", "lpcm", "sowt",
                             "twos") and ee - es >= 28:
            e["channels"], e["sample_size"] = struct.unpack_from(">HH", buf, es + 16)
            e["sample_rate"] = struct.unpack_from(">I", buf, es + 24)[0] >> 16
        entries.append(e)
    if len(entries) != count:
        entries.append({"warning": "stsd entry_count %d but %d entries parsed" % (count, len(entries))})
    return entries


def parse_stts(buf, ps):
    n, = struct.unpack_from(">I", buf, ps + 4)
    runs = [struct.unpack_from(">II", buf, ps + 8 + 8 * i) for i in range(n)]
    return runs


def parse_trak(buf, ps, pe, movie_timescale):
    kids = _children(buf, ps, pe)
    t = {}
    tk = _first(kids, b"tkhd")
    if tk:
        th = parse_tkhd(buf, tk[0])
        t.update(track_id=th["track_id"], tkhd_width=th["width"], tkhd_height=th["height"],
                 tkhd_duration_s=th["duration"] / movie_timescale if movie_timescale else None)
    t["edit_list"] = b"edts" in kids
    md = _first(kids, b"mdia")
    if not md:
        return t
    mk = _children(buf, *md)
    if _first(mk, b"mdhd"):
        mh = parse_mdhd(buf, _first(mk, b"mdhd")[0])
        t.update(timescale=mh["timescale"], media_duration=mh["duration"],
                 media_duration_s=mh["duration_s"])
    if _first(mk, b"hdlr"):
        t["handler"], t["handler_name"] = parse_hdlr(buf, *_first(mk, b"hdlr"))
    mi = _first(mk, b"minf")
    st = _first(_children(buf, *mi), b"stbl") if mi else None
    if not st:
        return t
    sk = _children(buf, *st)
    if _first(sk, b"stsd"):
        entries = parse_stsd(buf, *_first(sk, b"stsd"))
        t["sample_entries"] = entries
        if entries and "fourcc" in entries[0]:
            first = entries[0]
            t["codec"] = first["fourcc"]
            for k in ("width", "height", "avcC", "channels", "sample_rate"):
                if k in first:
                    t["entry_" + k if k in ("width", "height") else k] = first[k]
    if _first(sk, b"stts"):
        runs = parse_stts(buf, _first(sk, b"stts")[0])
        samples = sum(c for c, _d in runs)
        total = sum(c * d for c, d in runs)
        t["stts_runs"] = [list(r) for r in runs[:8]] + ([["..."]] if len(runs) > 8 else [])
        t["sample_count"] = samples
        t["stts_duration_s"] = total / t["timescale"] if t.get("timescale") else None
        if t.get("handler") == "vide":
            t["frame_count"] = samples
            t["fps"] = samples * t["timescale"] / total if total and t.get("timescale") else None
            t["constant_frame_rate"] = len(runs) == 1
    if _first(sk, b"stsz"):
        ss = _first(sk, b"stsz")[0]
        t["stsz_sample_count"] = struct.unpack_from(">I", buf, ss + 8)[0]
    return t


def inspect(path):
    """Parse an MP4 file and return the summary dict. Raises Mp4Error / OSError."""
    size = os.path.getsize(path)
    top, moov_buf, ftyp = [], None, None
    with open(path, "rb") as f:
        for btype, off, hlen, bsize in iter_boxes_file(f, 0, size):
            top.append({"type": _fourcc(btype), "offset": off, "size": bsize,
                        "largesize": hlen == 16})
            if btype == b"ftyp":
                f.seek(off + hlen)
                body = f.read(bsize - hlen)
                ftyp = {"major_brand": _fourcc(body[:4]),
                        "minor_version": struct.unpack(">I", body[4:8])[0] if len(body) >= 8 else None,
                        "compatible_brands": [_fourcc(body[i:i + 4])
                                              for i in range(8, len(body) - 3, 4)]}
            elif btype == b"moov":
                if moov_buf is not None:
                    raise Mp4Error("more than one moov box")
                f.seek(off + hlen)
                moov_buf = f.read(bsize - hlen)
    if not top or top[0]["type"] not in ("ftyp", "styp"):
        raise Mp4Error("not an ISO-BMFF/MP4 file (first box is %r)"
                       % (top[0]["type"] if top else None))
    if moov_buf is None:
        raise Mp4Error("no moov box (incomplete or fragmented-only file)")
    types = [b["type"] for b in top]
    kids = _children(moov_buf, 0, len(moov_buf))
    mv = _first(kids, b"mvhd")
    if not mv:
        raise Mp4Error("moov has no mvhd")
    mvhd = parse_mvhd(moov_buf, mv[0])
    tracks = [parse_trak(moov_buf, ps, pe, mvhd["timescale"]) for ps, pe in kids.get(b"trak", [])]
    first_mdat = types.index("mdat") if "mdat" in types else None
    return {
        "file": os.path.abspath(path), "file_size": size, "ftyp": ftyp,
        "top_level": top,
        "moov_before_mdat": first_mdat is None or types.index("moov") < first_mdat,
        "fragmented": "moof" in types,
        "movie_timescale": mvhd["timescale"], "movie_duration": mvhd["duration"],
        "duration_s": mvhd["duration_s"],
        "tracks": tracks,
        "video_tracks": sum(1 for t in tracks if t.get("handler") == "vide"),
        "audio_tracks": sum(1 for t in tracks if t.get("handler") == "soun"),
    }


def run_checks(summary, duration=None, tol=0.5, width=None, height=None, fps=None,
               codec=None, no_audio=False):
    """Evaluate the requested checks. Returns a list of {name, ok, detail}."""
    checks = []
    video = next((t for t in summary["tracks"] if t.get("handler") == "vide"), None)

    def need_video(name):
        if video is None:
            checks.append({"name": name, "ok": False, "detail": "no video (vide) track"})
            return False
        return True

    if duration is not None:
        d = summary["duration_s"]
        ok = d is not None and abs(d - duration) <= tol
        checks.append({"name": "duration", "ok": ok,
                       "detail": "movie %.3f s (mvhd %d/%d), expected %g +- %g s"
                                 % (d or 0.0, summary["movie_duration"],
                                    summary["movie_timescale"], duration, tol)})
    if width is not None and need_video("width"):
        w = video.get("tkhd_width")
        checks.append({"name": "width", "ok": w == width,
                       "detail": "video tkhd width %g, expected %d" % (w or 0, width)})
    if height is not None and need_video("height"):
        h = video.get("tkhd_height")
        checks.append({"name": "height", "ok": h == height,
                       "detail": "video tkhd height %g, expected %d" % (h or 0, height)})
    if fps is not None and need_video("fps"):
        f = video.get("fps")
        checks.append({"name": "fps", "ok": f is not None and abs(f - fps) <= FPS_TOL,
                       "detail": "%s frames over %.4f s = %.3f fps (stts), expected %g +- %g"
                                 % (video.get("frame_count"), video.get("stts_duration_s") or 0,
                                    f or 0.0, fps, FPS_TOL)})
    if codec is not None and need_video("codec"):
        c = video.get("codec")
        avc = video.get("avcC")
        extra = (" (avcC profile %d %s, level %s)" % (avc["profile"], avc["profile_name"],
                                                     avc["level_str"])) if avc else ""
        checks.append({"name": "codec", "ok": c == codec,
                       "detail": "video sample entry %r%s, expected %r" % (c, extra, codec)})
    if no_audio:
        audio = [t for t in summary["tracks"] if t.get("handler") == "soun"]
        detail = "%d audio track(s)" % len(audio)
        if audio:
            a = audio[0]
            detail += ": track %s %s %s Hz %s ch, %.3f s" % (
                a.get("track_id"), a.get("codec"), a.get("sample_rate"), a.get("channels"),
                a.get("media_duration_s") or 0.0)
        checks.append({"name": "no_audio", "ok": not audio, "detail": detail + ", expected none"})
    return checks


def main(argv=None):
    ap = argparse.ArgumentParser(description="Parse an MP4 and check it (TR-video-001).")
    ap.add_argument("file")
    ap.add_argument("--duration", type=float, help="expected movie duration, s")
    ap.add_argument("--tol", type=float, default=0.5, help="duration tolerance, s (default 0.5)")
    ap.add_argument("--width", type=int, help="expected video width (tkhd)")
    ap.add_argument("--height", type=int, help="expected video height (tkhd)")
    ap.add_argument("--fps", type=float, help="expected frame rate (stts), +-%g" % FPS_TOL)
    ap.add_argument("--codec", help="expected video sample entry fourcc, e.g. avc1")
    ap.add_argument("--no-audio", action="store_true", help="require no soun track")
    ap.add_argument("--json", metavar="OUT", help="write summary + checks as JSON")
    args = ap.parse_args(argv)
    try:
        summary = inspect(args.file)
    except (OSError, Mp4Error, struct.error) as exc:
        print("check_mp4: cannot read %s: %s" % (args.file, exc), file=sys.stderr)
        return 2
    checks = run_checks(summary, args.duration, args.tol, args.width, args.height,
                        args.fps, args.codec, args.no_audio)
    ok = all(c["ok"] for c in checks)
    print(json.dumps(summary, indent=2))
    for c in checks:
        print("%s %-9s %s" % ("PASS" if c["ok"] else "FAIL", c["name"], c["detail"]))
    print("RESULT %s (%d/%d requested checks passed)"
          % ("PASS" if ok else "FAIL", sum(c["ok"] for c in checks), len(checks)))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump({"ok": ok, "summary": summary, "checks": checks}, f, indent=2)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
