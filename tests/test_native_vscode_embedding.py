"""Private framebuffer protocol, rendering throughput, and editor integration."""
from __future__ import annotations

import asyncio
import base64
import os
from pathlib import Path
import statistics
import struct
import tempfile
import time

from tui_platform.desktop.vscode_rfb import Framebuffer, KittyTiles, RfbClient


def test_dirty_rectangles_and_opaque_alpha():
    frame = Framebuffer(32, 24)
    frame.patch(3, 4, 2, 2, b"\x11\x22\x33\x00" * 4)
    assert frame.tile(3, 4, 2, 2) == b"\x11\x22\x33\xff" * 4
    assert frame.tile(0, 0, 1, 1) == b"\0" * 4


def test_kitty_tiles_only_upload_damaged_cells(tmp_path):
    commands = []
    def sink(command):
        commands.append(command)
        if "a=T" in command:
            name = base64.b64decode(command.split("\x1b_G", 1)[1].split(";", 1)[1].split("\x1b", 1)[0]).decode()
            path = tmp_path / name.lstrip("/")
            assert path.stat().st_mode & 0o777 == 0o600
            path.unlink()  # simulate Kitty consuming the POSIX SHM object
    tiles = KittyTiles(sink, shm_dir=tmp_path)
    frame = Framebuffer(480, 240)
    geometry = (4, 7, 48, 24, 10, 10)
    assert tiles.render(frame, [(0, 0, 480, 240)], geometry)
    assert tiles.uploads == 4
    assert all("U=1" in command and "\x1b[" not in command for command in commands)
    initial_ids = dict(tiles.ids)
    first = tiles.bytes_uploaded
    assert not tiles.render(frame, [(1, 1, 1, 1)], geometry)
    assert tiles.ids == initial_ids
    assert tiles.uploads == 5
    # Moving the AppView is ordinary Textual composition, not new pixels.
    assert not tiles.render(frame, [], (5, 9, *geometry[2:]))
    assert tiles.uploads == 5
    assert tiles.bytes_uploaded - first == 240 * 120 * 4
    tiles.clear()
    assert len([c for c in commands if "a=d,d=I" in c]) == 4
    assert not tiles.ids


