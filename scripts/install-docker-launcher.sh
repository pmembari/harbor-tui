#!/bin/sh
# One-time Docker-mode installation; runtime invocation remains:
# kitty --hold tui-platform
set -eu

script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
target_dir="${HOME:?}/.local/bin"
target="$target_dir/tui-platform"
source="$script_dir/docker-tui-platform.sh"
mkdir -p "$target_dir"

if [ -L "$target" ] && [ "$(readlink -f -- "$target")" = "$source" ]; then
    echo "Docker-mode tui-platform launcher is already installed: $target"
    exit 0
fi

if [ -e "$target" ] || [ -L "$target" ]; then
    if [ -e "$target.native" ] || [ -L "$target.native" ]; then
        echo "Cannot replace existing launcher: backup already exists at $target.native" >&2
        exit 1
    fi
    # Keep an existing native entrypoint available without overwriting it.
    mv "$target" "$target.native"
    echo "Preserved previous tui-platform command as $target.native"
fi

ln -s "$source" "$target"
echo "Docker-mode launcher installed: $target"
echo "Run: kitty --hold tui-platform"
case ":$PATH:" in
    *:"$target_dir":*) ;;
    *) echo "Ensure $target_dir is on your PATH for future terminals." >&2 ;;
esac
