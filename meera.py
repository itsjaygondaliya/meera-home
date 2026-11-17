#!/usr/bin/env python3
"""MEERA - Multi-project Event Echo & Reminder Assistant"""

import atexit
import fcntl
import glob
import hashlib
import json
import os
import random
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime

MEERA_DIR = os.path.dirname(os.path.realpath(__file__))
STATE_DIR = os.path.expanduser("~/.meera")
USER_CONFIG_PATH = os.path.join(STATE_DIR, "config.json")
# Sessions running inside MEERA's own folder never trigger notifications.
SELF_PROJECT = os.path.basename(MEERA_DIR).replace("-", " ").replace("_", " ")
MODES = ("both", "voice", "visual")
AIFF_PATH = f"/tmp/meera_{os.getpid()}.aiff"
SAY_MP3_PATH = f"/tmp/meera_say_{os.getpid()}.mp3"
LOCK_PATH = "/tmp/meera.lock"
STATE_PATH = "/tmp/meera_volume.json"
LINE_STATE_PATH = "/tmp/meera_state.json"
MUTE_PATH = "/tmp/meera.mute"
CACHE_DIR = "/tmp/meera_cache"


def _find_edge_tts():
    """Locate the edge-tts binary. Hooks and launchd do not load the shell
    profile, so look in the usual install locations as well as PATH."""
    override = os.environ.get("MEERA_EDGE_TTS")
    if override and os.path.isfile(override):
        return override
    found = shutil.which("edge-tts")
    if found:
        return found
    candidates = sorted(glob.glob(
        os.path.expanduser("~/Library/Python/*/bin/edge-tts")), reverse=True)
    candidates += [
        os.path.expanduser("~/.local/bin/edge-tts"),
        "/opt/homebrew/bin/edge-tts",
        "/usr/local/bin/edge-tts",
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    return ""


EDGE_TTS = _find_edge_tts()

_has_nowplaying = shutil.which("nowplaying-cli") is not None
_has_ffmpeg = shutil.which("ffmpeg") is not None

# Globals for safety handlers
_original_volume = None
_media_was_playing = False

# Silence trim filter: strip leading/trailing silence from clips
SILENCE_TRIM = (
    "silenceremove=start_periods=1:start_threshold=-45dB,"
    "areverse,silenceremove=start_periods=1:start_threshold=-45dB,areverse"
)

DEFAULT_SFX = {
    "greeting":   "sfx/B_cinematic_hit.wav",
    "stop":       "sfx/C_digital_system.wav",
    "permission": "sfx/A_sage_notice.wav",
    "plan":       "sfx/D_plan_ready.wav",
    "compact":    "sfx/E_compacting.wav",
    "default":    "sfx/B_cinematic_hit.wav",
}


def _read_json(path):
    try:
        with open(path) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}


def load_config():
    """Defaults from config.json in the repo, overridden by ~/.meera/config.json.

    Personal settings (mode, name, voice...) live in the user file so the
    repo stays clean and `git pull` never conflicts.
    """
    config = {"voice": "Veena", "name": "Master", "gain": 3.0, "rate": 195,
              "speech_volume": 30, "duck_percent": 15,
              "engine": "edge", "edge_voice": "en-IN-NeerjaExpressiveNeural",
              "edge_rate": "+10%", "head_pitch": "+0Hz",
              "head_rate": "+10%",
              "sfx": DEFAULT_SFX, "intro_gain": 0.15,
              "intro_offset_ms": 150,
              "preset": "sage", "robot_mix": 0.6,
              "repeat_window_s": 60, "mode": "both", "visual_hold_s": 3}
    config.update(_read_json(os.path.join(MEERA_DIR, "config.json")))
    config.update(_read_json(USER_CONFIG_PATH))
    if config.get("mode") not in MODES:
        config["mode"] = "both"
    return config


def voice_enabled(config):
    """True when spoken notifications are on (mode 'voice' or 'both')."""
    return config.get("mode", "both") != "visual"


def visual_enabled(config):
    """True when the on-screen island is on (mode 'visual' or 'both')."""
    return config.get("mode", "both") != "voice"


def set_user_config(key, value):
    """Persist one setting to ~/.meera/config.json."""
    os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
    data = _read_json(USER_CONFIG_PATH)
    data[key] = value
    tmp = USER_CONFIG_PATH + f".{os.getpid()}"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    os.replace(tmp, USER_CONFIG_PATH)