def test_virtual_placeholder_rows_cover_every_cell_and_partial_tiles(tmp_path):
    from rich.cells import cell_len

    def sink(command):
        if "a=T" in command:
            name = base64.b64decode(command.split(";", 1)[1].split("\x1b", 1)[0]).decode()
            (tmp_path / name.lstrip("/")).unlink()

    tiles = KittyTiles(sink, shm_dir=tmp_path)
    frame = Framebuffer(250, 130)
    assert tiles.render(frame, [], (0, 0, 25, 13, 10, 10))
    assert len(tiles.ids) == 4
    for y in range(13):
        runs = list(tiles.placeholder_runs(y, 25))
        assert [cell_len(text) for text, _ in runs] == [24, 1]
        assert [image_id for _, image_id in runs] == [tiles.ids[(0, y // 12)], tiles.ids[(1, y // 12)]]
        assert sum(text.count("\U0010eeee") for text, _ in runs) == 25
    assert list(tiles.placeholder_runs(0, 25))[0][0][:3] == "\U0010eeee\u0305\u0305"
    assert list(tiles.placeholder_runs(12, 25))[0][0][:3] == "\U0010eeee\u0305\u0305"
    tiles.clear()
    assert list(tiles.placeholder_runs(0, 25)) == [(" " * 25, None)]


async def synthetic_benchmark(path, iterations=240):
    """Real Unix socket + raw RFB + SHM staging, with simulated GUI and Kitty."""
    width, height = 1920, 1080
    full = b"\x20\x30\x40\0" * (width * height)
    rect = b"\x80\xa0\xc0\0" * (96 * 48)
    seen_keys = []
    async def server(reader, writer):
        try:
            writer.write(b"RFB 003.008\n")
            assert await reader.readexactly(12) == b"RFB 003.008\n"
            writer.write(b"\x01\x01")
            assert await reader.readexactly(1) == b"\x01"
            writer.write(b"\0" * 4)
            assert await reader.readexactly(1) == b"\0"
            writer.write(struct.pack(">HH", width, height) + bytes(16) +
                         struct.pack(">I", 4) + b"test")
            assert (await reader.readexactly(20))[0] == 0
            assert (await reader.readexactly(20))[0] == 2
            assert (await reader.readexactly(10))[0] == 3
            writer.write(struct.pack(">BBHHHHHi", 0, 0, 1, 0, 0, width, height, 0) + full)
            await writer.drain()
            for _ in range(iterations):
                down = await reader.readexactly(8)
                up = await reader.readexactly(8)
                seen_keys.append((down[1], up[1]))
                assert (await reader.readexactly(10))[0] == 3
                writer.write(struct.pack(">BBHHHHHi", 0, 0, 1, 0, 0, 96, 48, 0) + rect)
                await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    socket_path = path / "rfb.sock"
    listener = await asyncio.start_unix_server(server, path=socket_path)
    client = await RfbClient.connect(socket_path)
    def consume(command):
        if "a=T" in command:
            name = base64.b64decode(command.split("\x1b_G", 1)[1].split(";", 1)[1].split("\x1b", 1)[0]).decode()
            (path / name.lstrip("/")).unlink()
    tiles = KittyTiles(consume, shm_dir=path)
    geometry = (0, 0, 192, 54, 10, 20)
    try:
        client.request(False)
        tiles.render(client.frame, await client.update(), geometry)
        started = time.perf_counter()
        latency = []
        initial_bytes = tiles.bytes_uploaded
        for _ in range(iterations):
            sent = time.perf_counter()
            client.chord([ord("a")])
            client.request(True)
            dirty = await client.update()
            tiles.render(client.frame, dirty, geometry)
            latency.append((time.perf_counter() - sent) * 1000)
        elapsed = time.perf_counter() - started
        return {"updates": iterations, "updates_per_second": round(iterations / elapsed, 1),
                "median_pipeline_ms": round(statistics.median(latency), 3),
                "p95_pipeline_ms": round(sorted(latency)[int(.95 * (len(latency) - 1))], 3),
                "dirty_upload_mib": round((tiles.bytes_uploaded - initial_bytes) / 2**20, 2),
                "native_keys": len(seen_keys), "all_key_pairs_valid": all(pair == (1, 0) for pair in seen_keys)}
    finally:
        tiles.close()
        await client.close()
        listener.close()
        await listener.wait_closed()


def test_incremental_socket_and_shm_benchmark(tmp_path):
    result = asyncio.run(synthetic_benchmark(tmp_path))
    print("SYNTHETIC TRANSPORT BENCHMARK:", result)
    assert result["native_keys"] == result["updates"]
    assert result["all_key_pairs_valid"]
    assert result["dirty_upload_mib"] < 100
    # Performance is reported, not asserted against arbitrary CI hardware.


def test_microsoft_desktop_entry_is_the_only_intercepted_application():
    from tui_platform.desktop.vscode_session import is_microsoft_vscode
    assert is_microsoft_vscode({"id": "code.desktop", "name": "Visual Studio Code"})
    assert not is_microsoft_vscode({"id": "__vscode_tui__", "name": "VS Code TUI"})
    assert not is_microsoft_vscode({"id": "codium.desktop", "name": "VSCodium"})
    assert is_microsoft_vscode({"id": "custom-launcher.desktop", "name": "Visual Studio Code"})
    assert is_microsoft_vscode({"id": "renamed.desktop", "name": "  VISUAL  STUDIO CODE "})
    assert is_microsoft_vscode({"id": "code_code.desktop", "name": "Code"})
    assert not is_microsoft_vscode({"id": "other.desktop", "name": "Code"})
    assert not is_microsoft_vscode({"id": "code.desktop", "name": "Code - OSS"})
    assert not is_microsoft_vscode({"id": "croft.desktop", "name": "Croft"})
    assert not is_microsoft_vscode({"id": "other.desktop", "name": "Calculator"})


def test_generic_desktop_launcher_cannot_detach_microsoft_vscode():
    from unittest.mock import patch
    import pytest
    from tui_platform.desktop import host_apps

    entry = {"id": "custom-code.desktop", "name": "Visual Studio Code",
             "desktop_file": "/example/custom-code.desktop"}
    with patch.object(host_apps, "discover_applications", return_value=[entry]), \
            patch.object(host_apps.subprocess, "run") as process:
        with pytest.raises(RuntimeError, match="detached launch is disabled"):
            host_apps.launch_host_application(entry)
        # A stale catalogue name must not bypass the check of current metadata.
        with pytest.raises(RuntimeError, match="detached launch is disabled"):
            host_apps.launch_host_application({**entry, "name": "Old catalogue name"})
        process.assert_not_called()


def test_kitty_geometry_ignores_textual_redirected_stdout(monkeypatch):
    import fcntl
    import pty
    import sys
    import termios
    from tui_platform.desktop import vscode_view

    master, slave = pty.openpty()
    try:
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 100, 1000, 800))
        class Redirected:
            def fileno(self):
                raise ValueError("Textual stream has no terminal descriptor")
        with monkeypatch.context() as patch:
            patch.setenv("KITTY_WINDOW_ID", "1")
            patch.setattr(sys, "stdout", Redirected())
            patch.setattr(vscode_view.os, "open", lambda *args: os.dup(slave))
            assert vscode_view.kitty_cell_size() == (10, 20)
    finally:
        os.close(master)
        os.close(slave)


def test_renderer_exception_reason_and_stack_are_logged():
    from unittest.mock import patch, AsyncMock
    from tui_platform.workspace import PlatformWorkspace
    from tui_platform.desktop.vscode_view import NativeVscodePane, NativeVscodeSurface
    from tui_platform.shared import runtime_logs

    async def scenario():
        runtime_logs.clear()
        app = PlatformWorkspace()
        async with app.run_test(size=(120, 40)) as pilot:
            app.switch_platform("code")
            pane = app.query_one(NativeVscodePane)
            with patch.object(NativeVscodeSurface, "set_active"):
                pane.open()
                await pilot.pause()
            surface = pane.query_one(NativeVscodeSurface)
            with patch.object(surface, "geometry", return_value=(0, 0, 100, 20, 10, 20)), \
                    patch("tui_platform.desktop.vscode_view.NativeVscodeSession.start",
                          new=AsyncMock(side_effect=ValueError("bad geometry password=secretfixture"))):
                await surface.run_editor()
            logs = runtime_logs.format_logs(runtime_logs.snapshot(source="Microsoft VS Code"))
            assert "ValueError: bad geometry" in logs
            assert "starting the private Microsoft VS Code session" in logs
            assert "vscode_view.py:" in logs
            assert "secretfixture" not in logs
            assert "password=[REDACTED]" in logs
        runtime_logs.clear()
    asyncio.run(scenario())


def test_key_chords_are_native_x11_keysyms():
    from tui_platform.desktop.vscode_view import keysyms
    assert keysyms("ctrl+shift+p") == [0xffe3, 0xffe1, ord("p")]
    assert keysyms("ctrl+s") == [0xffe3, ord("s")]
    assert keysyms("left") == [0xff51]
    assert keysyms("é", "é") == [ord("é")]
    assert keysyms("λ", "λ") == [0x01000000 | ord("λ")]


def test_catalog_intercepts_only_microsoft_vscode_and_preserves_session():
    from unittest.mock import patch
    from tui_platform.workspace import PlatformWorkspace
    from tui_platform.desktop.host_apps_widget import AppIconTile, HostAppsCatalog
    from tui_platform.desktop.vscode_view import NativeVscodePane, NativeVscodeSurface

    async def scenario():
        app = PlatformWorkspace()
        async with app.run_test(size=(120, 40)) as pilot:
            app.switch_platform("code")
            catalog = app.query_one(HostAppsCatalog)
            native = app.query_one(NativeVscodePane)
            instance = native.query_one(NativeVscodeSurface)
            assert not native.display
            # No actual desktop is launched by this headless routing test.
            with patch.object(NativeVscodeSurface, "set_active") as active, \
                    patch("tui_platform.desktop.host_apps_widget.launch_host_application") as launch:
                entry = {"id": "custom-code.desktop", "name": "Visual Studio Code"}
                catalog.items = [entry]
                # Exercise the actual tile activation, not just the classifier.
                with patch.object(app, "open_microsoft_vscode", wraps=app.open_microsoft_vscode) as open_editor:
                    AppIconTile(catalog, entry)._activate()
                    open_editor.assert_called_once_with()
                await pilot.pause()
                assert native.display
                assert not app.query_one("#apps-split").display
                active.assert_called_with(True)
                app.switch_platform("stac")
                active.assert_called_with(False)
                app.switch_platform("code")
                assert native.query_one(NativeVscodeSurface) is instance
                active.assert_called_with(True)
                native.action_back()
                assert app.query_one("#apps-split").display
                assert not native.display
                # Both the Open selected button and any stale worker use
                # the same embedded route, without a desktop process.
                catalog.items = [entry]
                catalog.selected_id = entry["id"]
                catalog.launch_selected()
                assert native.display
                native.action_back()
                await catalog._launch_host_app(entry)
                assert native.display
                assert not app.query_one("#apps-split").display
                launch.assert_not_called()
    asyncio.run(scenario())


def test_live_microsoft_vscode_input_and_file_save(tmp_path, monkeypatch):
    """Opt-in: actual Microsoft Linux package, Xvnc and Openbox, no Kitty/GPU claim."""
    import pytest
    if os.environ.get("TUI_NATIVE_VSCODE_LIVE") != "1":
        pytest.skip("requires installed Microsoft VS Code and private Xvnc display")
    import json
    from tui_platform.desktop.vscode_session import (NativeVscodeSession, microsoft_code,
        lock_owner_state, process_birth, remember_owner, stop_old_embedded_editor)
    from tui_platform.desktop.vscode_view import KEYS, MODIFIERS
    from tui_platform.shared import runtime_logs
    # Reproduce an invalid parent bus and IDE's inherited CLI routing data.
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "invalid:parent")
    monkeypatch.setenv("VSCODE_IPC_HOOK_CLI", "/nonexistent-parent-code.sock")
    host_runtime = tmp_path / "host-runtime"
    host_runtime.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(host_runtime))
    runtime_logs.clear()

    async def scenario():
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        target = workspace / "sample.txt"
        target.write_text("start\n")
        profile = tmp_path / "profile"
        settings = profile / "User"
        settings.mkdir(parents=True)
        (settings / "settings.json").write_text(json.dumps({
            "security.workspace.trust.enabled": False,  # disposable trusted fixture only
            "workbench.startupEditor": "none", "window.newWindowDimensions": "maximized",
            "update.mode": "none", "telemetry.telemetryLevel": "off",
        }))
        started = time.perf_counter()
        session = await NativeVscodeSession.start(workspace, 1280, 720,
                                                 profile=profile, initial_file=target)
        client = session.client
        async def pump():
            client.request(False)
            while True:
                await client.update()
                client.request(True)
        task = asyncio.create_task(pump())
        try:
            await asyncio.sleep(10)
            assert client.frames > 0 and session.editor.returncode is None
            assert session.bus.returncode is None
            assert (Path(session.directory.name) / "bus.sock").is_socket()
            private_runtime = Path(session.directory.name) / "runtime"
            assert private_runtime.stat().st_mode & 0o777 == 0o700
            assert any(item.is_socket() for item in private_runtime.glob("*-main.sock"))
            assert (profile / "code.lock").read_text().strip() == str(session.editor.pid)
            assert lock_owner_state(session.editor.pid, profile, microsoft_code()) == "embedded"
            # Legacy releases had no owner marker: confirm real socket peer
            # credentials identify the same Code process even with hidden argv.
            (profile / ".tui-platform-owner.json").unlink()
            assert lock_owner_state(session.editor.pid, profile, microsoft_code()) == "embedded"
            remember_owner(profile, microsoft_code(), session.editor.pid)
            # A second AppView cannot stop a live editor whose TUI owns the flock.
            with pytest.raises(RuntimeError, match="Another TUI session"):
                await stop_old_embedded_editor(profile, session.editor.pid)
            assert session.editor.returncode is None
            assert not list(host_runtime.glob("*-main.sock"))
            # Exercise the actual private socket and EXTERNAL authentication.
            # Electron can zero /proc/PID/environ, so do not read its memory.
            reader, writer = await asyncio.open_unix_connection(
                str(Path(session.directory.name) / "bus.sock"))
            try:
                identity = str(os.getuid()).encode().hex().encode()
                writer.write(b"\0AUTH EXTERNAL " + identity + b"\r\n")
                await writer.drain()
                assert (await asyncio.wait_for(reader.readline(), 2)).startswith(b"OK ")
            finally:
                writer.close()
                await writer.wait_closed()
            assert not any("Could not parse server address" in entry["message"]
                           for entry in runtime_logs.snapshot(source="Microsoft VS Code"))
            # Select the known fixture by the editor's real Quick Open action.
            client.chord([MODIFIERS["ctrl"], ord("p")])
            await asyncio.sleep(.6)
            for char in "sample.txt":
                client.chord([ord(char)])
                await asyncio.sleep(.025)
            await asyncio.sleep(.5)
            client.chord([KEYS["enter"]])
            await asyncio.sleep(.7)
            client.chord([MODIFIERS["ctrl"], KEYS["end"]])
            client.chord([KEYS["enter"]])
            client.input_latencies_ms.clear()
            for char in "native-editor-save":
                client.chord([ord(char)])
                await asyncio.sleep(.05)
            client.chord([MODIFIERS["ctrl"], ord("s")])
            for _ in range(50):
                if "native-editor-save" in target.read_text():
                    break
                await asyncio.sleep(.1)
            assert "native-editor-save" in target.read_text(), "real native editor did not save fixture"
            # Measure real bulk UTF-8 paste-to-file and native copy round trip.
            from tui_platform.desktop.vscode_rfb import CLIP_UTF8, CLIP_PROVIDE
            assert client.clip_flags & CLIP_UTF8 and client.clip_flags & CLIP_PROVIDE
            payload = "clipboard café 日本語 🌍"
            paste_started = time.perf_counter()
            client.chord([KEYS["enter"]])
            client.paste(payload)
            client.chord([MODIFIERS["ctrl"], ord("v")])
            client.chord([MODIFIERS["ctrl"], ord("s")])
            for _ in range(50):
                if payload in target.read_text():
                    break
                await asyncio.sleep(.1)
            assert payload in target.read_text()
            print("LIVE clipboard paste-to-file ms:", round((time.perf_counter()-paste_started)*1000, 1))
            copied = []
            client.clipboard = copied.append
            client.chord([MODIFIERS["ctrl"], ord("a")])
            copy_started = time.perf_counter()
            client.chord([MODIFIERS["ctrl"], ord("c")])
            for _ in range(100):
                if any(payload in value for value in copied):
                    break
                await asyncio.sleep(.025)
            assert any(payload in value for value in copied)
            print("LIVE native clipboard copy ms:", round((time.perf_counter()-copy_started)*1000, 1))
            samples = list(client.input_latencies_ms)
            assert samples
            print("LIVE MICROSOFT VS CODE:", {"duration_s": round(time.perf_counter()-started, 2),
                  "changed_frames": client.frames, "input_damage_samples": len(samples),
                  "median_input_to_damage_ms": round(statistics.median(samples), 3),
                  "p95_input_to_damage_ms": round(sorted(samples)[int(.95*(len(samples)-1))], 3)})
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await session.close()
        # A persistent profile must reopen rather than hand off to another
        # window or exit immediately when the previous embedded session ends.
        restarted = await NativeVscodeSession.start(workspace, 1280, 720, profile=profile, software=True)
        try:
            await asyncio.sleep(5)
            assert restarted.editor.returncode is None
            assert restarted.bus.returncode is None
            assert any(item.is_socket() for item in (Path(restarted.directory.name) / "runtime").glob("*-main.sock"))
            assert (settings / "settings.json").is_file()
            assert "native-editor-save" in target.read_text()
            # Simulate the old TUI disappearing while its actual Microsoft
            # editor continues running. Recovery must stop only this PID.
            pid = restarted.editor.pid
            restarted.profile_lock.close()
            restarted.profile_lock = None
            await stop_old_embedded_editor(profile, pid, process_birth(pid).start_ticks)
            assert not (profile / "code.lock").exists()
            assert "native-editor-save" in target.read_text()
        finally:
            await restarted.close()
        reopened = await NativeVscodeSession.start(workspace, 1280, 720, profile=profile)
        try:
            await asyncio.sleep(5)
            assert reopened.editor.returncode is None
            assert "native-editor-save" in target.read_text()
            assert (settings / "settings.json").is_file()
        finally:
            await reopened.close()
    asyncio.run(scenario())


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as path:
        print(asyncio.run(synthetic_benchmark(Path(path))))


