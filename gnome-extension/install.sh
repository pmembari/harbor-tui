#!/bin/sh
set -eu
dest="$HOME/.local/share/gnome-shell/extensions/tui-dock@tui-platform"
mkdir -p "$dest"
cp "$(dirname "$0")/metadata.json" "$(dirname "$0")/extension.js" "$dest/"
echo "Log out and back in if GNOME has not discovered the extension."
gnome-extensions enable tui-dock@tui-platform
