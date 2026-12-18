"""Install the TUI Platform native Croft UI build only on Code Space click.

This is an isolated binary, distinct from upstream Croft installed by the user.
The GitHub Actions build compiles the MIT-licensed upstream Rust source with
the auditable extensions-widget patch. Every asset is SHA-256 verified before
an atomic replacement; no sudo, compiler, shell or runtime Node dependency.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import platform
import tarfile
import tempfile
import threading
from urllib.request import urlopen

UI_TAG = "croft-chromium-ui-v0.2.264-r2"
UI_RELEASE = (
    "https://github.com/pmembari/tui-platform/releases/download/" + UI_TAG
)
MAX_ARCHIVE_BYTES = 100 * 1024 * 1024
MAX_BINARY_BYTES = 160 * 1024 * 1024
_lock = threading.Lock()


def supported_platform() -> bool:
    return platform.system() == "Linux" and platform.machine().lower() in ("x86_64", "amd64")


def ui_binary(environ=None) -> Path:
    from ..croft_launcher import croft_environment
    env = croft_environment(environ)
    override = env.get("TUI_PLATFORM_CROFT_UI_BIN")
    if override:
        return Path(override).expanduser()
    home = Path(env.get("HOME") or Path.home())
    return home / ".local" / "share" / "tui-platform" / "croft-ui" / UI_TAG / "croft"


def ui_up_to_date(environ=None) -> bool:
    """True only for the current tagged build, never an old UI revision."""
    candidate = ui_binary(environ)
    return candidate.is_file() and os.access(candidate, os.X_OK)


def ui_executable(environ=None) -> str | None:
    if ui_up_to_date(environ):
        return str(ui_binary(environ))
    # Preserve v1 when a v2 release is unavailable or the machine is offline.
    from ..croft_launcher import croft_environment
    env = croft_environment(environ)
    if env.get("TUI_PLATFORM_CROFT_UI_BIN"):
        return None
    home = Path(env.get("HOME") or Path.home())
    root = home / ".local" / "share" / "tui-platform" / "croft-ui"
    # Preserve the last successfully installed release when offline or while
    # the new Rust build is pending; never overwrite a user-supplied Croft.
    for previous in (
        root / "croft-chromium-ui-v0.2.264-r1" / "croft",
        root / "croft-ui-v0.2.258-r2" / "croft",
        root / "croft",
    ):
        if previous.is_file() and os.access(previous, os.X_OK):
            return str(previous)
    return None


def install_ui(progress=None, environ=None) -> str:
    """Download only the built/released custom artifact, never compile locally."""
    if not supported_platform():
        raise RuntimeError("The customized Croft Extensions UI currently supports Linux x86_64.")
    notify = progress or (lambda message, value: None)
    with _lock:
        if ui_up_to_date(environ):
            return str(ui_binary(environ))
        archive_name = "croft-x86_64-unknown-linux-musl.tar.gz"
        prefix = UI_RELEASE
        destination = ui_binary(environ)
        destination.parent.mkdir(parents=True, exist_ok=True)
        archive_path = None
        binary_path = None
        try:
            notify("Checking Croft Chromium-style workbench release…", 8)
            with urlopen(prefix + "/SHA256SUMS", timeout=20) as response:
                manifest = response.read(64 * 1024 + 1)
            if len(manifest) > 64 * 1024:
                raise RuntimeError("Custom Croft checksum manifest too large.")
            expected = None
            for line in manifest.decode("utf-8").splitlines():
                parts = line.split()
                if len(parts) == 2 and parts[1].lstrip("*") == archive_name:
                    expected = parts[0].lower()
                    break
            if (expected is None or len(expected) != 64 or
                    any(char not in "0123456789abcdef" for char in expected)):
                raise RuntimeError("Custom Croft checksum is missing or invalid.")
            checksum = hashlib.sha256()
            with tempfile.NamedTemporaryFile(
                dir=destination.parent, prefix=".croft-ui-archive-", delete=False,
            ) as staged:
                archive_path = Path(staged.name)
                notify("Downloading Croft native Chromium-style controls…", 15)
                with urlopen(prefix + "/" + archive_name, timeout=60) as response:
                    total = 0
                    while True:
                        block = response.read(128 * 1024)
                        if not block:
                            break
                        total += len(block)
                        if total > MAX_ARCHIVE_BYTES:
                            raise RuntimeError("Custom Croft release exceeds size limit.")
                        checksum.update(block)
                        staged.write(block)
            if checksum.hexdigest() != expected:
                raise RuntimeError("Custom Croft release SHA-256 mismatch.")
            notify("Installing verified Croft icon workbench…", 90)
            with tarfile.open(archive_path, "r:gz") as archive:
                name = "croft-x86_64-unknown-linux-musl/croft"
                try:
                    member = archive.getmember(name)
                except KeyError as exc:
                    raise RuntimeError("Custom Croft release lacks its executable.") from exc
                if not member.isfile() or not (0 < member.size <= MAX_BINARY_BYTES):
                    raise RuntimeError("Custom Croft release has invalid executable type.")
                source = archive.extractfile(member)
                if source is None:
                    raise RuntimeError("Cannot extract custom Croft executable.")
                with tempfile.NamedTemporaryFile(
                    dir=destination.parent, prefix=".croft-ui-bin-", delete=False,
                ) as staged:
                    binary_path = Path(staged.name)
                    remaining = member.size
                    with source:
                        while remaining:
                            block = source.read(min(128 * 1024, remaining))
                            if not block:
                                raise RuntimeError("Custom Croft executable is truncated.")
                            staged.write(block)
                            remaining -= len(block)
            binary_path.chmod(0o755)
            os.replace(binary_path, destination)
            binary_path = None
            notify("Croft icon workbench installed.", 100)
            return str(destination)
        finally:
            for path in (archive_path, binary_path):
                if path is not None:
                    path.unlink(missing_ok=True)
