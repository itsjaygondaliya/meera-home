# Setting up MEERA (instructions for AI coding agents)

You are Claude Code, Codex, or another coding agent, and the user has asked you
to set up MEERA from this repository. Follow these steps in order.

MEERA tells the user when their coding-agent sessions finish a task, need
permission, or have a plan ready - by voice, by an on-screen "island" at the
top of the screen, or both. Works on macOS and Windows.

## 1. Ask the user two things

Do not guess these. Ask, then continue.

1. **How do you want to be notified?**
   - `both` - on-screen island + voice
   - `voice` - voice only
   - `visual` - on-screen island only, silent
2. **What should MEERA call you?** (default: `Master`, e.g. "Master, my-app has finished.")

## 2. Check the machine

**macOS**

- `python3 --version` must work. If not: `xcode-select --install`.
- For `both` / `visual`: macOS 14 or newer (`sw_vers -productVersion`) and
  `swift --version` must work. If not, offer `voice` mode instead.

**Windows**

- `python --version` must print 3.8 or newer. If not, ask the user to install
  Python from python.org with "Add python.exe to PATH" ticked.
- For `both` / `visual`: `python -c "import tkinter"` must succeed. If not,
  offer `voice` mode instead.

Linux is not supported: stop and tell the user.

## 3. Put the repo somewhere permanent

The hooks point at this folder, so it must not be a temp directory. If it was
cloned somewhere temporary, clone it again to `~/meera-home`
(`%USERPROFILE%\meera-home` on Windows) and work there.

## 4. Run the installer

From the repo root, with the user's answers.

macOS:

```bash
./install.sh --mode <both|voice|visual> --name "<name>" --install-deps
```

Windows (use the same `python` that passed the check above):

```bash
python install_windows.py --mode <both|voice|visual> --name "<name>" --install-deps
```

- Add `--codex` if the user uses OpenAI Codex CLI.
- Add `--no-claude` if the user does not use Claude Code.
- `--install-deps` installs `edge-tts` (pip) and, on macOS, `ffmpeg` and
  `nowplaying-cli` (Homebrew). They are optional: without them MEERA falls back
  to the built-in system voice. Drop the flag if the user does not want extra
  installs. On Windows, `ffmpeg` (sound effects) is not installed for you;
  offer `winget install Gyan.FFmpeg` and re-run the installer afterwards.

The installer is safe to re-run. It edits `~/.claude/settings.json` (a backup is
saved next to it as `settings.json.before-meera`). On macOS it also writes
`~/Library/LaunchAgents/com.meera.*.plist` and links `~/.local/bin/meera`; on
Windows it adds per-user sign-in entries (HKCU `...\CurrentVersion\Run`) and
a `meera.cmd` in `%LOCALAPPDATA%\Microsoft\WindowsApps`.

## 5. Verify

```bash
curl -s http://127.0.0.1:7777/health        # expect {"ok": true, ...}
~/.local/bin/meera mode                      # expect the chosen mode
~/.local/bin/meera                           # voice/both: the user should hear a greeting
```

For `both` / `visual`, check the island is running: `pgrep -fl MeeraIsland`.

On Windows, from the repo folder:

```bash
curl.exe -s http://127.0.0.1:7777/health
python meera_cli.py mode
python meera_cli.py
```

For `both` / `visual` on Windows, ask the user whether they can see the MEERA
strip at the top of the screen.

If something fails, read `meerad.log` and `meera.log` in the repo folder.

## 6. Tell the user

- Sessions that were already open must be restarted to pick up the hooks.
- Switch any time with `meera mode voice`, `meera mode visual`, `meera mode both`.
- `meera mute` / `meera unmute` to silence it temporarily.
- `meera dashboard` opens the history of everything MEERA reported, with the
  chat and action list for each task.
- A new terminal may be needed before the `meera` command is found.

## Working on the code

- `meera.py` - speech pipeline and CLI flags. `meerad.py` - local daemon
  (session registry, speech queue, SSE). `meera-hook` - Claude Code hook client.
  `meera-codex-notify` - Codex bridge. `island/` - SwiftUI island app.
- `dashboard.html` - history page served by the daemon; history is stored in
  `~/.meera/history.jsonl`. Render history data with `textContent` only.
- Dashboard "Control": `GET /control`, `GET /control/voices`, `POST /control/config`
  and `POST /control/action` in `meerad.py`. A setting must be listed in `SETTINGS`
  with a validator before the page can change it. `should_speak()` in `meera.py`
  is the one place that decides whether a notification is voiced (event switches,
  muted projects, quiet hours); the daemon and the hook fallback both use it.
- Browser requests are accepted only from the daemon's own origin and still need
  the token. Do not loosen `_check_auth`.
- `meera_chats.py` - read-only: finds desktop chats whose work is merged, for
  the dashboard's "Clear chats". It must never modify the Claude app's files.
- Windows: `install_windows.py` (installer), `meera_cli.py` (the `meera`
  command), `meera_hook.py` (hook client), `meera_island.py` (Tk island).
  Platform differences in `meera.py` sit behind `IS_WINDOWS`.
- Never hardcode absolute paths; scripts locate themselves.
- Personal settings belong in `~/.meera/config.json`, not the repo's `config.json`.
- Hooks must always exit 0 and print nothing to stdout.
- Do not test `install.sh` / `uninstall.sh` with a fake `HOME` while a real
  install is running: launchd labels are global and the real daemon gets unloaded.
