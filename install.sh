#!/bin/bash
# MEERA installer (macOS). Safe to re-run.
#
#   ./install.sh --mode both|voice|visual [--name "Boss"] [--codex] [--install-deps]
#
#   --mode voice    spoken notifications only
#   --mode visual   on-screen island only (no speech)
#   --mode both     island + speech (default)
#   --name NAME     how MEERA addresses you (default: Master)
#   --codex         also hook into OpenAI Codex CLI (~/.codex/config.toml)
#   --no-claude     skip the Claude Code hooks
#   --install-deps  install optional voice tools with Homebrew / pip
#   --no-start      write files only, do not start anything (for testing)
set -uo pipefail

MEERA_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MODE=""
NAME=""
CODEX=0
CLAUDE=1
INSTALL_DEPS=0
START=1

while [ $# -gt 0 ]; do
  case "$1" in
    --mode) MODE="${2:-}"; shift 2 ;;
    --mode=*) MODE="${1#*=}"; shift ;;
    --name) NAME="${2:-}"; shift 2 ;;
    --name=*) NAME="${1#*=}"; shift ;;
    --codex) CODEX=1; shift ;;
    --no-claude) CLAUDE=0; shift ;;
    --install-deps) INSTALL_DEPS=1; shift ;;
    --no-start) START=0; shift ;;
    -h|--help) sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unknown option: $1 (try --help)"; exit 1 ;;
  esac
done

say_step() { printf '\n==> %s\n' "$1"; }
warn() { printf '  ! %s\n' "$1"; }
ok() { printf '  ✓ %s\n' "$1"; }

if [ "$(uname)" != "Darwin" ]; then
  echo "This installer is for macOS. On Windows run: python install_windows.py"
  exit 1
fi

PYTHON="$(command -v python3 || true)"
if [ -z "$PYTHON" ]; then
  echo "python3 is required. Install it with: xcode-select --install"
  exit 1
fi

# ---- choose mode ----------------------------------------------------------
if [ -z "$MODE" ]; then
  if [ -t 0 ]; then
    echo "How should MEERA notify you?"
    echo "  1) both    - on-screen island + voice (default)"
    echo "  2) voice   - voice only"
    echo "  3) visual  - on-screen island only, no voice"
    read -r -p "Choose [1-3]: " choice
    case "$choice" in
      2|voice) MODE="voice" ;;
      3|visual) MODE="visual" ;;
      *) MODE="both" ;;
    esac
  else
    MODE="both"
  fi
fi
case "$MODE" in
  both|voice|visual) ;;
  *) echo "--mode must be one of: both, voice, visual"; exit 1 ;;
esac

# ---- island prerequisites -------------------------------------------------
if [ "$MODE" != "voice" ]; then
  OS_MAJOR="$(sw_vers -productVersion | cut -d. -f1)"
  if [ "$OS_MAJOR" -lt 14 ] || ! command -v swift >/dev/null 2>&1; then
    warn "The island needs macOS 14+ and the Swift toolchain (xcode-select --install)."
    if [ "$MODE" = "visual" ]; then
      echo "Cannot install visual mode on this Mac. Use --mode voice instead."
      exit 1
    fi
    warn "Falling back to voice mode."
    MODE="voice"
  fi
fi

