#!/bin/sh
# Host launcher for the Docker image. Put this on PATH as 'tui-platform'
# when using Docker; the command then needs no Docker flags or mount options.
set -eu

launcher_path=$(readlink -f -- "$0")
script_dir=$(CDPATH= cd -- "$(dirname -- "$launcher_path")" && pwd)
image="${TUI_PLATFORM_DOCKER_IMAGE:-tui-platform:kitty}"
workspace_dir=$(pwd -P)

if [ -n "${KITTY_WINDOW_ID:-}" ] && [ -t 0 ] && [ -t 1 ]; then
    # Preserve the original Kitty PTY and the host launch directory.
    cd "$workspace_dir"
    exec sh "$script_dir/run-docker-with-apps.sh" "$image"
fi

if [ -n "${SSH_CONNECTION:-}" ] || [ -n "${SSH_TTY:-}" ]; then
    echo "A local Kitty session is required for Docker graphical rendering." >&2
    exit 1
fi

if ! command -v kitty >/dev/null 2>&1; then
    echo "Kitty is required. Install Kitty and retry." >&2
    exit 1
fi

if [ -z "${DISPLAY:-}" ] && [ -z "${WAYLAND_DISPLAY:-}" ]; then
    echo "A local graphical session is required." >&2
    exit 1
fi

exec kitty --hold --directory "$workspace_dir" sh "$script_dir/docker-tui-platform.sh"
