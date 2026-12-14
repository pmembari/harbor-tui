"""Native, user-scoped code-server bootstrap for the embedded Code Space.

Only used when a user opens Code Space in native Kitty and code-server is
missing. Never installs system packages, never runs in the Docker runtime.
"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from urllib.request import urlopen


INSTALLER_URL = "https://code-server.dev/install.sh"


def find_code_server():
    for candidate in (shutil.which("code-server"),
                      str(Path.home() / ".local/bin/code-server")):
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def _install_user_code_server():
    """Fetch the official installer over HTTPS and run standalone user install."""
    if os.environ.get("TUI_PLATFORM_HOST_APPS_SNAPSHOT"):
        raise RuntimeError("The Docker image must bundle code-server at build time.")
    if not shutil.which("sh"):
        raise RuntimeError("A POSIX shell is needed to install Code Space.")
    with tempfile.TemporaryDirectory(prefix="tui-code-space-") as directory:
        script = Path(directory) / "install.sh"
        with urlopen(INSTALLER_URL, timeout=20) as response:
            if response.geturl().split(":", 1)[0].lower() != "https":
                raise RuntimeError("Code Space installer redirected outside HTTPS.")
            data = response.read(500_001)
        if len(data) > 500_000 or not data.startswith(b"#!/"):
            raise RuntimeError("Unexpected code-server installer response.")
        script.write_bytes(data)
        env = dict(os.environ)
        env["HOME"] = str(Path.home())
        completed = subprocess.run(
            ["sh", str(script), "--method=standalone"], env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, timeout=240, check=False,
        )
        if completed.returncode:
            raise RuntimeError("code-server installation failed: " +
                               completed.stdout[-250:].strip())
    executable = find_code_server()
    if not executable:
        raise RuntimeError("Installer finished, but ~/.local/bin/code-server is missing.")
    return executable


async def ensure_code_server():
    existing = find_code_server()
    if existing:
        return existing
    return await asyncio.to_thread(_install_user_code_server)
