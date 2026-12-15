"""Non-blocking Chromium input transport and bounded CDP frame stream.

No external dependencies beyond the existing Playwright runtime. Keyboard
events are never dropped; redundant pointer motion is coalesced. The browser
screencast sends at most one latest frame to the Textual image renderer.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import io

from PIL import Image


class InputDispatcher:
    """A single ordered Playwright input writer, independent of rendering."""

    def __init__(self, page, on_dirty):
        self.page = page
        self.on_dirty = on_dirty
        self.queue = asyncio.Queue()
        self.latest_motion = None
        self.motion_queued = False
        self.pressed = False
        self.closed = False
        self.task = asyncio.create_task(self._run())

    def send(self, kind, value):
        if not self.closed:
            self.queue.put_nowait((kind, value))

    def move(self, point):
        if self.closed:
            return
        self.latest_motion = point
        if not self.motion_queued:
            self.motion_queued = True
            self.send("move", None)

    async def _run(self):
        while True:
            kind, value = await self.queue.get()
            try:
                if kind == "text":
                    # One CDP InsertText call for a burst of characters. This
                    # preserves ordering with shortcuts and mouse operations.
                    chunks = [value]
                    while not self.queue.empty() and self.queue._queue[0][0] == "text":
                        chunks.append(self.queue.get_nowait()[1])
                    await self.page.keyboard.insert_text("".join(chunks))
                elif kind == "key":
                    await self.page.keyboard.press(value)
                elif kind == "move":
                    self.motion_queued = False
                    if self.latest_motion is not None:
                        await self.page.mouse.move(*self.latest_motion)
                elif kind == "down":
                    point, button = value
                    await self.page.mouse.move(*point)
                    await self.page.mouse.down(button=button)
                    self.pressed = True
                elif kind == "up":
                    point, button = value
                    if point is not None:
                        await self.page.mouse.move(*point)
                    await self.page.mouse.up(button=button)
                    self.pressed = False
                elif kind == "wheel":
                    point, delta = value
                    await self.page.mouse.move(*point)
                    await self.page.mouse.wheel(0, delta)
                # Hover-only motion does not require an expensive forced
                # screenshot; paint-driven CDP frames still capture its UI.
                if kind != "move" or self.pressed:
                    self.on_dirty(kind)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                # A transient browser RPC must not permanently disable typing.
                from ..runtime_logs import record
                record("stderr:code-server-input", type(exc).__name__)

    async def close(self):
        self.closed = True
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)


class CDPFrameStream:
    """Acknowledge every Chrome frame immediately; consumer only keeps latest."""

    def __init__(self, page, on_frame):
        self.page = page
        self.on_frame = on_frame
        self.session = None
        self.started = False
        self.lock = asyncio.Lock()
        self.ack_tasks = set()
        self.closed = False

    def _frame(self, params):
        if self.closed:
            return
        session_id = params.get("sessionId")
        if session_id is not None and self.session is not None:
            task = asyncio.create_task(self._ack(session_id))
            self.ack_tasks.add(task)
            task.add_done_callback(self.ack_tasks.discard)
        if self.started and params.get("data"):
            self.on_frame(params["data"])

    async def _ack(self, session_id):
        try:
            await self.session.send("Page.screencastFrameAck", {"sessionId": session_id})
        except Exception:
            pass

    async def start(self, width, height):
        async with self.lock:
            if self.closed:
                return False
            if self.started:
                return True
            try:
                if self.session is None:
                    self.session = await self.page.context.new_cdp_session(self.page)
                    self.session.on("Page.screencastFrame", self._frame)
                await self.session.send("Page.startScreencast", {
                    "format": "jpeg", "quality": 72,
                    "maxWidth": width, "maxHeight": height,
                    "everyNthFrame": 1,
                })
                self.started = True
                return True
            except Exception:
                return False

    async def stop(self):
        async with self.lock:
            if not self.started:
                return
            self.started = False
            try:
                await self.session.send("Page.stopScreencast")
            except Exception:
                pass

    async def close(self):
        await self.stop()
        self.closed = True
        if self.ack_tasks:
            await asyncio.gather(*tuple(self.ack_tasks), return_exceptions=True)
        if self.session is not None:
            try:
                await self.session.detach()
            except Exception:
                pass
            self.session = None


def decode_image(raw):
    """Fully decode a screenshot off the event loop."""
    digest = hashlib.blake2b(raw, digest_size=16).digest()
    with Image.open(io.BytesIO(raw)) as opened:
        image = opened.convert("RGB")
    return image, digest


def decode_frame(encoded):
    """Decode a CDP screencast frame off the UI event loop."""
    return decode_image(base64.b64decode(encoded, validate=True))
