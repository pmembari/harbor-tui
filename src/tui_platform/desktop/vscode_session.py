"""Run only installed Microsoft VS Code on a private virtual X11 display."""
from __future__ import annotations

import asyncio
import fcntl
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import stat
import struct
import tempfile

from .vscode_rfb import RfbClient, checked_size
from .vscode_dependencies import renderer_paths
from ..shared import runtime_logs


def is_microsoft_vscode(item):
    """Recognize the Microsoft launcher, independently of its XDG filename.

    Desktop entries can be renamed or overridden by the user. This is a
    routing decision, not a trust decision: microsoft_code() separately
    verifies the actual installed executable before starting a session.
    """
    name = " ".join(str(item.get("name", "")).split()).casefold()
    desktop_id = str(item.get("id", "")).casefold()
    if name == "visual studio code":
        return True
    # Short aliases are accepted only for the known stable Microsoft entries.
    return name in {"code", "vs code"} and desktop_id in {
        "code.desktop", "code_code.desktop", "com.visualstudio.code.desktop",
        "visual-studio-code.desktop",
    }


def microsoft_code():
    """Verify the installed desktop product, not the terminal adapter or OSS."""
    command = shutil.which("code")
    if command:
        path = Path(command).resolve()
        for root in (path.parent, path.parent.parent, Path("/usr/share/code"),
                     Path("/snap/code/current/usr/share/code")):
            try:
                product = json.loads((root / "resources/app/product.json").read_text())
                binary = root / "code"
                if (product.get("nameLong") == "Visual Studio Code"
                        and product.get("applicationName") == "code"
                        and product.get("urlProtocol") == "vscode"
                        and binary.is_file() and os.access(binary, os.X_OK)):
                    return binary
            except (OSError, ValueError):
                continue
    raise RuntimeError("Install the official Microsoft VS Code Linux desktop package (code).")


def private_environment(display, authority):
    env = dict(os.environ)
    for name in ("WAYLAND_DISPLAY", "WAYLAND_SOCKET", "VSCODE_IPC_HOOK_CLI",
                 "ELECTRON_RUN_AS_NODE", "SESSION_MANAGER", "DBUS_SESSION_BUS_ADDRESS"):
        env.pop(name, None)
    env.update(DISPLAY=display, XAUTHORITY=str(authority),
               ELECTRON_OZONE_PLATFORM_HINT="x11", GTK_USE_PORTAL="0")
    return env


def write_authority(path, number):
    # Xauthority FamilyWild with a per-session random cookie; the private
    # authority file is readable only by the launching user.
    def field(value):
        return struct.pack(">H", len(value)) + value
    payload = (struct.pack(">H", 65535) + field(b"") + field(str(number).encode()) +
               field(b"MIT-MAGIC-COOKIE-1") + field(secrets.token_bytes(16)))
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(payload)


async def stop_process(process):
    if process is None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        await asyncio.wait_for(process.wait(), 2)
    except asyncio.TimeoutError:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        await process.wait()


