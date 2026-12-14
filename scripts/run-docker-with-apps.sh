#!/bin/sh
# Runs only on Ubuntu inside the host Kitty PTY. Expose a read-only list of
# app names to Docker, never the desktop session, sockets or host executables.
set -eu
image="${1:-tui-platform:kitty}"
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
repo_dir=$(CDPATH= cd -- "$script_dir/.." && pwd)
snapshot_dir=$(mktemp -d)
trap 'rm -rf "$snapshot_dir"' EXIT HUP INT TERM
chmod 711 "$snapshot_dir"  # Let the unprivileged container read only the mounted JSON file.
if command -v python3 >/dev/null 2>&1; then
    python3 "$script_dir/export-host-apps.py" > "$snapshot_dir/apps.json" || printf '[]\n' > "$snapshot_dir/apps.json"
else
    printf '[]\n' > "$snapshot_dir/apps.json"
fi
chmod 644 "$snapshot_dir/apps.json"
docker run --rm -it \
    -v "$repo_dir:/workspace" -w /workspace \
    -v "$snapshot_dir/apps.json:/run/tui-platform/host-apps.json:ro" \
    -v tui-platform-code-space:/home/tui/.local/share/tui-platform \
    -e TUI_PLATFORM_HOST_APPS_SNAPSHOT=/run/tui-platform/host-apps.json \
    -e TERM=xterm-kitty -e COLORTERM=truecolor \
    -e KITTY_WINDOW_ID -e TUI_PLATFORM_TERMINAL_READY=1 \
    "$image"
