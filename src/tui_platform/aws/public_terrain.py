"""Shared public Terrarium tile cache for the two offscreen map renderers.

A loopback-only origin lets Chromium request tiles concurrently, while Python
validates/caches only public elevation data. Missing child tiles use real
coarser parent measurements, never fabricated zero elevations.
"""
from __future__ import annotations

import io
import os
import re
import tempfile
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock, Thread, BoundedSemaphore
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import numpy as np
from PIL import Image

_TILE = re.compile(r"/terrarium/(\d{1,2})/(\d{1,6})/(\d{1,6})\.png")
_LIMIT = 1024 * 1024
_URL = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium"


def _validated(data):
    if len(data) > _LIMIT:
        raise ValueError("Oversized elevation tile")
    with Image.open(io.BytesIO(data)) as image:
        if image.format != "PNG" or image.size != (256, 256):
            raise ValueError("Invalid elevation tile")
        image.load()
        return np.asarray(image.convert("RGB"), dtype=np.float64)


def parent_tile(data, z, x, y, parent_z):
    """Crop and resample measured heights, not the packed RGB channels."""
    rgb = _validated(data)
    elevation = rgb[..., 0] * 256 + rgb[..., 1] + rgb[..., 2] / 256 - 32768
    n = 2 ** (z - parent_z)
    left, top = (x % n) * 256 / n, (y % n) * 256 / n
    step = 256 / n
    grid = Image.fromarray(elevation.astype("float32")).transform(
        (256, 256), Image.Transform.EXTENT, (left, top, left + step, top + step),
        Image.Resampling.BILINEAR)
    encoded = np.floor(np.clip(np.asarray(grid, dtype="float64") + 32768, 0, 65535 + 255 / 256) * 256).astype("uint32")
    rgb = np.stack(((encoded >> 16) & 255, (encoded >> 8) & 255, encoded & 255), axis=-1).astype("uint8")
    buf = io.BytesIO()
    Image.fromarray(rgb).save(buf, format="PNG")
    return buf.getvalue()


class PublicTileCache:
    def __init__(self, path=None, fetch=None):
        self.root = Path(path or Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) /
                         "tui-platform" / "dem" / "terrarium")
        self.fetch = fetch or self._fetch
        self.locks = [Lock() for _ in range(64)]
        self.lock = Lock()
        self.fallback = OrderedDict()
        self.missing = OrderedDict()

    @staticmethod
    def _fetch(z, x, y):
        req = Request(f"{_URL}/{z}/{x}/{y}.png", headers={"User-Agent": "tui-platform/terrain"})
        with urlopen(req, timeout=5) as response:
            return response.read(_LIMIT + 1)

    def _native(self, z, x, y, network=True):
        key = z, x, y
        path = self.root / str(z) / str(x) / (str(y) + ".png")
        with self.locks[hash(key) % len(self.locks)]:
            if path.is_file():
                try:
                    data = path.read_bytes()
                    _validated(data)
                    return data
                except (OSError, ValueError):
                    path.unlink(missing_ok=True)
            if not network:
                return None
            with self.lock:
                until = self.missing.get(key, 0)
            if monotonic() < until:
                return None
            try:
                data = self.fetch(z, x, y)
            except HTTPError as exc:
                if exc.code not in (403, 404):
                    raise
                with self.lock:
                    self.missing[key] = monotonic() + 300
                    while len(self.missing) > 1024:
                        self.missing.popitem(last=False)
                return None
            _validated(data)
            # Disk failure must not prevent presenting a valid network tile.
            tmp = None
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
                    tmp = f.name
                    f.write(data)
                os.replace(tmp, path)
            except OSError:
                if tmp:
                    Path(tmp).unlink(missing_ok=True)
            return data

    def get(self, z, x, y):
        if not (0 <= z <= 15 and 0 <= x < 2**z and 0 <= y < 2**z):
            raise ValueError("Invalid public terrain tile")
        key = z, x, y
        with self.lock:
            cached = self.fallback.get(key)
            if cached and monotonic() < cached[0]:
                self.fallback.move_to_end(key)
                return cached[1], True
        try:
            native = self._native(z, x, y)
            if native is not None:
                return native, False
        except (OSError, ValueError, URLError):
            # For transient errors try only locally available ancestors.
            network = False
        else:
            network = True
        for parent_z in range(z - 1, max(-1, z - 5), -1):
            shift = z - parent_z
            try:
                parent = self._native(parent_z, x >> shift, y >> shift, network)
            except (OSError, ValueError, URLError):
                network = False
                continue
            if parent is not None:
                data = parent_tile(parent, z, x, y, parent_z)
                with self.lock:
                    self.fallback[key] = monotonic() + 60, data
                    while len(self.fallback) > 128:
                        self.fallback.popitem(last=False)
                return data, True
        raise OSError("No measured DEM tile or parent available")


_cache = PublicTileCache()
_slots = BoundedSemaphore(8)
_server = None
_start_lock = Lock()
_PAGE = b"<!doctype html><html><head><title>Local terrain</title></head><body></body></html>"


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.path == "/":
            self._send(_PAGE, "text/html", 0)
            return
        match = _TILE.fullmatch(self.path)
        if not match:
            self.send_error(404)
            return
        try:
            with _slots:
                data, parent = _cache.get(*map(int, match.groups()))
            self._send(data, "image/png", 60 if parent else 86400)
        except (OSError, ValueError):
            self.send_error(503, "DEM unavailable")

    def _send(self, data, kind, age):
        try:
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", f"max-age={age}" if age else "no-store")
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass


def terrain_origin():
    """One user-local server, shared by S3 and STAC; no privileged port."""
    global _server
    with _start_lock:
        if _server is None:
            _server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
            _server.daemon_threads = True
            Thread(target=_server.serve_forever, name="public-dem-cache", daemon=True).start()
        return f"http://127.0.0.1:{_server.server_port}"


def public_source(origin, maxzoom=14):
    return {"type": "raster-dem", "tiles": [origin + "/terrarium/{z}/{x}/{y}.png"],
            "tileSize": 256, "maxzoom": maxzoom, "encoding": "terrarium"}
