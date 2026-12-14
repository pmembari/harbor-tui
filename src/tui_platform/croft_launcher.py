"""Run Croft in the same Kitty PTY; install it only after Code Space is clicked.

Download and unpack the pinned Croft release using Python's standard library,
verified against upstream SHA256SUMS. No shell, sudo, Rust or extra dependency.
The Docker binary lives in the existing persistent Code Space volume.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tarfile
import tempfile
import threading
from typing import Callable, ContextManager
from urllib.request import urlopen


CROFT_VERSION = "0.2.258"
CROFT_RELEASE_URL = "https://github.com/vitali87/croft/releases/download/v"
MAX_ARCHIVE_BYTES = 100 * 1024 * 1024
MAX_BINARY_BYTES = 160 * 1024 * 1024
_install_lock = threading.Lock()
Progress = Callable[[str, int], None]


def _install_path(environ=None) -> Path:
    env = os.environ if environ is None else environ
    custom = env.get("TUI_PLATFORM_CROFT_BIN")
    if custom:
        return Path(custom).expanduser()
    return Path.home() / ".local" / "bin" / "croft"


def croft_executable() -> str | None:
    """Prefer a previously installed binary in the persistent user location."""
    preferred = _install_path()
    if preferred.is_file() and os.access(preferred, os.X_OK):
        return str(preferred)
    found = shutil.which("croft")
    if found:
        return found
    for candidate in (Path.home() / ".local/bin/croft",
                      Path.home() / ".cargo/bin/croft"):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def _release_target() -> str:
    system = platform.system()
    if system == "Linux":
        os_target = "unknown-linux-musl"
    elif system == "Darwin":
        os_target = "apple-darwin"
    else:
        raise RuntimeError("Croft's prebuilt installer supports Linux and macOS.")
    machine = platform.machine().lower()
    if machine in ("x86_64", "amd64"):
        architecture = "x86_64"
    elif machine in ("aarch64", "arm64"):
        architecture = "aarch64"
    else:
        raise RuntimeError(f"No Croft release for this CPU architecture: {machine}")
    return f"{architecture}-{os_target}"


def install_croft(progress: Progress | None = None) -> str:
    """SHA256-verify and atomically install Croft without blocking the TUI.

    Called by Code Space, in asyncio.to_thread, only when Croft is absent.
    Downloads are size-limited; only the named regular binary is extracted.
    """
    notify = progress or (lambda _message, _percent: None)
    with _install_lock:
        existing = croft_executable()
        if existing:
            return existing
        target = _release_target()
        archive_name = f"croft-{target}.tar.gz"
        prefix = f"{CROFT_RELEASE_URL}{CROFT_VERSION}"
        destination = _install_path()
        destination.parent.mkdir(parents=True, exist_ok=True)
        archive_path = None
        binary_path = None
        try:
            notify("Checking Croft release checksum…", 5)
            with urlopen(f"{prefix}/SHA256SUMS", timeout=30) as response:
                manifest = response.read(64 * 1024 + 1)
            if len(manifest) > 64 * 1024:
                raise RuntimeError("Croft checksum manifest exceeds the size limit.")
            expected = None
            for line in manifest.decode("utf-8").splitlines():
                parts = line.split()
                if len(parts) == 2 and parts[1].lstrip("*") == archive_name:
                    if len(parts[0]) != 64 or any(c not in "0123456789abcdefABCDEF" for c in parts[0]):
                        raise RuntimeError("Invalid Croft release checksum.")
                    expected = parts[0].lower()
                    break
            if expected is None:
                raise RuntimeError("The selected Croft archive is absent from SHA256SUMS.")

            notify("Downloading Croft…", 10)
            checksum = hashlib.sha256()
            with tempfile.NamedTemporaryFile(
                dir=destination.parent, prefix=".croft-archive-", delete=False,
            ) as staged:
                archive_path = Path(staged.name)
                with urlopen(f"{prefix}/{archive_name}", timeout=60) as response:
                    length_header = response.headers.get("Content-Length")
                    try:
                        total = int(length_header) if length_header else 0
                    except ValueError:
                        total = 0
                    if total > MAX_ARCHIVE_BYTES:
                        raise RuntimeError("Croft archive exceeds the download size limit.")
                    received = 0
                    last_percent = -1
                    while True:
                        chunk = response.read(128 * 1024)
                        if not chunk:
                            break
                        received += len(chunk)
                        if received > MAX_ARCHIVE_BYTES:
                            raise RuntimeError("Croft archive exceeds the download size limit.")
                        checksum.update(chunk)
                        staged.write(chunk)
                        percent = 10 + min(75, int(received * 75 / total)) if total else 10
                        if percent != last_percent:
                            notify("Downloading Croft…", percent)
                            last_percent = percent
            notify("Verifying Croft download…", 88)
            if checksum.hexdigest() != expected:
                raise RuntimeError("Croft SHA256 checksum mismatch; installation refused.")

            member_name = f"croft-{target}/croft"
            with tarfile.open(archive_path, mode="r:gz") as archive:
                try:
                    member = archive.getmember(member_name)
                except KeyError as exc:
                    raise RuntimeError("Croft release does not contain its executable.") from exc
                if not member.isfile() or not (0 < member.size <= MAX_BINARY_BYTES):
                    raise RuntimeError("Croft release has an invalid executable.")
                source = archive.extractfile(member)
                if source is None:
                    raise RuntimeError("Cannot read the Croft executable from its archive.")
                notify("Installing Croft…", 94)
                with tempfile.NamedTemporaryFile(
                    dir=destination.parent, prefix=".croft-binary-", delete=False,
                ) as staged:
                    binary_path = Path(staged.name)
                    remaining = member.size
                    with source:
                        while remaining:
                            chunk = source.read(min(128 * 1024, remaining))
                            if not chunk:
                                raise RuntimeError("The Croft executable is truncated.")
                            staged.write(chunk)
                            remaining -= len(chunk)
            binary_path.chmod(0o755)
            os.replace(binary_path, destination)
            binary_path = None
            notify("Croft installed. Opening Code Space…", 100)
            return str(destination)
        finally:
            for temporary in (archive_path, binary_path):
                if temporary is not None:
                    temporary.unlink(missing_ok=True)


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
    """Run Croft on the original Kitty PTY and restore Textual when it exits."""
    root = Path(workspace).expanduser().resolve()
    if not root.is_dir():
        raise RuntimeError("The Code Space workspace directory is unavailable.")
    executable = croft_executable()
    if executable is None:
        raise RuntimeError("Croft installation is unavailable. Retry from Code Space.")
    env = croft_environment()
    with suspend():
        result = subprocess.run(
            [executable, str(root)], cwd=str(root), env=env, check=False,
        )
    return result.returncode
