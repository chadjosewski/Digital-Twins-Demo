"""Render LS_TwinDemo_60s through the legacy Movie Render Queue (PIE executor).

Runs INSIDE the Unreal Editor (Python), with Lvl_Warehouse open in the editor.
See tools/video/README.md, section "Rendering the 60 s video".

    import os, runpy
    os.environ["TWIN_RENDER_CONFIG"] = r"C:/path/to/render_A.json"   # optional
    runpy.run_path(r"D:/_Repos/mini-warehouse-twin/tools/video/render_twin_demo.py", run_name="__main__")

Every parameter lives in CONFIG below. A JSON file named by the environment
variable TWIN_RENDER_CONFIG overrides any subset of the keys (unknown keys are
an error). The render is asynchronous: main() returns at once and logs
"TWIN_RENDER_STARTED tag=<tag>"; when the executor finishes the script restores
the FeedDirector / ShowDirector instance values and logs
"TWIN_RENDER_FINISHED tag=<tag> success=<bool> wall_s=<seconds>".

Run restore() by hand (for example after an aborted render):

    g = runpy.run_path(r"D:/_Repos/mini-warehouse-twin/tools/video/render_twin_demo.py", run_name="twin_render_lib")
    g["restore"]()

restore() and the finish callback change instance values in the editor world,
which dirties Lvl_Warehouse: save the level afterwards.
"""

import json
import os
import sys
import time
import types

import unreal

CONFIG_ENV_VAR = "TWIN_RENDER_CONFIG"

# --------------------------------------------------------------------------- CONFIG
CONFIG = {
    # Render identity: output folder name, job name and ShowDirector pose-log tag.
    "tag": "A",
    # Assets.
    "sequence": "/Game/Twin/Cinematics/LS_TwinDemo_60s.LS_TwinDemo_60s",
    "map": "/Game/Twin/Maps/Lvl_Warehouse.Lvl_Warehouse",
    # Output: <project>/<output_root>/<tag>/<file_name>.mp4 (images: <file_name>.<frame>.<ext>).
    "output_root": "Saved/MovieRenders/TwinDemo",
    "file_name": "MiniWarehouseTwin_60s_1080p30",
    "width": 1920,
    "height": 1080,
    "fps": 30,
    # Frame range in display frames, end exclusive. null = the sequence's playback range.
    "start_frame": None,
    "end_frame": None,
    # Outputs.
    "mp4": True,
    "mp4_crf": 18,
    "mp4_include_audio": False,
    "jpg": False,
    "png": False,
    # Warm-up (MoviePipelineAntiAliasingSetting).
    "render_warm_up_count": 32,
    "engine_warm_up_count": 0,
    # Level actors (by outliner label) and the values forced for the render.
    "feed_director_label": "FeedDirector",
    "show_director_label": "ShowDirector",
    "render_feed_mode": "CSV_SEQUENCER",
    "replay_start_t": 540.0,
    # Values written back when the render finishes (or by restore()).
    "restore_feed_mode": "MQTT",
    "restore_pose_log_tag": "pie",
}

STATE_MODULE = "twin_render_state"  # sys.modules entry that keeps executor/callback alive


# --------------------------------------------------------------------------- helpers
def load_config():
    """Return CONFIG updated with the JSON file named by TWIN_RENDER_CONFIG (if set)."""
    cfg = dict(CONFIG)
    path = os.environ.get(CONFIG_ENV_VAR, "").strip()
    if path:
        with open(path, "r", encoding="utf-8") as fh:
            override = json.load(fh)
        unknown = sorted(set(override) - set(CONFIG))
        if unknown:
            raise ValueError("unknown config keys in %s: %s" % (path, unknown))
        cfg.update(override)
    return cfg


def _log(msg):
    unreal.log("TWIN_RENDER " + msg)