def test_private_environment_does_not_inherit_desktop_or_editor_routing(monkeypatch, tmp_path):
    from tui_platform.desktop.vscode_session import private_environment
    for name in ("VSCODE_IPC_HOOK_CLI", "VSCODE_PORTABLE", "VSCODE_CLI",
                 "DBUS_SESSION_BUS_ADDRESS", "DBUS_STARTER_ADDRESS",
                 "WAYLAND_DISPLAY", "ELECTRON_RUN_AS_NODE"):
        monkeypatch.setenv(name, "parent-value")
    env = private_environment(":987", tmp_path / "Xauthority")
    assert "parent-value" not in env.values()
    assert env["DISPLAY"] == ":987"
    assert env["XDG_SESSION_TYPE"] == "x11"
    assert env["XDG_RUNTIME_DIR"] == str(tmp_path / "runtime")
    assert env["ELECTRON_NO_ATTACH_CONSOLE"] == "1"
    assert os.environ["VSCODE_PORTABLE"] == "parent-value"


def test_profile_owner_preserves_live_lock_and_clears_only_stale_symlinks(tmp_path, monkeypatch):
    import socket
    import pytest
    from tui_platform.desktop import vscode_session
    lock = tmp_path / "SingletonLock"
    lock.symlink_to(f"{socket.gethostname()}-{os.getpid()}")
    target = tmp_path / "settings.json"
    target.write_text("preserve")
    cookie = tmp_path / "SingletonCookie"
    cookie.symlink_to(target)
    with pytest.raises(RuntimeError, match="existing process"):
        vscode_session.check_profile_owner(tmp_path)
    assert lock.is_symlink() and cookie.is_symlink()
    def dead(*args):
        raise ProcessLookupError()
    monkeypatch.setattr(vscode_session.os, "kill", dead)
    vscode_session.check_profile_owner(tmp_path)
    assert not lock.is_symlink() and not cookie.is_symlink()
    assert target.read_text() == "preserve"
    lock.symlink_to("another-host-123")
    with pytest.raises(RuntimeError, match="unverifiable"):
        vscode_session.check_profile_owner(tmp_path)
    assert lock.is_symlink()