# ---- optional voice tools -------------------------------------------------
if [ "$MODE" != "visual" ]; then
  say_step "Checking voice tools"
  if [ "$INSTALL_DEPS" = 1 ]; then
    if command -v brew >/dev/null 2>&1; then
      command -v ffmpeg >/dev/null 2>&1 || brew install ffmpeg
      command -v nowplaying-cli >/dev/null 2>&1 || brew install nowplaying-cli
    else
      warn "Homebrew not found, skipping ffmpeg and nowplaying-cli."
    fi
    if ! "$PYTHON" "$MEERA_DIR/meera.py" --which-edge-tts >/dev/null 2>&1; then
      "$PYTHON" -m pip install --user edge-tts \
        || "$PYTHON" -m pip install --user --break-system-packages edge-tts \
        || warn "Could not install edge-tts."
    fi
  fi
  EDGE="$("$PYTHON" "$MEERA_DIR/meera.py" --which-edge-tts 2>/dev/null || true)"
  if [ -n "$EDGE" ]; then ok "edge-tts (neural voice)"; else
    warn "edge-tts missing: MEERA will use the built-in macOS voice. (pip3 install --user edge-tts)"; fi
  if command -v ffmpeg >/dev/null 2>&1; then ok "ffmpeg (sound effects)"; else
    warn "ffmpeg missing: no sound effects or voice preset. (brew install ffmpeg)"; fi
  if command -v nowplaying-cli >/dev/null 2>&1; then ok "nowplaying-cli (pauses your music)"; else
    warn "nowplaying-cli missing: music is ducked instead of paused. (brew install nowplaying-cli)"; fi
else
  EDGE=""
fi

# ---- settings -------------------------------------------------------------
say_step "Saving settings to ~/.meera/config.json"
chmod +x "$MEERA_DIR/meera" "$MEERA_DIR/meera-hook" "$MEERA_DIR/meera.py" \
         "$MEERA_DIR/meera-codex-notify" "$MEERA_DIR/island/build.sh" 2>/dev/null
"$PYTHON" "$MEERA_DIR/meera.py" --set-mode "$MODE" || exit 1
[ -n "$NAME" ] && "$PYTHON" "$MEERA_DIR/meera.py" --set-name "$NAME"
ok "mode = $MODE"

# ---- meera command --------------------------------------------------------
say_step "Installing the meera command"
mkdir -p "$HOME/.local/bin"
ln -sf "$MEERA_DIR/meera" "$HOME/.local/bin/meera"
ok "~/.local/bin/meera"
case ":$PATH:" in
  *":$HOME/.local/bin:"*) ;;
  *)
    if ! grep -qs 'MEERA: meera command' "$HOME/.zshrc"; then
      printf '\n# MEERA: meera command\nexport PATH="$HOME/.local/bin:$PATH"\n' >> "$HOME/.zshrc"
    fi
    warn "Added ~/.local/bin to PATH in ~/.zshrc - open a new terminal to use 'meera'."
    ;;
esac

# ---- background daemon ----------------------------------------------------
say_step "Installing the background daemon"
PLIST="$HOME/Library/LaunchAgents/com.meera.meerad.plist"
mkdir -p "$HOME/Library/LaunchAgents"
DAEMON_PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
[ -n "$EDGE" ] && DAEMON_PATH="$DAEMON_PATH:$(dirname "$EDGE")"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.meera.meerad</string>
    <key>ProgramArguments</key>
    <array>
        <string>$PYTHON</string>
        <string>$MEERA_DIR/meerad.py</string>
    </array>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <true/>
    <key>StandardOutPath</key>
    <string>$MEERA_DIR/meerad.log</string>
    <key>StandardErrorPath</key>
    <string>$MEERA_DIR/meerad.log</string>
    <key>WorkingDirectory</key>
    <string>$MEERA_DIR</string>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>$DAEMON_PATH</string>
        <key>HOME</key>
        <string>$HOME</string>
    </dict>
</dict>
</plist>
EOF
ok "$PLIST"
if [ "$START" = 1 ]; then
  launchctl unload "$PLIST" 2>/dev/null
  launchctl load "$PLIST"
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    curl -s --max-time 1 http://127.0.0.1:7777/health >/dev/null 2>&1 && break
    sleep 0.5
  done
  if curl -s --max-time 1 http://127.0.0.1:7777/health >/dev/null 2>&1; then
    ok "daemon running on 127.0.0.1:7777"
  else
    warn "daemon did not answer - check $MEERA_DIR/meerad.log"
  fi
