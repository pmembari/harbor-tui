"""Run only installed Microsoft VS Code on a private virtual X11 display."""
from __future__ import annotations

import asyncio
import fcntl
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import signal
import stat
import struct
import tempfile
import time
from urllib.parse import quote
from xml.sax.saxutils import escape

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
    # A launch from an IDE terminal must not inherit that IDE's singleton,
    # IPC, portable-mode or desktop-session routing variables.
    for name in tuple(env):
        if name.startswith(("VSCODE_", "DBUS_STARTER_")) or name in {
            "WAYLAND_DISPLAY", "WAYLAND_SOCKET", "ELECTRON_RUN_AS_NODE",
            "SESSION_MANAGER", "DBUS_SESSION_BUS_ADDRESS", "DESKTOP_STARTUP_ID",
        }:
            env.pop(name, None)
    # Match the official CLI's launch environment without allowing its
    # detached child to escape our process-group lifecycle.
    for name in ("NODE_OPTIONS", "NODE_REPL_EXTERNAL_MODULE"):
        value = env.pop(name, None)
        if value is not None:
            env["VSCODE_" + name] = value
    env.update(DISPLAY=display, XAUTHORITY=str(authority), XDG_SESSION_TYPE="x11",
               XDG_RUNTIME_DIR=str(Path(authority).parent / "runtime"),
               GDK_BACKEND="x11", ELECTRON_OZONE_PLATFORM_HINT="x11", GTK_USE_PORTAL="0",
               ELECTRON_NO_ATTACH_CONSOLE="1")
    return env


def default_profile(recovery=False):
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    return base / "tui-platform/native-vscode" / ("profile-recovery" if recovery else "profile")


def installed_version(code):
    try:
        version = json.loads((code.parent / "resources/app/package.json").read_text()).get("version")
        if isinstance(version, str) and len(version) <= 40 and all(c.isdigit() or c in ".-" for c in version):
            return version
    except (OSError, ValueError):
        pass
    return "unknown"


def software_editor_environment(env):
    # Conda and custom GL/Vulkan loaders can be incompatible with Xvnc.
    # Only the fallback Electron launch drops those overrides; the normal
    # launch and the host's shell/Kitty environment remain untouched.
    result = dict(env)
    for name in ("LD_PRELOAD", "LD_LIBRARY_PATH", "LIBGL_DRIVERS_PATH",
                 "MESA_LOADER_DRIVER_OVERRIDE", "GBM_BACKEND", "__GLX_VENDOR_LIBRARY_NAME",
                 "EGL_PLATFORM", "VK_ICD_FILENAMES", "VK_DRIVER_FILES", "GTK_PATH",
                 "GIO_EXTRA_MODULES", "GI_TYPELIB_PATH"):
        result.pop(name, None)
    result["LIBGL_ALWAYS_SOFTWARE"] = "1"
    result["ELECTRON_ENABLE_LOGGING"] = "1"
    return result


def code_lock_pid(profile):
    """Read only VS Code's small numeric lock, never arbitrary profile data."""
    path = profile / "code.lock"
    if not os.path.lexists(path):
        return None
    if path.is_symlink() or not path.is_file():
        raise RuntimeError("Embedded VS Code code.lock is not a regular file; use a recovery profile.")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        raw = stream.read(32)
    value = raw.strip()
    if not value.isdigit() or len(value) > 10 or int(value) < 1:
        raise RuntimeError("Embedded VS Code code.lock has an unrecognized owner; use a recovery profile.")
    return int(value)


