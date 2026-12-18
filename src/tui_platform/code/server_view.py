"""Embedded code-server IDE rendered into Kitty/Sixel through headless Chromium.

No GNOME window is launched or docked. code-server is bound to an ephemeral
loopback port, and its browser is not exposed outside this process/container.
"""
from __future__ import annotations

import asyncio
from collections import deque
import json
import os
from pathlib import Path
import shutil
import socket
import time

from PIL import Image
from ..code_space_transport import CDPFrameStream, InputDispatcher, decode_frame, decode_image
from textual import events
from textual.containers import Vertical
from textual.widgets import Button, Static


# Throttled browser-to-TUI event bridge, installed before each navigation.
# It never transmits file contents, workspace paths, or credentials.
_WORKBENCH_CHANGE_SCRIPT = r"""
(() => {
  let pending = false;
  function notifyChanged() {
    if (pending) return;
    pending = true;
    setTimeout(() => {
      pending = false;
      if (typeof window._tui_code_space_dirty === "function") {
        window._tui_code_space_dirty().catch(() => {});
      }
    }, 170);
  }
  function attach() {
    if (!document.documentElement) return;
    new MutationObserver(notifyChanged).observe(document.documentElement, {
      subtree: true, childList: true, characterData: true, attributes: true
    });
    document.addEventListener("scroll", notifyChanged, true);
    window.addEventListener("resize", notifyChanged, {passive: true});
    notifyChanged();
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", attach, {once: true});
  } else {
    attach();
  }
})();
"""


def target_frame_rate(environ=None) -> int:
    """Configurable delivery ceiling, not a promise of displayed frame rate."""
    config = os.environ if environ is None else environ
    try:
        value = int(config.get("TUI_PLATFORM_CODE_SPACE_TARGET_FPS", "120"))
    except (TypeError, ValueError):
        return 120
    return max(1, min(144, value))


def observed_fps(timestamps, now) -> float:
    """Frames successfully handed to the image widget in the past second."""
    return float(sum(1 for stamp in timestamps if stamp > now - 1.0))


