#!/usr/bin/env python3
"""meera_cli.py - the `meera` command on Windows.

(On macOS the `meera` shell script is used instead.)
"""

import json
import os
import subprocess
import sys
import time
import urllib.request

MEERA_DIR = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, MEERA_DIR)
import meera  # noqa: E402

STATE_DIR = os.path.expanduser("~/.meera")
DAEMON_PID = os.path.join(STATE_DIR, "meerad.pid")
ISLAND_PID = os.path.join(STATE_DIR, "island.pid")
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
BASE = "http://127.0.0.1:7777"

USAGE = """MEERA - voice and on-screen notifier for AI coding agents

  meera                       greet (quick sound check)
  meera mode                  show the current mode
  meera mode voice            spoken notifications only
  meera mode visual           on-screen island only
  meera mode both             island + speech
  meera name <name>           how MEERA addresses you
  meera status                list active sessions
  meera dashboard             open the history of everything MEERA reported
  meera say "text"            speak any text
  meera mute | unmute
  meera cache-clear
  meera daemon start|stop|restart|logs
  meera island start|stop|restart|demo
"""


def _http(path, timeout=2):
    try:
        with open(os.path.join(STATE_DIR, "token")) as f:
            token = f.read().strip()
    except OSError:
        token = ""
    req = urllib.request.Request(BASE + path, headers={"X-Meera-Token": token})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return json.loads(opener.open(req, timeout=timeout).read())


def daemon_alive():
    try:
        return bool(_http("/health", timeout=1).get("ok"))
    except Exception:
        return False


def pythonw():
    """Windowless Python, so background parts never open a console."""
    cand = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return cand if os.path.isfile(cand) else sys.executable


def _kill_pidfile(path):
    try:
        with open(path) as f:
            pid = int(f.read().strip())
    except (OSError, ValueError):
        return
    if sys.platform == "win32":
        # Only kill it if that PID is still a Python process (PIDs get reused)
        try:
            out = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                capture_output=True, text=True).stdout.lower()
        except OSError:
            out = ""
        if "python" in out:
            subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        try:
            os.kill(pid, 15)
        except OSError:
            pass
    try:
        os.remove(path)
    except OSError:
        pass


def _autostart(name, script=None):
    """Add (script given) or remove (script None) a login item."""
    if sys.platform != "win32":
        return
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                        winreg.KEY_SET_VALUE) as key:
        if script:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ,
                              f'"{pythonw()}" "{script}"')
        else:
            try:
                winreg.DeleteValue(key, name)
            except FileNotFoundError:
                pass


def daemon_start():
    _autostart("MeeraDaemon", os.path.join(MEERA_DIR, "meerad.py"))
    if daemon_alive():
        return True
    meera._spawn_detached([pythonw(), os.path.join(MEERA_DIR, "meerad.py")])
    for _ in range(20):
        if daemon_alive():
            return True
        time.sleep(0.5)
    return False


def daemon_stop(remove_autostart=False):
    _kill_pidfile(DAEMON_PID)
    if remove_autostart:
        _autostart("MeeraDaemon", None)


def island_start():
    island_stop(remove_autostart=False)
    _autostart("MeeraIsland", os.path.join(MEERA_DIR, "meera_island.py"))
    meera._spawn_detached([pythonw(), os.path.join(MEERA_DIR, "meera_island.py")])


def island_stop(remove_autostart=True):
    _kill_pidfile(ISLAND_PID)
    if remove_autostart:
        _autostart("MeeraIsland", None)


def island_available():
    try:
        import tkinter  # noqa: F401
        return True
    except ImportError:
        return False


def set_mode(mode):
    if mode not in meera.MODES:
        print("Usage: meera mode [voice|visual|both]")
        return 1
    if mode != "voice" and not island_available():
        print("The island needs tkinter, which this Python does not have. "
              "Reinstall Python from python.org with 'tcl/tk' ticked, or use: meera mode voice")
        return 1
    meera.set_user_config("mode", mode)
    if mode == "voice":
        island_stop()
    else:
        island_start()
    print({"voice": "Mode: voice - spoken notifications only.",
           "visual": "Mode: visual - on-screen island only, no speech.",
           "both": "Mode: both - island and spoken notifications."}[mode])
    return 0


