"""Launch the host's real graphical VS Code; never render it inside Kitty.

The container sends exactly one fixed OPEN request to a short-lived,
host-owned Unix socket. It cannot provide a command, argument or path.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import socket
import subprocess


BRIDGE_ENV = "TUI_PLATFORM_NATIVE_VSCODE_BRIDGE"
SNAPSHOT_ENV = "TUI_PLATFORM_HOST_APPS_SNAPSHOT"


def vscode_executable():
    """Find an installed desktop editor, preferring Microsoft VS Code."""
    for name in ("code", "code-oss", "codium"):
        path = shutil.which(name)
        if path:
            return path
    return None


def launch_native_vscode(workspace):
    """Start a host GUI window, using the existing VS Code profile/extensions."""
    root = Path(workspace).expanduser().resolve()
    if not root.is_dir():
        raise RuntimeError("The launch workspace directory is unavailable.")
    executable = vscode_executable()
    if not executable:
        raise RuntimeError(
            "Native VS Code is not installed on the host. "
            "Install Visual Studio Code (code) to use Code Space."
        )
    try:
        # Never pass a shell command, untrusted desktop-file Exec field, or
        # container-controlled workspace path to this host process.
        subprocess.Popen(
            [executable, "--new-window", str(root)],
            cwd=str(root),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as exc:
        raise RuntimeError("Could not launch native VS Code on the host.") from exc
    return "Native VS Code launch requested."


def request_host_vscode(socket_path):
    """Request only the fixed host editor action; no command or path injection."""
    if not socket_path:
        raise RuntimeError(
            "Docker was started without the native VS Code host bridge. "
            "Launch through the installed Docker-mode tui-platform command."
        )
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(3.0)
            connection.connect(socket_path)
            connection.sendall(b"OPEN\\n")
            response = connection.recv(48).strip()
    except (OSError, TimeoutError) as exc:
        raise RuntimeError(
            "Native VS Code host bridge is unavailable. Restart Docker-mode TUI Platform."
        ) from exc
    if response == b"OK":
        return "Native VS Code launch requested on the host."
    if response == b"NOT_INSTALLED":
        raise RuntimeError(
            "Native VS Code is not installed on the host. "
            "Install Visual Studio Code (code) and reopen Code Space."
        )
    raise RuntimeError("The host could not launch native VS Code.")


def open_code_space(workspace):
    """Use the host directly, or the restricted bridge when inside Docker."""
    if os.environ.get(SNAPSHOT_ENV) or Path("/.dockerenv").exists():
        return request_host_vscode(os.environ.get(BRIDGE_ENV))
    return launch_native_vscode(workspace)