def test_editor_exit_detected_without_frame_or_wake():
    from types import SimpleNamespace
    import pytest
    from tui_platform.desktop.vscode_session import NativeVscodeSession, EditorExited, editor_or

    async def scenario():
        session = NativeVscodeSession()
        session.editor = SimpleNamespace(returncode=None)
        session.editor_started = time.monotonic()
        watcher = asyncio.create_task(session.watch_editor_exit())
        try:
            assert await editor_or(asyncio.sleep(0, result="frame"), watcher) == "frame"
            session.editor.returncode = 0
            with pytest.raises(EditorExited) as result:
                await asyncio.wait_for(editor_or(asyncio.Event().wait(), watcher), 1)
            assert result.value.code == 0
            assert result.value.elapsed < 1
        finally:
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)
    asyncio.run(scenario())


def test_code_own_lock_is_checked_without_killing_processes(tmp_path, monkeypatch):
    from pathlib import Path
    from tui_platform.desktop import vscode_session
    import pytest
    lock = tmp_path / "code.lock"
    lock.write_text(str(os.getpid()))
    current = Path("/proc/self/exe").resolve()
    with pytest.raises(RuntimeError, match="existing process"):
        vscode_session.check_code_lock(tmp_path, current)
    assert lock.is_file()
    monkeypatch.setattr(vscode_session, "pid_alive", lambda pid: False)
    vscode_session.check_code_lock(tmp_path, current)
    assert not lock.exists()
    lock.write_text("invalid")
    with pytest.raises(RuntimeError, match="unrecognized owner"):
        vscode_session.check_code_lock(tmp_path, current)
    assert lock.read_text() == "invalid"


