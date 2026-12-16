"""Host the real JiraTUI in a bounded Textual widget, not a graphics stream."""
from __future__ import annotations

import asyncio
import base64
import os
import re
import shutil
import signal
import sys
from functools import lru_cache

import pyte
from rich.segment import Segment
from rich.style import Style
from textual import events
from textual.containers import Horizontal, Vertical
from textual.strip import Strip
from textual.widget import Widget
from textual.widgets import Button, Static

from ..chromium_controls import ChromiumControlStrip
from .jira_pty import JIRATUI_VERSION, PtySession, config_path, data_root, executable
from .jira_auth import JiraCredentials, SessionConfig
from .jira_board_view import JiraBoard

KEYS = {
    "enter": "\r", "tab": "\t", "shift+tab": "\x1b[Z", "escape": "\x1b",
    "backspace": "\x7f", "delete": "\x1b[3~", "insert": "\x1b[2~",
    "up": "\x1b[A", "down": "\x1b[B", "right": "\x1b[C", "left": "\x1b[D",
    "home": "\x1b[H", "end": "\x1b[F", "pageup": "\x1b[5~", "pagedown": "\x1b[6~",
    **{f"f{i}": "\x1bO" + chr(79+i) for i in range(1, 5)},
    **{f"f{i}": f"\x1b[{n}~" for i, n in enumerate((15, 17, 18, 19, 20, 21, 23, 24), 5)},
}


def key_bytes(key, character=None):
    if key in KEYS:
        return KEYS[key].encode()
    pieces = key.split("+")
    modifiers, base = set(pieces[:-1]), pieces[-1]
    if base in ("up", "down", "right", "left", "home", "end") and modifiers:
        mod = 1 + ("shift" in modifiers) + 2 * ("alt" in modifiers) + 4 * ("ctrl" in modifiers)
        return f"\x1b[1;{mod}{KEYS[base][-1]}".encode()
    if "ctrl" in modifiers and len(base) == 1 and base.isascii() and base.isalpha():
        char = chr(ord(base.upper()) - 64)
    elif character:
        char = character
    elif len(base) == 1 and "ctrl" not in modifiers:
        char = base.upper() if "shift" in modifiers else base
    else:
        return b""
    return ("\x1b" * ("alt" in modifiers) + char).encode("utf-8")


class TerminalScreen(pyte.Screen):
    def __init__(self, columns, rows, send):
        self.send = send
        super().__init__(columns, rows)

    def write_process_input(self, data):
        self.send(data.encode() if isinstance(data, str) else data)

    def private(self, mode):
        return mode << 5 in self.mode


def color(name):
    if name == "default":
        return None
    if re.fullmatch(r"[0-9a-fA-F]{6}", name):
        return "#" + name
    return name.replace("brown", "yellow").replace("bright", "bright_")


@lru_cache(maxsize=1024)
def terminal_style(fg, bg, bold, italics, underscore, reverse, strike, blink):
    return Style(color=color(fg), bgcolor=color(bg), bold=bold, italic=italics,
                 underline=underscore, reverse=reverse, strike=strike, blink=blink)


