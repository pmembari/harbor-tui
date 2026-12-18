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
    """Prefer the independently verified customized Croft Extensions build."""
    from ..croft_ui_installer import ui_executable
    customized = ui_executable()
    if customized:
        return customized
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


# The built-in Croft VS Code importer converts the original theme JSON into
# a native palette. Download only when Code Space opens, and never replace a
# user-selected theme after its first successful setup.
CROFT_THEME_URL = (
    "https://raw.githubusercontent.com/freeCodeCamp/"
    "freecodecamp-dark-vscode-theme/main/themes/"
    "freeCodeCamp%20Dark%20Theme-color-theme.json"
)
CROFT_THEME_ID = "freecodecamp-dark"
CROFT_THEME_MAX_BYTES = 256 * 1024


def configure_croft_theme(executable: str, environ=None) -> None:
    """Import and select freeCodeCamp Dark without resetting Croft preferences.

    Runs at Code Space launch, after the on-demand Croft installation.
    Failures propagate so the user sees the setup problem instead of a
    silently unchanged theme. An existing user selection is never overwritten.
    """
    import json
    from urllib.request import Request

    env = croft_environment(environ)
    config_home = Path(env.get("XDG_CONFIG_HOME") or Path(env["HOME"]) / ".config")
    config_file = config_home / "croft" / "config.json"
    manifest_file = (
        config_home / "croft" / "extensions"
        / ("theme-" + CROFT_THEME_ID) / "extension.toml"
    )

    prefs = {}
    if config_file.is_file():
        try:
            prefs = json.loads(config_file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise RuntimeError("Cannot read existing Croft settings safely.") from exc
        if not isinstance(prefs, dict):
            raise RuntimeError("Croft settings must be a JSON object.")

    # The customized fork bundles its own STAC/S3-aligned native theme.
    # Select it only for a new profile and never overwrite a user choice.
    # This avoids downloading the VS Code theme during first Code Space launch.
    if not prefs.get("theme") and "croft-chromium-ui-v0.2.264-r2" in Path(executable).parts:
        prefs["theme"] = "tui-platform-chromium"
        config_file.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=config_file.parent,
            prefix=".croft-config-", delete=False,
        ) as staged:
            staged_path = Path(staged.name)
            json.dump(prefs, staged, indent=2)
            staged.write("\n")
        try:
            os.replace(staged_path, config_file)
        finally:
            staged_path.unlink(missing_ok=True)
        return

    first_install = not manifest_file.is_file()
    if first_install and prefs.get("theme"):
        # Respect an existing explicit theme choice; do not download another.
        return
    if first_install:
        # Keep the original JSON only briefly: Croft installs its generated
        # extension.toml in the same persistent user config directory.
        request = Request(
            CROFT_THEME_URL,
            headers={"User-Agent": "tui-platform-croft-theme/1.0"},
        )
        with urlopen(request, timeout=30) as response:
            if response.geturl().split(":", 1)[0].lower() != "https":
                raise RuntimeError("Croft theme download redirected outside HTTPS.")
            data = response.read(CROFT_THEME_MAX_BYTES + 1)
        if len(data) > CROFT_THEME_MAX_BYTES:
            raise RuntimeError("Croft theme exceeds the download size limit.")
        try:
            source = json.loads(data)
        except (UnicodeDecodeError, ValueError) as exc:
            raise RuntimeError("Croft theme is not valid JSON.") from exc
        if not isinstance(source, dict) or not isinstance(source.get("colors"), dict):
            raise RuntimeError("Downloaded Croft theme has no color palette.")

        config_file.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="croft-theme-") as directory:
            theme_file = Path(directory) / "freecodecamp-dark.json"
            theme_file.write_bytes(data)
            try:
                completed = subprocess.run(
                    [executable, "theme-import", str(theme_file), "--id", CROFT_THEME_ID],
                    env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, timeout=60, check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError("Croft theme conversion timed out.") from exc
            if completed.returncode:
                raise RuntimeError(
                    "Croft could not import freeCodeCamp Dark; "
                    "please update your Croft installation."
                )
        if not manifest_file.is_file():
            raise RuntimeError("Croft theme importer did not create its manifest.")

    # On first theme installation, choose the requested theme even if the
    # earlier Croft default was saved. Later launches respect user choices.
    if first_install or not prefs.get("theme"):
        prefs["theme"] = CROFT_THEME_ID
        config_file.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=config_file.parent,
            prefix=".croft-config-", delete=False,
        ) as staged:
            staged_path = Path(staged.name)
            json.dump(prefs, staged, indent=2)
            staged.write("\n")
        try:
            os.replace(staged_path, config_file)
        finally:
            staged_path.unlink(missing_ok=True)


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
