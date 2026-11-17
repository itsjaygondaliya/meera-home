#!/usr/bin/env python3
"""meera_island.py - on-screen island for MEERA (used on Windows).

A small always-on-top strip at the top of the screen that lists every
coding-agent session and its state. It reads the live event stream from the
MEERA daemon. Needs only Python's built-in tkinter.

  hover / click   expand the session list (click pins it open)
  drag            move it
  right-click     quit
"""

import json
import os
import queue
import sys
import threading
import time
import urllib.request

try:
    import tkinter as tk
except ImportError:
    sys.stderr.write("tkinter is not available in this Python.\n")
    sys.exit(1)

EVENTS_URL = "http://127.0.0.1:7777/events"
STATE_DIR = os.path.expanduser("~/.meera")
TOKEN_PATH = os.path.join(STATE_DIR, "token")
PID_PATH = os.path.join(STATE_DIR, "island.pid")

BG = "#101014"
FG = "#f2f2f5"
DIM = "#8a8a94"
COLORS = {
    "working": "#4da3ff",
    "waiting": "#ffb020",
    "plan": "#b98cff",
    "done": "#3ddc84",
    "compacting": "#9aa0a6",
    "idle": "#5a5a64",
}
LABELS = {
    "working": "working",
    "waiting": "needs you",
    "plan": "plan ready",
    "done": "done",
    "compacting": "compacting",
    "idle": "idle",
}
FONT = "Segoe UI" if sys.platform == "win32" else "Helvetica"


def read_token():
    try:
        with open(TOKEN_PATH) as f:
            return f.read().strip()
    except OSError:
        return ""


