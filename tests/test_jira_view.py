"""Offline Jira transport, rendering, input and workspace-state regression tests."""
import asyncio
import os
import sys
import time
from pathlib import Path

import pytest

from tui_platform.desktop.jira_pty import PtySession


@pytest.mark.skipif(sys.platform != "linux", reason="Linux pseudo-terminal")
def test_private_pty_roundtrip_and_resize():
    async def scenario():
        output = bytearray()
        exits = []
        session = PtySession(output.extend, exits.append)
        command = [
            sys.executable, "-u", "-c",
            "import os,sys,tty; tty.setraw(0); print('ready',flush=True); "
            "data=os.read(0,1); print(data.decode(),os.isatty(0),os.get_terminal_size(0),flush=True)",
        ]
        await session.start(command, 80, 24, dict(os.environ))
        try:
            async def ready():
                while b"ready" not in output:
                    await asyncio.sleep(.005)
            await asyncio.wait_for(ready(), 5)
            session.resize(100, 30)
            assert session.send(b"z")
            await asyncio.wait_for(asyncio.shield(session.waiter), 5)
            assert b"z True os.terminal_size(columns=100, lines=30)" in output
            assert exits == [0]
            assert session.fd is None
        finally:
            await session.stop()
    asyncio.run(scenario())


def test_jira_key_encoding_and_terminal_color():
    from tui_platform.desktop.jira_view import key_bytes, color, TerminalScreen
    import pyte

    assert key_bytes("ctrl+c") == b"\x03"
    assert key_bytes("ctrl+left") == b"\x1b[1;5D"
    assert key_bytes("shift+tab") == b"\x1b[Z"
    assert key_bytes("a", "é") == "é".encode()
    assert color("brown") == "yellow"
    assert color("brightbrown") == "bright_yellow"
    screen = TerminalScreen(30, 5, lambda data: None)
    stream = pyte.ByteStream(screen)
    stream.feed(b"\x1b[2;3H\x1b[38;2;12;34;56mJira\x1b[?2004h")
    assert screen.buffer[1][2].data == "J"
    assert screen.buffer[1][2].fg == "0c2238"
    assert screen.private(2004)


def test_jira_widget_switch_preserves_running_child(monkeypatch, tmp_path):
    from textual.widgets import Button
    from tui_platform.desktop.jira_view import JiraPane, JiraTerminal
    from tui_platform.desktop.app_view import AppView
    from tui_platform.workspace import PlatformWorkspace

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    async def scenario():
        app = PlatformWorkspace()
        async with app.run_test(size=(150, 48)) as pilot:
            await pilot.pause()
            pane = app.query_one(JiraPane)
            terminal = pane.query_one(JiraTerminal)
            surface = app.query_one(AppView)
            before = surface.region
            app.switch_platform("jira")
            await pilot.pause()
            assert pane.display and pane.parent is surface
            assert surface.region == before
            assert terminal.session is None
            assert not app.query_one("#jira-install", Button).disabled
            assert app.query_one("#jira-open", Button).disabled
            assert not app.query_one("#auth-toggle", Button).disabled
            pane._show_view("issues")
            await terminal.launch([sys.executable, "-u", "-c",
                                   "import time; print('Jira test'); time.sleep(20)"], dict(os.environ))
            try:
                session = terminal.session
                assert session is not None
                app.switch_platform("aws")
                await pilot.pause()
                assert not pane.display and not terminal.active
                app.switch_platform("jira")
                await pilot.pause()
                assert terminal.session is session
                assert terminal.active and surface.region == before
                assert terminal.render_line(0).cell_length == terminal.size.width
            finally:
                await terminal.stop()
            assert terminal.session is None
    asyncio.run(scenario())


