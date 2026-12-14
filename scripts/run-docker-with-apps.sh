#!/bin/sh
# Host-side Docker launcher. Keep the invoking directory as Code Space's
# writable workspace; no copies, file synchronization or extra user flags.
set -eu

image="${1:-tui-platform:kitty}"
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
workspace_dir=$(pwd -P)

if [ ! -d "$workspace_dir" ] || [ ! -r "$workspace_dir" ]; then
    echo "Workspace directory is not accessible: $workspace_dir" >&2
    exit 1
fi
if ! command -v docker >/dev/null 2>&1; then
    echo "Docker is not installed on this host." >&2
    exit 1
fi

# A private socket permits one fixed action: open the host's VS Code.
# The container never receives a host executable, display socket or Docker API.
snapshot_dir=$(mktemp -d)
bridge_dir=$(mktemp -d)
native_vscode_host_pid=""
trap 'if [ -n "$native_vscode_host_pid" ]; then kill "$native_vscode_host_pid" 2>/dev/null || :; wait "$native_vscode_host_pid" 2>/dev/null || :; fi; rm -rf "$snapshot_dir" "$bridge_dir"' EXIT
chmod 711 "$snapshot_dir"
chmod 700 "$bridge_dir"
if command -v python3 >/dev/null 2>&1; then
    python3 "$script_dir/native-vscode-host.py" "$bridge_dir/vscode.sock" "$workspace_dir" &
    native_vscode_host_pid=$!
    attempts=0
    while [ "$attempts" -lt 40 ] && [ ! -S "$bridge_dir/vscode.sock" ]; do
        attempts=$((attempts + 1))
        sleep 0.05
    done
    if [ ! -S "$bridge_dir/vscode.sock" ]; then
        echo "Warning: native VS Code host bridge did not start." >&2
    fi
else
    echo "Warning: Python 3 is needed on the host for the native VS Code bridge." >&2
fi
# Named-volume contents must be writable by the non-root runtime user.
# A one-shot init shell performs only ownership repair in the persistent Croft volume;
# no host project files are modified by this step.
docker volume create tui-platform-code-space >/dev/null
docker run --rm --user 0:0 \
    --mount "type=volume,source=tui-platform-code-space,target=/editor-data" \
    --entrypoint /bin/sh "$image" -c \
    'mkdir -p /editor-data/croft-home; if [ "$(stat -c %u /editor-data)" != "$1" ] || [ "$(stat -c %g /editor-data)" != "$2" ]; then chown -R "$1:$2" /editor-data; fi; chown "$1:$2" /editor-data/croft-home' \
    _ "$(id -u)" "$(id -g)"
if command -v python3 >/dev/null 2>&1; then
    python3 "$script_dir/export-host-apps.py" > "$snapshot_dir/apps.json" || printf '[]\n' > "$snapshot_dir/apps.json"
else
    printf '[]\n' > "$snapshot_dir/apps.json"
fi
chmod 644 "$snapshot_dir/apps.json"

# The bind mount is the source of truth for reads/writes. Do not mount the
# Docker socket or the host home directory. Matching UID/GID avoids files
# being created as an unrelated container account when the directory is writable.
docker run --rm -it \
    --user "$(id -u):$(id -g)" \
    --group-add "$(id -g)" \
    --mount "type=bind,source=$workspace_dir,target=/workspace" \
    --workdir /workspace \
    --mount "type=bind,source=$bridge_dir,target=/run/tui-platform/native-vscode" \
    -v "$snapshot_dir/apps.json:/run/tui-platform/host-apps.json:ro" \
    --mount "type=volume,source=tui-platform-code-space,target=/home/tui/.local/share/tui-platform" \
    -e TUI_PLATFORM_HOST_APPS_SNAPSHOT=/run/tui-platform/host-apps.json \
    -e TUI_PLATFORM_WORKSPACE=/workspace \
    -e TUI_PLATFORM_CROFT_HOME=/home/tui/.local/share/tui-platform/croft-home \
    -e TUI_PLATFORM_CROFT_BIN=/home/tui/.local/share/tui-platform/bin/croft \
    -e TUI_PLATFORM_NATIVE_VSCODE_BRIDGE=/run/tui-platform/native-vscode/vscode.sock \
    -e TERM=xterm-kitty -e COLORTERM=truecolor \
    -e KITTY_WINDOW_ID -e TUI_PLATFORM_TERMINAL_READY=1 \
    "$image"
