"""Run the *prebuilt VS Code fork terminal adapter* in TUI Platform's Kitty PTY.

No Code-OSS, code-server, Electron, node-gyp, pnpm, esbuild or dev server is
started or built when Apps -> Code Space is clicked. Only an already-built
bundle is executed. A release can be SHA-256 verified and cached on first use.

Important: the VS Code source fork still needs substantial TUI adaptation for
full editor, extension host and debugging feature parity.
"""
from __future__ import annotations

import hashlib
from io import BytesIO
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import threading
from typing import Callable, ContextManager
from urllib.parse import quote
from urllib.request import Request, urlopen

from ..croft_launcher import croft_environment

Progress = Callable[[str, int], None]
RELEASE_TAG = "vscode-tui-v0.1.1"
RELEASE_BASE = "https://github.com/pmembari/vscode/releases/download/"
ARCHIVE = "vscode-tui-node22.tar.gz"
MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
MAX_BUNDLE_BYTES = 128 * 1024 * 1024
_INSTALL_LOCK = threading.Lock()


def _env(environ=None) -> dict[str, str]:
    return croft_environment(environ)


def _node_executable(environ=None) -> str | None:
    env = os.environ if environ is None else environ
    explicit = env.get("TUI_PLATFORM_NODE_BIN")
    if explicit:
        path = Path(explicit).expanduser()
        if path.is_file() and os.access(path, os.X_OK):
            return str(path.resolve())
        return shutil.which(explicit)
    return shutil.which("node")


def _checkout(environ=None) -> Path | None:
    env = os.environ if environ is None else environ
    selected = env.get("TUI_PLATFORM_VSCODE_ROOT")
    candidates = ([Path(selected).expanduser()] if selected else [
        Path(__file__).resolve().parents[4] / "vscode",
        Path.cwd().parent / "vscode",
        Path.cwd() / "vscode",
    ])
    for candidate in candidates:
        directory = candidate.resolve()
        if (directory / "tui" / "package.json").is_file() and (
            directory / "src" / "vs" / "editor"
        ).is_dir():
            return directory
    if selected:
        raise RuntimeError(
            "TUI_PLATFORM_VSCODE_ROOT must point to a pmembari/vscode checkout."
        )
    return None


def _install_root(environ=None) -> Path:
    env = _env(environ)
    override = env.get("TUI_PLATFORM_VSCODE_TUI_HOME")
    if override:
        return Path(override).expanduser()
    # croft_environment redirects HOME to the persistent Docker editor volume.
    return Path(env.get("HOME") or Path.home()) / ".local/share/tui-platform/vscode-tui"


def _bundle_command(path: Path, environ=None) -> list[str]:
    node = _node_executable(environ)
    if not node:
        raise RuntimeError(
            "The prebuilt VS Code TUI requires Node.js 22+ at runtime. "
            "Install the Node runtime or set TUI_PLATFORM_NODE_BIN."
        )
    return [node, str(path.resolve())]


def vscode_tui_command(environ=None) -> list[str] | None:
    """Resolve a verified installed bundle or prebuilt local artifact.

    Never run 'npm', 'pnpm', 'esbuild', 'uv run' or 'code-server' at startup.
    """
    env = os.environ if environ is None else environ
    override = env.get("TUI_PLATFORM_VSCODE_TUI_BIN")
    if override:
        selected = Path(override).expanduser()
        if not selected.is_file():
            raise RuntimeError("VS Code TUI bundle not found: " + str(selected))
        return _bundle_command(selected, env)

    source = _checkout(env)
    if source:
        built = source / "tui/dist/vscode-tui.mjs"
        if built.is_file():
            return _bundle_command(built, env)

    installed = _install_root(env) / "current/vscode-tui.mjs"
    if installed.is_file():
        return _bundle_command(installed, env)
    return None


def _download(url: str, max_bytes: int) -> bytes:
    request = Request(url, headers={"User-Agent": "tui-platform-vscode-tui/1.0"})
    with urlopen(request, timeout=30) as response:
        if response.geturl().split(":", 1)[0].lower() != "https":
            raise RuntimeError("VS Code TUI release redirected away from HTTPS.")
        content = response.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise RuntimeError("VS Code TUI artifact exceeds download size limit.")
    return content


def _expected_digest(data: bytes) -> str:
    try:
        lines = data.decode("ascii").splitlines()
    except UnicodeError as exc:
        raise RuntimeError("Invalid VS Code TUI release checksums.") from exc
    for line in lines:
        match = re.fullmatch(r"([a-fA-F0-9]{64})\s+\*?vscode-tui-node22\.tar\.gz", line.strip())
        if match:
            return match.group(1).lower()
    raise RuntimeError("Missing VS Code TUI SHA-256 checksum.")


def _extract_bundle(archive: bytes) -> bytes:
    # Only the single expected regular file is used. Never extract arbitrary
    # paths, symlinks or tar metadata into the workspace or host filesystem.
    try:
        with tarfile.open(fileobj=BytesIO(archive), mode="r:gz") as tar:
            members = tar.getmembers()
            if len(members) != 1 or members[0].name != "vscode-tui.mjs":
                raise RuntimeError("Unexpected VS Code TUI release contents.")
            member = members[0]
            if not member.isfile() or not 0 < member.size <= MAX_BUNDLE_BYTES:
                raise RuntimeError("VS Code TUI release is not a regular bundle.")
            stream = tar.extractfile(member)
            if stream is None:
                raise RuntimeError("Cannot read VS Code TUI bundle.")
            code = stream.read(MAX_BUNDLE_BYTES + 1)
            if len(code) != member.size:
                raise RuntimeError("VS Code TUI release has an invalid bundle size.")
            return code
    except (OSError, EOFError, tarfile.TarError) as exc:
        raise RuntimeError("Invalid VS Code TUI release archive.") from exc


