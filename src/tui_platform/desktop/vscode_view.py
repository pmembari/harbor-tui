"""One AppView child for the original Microsoft VS Code desktop editor."""
from __future__ import annotations

import asyncio
import fcntl
import os
from pathlib import Path
import struct
import termios
from ..shared import runtime_logs

from rich.segment import Segment
from rich.style import Style
from textual.strip import Strip
from textual import events
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, ProgressBar, Static

from .vscode_rfb import KittyTiles, MAX_HEIGHT, MAX_WIDTH
from .vscode_session import (NativeVscodeSession, EditorExited, ProfileBusy, editor_or,
                             stop_old_embedded_editor)
from .vscode_dependencies import RendererDependenciesMissing, install_renderer


MODIFIERS = {"ctrl": 0xffe3, "shift": 0xffe1, "alt": 0xffe9,
             "super": 0xffeb, "meta": 0xffeb}
KEYS = {"escape": 0xff1b, "enter": 0xff0d, "return": 0xff0d, "tab": 0xff09,
        "backspace": 0xff08, "delete": 0xffff, "insert": 0xff63, "home": 0xff50,
        "end": 0xff57, "pageup": 0xff55, "pagedown": 0xff56,
        "left": 0xff51, "up": 0xff52, "right": 0xff53, "down": 0xff54,
        "space": 0x20, "plus": 0x2b, "minus": 0x2d,
        "full_stop": 0x2e, "comma": 0x2c, "slash": 0x2f, "backslash": 0x5c,
        "left_square_bracket": 0x5b, "right_square_bracket": 0x5d,
        "semicolon": 0x3b, "apostrophe": 0x27, "grave_accent": 0x60,
        "equals_sign": 0x3d, "underscore": 0x5f,
        **{f"f{n}": 0xffbd + n for n in range(1, 25)}}


def unicode_keysym(char):
    code = ord(char)
    return code if code <= 255 else 0x01000000 | code


def keysyms(key, character=None):
    parts = key.split("+")
    if len(parts) == 1 and character and len(character) == 1 and character.isprintable():
        return [unicode_keysym(character)]
    if not parts or any(part not in MODIFIERS for part in parts[:-1]):
        return []
    terminal = parts[-1]
    symbol = KEYS.get(terminal)
    if symbol is None and len(terminal) == 1:
        symbol = unicode_keysym(terminal)
    if symbol is None:
        return []
    return [MODIFIERS[p] for p in parts[:-1]] + [symbol]


def kitty_cell_size():
    if not (os.environ.get("KITTY_WINDOW_ID") or os.environ.get("TERM") == "xterm-kitty"):
        raise RuntimeError("Microsoft VS Code embedding requires native Kitty")
    if not Path("/dev/shm").is_dir():
        raise RuntimeError("The local Kitty shared-memory transport is unavailable")
    # Textual replaces sys.stdout with a PrintCapture object which may report
    # a closed/non-file descriptor. Read the actual controlling terminal.
    # Do not open a window or write any escape sequences to this fd.
    fd = os.open("/dev/tty", os.O_RDONLY | os.O_NOCTTY)
    try:
        rows, cols, px, py = struct.unpack("HHHH", fcntl.ioctl(
            fd, termios.TIOCGWINSZ, b"\0" * 8))
    finally:
        os.close(fd)
    if not (rows and cols and px >= cols and py >= rows):
        raise RuntimeError(f"Kitty did not report usable pixel geometry ({cols}x{rows} cells, {px}x{py} pixels)")
    return px // cols, py // rows