def log(message):
    log_path = os.path.join(MEERA_DIR, "meera.log")
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S.") + \
        f"{datetime.now().microsecond // 1000:03d}"
    with open(log_path, "a") as f:
        f.write(f"[{timestamp}] {message}\n")


def is_muted():
    return os.path.exists(MUTE_PATH)


def get_volume():
    result = subprocess.run(
        ["osascript", "-e", "output volume of (get volume settings)"],
        capture_output=True, text=True,
    )
    return int(result.stdout.strip())


def set_volume(vol):
    subprocess.run(
        ["osascript", "-e", f"set volume output volume {vol}"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def get_media_playing():
    try:
        result = subprocess.run(
            ["nowplaying-cli", "get", "playbackRate"],
            capture_output=True, text=True, timeout=3,
        )
        return float(result.stdout.strip()) > 0
    except (ValueError, subprocess.TimeoutExpired, OSError):
        return False


def pause_media():
    subprocess.run(["nowplaying-cli", "pause"],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def play_media():
    subprocess.run(["nowplaying-cli", "play"],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def save_state(vol, media_was_playing):
    with open(STATE_PATH, "w") as f:
        json.dump({"volume": vol, "media_was_playing": media_was_playing}, f)


def clear_saved_state():
    try:
        os.remove(STATE_PATH)
    except FileNotFoundError:
        pass


def restore_saved_state():
    try:
        with open(STATE_PATH) as f:
            data = json.load(f)
        vol = data.get("volume")
        was_playing = data.get("media_was_playing", False)
        if vol is not None:
            set_volume(vol)
            log(f"Crash recovery: restored volume to {vol}")
            if _has_nowplaying and was_playing:
                play_media()
                log("Crash recovery: resumed media playback")
            clear_saved_state()
            return True
    except (FileNotFoundError, json.JSONDecodeError, ValueError):
        pass
    return False


def _safety_restore():
    global _original_volume, _media_was_playing
    if _original_volume is not None:
        vol = _original_volume
        was_playing = _media_was_playing
        _original_volume = None
        _media_was_playing = False
        if _has_nowplaying and was_playing:
            play_media()
            _fade_volume(get_volume(), vol, duration_s=0.5, steps=10)
            log("Media resumed + faded (safety handler)")
        else:
            set_volume(vol)
            log(f"Volume restored to {vol} (safety handler)")
        clear_saved_state()


def _sigterm_handler(signum, frame):
    _safety_restore()
    sys.exit(0)


def resolve_voice(voice):
    result = subprocess.run(["say", "-v", "?"], capture_output=True, text=True)
    installed = {line.split()[0] for line in result.stdout.splitlines() if line.strip()}
    if voice in installed:
        return voice
    log(
        f"WARNING: Voice '{voice}' not installed. Falling back to Samantha. "
        f"Install it: System Settings -> Accessibility -> Spoken Content -> "
        f"System Voice -> Manage Voices -> English (India) -> {voice}"
    )
    return "Samantha"


# ---------------------------------------------------------------------------
# Line state persistence (no-repeat tracking + repeat window)
# ---------------------------------------------------------------------------

def _load_line_state():
    try:
        with open(LINE_STATE_PATH) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _save_line_state(state):
    tmp = LINE_STATE_PATH + f".{os.getpid()}"
    with open(tmp, "w") as f:
        json.dump(state, f)
    os.replace(tmp, LINE_STATE_PATH)


def _pick_index(lines, last_idx):
    """Pick a random index from lines, avoiding last_idx."""
    if len(lines) <= 1:
        return 0
    choices = [i for i in range(len(lines)) if i != last_idx]
    return random.choice(choices)


def format_message(event, name, project, config):
    """Format a single hardcoded message (used for greeting + fallback)."""
    preset = config.get("preset", "sage")
    styled = preset in ("sage", "golem")

    if event == "greeting":
        if styled:
            return f"{name}, I am at your service."
        return f"Yes {name}, I am at your service."

    if event == "stop":
        return f"{name}, {project} has completed a task."
    elif event == "permission":
        if styled:
            return f"{name}, {project} requires your approval."
        else:
            return f"{name}, {project} needs your permission."
    elif event == "plan":
        if styled:
            return f"{name}, {project} has prepared a plan."
        else:
            return f"{name}, {project} has a plan ready for your approval."
    elif event == "compact":
        return f"{name}, {project} is compacting its memory."
    return None


def pick_message(event, name, project, config):
    """Pick a varied message for the event. Returns (message, effective_event).

    effective_event is e.g. "permission_repeat" when inside the repeat window,
    or just "permission" otherwise. The caller uses it for sfx selection.
    """
    # Greeting and compact have no variety lines
    if event == "greeting":
        return format_message("greeting", name, project, config), "greeting"

    lines_key = f"{event}_lines"
    lines_templates = config.get(lines_key)

    if not lines_templates:
        # No variety configured for this event, use hardcoded
        return format_message(event, name, project, config), event

    repeat_key = f"{event}_repeat_lines"
    repeat_templates = config.get(repeat_key)
    window = config.get("repeat_window_s", 60)

    state = _load_line_state()
    last_indices = state.get("last_index", {})
    last_repeat_indices = state.get("last_repeat_index", {})
    last_events = state.get("last_event", {})

    event_key = f"{project}:{event}"
    last_time = last_events.get(event_key, 0)
    now = time.time()
    is_repeat = (now - last_time) < window and last_time > 0

    if is_repeat and repeat_templates:
        # Use short repeat line, same sfx as normal event
        last_ri = last_repeat_indices.get(event, -1)
        idx = _pick_index(repeat_templates, last_ri)
        template = repeat_templates[idx]
        last_repeat_indices[event] = idx
        log(f"Line pick: event={event}, repeat=true, idx={idx}, "
            f"template={template!r}")
    else:
        # Use normal variety line
        last_i = last_indices.get(event, -1)
        idx = _pick_index(lines_templates, last_i)
        template = lines_templates[idx]
        last_indices[event] = idx
        log(f"Line pick: event={event}, repeat=false, idx={idx}, "
            f"template={template!r}")

    # Always use the base event for sfx (no sfx change on repeats)
    effective_event = event

    # Update timestamps and save
    last_events[event_key] = now
    state["last_index"] = last_indices
    state["last_repeat_index"] = last_repeat_indices
    state["last_event"] = last_events
    _save_line_state(state)

    message = template.format(name=name, project=project)
    return message, effective_event


def get_all_lines(event, name, project, config):
    """Get all possible lines for an event (for prewarm). Returns list of (msg, eff_event)."""
    results = []

    lines_key = f"{event}_lines"
    lines_templates = config.get(lines_key)
    if lines_templates:
        for t in lines_templates:
            msg = t.format(name=name, project=project)
            results.append((msg, event))
    else:
        msg = format_message(event, name, project, config)
        if msg:
            results.append((msg, event))

    repeat_key = f"{event}_repeat_lines"
    repeat_templates = config.get(repeat_key)
    if repeat_templates:
        for t in repeat_templates:
            msg = t.format(name=name, project=project)
            results.append((msg, event))

    return results


# ---------------------------------------------------------------------------
# SFX handling
# ---------------------------------------------------------------------------

def _resolve_sfx(event, config):
    """Resolve sfx path for a given event. Returns absolute path or None."""
    sfx_map = config.get("sfx", DEFAULT_SFX)
    sfx_rel = sfx_map.get(event, sfx_map.get("default", ""))
    if not sfx_rel:
        return None
    sfx_path = os.path.join(MEERA_DIR, sfx_rel)
    if os.path.isfile(sfx_path) and os.path.getsize(sfx_path) > 0:
        return sfx_path
    return None


def _sfx_mtime(event, config):
    """Get mtime of the sfx file for a given event, or 0 if missing."""
    path = _resolve_sfx(event, config)
    if path:
        try:
            return os.path.getmtime(path)
        except OSError:
            pass
    return 0


def compute_cache_key(message, event, config):
    """Cache key includes all parameters that affect audio output."""
    edge_voice = config.get("edge_voice", "en-IN-NeerjaExpressiveNeural")
    edge_rate = config.get("edge_rate", "+10%")
    head_pitch = config.get("head_pitch", "+0Hz")
    head_rate = config.get("head_rate", "+10%")
    preset = config.get("preset", "sage")
    robot_mix = config.get("robot_mix", 0.4)
    intro_gain = config.get("intro_gain", 0.8)
    intro_offset = config.get("intro_offset_ms", 150)
    sfx_path = _resolve_sfx(event, config) or ""
    sfx_mt = _sfx_mtime(event, config)
    raw = (f"{edge_voice}|{edge_rate}|{head_pitch}|{head_rate}"
           f"|{preset}|{robot_mix}"
           f"|{sfx_path}|{intro_gain}|{intro_offset}|{sfx_mt}"
           f"|{event}|{message}")
    return hashlib.sha1(raw.encode()).hexdigest()


SAGE_CHAIN = (
    "highpass=f=160,lowpass=f=8000,"
    "loudnorm"
)


def _apply_preset(input_path, output_path, config, timeout=10):
    """Apply voice preset filter to an audio file. Returns True on success."""
    preset = config.get("preset", "sage")

    if preset == "none":
        shutil.copy2(input_path, output_path)
        return True

    if preset == "sage":
        cmd = [
            "ffmpeg", "-y", "-i", input_path,
            "-af", SAGE_CHAIN,
            "-c:a", "libmp3lame", "-q:a", "2", output_path,
        ]
    elif preset == "golem":
        robot_mix = config.get("robot_mix", 0.4)
        clean_mix = round(1.0 - robot_mix, 2)
        filter_complex = (
            f"[0:a]{SAGE_CHAIN}[sage];"
            "[sage]asplit[clean][rob];"
            "[rob]afftfilt=real='hypot(re,im)*cos(0)':"
            "imag='hypot(re,im)*sin(0)':win_size=512:overlap=0.75,"
            f"volume={robot_mix}[r];"
            f"[clean]volume={clean_mix}[c];"
            "[r][c]amix=inputs=2:normalize=0[out]"
        )
        cmd = [
            "ffmpeg", "-y", "-i", input_path,
            "-filter_complex", filter_complex,
            "-map", "[out]", "-c:a", "libmp3lame", "-q:a", "2", output_path,
        ]
    else:
        log(f"Unknown preset '{preset}', skipping")
        shutil.copy2(input_path, output_path)
        return True

    log(f"Preset '{preset}': {' '.join(cmd)}")
    proc = subprocess.run(cmd, stdout=subprocess.DEVNULL,
                          stderr=subprocess.PIPE, timeout=timeout)
    if proc.returncode != 0:
        log(f"Preset '{preset}' failed (exit {proc.returncode}): "
            f"{proc.stderr.decode(errors='replace')[-200:]}")
    return proc.returncode == 0


def _apply_intro_sfx(voice_path, output_path, event, config, timeout=10):
    """Layer event-specific sfx under the voice with adelay offset. Returns True on success."""
    sfx_path = _resolve_sfx(event, config)
    if not sfx_path:
        log(f"WARNING: sfx for event '{event}' not found, skipping")
        shutil.copy2(voice_path, output_path)
        return True

    intro_gain = config.get("intro_gain", 0.8)
    offset_ms = config.get("intro_offset_ms", 150)

    filter_complex = (
        f"[0:a]volume={intro_gain},aformat=sample_fmts=fltp"
        ":sample_rates=24000:channel_layouts=mono[sfx];"
        f"[1:a]adelay={offset_ms}|{offset_ms},aformat=sample_fmts=fltp"
        ":sample_rates=24000:channel_layouts=mono[voice];"
        "[sfx][voice]amix=inputs=2:normalize=0:duration=longest[out]"
    )
    cmd = [
        "ffmpeg", "-y", "-i", sfx_path, "-i", voice_path,
        "-filter_complex", filter_complex,
        "-map", "[out]", "-c:a", "libmp3lame", "-q:a", "2",
        output_path,
    ]
    log(f"Sfx mix ({event}): {' '.join(cmd)}")
    proc = subprocess.run(cmd, stdout=subprocess.DEVNULL,
                          stderr=subprocess.PIPE, timeout=timeout)
    if proc.returncode != 0:
        log(f"Sfx mix failed (exit {proc.returncode}): "
            f"{proc.stderr.decode(errors='replace')[-200:]}")
    return proc.returncode == 0


def _render_voice(message, config, deadline, tmp_dir):
    """Render edge-tts voice with head/body split. Returns mp3 path or None.

    Trims silence from head/body clips before concatenating.
    No preset or sfx applied here.
    """
    edge_voice = config.get("edge_voice", "en-IN-NeerjaExpressiveNeural")
    edge_rate = config.get("edge_rate", "+10%")
    head_pitch = config.get("head_pitch", "+0Hz")
    head_rate_cfg = config.get("head_rate", "+10%")
    preset = config.get("preset", "sage")

    # Sage/golem presets use calm pace
    if preset in ("sage", "golem"):
        edge_rate = "+0%"
        head_rate_cfg = "+0%"

    os.makedirs(tmp_dir, exist_ok=True)

    def _remaining():
        if deadline is None:
            return 15
        r = deadline - time.monotonic()
        if r < 0.5:
            raise subprocess.TimeoutExpired("pipeline", 0)
        return r

    comma_idx = message.find(",")
    use_split = comma_idx > 0 and _has_ffmpeg

    if not use_split:
        out = os.path.join(tmp_dir, "full.mp3")
        proc = subprocess.run(
            [EDGE_TTS, "--voice", edge_voice, f"--rate={edge_rate}",
             "--text", message, "--write-media", out],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=_remaining(),
        )
        if proc.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 0:
            return out
        return None

    head_text = message[:comma_idx + 1]
    body_text = message[comma_idx + 1:].lstrip()

    if not body_text:
        out = os.path.join(tmp_dir, "full.mp3")
        proc = subprocess.run(
            [EDGE_TTS, "--voice", edge_voice, f"--rate={edge_rate}",
             "--text", message, "--write-media", out],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=_remaining(),
        )
        if proc.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 0:
            return out
        return None

    head_mp3 = os.path.join(tmp_dir, "head.mp3")
    body_mp3 = os.path.join(tmp_dir, "body.mp3")
    voice_mp3 = os.path.join(tmp_dir, "voice.mp3")

    # 1. Render head
    proc = subprocess.run(
        [EDGE_TTS, "--voice", edge_voice,
         f"--rate={head_rate_cfg}", f"--pitch={head_pitch}",
         "--text", head_text, "--write-media", head_mp3],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        timeout=_remaining(),
    )
    if proc.returncode != 0:
        log(f"Pipeline: head render failed (exit {proc.returncode})")
        return None

    # 2. Render body
    proc = subprocess.run(
        [EDGE_TTS, "--voice", edge_voice, f"--rate={edge_rate}",
         "--text", body_text, "--write-media", body_mp3],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        timeout=_remaining(),
    )
    if proc.returncode != 0:
        log(f"Pipeline: body render failed (exit {proc.returncode})")
        return None

    if not (os.path.exists(head_mp3) and os.path.getsize(head_mp3) > 0 and
            os.path.exists(body_mp3) and os.path.getsize(body_mp3) > 0):
        log("Pipeline: head or body empty")
        return None

    # 3. Trim silence + concat head + 80ms gap + body
    filter_complex = (
        f"[0:a]{SILENCE_TRIM},aformat=sample_fmts=fltp"
        ":sample_rates=24000:channel_layouts=mono[h];"
        "anullsrc=r=24000:cl=mono,atrim=0:0.08,"
        "aformat=sample_fmts=fltp:sample_rates=24000:channel_layouts=mono[s];"
        f"[1:a]{SILENCE_TRIM},aformat=sample_fmts=fltp"
        ":sample_rates=24000:channel_layouts=mono[b];"
        "[h][s][b]concat=n=3:v=0:a=1[out]"
    )
    ffmpeg_cmd = [
        "ffmpeg", "-y", "-i", head_mp3, "-i", body_mp3,
        "-filter_complex", filter_complex,
        "-map", "[out]", "-c:a", "libmp3lame", "-q:a", "2",
        voice_mp3,
    ]
    log(f"Voice concat: {' '.join(ffmpeg_cmd)}")
    proc = subprocess.run(ffmpeg_cmd, stdout=subprocess.DEVNULL,
                          stderr=subprocess.PIPE, timeout=_remaining())
    if proc.returncode != 0:
        log(f"Pipeline: concat failed (exit {proc.returncode})")
        return None

    if os.path.exists(voice_mp3) and os.path.getsize(voice_mp3) > 0:
        return voice_mp3
    log("Pipeline: concat produced empty output")
    return None


def _edge_render_pipeline(message, event, config, deadline, tmp_dir):
    """Full render pipeline: TTS voice -> preset -> event sfx overlay.

    Returns path to final mp3 in tmp_dir, or None on failure.
    Raises subprocess.TimeoutExpired if deadline exceeded.
    """
    def _remaining():
        if deadline is None:
            return 15
        r = deadline - time.monotonic()
        if r < 0.5:
            raise subprocess.TimeoutExpired("pipeline", 0)
        return r

    # Step 1: Render voice (head/body split + silence trim + concat)
    voice_path = _render_voice(message, config, deadline, tmp_dir)
    if voice_path is None:
        return None

    # Step 2: Apply voice preset (affects voice only, not sfx)
    preset = config.get("preset", "sage")
    if preset != "none" and _has_ffmpeg:
        preset_out = os.path.join(tmp_dir, "preset.mp3")
        if _apply_preset(voice_path, preset_out, config, timeout=_remaining()):
            log(f"Preset '{preset}' applied")
            voice_path = preset_out
        else:
            log(f"Preset '{preset}' failed, using raw voice")

    # Step 3: Layer event-specific sfx under the voice
    sfx_path = _resolve_sfx(event, config)
    if sfx_path and _has_ffmpeg:
        final_out = os.path.join(tmp_dir, "final.mp3")
        if _apply_intro_sfx(voice_path, final_out, event, config, timeout=_remaining()):
            log(f"Sfx layered: event={event}, file={os.path.basename(sfx_path)}")
            return final_out
        log("Sfx layering failed, using voice only")

    return voice_path


def render_edge(message, event, config):
    """Try edge-tts pipeline with 3s hard cap. On timeout, spawn bg-render and return None."""
    key = compute_cache_key(message, event, config)
    os.makedirs(CACHE_DIR, exist_ok=True)
    cached = os.path.join(CACHE_DIR, f"{key}.mp3")

    if os.path.exists(cached) and os.path.getsize(cached) > 0:
        log(f"Edge cache hit: {key[:12]}")
        return cached

    if not os.path.isfile(EDGE_TTS):
        log("Edge engine: edge-tts not found")
        return None

    deadline = time.monotonic() + 3
    tmp_dir = os.path.join(CACHE_DIR, f"tmp.{os.getpid()}")

    try:
        result = _edge_render_pipeline(message, event, config, deadline, tmp_dir)
        if result:
            os.rename(result, cached)
            log(f"Edge rendered: cache={key[:12]}")
            return cached
        return None
    except subprocess.TimeoutExpired:
        log("Edge render >3s, using say, caching in background")
        subprocess.Popen(
            [sys.executable, os.path.abspath(__file__),
             "--bg-render", event, message],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, close_fds=True, start_new_session=True,
        )
        return None
    except OSError as e:
        log(f"Edge engine: {e}")
        return None
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def render_edge_to_cache(message, event, config):
    """Render to cache with generous timeout. For --bg-render and --prewarm."""
    key = compute_cache_key(message, event, config)
    os.makedirs(CACHE_DIR, exist_ok=True)
    cached = os.path.join(CACHE_DIR, f"{key}.mp3")

    if os.path.exists(cached) and os.path.getsize(cached) > 0:
        return cached

    if not os.path.isfile(EDGE_TTS):
        return None

    tmp_dir = os.path.join(CACHE_DIR, f"tmp.{os.getpid()}")

    try:
        result = _edge_render_pipeline(message, event, config, None, tmp_dir)
        if result:
            os.rename(result, cached)
            log(f"Edge bg-cached: {key[:12]}")
            return cached
    except (subprocess.TimeoutExpired, OSError):
        pass
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    return None


def render_say(message, event, config):
    """Render via macOS say engine, then apply preset + event sfx via ffmpeg."""
    voice = resolve_voice(config.get("voice", "Veena"))
    rate = config.get("rate", 195)
    subprocess.run(
        ["say", "-v", voice, "-r", str(rate), "-o", AIFF_PATH, message],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    log(f"Say rendered: {voice}, rate={rate}")

    if not _has_ffmpeg:
        return AIFF_PATH

    tmp_dir = os.path.join(CACHE_DIR, f"say_tmp.{os.getpid()}")
    os.makedirs(tmp_dir, exist_ok=True)

    try:
        current = AIFF_PATH

        preset = config.get("preset", "sage")
        if preset != "none":
            preset_out = os.path.join(tmp_dir, "preset.mp3")
            if _apply_preset(current, preset_out, config, timeout=10):
                current = preset_out
                log(f"Say: preset '{preset}' applied")

        sfx_path = _resolve_sfx(event, config)
        if sfx_path:
            sfx_out = os.path.join(tmp_dir, "sfx.mp3")
            if _apply_intro_sfx(current, sfx_out, event, config, timeout=10):
                current = sfx_out
                log(f"Say: sfx layered, event={event}, "
                    f"file={os.path.basename(sfx_path)}")

        if current != AIFF_PATH:
            shutil.copy2(current, SAY_MP3_PATH)
            return SAY_MP3_PATH
        return AIFF_PATH
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def render_speech(message, event, config):
    """Render with configured engine, falling back to say."""
    engine = config.get("engine", "say")
    if engine == "edge":
        audio = render_edge(message, event, config)
        if audio:
            return audio
        log("Falling back to say engine")
    return render_say(message, event, config)


def _fade_volume(from_vol, to_vol, duration_s=0.4, steps=8):
    """Gradually ramp system volume from from_vol to to_vol."""
    if from_vol == to_vol or steps < 1:
        set_volume(to_vol)
        return
    step_delay = duration_s / steps
    for i in range(1, steps + 1):
        frac = i / steps
        vol = int(from_vol + (to_vol - from_vol) * frac)
        set_volume(vol)
        if i < steps:
            time.sleep(step_delay)


def speak(message, event, config):
    """Render audio first, then pause media, set volume, play, restore."""
    global _original_volume, _media_was_playing

    gain = config.get("gain", 2.5)
    speech_volume = config.get("speech_volume", 25)
    duck_percent = config.get("duck_percent", 15)
    fade_in_ms = config.get("fade_in_ms", 400)

    t0 = time.monotonic()
    audio_path = render_speech(message, event, config)
    render_ms = int((time.monotonic() - t0) * 1000)
    engine_used = "edge" if audio_path.startswith(CACHE_DIR) else "say"
    sfx_file = _resolve_sfx(event, config)
    sfx_name = os.path.basename(sfx_file) if sfx_file else "none"
    log(f"Render complete ({render_ms}ms), engine={engine_used}, "
        f"event={event}, sfx={sfx_name}")

    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, _sigterm_handler)
    atexit.register(_safety_restore)

    lock_fd = open(LOCK_PATH, "w")
    fcntl.flock(lock_fd, fcntl.LOCK_EX)

    original_volume = None
    media_was_playing = False

    try:
        restore_saved_state()
        original_volume = get_volume()

        if _has_nowplaying:
            media_was_playing = get_media_playing()
            if media_was_playing:
                pause_media()
                log("Media paused")
            set_volume(speech_volume)
            log(f"Volume set to {speech_volume} for speech (was {original_volume})")
        else:
            log("WARNING: nowplaying-cli not found, falling back to volume ducking")
            ducked = max(1, int(original_volume * duck_percent / 100))
            set_volume(ducked)
            log(f"Volume ducked {original_volume} -> {ducked}")

        save_state(original_volume, media_was_playing)
        _original_volume = original_volume
        _media_was_playing = media_was_playing

        subprocess.run(
            ["afplay", "-v", str(gain), audio_path],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    finally:
        if original_volume is not None:
            if _has_nowplaying and media_was_playing:
                # Resume media at the low speech volume, then fade up
                play_media()
                fade_s = fade_in_ms / 1000.0
                _fade_volume(speech_volume, original_volume,
                             duration_s=fade_s, steps=16)
                log(f"Media resumed, volume faded {speech_volume} -> "
                    f"{original_volume} over {fade_in_ms}ms")
            else:
                set_volume(original_volume)
                log(f"Volume restored to {original_volume}")
            clear_saved_state()
            _original_volume = None
            _media_was_playing = False

        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        lock_fd.close()

        for tmp in [AIFF_PATH, SAY_MP3_PATH]:
            try:
                os.remove(tmp)
            except FileNotFoundError:
                pass

        total_ms = int((time.monotonic() - t0) * 1000)
        log(f"Total speak: {total_ms}ms (render {render_ms}ms)")


def main():
    # --get-mode / --set-mode <both|voice|visual>
    if len(sys.argv) >= 2 and sys.argv[1] == "--get-mode":
        print(load_config()["mode"])
        return

    if len(sys.argv) >= 3 and sys.argv[1] == "--set-mode":
        mode = sys.argv[2]
        if mode not in MODES:
            print(f"Unknown mode '{mode}'. Choose one of: {', '.join(MODES)}")
            sys.exit(1)
        set_user_config("mode", mode)
        log(f"Mode set to {mode}")
        return

    # --set-name <name>
    if len(sys.argv) >= 3 and sys.argv[1] == "--set-name":
        set_user_config("name", sys.argv[2])
        return

    # --which-edge-tts: print the edge-tts path, exit 1 if not installed
    if len(sys.argv) >= 2 and sys.argv[1] == "--which-edge-tts":
        if not EDGE_TTS:
            sys.exit(1)
        print(EDGE_TTS)
        return

    # --restore
    if len(sys.argv) >= 2 and sys.argv[1] == "--restore":
        if restore_saved_state():
            print("State restored (volume + media).")
        else:
            print("No saved state to restore.")
        return

    # --mute / --unmute
    if len(sys.argv) >= 2 and sys.argv[1] == "--mute":
        open(MUTE_PATH, "w").close()
        log("Muted")
        print("MEERA muted.")
        return

    if len(sys.argv) >= 2 and sys.argv[1] == "--unmute":
        try:
            os.remove(MUTE_PATH)
        except FileNotFoundError:
            pass
        log("Unmuted")
        print("MEERA unmuted.")
        return

    # --clear-cache
    if len(sys.argv) >= 2 and sys.argv[1] == "--clear-cache":
        if os.path.isdir(CACHE_DIR):
            count = len([f for f in os.listdir(CACHE_DIR)
                         if f.endswith((".mp3", ".wav"))])
            shutil.rmtree(CACHE_DIR)
            log(f"Cache cleared ({count} files)")
            print(f"Cache cleared ({count} files).")
        else:
            print("Cache is empty.")
        # Also clear line state
        try:
            os.remove(LINE_STATE_PATH)
        except FileNotFoundError:
            pass
        return

    # --preset-test: render none/sage/golem comparison and play it
    if len(sys.argv) >= 2 and sys.argv[1] == "--preset-test":
        config = load_config()
        edge_voice = config.get("edge_voice", "en-IN-NeerjaExpressiveNeural")
        sentence = f"{config.get('name', 'Master')}, the project has completed a task."

        test_dir = "/tmp/meera_preset_work"
        os.makedirs(test_dir, exist_ok=True)
        presets_out = "/tmp/meera_presets.mp3"

        try:
            raw_mp3 = os.path.join(test_dir, "raw.mp3")
            subprocess.run(
                [EDGE_TTS, "--voice", edge_voice, "--rate=+0%",
                 "--text", sentence, "--write-media", raw_mp3],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=10,
            )

            none_mp3 = os.path.join(test_dir, "none.mp3")
            sage_mp3 = os.path.join(test_dir, "sage.mp3")
            golem_mp3 = os.path.join(test_dir, "golem.mp3")

            shutil.copy2(raw_mp3, none_mp3)

            sage_cfg = dict(config, preset="sage")
            if not _apply_preset(raw_mp3, sage_mp3, sage_cfg, timeout=15):
                print("ERROR: sage preset failed")
                return

            golem_cfg = dict(config, preset="golem")
            if not _apply_preset(raw_mp3, golem_mp3, golem_cfg, timeout=15):
                print("ERROR: golem preset failed")
                return

            filter_complex = (
                "[0:a]aformat=sample_fmts=fltp:sample_rates=24000"
                ":channel_layouts=mono[a];"
                "anullsrc=r=24000:cl=mono,atrim=0:1,aformat=sample_fmts=fltp"
                ":sample_rates=24000:channel_layouts=mono[g1];"
                "[1:a]aformat=sample_fmts=fltp:sample_rates=24000"
                ":channel_layouts=mono[b];"
                "anullsrc=r=24000:cl=mono,atrim=0:1,aformat=sample_fmts=fltp"
                ":sample_rates=24000:channel_layouts=mono[g2];"
                "[2:a]aformat=sample_fmts=fltp:sample_rates=24000"
                ":channel_layouts=mono[c];"
                "[a][g1][b][g2][c]concat=n=5:v=0:a=1[out]"
            )
            ffmpeg_cmd = [
                "ffmpeg", "-y",
                "-i", none_mp3, "-i", sage_mp3, "-i", golem_mp3,
                "-filter_complex", filter_complex,
                "-map", "[out]", "-c:a", "libmp3lame", "-q:a", "2",
                presets_out,
            ]
            print("Preset test ffmpeg:")
            print(" ".join(ffmpeg_cmd))
            subprocess.run(ffmpeg_cmd, stdout=subprocess.DEVNULL,
                           stderr=subprocess.PIPE, timeout=15)
            print(f"\nPresets file: {presets_out}")
            print("Playing: [none] ... 1s ... [sage] ... 1s ... [golem]")
            subprocess.run(
                ["afplay", "-v", str(config.get("gain", 2.5)), presets_out],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            print("Done.")
        finally:
            shutil.rmtree(test_dir, ignore_errors=True)
        return

    # --test-variety <event> <project> <count> <gap_s>
    if len(sys.argv) >= 6 and sys.argv[1] == "--test-variety":
        event = sys.argv[2]
        project = sys.argv[3]
        count = int(sys.argv[4])
        gap = int(sys.argv[5])
        config = load_config()

        name = config.get("name", "Master")

        for i in range(count):
            msg, eff_event = pick_message(event, name, project, config)
            log(f"TEST [{i+1}/{count}] event={eff_event}, msg={msg!r}")
            print(f"[{i+1}/{count}] ({eff_event}) {msg}")
            speak(msg, eff_event, config)
            if i < count - 1:
                time.sleep(gap)
        return

    # --bg-render <event> <message>: background cache render (no speech)
    if len(sys.argv) >= 4 and sys.argv[1] == "--bg-render":
        config = load_config()
        render_edge_to_cache(sys.argv[3], sys.argv[2], config)
        return

    # --prewarm: pre-render all lines for a project (reads hook JSON from stdin)
    if len(sys.argv) >= 2 and sys.argv[1] == "--prewarm":
        try:
            hook_data = json.loads(sys.stdin.read())
        except (json.JSONDecodeError, EOFError):
            sys.exit(0)

        config = load_config()
        if config.get("engine") != "edge" or not voice_enabled(config):
            sys.exit(0)

        name = config.get("name", "Master")
        cwd = hook_data.get("cwd", "")
        project = os.path.basename(cwd).replace("-", " ").replace("_", " ")

        if not project or project == SELF_PROJECT:
            sys.exit(0)



        # Collect all possible lines for all events
        all_lines = []
        for evt in ("greeting", "stop", "permission", "plan", "compact"):
            all_lines.extend(get_all_lines(evt, name, project, config))

        cached = 0
        for msg, eff_event in all_lines:
            if msg and render_edge_to_cache(msg, eff_event, config):
                cached += 1
        log(f"Prewarm: {cached}/{len(all_lines)} cached for '{project}'")
        return

    # --greet: speak the greeting (preset-aware)
    if len(sys.argv) >= 2 and sys.argv[1] == "--greet":
        config = load_config()
        name = config.get("name", "Master")
        message = format_message("greeting", name, "", config)
        speak(message, "greeting", config)
        return

    # --speak <event> <message>: detached child mode (called by hook dispatcher)
    if len(sys.argv) >= 4 and sys.argv[1] == "--speak":
        config = load_config()
        speak(sys.argv[3], sys.argv[2], config)
        return

    # --say [--sfx <event>] <text>: direct speech from terminal
    if len(sys.argv) >= 3 and sys.argv[1] == "--say":
        config = load_config()
        if len(sys.argv) >= 5 and sys.argv[2] == "--sfx":
            event = sys.argv[3]
            text = sys.argv[4]
        else:
            event = "default"
            text = sys.argv[2]
        speak(text, event, config)
        return

    # Hook mode: read JSON from stdin, determine message, dispatch detached child
    try:
        hook_data = json.loads(sys.stdin.read())
    except (json.JSONDecodeError, EOFError):
        sys.exit(0)

    config = load_config()
    name = config.get("name", "Master")

    cwd = hook_data.get("cwd", "")
    project = os.path.basename(cwd).replace("-", " ").replace("_", " ")

    hook_event = hook_data.get("hook_event_name", "")
    tool_name = hook_data.get("tool_name", "")

    log(f"Hook received: event={hook_event}, tool={tool_name}, project={project}")

    if is_muted() or not voice_enabled(config):
        sys.exit(0)

    if project == SELF_PROJECT:
        sys.exit(0)

    if hook_event == "Stop":
        event = "stop"
    elif hook_event == "PermissionRequest":
        if tool_name == "ExitPlanMode":
            event = "plan"
        else:
            event = "permission"
    elif hook_event == "PreCompact":
        event = "compact"
    else:
        sys.exit(0)

    message, effective_event = pick_message(event, name, project, config)
    log(f"Hook dispatch: {message} (event={effective_event})")

    subprocess.Popen(
        [sys.executable, os.path.abspath(__file__),
         "--speak", effective_event, message],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        start_new_session=True,
    )


if __name__ == "__main__":
    main()
