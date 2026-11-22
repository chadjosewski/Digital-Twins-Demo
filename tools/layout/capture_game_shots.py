"""Game-view screenshots inside a -game session (test tooling for build_layout.py).

Launch the level in -game and run this through the console:
    UnrealEditor.exe <uproject> <map> -game -windowed -ResX=1920 -ResY=1080 -nosplash -nosound
        -ExecCmds="py <abs>/tools/layout/capture_game_shots.py <abs spec.json>"

spec.json: {"map": "/Game/.../Lvl_X.Lvl_X", "res": [1920, 1080], "warmup_s": 15, "settle_s": 4,
            "pre_cmds": ["r.ScreenPercentage 100"], "status": "<abs status.json>", "quit": true,
            "shots": [{"file": "<abs png>", "view_tag": null | "<actor tag>", "exposure_bias": null | float}]}
Each shot optionally switches the view target to the first actor with view_tag and/or overrides the
exposure bias of the TwinLayout PostProcessVolume, waits settle_s, then runs HighResShot. A Slate
post-tick callback drives the sequence, so the level keeps rendering (Lumen converges) in between.
"""

import json
import os
import sys
import time

import unreal

SPEC = json.load(open(sys.argv[-1], "r", encoding="utf-8"))
STATE = {"t0": time.time(), "phase": "warmup", "t": time.time(), "i": 0, "log": [], "handle": None, "size": -1}


def _world():
    return unreal.find_object(None, SPEC["map"])


def _cmd(text):
    unreal.SystemLibrary.execute_console_command(_world(), text)


def _note(msg):
    STATE["log"].append("%.1fs %s" % (time.time() - STATE["t0"], msg))
    unreal.log("TWIN_SHOTS " + msg)


def _setup(shot):
    w = _world()
    if shot.get("view_tag"):
        found = unreal.GameplayStatics.get_all_actors_with_tag(w, shot["view_tag"])
        pc = unreal.GameplayStatics.get_player_controller(w, 0)
        if found and pc:
            pc.set_view_target_with_blend(found[0], 0.0)
            _note("view target -> %s" % found[0].get_name())
        else:
            _note("view tag %s not found (pc=%s)" % (shot["view_tag"], pc))
    if shot.get("exposure_bias") is not None:
        for v in unreal.GameplayStatics.get_all_actors_with_tag(w, "TwinLayout"):
            if isinstance(v, unreal.PostProcessVolume):
                s = v.get_editor_property("settings")
                s.set_editor_property("auto_exposure_bias", float(shot["exposure_bias"]))
                v.set_editor_property("settings", s)
                _note("exposure bias -> %s" % shot["exposure_bias"])


def _done_file(path):
    for p in (path, path + ".png"):
        if os.path.exists(p):
            return p
    return None


def _finish():
    status = {"log": STATE["log"], "shots": SPEC["shots"]}
    if SPEC.get("status"):
        with open(SPEC["status"], "w", encoding="utf-8") as f:
            json.dump(status, f, indent=1)
    if STATE["handle"] is not None:
        unreal.unregister_slate_post_tick_callback(STATE["handle"])
        STATE["handle"] = None
    if SPEC.get("quit", True):
        _cmd("quit")


def _tick(_dt):
    now = time.time()
    shots = SPEC["shots"]
    try:
        if STATE["phase"] == "warmup":
            if now - STATE["t0"] >= SPEC.get("warmup_s", 15):
                for c in SPEC.get("pre_cmds", []):
                    _cmd(c)
                STATE["phase"] = "setup"
        elif STATE["phase"] == "setup":
            shot = shots[STATE["i"]]
            for p in (shot["file"], shot["file"] + ".png"):
                if os.path.exists(p):
                    os.remove(p)
            _setup(shot)
            STATE["phase"], STATE["t"] = "settle", now
        elif STATE["phase"] == "settle":
            if now - STATE["t"] >= SPEC.get("settle_s", 4):
                rx, ry = SPEC.get("res", [1920, 1080])
                _cmd("HighResShot %dx%d filename=%s" % (rx, ry, shots[STATE["i"]]["file"]))
                STATE["phase"], STATE["t"], STATE["size"] = "wait", now, -1
        elif STATE["phase"] == "wait":
            shot = shots[STATE["i"]]
            path = _done_file(shot["file"])
            size = os.path.getsize(path) if path else -1
            if path and size > 0 and size == STATE["size"]:
                shot["written"] = path
                _note("wrote %s (%d bytes)" % (path, size))
                STATE["i"] += 1
                STATE["phase"] = "setup" if STATE["i"] < len(shots) else "done"
            elif now - STATE["t"] > SPEC.get("shot_timeout_s", 30):
                _note("timeout waiting for %s" % shot["file"])
                STATE["i"] += 1
                STATE["phase"] = "setup" if STATE["i"] < len(shots) else "done"
            STATE["size"] = size
        elif STATE["phase"] == "done":
            STATE["phase"] = "quit"
            _finish()
    except Exception as e:  # never leave the game running headless-ish forever
        _note("error %r" % (e,))
        STATE["phase"] = "quit"
        _finish()


_note("capture_game_shots armed for %d shots on %s" % (len(SPEC["shots"]), SPEC["map"]))
STATE["handle"] = unreal.register_slate_post_tick_callback(_tick)