def test_recovery_and_software_flags_are_session_only(tmp_path, monkeypatch):
    from tui_platform.desktop import vscode_session as session
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    persistent = session.default_profile()
    recovery = session.default_profile(True)
    assert recovery != persistent
    normal = session.editor_command(Path("/usr/share/code/code"), persistent, tmp_path)
    safe = session.editor_command(Path("/usr/share/code/code"), persistent, tmp_path, software=True)
    rescue = session.editor_command(Path("/usr/share/code/code"), recovery, tmp_path, software=True, recovery=True)
    assert "--disable-gpu" not in normal
    assert "--disable-gpu" in safe and "--disable-extensions" not in safe
    assert str(persistent) in safe and str(recovery) in rescue
    assert "--disable-extensions" in rescue
    env = {"LD_LIBRARY_PATH": "/conda/lib", "PATH": "/conda/bin:/usr/bin", "DISPLAY": ":1"}
    result = session.software_editor_environment(env)
    assert "LD_LIBRARY_PATH" not in result and result["LIBGL_ALWAYS_SOFTWARE"] == "1"
    assert result["PATH"] == env["PATH"] and env["LD_LIBRARY_PATH"] == "/conda/lib"


def test_early_exit_retries_same_profile_once_with_software_graphics():
    from unittest.mock import patch, AsyncMock
    from types import SimpleNamespace
    from tui_platform.workspace import PlatformWorkspace
    from tui_platform.desktop.vscode_view import NativeVscodeSurface
    from tui_platform.desktop.vscode_session import EditorExited

    async def scenario():
        app = PlatformWorkspace()
        async with app.run_test(size=(150, 45)) as pilot:
            surface = app.query_one(NativeVscodeSurface)
            first = SimpleNamespace(client=SimpleNamespace(
                request=lambda *_: None, update=AsyncMock(side_effect=asyncio.TimeoutError)),
                watch_editor_exit=AsyncMock(return_value=EditorExited(0, 1.4)),
                close=AsyncMock(), software=False, recovery=False)
            with patch.object(surface, "geometry", return_value=(0, 0, 100, 25, 10, 20)), \
                    patch("tui_platform.desktop.vscode_view.NativeVscodeSession.start",
                          new=AsyncMock(side_effect=[first, RuntimeError("second failure")])) as start:
                app.open_microsoft_vscode()
                for _ in range(50):
                    await pilot.pause(.05)
                    if surface._worker is None and start.await_count:
                        break
                assert start.await_count == 2
                assert start.await_args_list[0].kwargs == {"software": False, "recovery": False}
                assert start.await_args_list[1].kwargs == {"software": True, "recovery": False}
                first.close.assert_awaited_once()
                assert app.query_one("#native-vscode-recovery").display
                assert app.query_one("#native-vscode-retry").display
    asyncio.run(scenario())