fi

# ---- Claude Code hooks ----------------------------------------------------
if [ "$CLAUDE" = 1 ]; then
  say_step "Adding Claude Code hooks (~/.claude/settings.json)"
  "$PYTHON" - "$MEERA_DIR/meera-hook" <<'PY' || warn "Could not update ~/.claude/settings.json"
import json, os, shutil, sys
hook_cmd = sys.argv[1]
path = os.path.expanduser("~/.claude/settings.json")
events = ["SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse",
          "Notification", "PermissionRequest", "Stop", "PreCompact", "SessionEnd"]
os.makedirs(os.path.dirname(path), exist_ok=True)
settings = {}
if os.path.exists(path):
    with open(path) as f:
        text = f.read()
    if text.strip():
        settings = json.loads(text)   # refuse to touch a file we cannot parse
    backup = path + ".before-meera"
    if not os.path.exists(backup):
        shutil.copy2(path, backup)
hooks = settings.setdefault("hooks", {})
for ev in events:
    groups = hooks.setdefault(ev, [])
    found = False
    for g in groups:
        for h in g.get("hooks", []):
            if str(h.get("command", "")).rstrip().endswith("/meera-hook"):
                h["command"] = hook_cmd
                found = True
    if not found:
        groups.append({"hooks": [{"type": "command", "command": hook_cmd}]})
tmp = path + ".meera-tmp"
with open(tmp, "w") as f:
    json.dump(settings, f, indent=2)
    f.write("\n")
os.replace(tmp, path)
print("  ✓ hooks added for: " + ", ".join(events))
PY
fi

# ---- Codex CLI ------------------------------------------------------------
if [ "$CODEX" = 1 ]; then
  say_step "Adding Codex notify (~/.codex/config.toml)"
  CODEX_CFG="$HOME/.codex/config.toml"
  NOTIFY_LINE="notify = [\"$MEERA_DIR/meera-codex-notify\"]"
  mkdir -p "$HOME/.codex"
  if grep -qs 'meera-codex-notify' "$CODEX_CFG"; then
    ok "already configured"
  elif grep -qsE '^[[:space:]]*notify[[:space:]]*=' "$CODEX_CFG"; then
    warn "Codex already has a 'notify' program. To use MEERA, replace that line in $CODEX_CFG with:"
    echo "      $NOTIFY_LINE"
  else
    TMP="$(mktemp)"
    { echo "$NOTIFY_LINE"; [ -f "$CODEX_CFG" ] && cat "$CODEX_CFG"; } > "$TMP"
    [ -f "$CODEX_CFG" ] && cp "$CODEX_CFG" "$CODEX_CFG.before-meera"
    mv "$TMP" "$CODEX_CFG"
    ok "notify added"
  fi
fi

# ---- island ---------------------------------------------------------------
if [ "$MODE" != "voice" ]; then
  say_step "Building the on-screen island"
  if bash "$MEERA_DIR/island/build.sh" >/tmp/meera-island-build.log 2>&1; then
    ok "island built"
    [ "$START" = 1 ] && "$MEERA_DIR/meera" island start >/dev/null && ok "island running (starts at login)"
  else
    warn "Island build failed - see /tmp/meera-island-build.log"
    if [ "$MODE" = "both" ]; then
      "$PYTHON" "$MEERA_DIR/meera.py" --set-mode voice
      warn "Continuing in voice mode. Fix the build, then run: meera mode both"
    else
      exit 1
    fi
  fi
elif [ "$START" = 1 ]; then
  "$MEERA_DIR/meera" island stop >/dev/null 2>&1
fi

say_step "Done"
echo "  Mode: $("$PYTHON" "$MEERA_DIR/meera.py" --get-mode)   (change any time: meera mode voice|visual|both)"
echo "  Test: meera            Sessions: meera status"
echo "  Restart Claude Code / Codex sessions that were already open so they pick up the hooks."
