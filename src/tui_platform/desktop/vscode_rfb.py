"""Private Unix-socket RFB client and Kitty shared-memory tile transport.

Only raw, incremental framebuffer rectangles are requested. No JPEG, browser,
remote desktop listener, or repeated full-screen screenshot is needed.
"""
from __future__ import annotations

import asyncio
import base64
from collections import deque
import os
from pathlib import Path
import secrets
import struct
import time
import zlib

MAX_WIDTH = 4096
MAX_HEIGHT = 4096
MAX_CLIPBOARD = 1024 * 1024
# RFB Extended Clipboard pseudo-encoding and UTF-8 action flags.
CLIP_ENCODING = -1063131698  # 0xc0a1e5ce signed
CLIP_UTF8 = 1
CLIP_CAPS = 1 << 24
CLIP_REQUEST = 1 << 25
CLIP_PEEK = 1 << 26
CLIP_NOTIFY = 1 << 27
CLIP_PROVIDE = 1 << 28
CLIP_ACTIONS = CLIP_CAPS | CLIP_REQUEST | CLIP_PEEK | CLIP_NOTIFY | CLIP_PROVIDE


def checked_size(width, height):
    if not (1 <= width <= MAX_WIDTH and 1 <= height <= MAX_HEIGHT):
        raise RuntimeError("Unsupported editor viewport dimensions")
    return width, height


class Framebuffer:
    def __init__(self, width, height):
        self.resize(width, height)

    def resize(self, width, height):
        self.width, self.height = checked_size(width, height)
        self.data = bytearray(width * height * 4)

    def patch(self, x, y, width, height, rgbx):
        if not (0 <= x < self.width and 0 <= y < self.height and
                0 < width <= self.width - x and 0 < height <= self.height - y and
                len(rgbx) == width * height * 4):
            raise RuntimeError("Invalid framebuffer rectangle")
        # RFB carries RGBX. Kitty requires opaque RGBA. Strided assignment
        # operates in C; no per-pixel Python loop.
        pixels = bytearray(rgbx)
        pixels[3::4] = b"\xff" * (width * height)
        stride = width * 4
        if x == 0 and width == self.width:
            start = y * stride
            self.data[start:start + len(pixels)] = pixels
        else:
            for row in range(height):
                dest = ((y + row) * self.width + x) * 4
                self.data[dest:dest + stride] = pixels[row * stride:(row + 1) * stride]

    def tile(self, x, y, width, height):
        if (x, y, width, height) == (0, 0, self.width, self.height):
            return self.data
        stride = width * 4
        out = bytearray(stride * height)
        for row in range(height):
            start = ((y + row) * self.width + x) * 4
            out[row * stride:(row + 1) * stride] = self.data[start:start + stride]
        return out


