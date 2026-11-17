# Setting up MEERA (instructions for AI coding agents)

You are Claude Code, Codex, or another coding agent, and the user has asked you
to set up MEERA from this repository. Follow these steps in order.

MEERA tells the user when their coding-agent sessions finish a task, need
permission, or have a plan ready - by voice, by an on-screen "island" at the
top of the screen, or both. macOS only.

## 1. Ask the user two things

Do not guess these. Ask, then continue.

1. **How do you want to be notified?**
   - `both` - on-screen island + voice
   - `voice` - voice only
   - `visual` - on-screen island only, silent
2. **What should MEERA call you?** (default: `Master`, e.g. "Master, my-app has finished.")

## 2. Check the machine

- `uname` must print `Darwin`. If not, stop and tell the user MEERA is macOS only.
- `python3 --version` must work. If not: `xcode-select --install`.
- For `both` / `visual`: macOS 14 or newer (`sw_vers -productVersion`) and
  `swift --version` must work. If not, offer `voice` mode instead.

## 3. Put the repo somewhere permanent

The hooks point at this folder, so it must not be a temp directory. If it was
cloned somewhere temporary, clone it again to `~/meera-home` and work there.

## 4. Run the installer

From the repo root, with the user's answers:

```bash
./install.sh --mode <both|voice|visual> --name "<name>" --install-deps
```

- Add `--codex` if the user uses OpenAI Codex CLI.
- Add `--no-claude` if the user does not use Claude Code.
- `--install-deps` installs `ffmpeg` and `nowplaying-cli` (Homebrew) and
  `edge-tts` (pip). They are optional: without them MEERA falls back to the
  built-in macOS voice. Drop the flag if the user does not want extra installs.

The installer is safe to re-run. It edits `~/.claude/settings.json` (a backup is
saved next to it as `settings.json.before-meera`), writes
`~/Library/LaunchAgents/com.meera.*.plist`, and links `~/.local/bin/meera`.

## 5. Verify

```bash
curl -s http://127.0.0.1:7777/health        # expect {"ok": true, ...}
~/.local/bin/meera mode                      # expect the chosen mode
~/.local/bin/meera                           # voice/both: the user should hear a greeting
```

For `both` / `visual`, check the island is running: `pgrep -fl MeeraIsland`.

If something fails, read `meerad.log` and `meera.log` in the repo folder.

## 6. Tell the user

- Sessions that were already open must be restarted to pick up the hooks.
- Switch any time with `meera mode voice`, `meera mode visual`, `meera mode both`.
- `meera mute` / `meera unmute` to silence it temporarily.
- A new terminal may be needed before the `meera` command is found.

## Working on the code

- `meera.py` - speech pipeline and CLI flags. `meerad.py` - local daemon
  (session registry, speech queue, SSE). `meera-hook` - Claude Code hook client.
  `meera-codex-notify` - Codex bridge. `island/` - SwiftUI island app.
- Never hardcode absolute paths; scripts locate themselves.
- Personal settings belong in `~/.meera/config.json`, not the repo's `config.json`.
- Hooks must always exit 0 and print nothing to stdout.
- Do not test `install.sh` / `uninstall.sh` with a fake `HOME` while a real
  install is running: launchd labels are global and the real daemon gets unloaded.
