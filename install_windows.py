#!/usr/bin/env python3
"""MEERA installer for Windows. Safe to re-run.

  python install_windows.py --mode both|voice|visual [--name "Boss"] [--codex] [--install-deps]

  --mode voice    spoken notifications only
  --mode visual   on-screen island only (no speech)
  --mode both     island + speech (default)
  --name NAME     how MEERA addresses you (default: Master)
  --codex         also hook into OpenAI Codex CLI (~/.codex/config.toml)
  --no-claude     skip the Claude Code hooks
  --install-deps  pip install edge-tts (neural voice)
  --no-start      write settings only, do not start anything
  --uninstall     remove MEERA from this PC
"""

import argparse
import json
import os
import shutil
import subprocess
import sys

MEERA_DIR = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, MEERA_DIR)
import meera      # noqa: E402
import meera_cli  # noqa: E402

EVENTS = ["SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse",
          "Notification", "PermissionRequest", "Stop", "PreCompact", "SessionEnd"]
CLAUDE_SETTINGS = os.path.expanduser("~/.claude/settings.json")
CODEX_CFG = os.path.expanduser("~/.codex/config.toml")


def step(text):
    print(f"\n==> {text}")


def ok(text):
    print(f"  [ok] {text}")


def warn(text):
    print(f"  [!]  {text}")


def fwd(path):
    """Forward slashes: valid on Windows and safe in bash, cmd and TOML."""
    return path.replace("\\", "/")


def is_meera_hook(command):
    c = str(command).strip().rstrip('"')
    return c.endswith("/meera-hook") or c.endswith("meera_hook.py")


def hook_command():
    return f'"{fwd(sys.executable)}" "{fwd(os.path.join(MEERA_DIR, "meera_hook.py"))}"'


def shim_path():
    local = os.environ.get("LOCALAPPDATA", "")
    d = os.path.join(local, "Microsoft", "WindowsApps") if local else ""
    return os.path.join(d, "meera.cmd") if d and os.path.isdir(d) else ""


def add_claude_hooks():
    os.makedirs(os.path.dirname(CLAUDE_SETTINGS), exist_ok=True)
    settings = {}
    if os.path.exists(CLAUDE_SETTINGS):
        with open(CLAUDE_SETTINGS, encoding="utf-8") as f:
            text = f.read()
        if text.strip():
            settings = json.loads(text)   # refuse to touch a file we cannot parse
        backup = CLAUDE_SETTINGS + ".before-meera"
        if not os.path.exists(backup):
            shutil.copy2(CLAUDE_SETTINGS, backup)
    cmd = hook_command()
    hooks = settings.setdefault("hooks", {})
    for ev in EVENTS:
        groups = hooks.setdefault(ev, [])
        found = False
        for g in groups:
            for h in g.get("hooks", []):
                if is_meera_hook(h.get("command", "")):
                    h["command"] = cmd
                    found = True
        if not found:
            groups.append({"hooks": [{"type": "command", "command": cmd}]})
    _write_json(CLAUDE_SETTINGS, settings)
    ok("hooks added for: " + ", ".join(EVENTS))


def remove_claude_hooks():
    try:
        with open(CLAUDE_SETTINGS, encoding="utf-8") as f:
            settings = json.load(f)
    except (OSError, ValueError):
        return
    hooks = settings.get("hooks", {})
    for ev in list(hooks):
        groups = []
        for g in hooks[ev]:
            g["hooks"] = [h for h in g.get("hooks", [])
                          if not is_meera_hook(h.get("command", ""))]
            if g["hooks"]:
                groups.append(g)
        if groups:
            hooks[ev] = groups
        else:
            del hooks[ev]
    if not hooks:
        settings.pop("hooks", None)
    _write_json(CLAUDE_SETTINGS, settings)
    ok("removed Claude Code hooks")


def _write_json(path, data):
    tmp = path + ".meera-tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def _read_lines(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().splitlines()
    except OSError:
        return []


def add_codex_notify():
    line = (f'notify = ["{fwd(sys.executable)}", '
            f'"{fwd(os.path.join(MEERA_DIR, "meera-codex-notify"))}"]')
    lines = _read_lines(CODEX_CFG)
    if any("meera-codex-notify" in l for l in lines):
        ok("already configured")
        return
    if any(l.strip().startswith("notify") and "=" in l for l in lines):
        warn(f"Codex already has a 'notify' program. To use MEERA, replace that line in {CODEX_CFG} with:")
        print(f"       {line}")
        return
    os.makedirs(os.path.dirname(CODEX_CFG), exist_ok=True)
    if lines:
        shutil.copy2(CODEX_CFG, CODEX_CFG + ".before-meera")
    with open(CODEX_CFG, "w", encoding="utf-8") as f:
        f.write("\n".join([line] + lines) + "\n")
    ok("notify added")


def remove_codex_notify():
    lines = _read_lines(CODEX_CFG)
    if any("meera-codex-notify" in l for l in lines):
        with open(CODEX_CFG, "w", encoding="utf-8") as f:
            f.write("\n".join(l for l in lines if "meera-codex-notify" not in l) + "\n")
        ok("removed Codex notify")