class RfbClient:
    def __init__(self, reader, writer):
        self.reader, self.writer = reader, writer
        self.frame = None
        self.pending = False
        self.extended = False
        self.screen_id = 0
        self.screen_flags = 0
        self.frames = 0
        self.bytes_received = 0
        self.frame_times = deque(maxlen=240)
        self.input_latencies_ms = deque(maxlen=240)
        self.last_input = None
        self.clipboard = None
        self.clip_flags = 0
        self._outgoing_clipboard = None

    @classmethod
    async def connect(cls, path):
        reader, writer = await asyncio.open_unix_connection(str(path))
        client = cls(reader, writer)
        try:
            await asyncio.wait_for(client.handshake(), timeout=5)
        except BaseException:
            await client.close()
            raise
        return client

    async def read(self, size):
        return await self.reader.readexactly(size)

    async def handshake(self):
        if await self.read(12) != b"RFB 003.008\n":
            raise RuntimeError("Private display requires RFB 3.8")
        self.writer.write(b"RFB 003.008\n")
        count = (await self.read(1))[0]
        if not count or 1 not in await self.read(count):
            raise RuntimeError("Private Unix display rejected the local client")
        self.writer.write(b"\x01")
        if await self.read(4) != b"\x00" * 4:
            raise RuntimeError("Private display security negotiation failed")
        self.writer.write(b"\x00")  # exclusive viewer
        init = await self.read(24)
        width, height = struct.unpack_from(">HH", init)
        name_len = struct.unpack_from(">I", init, 20)[0]
        if name_len > 4096:
            raise RuntimeError("Invalid private display name")
        await self.read(name_len)
        self.frame = Framebuffer(width, height)
        # 32-bit little endian red, green, blue, unused; no compression.
        self.writer.write(struct.pack(">BBBBBBBBHHHBBBxxx", 0, 0, 0, 0,
                                      32, 24, 0, 1, 255, 255, 255, 0, 8, 16))
        self.writer.write(struct.pack(">BBHiiii", 2, 0, 4, 0, -308, -223, CLIP_ENCODING))
        await self.writer.drain()

    def request(self, incremental=True):
        if not self.pending:
            self.pending = True
            self.writer.write(struct.pack(">BBHHHH", 3, int(incremental), 0, 0,
                                          self.frame.width, self.frame.height))

    def resize(self, width, height):
        checked_size(width, height)
        if not self.extended or (width, height) == (self.frame.width, self.frame.height):
            return False
        self.writer.write(struct.pack(">BBHHBBIHHHHI", 251, 0, width, height,
                                      1, 0, self.screen_id, 0, 0, width, height, self.screen_flags))
        return True

    async def update(self):
        """Read one framebuffer update; return dirty rectangles in pixel coordinates."""
        while True:
            kind = (await self.read(1))[0]
            if kind == 2:  # bell
                continue
            if kind == 3:  # native clipboard
                size = struct.unpack(">i", (await self.read(7))[3:])[0]
                # Consume the complete message even when it is too large,
                # rather than crashing the editor or losing RFB alignment.
                if abs(size) > MAX_CLIPBOARD + 4096:
                    remaining = abs(size)
                    while remaining:
                        n = min(remaining, 65536)
                        await self.read(n)
                        remaining -= n
                    continue
                payload = await self.read(abs(size))
                if size < 0:
                    self._extended_clipboard(payload)
                elif len(payload) <= MAX_CLIPBOARD and self.clipboard:
                    self.clipboard(payload.decode("latin-1"))
                continue
            if kind != 0:
                raise RuntimeError("Unsupported private display message")
            break
        self.pending = False
        count = struct.unpack(">H", (await self.read(3))[1:])[0]
        dirty = []
        for _ in range(count):
            x, y, width, height, encoding = struct.unpack(">HHHHi", await self.read(12))
            if encoding == -308:
                screens = (await self.read(4))[0]
                if screens > 16:
                    raise RuntimeError("Unsupported private display layout")
                layout = await self.read(16 * screens)
                self.extended = True
                if screens:
                    self.screen_id = struct.unpack_from(">I", layout)[0]
                    self.screen_flags = struct.unpack_from(">I", layout, 12)[0]
                # y is the resize status; a rejected request leaves dimensions intact.
                if y == 0 and (width, height) != (self.frame.width, self.frame.height):
                    self.frame.resize(width, height)
                    dirty = [(0, 0, width, height)]
            elif encoding == -223:
                self.frame.resize(width, height)
                dirty = [(0, 0, width, height)]
            elif encoding == 0:
                if not (0 < width <= self.frame.width - x and
                        0 < height <= self.frame.height - y):
                    raise RuntimeError("Out-of-bounds framebuffer update")
                data = await self.read(width * height * 4)
                self.bytes_received += len(data)
                self.frame.patch(x, y, width, height, data)
                dirty.append((x, y, width, height))
            else:
                raise RuntimeError("Unsupported private display encoding")
        if dirty:
            now = time.perf_counter()
            self.frames += 1
            self.frame_times.append(now)
            if self.last_input is not None:
                self.input_latencies_ms.append((now - self.last_input) * 1000)
                self.last_input = None
        return dirty

    def key(self, keysym, down):
        self.writer.write(struct.pack(">BBHI", 4, int(down), 0, keysym))

    def chord(self, keysyms):
        if not keysyms:
            return
        self.last_input = time.perf_counter()
        for key in keysyms:
            self.key(key, True)
        for key in reversed(keysyms):
            self.key(key, False)

    def pointer(self, x, y, mask):
        x = max(0, min(self.frame.width - 1, x))
        y = max(0, min(self.frame.height - 1, y))
        self.last_input = time.perf_counter()
        self.writer.write(struct.pack(">BBHH", 5, mask, x, y))

    def _clip_message(self, flags, data=b""):
        body = struct.pack(">I", flags) + data
        self.writer.write(struct.pack(">Bxxxi", 6, -len(body)) + body)

    def _provide_clipboard(self):
        if self._outgoing_clipboard is not None:
            self._clip_message(CLIP_PROVIDE | CLIP_UTF8, self._outgoing_clipboard)

    def _extended_clipboard(self, payload):
        if len(payload) < 4:
            return
        flags = struct.unpack_from(">I", payload)[0]
        action = flags & 0xff000000
        if action & CLIP_CAPS:
            self.clip_flags = flags
            # Ask the server to send small copies immediately; larger copies
            # still use Notify/Request. Advertise only supported text format.
            self._clip_message(CLIP_ACTIONS | CLIP_UTF8,
                               struct.pack(">I", MAX_CLIPBOARD))
        elif action == CLIP_NOTIFY:
            self._outgoing_clipboard = None
            if flags & CLIP_UTF8 and self.clip_flags & CLIP_REQUEST:
                self._clip_message(CLIP_REQUEST | CLIP_UTF8)
        elif action == CLIP_REQUEST:
            if flags & CLIP_UTF8:
                self._provide_clipboard()
        elif action == CLIP_PEEK:
            self._clip_message(CLIP_NOTIFY | (CLIP_UTF8 if self._outgoing_clipboard is not None else 0))
        elif action == CLIP_PROVIDE and flags & CLIP_UTF8:
            try:
                # The only format we negotiated is UTF-8. Bound decompression,
                # even for a highly compressible clipboard payload.
                raw = zlib.decompressobj().decompress(payload[4:], MAX_CLIPBOARD + 5)
                if len(raw) < 4:
                    return
                size = struct.unpack_from(">I", raw)[0]
                if not 0 < size <= MAX_CLIPBOARD or len(raw) != size + 4:
                    return
                value = raw[4:].removesuffix(b"\0").decode("utf-8").replace("\r\n", "\n")
            except (UnicodeError, zlib.error):
                return
            self._outgoing_clipboard = None
            if self.clipboard:
                self.clipboard(value)

    def paste(self, text):
        if (self.clip_flags & (CLIP_NOTIFY | CLIP_PROVIDE | CLIP_UTF8)
                == CLIP_NOTIFY | CLIP_PROVIDE | CLIP_UTF8):
            # One clipboard payload, not a series of simulated keystrokes.
            data = (text.replace("\r\n", "\n").replace("\n", "\r\n") + "\0").encode("utf-8")
            if len(data) > MAX_CLIPBOARD:
                raise RuntimeError("Clipboard exceeds the transport limit")
            raw = struct.pack(">I", len(data)) + data
            compressor = zlib.compressobj(1)
            self._outgoing_clipboard = compressor.compress(raw) + compressor.flush(zlib.Z_SYNC_FLUSH)
            # Notify first so the server establishes clipboard ownership, then
            # provide immediately before the queued native Ctrl+V key event.
            self._clip_message(CLIP_NOTIFY | CLIP_UTF8)
            self._provide_clipboard()
            return
        # Compatibility with older private displays.
        data = text.encode("latin-1")
        if len(data) > MAX_CLIPBOARD:
            raise RuntimeError("Clipboard exceeds the transport limit")
        self.writer.write(struct.pack(">BxxxI", 6, len(data)) + data)

    async def close(self):
        self.writer.close()
        try:
            await self.writer.wait_closed()
        except OSError:
            pass