def test_lock_pid_reused_by_other_code_profile_never_stops_other_editor(tmp_path, monkeypatch):
    from tui_platform.desktop import vscode_session as session
    from unittest.mock import patch
    code = Path("/usr/share/code/code")
    profile = tmp_path / "embedded"
    profile.mkdir()
    lock = profile / "code.lock"
    lock.write_text("12345")
    identity = session.ProcessIdentity(code, (str(code), "--user-data-dir",
                                               str(tmp_path / "desktop")), True, True)
    monkeypatch.setattr(session, "pid_alive", lambda pid: True)
    monkeypatch.setattr(session, "process_identity", lambda pid: identity)
    with patch.object(session.signal, "pidfd_send_signal") as send:
        session.check_code_lock(profile, code)
        send.assert_not_called()
    assert not lock.exists()


def test_unknown_owner_cannot_be_stopped_even_with_confirmation(tmp_path, monkeypatch):
    import pytest
    from tui_platform.desktop import vscode_session as session
    from unittest.mock import patch
    code = Path("/usr/share/code/code")
    lock = tmp_path / "code.lock"
    lock.write_text("12345")
    monkeypatch.setattr(session, "microsoft_code", lambda: code)
    monkeypatch.setattr(session, "pid_alive", lambda pid: True)
    monkeypatch.setattr(session, "process_identity", lambda pid: None)
    with pytest.raises(session.ProfileBusy) as exc:
        session.check_code_lock(tmp_path, code)
    assert not exc.value.can_stop
    with patch.object(session.signal, "pidfd_send_signal") as send:
        with pytest.raises(RuntimeError, match="cannot be verified"):
            asyncio.run(session.stop_old_embedded_editor(tmp_path, 12345))
        send.assert_not_called()
    assert lock.read_text() == "12345"