def uninstall():
    step("Removing MEERA")
    meera_cli.island_stop(remove_autostart=True)
    meera_cli.daemon_stop(remove_autostart=True)
    ok("stopped background parts and removed login items")
    remove_claude_hooks()
    remove_codex_notify()
    shim = shim_path()
    if shim and os.path.exists(shim):
        os.remove(shim)
        ok("removed the meera command")
    shutil.rmtree(meera.CACHE_DIR, ignore_errors=True)
    print("\nMEERA uninstalled. Settings remain in ~/.meera (delete that folder to remove them).")
    print(f"You can now delete {MEERA_DIR}")


def main():
    p = argparse.ArgumentParser(description="MEERA installer for Windows")
    p.add_argument("--mode", choices=meera.MODES)
    p.add_argument("--name")
    p.add_argument("--codex", action="store_true")
    p.add_argument("--no-claude", action="store_true")
    p.add_argument("--install-deps", action="store_true")
    p.add_argument("--no-start", action="store_true")
    p.add_argument("--uninstall", action="store_true")
    args = p.parse_args()

    if sys.platform != "win32" and not os.environ.get("MEERA_ALLOW_ANY_OS"):
        print("This installer is for Windows. On macOS run ./install.sh")
        return 1
    if sys.version_info < (3, 8):
        print("Python 3.8 or newer is required.")
        return 1

    if args.uninstall:
        uninstall()
        return 0

    mode = args.mode
    if not mode:
        if sys.stdin and sys.stdin.isatty():
            print("How should MEERA notify you?")
            print("  1) both    - on-screen island + voice (default)")
            print("  2) voice   - voice only")
            print("  3) visual  - on-screen island only, no voice")
            choice = input("Choose [1-3]: ").strip().lower()
            mode = {"2": "voice", "voice": "voice",
                    "3": "visual", "visual": "visual"}.get(choice, "both")
        else:
            mode = "both"

    if mode != "voice" and not meera_cli.island_available():
        warn("The island needs tkinter, which this Python does not have "
             "(reinstall Python from python.org with 'tcl/tk' ticked).")
        if mode == "visual":
            print("Cannot install visual mode. Use --mode voice instead.")
            return 1
        warn("Falling back to voice mode.")
        mode = "voice"

    if mode != "visual":
        step("Checking voice tools")
        if args.install_deps and not meera.EDGE_TTS:
            subprocess.call([sys.executable, "-m", "pip", "install", "--user", "edge-tts"])
        has_edge = subprocess.call(
            [sys.executable, os.path.join(MEERA_DIR, "meera.py"), "--which-edge-tts"],
            stdout=subprocess.DEVNULL) == 0
        if has_edge:
            ok("edge-tts (neural voice)")
        else:
            warn("edge-tts missing: MEERA will use the built-in Windows voice. "
                 "(python -m pip install --user edge-tts)")
        if shutil.which("ffmpeg"):
            ok("ffmpeg (sound effects)")
        else:
            warn("ffmpeg missing: no sound effects or voice preset. "
                 "(winget install Gyan.FFmpeg, then re-run this installer)")

    step("Saving settings to ~/.meera/config.json")
    meera.set_user_config("mode", mode)
    if args.name:
        meera.set_user_config("name", args.name)
    ok(f"mode = {mode}")

    step("Installing the meera command")
    shim = shim_path()
    if shim:
        with open(shim, "w") as f:
            f.write(f'@echo off\r\n"{sys.executable}" '
                    f'"{os.path.join(MEERA_DIR, "meera_cli.py")}" %*\r\n')
        ok(f"{shim}  (open a new terminal, then type: meera)")
    else:
        warn(f"No per-user PATH folder found. Run MEERA with: {os.path.join(MEERA_DIR, 'meera.cmd')}")

    if not args.no_start:
        step("Starting the background daemon")
        meera_cli.daemon_stop()
        if meera_cli.daemon_start():
            ok("daemon running on 127.0.0.1:7777 (starts at sign-in)")
        else:
            warn(f"daemon did not answer - check {os.path.join(MEERA_DIR, 'meerad.log')}")

    if not args.no_claude:
        step("Adding Claude Code hooks (~/.claude/settings.json)")
        try:
            add_claude_hooks()
        except (OSError, ValueError) as e:
            warn(f"Could not update {CLAUDE_SETTINGS}: {e}")

    if args.codex:
        step("Adding Codex notify (~/.codex/config.toml)")
        add_codex_notify()

    if not args.no_start:
        if mode != "voice":
            step("Starting the on-screen island")
            meera_cli.island_start()
            ok("island running (starts at sign-in)")
        else:
            meera_cli.island_stop()

    step("Done")
    print(f"  Mode: {mode}   (change any time: meera mode voice|visual|both)")
    print("  Test: meera            Sessions: meera status")
    print("  Restart Claude Code / Codex sessions that were already open so they pick up the hooks.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
