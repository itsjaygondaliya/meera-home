# MEERA

**Multi-project Event Echo & Reminder Assistant** — know where your AI coding sessions stand without watching them.

When you run several Claude Code or Codex sessions across different projects, MEERA tells you which one just finished, which one is waiting for your permission, and which one has a plan ready. You choose how:

| Mode | What you get |
|------|--------------|
| `voice` | A spoken line: *"Master, my-app has finished."* Your music pauses and resumes around it. |
| `visual` | A small "island" at the top of the screen listing every session and its state. Silent. |
| `both` | The island and the voice together. |

macOS only. Everything runs locally on your Mac; the only network call is the optional neural voice (Microsoft Edge TTS).

## Quick start: let your agent do it

Open Claude Code or Codex in any folder and paste:

```text
Set up MEERA for me from https://github.com/itsjaygondaliya/meera-home — clone it to ~/meera-home and follow AGENTS.md.
```

The agent asks which mode you want and what MEERA should call you, runs the installer, and checks that it works.

## Quick start: by hand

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

### Requirements

- macOS, `python3`
- `visual` / `both`: macOS 14+ and the Swift toolchain (`xcode-select --install`). The island is built on your machine.
- `voice` / `both`, all optional — MEERA degrades gracefully without them:
  - `edge-tts` for the neural voice (otherwise the built-in macOS voice)
  - `ffmpeg` for sound effects and the voice preset
  - `nowplaying-cli` to pause your music (otherwise the volume is lowered)

## Changing mode later

```bash
meera mode visual
```

`meera mode` on its own shows the current mode. Switching to `voice` stops the island; switching to `visual` or `both` builds it if needed and starts it at login. No restart of your sessions is needed.

## Commands

```text
meera                       greet (quick sound check)
meera mode [voice|visual|both]
meera name <name>           how MEERA addresses you
meera status                list active sessions and their state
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
- **`island/`** is a small SwiftUI app that shows the sessions.

Logs: `meera.log` and `meerad.log` in the repo folder.

## Updating and removing

```bash
cd ~/meera-home && git pull && ./install.sh --mode "$(./meera.py --get-mode)"
```

```bash
~/meera-home/uninstall.sh
```

Uninstall removes the hooks, the background services and the `meera` command. Your settings stay in `~/.meera`.

## License

[MIT](LICENSE)
