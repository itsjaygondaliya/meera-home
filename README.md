# MEERA

**Multi-project Event Echo & Reminder Assistant** — know where your AI coding sessions stand without watching them.

When you run several Claude Code or Codex sessions across different projects, MEERA tells you which one just finished, which one is waiting for your permission, and which one has a plan ready. You choose how:

| Mode | What you get |
|------|--------------|
| `voice` | A spoken line: *"Master, my-app has finished."* |
| `visual` | A small "island" at the top of the screen listing every session and its state. Silent. |
| `both` | The island and the voice together. |

Works on **macOS** and **Windows**. Everything runs locally on your computer; the only network call is the optional neural voice (Microsoft Edge TTS).

## Quick start: let your agent do it

Open Claude Code or Codex in any folder and paste:

```text
Set up MEERA for me from https://github.com/itsjaygondaliya/meera-home — clone it to ~/meera-home and follow AGENTS.md.
```

The agent asks which mode you want and what MEERA should call you, runs the installer, and checks that it works.

## Quick start: by hand (macOS)

```bash
git clone https://github.com/itsjaygondaliya/meera-home.git ~/meera-home
```

```bash
~/meera-home/install.sh
```

The installer asks which mode you want. Or pass everything up front:

```bash
~/meera-home/install.sh --mode voice --name "Boss" --install-deps
```

| Option | Meaning |
|--------|---------|
| `--mode both\|voice\|visual` | How MEERA notifies you (default `both`) |
| `--name NAME` | How MEERA addresses you (default `Master`) |
| `--codex` | Also hook into OpenAI Codex CLI |
| `--no-claude` | Skip the Claude Code hooks |
| `--install-deps` | Install `ffmpeg`, `nowplaying-cli` (Homebrew) and `edge-tts` (pip) |

Restart any agent sessions that were already open, then try `meera` in a new terminal.

### macOS requirements

- `python3`
- `visual` / `both`: macOS 14+ and the Swift toolchain (`xcode-select --install`). The island is built on your machine.
- `voice` / `both`, all optional — MEERA degrades gracefully without them:
  - `edge-tts` for the neural voice (otherwise the built-in macOS voice)
  - `ffmpeg` for sound effects and the voice preset
  - `nowplaying-cli` to pause your music (otherwise the volume is lowered)

## Quick start: by hand (Windows)

In PowerShell or Command Prompt:

```bash
git clone https://github.com/itsjaygondaliya/meera-home.git %USERPROFILE%\meera-home
```

```bash
python %USERPROFILE%\meera-home\install_windows.py
```

(In PowerShell write `$HOME\meera-home` instead of `%USERPROFILE%\meera-home`.)

It takes the same options as the macOS installer (`--mode`, `--name`, `--codex`, `--no-claude`, `--install-deps`). Open a new terminal afterwards and try `meera`.

### Windows requirements

