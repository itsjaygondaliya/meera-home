#!/bin/bash
# Remove MEERA from this Mac. The repo folder itself is left in place.
set -uo pipefail
MEERA_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

for label in com.meera.island com.meera.meerad; do
  plist="$HOME/Library/LaunchAgents/$label.plist"
  launchctl unload "$plist" 2>/dev/null
  rm -f "$plist"
done
pkill -f "MeeraIsland.app/Contents/MacOS/MeeraIsland" 2>/dev/null

python3 - <<'PY'
import json, os
path = os.path.expanduser("~/.claude/settings.json")
try:
    with open(path) as f:
        settings = json.load(f)
except (OSError, ValueError):
    raise SystemExit(0)
hooks = settings.get("hooks", {})
for ev in list(hooks):
    groups = []
    for g in hooks[ev]:
        g["hooks"] = [h for h in g.get("hooks", [])
                      if not str(h.get("command", "")).rstrip().endswith("/meera-hook")]
        if g["hooks"]:
            groups.append(g)
    if groups:
        hooks[ev] = groups
    else:
        del hooks[ev]
if not hooks:
    settings.pop("hooks", None)
with open(path, "w") as f:
    json.dump(settings, f, indent=2)
    f.write("\n")
print("Removed Claude Code hooks.")
PY

CODEX_CFG="$HOME/.codex/config.toml"
if grep -qs 'meera-codex-notify' "$CODEX_CFG"; then
  grep -v 'meera-codex-notify' "$CODEX_CFG" > "$CODEX_CFG.tmp" && mv "$CODEX_CFG.tmp" "$CODEX_CFG"
  echo "Removed Codex notify."
fi

[ -L "$HOME/.local/bin/meera" ] && rm -f "$HOME/.local/bin/meera"
rm -rf /tmp/meera_cache /tmp/meera.mute /tmp/meera_state.json

echo "MEERA uninstalled. Settings remain in ~/.meera (delete that folder to remove them)."
echo "You can now delete $MEERA_DIR"