class NativeVscodeSession:
    def __init__(self):
        self.editor = self.wm = self.display = self.client = None
        self.directory = self.profile_lock = None
        self._log_tasks = []

    async def _spawn(self, component, *args, **kwargs):
        # Drain both pipes concurrently. Child diagnostics must never write
        # on the TUI graphics stream or be silently discarded.
        process = await asyncio.create_subprocess_exec(
            *args, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            start_new_session=True, **kwargs)
        for channel in ("stdout", "stderr"):
            self._log_tasks.append(asyncio.create_task(runtime_logs.capture_pipe(
                getattr(process, channel), f"{channel}:vscode-native:{component}")))
        runtime_logs.record("vscode-native", f"Started {component}")
        return process

    @classmethod
    async def start(cls, workspace, width, height, *, profile=None, initial_file=None):
        checked_size(width, height)
        workspace = Path(workspace).resolve()
        if not workspace.is_dir():
            raise RuntimeError("The native editor workspace is unavailable")
        if os.environ.get("TUI_PLATFORM_HOST_APPS_SNAPSHOT"):
            raise RuntimeError("Embedded Microsoft VS Code requires native host Kitty, not Docker")
        code = microsoft_code()
        renderer = renderer_paths()
        server, wm = renderer.server, renderer.wm
        runtime_logs.record("vscode-native", "Using " + ("user-local" if renderer.root else "host-installed") + " renderer dependencies")
        self = cls()
        try:
            profile = Path(profile) if profile else Path(
                os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share"
            ) / "tui-platform/native-vscode/profile"
            profile.mkdir(parents=True, mode=0o700, exist_ok=True)
            self.profile_lock = (profile / ".tui-platform-lock").open("a")
            try:
                fcntl.flock(self.profile_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError("This embedded VS Code profile is already active") from None
            self.directory = tempfile.TemporaryDirectory(prefix="tui-code-")
            private = Path(self.directory.name)
            authority = private / "Xauthority"
            socket_path = private / "display.sock"
            number = 100 + secrets.randbelow(9000)
            write_authority(authority, number)
            display = f":{number}"
            env = private_environment(display, authority)
            self.display = await self._spawn(
                "Xvnc", server, display, "-geometry", f"{width}x{height}", "-depth", "24",
                "-auth", str(authority), "-nolisten", "tcp", "-rfbport", "-1",
                "-rfbunixpath", str(socket_path), "-rfbunixmode", "0600",
                "-SecurityTypes", "None", "-FrameRate", "100",
                "-SendPrimary=0", "-SetPrimary=0",
                env=renderer.environment(env),
            )
            for _ in range(120):
                if self.display.returncode is not None:
                    raise RuntimeError("Private Xvnc server failed to start (no desktop fallback)")
                if socket_path.is_socket():
                    if stat.S_IMODE(socket_path.stat().st_mode) != 0o600:
                        raise RuntimeError("Private display socket permissions are unsafe")
                    try:
                        self.client = await RfbClient.connect(socket_path)
                        break
                    except ConnectionRefusedError:
                        pass
                await asyncio.sleep(.05)
            if self.client is None:
                raise RuntimeError("Private display startup timed out")
            config = private / "openbox.xml"
            config.write_text("""<?xml version="1.0"?>
<openbox_config xmlns="http://openbox.org/3.4/rc">
  <applications><application class="*" type="normal">
    <decor>no</decor><maximized>yes</maximized>
    <position force="yes"><x>0</x><y>0</y></position>
  </application></applications>
</openbox_config>""")
            self.wm = await self._spawn("Openbox", wm, "--config-file", str(config),
                                        env=renderer.environment(env))
            args = [str(code), "--ozone-platform=x11", "--new-window",
                    "--user-data-dir", str(profile), "--skip-welcome",
                    "--skip-release-notes", str(workspace)]
            if initial_file is not None:
                initial_file = Path(initial_file).resolve()
                if not initial_file.is_relative_to(workspace):
                    raise RuntimeError("Editor file must belong to the selected workspace")
                args.append(str(initial_file))
            self.editor = await self._spawn("Microsoft Code", *args, cwd=str(workspace), env=env)
            return self
        except BaseException:
            await self.close()
            raise

    async def close(self):
        if self.client:
            await self.client.close()
            self.client = None
        # The private display and window manager belong only to this session.
        for component, process in (("Microsoft Code", self.editor), ("Openbox", self.wm), ("Xvnc", self.display)):
            if process is not None:
                await stop_process(process)
                runtime_logs.record("vscode-native", f"{component} stopped (exit {process.returncode})")
        # Children can inherit pipes. Do not hang shutdown waiting on them.
        if self._log_tasks:
            _, pending = await asyncio.wait(self._log_tasks, timeout=1)
            for task in pending:
                task.cancel()
            await asyncio.gather(*self._log_tasks, return_exceptions=True)
            self._log_tasks.clear()
        self.editor = self.wm = self.display = None
        if self.directory:
            self.directory.cleanup()
            self.directory = None
        if self.profile_lock:
            self.profile_lock.close()
            self.profile_lock = None