def kitty_command(options, payload=""):
    return "\x1b_G" + options + ";" + payload + "\x1b\\"


# Kitty's documented row/column combining marks, first 24 (our largest tile
# dimension). The placeholder's foreground RGB encodes its 24-bit image ID.
_PLACEHOLDER = "\U0010eeee"
_COORD_MARKS = tuple(chr(value) for value in (
    0x0305, 0x030d, 0x030e, 0x0310, 0x0312, 0x033d, 0x033e, 0x033f,
    0x0346, 0x034a, 0x034b, 0x034c, 0x0350, 0x0351, 0x0352, 0x0357,
    0x035b, 0x0363, 0x0364, 0x0365, 0x0366, 0x0367, 0x0368, 0x0369,
))


class KittyTiles:
    """Raw SHM uploads with virtual placements owned by the Textual cells.

    Pixel changes reuse stable IDs; Textual redraws placeholder characters
    like ordinary styled text. No cursor-positioned images can be erased by
    a toolbar repaint, tooltip, or scroll operation.
    """
    TILE_COLS = 24
    TILE_ROWS = 12

    def __init__(self, write, shm_dir="/dev/shm"):
        self.write = write
        self.shm_dir = Path(shm_dir)
        self.ids = {}
        self.pending = {}
        self.geometry = None
        self.bytes_uploaded = 0
        self.uploads = 0
        self.upload_ms = deque(maxlen=240)

    def reap(self):
        now = time.monotonic()
        for path, started in list(self.pending.items()):
            if not path.exists():
                self.pending.pop(path)
            elif now - started > 3:
                raise RuntimeError("Kitty did not consume shared-memory graphics; use native Kitty")
        if len(self.pending) > 160:
            raise RuntimeError("Kitty shared-memory graphics backlog exceeded")

    def upload(self, key, pixels, width, height, cols, rows):
        image_id = self.ids.get(key)
        if image_id is None:
            # Use high 24-bit IDs to avoid the usual small sequential image
            # IDs used by the app catalogue and other rich image widgets.
            image_id = 0x100000 + secrets.randbelow(0xF00000)
            while image_id in self.ids.values():
                image_id = 0x100000 + secrets.randbelow(0xF00000)
            self.ids[key] = image_id
        name = "tui-vscode-" + secrets.token_hex(16)
        path = self.shm_dir / name
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            with os.fdopen(fd, "wb", buffering=0) as stream:
                view = memoryview(pixels)
                while view:
                    view = view[stream.write(view):]
            self.pending[path] = time.monotonic()
            payload = base64.b64encode(("/" + name).encode("ascii")).decode("ascii")
            command = kitty_command(
                f"a=T,t=s,f=32,s={width},v={height},i={image_id},p=1,U=1,c={cols},r={rows},C=1,q=2", payload)
            # Virtual placements are not attached to the terminal cursor.
            # Re-uploading an ID replaces the image/virtual placement while
            # the already-painted placeholder cells keep referring to it.
            self.write(command)
        except BaseException:
            self.pending.pop(path, None)
            path.unlink(missing_ok=True)
            raise
        self.bytes_uploaded += len(pixels)
        self.uploads += 1

    def render(self, frame, dirty, geometry):
        # geometry = terminal x,y, columns,rows, pixel cell width,height
        self.reap()
        gx, gy, cols, rows, cw, ch = geometry
        if (frame.width, frame.height) != (cols * cw, rows * ch):
            return False
        # A pure position change is handled by the compositor, not by
        # moving graphics or uploading pixels again.
        layout_changed = self.geometry is None or self.geometry[2:] != geometry[2:]
        if layout_changed:
            self.clear()
            dirty = [(0, 0, frame.width, frame.height)]
        self.geometry = geometry
        if not dirty:
            return layout_changed
        start = time.perf_counter()
        tw, th = self.TILE_COLS * cw, self.TILE_ROWS * ch
        keys = set()
        for x, y, width, height in dirty:
            if width and height:
                for ty in range(y // th, (y + height - 1) // th + 1):
                    for tx in range(x // tw, (x + width - 1) // tw + 1):
                        keys.add((tx, ty))
        for tx, ty in sorted(keys):
            x, y = tx * tw, ty * th
            w, h = min(tw, frame.width - x), min(th, frame.height - y)
            self.upload((tx, ty), frame.tile(x, y, w, h), w, h, w // cw, h // ch)
        self.upload_ms.append((time.perf_counter() - start) * 1000)
        return layout_changed

    def placeholder_runs(self, row, width):
        """Yield (text, image ID or None) for one compositor-owned cell row."""
        if self.geometry is None or row < 0 or row >= self.geometry[3]:
            if width:
                yield " " * width, None
            return
        cols = min(width, self.geometry[2])
        ty, local_y = divmod(row, self.TILE_ROWS)
        for start in range(0, cols, self.TILE_COLS):
            tx = start // self.TILE_COLS
            count = min(self.TILE_COLS, cols - start)
            image_id = self.ids.get((tx, ty))
            if image_id is None:
                yield " " * count, None
                continue
            prefix = _PLACEHOLDER + _COORD_MARKS[local_y]
            yield "".join(prefix + _COORD_MARKS[col] for col in range(count)), image_id
        if width > cols:
            yield " " * (width - cols), None

    def clear(self):
        for image_id in self.ids.values():
            self.write(kitty_command(f"a=d,d=I,i={image_id},q=2"))
        self.ids.clear()
        self.geometry = None

    def close(self):
        self.clear()
        for path in self.pending:
            path.unlink(missing_ok=True)
        self.pending.clear()