class NativeVscodeSurface(Static, can_focus=True):
    DEFAULT_CSS = """
    NativeVscodeSurface { width: 100%; height: 1fr; min-height: 0;
                          min-width: 0; background: #151d25; overflow: hidden; }
    """

    def __init__(self):
        super().__init__("", id="native-vscode-frame", markup=False)
        self.active = False
        self.session = None
        self.tiles = None
        self._wake = asyncio.Event()
        self._worker = None
        self._requested_size = None
        self._buttons = 0
        self._recovery_requested = False
        self._user_interacted = False

    @property
    def accepting_input(self):
        return self.active and self.session is not None and self.session.client is not None

    def status(self, value):
        self.parent.query_one("#native-vscode-status", Static).update(value)

    def geometry(self):
        region = self.content_region
        cw, ch = kitty_cell_size()
        if region.width < 1 or region.height < 1:
            return None
        if region.width * cw > MAX_WIDTH or region.height * ch > MAX_HEIGHT:
            raise RuntimeError("Editor viewport exceeds the supported 4096-pixel bounds")
        return region.x, region.y, region.width, region.height, cw, ch

    def write(self, data):
        # Serialize terminal output through Textual's own driver queue.
        self.app._driver.write(data)

    def render_line(self, y):
        # The graphics IDs are encoded in normal cell foreground colors.
        # Let Textual's compositor repaint/crop them, rather than issuing
        # out-of-band screen-positioned placements.
        width = self.size.width
        if not self.active or self.tiles is None:
            return Strip.blank(width, self.rich_style)
        segments = [
            Segment(text, self.rich_style + Style(color=f"#{image_id:06x}")
                    if image_id is not None else self.rich_style)
            for text, image_id in self.tiles.placeholder_runs(y, width)
        ]
        return Strip(segments, width)

    def paint_frame(self, frame, dirty, geometry):
        if self.tiles.render(frame, dirty, geometry):
            # IDs/layout changed, not merely pixels. Only then invalidate the
            # widget's cached placeholder lines; ordinary damage is GPU-only.
            self.refresh()

    def clear_tiles(self):
        if self.tiles and self.tiles.ids:
            self.tiles.clear()
            self.refresh()

    def set_active(self, active):
        previously_active = self.active
        self.active = active
        if not active:
            self._release_buttons()
            self.clear_tiles()
            self._wake.clear()
            return
        if previously_active:
            return
        self._wake.set()
        if self._worker is None:
            self._worker = self.run_worker(self.run_editor(), group="native-vscode",
                                           exit_on_error=False)
        self.focus()

    def uncovered(self):
        # In-place overlays now occlude placeholder cells through Textual's
        # compositor. They do not invalidate the entire framebuffer.
        return self.active and self.screen is self.app.screen

    def on_mount(self):
        self.set_interval(.10, self.refresh_geometry)
        self.set_interval(1, self.metrics)

    def refresh_geometry(self):
        if not self.accepting_input or not self.tiles:
            return
        try:
            if not self.uncovered():
                self.clear_tiles()
                return
            geometry = self.geometry()
            if geometry is None:
                return
            _, _, cols, rows, cw, ch = geometry
            client = self.session.client
            wanted = (cols * cw, rows * ch)
            if wanted != (client.frame.width, client.frame.height):
                self.clear_tiles()
                if self._requested_size != wanted and client.resize(*wanted):
                    self._requested_size = wanted
                return
            self._requested_size = None
            self.paint_frame(client.frame, [], geometry)
        except (OSError, RuntimeError, ValueError) as exc:
            message = runtime_logs.record_exception("vscode-native", "refreshing viewport", exc)
            self.status(f"Rendering unavailable: {message} · See Logs")
            self.set_active(False)

    async def close_attempt(self, watcher):
        if watcher is not None:
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)
        try:
            if self.tiles:
                self.tiles.close()
        except Exception as exc:
            runtime_logs.record_exception("vscode-native", "removing Kitty graphics", exc)
        finally:
            self.tiles = None
            if self.is_mounted:
                self.refresh()
        session, self.session = self.session, None
        if session:
            await session.close()

    async def run_editor(self):
        phase = "measuring Kitty viewport"
        retry = self.parent.query_one("#native-vscode-retry", Button)
        recovery_button = self.parent.query_one("#native-vscode-recovery", Button)
        # Keep the explicitly selected profile for reopen/retry in this
        # workspace. Switching back to the normal profile requires a click.
        recovery = self._recovery_requested
        retry.label = "Reopen recovery" if recovery else "Reopen editor"
        recovery_button.label = "Try normal profile" if recovery else "Recovery profile"
        recovery_button.tooltip = (
            "Try the original profile without changing or removing its locks."
            if recovery else
            "Open a separate profile with extensions disabled; the original profile is preserved."
        )
        retry.display = recovery_button.display = False
        self.parent.clear_lock_conflict()
        self.parent.query_one("#native-vscode-install", Button).display = False
        self._user_interacted = False
        try:
            self.status("Starting installed Microsoft VS Code on a private display…")
            for _ in range(40):
                geometry = self.geometry()
                if geometry:
                    break
                await asyncio.sleep(.05)
            else:
                raise RuntimeError("The AppView has no usable rendering area")
            # A startup-only retry uses the same profile and all extensions.
            # Recovery mode is an explicit, separate-profile diagnostic action.
            for software in ((True,) if recovery else (False, True)):
                if software and not recovery and not self.active:
                    return
                watcher = None
                try:
                    _, _, cols, rows, cw, ch = self.geometry() or geometry
                    self.tiles = KittyTiles(self.write)
                    runtime_logs.record("vscode-native", f"AppView geometry: {cols}x{rows} cells, {cols*cw}x{rows*ch} pixels")
                    phase = "starting the private Microsoft VS Code session"
                    self.session = await NativeVscodeSession.start(
                        Path.cwd(), cols * cw, rows * ch, software=software, recovery=recovery)
                    watcher = asyncio.create_task(self.session.watch_editor_exit())
                    client = self.session.client
                    client.clipboard = self.copy_from_editor
                    self.status("Microsoft VS Code · " + ("Recovery profile (extensions disabled)" if recovery else
                                 "Software graphics" if software else "Private local renderer"))
                    runtime_logs.record("vscode-native", "Private editor connected to local framebuffer")
                    client.request(False)
                    while True:
                        phase = "receiving framebuffer updates"
                        dirty = await editor_or(client.update(), watcher)
                        if self.active and self.uncovered():
                            current = self.geometry()
                            if current:
                                phase = "uploading Kitty graphics"
                                self.paint_frame(client.frame, dirty, current)
                        if not self._wake.is_set():
                            await editor_or(self._wake.wait(), watcher)
                        client.request(True)
                except EditorExited as exc:
                    if not software and self.active and not self._user_interacted and exc.elapsed < 5:
                        runtime_logs.record("vscode-native", str(exc) + " · retrying once with software graphics", level="WARNING")
                        self.status("Editor exited during startup · Retrying with software graphics…")
                        continue
                    raise
                finally:
                    await self.close_attempt(watcher)
        except asyncio.CancelledError:
            raise
        except ProfileBusy as exc:
            runtime_logs.record_exception("vscode-native", phase, exc)
            self.parent.show_lock_conflict(exc, recovery)
            retry.display = True
            recovery_button.display = True
        except RendererDependenciesMissing as exc:
            runtime_logs.record_exception("vscode-native", phase, exc)
            self.parent.show_install_action()
        except EditorExited as exc:
            if exc.code == 0 and (exc.elapsed >= 10 or self._user_interacted):
                runtime_logs.record("vscode-native", str(exc))
                self.status("Microsoft VS Code closed (exit 0) · " +
                            ("Reopen recovery or try normal profile" if recovery else "Reopen editor"))
                recovery_button.display = recovery
            else:
                runtime_logs.record_exception("vscode-native", "monitoring editor process", exc)
                self.status(str(exc) + (" · See Logs or try normal profile" if recovery
                                        else " · See Logs or open a separate recovery profile"))
                recovery_button.display = True
            retry.display = True
        except Exception as exc:
            message = runtime_logs.record_exception("vscode-native", phase, exc)
            self.status(f"Microsoft VS Code: {type(exc).__name__}: {message[:140]} · See Logs")
            retry.display = True
            recovery_button.display = True
        finally:
            self.active = False
            self._worker = None

    def metrics(self):
        if not self.accepting_input:
            return
        client = self.session.client
        times = client.frame_times
        fps = (len(times) - 1) / (times[-1] - times[0]) if len(times) > 1 and times[-1] > times[0] else 0
        latency = client.input_latencies_ms
        latency_label = f" · input→damage {latency[-1]:.1f} ms (not display latency)" if latency else ""
        mode = " · Recovery profile (extensions disabled)" if self.session.recovery else " · Software graphics" if self.session.software else ""
        self.status(f"Microsoft VS Code{mode} · {fps:.1f} changed frames/s" + latency_label)

    def copy_from_editor(self, text):
        if self.active and self.has_focus:
            self.app.copy_to_clipboard(text)

    def on_key(self, event: events.Key):
        if not self.active:
            return
        event.stop()
        event.prevent_default()
        if event.key == "ctrl+alt+escape":
            self.parent.action_back()
            return
        if self.accepting_input:
            self._user_interacted = True
            self.session.client.chord(keysyms(event.key, event.character))

    def copy_shortcut(self):
        if self.accepting_input:
            self._user_interacted = True
            self.session.client.chord([MODIFIERS["ctrl"], ord("c")])

    def paste_shortcut(self, text):
        if not self.accepting_input:
            return
        self._user_interacted = True
        if text is None:
            self.session.client.chord([MODIFIERS["ctrl"], ord("v")])
            return
        if not text:
            return
        try:
            self.session.client.paste(text)
        except UnicodeEncodeError:
            # Preserve Unicode, including non-Latin-1 text, using keysyms.
            for char in text[:65536]:
                self.session.client.chord([unicode_keysym(char)] if char.isprintable()
                                          else [KEYS["enter"]] if char == "\n" else [KEYS["tab"]] if char == "\t" else [])
        except RuntimeError as exc:
            self.status(str(exc))
        else:
            self.session.client.chord([MODIFIERS["ctrl"], ord("v")])

    def on_paste(self, event: events.Paste):
        if not self.accepting_input:
            return
        event.stop()
        self.paste_shortcut(event.text)

    def point(self, event):
        region = self.content_region
        if not self.accepting_input or not region.width or not region.height:
            return None
        frame = self.session.client.frame
        x = (event.screen_x - region.x + .5) * frame.width / region.width
        y = (event.screen_y - region.y + .5) * frame.height / region.height
        return int(x), int(y)

    def _pointer(self, event, scroll=0):
        point = self.point(event)
        if point is None:
            return
        event.stop()
        self.session.client.pointer(*point, self._buttons | scroll)
        if scroll:
            self.session.client.pointer(*point, self._buttons)

    def on_mouse_down(self, event: events.MouseDown):
        if self.accepting_input and event.button in (1, 2, 3):
            self._user_interacted = True
            self.focus()
            self.capture_mouse()
            self._buttons |= 1 << (event.button - 1)
            self._pointer(event)

    def on_mouse_up(self, event: events.MouseUp):
        if event.button in (1, 2, 3):
            self._buttons &= ~(1 << (event.button - 1))
            self._pointer(event)
            if not self._buttons:
                self.release_mouse()

    def on_mouse_move(self, event: events.MouseMove):
        self._pointer(event)

    def on_mouse_scroll_up(self, event):
        self._pointer(event, 8)

    def on_mouse_scroll_down(self, event):
        self._pointer(event, 16)

    def _release_buttons(self):
        if self.session and self.session.client and self._buttons:
            self.session.client.pointer(0, 0, 0)
            self._buttons = 0
            self.release_mouse()

    def on_blur(self):
        self._release_buttons()

    async def on_unmount(self):
        self.set_active(False)
        if self._worker:
            self._worker.cancel()
            try:
                await self._worker.wait()
            except Exception:
                pass