- Python 3.8+ from [python.org](https://www.python.org/downloads/) (tick "Add python.exe to PATH"; the default install includes tkinter, which the island uses)
- Optional: `edge-tts` for the neural voice (otherwise the built-in Windows voice) and `ffmpeg` for sound effects (`winget install Gyan.FFmpeg`)

### What is different on Windows

- The island is a simpler always-on-top strip (hover or click to expand, drag to move, right-click to quit) rather than the animated macOS island.
- MEERA does not pause your music or change the system volume while speaking. Set `windows_volume` (0-100) in your config to make her quieter.
- `meera island build|hide` and `meera restore` do not apply.

## Changing mode later

```bash
meera mode visual
```

`meera mode` on its own shows the current mode. Switching to `voice` stops the island; switching to `visual` or `both` builds it if needed and starts it at login. No restart of your sessions is needed.

## Dashboard: what did I miss?

```bash
meera dashboard
```

Opens a page in your browser showing what each chat did, newest first, so a missed voice note is never lost. Every entry shows, without clicking:

- the **chat title** (as named in Claude Code) and its project
- **what you asked**
- **the outcome**: the agent's final answer, the plan, or the command waiting for your approval

"Full reply and N actions" expands the complete answer and every tool call of that task. Chats that are waiting for you right now are pinned at the top. Click a chat title to see only that chat, or use the search box. The page updates by itself while it is open.

Each card is two lines; **Details** opens the full reply, your request and the action list.

### Clear chats

**Clear chats** (top right) lists the Claude desktop chats whose work is already merged, across all your projects, with the reason for each ("Merged into main", "No commits were made", and so on). Chats that are still working, were active in the last 15 minutes, or have unmerged or uncommitted work are listed under "Not ready" and cannot be picked.

Tick the ones you want and press **Archive selected**. MEERA copies an instruction; paste it into any Claude chat and Claude archives them through the app, asking for your approval. MEERA itself only reads the chat list and git; it never archives or deletes anything, and archived chats can be restored from Claude's Archived list.

### Control

**Control** (top right) changes everything about MEERA without touching a config file. Changes save as you make them and apply to the next notification.

- **Now**: mute or unmute, and play a test notification of any kind.
- **How to notify**: island + voice, voice only, or island only.
- **Speak when**: switch the voice off per kind of notification (finished, approval, plan, compacting).
- **Voice**: your name, neural or system voice, which voice, speed, effect and its strength.
- **Loudness**: system volume while speaking, voice and chime loudness, music level while speaking.
- **Quiet times**: quiet hours, and projects MEERA should not speak for. Silenced notifications still land in History.
- **What MEERA says**: the phrases for each kind of notification and the greeting, one per line. Write them in any language.
- **Maintenance**: clear the voice cache (also retries the neural voice), restart the island or MEERA, clear history, reset all settings.

Settings are saved to `~/.meera/config.json`. The page only works from this computer and needs your token, like the rest of the dashboard.

History is kept only on your computer, in `~/.meera/history.jsonl` (your prompts and the agents' replies are stored there in plain text, readable only by you). Delete that file to clear it. Chat and actions are recorded from the moment you install this version; older notifications are recovered from the log without them. With Codex, entries have the prompt and reply but no action list.

## Commands

```text
meera                       greet (quick sound check)
meera mode [voice|visual|both]
meera name <name>           how MEERA addresses you
meera status                list active sessions and their state
meera dashboard             open the history of everything MEERA reported
meera say "text"            speak any text
meera mute | unmute         silence voice temporarily
meera restore               put volume/media back after a crash
meera cache-clear           delete cached audio
meera daemon start|stop|restart|logs
meera island start|stop|restart|build|demo|hide
```

## What triggers a notification

| Event | Voice | Island |
|-------|-------|--------|
| Task finished | "…has completed a task." | session shows **done** |
| Permission needed | "…requires your approval." | session shows **waiting** |
| Plan ready | "…has prepared a plan." | session shows **plan** |
| Context compacting | "…is compacting its memory." | session shows **compacting** |
| Working | — | current tool / file |

The project name is the name of the folder the session runs in.

**Codex:** Codex CLI only reports "turn finished", so with Codex you get the *task finished* notification and nothing else. Claude Code gets the full set.

## Configuration

Defaults live in [config.json](config.json). Put your own overrides in `~/.meera/config.json` — only the keys you want to change — so updating the repo never conflicts with your settings:

```json
{
  "mode": "voice",
  "name": "Boss",
  "edge_voice": "en-US-AriaNeural",
  "speech_volume": 40
}
```

| Key | Meaning |
|-----|---------|
| `mode` | `both`, `voice` or `visual` |
| `name` | How MEERA addresses you |
| `engine` | `edge` (neural, needs internet) or `say` (macOS built-in) |
| `edge_voice`, `edge_rate` | Neural voice ID and speed. List voices: `edge-tts --list-voices` |
| `voice`, `rate` | macOS `say` voice and words per minute. List voices: `say -v '?'` |
| `speech_volume` | System volume (%) while MEERA speaks |
| `gain` | Playback loudness multiplier |
| `preset` | Voice colour: `sage`, `golem` or `none` |
| `sfx`, `intro_gain` | Sound effect per event and its loudness |
| `stop_lines`, `permission_lines`, `plan_lines` | The sentences MEERA picks from. `{name}` and `{project}` are filled in |
| `repeat_window_s` | Within this many seconds, repeat permission requests use the shorter `permission_repeat_lines` |
| `visual_hold_s` | Seconds the island stays expanded for a notification in `visual` mode |
| `windows_volume`, `windows_voice`, `windows_rate` | Windows only: speech loudness (0-100), built-in voice name, and its speed (-10 to 10) |

Run `meera cache-clear` after changing voice settings.

## How it works

```text
Claude Code hooks ─┐
                   ├─> meera-hook ──> meerad (127.0.0.1:7777) ──> voice (meera.py)
Codex notify ──────┘                          │
                                              └──> island (live event stream)
```

- **`meera-hook`** is registered for Claude Code's hook events and forwards each one to the daemon. If the daemon is down it speaks directly, so you are never left without a notification.
- **`meerad.py`** keeps the list of sessions, queues speech so two projects never talk over each other, and streams updates to the island. It listens on localhost only and requires a token stored in `~/.meera/token`.
- **`meera.py`** renders the line (cached, so repeats are instant), pauses your music, speaks, and restores volume and playback — also after a crash (`meera restore`).
- **`dashboard.html`** is the history page, served by the daemon at `http://127.0.0.1:7777/dashboard`. Its data needs the same token, which `meera dashboard` passes in the URL fragment.
- **`island/`** is a small SwiftUI app that shows the sessions on macOS; **`meera_island.py`** does the same on Windows.
- On Windows, **`meera_hook.py`** replaces `meera-hook`, **`meera_cli.py`** is the `meera` command, and the daemon and island start at sign-in through the per-user Run registry key.

Logs: `meera.log` and `meerad.log` in the repo folder.

## Updating and removing

```bash
cd ~/meera-home && git pull && ./install.sh --mode "$(./meera.py --get-mode)"
```

```bash
~/meera-home/uninstall.sh
```

On Windows, update with `git pull` followed by `python install_windows.py --mode <your mode>`, and remove with `python install_windows.py --uninstall`.

Uninstall removes the hooks, the background services and the `meera` command. Your settings stay in `~/.meera`.

## License

[MIT](LICENSE)