def local_port() -> int:
    """Reserve an available loopback port briefly for the local server."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


class EmbeddedCodeServer(Vertical, can_focus=True):
    """Render the real VS Code-derived code-server web client in the TUI pane."""

    DEFAULT_CSS = """
    EmbeddedCodeServer { height: 1fr; min-height: 0; width: 100%; }
    EmbeddedCodeServer #code-server-toolbar { height: 3; width: 100%; }
    EmbeddedCodeServer #code-server-toolbar Button { width: auto; margin-right: 1; }
    EmbeddedCodeServer #code-server-state { width: 1fr; height: 1; }
    EmbeddedCodeServer #code-server-fps { width: auto; min-width: 20; height: 1; color: #83d9c3; }
    EmbeddedCodeServer #code-server-frame { height: 1fr; width: 100%; min-height: 0; }
    """

    def __init__(self, root: Path | str, **kwargs):
        super().__init__(**kwargs)
        self.root = Path(root).resolve()
        self.process = None
        self.driver = None
        self.browser = None
        self.page = None
        self.started = False
        self.busy = False
        self.viewport = (960, 720)
        self.digest = None
        self.last_frame = 0.0
        self._pressed = None
        self._error = None
        self._output_tasks = []
        self._last_mouse = 0.0
        self._capture_task = None
        self._dirty_generation = 0
        self._last_captured_generation = -1
        self._input_dispatcher = None
        self._frame_stream = None
        self._frame_task = None
        self._frame_ready = asyncio.Event()
        self._latest_frame = None
        self._stream_task = None
        self._pause_task = None
        self._resize_task = None
        self._stream_failed = False
        self._last_input_sent = 0.0
        self._last_stream_frame = 0.0
        self._watchdog_task = None
        self._target_fps = target_frame_rate()
        self._displayed_frames = deque(maxlen=144)
        self._source_frames = 0
        self._dropped_frames = 0
        self._last_fps_status = 0.0

    def compose(self):
        from textual.containers import Horizontal
        from ..aws.app import TGPImage, SixelImage, native_backend
        with Horizontal(id="code-server-toolbar"):
            yield Static("Code Space | Connecting live editor...", id="code-server-state")
            yield Static("FPS: — / target " + str(self._target_fps), id="code-server-fps")
            yield Button("Apps", id="code-server-close")
            yield Button("Native window", id="code-server-native")
            yield Button("Reload", id="code-server-reload")
            yield Button("Copy direct URL", id="code-server-direct-url",
                         disabled=bool(os.environ.get("TUI_PLATFORM_HOST_APPS_SNAPSHOT")
                                       or Path("/.dockerenv").exists()))
            yield Button("Restart", id="code-server-restart")
        backend = native_backend()
        kind = TGPImage if backend == "kitty" else SixelImage if backend == "sixel" else None
        if kind is not None:
            yield kind(Image.new("RGB", self.viewport), id="code-server-frame")
        else:
            yield Static("The embedded IDE requires Kitty or Sixel native graphics.", id="code-server-frame")

    def _status(self, message):
        status = self.query("#code-server-state")
        if status:
            status.first().update(message)

    def on_mount(self):
        # Render only when input or the workbench changes. The previous
        # perpetual screenshot timer consumed CPU and Kitty bandwidth even idle.
        self.run_worker(self.start(), group="code-server-start", exclusive=True)

    async def start(self):
        if self.started:
            return
        from ..aws.app import native_backend
        if native_backend() not in ("kitty", "sixel"):
            self._status("Embedded code-server needs a Kitty/Sixel terminal")
            return
        from ..native_code_space import find_code_server, ensure_code_server
        executable = find_code_server()
        if not executable:
            if os.environ.get("TUI_PLATFORM_HOST_APPS_SNAPSHOT"):
                self._status("Code Space is missing from this Docker image. Rebuild with INSTALL_CODE_SERVER=true.")
                return
            self._status("Installing Code Space locally (official code-server standalone)...")
            try:
                executable = await ensure_code_server()
            except Exception as exc:
                self._status("Code Space installation failed: " + str(exc)[:155])
                return
            if not self.is_mounted:
                return
            self._status("Code Space installed. Starting embedded editor...")
        if not self.root.is_dir():
            self._status("Project directory is unavailable: " + str(self.root))
            return
        self.started = True
        self._status("Starting local Code Space editor...")
        try:
            from ..code_space_setup import configure_code_space, extensions_dir
            # Write settings and shortcuts synchronously, then start the editor
            # immediately. Extension downloads and three optional EO tools
            # must never delay the first editor frame.
            configure_code_space()
            self.port = local_port()
            env = dict(os.environ)
            from ..code_space_setup import code_space_tools_bin
            # The editor's integrated terminal and extension host must find
            # installed CWL/rasterio/Transpiler-Mate tools without pip in the
            # main application interpreter.
            env["PATH"] = str(code_space_tools_bin()) + os.pathsep + env.get("PATH", "")
            # Never pick up external code-server config that could bind publicly.
            # Loopback-only, no-auth is acceptable for this per-session local
            # application; do not expose this port via Docker -p.
            args = [executable, "--bind-addr", f"127.0.0.1:{self.port}",
                    "--auth", "none", "--disable-telemetry", "--disable-update-check",
                    "--user-data-dir", str(configure_code_space()),
                    "--extensions-dir", str(extensions_dir()),
                    str(self.root)]
            self.process = await asyncio.create_subprocess_exec(
                *args, env=env, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE)
            self._output_tasks = [
                asyncio.create_task(self._read_output(self.process.stdout, "stdout:code-server")),
                asyncio.create_task(self._read_output(self.process.stderr, "stderr:code-server")),
            ]
            from playwright.async_api import async_playwright
            self.driver = await async_playwright().start()
            self.browser = await self.driver.chromium.launch(headless=True)
            self.page = await self.browser.new_page(
                viewport={"width": self.viewport[0], "height": self.viewport[1]},
                device_scale_factor=1, accept_downloads=False)
            # Playwright's browser-to-Python callback tells the TUI to render
            # after Monaco/Explorer DOM changes, including async folder reads.
            # Coalescing on both sides avoids screenshot storms.
            await self.page.expose_binding(
                "_tui_code_space_dirty", lambda source: self.request_capture())
            await self.page.add_init_script(script=_WORKBENCH_CHANGE_SCRIPT)
            url = f"http://127.0.0.1:{self.port}/"
            ready = False
            for _ in range(60):
                if not self.is_mounted:
                    return
                if self.process.returncode is not None:
                    raise RuntimeError("code-server process exited early")
                try:
                    response = await self.page.goto(url, wait_until="domcontentloaded", timeout=2500)
                    if response is not None and 200 <= response.status < 400:
                        ready = True
                        break
                except Exception:
                    await asyncio.sleep(.2)
            if not ready:
                raise RuntimeError("code-server did not become ready on localhost")
            self._status("Live Code Space | Ctrl+Shift+P: Command Palette")
            await self.capture(force=True)
            # Input is handled by a separate ordered Playwright writer. Neither
            # keyboard nor mouse events wait for screenshot/frame delivery.
            self._input_dispatcher = InputDispatcher(self.page, self._on_dispatched_input)
            self._frame_stream = CDPFrameStream(self.page, self._queue_frame)
            self._frame_task = asyncio.create_task(self._deliver_frames())
            await self._start_frame_stream()
            self._watchdog_task = asyncio.create_task(self._watch_frame_stream())
            # Avoid competing for CPU/network with Chromium's initial load.
            # Extension setup runs only after the editor can be used.
            self.run_worker(
                self._setup_code_space(executable),
                group="code-space-extensions", exclusive=True, exit_on_error=False,
            )
        except Exception as exc:
            self._error = type(exc).__name__ + ": " + str(exc)[:160]
            self._status("Embedded code-server failed: " + self._error)
            from ..runtime_logs import record
            record("stderr:code-server", self._error)
            await self.stop()
            self.started = False

    async def _setup_code_space(self, executable):
        """Install extensions and optional EO tools without blocking editor startup."""
        from ..code_space_setup import setup_code_space
        from ..runtime_logs import record
        try:
            errors = await setup_code_space(executable)
            for error in errors:
                record("stderr:code-server-setup", error)
            if errors and self.is_mounted:
                self.app.notify(
                    f"Code Space: {len(errors)} extension/tool setup issues. See Information > Logs.",
                    severity="warning", timeout=12,
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Do not expose downloaded HTML or auth tokens in diagnostics.
            record("stderr:code-server-setup", type(exc).__name__)
            if self.is_mounted:
                self.app.notify("Code Space tools could not be configured. See Logs.",
                                severity="warning", timeout=12)

    async def _read_output(self, stream, source):
        """Drain both server pipes and expose their messages in Information > Logs."""
        from ..runtime_logs import record
        try:
            while stream:
                line = await stream.readline()
                if not line:
                    break
                record(source, line.decode(errors="replace").strip())
        except asyncio.CancelledError:
            raise
        except Exception:
            pass

    def _editor_visible(self):
        """Check the whole active workspace, not only the direct parent."""
        if not self.is_mounted or not self.display or not self.parent or not self.parent.display:
            return False
        if getattr(self.app, "active_platform", None) != "code":
            return False
        split = self.app.query("#apps-split")
        return bool(split and split.first().has_class("code-space-fullscreen"))

    def _frame_size(self):
        frame = self.query_one("#code-server-frame")
        region = frame.content_region
        if region.width < 5 or region.height < 3:
            return None
        return (max(380, min(1200, region.width * 7)),
                max(280, min(800, region.height * 14)))

    def _queue_frame(self, encoded):
        """One latest frame per editor; never queue a backlog of JPEGs."""
        if not self._editor_visible():
            self.pause_rendering()
            return
        self._last_stream_frame = time.monotonic()
        self._source_frames += 1
        if self._latest_frame is not None:
            self._dropped_frames += 1
        self._latest_frame = encoded
        self._frame_ready.set()

    def _on_dispatched_input(self, kind):
        # Only expect a paint for editing, scrolling or starting a selection.
        # Clipboard shortcuts and releasing an unchanged selection may repaint
        # nothing; those must not disable an otherwise healthy CDP stream.
        if kind in ("text", "wheel", "down", "move"):
            self._last_input_sent = time.monotonic()
        self.request_capture()

    async def _watch_frame_stream(self):
        """Fall back if this Chromium build acknowledges CDP but emits no paint."""
        while self.page is not None:
            await asyncio.sleep(.8)
            stream = self._frame_stream
            if (stream is None or not stream.started or self._stream_failed
                    or not self._editor_visible() or not self._last_input_sent):
                continue
            if (self._last_stream_frame < self._last_input_sent
                    and time.monotonic() - self._last_input_sent > .75):
                self._stream_failed = True
                await stream.stop()
                from ..runtime_logs import record
                record("code-server", "CDP frames stalled; using screenshot fallback")
                self.request_capture()

    async def _deliver_frames(self):
        """Keep decoding off the UI loop and limit costly terminal transfers."""
        try:
            while True:
                await self._frame_ready.wait()
                self._frame_ready.clear()
                # Adaptive latest-frame delivery: 120 FPS target (8.3 ms)
                # instead of the former hard-coded 15 FPS throttle. This is
                # only a ceiling: Chromium, terminal bandwidth and monitor
                # refresh ultimately determine the measured display FPS.
                interval = 1.0 / self._target_fps
                elapsed = time.monotonic() - self.last_frame
                if elapsed < interval:
                    await asyncio.sleep(interval - elapsed)
                encoded = self._latest_frame
                self._latest_frame = None
                if not encoded or not self._editor_visible():
                    continue
                try:
                    image, digest = await asyncio.to_thread(decode_frame, encoded)
                    if digest != self.digest and self._editor_visible():
                        self.query_one("#code-server-frame").image = image
                        self.digest = digest
                        self._displayed_frames.append(time.monotonic())
                    self.last_frame = time.monotonic()
                    self._refresh_fps_status()
                except Exception as exc:
                    from ..runtime_logs import record
                    record("stderr:code-server-frames", type(exc).__name__)
        except asyncio.CancelledError:
            raise

    def _refresh_fps_status(self):
        now = time.monotonic()
        if now - self._last_fps_status < 1:
            return
        self._last_fps_status = now
        shown = observed_fps(self._displayed_frames, now)
        status = self.query("#code-server-fps")
        if status:
            status.first().update(
                f"FPS: {shown:.0f} / target {self._target_fps} · dropped {self._dropped_frames}")

    async def _start_frame_stream(self):
        # Reopening Apps can race a pending Page.stopScreencast call.
        # Ensure a late stop cannot turn off the newly resumed editor.
        if self._pause_task is not None and not self._pause_task.done():
            await self._pause_task
        if self.page is None or not self._editor_visible() or self._stream_failed:
            return
        if self._frame_stream is None:
            return
        if await self._frame_stream.start(*self.viewport):
            self._last_stream_frame = time.monotonic()
            return
        # Older Chromium/headless builds may not support screencasting.
        # Retain the screenshot path instead of losing keyboard/display.
        self._stream_failed = True
        from ..runtime_logs import record
        record("code-server", "CDP screencast unavailable; using screenshot fallback")
        self.request_capture()

    def pause_rendering(self):
        """Stop the frame producer when Apps or another workspace is visible."""
        self._latest_frame = None
        self._frame_ready.clear()
        if self._frame_stream is not None and self._frame_stream.started:
            if self._pause_task is None or self._pause_task.done():
                self._pause_task = asyncio.create_task(self._frame_stream.stop())

    def _resume_stream(self):
        if self._stream_task is None or self._stream_task.done():
            self._stream_task = asyncio.create_task(self._start_frame_stream())

    async def _resize_browser(self):
        await asyncio.sleep(.06)
        if self.page is None or not self._editor_visible():
            return
        size = self._frame_size()
        if size is None or size == self.viewport:
            return
        if self._frame_stream is not None:
            await self._frame_stream.stop()
        self.viewport = size
        await self.page.set_viewport_size({"width": size[0], "height": size[1]})
        self.digest = None
        self.request_capture()

    async def capture(self, force=False):
        if self.busy or not self.page or not self._editor_visible():
            return
        if not force and self._dirty_generation == self._last_captured_generation:
            return
        now = time.monotonic()
        self.busy = True
        try:
            frame = self.query_one("#code-server-frame")
            region = frame.content_region
            if region.width < 5 or region.height < 3:
                return
            # Keep terminal-cell aspect ratio but bound costly image transfers.
            size = self._frame_size()
            if size is None:
                return
            if size != self.viewport:
                self.viewport = size
                await self.page.set_viewport_size({"width": size[0], "height": size[1]})
                force = True
            # JPEG substantially lowers image decoding and Kitty/Sixel
            # traffic compared with frequent full-size PNG screenshots.
            raw = await self.page.screenshot(type="jpeg", quality=76, timeout=4500)
            image, digest = await asyncio.to_thread(decode_image, raw)
            if digest != self.digest and self._editor_visible():
                frame.image = image
                self.digest = digest
                self._displayed_frames.append(time.monotonic())
            self._last_captured_generation = self._dirty_generation
            self.last_frame = time.monotonic()
            self._refresh_fps_status()
        except Exception as exc:
            from ..runtime_logs import record
            record("stderr:code-server-capture", type(exc).__name__ + ": " + str(exc)[:120])
        finally:
            self.busy = False

    def request_capture(self):
        """Use CDP paint notifications, with a screenshot fallback if needed."""
        self._dirty_generation += 1
        if self.page is None or self._input_dispatcher is None or not self._editor_visible():
            return
        if self._frame_stream is not None and not self._stream_failed:
            if not self._frame_stream.started:
                self._resume_stream()
            return
        if self._capture_task is None or self._capture_task.done():
            self._capture_task = asyncio.create_task(self._capture_after_input())

    async def _capture_after_input(self):
        # If more input arrives during screenshot encoding, capture the final
        # state afterward; don't spawn overlapping browser screenshots.
        while self.page is not None and self._editor_visible():
            await asyncio.sleep(.055)
            if self._frame_stream is not None and self._frame_stream.started:
                break
            generation = self._dirty_generation
            await self.capture(force=True)
            if generation == self._dirty_generation:
                break

    def on_resize(self, event: events.Resize):
        # Resize the Chromium viewport and restart the bounded screencast.
        if self.page is not None and self._editor_visible():
            if self._resize_task is None or self._resize_task.done():
                self._resize_task = asyncio.create_task(self._resize_browser())

    def point(self, event):
        frame = self.query_one("#code-server-frame")
        region = frame.content_region
        if not region.width or not region.height or not region.contains(event.screen_x, event.screen_y):
            return None
        return ((event.screen_x - region.x) * self.viewport[0] / region.width,
                (event.screen_y - region.y) * self.viewport[1] / region.height)

    def on_mouse_down(self, event: events.MouseDown):
        pos = self.point(event)
        if pos is None or self._input_dispatcher is None:
            return
        event.stop()
        self.focus()
        self._pressed = (pos, event.button)
        if event.button in (1, 3):
            button = "left" if event.button == 1 else "right"
            self._input_dispatcher.send("down", (pos, button))

    def on_mouse_move(self, event: events.MouseMove):
        pos = self.point(event)
        if pos is None or self._input_dispatcher is None:
            return
        # Never block the Textual event loop on individual Chromium RPCs.
        # Coalesce excess pointer motion without dropping drag release events.
        self._input_dispatcher.move(pos)

    def on_mouse_up(self, event: events.MouseUp):
        pressed = self._pressed
        self._pressed = None
        pos = self.point(event)
        if not pressed or self._input_dispatcher is None:
            return
        event.stop()
        if pressed[1] in (1, 3):
            button = "left" if pressed[1] == 1 else "right"
            self._input_dispatcher.send("up", (pos, button))

    def _scroll(self, event, delta):
        pos = self.point(event)
        if pos is None or self._input_dispatcher is None:
            return
        event.stop()
        event.prevent_default()
        self._input_dispatcher.send("wheel", (pos, delta))

    def on_mouse_scroll_down(self, event: events.MouseScrollDown):
        self._scroll(event, 125)

    def on_mouse_scroll_up(self, event: events.MouseScrollUp):
        self._scroll(event, -125)

    def on_key(self, event: events.Key):
        if self._input_dispatcher is None or event.key == "ctrl+q":
            return
        event.stop()
        event.prevent_default()
        if event.character and event.character.isprintable() and not any(
            x in event.key for x in ("ctrl+", "alt+", "meta+")
        ):
            self._input_dispatcher.send("text", event.character)
            return
        aliases = {"ctrl": "Control", "alt": "Alt", "meta": "Meta", "shift": "Shift",
                   "enter": "Enter", "backspace": "Backspace", "tab": "Tab",
                   "up": "ArrowUp", "down": "ArrowDown", "left": "ArrowLeft",
                   "right": "ArrowRight", "delete": "Delete", "home": "Home",
                   "end": "End", "pageup": "PageUp", "pagedown": "PageDown",
                   "space": "Space", "f1": "F1", "f2": "F2", "f3": "F3",
                   "f4": "F4", "f5": "F5", "f6": "F6", "f7": "F7",
                   "f8": "F8", "f9": "F9", "f10": "F10", "f11": "F11",
                   "f12": "F12"}
        self._input_dispatcher.send(
            "key", "+".join(aliases.get(k, k) for k in event.key.split("+")))

    async def on_button_pressed(self, event: Button.Pressed):
        if event.button.id not in (
            "code-server-reload", "code-server-restart", "code-server-direct-url",
            "code-server-close", "code-server-native",
        ):
            return
        event.stop()
        if event.button.id == "code-server-close":
            self.app.close_code_space()
            return
        if event.button.id == "code-server-native":
            from ..native_vscode import open_code_space
            try:
                result = await asyncio.to_thread(open_code_space, self.root)
            except RuntimeError as exc:
                self.app.notify(str(exc), severity="error", timeout=10)
            else:
                self.app.notify(result, timeout=5)
            return
        if event.button.id == "code-server-direct-url":
            if self.page is not None and not event.button.disabled:
                self.app.copy_to_clipboard(f"http://127.0.0.1:{self.port}/")
                self.app.notify("Local code-server URL copied. Open in a host browser for native IDE interaction.")
            return
        if event.button.id == "code-server-reload" and self.page:
            await self.page.reload(wait_until="domcontentloaded")
            await self.capture(force=True)
        elif event.button.id == "code-server-restart":
            await self.stop()
            self.started = False
            self.run_worker(self.start(), group="code-server-start", exclusive=True)

    async def stop(self):
        for name in ("_capture_task", "_stream_task", "_pause_task",
                     "_resize_task", "_frame_task", "_watchdog_task"):
            task = getattr(self, name)
            if task is not None:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                setattr(self, name, None)
        if self._input_dispatcher is not None:
            await self._input_dispatcher.close()
            self._input_dispatcher = None
        if self._frame_stream is not None:
            await self._frame_stream.close()
            self._frame_stream = None
        self._latest_frame = None
        self._frame_ready.clear()
        self._stream_failed = False
        page, browser, driver, process = self.page, self.browser, self.driver, self.process
        output_tasks = self._output_tasks
        self._output_tasks = []
        self.page = self.browser = self.driver = self.process = None
        self._last_captured_generation = -1
        self.digest = None
        self._displayed_frames.clear()
        self._source_frames = self._dropped_frames = 0
        if page:
            try:
                await page.close()
            except Exception:
                pass
        if browser:
            try:
                await browser.close()
            except Exception:
                pass
        if driver:
            try:
                await driver.stop()
            except Exception:
                pass
        if process and process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), timeout=3)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()
        for task in output_tasks:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    async def on_unmount(self):
        await self.stop()
