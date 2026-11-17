#!/usr/bin/env python3
"""meerad - MEERA background HTTP daemon.

Maintains a session registry across all active Claude Code sessions,
serializes speech through a queue, and exposes an SSE stream.
"""

import http.server
import json
import os
import queue
import secrets
import shutil
import signal
import socketserver
import sys
import threading
import time
from datetime import datetime

# ---------------------------------------------------------------------------
# Bootstrap: add meera_home to sys.path so we can import meera.py
# ---------------------------------------------------------------------------
MEERA_DIR = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, MEERA_DIR)

from meera import (
    load_config, log, is_muted,
    speak, pick_message, get_all_lines,
    render_edge_to_cache, voice_enabled, SELF_PROJECT,
    MEERA_DIR as _MEERA_DIR, CACHE_DIR, EDGE_TTS,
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
    def __init__(self, sse=None, registry=None):
        self._queue = queue.Queue()
        self._last_speech = {}  # (session_id, event) → timestamp
        self._lock = threading.Lock()
        self._sse = sse
        self._registry = registry
        self._thread = threading.Thread(target=self._worker, daemon=True,
                                        name="speech-worker")
        self._thread.start()

    def enqueue(self, session_id, event, project, config):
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

        self._queue.put((session_id, event, project, config))
        daemon_log(f"Speech queued: event={event}, project={project}")

    def _worker(self):
        while True:
            try:
                session_id, event, project, config = self._queue.get()
                self._do_speak(session_id, event, project, config)
            except Exception as e:
                daemon_log(f"Speech worker error: {e}")
            finally:
                self._queue.task_done()

    def _do_speak(self, session_id, event, project, config):
        if is_muted():
            daemon_log(f"Speech skipped (muted): event={event}")
            return
        if project == SELF_PROJECT:
            daemon_log(f"Speech skipped (own project): event={event}")
            return

        name = config.get("name", "Master")
        message, effective_event = pick_message(event, name, project, config)
        daemon_log(f"Speaking: {message} (event={effective_event})")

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
            if voice_enabled(config):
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
# HTTP handler
# ---------------------------------------------------------------------------
class MeeraHandler(http.server.BaseHTTPRequestHandler):
    auth_token = None
    registry = None
    speech = None
    sse = None
    start_time = None

    def log_message(self, fmt, *args):
        daemon_log(f"HTTP {args[0] if args else fmt}")

    def _check_auth(self):
        if self.headers.get("Origin"):
            self.send_error(403, "Origin header not allowed")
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
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            uptime = time.time() - self.start_time
            self._send_json({"ok": True, "uptime": round(uptime, 1)})
            return

        if not self._check_auth():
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

        if hook_event == "SessionStart":
            threading.Thread(
                target=do_prewarm, args=(cwd, config),
                daemon=True, name=f"prewarm-{session_id[:8]}"
            ).start()

        elif hook_event == "Stop":
            self.speech.enqueue(session_id, "stop", project, config)

        elif hook_event == "PermissionRequest":
            if tool_name == "ExitPlanMode":
                self.speech.enqueue(session_id, "plan", project, config)
            else:
                self.speech.enqueue(session_id, "permission", project, config)

        elif hook_event == "PreCompact":
            self.speech.enqueue(session_id, "compact", project, config)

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
    speech_worker = SpeechWorker(sse=sse, registry=registry)

    MeeraHandler.auth_token = token
    MeeraHandler.registry = registry
    MeeraHandler.speech = speech_worker
    MeeraHandler.sse = sse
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
