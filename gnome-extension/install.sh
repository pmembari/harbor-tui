#!/bin/sh
set -eu
dest="$HOME/.local/share/gnome-shell/extensions/tui-dock@tui-platform"
mkdir -p "$dest"
cp "$(dirname "$0")/metadata.json" "$(dirname "$0")/extension.js" "$dest/"
# Reload an already enabled extension so the viewport and window matching fixes
# take effect without restarting the user's TUI session.
if gnome-extensions list --enabled 2>/dev/null | grep -Fxq 'tui-dock@tui-platform'; then
    gnome-extensions disable tui-dock@tui-platform || true
fi
gnome-extensions enable tui-dock@tui-platform
echo "GNOME dock reloaded. If not discovered, log out and back in once."