def _state():
    mod = sys.modules.get(STATE_MODULE)
    if mod is None:
        mod = types.ModuleType(STATE_MODULE)
        mod.executor = None
        mod.callbacks = None
        mod.cfg = None
        mod.t0 = None
        sys.modules[STATE_MODULE] = mod
    return mod


def _editor_world():
    return unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()


def _find_actor(world, label):
    found = [a for a in unreal.GameplayStatics.get_all_actors_of_class(world, unreal.Actor)
             if a.get_actor_label() == label]
    if len(found) != 1:
        raise RuntimeError("expected exactly one actor labelled %r, found %d" % (label, len(found)))
    return found[0]


def _feed_mode_value(director, name):
    enum_type = type(director.get_editor_property("FeedMode"))
    value = getattr(enum_type, name, None)
    if value is None:
        raise ValueError("FeedMode has no member %r" % name)
    return value


def apply_instance_values(cfg, feed_mode, pose_log_tag, replay_start_t=None):
    """Set FeedMode (+ ReplayStartT) on the FeedDirector and PoseLogTag on the ShowDirector."""
    world = _editor_world()
    feed = _find_actor(world, cfg["feed_director_label"])
    show = _find_actor(world, cfg["show_director_label"])
    feed.set_editor_property("FeedMode", _feed_mode_value(feed, feed_mode))
    if replay_start_t is not None:
        feed.set_editor_property("ReplayStartT", float(replay_start_t))
    show.set_editor_property("PoseLogTag", pose_log_tag)
    return (str(feed.get_editor_property("FeedMode")),
            feed.get_editor_property("ReplayStartT"),
            str(show.get_editor_property("PoseLogTag")))


def restore(cfg=None):
    """Put the instance values back to the editor defaults (FeedMode Mqtt, PoseLogTag pie)."""
    cfg = cfg or load_config()
    values = apply_instance_values(cfg, cfg["restore_feed_mode"], cfg["restore_pose_log_tag"],
                                   cfg["replay_start_t"])
    _log("restored FeedMode=%s ReplayStartT=%s PoseLogTag=%s" % values)
    return values


def _output_dir(cfg):
    root = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())
    return os.path.normpath(os.path.join(root, cfg["output_root"], cfg["tag"])).replace("\\", "/")


def _build_job(cfg, mqs):
    queue = mqs.get_queue()
    queue.delete_all_jobs()
    job = queue.allocate_new_job(unreal.MoviePipelineExecutorJob)
    job.set_editor_property("job_name", "TwinDemo_%s" % cfg["tag"])
    job.set_editor_property("sequence", unreal.SoftObjectPath(cfg["sequence"]))
    job.set_editor_property("map", unreal.SoftObjectPath(cfg["map"]))
    conf = job.get_configuration()

    out = conf.find_or_add_setting_by_class(unreal.MoviePipelineOutputSetting)
    out.set_editor_property("output_directory", unreal.DirectoryPath(path=_output_dir(cfg)))
    out.set_editor_property("output_resolution", unreal.IntPoint(int(cfg["width"]), int(cfg["height"])))
    # "{frame_number}" numbers image files; the MP4 writer strips it (and the trailing dot).
    out.set_editor_property("file_name_format", cfg["file_name"] + ".{frame_number}")
    out.set_editor_property("use_custom_frame_rate", True)
    out.set_editor_property("output_frame_rate", unreal.FrameRate(int(cfg["fps"]), 1))
    out.set_editor_property("override_existing_output", True)
    custom = cfg["start_frame"] is not None or cfg["end_frame"] is not None
    out.set_editor_property("use_custom_playback_range", custom)
    if custom:
        seq = unreal.load_asset(cfg["sequence"])
        start = seq.get_playback_start() if cfg["start_frame"] is None else int(cfg["start_frame"])
        end = seq.get_playback_end() if cfg["end_frame"] is None else int(cfg["end_frame"])
        out.set_editor_property("custom_start_frame", start)
        out.set_editor_property("custom_end_frame", end)

    aa = conf.find_or_add_setting_by_class(unreal.MoviePipelineAntiAliasingSetting)
    aa.set_editor_property("render_warm_up_count", int(cfg["render_warm_up_count"]))
    aa.set_editor_property("engine_warm_up_count", int(cfg["engine_warm_up_count"]))

    conf.find_or_add_setting_by_class(unreal.MoviePipelineDeferredPassBase)
    conf.find_or_add_setting_by_class(unreal.MoviePipelineWidgetRenderer)  # composites the UMG HUD

    if cfg["mp4"]:
        mp4 = conf.find_or_add_setting_by_class(unreal.MoviePipelineMP4EncoderOutput)
        mp4.set_editor_property("include_audio", bool(cfg["mp4_include_audio"]))
        mp4.set_editor_property("encoding_rate_control", unreal.MoviePipelineMP4EncodeRateControlMode.QUALITY)
        mp4.set_editor_property("constant_rate_factor", int(cfg["mp4_crf"]))
    if cfg["jpg"]:
        conf.find_or_add_setting_by_class(unreal.MoviePipelineImageSequenceOutput_JPG)
    if cfg["png"]:
        conf.find_or_add_setting_by_class(unreal.MoviePipelineImageSequenceOutput_PNG)
    if not (cfg["mp4"] or cfg["jpg"] or cfg["png"]):
        raise ValueError("no output selected (mp4/jpg/png all false)")
    return job