class JiraTerminal(Widget, can_focus=True):
    DEFAULT_CSS = "JiraTerminal { width: 100%; height: 1fr; min-width: 0; min-height: 0; overflow: hidden; background: #101820; color: #e2e8f0; }"
    ALLOW_SELECT = False

    def __init__(self):
        super().__init__()
        self.session = None
        self.active = False
        self.configuring = False
        self.terminal = None
        self.stream = None
        self._osc = bytearray()
        self._escape = False
        self._state = "text"
        self._button = None

    @property
    def running(self):
        return self.session is not None

    def _send(self, data):
        return self.session and self.session.send(data)

    async def launch(self, command, env, configuring=False):
        if self.running:
            return
        columns, rows = max(1, self.size.width), max(1, self.size.height)
        self.configuring = configuring
        self.terminal = TerminalScreen(columns, rows, self._send)
        self.stream = pyte.ByteStream(self.terminal)
        self._osc.clear()
        self._state = "text"
        self._escape = False
        self._button = None
        session = PtySession(self.feed, self._exited)
        self.session = session
        try:
            await session.start(command, columns, rows, env)
        except BaseException:
            self.session = None
            raise
        self.refresh()
        if self.active:
            self.focus()

    def _exited(self, code):
        self.session = None
        self.configuring = False
        if self.is_attached:
            self.parent.session_exited(code)
            self.refresh()

    async def stop(self):
        if self.session:
            await self.session.stop()

    async def on_unmount(self):
        await self.stop()

    def feed(self, data):
        # Consume OSC sequences locally. Forward only explicit clipboard writes
        # while focused, never while credentials are being configured. Do not
        # forward arbitrary terminal escapes or raw child output to the host.
        printable = bytearray()
        for byte in data:
            if self._state == "text":
                if self._escape:
                    self._escape = False
                    if byte == 93:  # OSC
                        self._state = "osc"
                        self._osc.clear()
                    elif byte in (80, 95, 94, 88):  # DCS / APC / PM / SOS
                        self._state = "ignore"
                    else:
                        printable.extend((27, byte))
                elif byte == 27:
                    self._escape = True
                else:
                    printable.append(byte)
            else:
                ended = (self._escape and byte == 92) or (self._state == "osc" and byte == 7)
                if ended:
                    if self._state == "osc":
                        self._clipboard_osc(bytes(self._osc))
                    self._state = "text"
                    self._escape = False
                else:
                    if self._state == "osc" and len(self._osc) < 1400000:
                        if self._escape:
                            self._osc.append(27)
                        if byte != 27:
                            self._osc.append(byte)
                    self._escape = byte == 27
        if printable:
            try:
                self.stream.feed(bytes(printable))
            except Exception:
                self.parent.status("Jira terminal display failed. Stop Jira and reopen it.")
        if self.active:
            self.refresh()

    def _clipboard_osc(self, data):
        if self.configuring or not self.active or not self.has_focus or not data.startswith(b"52;"):
            return
        try:
            _, selection, encoded = data.split(b";", 2)
            if selection not in (b"", b"c", b"p") or encoded == b"?" or len(encoded) > 1400000:
                return
            value = base64.b64decode(encoded, validate=True).decode("utf-8")
        except (ValueError, UnicodeError):
            return
        self.app.copy_to_clipboard(value)

    def render_line(self, y):
        width = self.size.width
        if self.terminal is None or y >= self.terminal.lines:
            return Strip.blank(width, self.rich_style)
        cursor = self.terminal.cursor
        segments = []
        last_style = None
        run = []
        for x in range(min(width, self.terminal.columns)):
            cell = self.terminal.buffer[y][x]
            reverse = cell.reverse ^ (self.running and self.has_focus and not cursor.hidden and cursor.y == y and cursor.x == x)
            style = terminal_style(cell.fg, cell.bg, cell.bold, cell.italics,
                                   cell.underscore, reverse, cell.strikethrough, cell.blink)
            if style != last_style and run:
                segments.append(Segment("".join(run), last_style))
                run = []
            last_style = style
            run.append(cell.data)
        if run:
            segments.append(Segment("".join(run), last_style))
        return Strip(segments).adjust_cell_length(width, self.rich_style)

    def set_active(self, active):
        changed = active != self.active
        self.active = active
        if active and changed:
            self.refresh()
            if self.running:
                self.focus()

    def on_resize(self, event):
        if self.terminal and event.size.width > 0 and event.size.height > 0:
            columns, rows = event.size.width, event.size.height
            self.terminal.resize(lines=rows, columns=columns)
            if self.session:
                self.session.resize(columns, rows)
            self.refresh()

    def on_focus(self):
        self.refresh()

    def on_blur(self):
        self.refresh()

    def on_key(self, event):
        if self.active and self.running:
            event.stop()
            event.prevent_default()
            self._send(key_bytes(event.key, event.character))

    def copy_shortcut(self):
        if not self.configuring:
            self._send(b"\x03")

    def paste_shortcut(self, text):
        if not self.running:
            return
        if text is None:
            self._send(b"\x16")
            return
        # A paste is text, never an injected terminal control sequence.
        text = "".join(c for c in text if c in "\t\n\r" or c.isprintable())
        data = text.encode("utf-8")
        if self.terminal.private(2004):
            data = b"\x1b[200~" + data + b"\x1b[201~"
        if not self._send(data) and data:
            self.parent.status("Paste too large or Jira is not running.")

    def on_paste(self, event):
        if self.active and self.running:
            event.stop()
            self.paste_shortcut(event.text)

    def _mouse(self, event, code, release=False):
        if not self.active or not self.running:
            return
        if not self.terminal.private(1006):
            return
        r = self.content_region
        x, y = event.screen_x-r.x+1, event.screen_y-r.y+1
        if 1 <= x <= r.width and 1 <= y <= r.height:
            code += 4 * event.shift + 8 * event.meta + 16 * event.ctrl
            self._send(f"\x1b[<{code};{x};{y}{'m' if release else 'M'}".encode())
            event.stop()

    def on_mouse_down(self, event):
        if self.running and event.button in (1, 2, 3):
            self.focus()
            self._button = event.button-1
            self._mouse(event, self._button)

    def on_mouse_up(self, event):
        if self._button is not None:
            self._mouse(event, self._button, True)
            self._button = None

    def on_mouse_move(self, event):
        if self.terminal and (self.terminal.private(1003) or
                              (self._button is not None and self.terminal.private(1002))):
            self._mouse(event, 32 + (self._button if self._button is not None else 3))

    def on_mouse_scroll_up(self, event):
        self._mouse(event, 64)

    def on_mouse_scroll_down(self, event):
        self._mouse(event, 65)


