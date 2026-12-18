"""Incremental map presentation using the existing VS Code Kitty transport."""
from __future__ import annotations

import asyncio
import fcntl
import os
import struct
import termios
from pathlib import Path

from rich.segment import Segment
from rich.style import Style
from textual.app import ComposeResult
from textual.strip import Strip
from textual.widgets import Static
from textual_image.widget import TGPImage
from ..desktop.vscode_rfb import KittyTiles, MAX_HEIGHT, MAX_WIDTH
from .map_frame import plan_tiles


def physical_cells():
    fd = os.open("/dev/tty", os.O_RDONLY | os.O_NOCTTY)
    try:
        rows, cols, w, h = struct.unpack("HHHH", fcntl.ioctl(fd, termios.TIOCGWINSZ, b"\0"*8))
    finally:
        os.close(fd)
    if not (cols and rows and w >= cols and h >= rows):
        raise RuntimeError("Terminal did not report cell pixel size")
    return w//cols, h//rows


class IncrementalKittyMap(Static):
    """A stable cell-owned map surface; keep only the latest unpainted frame.

    The native full-image widget is mounted in place as a compatibility
    fallback, never in another window. Image decoding/diffing runs off the
    Textual event loop; only SHM transport commands are committed on it.
    """
    DEFAULT_CSS = """
    IncrementalKittyMap { min-width: 0; min-height: 0; overflow: hidden; }
    IncrementalKittyMap > TGPImage { display: none; width: 100%; height: 100%; }
    """

    def __init__(self, **kwargs):
        super().__init__("", markup=False, **kwargs)
        self._image = None
        self._revision = 0
        self._running = False
        self._digests = {}
        self._tiles = None
        self._fallback = (os.environ.get("TUI_PLATFORM_FULL_MAP_FRAMES") == "1"
                          or not Path("/dev/shm").is_dir()
                          or not (os.environ.get("KITTY_WINDOW_ID") or os.environ.get("TERM") == "xterm-kitty"))
        self._closed = False

    def compose(self) -> ComposeResult:
        yield TGPImage(classes="map-full-frame")

    @property
    def image(self):
        return self._image

    @image.setter
    def image(self, value):
        self._image = value
        self._revision += 1
        if not self.is_mounted:
            return
        if value is None:
            self._clear()
            self.query_one(".map-full-frame", TGPImage).image = None
            self.refresh()
        elif self._fallback:
            self._show_fallback()
        else:
            self.call_after_refresh(self._start)

    def _active(self):
        # Ancestor display can change without delivering a Hide to the child.
        node = self
        while node is not None:
            if hasattr(node, "display") and not node.display:
                return False
            node = node.parent
        return not self._closed and self.is_mounted and self.screen is self.app.screen

    def _geometry(self):
        region = self.content_region
        if region.width < 1 or region.height < 1:
            return None
        cw, ch = physical_cells()
        if region.width*cw > MAX_WIDTH or region.height*ch > MAX_HEIGHT:
            raise RuntimeError("Map exceeds supported Kitty pixel geometry")
        return region.x,region.y,region.width,region.height,cw,ch

    def _write(self, command):
        self.app._driver.write(command)

    def _clear(self):
        tiles, self._tiles = self._tiles, None
        self._digests = {}
        if tiles:
            try:
                tiles.close()
            except (OSError, RuntimeError, AttributeError):
                # The driver may already be closing during app shutdown.
                for path in tiles.pending:
                    path.unlink(missing_ok=True)
            self.refresh()

    def _show_fallback(self):
        child = self.query_one(".map-full-frame", TGPImage)
        child.display = True
        child.image = self._image
        self.refresh()

    def _use_fallback(self, error):
        self._fallback = True
        try:
            self._clear()
        except (OSError, RuntimeError):
            self._tiles = None
            self._digests = {}
        self._show_fallback()
        from .runtime_logs import record
        record("map-renderer", f"Kitty incremental transport unavailable: {type(error).__name__}; using full image", level="WARNING")

    def render_line(self, y):
        width = self.size.width
        if self._fallback or self._tiles is None:
            return Strip.blank(width, self.rich_style)
        segments = [
            Segment(text, self.rich_style + Style(color=f"#{image_id:06x}")
                    if image_id is not None else self.rich_style)
            for text, image_id in self._tiles.placeholder_runs(y,width)]
        return Strip(segments, width)

    def on_mount(self):
        if self._fallback:
            self._show_fallback()
        else:
            # Also restore after an ancestor becomes visible, and reap SHM
            # when no new frame arrives. No rendering or hashing while idle.
            self.set_interval(.25, self._sync)
            self.call_after_refresh(self._start)

    def on_resize(self, event):
        if not self._fallback:
            self._revision += 1
            self.call_after_refresh(self._start)

    def on_show(self):
        if not self._fallback:
            self.call_after_refresh(self._start)

    def on_hide(self):
        if not self._fallback:
            self._revision += 1
            self._clear()

    def on_unmount(self):
        self._closed = True
        self._revision += 1
        self._clear()

    def _sync(self):
        if self._fallback or self._closed:
            return
        try:
            if not self._active():
                if self._tiles:
                    self._revision += 1
                    self._clear()
                return
            if self._tiles:
                self._tiles.reap()
            if self._image is not None:
                geometry = self._geometry()
                if geometry and (not self._tiles or self._tiles.geometry is None
                                 or self._tiles.geometry[2:] != geometry[2:]):
                    self._start()
        except (OSError, RuntimeError, ValueError) as error:
            self._use_fallback(error)

    def _start(self):
        if self._fallback or self._running or self._image is None or not self._active():
            return
        self._running = True
        self.run_worker(self._drain(), group="incremental-map-tiles", exit_on_error=False)

    async def _drain(self):
        try:
            while not self._fallback and self._active() and self._image is not None:
                geometry = self._geometry()
                if geometry is None:
                    return
                revision, image = self._revision, self._image
                tiles = self._tiles
                same_layout = (tiles is not None and tiles.geometry is not None
                               and tiles.geometry[2:] == geometry[2:])
                previous = dict(self._digests) if same_layout else {}
                changed, digests = await asyncio.to_thread(plan_tiles, image, geometry, previous)
                if self._closed or not self._active():
                    return
                if revision != self._revision or geometry[2:] != (self._geometry() or ())[2:]:
                    continue
                if self._tiles is None:
                    self._tiles = KittyTiles(self._write)
                tiles = self._tiles
                tiles.reap()
                # Bound queued uploads. A full moving frame can touch every
                # tile; don't flood Kitty if it hasn't consumed the last one.
                if len(changed) > 160:
                    raise RuntimeError("Too many graphics tiles for one frame")
                if len(tiles.pending) + len(changed) > 160:
                    await asyncio.sleep(.035)
                    continue
                if not same_layout:
                    tiles.clear()
                tiles.geometry = geometry
                try:
                    for tile in changed:
                        tiles.upload(tile.key,tile.pixels,tile.width,tile.height,tile.cols,tile.rows)
                except (OSError, RuntimeError, ValueError):
                    self._digests = {}
                    raise
                self._digests = digests
                if not same_layout:
                    self.refresh()
                if revision == self._revision:
                    return
        except (OSError, RuntimeError, ValueError) as error:
            if not self._closed:
                self._use_fallback(error)
        finally:
            self._running = False