class NativeVscodePane(Vertical):
    DEFAULT_CSS = """
    NativeVscodePane { height: 1fr; width: 100%; min-height: 0; display: none; }
    NativeVscodePane Horizontal { height: 3; }
    #native-vscode-back { min-width: 16; }
    #native-vscode-retry { min-width: 16; display: none; }
    #native-vscode-recovery { min-width: 22; display: none; }
    #native-vscode-stop-old { min-width: 24; display: none; }
    #native-vscode-install { min-width: 24; display: none; }
    #native-vscode-cancel-install { min-width: 17; display: none; }
    #native-vscode-install-progress { height: 1; display: none; }
    #native-vscode-status { width: 1fr; height: 3; content-align: left middle; }
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._installer = None
        self._recover_worker = None
        self._lock_conflict = None
        self._stop_confirmed = False
        self._conflict_recovery = False
        self._active_requested = False

    def compose(self) -> ComposeResult:
        with Horizontal():
            yield Button("Back to Apps", id="native-vscode-back")
            yield Button("Reopen editor", id="native-vscode-retry", variant="primary")
            recovery = Button("Recovery profile", id="native-vscode-recovery")
            recovery.tooltip = "Open a separate profile with extensions disabled; the original profile is preserved."
            yield recovery
            stop = Button("Stop old editor", id="native-vscode-stop-old", variant="error")
            stop.tooltip = "Only a verified old embedded editor can be stopped. Unsaved edits may be lost; confirmation is required."
            yield stop
            yield Button("Install dependencies", id="native-vscode-install", variant="primary")
            yield Button("Cancel install", id="native-vscode-cancel-install")
            yield Static("Microsoft Visual Studio Code", id="native-vscode-status", markup=False)
        yield ProgressBar(total=100, show_eta=False, id="native-vscode-install-progress")
        yield NativeVscodeSurface()

    def set_active(self, active):
        self._active_requested = active
        if not active or (self._installer is None and self._recover_worker is None):
            self.query_one(NativeVscodeSurface).set_active(active)

    def clear_lock_conflict(self):
        self._lock_conflict = None
        self._stop_confirmed = False
        button = self.query_one("#native-vscode-stop-old", Button)
        button.label = "Stop old editor"
        button.display = False
        button.disabled = False

    def show_lock_conflict(self, conflict, recovery):
        self._lock_conflict = conflict
        self._conflict_recovery = recovery
        self._stop_confirmed = False
        button = self.query_one("#native-vscode-stop-old", Button)
        button.label = "Stop old editor"
        button.display = conflict.can_stop
        status = self.query_one("#native-vscode-status", Static)
        if conflict.can_stop:
            status.update(f"Previous embedded editor is still running (PID {conflict.pid}). Stop it to reopen the same profile.")
        else:
            alternate = "try normal profile" if recovery else "open a recovery profile"
            status.update(f"Profile owner PID {conflict.pid} could not be verified as an embedded editor. Close it yourself or {alternate}.")

    async def recover_locked_profile(self, conflict, recovery):
        stopped = False
        status = self.query_one("#native-vscode-status", Static)
        stop = self.query_one("#native-vscode-stop-old", Button)
        retry = self.query_one("#native-vscode-retry", Button)
        alternate = self.query_one("#native-vscode-recovery", Button)
        stop.disabled = retry.disabled = alternate.disabled = True
        status.update("Stopping the verified old embedded editor…")
        try:
            await stop_old_embedded_editor(conflict.profile, conflict.pid, conflict.start_ticks)
            stopped = True
            self.clear_lock_conflict()
            status.update("Old embedded editor stopped · Reopening the original profile…")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            message = runtime_logs.record_exception("vscode-native", "recovering embedded profile", exc)
            status.update(message[:180] + " · See Logs")
            self._stop_confirmed = False
            stop.label = "Stop old editor"
        finally:
            self._recover_worker = None
            if self.is_mounted:
                stop.disabled = retry.disabled = alternate.disabled = False
                if stopped and self._active_requested and self.display:
                    surface = self.query_one(NativeVscodeSurface)
                    surface._recovery_requested = recovery
                    surface.set_active(True)

    def show_install_action(self):
        self.query_one("#native-vscode-install", Button).display = True
        self.query_one("#native-vscode-status", Static).update(
            "Missing TigerVNC / Openbox / D-Bus · Install for your user (no administrator access)")

    def install_progress(self, message, percent):
        if self.is_mounted:
            self.query_one("#native-vscode-status", Static).update(message)
            self.query_one("#native-vscode-install-progress", ProgressBar).update(progress=percent)

    async def install_dependencies(self):
        installed = False
        button = self.query_one("#native-vscode-install", Button)
        cancel = self.query_one("#native-vscode-cancel-install", Button)
        progress = self.query_one("#native-vscode-install-progress", ProgressBar)
        button.disabled = True
        cancel.display = progress.display = True
        progress.update(progress=0)
        try:
            await install_renderer(self.install_progress)
            installed = True
            button.display = False
            self.install_progress("Renderer installed · Starting Microsoft VS Code…", 100)
        except asyncio.CancelledError:
            self.install_progress("Installation cancelled · No system changes", 0)
            raise
        except Exception as exc:
            message = runtime_logs.record_exception("vscode-native:installer", "installation failed", exc)
            self.install_progress(message[:180] + " · See Logs", 0)
            button.label = "Retry installation"
        finally:
            self._installer = None
            if self.is_mounted:
                button.disabled = False
                cancel.display = progress.display = False
                if installed and self._active_requested and self.display:
                    self.query_one(NativeVscodeSurface).set_active(True)

    def open(self):
        self.parent.query_one("#apps-split").display = False
        self.display = True
        self.set_active(True)

    def action_back(self):
        self.set_active(False)
        self.display = False
        self.parent.query_one("#apps-split").display = True
        self.parent.query_one("#apps-search").focus()

    def on_button_pressed(self, event):
        if event.button.id == "native-vscode-back":
            event.stop()
            self.action_back()
        elif event.button.id == "native-vscode-retry":
            event.stop()
            surface = self.query_one(NativeVscodeSurface)
            if surface._worker is None and self._installer is None and self._recover_worker is None:
                surface.set_active(True)
        elif event.button.id == "native-vscode-recovery":
            event.stop()
            surface = self.query_one(NativeVscodeSurface)
            if surface._worker is None and self._installer is None and self._recover_worker is None:
                surface._recovery_requested = not surface._recovery_requested
                surface.set_active(True)
        elif event.button.id == "native-vscode-stop-old":
            event.stop()
            conflict = self._lock_conflict
            surface = self.query_one(NativeVscodeSurface)
            if (conflict and conflict.can_stop and self._recover_worker is None
                    and surface._worker is None and self._installer is None):
                if not self._stop_confirmed:
                    self._stop_confirmed = True
                    event.button.label = "Confirm stop"
                    self.query_one("#native-vscode-status", Static).update(
                        f"Stop the old embedded editor (PID {conflict.pid})? Unsaved edits may be lost. Click Confirm stop to continue.")
                else:
                    self._recover_worker = self.run_worker(
                        self.recover_locked_profile(conflict, self._conflict_recovery),
                        group="native-vscode-recovery", exit_on_error=False)
        elif event.button.id == "native-vscode-install":
            event.stop()
            if self._installer is None:
                self._installer = self.run_worker(self.install_dependencies(), group="vscode-install",
                                                  exit_on_error=False)
        elif event.button.id == "native-vscode-cancel-install":
            event.stop()
            if self._installer is not None:
                self._installer.cancel()
