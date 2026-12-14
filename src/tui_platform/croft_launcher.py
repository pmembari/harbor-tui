"""Launch the Croft terminal IDE on the current Kitty PTY.

Croft is a Rust/crossterm TUI. Unlike code-server it must own the tty:
Textual releases terminal modes via App.suspend() while Croft runs, then
repaints the same Kitty window when Croft quits. No video capture or new window.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
from typing import Callable, ContextManager


def croft_executable() -> str | None:
    """Locate a preinstalled Croft binary without fetching or executing a shell."""
    found = shutil.which("croft")
    if found:
        return found
    for candidate in (Path.home() / ".local/bin/croft",
                      Path.home() / ".cargo/bin/croft"):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def croft_environment(environ=None) -> dict[str, str]:
    """Make Croft config/servers writable and persistent in the Docker volume."""
    env = dict(os.environ if environ is None else environ)
    if env.get("TUI_PLATFORM_HOST_APPS_SNAPSHOT"):
        home = Path(env.get("TUI_PLATFORM_CROFT_HOME")
                    or "/home/tui/.local/share/tui-platform/croft-home")
        home.mkdir(parents=True, exist_ok=True)
        env["HOME"] = str(home)
        env["XDG_CONFIG_HOME"] = str(home / ".config")
        env["XDG_CACHE_HOME"] = str(home / ".cache")
        env["XDG_DATA_HOME"] = str(home / ".local/share")
    return env


def launch_croft(workspace: Path | str,
                 suspend: Callable[[], ContextManager[None]]) -> int:
    """Run Croft against the mounted project, returning its exact exit code.

    Only the resolved project directory is passed as one literal argument.
    We intentionally do not invoke a shell or put Croft behind a PTY shim:
    doing so would lose Kitty-specific keyboard and graphics protocols.
    """
    root = Path(workspace).expanduser().resolve()
    if not root.is_dir():
        raise RuntimeError("The Code Space workspace directory is unavailable.")
    executable = croft_executable()
    if executable is None:
        raise RuntimeError(
            "Croft is not installed. Run 'task croft:install' on the host "
            "or rebuild the Docker image with 'task docker:build'."
        )
    env = croft_environment()
    with suspend():
        result = subprocess.run(
            [executable, str(root)], cwd=str(root), env=env, check=False,
        )
    return result.returncode
