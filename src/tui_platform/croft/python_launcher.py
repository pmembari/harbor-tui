"""Launch the Python/Textual Croft IDE in TUI Platform's *same* terminal.

Code Space delegates the alternate screen to a second Textual process while
TUI Platform is suspended. There is no browser window, Chromium screenshot
stream, web server, localhost, or Rust compiler in the default path.

Local development prefers a sibling Croft source checkout and uv run.
Otherwise, uv installs the owner's Python Croft package when Code Space is
clicked, never during the TUI Platform installation or app startup.
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
from typing import Callable, ContextManager

from ..croft_launcher import croft_environment

Progress = Callable[[str, int], None]
INSTALL_SOURCE = "git+https://github.com/pmembari/croft.git"
_uv_install_lock = threading.Lock()


def _executable(path: str | Path | None) -> str | None:
    if not path:
        return None
    candidate = shutil.which(str(path))
    if candidate:
        return candidate
    path = Path(path).expanduser()
    if path.is_file() and os.access(path, os.X_OK):
        return str(path.resolve())
    return None


def _uv_executable(env=None) -> str | None:
    env = os.environ if env is None else env
    explicit = env.get("TUI_PLATFORM_UV_BIN")
    if explicit:
        return _executable(explicit)
    return _executable("uv") or _executable(Path.home() / ".local/bin/uv")


def _local_source(env=None) -> Path | None:
    env = os.environ if env is None else env
    explicit = env.get("TUI_PLATFORM_CROFT_PYTHON_SOURCE")
    if explicit:
        candidates = [Path(explicit).expanduser()]
    else:
        candidates = [
            Path(__file__).resolve().parents[4] / "croft",
            Path.cwd().parent / "croft",
            Path.cwd() / "croft",
        ]
    for candidate in candidates:
        source = candidate.resolve()
        if (source / "pyproject.toml").is_file() and (
            source / "src/croft_python/__main__.py"
        ).is_file():
            return source
    if explicit:
        raise RuntimeError(
            "TUI_PLATFORM_CROFT_PYTHON_SOURCE must point to a Python Croft "
            "checkout containing pyproject.toml and src/croft_python/."
        )
    return None


def python_croft_command(env=None) -> list[str] | None:
    """Resolve Python Croft only, never accidentally launch a Rust 'croft'."""
    env = os.environ if env is None else env
    explicit = env.get("TUI_PLATFORM_CROFT_PYTHON_BIN")
    if explicit:
        executable = _executable(explicit)
        if not executable:
            raise RuntimeError(f"Python Croft executable not found: {explicit}")
        return [executable]

    source = _local_source(env)
    uv = _uv_executable(env)
    if source and uv:
        # uv resolves the Hatchling source project and its Python >=3.12
        # environment on first invocation; later launches use its cache.
        return [uv, "run", "--project", str(source), "croft-python"]

    command = _executable("croft-python")
    if not command:
        command = _executable(Path.home() / ".local/bin/croft-python")
    if not command and env.get("TUI_PLATFORM_HOST_APPS_SNAPSHOT"):
        # In Docker the editor's HOME lives in its persistent workspace
        # volume rather than /home/tui, so uv's executable survives restarts.
        home = Path(
            env.get("TUI_PLATFORM_CROFT_HOME")
            or "/home/tui/.local/share/tui-platform/croft-home"
        )
        command = _executable(home / ".local/bin/croft-python")
    if command:
        return [command]

    if (
        importlib.util.find_spec("croft_python") is not None
        and importlib.util.find_spec("pyte") is not None
    ):
        return [sys.executable, "-m", "croft_python"]
    return None


def install_python_croft(progress: Progress | None = None) -> list[str]:
    """Install an actual Python Croft executable *only* on Code Space click.

    The caller runs this off the Textual event loop. No pipe-to-shell or
    custom download script is used; uv verifies package build metadata.
    """
    notify = progress or (lambda _message, _percent: None)
    with _uv_install_lock:
        existing = python_croft_command()
        if existing:
            notify("Python Croft ready", 100)
            return existing
        uv = _uv_executable()
        if not uv:
            raise RuntimeError(
                "Python Croft needs uv. Install it with your existing uv "
                "installation method, or provide a local Croft source checkout "
                "and TUI_PLATFORM_CROFT_PYTHON_BIN."
            )
        notify("Installing Python Croft with uv on demand", 10)
        env = croft_environment()
        # The source repository is user-selected, not an arbitrary request.
        # It is installed in uv's isolated tool environment, not system Python.
        try:
            result = subprocess.run(
                [uv, "tool", "install", "--python", "3.12",
                 "--from", INSTALL_SOURCE, "croft-python"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                errors="replace",
                env=env,
                check=False,
                timeout=300,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError(f"uv could not install Python Croft: {exc}") from exc
        if result.returncode:
            detail = (result.stderr or result.stdout).strip().splitlines()
            raise RuntimeError(
                "uv failed to install Python Croft: "
                + ("; ".join(detail[-3:])[:350] if detail else "unknown error")
            )
        command = python_croft_command()
        if not command:
            # uv adds the executable to its tool bin; this may not be in PATH.
            fallback = Path(env.get("UV_TOOL_BIN_DIR", str(Path(env["HOME"]) / ".local/bin")))
            executable = _executable(fallback / "croft-python")
            if executable:
                command = [executable]
        if not command:
            raise RuntimeError(
                "uv installed Python Croft but the croft-python command is "
                "not accessible. Set TUI_PLATFORM_CROFT_PYTHON_BIN."
            )
        notify("Python Croft installed", 100)
        return command


def launch_python_croft(
    workspace: Path | str,
    suspend: Callable[[], ContextManager[None]],
    command: list[str] | None = None,
) -> int:
    """Give Python Croft the original Kitty PTY and restore its parent on exit."""
    root = Path(workspace).expanduser().resolve()
    if not root.is_dir():
        raise RuntimeError("The Code Space workspace directory is unavailable.")
    argv = list(command) if command is not None else python_croft_command()
    if not argv:
        raise RuntimeError("Python Croft is unavailable. Retry from Code Space.")
    env = croft_environment()
    # Do NOT override stdin/stdout/stderr, detach sessions, use a shell, or
    # create a web server: both Textual applications share the one terminal.
    with suspend():
        result = subprocess.run([*argv, str(root)], cwd=str(root), env=env, check=False)
    return result.returncode