def pid_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except (PermissionError, OverflowError):
        return True
    # A zombie cannot own a listening socket or a working editor.
    try:
        state = (Path("/proc") / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()[0]
        if state == "Z":
            return False
    except (OSError, IndexError):
        pass
    return True


def check_code_lock(profile, code):
    pid = code_lock_pid(profile)
    if pid is None:
        return
    if pid_alive(pid):
        # A stale PID may have been reused by a different executable. Never
        # terminate it or infer ownership from a PID alone.
        try:
            executable = (Path("/proc") / str(pid) / "exe").resolve(strict=True)
        except OSError:
            executable = None
        if executable is None or executable.name == "code" or executable == code.resolve():
            raise RuntimeError("An existing process owns VS Code's code.lock. Close the old embedded session or open a separate recovery profile.")
    # Only a dead PID (or proven unrelated executable) is stale. No settings,
    # databases, other process, or socket targets are removed.
    (profile / "code.lock").unlink()
    runtime_logs.record("vscode-native", "Removed stale VS Code code.lock")


def editor_command(code, profile, workspace, initial_file=None, *, software=False, recovery=False):
    args = [str(code), "--ozone-platform=x11", "--new-window",
            "--user-data-dir", str(profile), "--skip-welcome",
            "--skip-release-notes", "--log", "debug"]
    if software:
        args.append("--disable-gpu")
    if recovery:
        args.append("--disable-extensions")
    args.append(str(workspace))
    if initial_file is not None:
        args.append(str(initial_file))
    return args


def check_profile_owner(profile):
    """Refuse singleton forwarding; clear only provably stale local symlinks.

    Call under the profile flock. Never remove settings, sockets' targets,
    or any lock owned by a live or unverifiable process.
    """
    lock = profile / "SingletonLock"
    if not os.path.lexists(lock):
        return
    if not lock.is_symlink():
        raise RuntimeError("Embedded VS Code profile has an unrecognized lock; close the owning editor and retry.")
    host, sep, pid_text = os.readlink(lock).rpartition("-")
    if not sep or host != socket.gethostname() or not pid_text.isdecimal() or int(pid_text) < 1:
        raise RuntimeError("Embedded VS Code profile has an unverifiable owner; close the owning editor and retry.")
    pid = int(pid_text)
    if pid_alive(pid):
        raise RuntimeError("An existing process owns the embedded VS Code profile. Close the previous embedded session or open a separate recovery profile; no desktop editor was stopped.")
    for name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
        marker = profile / name
        if marker.is_symlink():
            marker.unlink()
    runtime_logs.record("vscode-native", "Removed stale singleton symlinks from the embedded profile")


class EditorExited(RuntimeError):
    def __init__(self, code, elapsed):
        self.code, self.elapsed = code, elapsed
        super().__init__(f"Microsoft VS Code exited with code {code} after {elapsed:.1f}s")


async def editor_or(awaitable, watcher):
    """Race frame/input work against process exit, including while hidden."""
    task = asyncio.ensure_future(awaitable)
    try:
        done, _ = await asyncio.wait((task, watcher), return_when=asyncio.FIRST_COMPLETED)
        if watcher in done:
            raise watcher.result()
        return task.result()
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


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
        self.editor = self.wm = self.display = self.bus = self.client = None
        self.editor_started = None
        self.directory = self.profile_lock = None
        self.profile = None
        self.claimed_profile = self.claimed_ipc = False
        self.software = self.recovery = False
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
    async def start(cls, workspace, width, height, *, profile=None, initial_file=None,
                    software=False, recovery=False):
        checked_size(width, height)
        workspace = Path(workspace).resolve()
        if not workspace.is_dir():
            raise RuntimeError("The native editor workspace is unavailable")
        if os.environ.get("TUI_PLATFORM_HOST_APPS_SNAPSHOT"):
            raise RuntimeError("Embedded Microsoft VS Code requires native host Kitty, not Docker")
        code = microsoft_code()
        if (code.parent / "data").is_dir():
            raise RuntimeError("Microsoft VS Code Portable Mode overrides isolated profiles. Use the installed standard desktop package.")
        renderer = renderer_paths()
        server, wm = renderer.server, renderer.wm
        runtime_logs.record("vscode-native", "Using " + ("user-local" if renderer.root else "host-installed") + " renderer dependencies")
        self = cls()
        try:
            profile = (Path(profile) if profile else default_profile(recovery)).resolve()
            self.profile = profile
            self.software, self.recovery = software, recovery
            runtime_logs.record("vscode-native",
                f"Microsoft VS Code {installed_version(code)} · {'software' if software else 'normal'} graphics · {'recovery' if recovery else 'persistent'} profile")
            profile.mkdir(parents=True, mode=0o700, exist_ok=True)
            self.profile_lock = (profile / ".tui-platform-lock").open("a")
            try:
                fcntl.flock(self.profile_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError("This embedded VS Code profile is already active") from None
            check_code_lock(profile, code)
            check_profile_owner(profile)
            self.directory = tempfile.TemporaryDirectory(prefix="tui-code-")
            private = Path(self.directory.name)
            authority = private / "Xauthority"
            socket_path = private / "display.sock"
            number = 100 + secrets.randbelow(9000)
            write_authority(authority, number)
            display = f":{number}"
            env = private_environment(display, authority)
            Path(env["XDG_RUNTIME_DIR"]).mkdir(mode=0o700)
            runtime_logs.record("vscode-native", "Private VS Code IPC runtime ready")
            # A local, authenticated bus prevents Chromium from attempting
            # desktop-session auto-launch or using an invalid inherited address.
            bus_socket = private / "bus.sock"
            bus_address = "unix:path=" + quote(str(bus_socket), safe="/._-")
            bus_config = private / "dbus.conf"
            bus_config.write_text(f"""<busconfig>
  <type>session</type><listen>{escape(bus_address)}</listen><auth>EXTERNAL</auth>
  <policy context="default">
    <allow send_destination="*" eavesdrop="true"/><allow receive_sender="*" eavesdrop="true"/>
    <allow own="*"/>
  </policy>
</busconfig>""")
            bus_env = renderer.environment(env) if renderer.root and Path(renderer.bus).is_relative_to(renderer.root) else env
            self.bus = await self._spawn("D-Bus", renderer.bus, "--nofork",
                                         "--config-file=" + str(bus_config), env=bus_env)
            for _ in range(100):
                if self.bus.returncode is not None:
                    raise RuntimeError("Private D-Bus session failed to start")
                if bus_socket.is_socket():
                    break
                await asyncio.sleep(.05)
            else:
                raise RuntimeError("Private D-Bus session startup timed out")
            env["DBUS_SESSION_BUS_ADDRESS"] = bus_address
            runtime_logs.record("vscode-native", "Private D-Bus session ready")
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
            menu = private / "menu.xml"
            menu.write_text('<openbox_menu xmlns="http://openbox.org/3.4/menu"><menu id="root-menu" label="Microsoft VS Code"/></openbox_menu>')
            config.write_text(f"""<?xml version="1.0"?>
<openbox_config xmlns="http://openbox.org/3.4/rc">
  <menu><file>{escape(str(menu))}</file></menu>
  <applications><application class="*" type="normal">
    <decor>no</decor><maximized>yes</maximized>
    <position force="yes"><x>0</x><y>0</y></position>
  </application></applications>
</openbox_config>""")
            self.wm = await self._spawn("Openbox", wm, "--config-file", str(config),
                                        env=renderer.environment(env))
            if initial_file is not None:
                initial_file = Path(initial_file).resolve()
                if not initial_file.is_relative_to(workspace):
                    raise RuntimeError("Editor file must belong to the selected workspace")
            args = editor_command(code, profile, workspace, initial_file, software=software, recovery=recovery)
            editor_env = software_editor_environment(env) if software else env
            self.editor = await self._spawn("Microsoft Code", *args, cwd=str(workspace), env=editor_env)
            self.editor_started = time.monotonic()
            return self
        except BaseException:
            await self.close()
            raise

    async def watch_editor_exit(self):
        # Process.returncode is updated by asyncio independently of stream
        # EOF: descendants may retain pipes, and an idle RFB read may block.
        while self.editor.returncode is None:
            if self.profile is not None and not self.claimed_profile:
                try:
                    if code_lock_pid(self.profile) == self.editor.pid:
                        self.claimed_profile = True
                        runtime_logs.record("vscode-native", "Microsoft Code acquired its private main-process lock")
                except (OSError, RuntimeError):
                    pass  # The editor may be creating or removing the lock.
            if self.directory is not None and not self.claimed_ipc:
                runtime = Path(self.directory.name) / "runtime"
                if any(path.is_socket() for path in runtime.glob("*-main.sock")):
                    self.claimed_ipc = True
                    runtime_logs.record("vscode-native", "Microsoft Code opened its private main IPC socket")
            await asyncio.sleep(.1)
        if self.profile is not None:
            runtime_logs.record("vscode-native", f"Exit diagnostics: main lock observed={self.claimed_profile}; private IPC observed={self.claimed_ipc}")
        return EditorExited(self.editor.returncode, time.monotonic() - self.editor_started)

    async def close(self):
        if self.client:
            await self.client.close()
            self.client = None
        # The private display and window manager belong only to this session.
        for component, process in (("Microsoft Code", self.editor), ("Openbox", self.wm), ("Xvnc", self.display), ("D-Bus", self.bus)):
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
        self.editor = self.wm = self.display = self.bus = None
        if self.directory:
            self.directory.cleanup()
            self.directory = None
        if self.profile_lock:
            self.profile_lock.close()
            self.profile_lock = None