def test_recover_old_editor_requires_second_click_and_reopens_same_profile(tmp_path):
    from unittest.mock import patch, AsyncMock
    from tui_platform.workspace import PlatformWorkspace
    from tui_platform.desktop.vscode_session import ProfileBusy
    from tui_platform.desktop.vscode_view import NativeVscodeSurface

    async def scenario():
        app = PlatformWorkspace()
        async with app.run_test(size=(150, 45)) as pilot:
            surface = app.query_one(NativeVscodeSurface)
            conflict = ProfileBusy(tmp_path, 12345, "embedded", start_ticks=98765)
            with (
                patch.object(surface, "geometry", return_value=(0, 0, 100, 25, 10, 20)),
                patch("tui_platform.desktop.vscode_view.NativeVscodeSession.start",
                      new=AsyncMock(side_effect=[conflict, RuntimeError("reopened")])) as start,
                patch("tui_platform.desktop.vscode_view.stop_old_embedded_editor",
                      new=AsyncMock()) as stop,
            ):
                app.open_microsoft_vscode()
                for _ in range(50):
                    await pilot.pause(.05)
                    if surface._worker is None and start.await_count:
                        break
                button = app.query_one("#native-vscode-stop-old")
                assert button.display
                await pilot.click("#native-vscode-stop-old")
                await pilot.pause()
                assert str(button.label) == "Confirm stop"
                stop.assert_not_awaited()
                await pilot.click("#native-vscode-stop-old")
                for _ in range(50):
                    await pilot.pause(.05)
                    if start.await_count >= 2 and surface._worker is None:
                        break
                stop.assert_awaited_once_with(tmp_path, 12345, 98765)
                assert start.await_count == 2
                assert start.await_args_list[1].kwargs == {"software": False, "recovery": False}
    asyncio.run(scenario())