class JiraPane(Vertical):
    DEFAULT_CSS = """
    JiraPane { height: 1fr; width: 100%; min-height: 0; }
    JiraPane Horizontal { height: 3; overflow-x: auto; }
    JiraPane Button { min-width: 10; width: auto; margin-right: 1; }
    JiraPane #jira-status { height: auto; min-height: 1; }
    """
    def __init__(self):
        super().__init__(id="jira-holder")
        self.busy = False
        self.installer = None
        self.active = False
        self.credentials: JiraCredentials | None = None
        self._session_config: SessionConfig | None = None
        self._allow_legacy = True
        self.view_mode = "board"

    def compose(self):
        with Horizontal():
            yield ChromiumControlStrip(self, group="jira", id="chromium-jira-controls")
            yield Button("Board", id="jira-board-tab", variant="primary")
            yield Button("Install JiraTUI", id="jira-install")
            yield Button("Configure Jira", id="jira-configure")
            yield Button("Issues (JiraTUI)", id="jira-open")
            yield Button("Stop Jira", id="jira-stop")
        yield Static("Jira · Authenticate to view your Kanban boards. JiraTUI is optional for advanced issue management.", id="jira-status", markup=False)
        yield JiraBoard()
        yield JiraTerminal()

    def on_mount(self):
        self._show_view("board")
        self._buttons()

    def _buttons(self):
        running = self.query_one(JiraTerminal).running
        ready = executable() is not None
        for name, disabled in (("install", ready or self.busy or running),
                               ("configure", self.busy),
                               ("open", not ready or self.busy),
                               ("stop", not running or self.busy)):
            self.query_one("#jira-" + name, Button).disabled = disabled
        self.query_one("#jira-board-tab", Button).set_class(self.view_mode == "board", "active")
        self.query_one("#jira-open", Button).set_class(self.view_mode == "issues", "active")
        self.query_one("#chromium-jira-controls", ChromiumControlStrip).update_state(active=self.view_mode)
        panels = self.app.query("#jira-auth-panel")
        if panels and panels.first().is_mounted and panels.first().display:
            panels.first()._buttons()

    def status(self, value):
        self.query_one("#jira-status", Static).update(value)

    def set_active(self, value):
        self.active = value
        self.query_one(JiraTerminal).set_active(value and self.view_mode == "issues")

    def _show_view(self, mode):
        self.view_mode = mode
        self.query_one(JiraBoard).display = mode == "board"
        self.query_one(JiraTerminal).display = mode == "issues"
        self.query_one(JiraTerminal).set_active(self.active and mode == "issues")
        self._buttons()

    @property
    def board_busy(self):
        return self.query_one(JiraBoard).busy

    @property
    def terminal_running(self):
        return self.query_one(JiraTerminal).running

    def accept_credentials(self, credentials):
        if self.busy or self.terminal_running or self.board_busy:
            return False
        self.credentials = credentials
        self._allow_legacy = False
        self.status("Authenticated. Choose a Jira board; JiraTUI is optional for detailed issue management.")
        self._buttons()
        return True

    def open_authenticated(self):
        if self.credentials:
            self._show_view("board")
            self.query_one(JiraBoard).start_session()

    async def disconnect(self):
        # Clear the parent credential reference even if the child has to be stopped.
        self.busy = True
        self.credentials = None
        self._allow_legacy = False
        board = self.query_one(JiraBoard)
        board.reset()
        self._buttons()
        try:
            await board.query_one("#jira-board-columns").remove_children()
            await self.query_one(JiraTerminal).stop()
            self._cleanup_session_config()
            self.status("Disconnected. Use Authentication to sign in.")
        finally:
            self.busy = False
            self._buttons()

    def _cleanup_session_config(self):
        if self._session_config:
            self._session_config.close()
            self._session_config = None

    async def on_unmount(self):
        self.credentials = None
        self._cleanup_session_config()

    def session_exited(self, code):
        self._cleanup_session_config()
        from ..shared import runtime_logs
        runtime_logs.record("Jira", f"JiraTUI exited (status {code})", level="INFO" if code == 0 else "WARNING")
        self.status(f"JiraTUI exited (status {code}). Open Jira or Configure Jira to continue.")
        self._buttons()

    def on_button_pressed(self, event):
        key = event.button.id
        if key not in {"jira-board-tab", "jira-install", "jira-configure", "jira-open", "jira-stop"}:
            return
        event.stop()
        if key == "jira-board-tab":
            self._show_view("board")
            return
        if key == "jira-configure":
            self.app.open_jira_auth()
            return
        if self.busy:
            return
        if key == "jira-open":
            self._show_view("issues")
            if self.terminal_running:
                return
        if key == "jira-stop":
            self.run_worker(self.query_one(JiraTerminal).stop(), group="jira-stop", exclusive=True, exit_on_error=False)
            return
        self._start_action(key)

    def _start_action(self, key):
        if self.busy:
            return
        self.busy = True
        self._buttons()
        self.run_worker(self._perform(key), group="jira-action", exclusive=True, exit_on_error=False)

    async def _install_command(self, command):
        self.installer = await asyncio.create_subprocess_exec(
            *map(str, command), stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True,
        )
        try:
            if await self.installer.wait():
                raise RuntimeError("Installer failed")
        finally:
            if self.installer.returncode is None:
                try:
                    os.killpg(self.installer.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                await self.installer.wait()
            self.installer = None

    async def _install(self):
        venv = data_root() / JIRATUI_VERSION / "venv"
        venv.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        uv = shutil.which("uv")
        python = sys.executable if (3, 12) <= sys.version_info[:2] < (3, 15) else shutil.which("python3.12")
        self.status(f"Installing JiraTUI {JIRATUI_VERSION} into a user-local environment…")
        if uv:
            if not (venv / "bin/python").exists():
                await self._install_command([uv, "venv", "--python", "3.12", venv])
            await self._install_command([uv, "pip", "install", "--python", venv / "bin/python", f"jiratui=={JIRATUI_VERSION}"])
        elif python:
            if not (venv / "bin/python").exists():
                await self._install_command([python, "-m", "venv", venv])
            await self._install_command([venv / "bin/python", "-m", "pip", "install", f"jiratui=={JIRATUI_VERSION}"])
        else:
            self.status("Install uv or Python 3.12–3.14, then retry. No administrator access is required.")
            return
        if executable() is None:
            raise RuntimeError("JiraTUI entry point missing")
        self.status("JiraTUI installed. Open Jira." if self.credentials else "JiraTUI installed. Use Authentication to sign in.")

    async def _perform(self, key):
        try:
            if key == "jira-install":
                await self._install()
                return
            command = executable()
            if command is None:
                self.status("Install JiraTUI first.")
                return
            config = config_path()
            if not self.credentials and (not self._allow_legacy or not config.is_file()):
                self.status("Use Authentication to sign in before opening Jira.")
                self.app.open_jira_auth()
                return
            env = dict(os.environ)
            for name in ("KITTY_WINDOW_ID", "KITTY_LISTEN_ON", "TERM_PROGRAM", "TEXTUAL", "TEXTUAL_DEBUG", "TEXTUAL_DRIVER", "DISPLAY", "WAYLAND_DISPLAY"):
                env.pop(name, None)
            env.update(TERM="xterm-256color", COLORTERM="truecolor", BROWSER="/bin/false")
            if self.credentials:
                self._cleanup_session_config()
                self._session_config = SessionConfig()
                env.update(self._session_config.environment(self.credentials))
            else:
                config.chmod(0o600)
                env["JIRA_TUI_CONFIG_FILE"] = str(config)
            self.status("JiraTUI · local terminal session")
            await self.query_one(JiraTerminal).launch([command, "ui"], env)
            from ..shared import runtime_logs
            runtime_logs.record("Jira", "Started local JiraTUI session")
        except Exception as exc:
            if not self.terminal_running:
                self._cleanup_session_config()
            from ..shared import runtime_logs
            runtime_logs.record("Jira", f"Jira operation failed ({type(exc).__name__})", level="ERROR")
            self.status(f"Jira operation failed ({type(exc).__name__}). Check the Jira session or installation and retry.")
        finally:
            self.busy = False
            if self.is_attached:
                self._buttons()


