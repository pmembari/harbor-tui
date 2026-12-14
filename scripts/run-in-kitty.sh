#!/bin/sh
# Launch a terminal TUI in Kitty, never in the invoking non-Kitty terminal.
set -eu

if [ "$#" -eq 0 ]; then
    echo "Usage: run-in-kitty.sh COMMAND [ARGS...]" >&2
    exit 2
fi

if [ -n "${KITTY_WINDOW_ID:-}" ] && [ -t 0 ] && [ -t 1 ]; then
    # Stay attached to the original Kitty PTY for mouse and graphics escapes.
    exec "$@"
fi

if [ -n "${SSH_CONNECTION:-}" ] || [ -n "${SSH_TTY:-}" ]; then
    echo "A local Kitty graphical session is required; refusing remote launch." >&2
    exit 1
fi

if ! command -v kitty >/dev/null 2>&1; then
    echo "Kitty is not installed. Install Kitty on the host before running the TUI." >&2
    exit 1
fi

if [ -z "${DISPLAY:-}" ] && [ -z "${WAYLAND_DISPLAY:-}" ]; then
    echo "Cannot open Kitty: no local graphical display detected." >&2
    exit 1
fi

script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
echo "Opening TUI Platform in a new Kitty terminal..."
# Kitty inherits the host working directory, PATH, and container credentials.
# Reenter this script so Docker runs only from the actual Kitty PTY.
exec kitty --hold sh "$script_dir/$(basename -- "$0")" "$@"
