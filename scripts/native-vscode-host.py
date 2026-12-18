#!/usr/bin/env python3
"""Host-only fixed-action bridge for the native VS Code window.

The socket is created inside a private per-session directory mounted into the
container. No host command, environment variable, or path comes from clients.
The host's own launch directory is fixed before the TUI starts.
"""
from __future__ import annotations

import os
from pathlib import Path
import socket
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from tui_platform.native_vscode import launch_native_vscode  # noqa: E402


def main(args=None):
    argv = sys.argv[1:] if args is None else args
    if len(argv) != 2:
        print("Usage: native-vscode-host.py SOCKET WORKSPACE", file=sys.stderr)
        return 2
    socket_path = Path(argv[0])
    workspace = Path(argv[1]).resolve()
    if not workspace.is_dir() or not socket_path.parent.is_dir():
        print("Invalid host Code Space workspace or socket directory.", file=sys.stderr)
        return 1
    # Path belongs to a new mktemp directory, owned by the initiating host
    # user. Never replace a pre-existing socket or another user's file.
    if socket_path.exists() or socket_path.is_symlink():
        print("Host Code Space socket path already exists.", file=sys.stderr)
        return 1
    os.umask(0o077)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
        server.bind(str(socket_path))
        os.chmod(socket_path, 0o600)
        server.listen(4)
        while True:
            with server.accept()[0] as peer:
                peer.settimeout(3)
                try:
                    # Only a single, exact request is permitted. The container
                    # never controls executable, launch arguments or host path.
                    request = peer.recv(64)
                    if request != b"OPEN\n":
                        peer.sendall(b"DENIED\n")
                        continue
                    try:
                        launch_native_vscode(workspace)
                    except RuntimeError as exc:
                        status = (b"NOT_INSTALLED\n" if "not installed" in str(exc)
                                  else b"FAILED\n")
                    else:
                        status = b"OK\n"
                    peer.sendall(status)
                except (OSError, TimeoutError):
                    continue


if __name__ == "__main__":
    raise SystemExit(main())