def install_vscode_tui(progress: Progress | None = None, environ=None, *, force: bool = False) -> list[str]:
    """Fetch one verified, precompiled runtime on first Code Space click.

    This method never compiles VS Code. No background updating or autoupdate.
    """
    env = _env(environ)
    notify = progress or (lambda _message, _percent: None)
    with _INSTALL_LOCK:
        existing = vscode_tui_command(env)
        if existing and not force:
            notify("Prebuilt VS Code TUI ready", 100)
            return existing
        if _node_executable(env) is None:
            raise RuntimeError("Install Node.js 22+ for the VS Code TUI release.")
        tag = env.get("TUI_PLATFORM_VSCODE_TUI_RELEASE_TAG", RELEASE_TAG)
        if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,96}", tag):
            raise RuntimeError("Invalid VS Code TUI release tag.")
        base = RELEASE_BASE + quote(tag, safe="") + "/"
        notify("Downloading prebuilt VS Code TUI (no source build)", 10)
        hashes = _download(base + "SHA256SUMS", 16 * 1024)
        blob = _download(base + ARCHIVE, MAX_ARCHIVE_BYTES)
        expected = _expected_digest(hashes)
        if hashlib.sha256(blob).hexdigest() != expected:
            raise RuntimeError("VS Code TUI release SHA-256 mismatch.")
        notify("Verifying terminal runtime", 75)
        bundle = _extract_bundle(blob)
        target = _install_root(env) / "current/vscode-tui.mjs"
        target.parent.mkdir(parents=True, exist_ok=True)
        staged = None
        try:
            with tempfile.NamedTemporaryFile(
                dir=target.parent, prefix=".vscode-tui-", suffix=".mjs",
                delete=False
            ) as stream:
                staged = Path(stream.name)
                stream.write(bundle)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(staged, target)
        finally:
            if staged:
                staged.unlink(missing_ok=True)
        notify("VS Code TUI installed for offline launches", 100)
        return _bundle_command(target, env)


def runtime_info(command: list[str], *, timeout: float = 6.0) -> dict:
    """Read the fork's versioned compatibility contract before terminal handoff.

    This is a bounded, noninteractive probe. No Electron, code-server, or
    extension service is started and no application is installed here.
    """
    import json

    if len(command) < 2:
        raise RuntimeError("VS Code TUI runtime command is incomplete.")
    try:
        result = subprocess.run(
            [*command, "--runtime-info"],
            capture_output=True, text=True, timeout=timeout, check=False,
            env=_env(),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("VS Code TUI compatibility check failed.") from exc
    if result.returncode != 0 or len(result.stdout) > 8192:
        raise RuntimeError(
            "VS Code TUI runtime is missing the compatibility handshake. "
            "Rebuild pmembari/vscode and install the matching release."
        )
    try:
        info = json.loads(result.stdout)
    except (ValueError, TypeError) as exc:
        raise RuntimeError("VS Code TUI returned invalid runtime metadata.") from exc
    if not isinstance(info, dict) or info.get("runtime") != "vscode-tui" or info.get("protocol") != 1:
        raise RuntimeError("Incompatible VS Code TUI runtime protocol (expected 1).")
    if info.get("rendering") != "terminal" or info.get("workspaceArgument") is not True:
        raise RuntimeError("VS Code TUI is not compatible with Kitty workspace handoff.")
    launcher = info.get("launcher")
    if not isinstance(launcher, dict) or launcher.get("appId") != "__vscode_tui__":
        raise RuntimeError("Runtime is not the dedicated VS Code TUI application.")
    capabilities = info.get("capabilities")
    if not isinstance(capabilities, dict) or capabilities.get("editor") is not True:
        raise RuntimeError("VS Code TUI editor capability is unavailable.")
    if any(capabilities.get(key) is not False for key in ("electron", "codeServer")):
        raise RuntimeError("VS Code TUI runtime must not require Electron or code-server.")
    return info


def supported_features(info: dict) -> tuple[str, ...]:
    """Describe only features that a compatible fork actually advertises."""
    capabilities = info.get("capabilities") or {}
    names = {
        "editor": "VS Code text model",
        "fileExplorer": "Explorer",
        "recursiveExplorer": "Nested Explorer",
        "workspaceSearch": "Workspace Search",
        "commandPalette": "Command Palette",
        "wordInspection": "Word inspection",
        "gitStatus": "Git status",
    }
    return tuple(label for key, label in names.items()
                 if capabilities.get(key) is True)


def feature_summary(info: dict) -> str:
    """Short, truthful UI summary; never imply an extension host is ready."""
    features = supported_features(info)
    return "VS Code TUI: " + (", ".join(features) if features else "basic runtime")


def launch_vscode_tui(
    workspace: Path | str,
    suspend: Callable[[], ContextManager[None]],
    command: list[str] | None = None,
) -> int:
    """Release the same Kitty PTY to the VS Code source-fork TUI and restore it."""
    root = Path(workspace).expanduser().resolve()
    if not root.is_dir():
        raise RuntimeError("Code Space workspace is unavailable.")
    argv = list(command) if command is not None else vscode_tui_command()
    if not argv:
        raise RuntimeError("VS Code TUI runtime is unavailable; install or build it first.")
    # Keep tty stdin/stdout/stderr inherited; never start a second window,
    # code-server, an HTTP service or a detached development process.
    with suspend():
        process = subprocess.run(
            [*argv, str(root)], cwd=str(root), env=_env(), check=False
        )
    return process.returncode