def status():
    print(f"Mode: {meera.load_config()['mode']}")
    try:
        sessions = _http("/sessions")
    except Exception:
        print("Daemon is not running. Start it with: meera daemon start")
        return 1
    if not sessions:
        print("No active sessions.")
        return 0
    now = time.time()
    print(f"{'PROJECT':<20} {'STATE':<12} {'DETAIL':<30} {'SINCE':<10}")
    print("-" * 72)
    for s in sessions:
        elapsed = now - s.get("last_event_time", now)
        if elapsed < 60:
            since = f"{int(elapsed)}s ago"
        elif elapsed < 3600:
            since = f"{int(elapsed / 60)}m ago"
        else:
            since = f"{int(elapsed / 3600)}h ago"
        print(f"{str(s.get('project', '?'))[:19]:<20} {s.get('state', '?'):<12} "
              f"{str(s.get('detail', ''))[:29]:<30} {since:<10}")
    return 0


def run_meera(*args):
    return subprocess.call([sys.executable, os.path.join(MEERA_DIR, "meera.py"), *args])


def main(argv):
    cmd = argv[0] if argv else ""
    arg = argv[1] if len(argv) > 1 else ""

    if cmd == "":
        return run_meera("--greet")
    if cmd in ("help", "-h", "--help"):
        print(USAGE)
        return 0
    if cmd == "mode":
        if not arg:
            print(f"Mode: {meera.load_config()['mode']}")
            print("Change with: meera mode [voice|visual|both]")
            return 0
        return set_mode(arg)
    if cmd == "name":
        if not arg:
            print("Usage: meera name <how MEERA should address you>")
            return 1
        name = " ".join(argv[1:])
        meera.set_user_config("name", name)
        subprocess.call([sys.executable, os.path.join(MEERA_DIR, "meera.py"),
                         "--clear-cache"], stdout=subprocess.DEVNULL)
        print(f"MEERA will call you: {name}")
        return 0
    if cmd == "status":
        return status()
    if cmd == "dashboard":
        if not daemon_alive():
            print("Daemon is not running. Run: meera daemon start")
            return 1
        try:
            with open(os.path.join(STATE_DIR, "token")) as f:
                token = f.read().strip()
        except OSError:
            print("Daemon not configured yet. Run: meera daemon start")
            return 1
        import webbrowser
        # The token goes in the URL fragment, which is never sent to a server.
        webbrowser.open(f"{BASE}/dashboard#t={token}")
        print("Dashboard opened in your browser.")
        return 0
    if cmd == "say":
        rest = argv[1:]
        if len(rest) >= 2 and rest[0] == "--sfx":
            return run_meera("--say", "--sfx", rest[1], " ".join(rest[2:]))
        return run_meera("--say", " ".join(rest))
    if cmd in ("mute", "unmute", "restore"):
        return run_meera("--" + cmd)
    if cmd == "cache-clear":
        return run_meera("--clear-cache")
    if cmd == "daemon":
        if arg == "start":
            print("Daemon started." if daemon_start() else
                  "Daemon did not start - see meerad.log")
        elif arg == "stop":
            daemon_stop(remove_autostart=True)
            print("Daemon stopped.")
        elif arg == "restart":
            daemon_stop()
            time.sleep(1)
            print("Daemon restarted." if daemon_start() else
                  "Daemon did not start - see meerad.log")
        elif arg == "logs":
            with open(os.path.join(MEERA_DIR, "meerad.log"),
                      encoding="utf-8", errors="replace") as f:
                print("".join(f.readlines()[-40:]), end="")
        else:
            print("Usage: meera daemon [start|stop|restart|logs]")
            return 1
        return 0
    if cmd == "island":
        if arg in ("start", "restart"):
            if not island_available():
                print("tkinter is not available in this Python.")
                return 1
            island_start()
            print("Island started.")
        elif arg == "stop":
            island_stop()
            print("Island stopped.")
        elif arg == "demo":
            return subprocess.call([sys.executable,
                                    os.path.join(MEERA_DIR, "meera_island.py"),
                                    "--demo"])
        else:
            print("Usage: meera island [start|stop|restart|demo]")
            return 1
        return 0

    print("Unknown command. Run: meera help")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