def sse_reader(events):
    """Background thread: follow the daemon's event stream forever."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    backoff = 1
    while True:
        try:
            req = urllib.request.Request(
                EVENTS_URL, headers={"X-Meera-Token": read_token()})
            with opener.open(req, timeout=90) as resp:
                events.put(("connected", {}))
                backoff = 1
                name, data = "", ""
                for raw in resp:
                    line = raw.decode("utf-8", "replace").rstrip("\r\n")
                    if not line:
                        if name and data:
                            try:
                                events.put((name, json.loads(data)))
                            except ValueError:
                                pass
                        name, data = "", ""
                    elif line.startswith("event: "):
                        name = line[7:]
                    elif line.startswith("data: "):
                        data = line[6:]
        except Exception:
            pass
        events.put(("disconnected", {}))
        time.sleep(backoff)
        backoff = min(backoff * 2, 30)


def session_state(sess):
    state = sess.get("state", "idle")
    if state == "waiting" and "plan" in str(sess.get("detail", "")):
        return "plan"
    return state if state in COLORS else "idle"


class Island:
    def __init__(self, demo=False):
        self.root = tk.Tk()
        self.root.title("MEERA")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        try:
            self.root.attributes("-alpha", 0.95)
        except tk.TclError:
            pass
        self.root.configure(bg=BG)

        self.sessions = {}
        self.connected = False
        self.speaking_text = None
        self.pinned = False
        self.hover = False
        self.expand_until = 0.0
        self.moved = False
        self._drag = None
        self._dragged = False
        self._last_sig = None

        self.frame = tk.Frame(self.root, bg=BG, padx=14, pady=7)
        self.frame.pack()
        for seq, fn in (("<Enter>", self._enter), ("<Leave>", self._leave),
                        ("<Button-3>", self._quit), ("<Button-2>", self._quit)):
            self.root.bind(seq, fn)

        self.events = queue.Queue()
        if demo:
            now = time.time()
            self.connected = True
            self.sessions = {
                "a": {"project": "alpha crm", "state": "waiting",
                      "detail": "permission: Bash", "last_event_time": now},
                "b": {"project": "beta shop", "state": "working",
                      "detail": "cart.ts", "last_event_time": now},
                "c": {"project": "gamma api", "state": "done",
                      "detail": "", "last_event_time": now},
            }
            self.pinned = True
            self.speaking_text = "Master, alpha crm requires your approval."
        else:
            threading.Thread(target=sse_reader, args=(self.events,),
                             daemon=True).start()
        self._tick()

    # ---- events ----------------------------------------------------------
    def _apply(self, name, data):
        if name == "connected":
            self.connected = True
        elif name == "disconnected":
            self.connected = False
        elif name == "init":
            self.sessions = dict(data.get("sessions") or {})
        elif name == "hook":
            sid = data.get("session_id")
            if not sid:
                return
            if data.get("hook_event") == "SessionEnd":
                self.sessions.pop(sid, None)
            elif isinstance(data.get("session"), dict):
                self.sessions[sid] = data["session"]
        elif name == "speech_start":
            self.speaking_text = data.get("text") or ""
        elif name == "speech_end":
            self.speaking_text = None
            self.expand_until = time.time() + 4

    def _tick(self):
        try:
            while True:
                self._apply(*self.events.get_nowait())
        except queue.Empty:
            pass
        self._render()
        self.root.after(250, self._tick)

    # ---- drawing ---------------------------------------------------------
    def _bind_drag(self, widget):
        widget.bind("<ButtonPress-1>", self._press)
        widget.bind("<B1-Motion>", self._motion)
        widget.bind("<ButtonRelease-1>", self._release)

    def _label(self, parent, text, fg=FG, size=10, bold=False, **grid):
        lbl = tk.Label(parent, text=text, fg=fg, bg=BG,
                       font=(FONT, size, "bold" if bold else "normal"))
        lbl.grid(**grid)
        self._bind_drag(lbl)
        return lbl

    def _render(self):
        ordered = sorted(
            self.sessions.values(),
            key=lambda s: (session_state(s) not in ("waiting", "plan"),
                           -float(s.get("last_event_time") or 0)))
        waiting = sum(1 for s in ordered
                      if session_state(s) in ("waiting", "plan"))
        expanded = bool(self.speaking_text is not None or self.pinned
                        or self.hover or time.time() < self.expand_until)
        sig = (self.connected, self.speaking_text, expanded,
               tuple((s.get("project"), session_state(s), s.get("detail"))
                     for s in ordered))
        if sig == self._last_sig:
            return
        self._last_sig = sig

        for child in self.frame.winfo_children():
            child.destroy()
        self._bind_drag(self.frame)

        if not self.connected:
            dot, summary = COLORS["idle"], "MEERA  -  daemon not running"
        elif not ordered:
            dot, summary = COLORS["idle"], "MEERA  -  no sessions"
        else:
            dot = COLORS["waiting"] if waiting else COLORS[session_state(ordered[0])]
            n = len(ordered)
            summary = f"MEERA  -  {n} session{'s' if n != 1 else ''}"
            if waiting:
                summary += f", {waiting} need{'s' if waiting == 1 else ''} you"
        self._label(self.frame, "●", fg=dot, size=11, row=0, column=0, sticky="w")
        self._label(self.frame, summary, bold=True, row=0, column=1,
                    columnspan=2, sticky="w", padx=(6, 0))

        row = 1
        if expanded and self.speaking_text:
            self._label(self.frame, self.speaking_text, size=11, row=row,
                        column=0, columnspan=3, sticky="w", pady=(6, 2))
            row += 1
        if expanded:
            for s in ordered[:12]:
                st = session_state(s)
                self._label(self.frame, "●", fg=COLORS[st], row=row,
                            column=0, sticky="w", pady=(3, 0))
                self._label(self.frame, str(s.get("project") or "?")[:28],
                            row=row, column=1, sticky="w", padx=(6, 14), pady=(3, 0))
                detail = LABELS[st]
                if st == "working" and s.get("detail"):
                    detail = str(s["detail"])[:36]
                self._label(self.frame, detail, fg=DIM, row=row, column=2,
                            sticky="w", pady=(3, 0))
                row += 1

        self.root.update_idletasks()
        w, h = self.frame.winfo_reqwidth(), self.frame.winfo_reqheight()
        if self.moved:
            x, y = self.root.winfo_x(), self.root.winfo_y()
        else:
            x, y = (self.root.winfo_screenwidth() - w) // 2, 8
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    # ---- interaction -----------------------------------------------------
    def _enter(self, _e):
        self.hover = True

    def _leave(self, _e):
        # <Leave> also fires when moving onto a child label; check the pointer
        x, y = self.root.winfo_pointerxy()
        inside = (self.root.winfo_rootx() <= x < self.root.winfo_rootx() + self.root.winfo_width()
                  and self.root.winfo_rooty() <= y < self.root.winfo_rooty() + self.root.winfo_height())
        self.hover = inside

    def _press(self, e):
        self._drag = (e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y())
        self._dragged = False

    def _motion(self, e):
        if self._drag:
            self._dragged = True
            self.moved = True
            self.root.geometry(f"+{e.x_root - self._drag[0]}+{e.y_root - self._drag[1]}")

    def _release(self, _e):
        if not self._dragged:
            self.pinned = not self.pinned
        self._drag = None

    def _quit(self, _e=None):
        self.root.destroy()

    def run(self):
        self.root.mainloop()


def main():
    demo = "--demo" in sys.argv
    if not demo:
        try:
            os.makedirs(STATE_DIR, exist_ok=True)
            with open(PID_PATH, "w") as f:
                f.write(str(os.getpid()))
        except OSError:
            pass
    Island(demo=demo).run()


if __name__ == "__main__":
    main()
