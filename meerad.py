#!/usr/bin/env python3
"""meerad - MEERA background HTTP daemon.

Maintains a session registry across all active Claude Code sessions,
serializes speech through a queue, and exposes an SSE stream.
"""

import glob
import http.server
import json
import os
import queue
import re
import secrets
import shutil
import subprocess
import signal
import socketserver
import sys
import threading
import time
import urllib.parse
from datetime import datetime

# ---------------------------------------------------------------------------
# Bootstrap: add meera_home to sys.path so we can import meera.py
# ---------------------------------------------------------------------------
MEERA_DIR = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, MEERA_DIR)

from meera import (
    load_config, log, is_muted,
    speak, pick_message, get_all_lines, format_message,
    render_edge_to_cache, voice_enabled, visual_enabled, SELF_PROJECT,
    should_speak, set_user_config, remove_user_config, in_quiet_hours,
    MEERA_DIR as _MEERA_DIR, CACHE_DIR, EDGE_TTS, EDGE_CMD, MUTE_PATH,
    LINE_STATE_PATH, EDGE_DOWN_PATH, MODES, EVENTS, IS_WINDOWS, _run, _spawn_detached,
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
BIND_HOST = "127.0.0.1"
BIND_PORT = 7777
MEERA_STATE_DIR = os.path.expanduser("~/.meera")
TOKEN_PATH = os.path.join(MEERA_STATE_DIR, "token")
SESSIONS_PATH = os.path.join(MEERA_STATE_DIR, "sessions.json")
PID_PATH = os.path.join(MEERA_STATE_DIR, "meerad.pid")
HISTORY_PATH = os.path.join(MEERA_STATE_DIR, "history.jsonl")
HISTORY_MAX_BYTES = 8 * 1024 * 1024   # trim the history file past this size
HISTORY_KEEP = 1500                    # entries kept when trimming
TEXT_LIMIT = 12000                     # max characters stored per prompt / reply
ACTIONS_LIMIT = 300                    # max actions stored per task
DASHBOARD_PATH = os.path.join(MEERA_DIR, "dashboard.html")
STALE_TIMEOUT = 7200        # 2 hours
CLEANUP_INTERVAL = 600      # 10 minutes
SPEECH_DEDUPE_S = 10        # skip speech if same session+event within this window
LOG_PATH = os.path.join(MEERA_DIR, "meerad.log")


# ---------------------------------------------------------------------------
# Daemon logging (separate from meera.log)
# ---------------------------------------------------------------------------
_log_lock = threading.Lock()


def daemon_log(message):
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S.") + \
        f"{datetime.now().microsecond // 1000:03d}"
    line = f"[{timestamp}] {message}\n"
    with _log_lock:
        try:
            with open(LOG_PATH, "a", encoding="utf-8", errors="replace") as f:
                f.write(line)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Token management
# ---------------------------------------------------------------------------
def ensure_token():
    os.makedirs(MEERA_STATE_DIR, mode=0o700, exist_ok=True)
    if os.path.exists(TOKEN_PATH):
        with open(TOKEN_PATH) as f:
            token = f.read().strip()
        if token:
            return token
    token = secrets.token_hex(32)
    fd = os.open(TOKEN_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(token)
    daemon_log(f"Generated new auth token at {TOKEN_PATH}")
    return token


# ---------------------------------------------------------------------------
# Tool detail extraction
# ---------------------------------------------------------------------------
def extract_tool_detail(tool_name, tool_input):
    if not tool_name:
        return ""

    if tool_name == "Bash":
        cmd = tool_input.get("command", "")
        first_line = cmd.split("\n")[0]
        return first_line[:40] if len(first_line) <= 40 else first_line[:37] + "..."

    if tool_name in ("Edit", "Write", "Read", "MultiEdit"):
        fp = tool_input.get("file_path", "")
        return os.path.basename(fp) if fp else tool_name

    if tool_name == "Glob":
        return tool_input.get("pattern", tool_name)

    if tool_name == "Grep":
        pattern = tool_input.get("pattern", "")
        if len(pattern) > 30:
            pattern = pattern[:27] + "..."
        return f"grep: {pattern}" if pattern else tool_name

    if tool_name in ("Task", "TaskCreate"):
        desc = tool_input.get("description", tool_input.get("subject", ""))
        if len(desc) > 40:
            desc = desc[:37] + "..."
        return desc or "subagent"

    if tool_name == "WebSearch":
        q = tool_input.get("query", tool_name)
        return q[:40] if len(q) <= 40 else q[:37] + "..."

    return tool_name


def action_detail(tool_name, tool_input):
    """Longer one-line description of a tool call, for the dashboard."""
    if not isinstance(tool_input, dict):
        return ""
    if tool_name == "Bash":
        text = tool_input.get("description") or tool_input.get("command", "")
    elif tool_name in ("Edit", "Write", "Read", "MultiEdit", "NotebookEdit"):
        text = tool_input.get("file_path") or tool_input.get("notebook_path", "")
    elif tool_name in ("Glob", "Grep"):
        text = tool_input.get("pattern", "")
    elif tool_name in ("Task", "Agent", "TaskCreate"):
        text = tool_input.get("description") or tool_input.get("subject", "")
    elif tool_name == "WebSearch":
        text = tool_input.get("query", "")
    elif tool_name == "WebFetch":
        text = tool_input.get("url", "")
    else:
        text = ""
    text = " ".join(str(text).split())
    return text if len(text) <= 200 else text[:197] + "..."


def _clip(text):
    text = str(text or "")
    if len(text) > TEXT_LIMIT:
        return text[:TEXT_LIMIT] + "\n... (truncated)"
    return text


def last_assistant_text(transcript_path):
    """Last assistant text message in a Claude Code transcript (JSONL)."""
    try:
        size = os.path.getsize(transcript_path)
        with open(transcript_path, "rb") as f:
            f.seek(max(0, size - 400_000))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except (OSError, TypeError):
        return ""
    for line in reversed(lines):
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict) or rec.get("type") != "assistant":
            continue
        content = (rec.get("message") or {}).get("content")
        if isinstance(content, str):
            if content.strip():
                return content
            continue
        if isinstance(content, list):
            parts = [b.get("text", "") for b in content
                     if isinstance(b, dict) and b.get("type") == "text"]
            text = "\n\n".join(p for p in parts if p.strip())
            if text.strip():
                return text
    return ""


def chat_title(transcript_path):
    """The chat's title as shown in Claude Code (latest one in the transcript)."""
    try:
        size = os.path.getsize(transcript_path)
        with open(transcript_path, "rb") as f:
            f.seek(max(0, size - 400_000))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except (OSError, TypeError):
        return ""
    for line in reversed(lines):
        if '"custom-title"' not in line and '"ai-title"' not in line \
                and '"summary"' not in line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        title = rec.get("customTitle") or rec.get("aiTitle") or \
            (rec.get("summary") if rec.get("type") == "summary" else "")
        if title:
            return str(title)[:200]
    return ""


_transcript_cache = {}


def find_transcript(session_id):
    """Locate a Claude Code transcript by session id (for older entries)."""
    if not session_id or session_id.startswith("codex-"):
        return ""
    if session_id not in _transcript_cache:
        hits = glob.glob(os.path.expanduser(
            f"~/.claude/projects/*/{glob.escape(session_id)}.jsonl"))
        _transcript_cache[session_id] = hits[0] if hits else ""
    return _transcript_cache[session_id]


def is_real_prompt(prompt):
    """False for automatic turns (background task finished, etc.)."""
    p = str(prompt or "").lstrip()
    return bool(p) and not p.startswith(("<task-notification", "<system-reminder",
                                         "<side-sessions-event", "<ci-monitor-event"))


# ---------------------------------------------------------------------------
# Notification history (what MEERA reported, with the chat and action list)
# ---------------------------------------------------------------------------
class History:
    def __init__(self):
        self._lock = threading.Lock()
        self._turns = {}   # session_id -> {"prompt", "prompt_time", "actions"}
        self._seq = 0
        if not os.path.exists(HISTORY_PATH):
            self._import_from_log()

    def _turn(self, session_id):
        return self._turns.setdefault(
            session_id, {"prompt": "", "prompt_time": None, "actions": []})

    def on_prompt(self, session_id, prompt):
        with self._lock:
            previous = self._turns.get(session_id) or {}
            if is_real_prompt(prompt):
                self._turns[session_id] = {"prompt": _clip(prompt),
                                           "prompt_time": time.time(),
                                           "actions": [], "auto": False}
            else:
                # Automatic follow-up turn: keep what the user last asked
                self._turns[session_id] = {
                    "prompt": previous.get("prompt", ""),
                    "prompt_time": previous.get("prompt_time"),
                    "actions": [], "auto": True}

    def on_tool(self, session_id, tool_name, tool_input):
        with self._lock:
            actions = self._turn(session_id)["actions"]
            if len(actions) < ACTIONS_LIMIT:
                actions.append({"time": time.time(), "tool": tool_name,
                                "detail": action_detail(tool_name, tool_input)})

    def forget(self, session_id):
        with self._lock:
            self._turns.pop(session_id, None)

    def record(self, session_id, event, project, hook_data):
        """Store one notification. Returns the entry."""
        now = time.time()
        tool_name = hook_data.get("tool_name", "")
        tool_input = hook_data.get("tool_input") or {}
        with self._lock:
            turn = self._turn(session_id)
            self._seq += 1
            entry = {
                "id": f"{int(now * 1000)}-{self._seq}",
                "time": now,
                "event": event,
                "project": project,
                "cwd": hook_data.get("cwd", ""),
                "session_id": session_id,
                "chat": "",
                "followup": bool(turn.get("auto")),
                "text": "",          # the line MEERA said, filled in when spoken
                "spoken": False,
                "prompt": turn["prompt"] or _clip(hook_data.get("prompt", "")),
                "prompt_time": turn["prompt_time"],
                "reply": "",
                "request": "",
                "actions": list(turn["actions"]),
            }
        transcript = hook_data.get("transcript_path") or find_transcript(session_id)
        entry["chat"] = chat_title(transcript)
        if event == "stop":
            reply = hook_data.get("last_assistant_message") or \
                last_assistant_text(transcript)
            entry["reply"] = _clip(reply)
        elif event == "plan":
            entry["request"] = _clip(tool_input.get("plan", "")) \
                if isinstance(tool_input, dict) else ""
        elif event == "permission":
            detail = action_detail(tool_name, tool_input)
            if tool_name == "Bash" and isinstance(tool_input, dict):
                detail = _clip(tool_input.get("command", detail))
            entry["request"] = f"{tool_name}: {detail}" if detail else tool_name
            if tool_name == "AskUserQuestion" and isinstance(tool_input, dict):
                asked = [str(q.get("question", "")) for q in
                         tool_input.get("questions") or [] if isinstance(q, dict)]
                if any(asked):
                    entry["request"] = _clip("Question for you: " + " / ".join(a for a in asked if a))
        self._append(entry)
        return entry

    def _append(self, entry):
        with self._lock:
            try:
                with open(HISTORY_PATH, "a", encoding="utf-8") as f:
                    f.write(json.dumps(entry) + "\n")
                try:
                    os.chmod(HISTORY_PATH, 0o600)
                except OSError:
                    pass
                if os.path.getsize(HISTORY_PATH) > HISTORY_MAX_BYTES:
                    self._trim()
            except OSError as e:
                daemon_log(f"History write failed: {e}")

    def _trim(self):
        with open(HISTORY_PATH, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()[-HISTORY_KEEP:]
        tmp = HISTORY_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.writelines(lines)
        os.replace(tmp, HISTORY_PATH)

    def clear(self):
        with self._lock:
            try:
                open(HISTORY_PATH, "w").close()
                os.chmod(HISTORY_PATH, 0o600)
            except OSError as e:
                daemon_log(f"History clear failed: {e}")

    def set_spoken(self, entry_id, text, spoken):
        """Append an update record: the line MEERA picked and whether it was voiced."""
        self._append({"update": entry_id, "text": text, "spoken": spoken})

    def read(self, limit=200, include_imported=False):
        """Newest first. Entries recovered from the old log (no chat or
        actions) are left out unless include_imported is set."""
        with self._lock:
            try:
                with open(HISTORY_PATH, encoding="utf-8", errors="replace") as f:
                    lines = f.readlines()
            except OSError:
                return []
        entries, updates = [], {}
        for line in lines:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if "update" in rec:
                updates[rec["update"]] = rec
            elif "id" in rec:
                if rec.get("imported") and not include_imported:
                    continue
                entries.append(rec)
        entries = entries[-limit:]
        titles = {}
        for e in entries:
            if not e.get("chat") and not e.get("imported") and e.get("session_id"):
                sid = e["session_id"]
                if sid not in titles:
                    titles[sid] = chat_title(find_transcript(sid))
                e["chat"] = titles[sid]
            u = updates.get(e["id"])
            if u:
                e["text"] = u.get("text", e.get("text", ""))
                e["spoken"] = bool(u.get("spoken"))
        entries.reverse()
        return entries

    def _import_from_log(self):
        """First run: rebuild past notifications from meerad.log (no chat/actions)."""
        try:
            with open(LOG_PATH, encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
        except OSError:
            return
        queued = re.compile(r"Speech queued: event=(\w+), project=(.*)$")
        spoke = re.compile(r"^\[([\d\- :.]+)\] Speaking: (.*) \(event=(\w+)\)$")
        last_project = {}
        out = []
        for line in lines:
            line = line.rstrip("\n")
            m = queued.search(line)
            if m:
                last_project[m.group(1)] = m.group(2)
                continue
            m = spoke.match(line)
            if not m:
                continue
            try:
                ts = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S.%f").timestamp()
            except ValueError:
                continue
            event = m.group(3)
            out.append({
                "id": f"{int(ts * 1000)}-log{len(out)}", "time": ts,
                "event": event, "project": last_project.get(event, ""),
                "cwd": "", "session_id": "", "text": m.group(2),
                "spoken": True, "prompt": "", "prompt_time": None,
                "reply": "", "request": "", "actions": [], "imported": True,
            })
        out = out[-HISTORY_KEEP:]
        try:
            with open(HISTORY_PATH, "w", encoding="utf-8") as f:
                for e in out:
                    f.write(json.dumps(e) + "\n")
            os.chmod(HISTORY_PATH, 0o600)
            daemon_log(f"History: imported {len(out)} past notifications from the log")
        except OSError as e:
            daemon_log(f"History import failed: {e}")


# ---------------------------------------------------------------------------
# Session registry
# ---------------------------------------------------------------------------
class SessionRegistry:
    def __init__(self):
        self._lock = threading.Lock()
        self._sessions = {}
        self._load()

    def _load(self):
        try:
            with open(SESSIONS_PATH) as f:
                data = json.load(f)
            now = time.time()
            for sid, sess in data.items():
                if now - sess.get("last_event_time", 0) < STALE_TIMEOUT:
                    self._sessions[sid] = sess
            daemon_log(f"Loaded {len(self._sessions)} sessions from disk")
        except (FileNotFoundError, json.JSONDecodeError):
            daemon_log("No persisted sessions, starting fresh")

    def _persist(self):
        tmp = SESSIONS_PATH + f".{os.getpid()}"
        with open(tmp, "w") as f:
            json.dump(self._sessions, f, indent=2)
        os.replace(tmp, SESSIONS_PATH)

    def update(self, session_id, hook_data):
        hook_event = hook_data.get("hook_event_name", "")
        cwd = hook_data.get("cwd", "")
        project = os.path.basename(cwd).replace("-", " ").replace("_", " ")
        tool_name = hook_data.get("tool_name", "")
        tool_input = hook_data.get("tool_input", {})
        now = time.time()

        with self._lock:
            if hook_event == "SessionEnd":
                removed = self._sessions.pop(session_id, None)
                self._persist()
                if removed:
                    daemon_log(f"Session removed: {session_id[:8]} ({project})")
                return None

            sess = self._sessions.get(session_id, {
                "project": project,
                "cwd": cwd,
                "state": "idle",
                "tool": "",
                "detail": "",
                "last_event_time": now,
                "waiting_since": None,
            })

            sess["project"] = project
            sess["cwd"] = cwd
            sess["last_event_time"] = now

            if hook_event == "SessionStart":
                sess["state"] = "idle"
                sess["tool"] = ""
                sess["detail"] = ""
                sess["waiting_since"] = None
            elif hook_event in ("UserPromptSubmit", "PreToolUse", "PostToolUse"):
                sess["state"] = "working"
                sess["waiting_since"] = None
                if hook_event in ("PreToolUse", "PostToolUse"):
                    sess["tool"] = tool_name
                    sess["detail"] = extract_tool_detail(tool_name, tool_input)
                else:
                    sess["tool"] = ""
                    sess["detail"] = ""
            elif hook_event == "Notification":
                ntype = hook_data.get("type", "")
                if ntype == "permission_prompt":
                    sess["state"] = "waiting"
                    sess["waiting_since"] = sess["waiting_since"] or now
            elif hook_event == "PermissionRequest":
                sess["state"] = "waiting"
                sess["waiting_since"] = sess["waiting_since"] or now
                if tool_name == "ExitPlanMode":
                    sess["detail"] = "plan approval"
                else:
                    sess["detail"] = f"permission: {tool_name}"
            elif hook_event == "Stop":
                sess["state"] = "done"
                sess["tool"] = ""
                sess["detail"] = ""
                sess["waiting_since"] = None
            elif hook_event == "PreCompact":
                sess["state"] = "compacting"
                sess["tool"] = ""
                sess["detail"] = ""
                sess["waiting_since"] = None

            self._sessions[session_id] = sess
            self._persist()
            return sess["state"]

    def get_session(self, session_id):
        with self._lock:
            sess = self._sessions.get(session_id)
            if sess is None:
                return None
            return dict(sess, session_id=session_id)

    def get_all(self):
        with self._lock:
            return dict(self._sessions)

    def cleanup_stale(self):
        now = time.time()
        with self._lock:
            stale = [sid for sid, s in self._sessions.items()
                     if now - s.get("last_event_time", 0) > STALE_TIMEOUT]
            for sid in stale:
                del self._sessions[sid]
            if stale:
                self._persist()
                daemon_log(f"Cleanup: removed {len(stale)} stale session(s)")
        return len(stale)

    def save(self):
        with self._lock:
            self._persist()


# ---------------------------------------------------------------------------
# Speech queue
# ---------------------------------------------------------------------------
class SpeechWorker:
    def __init__(self, sse=None, registry=None, history=None):
        self._history = history
        self._queue = queue.Queue()
        self._last_speech = {}  # (session_id, event) → timestamp
        self._lock = threading.Lock()
        self._sse = sse
        self._registry = registry
        self._thread = threading.Thread(target=self._worker, daemon=True,
                                        name="speech-worker")
        self._thread.start()

    def enqueue(self, session_id, event, project, config, entry_id=None):
        # Dedupe: skip if same session+event spoke within SPEECH_DEDUPE_S
        now = time.time()
        key = (session_id, event)
        with self._lock:
            last = self._last_speech.get(key, 0)
            if now - last < SPEECH_DEDUPE_S:
                daemon_log(f"Speech deduped: {event} for {project} "
                           f"(last {now - last:.1f}s ago)")
                return
            self._last_speech[key] = now

        self._queue.put((session_id, event, project, config, entry_id))
        daemon_log(f"Speech queued: event={event}, project={project}")

    def run_between(self, job):
        """Run job on the speech thread, so it never overlaps an announcement."""
        self._queue.put(job)

    def _worker(self):
        while True:
            try:
                job = self._queue.get()
                if callable(job):
                    job()
                    continue
                session_id, event, project, config, entry_id = job
                self._do_speak(session_id, event, project, config, entry_id)
            except Exception as e:
                daemon_log(f"Speech worker error: {e}")
            finally:
                self._queue.task_done()

    def _do_speak(self, session_id, event, project, config, entry_id=None):
        if is_muted():
            daemon_log(f"Speech skipped (muted): event={event}")
            return
        if project == SELF_PROJECT:
            daemon_log(f"Speech skipped (own project): event={event}")
            return

        voiced = voice_enabled(config) and (
            session_id.startswith("dashboard-test") or
            should_speak(event, project, config))
        if not voiced and not visual_enabled(config):
            daemon_log(f"Speech skipped (switched off for this event, project "
                       f"or hour): event={event}, project={project}")
            return

        name = config.get("name", "Master")
        message, effective_event = pick_message(event, name, project, config)
        daemon_log(f"Speaking: {message} (event={effective_event}, voiced={voiced})")
        if self._history and entry_id:
            self._history.set_spoken(entry_id, message, voiced)

        # Broadcast speech_start
        if self._sse:
            session_dict = None
            if self._registry:
                session_dict = self._registry.get_session(session_id)
            self._sse.broadcast("speech_start", {
                "session_id": session_id,
                "project": project,
                "event": effective_event,
                "text": message,
                "session": session_dict,
                "timestamp": time.time(),
            })

        try:
            if voiced:
                speak(message, effective_event, config)
            else:
                # Visual-only mode: no audio, just hold the text on the island
                time.sleep(float(config.get("visual_hold_s", 3)))
        except Exception as e:
            daemon_log(f"Speech playback error: {e}")
        finally:
            # Always broadcast speech_end, even if speak() fails
            if self._sse:
                self._sse.broadcast("speech_end", {
                    "session_id": session_id,
                    "project": project,
                    "timestamp": time.time(),
                })


# ---------------------------------------------------------------------------
# SSE manager
# ---------------------------------------------------------------------------
class SSEManager:
    def __init__(self):
        self._lock = threading.Lock()
        self._clients = []  # list of (wfile, addr)

    def add_client(self, wfile, addr):
        with self._lock:
            self._clients.append((wfile, addr))
        daemon_log(f"SSE client connected: {addr}")

    def remove_client(self, wfile):
        with self._lock:
            self._clients = [(w, a) for w, a in self._clients if w is not wfile]

    def broadcast(self, event_type, data):
        payload = f"event: {event_type}\ndata: {json.dumps(data)}\n\n"
        encoded = payload.encode("utf-8")
        with self._lock:
            dead = []
            for wfile, addr in self._clients:
                try:
                    wfile.write(encoded)
                    wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    dead.append(wfile)
            if dead:
                self._clients = [(w, a) for w, a in self._clients
                                 if w not in dead]
                daemon_log(f"Removed {len(dead)} dead SSE client(s)")


# ---------------------------------------------------------------------------
# Prewarm
# ---------------------------------------------------------------------------
def do_prewarm(cwd, config):
    if config.get("engine") != "edge" or not voice_enabled(config):
        return
    name = config.get("name", "Master")
    project = os.path.basename(cwd).replace("-", " ").replace("_", " ")
    if not project or project == SELF_PROJECT:
        return

    all_lines = []
    for evt in ("greeting", "stop", "permission", "plan", "compact"):
        all_lines.extend(get_all_lines(evt, name, project, config))

    cached = 0
    for msg, eff_event in all_lines:
        if msg and render_edge_to_cache(msg, eff_event, config):
            cached += 1
    daemon_log(f"Prewarm: {cached}/{len(all_lines)} cached for '{project}'")


# ---------------------------------------------------------------------------
# Stale session cleanup loop
# ---------------------------------------------------------------------------
def cleanup_loop(registry):
    while True:
        time.sleep(CLEANUP_INTERVAL)
        try:
            registry.cleanup_stale()
        except Exception as e:
            daemon_log(f"Cleanup error: {e}")


# ---------------------------------------------------------------------------
# Control (settings and actions for the dashboard)
# ---------------------------------------------------------------------------
def _num(lo, hi, integer=False):
    def check(v):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError("must be a number")
        if not lo <= v <= hi:
            raise ValueError(f"must be between {lo} and {hi}")
        return int(v) if integer else float(v)
    return check


def _text(max_len, pattern=None):
    def check(v):
        if not isinstance(v, str) or not v.strip() or len(v) > max_len:
            raise ValueError(f"must be text of 1 to {max_len} characters")
        if pattern and not re.fullmatch(pattern, v.strip()):
            raise ValueError("has an unexpected format")
        return v.strip()
    return check


def _choice(*options):
    def check(v):
        if v not in options:
            raise ValueError("must be one of: " + ", ".join(options))
        return v
    return check


def _lines(v):
    if not isinstance(v, list) or not v or len(v) > 30:
        raise ValueError("must be a list of 1 to 30 lines")
    out = []
    for line in v:
        if not isinstance(line, str) or not line.strip() or len(line) > 200:
            raise ValueError("each line must be 1 to 200 characters")
        try:
            line.format(name="x", project="y")
        except (KeyError, IndexError, ValueError):
            raise ValueError("lines may only use {name} and {project}")
        out.append(line.strip())
    return out


def _events(v):
    if not isinstance(v, dict):
        raise ValueError("must be an object")
    return {e: bool(v.get(e, True)) for e in EVENTS}


def _projects(v):
    if not isinstance(v, list) or len(v) > 200:
        raise ValueError("must be a list")
    return sorted({str(p)[:100] for p in v if str(p).strip()})


def _quiet(v):
    if not isinstance(v, dict):
        raise ValueError("must be an object")
    clock = _text(5, r"([01]\d|2[0-3]):[0-5]\d")
    return {"enabled": bool(v.get("enabled")),
            "start": clock(v.get("start", "22:00")),
            "end": clock(v.get("end", "08:00"))}


# Every setting the dashboard may change, with its validator.
SETTINGS = {
    "mode": _choice(*MODES),
    "name": _text(40),
    "engine": _choice("edge", "say"),
    "edge_voice": _text(80, r"[A-Za-z]{2,3}-[A-Za-z0-9-]+"),
    "edge_rate": _text(6, r"[+-]\d{1,3}%"),
    "voice": _text(60),
    "rate": _num(90, 400, integer=True),
    "preset": _choice("sage", "golem", "none"),
    "robot_mix": _num(0, 1),
    "speech_volume": _num(0, 100, integer=True),
    "gain": _num(0.2, 8),
    "intro_gain": _num(0, 1),
    "duck_percent": _num(1, 100, integer=True),
    "repeat_window_s": _num(0, 3600, integer=True),
    "visual_hold_s": _num(1, 30),
    "windows_volume": _num(0, 100, integer=True),
    "windows_rate": _num(-10, 10, integer=True),
    "windows_voice": lambda v: str(v)[:80],
    "speak_events": _events,
    "muted_projects": _projects,
    "quiet_hours": _quiet,
    "stop_lines": _lines,
    "permission_lines": _lines,
    "permission_repeat_lines": _lines,
    "plan_lines": _lines,
    "compact_lines": _lines,
    "greeting_lines": _lines,
}


# Changing any of these makes every cached clip stale
VOICE_KEYS = {"name", "engine", "edge_voice", "edge_rate", "preset", "robot_mix",
              "intro_gain", "stop_lines", "permission_lines",
              "permission_repeat_lines", "plan_lines", "compact_lines",
              "greeting_lines"}
_prewarm_timer = None
_prewarm_lock = threading.Lock()


def prewarm_soon():
    """Render the phrases of every open session in the new voice, so the
    next announcement does not have to fall back to the system voice."""
    global _prewarm_timer

    def go():
        if not _prewarm_lock.acquire(blocking=False):
            return
        try:
            config = load_config()
            registry = MeeraHandler.registry
            sessions = registry.get_all() if registry else {}
            if isinstance(sessions, dict):
                sessions = list(sessions.values())
            for cwd in sorted({s.get("cwd", "") for s in sessions if s.get("cwd")}):
                do_prewarm(cwd, config)
        except Exception as e:
            daemon_log(f"Prewarm after settings change failed: {e}")
        finally:
            _prewarm_lock.release()

    if _prewarm_timer:
        _prewarm_timer.cancel()
    _prewarm_timer = threading.Timer(3, go)   # wait for the sliders to settle
    _prewarm_timer.daemon = True
    _prewarm_timer.start()


def _meera_cli(*args):
    """Command line for the meera command on this OS."""
    if IS_WINDOWS:
        return [sys.executable, os.path.join(MEERA_DIR, "meera_cli.py"), *args]
    return [os.path.join(MEERA_DIR, "meera"), *args]


def _island_running():
    try:
        if IS_WINDOWS:
            return os.path.exists(os.path.join(MEERA_STATE_DIR, "island.pid"))
        return _run(["pgrep", "-f", "MeeraIsland.app/Contents/MacOS/MeeraIsland"],
                    stdout=subprocess.DEVNULL, timeout=3).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def control_state(start_time):
    config = load_config()
    shown = {k: config.get(k) for k in SETTINGS}
    for event in ("compact", "greeting"):
        # Not set: show the built-in phrase so it can be edited
        if not shown.get(f"{event}_lines"):
            shown[f"{event}_lines"] = [
                format_message(event, "{name}", "{project}", config)]
    return {
        "config": shown,
        "muted": is_muted(),
        "quiet_now": in_quiet_hours(config),
        "status": {
            "uptime": round(time.time() - start_time),
            "platform": "windows" if IS_WINDOWS else "mac",
            "edge_tts": bool(EDGE_TTS),
            "ffmpeg": bool(shutil.which("ffmpeg")),
            "nowplaying": bool(shutil.which("nowplaying-cli")),
            "island_running": _island_running(),
        },
        "events": list(EVENTS),
    }


_voices_cache = {}


def control_voices():
    """Voices the user can pick: neural (edge-tts) and the system's own."""
    if _voices_cache:
        return _voices_cache
    neural, system = [], []
    if EDGE_TTS:
        try:
            out = _run([*EDGE_CMD, "--list-voices"], capture_output=True,
                       text=True, timeout=25).stdout
            for line in out.splitlines():
                parts = line.split()
                if parts and re.fullmatch(r"[a-z]{2,3}-[A-Za-z0-9]+-\w+", parts[0]):
                    neural.append({"id": parts[0],
                                   "gender": parts[1] if len(parts) > 1 else ""})
        except (OSError, subprocess.TimeoutExpired):
            pass
    if not IS_WINDOWS:
        try:
            out = _run(["say", "-v", "?"], capture_output=True, text=True,
                       timeout=10).stdout
            for line in out.splitlines():
                m = re.match(r"^(.+?)\s{2,}([a-z]{2}_[A-Z0-9]{2,3})", line)
                if m:
                    system.append({"id": m.group(1).strip(), "lang": m.group(2)})
        except (OSError, subprocess.TimeoutExpired):
            pass
    if neural or system:
        _voices_cache.update({"neural": neural, "system": system})
    return {"neural": neural, "system": system}


def control_set_config(body):
    """Validate and save settings to ~/.meera/config.json."""
    clean = {}
    for key, value in body.items():
        if key not in SETTINGS:
            raise ValueError(f"Unknown setting: {key}")
        try:
            clean[key] = SETTINGS[key](value)
        except ValueError as e:
            raise ValueError(f"{key} {e}")
    for key, value in clean.items():
        if key != "mode":
            set_user_config(key, value)
    daemon_log(f"Control: saved {', '.join(clean) or 'nothing'}")
    if VOICE_KEYS & set(clean):
        prewarm_soon()
    if "mode" in clean:
        set_user_config("mode", clean["mode"])
        # The meera command also starts or stops the island (may build it)
        def switch():
            try:
                _run(_meera_cli("mode", clean["mode"]), stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, timeout=600)
            except (OSError, subprocess.TimeoutExpired) as e:
                daemon_log(f"Control: mode switch failed: {e}")
        threading.Thread(target=switch, daemon=True, name="mode-switch").start()
    return {"ok": True, "saved": list(clean)}


def control_action(body, speech, history):
    action = body.get("action")
    if action == "mute":
        open(MUTE_PATH, "w").close()
    elif action == "unmute":
        try:
            os.remove(MUTE_PATH)
        except FileNotFoundError:
            pass
    elif action == "test":
        event = body.get("event") if body.get("event") in EVENTS else "stop"
        speech.enqueue(f"dashboard-test-{time.time()}", event, "demo project",
                       load_config())
    elif action == "cache-clear":
        def wipe():
            # Also forget that the neural voice was failing, so it is retried
            shutil.rmtree(CACHE_DIR, ignore_errors=True)
            for path in (LINE_STATE_PATH, EDGE_DOWN_PATH):
                try:
                    os.remove(path)
                except OSError:
                    pass
        speech.run_between(wipe)
    elif action in ("island-restart", "island-hide", "island-stop"):
        _spawn_detached(_meera_cli("island", action.split("-", 1)[1]))
    elif action == "daemon-restart":
        if IS_WINDOWS:
            _spawn_detached(_meera_cli("daemon", "restart"))
        else:
            _spawn_detached(["launchctl", "kickstart", "-k",
                             f"gui/{os.getuid()}/com.meera.meerad"])
    elif action == "history-clear":
        history.clear()
    elif action == "reset":
        keys = body.get("keys")
        if keys is not None and not (isinstance(keys, list) and
                                     all(k in SETTINGS for k in keys)):
            raise ValueError("keys must be a list of setting names")
        remove_user_config(keys)
    else:
        raise ValueError("Unknown action")
    daemon_log(f"Control: action {action}")
    return {"ok": True}


# ---------------------------------------------------------------------------
# HTTP handler
# ---------------------------------------------------------------------------
class MeeraHandler(http.server.BaseHTTPRequestHandler):
    auth_token = None
    registry = None
    speech = None
    sse = None
    history = None
    start_time = None

    def log_message(self, fmt, *args):
        daemon_log(f"HTTP {args[0] if args else fmt}")

    def _check_auth(self):
        origin = self.headers.get("Origin")
        if origin and origin not in (f"http://127.0.0.1:{BIND_PORT}",
                                     f"http://localhost:{BIND_PORT}"):
            # Only MEERA's own dashboard page may call from a browser
            self.send_error(403, "Origin not allowed")
            return False
        token = self.headers.get("X-Meera-Token", "")
        if token != self.auth_token:
            self.send_error(401, "Invalid or missing token")
            return False
        return True

    def _send_json(self, data, status=200):
        body = json.dumps(data, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        try:
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass   # the client stopped waiting; nothing to do

    def do_GET(self):
        if self.path == "/health":
            uptime = time.time() - self.start_time
            self._send_json({"ok": True, "uptime": round(uptime, 1)})
            return

        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/dashboard":
            # Static page, no data in it: the page's script fetches /history
            # with the token it is given in the URL fragment.
            try:
                with open(DASHBOARD_PATH, "rb") as f:
                    body = f.read()
            except OSError:
                self.send_error(404, "dashboard.html missing")
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy",
                             "default-src 'self' 'unsafe-inline'; "
                             "frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)
            return

        if not self._check_auth():
            return

        if parsed.path == "/history":
            query = urllib.parse.parse_qs(parsed.query)
            try:
                limit = max(1, min(2000, int(query.get("limit", ["300"])[0])))
            except ValueError:
                limit = 300
            older = query.get("older", ["0"])[0] == "1"
            self._send_json(self.history.read(limit, include_imported=older))
            return

        if parsed.path == "/control":
            self._send_json(control_state(self.start_time))
            return

        if parsed.path == "/control/voices":
            self._send_json(control_voices())
            return

        if parsed.path == "/chats/ready":
            # Read-only report of chats whose work is merged (see meera_chats.py)
            import meera_chats
            live = {sid: sess.get("state")
                    for sid, sess in self.registry.get_all().items()}
            try:
                self._send_json(meera_chats.ready_chats(live))
            except Exception as e:
                daemon_log(f"chats/ready failed: {e}")
                self.send_error(500, "Could not read the chat list")
            return

        if self.path == "/sessions":
            sessions = self.registry.get_all()
            result = []
            for sid, sess in sessions.items():
                entry = dict(sess, session_id=sid)
                result.append(entry)
            self._send_json(result)
            return

        if self.path == "/events":
            self._handle_sse()
            return

        self.send_error(404, "Not found")

    def do_POST(self):
        if not self._check_auth():
            return

        if self.path == "/hook":
            self._handle_hook()
            return

        if self.path in ("/control/config", "/control/action"):
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError("expected an object")
            except (ValueError, TypeError) as e:
                self.send_error(400, f"Invalid JSON: {e}")
                return
            try:
                if self.path == "/control/config":
                    result = control_set_config(body)
                else:
                    result = control_action(body, self.speech, self.history)
            except ValueError as e:
                self._send_json({"ok": False, "error": str(e)}, status=400)
                return
            self._send_json(result)
            return

        self.send_error(404, "Not found")

    def _handle_hook(self):
        content_length = int(self.headers.get("Content-Length", 0))
        if content_length == 0:
            self.send_error(400, "Empty body")
            return

        try:
            body = self.rfile.read(content_length)
            hook_data = json.loads(body)
        except (json.JSONDecodeError, ValueError) as e:
            self.send_error(400, f"Invalid JSON: {e}")
            return

        session_id = hook_data.get("session_id", "")
        hook_event = hook_data.get("hook_event_name", "")

        if not session_id:
            self.send_error(400, "Missing session_id")
            return

        # Update session registry
        new_state = self.registry.update(session_id, hook_data)

        cwd = hook_data.get("cwd", "")
        project = os.path.basename(cwd).replace("-", " ").replace("_", " ")
        tool_name = hook_data.get("tool_name", "")

        daemon_log(f"Hook: event={hook_event}, session={session_id[:8]}, "
                   f"project={project}, tool={tool_name}")

        # Broadcast to SSE clients
        sse_data = {
            "session_id": session_id,
            "hook_event": hook_event,
            "project": project,
            "state": new_state,
            "tool": tool_name,
            "detail": extract_tool_detail(tool_name,
                                          hook_data.get("tool_input", {})),
            "session": self.registry.get_session(session_id),
            "timestamp": time.time(),
        }
        self.sse.broadcast("hook", sse_data)

        # Speech + prewarm
        config = load_config()
        tool_input = hook_data.get("tool_input") or {}

        # History: remember the chat and the actions of the current task
        if hook_event == "UserPromptSubmit":
            self.history.on_prompt(session_id, hook_data.get("prompt", ""))
        elif hook_event == "PreToolUse":
            self.history.on_tool(session_id, tool_name, tool_input)
        elif hook_event == "SessionEnd":
            self.history.forget(session_id)

        def notify(event):
            entry = self.history.record(session_id, event, project, hook_data)
            self.speech.enqueue(session_id, event, project, config, entry["id"])

        if hook_event == "SessionStart":
            threading.Thread(
                target=do_prewarm, args=(cwd, config),
                daemon=True, name=f"prewarm-{session_id[:8]}"
            ).start()

        elif hook_event == "Stop":
            notify("stop")

        elif hook_event == "PermissionRequest":
            notify("plan" if tool_name == "ExitPlanMode" else "permission")

        elif hook_event == "PreCompact":
            notify("compact")

        # Notification only updates state, no speech

        self._send_json({"ok": True, "state": new_state})

    def _handle_sse(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        # Send current snapshot
        sessions = self.registry.get_all()
        init_data = json.dumps({"sessions": sessions})
        self.wfile.write(f"event: init\ndata: {init_data}\n\n".encode())
        self.wfile.flush()

        self.sse.add_client(self.wfile, self.client_address)
        try:
            while True:
                time.sleep(30)
                try:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    break
        finally:
            self.sse.remove_client(self.wfile)


class ThreadedHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


# ---------------------------------------------------------------------------
# Startup diagnostics
# ---------------------------------------------------------------------------
def log_diagnostics():
    daemon_log(f"Python: {sys.executable} ({sys.version.split()[0]})")
    daemon_log(f"Mode: {load_config()['mode']}")
    daemon_log(f"edge-tts: {EDGE_TTS or 'MISSING'}")
    ffmpeg = shutil.which("ffmpeg")
    daemon_log(f"ffmpeg: {ffmpeg or 'MISSING'}")
    nowplaying = shutil.which("nowplaying-cli")
    daemon_log(f"nowplaying-cli: {nowplaying or 'MISSING'}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    token = ensure_token()
    try:
        with open(PID_PATH, "w") as f:
            f.write(str(os.getpid()))
    except OSError:
        pass

    daemon_log("=" * 60)
    daemon_log(f"meerad starting on {BIND_HOST}:{BIND_PORT}")
    daemon_log(f"PID: {os.getpid()}")
    daemon_log(f"Token: {TOKEN_PATH}")
    log_diagnostics()

    registry = SessionRegistry()
    sse = SSEManager()
    history = History()
    speech_worker = SpeechWorker(sse=sse, registry=registry, history=history)

    MeeraHandler.auth_token = token
    MeeraHandler.registry = registry
    MeeraHandler.speech = speech_worker
    MeeraHandler.sse = sse
    MeeraHandler.history = history
    MeeraHandler.start_time = time.time()

    # Cleanup thread
    threading.Thread(target=cleanup_loop, args=(registry,),
                     daemon=True, name="cleanup").start()

    # Graceful shutdown
    def handle_signal(signum, frame):
        daemon_log(f"Signal {signum} received, shutting down...")
        registry.save()
        daemon_log("Sessions saved. Exiting.")
        sys.exit(0)

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    server = ThreadedHTTPServer((BIND_HOST, BIND_PORT), MeeraHandler)
    daemon_log(f"Listening on {BIND_HOST}:{BIND_PORT}")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        daemon_log("Keyboard interrupt")
    finally:
        registry.save()
        server.server_close()
        daemon_log("Server stopped.")


if __name__ == "__main__":
    main()