# --------------------------------------------------------------------------- main
def main():
    cfg = load_config()
    tag = cfg["tag"]
    mqs = unreal.get_editor_subsystem(unreal.MoviePipelineQueueSubsystem)

    # Guards: each of these would otherwise open a modal dialog or abort a running render.
    if mqs.is_rendering():
        raise RuntimeError("a render is already running; refusing to start tag=%s" % tag)
    if unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_game_world() is not None:
        raise RuntimeError("PIE is running; stop it before rendering")
    if unreal.load_asset(cfg["sequence"]) is None:
        raise RuntimeError("sequence does not load: %s" % cfg["sequence"])
    world_pkg = _editor_world().get_outermost().get_name()
    map_pkg = cfg["map"].split(".")[0]
    if world_pkg != map_pkg:
        raise RuntimeError("editor world is %s, job map is %s; open the map first" % (world_pkg, map_pkg))

    # Renders never use live MQTT (GDD Edge Cases): force CsvSequencer on the instance.
    # MRQ's PIE executor duplicates the editor world, so these unsaved values apply to the render.
    values = apply_instance_values(cfg, cfg["render_feed_mode"], tag, cfg["replay_start_t"])
    _log("render values FeedMode=%s ReplayStartT=%s PoseLogTag=%s" % values)

    try:
        _build_job(cfg, mqs)
        executor = mqs.render_queue_with_executor(unreal.MoviePipelinePIEExecutor)
        if executor is None:
            raise RuntimeError("render_queue_with_executor returned None")
    except Exception:
        restore(cfg)
        raise

    st = _state()
    st.cfg = cfg
    st.t0 = time.time()

    def on_finished(executor_, success):
        wall = time.time() - (st.t0 or time.time())
        try:
            restore(st.cfg)
        finally:
            unreal.log("TWIN_RENDER_FINISHED tag=%s success=%s wall_s=%.1f" % (st.cfg["tag"], bool(success), wall))

    def on_errored(executor_, pipeline, is_fatal, error_text):
        unreal.log_error("TWIN_RENDER_ERROR tag=%s fatal=%s %s" % (st.cfg["tag"], is_fatal, error_text))

    st.executor = executor
    st.callbacks = (on_finished, on_errored)
    executor.on_executor_finished_delegate.add_callable_unique(on_finished)
    executor.on_executor_errored_delegate.add_callable_unique(on_errored)
    unreal.log("TWIN_RENDER_STARTED tag=%s out=%s" % (tag, _output_dir(cfg)))
    return executor


if __name__ == "__main__":
    main()
