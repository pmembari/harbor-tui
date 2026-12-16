"""Clipboard shortcuts, nonblocking host reads and native UTF-8 transfer."""
import asyncio
import struct
import time
from types import SimpleNamespace
from unittest.mock import patch

from tui_platform.shared import clipboard
from tui_platform.desktop.vscode_rfb import (
    RfbClient, CLIP_UTF8, CLIP_CAPS, CLIP_ACTIONS, CLIP_NOTIFY, CLIP_PROVIDE,
)


def test_clipboard_copy_does_not_spawn_or_write_report():
    copied = []
    app = SimpleNamespace(copy_to_clipboard=copied.append)
    payload = "café 日本語 🌍\n" * 1000
    with patch("subprocess.run", side_effect=AssertionError("copy must not spawn")):
        started = time.perf_counter()
        assert clipboard.copy_text(app, payload) == "terminal-unverified"
        elapsed = (time.perf_counter() - started) * 1000
    assert copied == [payload]
    print("Clipboard dispatch ms (no display confirmation):", round(elapsed, 3))


def test_host_read_preferred_and_nonblocking():
    async def scenario():
        def read():
            time.sleep(.15)
            return "external 日本語"
        app = SimpleNamespace(clipboard="session")
        with patch.object(clipboard, "read_host_clipboard", side_effect=read):
            worker = asyncio.create_task(clipboard.paste_text(app))
            await asyncio.sleep(.02)
            assert not worker.done()
            assert await worker == "external 日本語"
        with patch.object(clipboard, "read_host_clipboard", return_value=None):
            assert await clipboard.paste_text(app) == "session"
        with patch.object(clipboard, "read_host_clipboard", return_value=""):
            assert await clipboard.paste_text(app) == ""
    asyncio.run(scenario())


def test_workspace_keyboard_shortcuts_cross_platform_and_protect_credentials():
    from textual.widgets import Input, Select
    from tui_platform.workspace import PlatformWorkspace
    async def scenario():
        app = PlatformWorkspace()
        async with app.run_test(size=(160, 50)) as pilot:
            field = app.query_one("#open-bucket-name", Input)
            field.value = "abc café"
            field.focus()
            await pilot.pause()  # Textual selects all on its queued Focus event.
            assert app.focused is field
            field.selection = type(field.selection)(4, len(field.value))
            assert field.selected_text == "café"
            await pilot.press("ctrl+c")
            assert app.clipboard == "café"
            app.switch_platform("stac")
            await pilot.pause()
            target = app.query_one("#stac-url", Input)
            target.value = ""
            target.focus()
            await pilot.pause()
            assert app.focused is target
            with patch.object(clipboard, "read_host_clipboard", return_value=None):
                await pilot.press("ctrl+v")
                await pilot.pause(0.2)
            assert target.value == "café"
            app.switch_platform("aws")
            app.query_one("#auth-panel").display = True
            app.query_one("#auth-source", Select).value = "manual"
            await pilot.pause()
            secret = app.query_one("#auth-secret", Input)
            secret.value = "do-not-export"
            secret.focus()
            await pilot.pause()
            assert app.focused is secret
            secret.selection = type(secret.selection)(0, len(secret.value))
            await pilot.press("ctrl+c")
            assert app.clipboard == "café"
    asyncio.run(scenario())


def test_extended_clipboard_roundtrip_utf8_in_one_payload():
    class Writer:
        def __init__(self):
            self.messages = []
        def write(self, data):
            self.messages.append(data)
    writer = Writer()
    client = RfbClient(None, writer)
    client._extended_clipboard(struct.pack(">II", CLIP_ACTIONS | CLIP_UTF8, 0))
    assert struct.unpack_from(">I", writer.messages[0], 8)[0] == CLIP_ACTIONS | CLIP_UTF8
    writer.messages.clear()
    payload = "hello café 日本語 🌍\n" * 100
    client.paste(payload)
    assert len(writer.messages) == 2  # Notify and Provide, irrespective of length.
    assert struct.unpack_from(">I", writer.messages[0], 8)[0] == CLIP_NOTIFY | CLIP_UTF8
    assert struct.unpack_from(">I", writer.messages[1], 8)[0] == CLIP_PROVIDE | CLIP_UTF8
    assert struct.unpack_from(">i", writer.messages[1], 4)[0] == -(len(writer.messages[1])-8)
    copied = []
    client.clipboard = copied.append
    client._extended_clipboard(writer.messages[1][8:])
    assert copied == [payload]