def test_confirmation_rejects_recycled_pid_even_if_profile_matches(tmp_path, monkeypatch):
    import pytest
    from unittest.mock import patch
    from tui_platform.desktop import vscode_session as session
    code = Path("/usr/share/code/code")
    (tmp_path / "code.lock").write_text("12345")
    args = tuple(session.editor_command(code, tmp_path, tmp_path))
    identity = session.ProcessIdentity(code, args, True, True, start_ticks=999)
    monkeypatch.setattr(session, "microsoft_code", lambda: code)
    monkeypatch.setattr(session, "pid_alive", lambda pid: True)
    monkeypatch.setattr(session, "process_identity", lambda pid: identity)
    with patch.object(session.os, "pidfd_open") as open_fd, patch.object(session.signal, "pidfd_send_signal") as send:
        with pytest.raises(RuntimeError, match="owner changed or cannot be verified"):
            asyncio.run(session.stop_old_embedded_editor(tmp_path, 12345, 998))
        open_fd.assert_not_called()
        send.assert_not_called()
    assert (tmp_path / "code.lock").read_text() == "12345"


def test_ownership_marker_verifies_hidden_electron_argv(tmp_path, monkeypatch):
    from tui_platform.desktop import vscode_session as session
    code = Path("/usr/share/code/code")
    birth = session.ProcessBirth(123456, True, True, "code")
    monkeypatch.setattr(session, "process_birth", lambda pid: birth)
    monkeypatch.setattr(session, "pid_alive", lambda pid: True)
    monkeypatch.setattr(session, "process_identity", lambda pid: None)
    monkeypatch.setattr(session, "boot_identity", lambda: "test-boot")
    session.remember_owner(tmp_path, code, 12345)
    assert session.lock_owner_state(12345, tmp_path, code) == "embedded"
    monkeypatch.setattr(session, "process_birth", lambda pid: session.ProcessBirth(123457, True, True, "code"))
    assert session.lock_owner_state(12345, tmp_path, code) == "unknown"


def test_reopen_preserves_selected_recovery_until_explicit_normal_profile(tmp_path):
    from unittest.mock import patch, AsyncMock
    from types import SimpleNamespace
    from tui_platform.workspace import PlatformWorkspace
    from tui_platform.desktop.vscode_session import ProfileBusy, EditorExited
    from tui_platform.desktop.vscode_view import NativeVscodeSurface

    async def scenario():
        app = PlatformWorkspace()
        async with app.run_test(size=(160, 50)) as pilot:
            surface = app.query_one(NativeVscodeSurface)
            conflict = ProfileBusy(tmp_path, 12345, "unknown")

            def closed_recovery():
                return SimpleNamespace(
                    client=SimpleNamespace(request=lambda *_: None,
                                           update=AsyncMock(side_effect=asyncio.TimeoutError)),
                    watch_editor_exit=AsyncMock(return_value=EditorExited(0, 1175.3)),
                    close=AsyncMock(), software=True, recovery=True,
                )

            async def settled(start, count):
                for _ in range(50):
                    await pilot.pause(.05)
                    if start.await_count >= count and surface._worker is None:
                        return
                assert False, "native editor did not settle"

            with (
                patch.object(surface, "geometry", return_value=(0, 0, 100, 25, 10, 20)),
                patch("tui_platform.desktop.vscode_view.NativeVscodeSession.start",
                      new=AsyncMock(side_effect=[conflict, closed_recovery(),
                                                closed_recovery(), conflict])) as start,
            ):
                app.open_microsoft_vscode()
                await settled(start, 1)
                await pilot.click("#native-vscode-recovery")
                await settled(start, 2)
                retry = app.query_one("#native-vscode-retry")
                alternate = app.query_one("#native-vscode-recovery")
                assert str(retry.label) == "Reopen recovery"
                assert str(alternate.label) == "Try normal profile"
                assert retry.display and alternate.display
                await pilot.click("#native-vscode-retry")
                await settled(start, 3)
                assert start.await_args_list[1].kwargs == {"software": True, "recovery": True}
                assert start.await_args_list[2].kwargs == {"software": True, "recovery": True}
                await pilot.click("#native-vscode-recovery")
                await settled(start, 4)
                assert start.await_args_list[3].kwargs == {"software": False, "recovery": False}
                assert not app.query_one("#native-vscode-stop-old").display

    asyncio.run(scenario())
